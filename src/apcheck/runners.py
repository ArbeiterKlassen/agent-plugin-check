"""Opt-in local test runner. Execute trusted suites only. This is not a sandbox."""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

import psutil

from .version import VERSION

BASE_ENV = {
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "TMPDIR",
    "COMSPEC",
    "PATHEXT",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "LANG",
    "PYTHONUTF8",
    "PYTHONDONTWRITEBYTECODE",
    "VIRTUAL_ENV",
}
METRICS = {
    "duration_ms",
    "reply_bytes",
    "output_bytes",
    "sampled_rss_mib",
    "sampled_children",
    "sampled_processes",
    "sampled_read_bytes",
    "sampled_write_bytes",
    "tools",
    "calls",
    "text_chars",
    "tokens",
}


class Failure(Exception):
    pass


def _running(process):
    """Orphan zombies can wait for init to reap them but no longer execute."""
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True


def validate(data):
    if set(data) != {"probe"} or not isinstance(data["probe"], list) or not data["probe"]:
        raise ValueError("expected [[probe]]")
    for s in data["probe"]:
        if set(s) - {
            "name",
            "command",
            "kind",
            "timeout",
            "env",
            "required",
            "calls",
            "limits",
            "cwd",
            "encoding",
            "stable",
        }:
            raise ValueError("unknown probe option")
        if not re.fullmatch(r"[\w.-]{1,90}", s["name"]):
            raise ValueError("invalid probe name")
        if s.get("kind", "command") not in ("command", "mcp"):
            raise ValueError("expected command or mcp")
        if (
            not isinstance(s["command"], list)
            or not s["command"]
            or not all(isinstance(v, str) for v in s["command"])
        ):
            raise ValueError("command must be argv")
        if not 0.1 <= s.get("timeout", 30) <= 900:
            raise ValueError("timeout outside 0.1–900 s")
        if any(
            k not in METRICS or type(v) not in (int, float) or not 0 <= v < 1e15
            for k, v in s.get("limits", {}).items()
        ):
            raise ValueError("unknown limit or invalid value")
        if s.get("encoding") not in (None, "o200k_base", "cl100k_base"):
            raise ValueError("invalid token encoding")
        if s.get("kind") != "mcp" and {"calls", "required", "stable", "encoding"} & s.keys():
            raise ValueError("MCP options require kind=mcp")
        if not isinstance(s.get("required", []), list):
            raise ValueError("required must be a list")
        if not isinstance(s.get("stable", True), bool) or not all(
            isinstance(t, str) for t in s.get("required", [])
        ):
            raise ValueError("bad catalog options")
        if not isinstance(s.get("env", {}), dict) or not isinstance(s.get("cwd", "."), str):
            raise ValueError("bad process options")
        for c in s.get("calls", []):
            if (
                not isinstance(c, dict)
                or "tool" not in c
                or not isinstance(c["tool"], str)
                or not isinstance(c.get("args", {}), dict)
                or not isinstance(c.get("contains", ""), str)
                or type(c.get("repeat", 1)) is not int
                or set(c) - {"tool", "args", "contains", "repeat"}
                or not 1 <= c.get("repeat", 1) <= 100
            ):
                raise ValueError("invalid call")


def load_suite(path, execute=False):
    if not execute:
        raise ValueError("review the suite and pass --execute to run trusted programs")
    path = Path(path).resolve()
    data = tomllib.loads(path.read_text("utf-8-sig"))
    validate(data)
    if len({s["name"] for s in data["probe"]}) != len(data["probe"]):
        raise ValueError("duplicate probe")
    return data["probe"]


def run_suite(path, execute=False):
    probes = load_suite(path, execute)
    return [run_one(s, Path(path).resolve().parent) for s in probes]


def run_one(s, base, *, observe=None, cancel=None):
    start = time.monotonic()
    deadline = start + s.get("timeout", 30)
    metrics: dict[str, int | float] = {"output_bytes": 0, "sampled_rss_mib": 0, "sampled_children": 0}
    reason = ""
    proc = None
    stop = threading.Event()
    incoming: queue.Queue = queue.Queue(256)
    mcp = s.get("kind") == "mcp"
    overflow = threading.Event()
    lock = threading.Lock()
    workers = []
    children = set()

    def left():
        if cancel is not None and cancel.is_set():
            raise Failure("cancelled")
        remain = deadline - time.monotonic()
        if remain <= 0:
            raise Failure("timeout")
        if overflow.is_set():
            raise Failure("output limit exceeded")
        return remain

    def pump(pipe, response):
        try:
            while not stop.is_set():
                block = pipe.readline(1_048_577) if response else pipe.read1(8192)
                if not block:
                    break
                with lock:
                    metrics["output_bytes"] += len(block)
                if metrics["output_bytes"] > 8_388_608 or len(block) > 1_048_576:
                    overflow.set()
                    break
                if response:
                    incoming.put_nowait(block)
        except queue.Full:
            overflow.set()
        finally:
            if response:
                try:
                    incoming.put_nowait(None)
                except queue.Full:
                    overflow.set()

    def task(fn, *args):
        t = threading.Thread(target=fn, args=args, daemon=True)
        workers.append(t)
        t.start()

    def watch(pid):
        readings: dict[psutil.Process, tuple[int, int]] = {}
        try:
            parent = psutil.Process(pid)
            while not stop.is_set():
                live = parent.children(recursive=True)
                children.update(live)
                metrics["sampled_processes"] = len(children) + 1
                metrics["sampled_children"] = max(metrics["sampled_children"], len(live))
                rss = 0
                complete = True
                handles: int | None = 0
                for p in [parent, *live]:
                    try:
                        rss += p.memory_info().rss
                    except (psutil.Error, OSError):
                        complete = False
                        continue
                    if observe is not None and handles is not None:
                        try:
                            counter = getattr(p, "num_handles" if os.name == "nt" else "num_fds")
                            handles += counter()
                        except (AttributeError, psutil.Error, OSError, NotImplementedError):
                            handles = None
                    try:
                        getter = getattr(p, "io_counters", None)
                        if getter:
                            io = getter()
                            readings[p] = (io.read_bytes, io.write_bytes)
                    except (psutil.Error, OSError, NotImplementedError):
                        pass
                if observe is not None and complete:
                    observe(time.monotonic() - start, rss, handles)
                metrics["sampled_rss_mib"] = max(metrics["sampled_rss_mib"], round(rss / 1048576, 2))
                if readings:
                    metrics["sampled_read_bytes"] = sum(r for r, _ in readings.values())
                    metrics["sampled_write_bytes"] = sum(w for _, w in readings.values())
                if stop.wait(0.025):
                    break
        except (psutil.Error, OSError, NotImplementedError):
            pass

    try:
        left()
        env = {k: v for k, v in os.environ.items() if k.upper() in BASE_ENV}
        env.update({k: str(v) for k, v in s.get("env", {}).items()})
        args = [x.replace("{python}", sys.executable).replace("{suite}", str(base)) for x in s["command"]]
        proc = subprocess.Popen(
            args,
            cwd=base / s.get("cwd", "."),
            env=env,
            stdin=subprocess.PIPE if mcp else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        task(watch, proc.pid)
        task(pump, proc.stdout, mcp)
        task(pump, proc.stderr, False)
        if mcp:
            pipe = proc.stdin
            assert pipe is not None

            def send(msg):
                try:
                    pipe.write((json.dumps(msg) + "\n").encode())
                    pipe.flush()
                except OSError:
                    pass

            def rpc(method, params, idx):
                msg = {"jsonrpc": "2.0", "method": method, "params": params}
                if idx is not None:
                    msg["id"] = idx
                task(send, msg)
                while workers[-1].is_alive():
                    workers[-1].join(min(0.1, left()))
                if idx is None:
                    return {}
                while True:
                    try:
                        line = incoming.get(timeout=min(0.1, left()))
                    except queue.Empty:
                        continue
                    if not line:
                        raise Failure("MCP ended without response")
                    obj = json.loads(line)
                    if obj.get("jsonrpc") != "2.0":
                        raise Failure("invalid JSON-RPC response")
                    if "id" not in obj and "method" in obj:
                        continue
                    if obj.get("id") != idx or not isinstance(obj.get("result"), dict):
                        raise Failure("invalid MCP result")
                    return obj["result"]

            init = rpc(
                "initialize",
                dict(
                    protocolVersion="2024-11-05",
                    capabilities={},
                    clientInfo=dict(name="apcheck", version=VERSION),
                ),
                1,
            )
            if not init.get("protocolVersion"):
                raise Failure("missing protocol version")
            rpc("notifications/initialized", {}, None)

            def catalog(idx):
                tools: list = []
                cursors: set[str] = set()
                page: dict = {}
                for offset in range(32):
                    listed = rpc("tools/list", page, idx + offset)
                    tools.extend(listed["tools"])
                    cursor = listed.get("nextCursor")
                    if not cursor:
                        break
                    if cursor in cursors:
                        raise Failure("repeated tool catalog cursor")
                    cursors.add(cursor)
                    page = {"cursor": cursor}
                else:
                    raise Failure("catalog exceeds page limit")
                if any(
                    not isinstance(t.get("inputSchema"), dict) or not isinstance(t.get("name"), str)
                    for t in tools
                ):
                    raise Failure("invalid tool schema")
                by_name = {t["name"]: t for t in tools}
                if len(by_name) != len(tools):
                    raise Failure("duplicate tools")
                if set(s.get("required", [])) - by_name.keys():
                    raise Failure("required tool missing")
                return by_name

            tools = catalog(2)
            metrics.update(tools=len(tools), calls=0, reply_bytes=0, text_chars=0)
            encoder = None
            if "encoding" in s:
                import tiktoken

                encoder = tiktoken.get_encoding(s["encoding"])
                metrics["tokens"] = 0
            idx = 34
            for call in s.get("calls", []):
                if call["tool"] not in tools:
                    raise Failure("unknown test tool")
                for _ in range(call.get("repeat", 1)):
                    got = rpc("tools/call", dict(name=call["tool"], arguments=call.get("args", {})), idx)
                    idx += 1
                    text = "\n".join(x["text"] for x in got["content"] if x.get("type") == "text")
                    if got.get("isError") or call.get("contains", "") not in text:
                        raise Failure("MCP assertion failed")
                    metrics["calls"] += 1
                    metrics["reply_bytes"] = max(metrics["reply_bytes"], len(text.encode()))
                    metrics["text_chars"] = max(metrics["text_chars"], len(text))
                    if encoder:
                        metrics["tokens"] += len(encoder.encode_ordinary(text))
            if s.get("stable", True) and catalog(idx) != tools:
                raise Failure("tool schema changed")
            pipe.close()
        while proc.poll() is None:
            time.sleep(min(0.02, left()))
        for t in workers[1:3]:
            while t.is_alive():
                t.join(min(0.1, left()))
        left()
        if proc.returncode:
            raise Failure("exit " + str(proc.returncode))
    except Failure as e:
        reason = str(e)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        ImportError,
        RuntimeError,
        OverflowError,
    ) as e:
        reason = "probe error " + type(e).__name__
    finally:
        stop.set()
        if proc:
            if workers:
                workers[0].join(0.5)
            terminated = proc.poll() is None
            if terminated:
                try:
                    children.update(psutil.Process(proc.pid).children(recursive=True))
                except psutil.Error:
                    pass
                proc.kill()
            survivors = []
            candidates = list(children)
            if observe is not None and not terminated and candidates:
                # Windows launchers may exit just before their own console helper.
                # Give descendants a bounded window to finish without intervention.
                _, candidates = psutil.wait_procs(candidates, timeout=0.25)
            for child in candidates:
                try:
                    if not _running(child):
                        continue
                    survivors.append(child)
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
                except psutil.Error:
                    reason = "child cleanup failed"
            proc.wait(timeout=3)
            if observe is not None and survivors and not terminated:
                metrics["sampled_survivors"] = len(survivors)
                reason = reason or "child alive after probe"
            if observe is not None and survivors:
                _, lingering = psutil.wait_procs(survivors, timeout=0.5)
                if any(_running(p) for p in lingering):
                    reason = "child cleanup failed"
            end = time.monotonic() + 0.5
            for t in workers:
                t.join(max(0, end - time.monotonic()))
                if t.is_alive():
                    reason = "worker cleanup failed"
    metrics["duration_ms"] = round((time.monotonic() - start) * 1000, 2)
    for k, v in s.get("limits", {}).items():
        if not reason and (k not in metrics or metrics[k] > v):
            reason = f"{k} exceeds {v} or unavailable"
    return dict(
        name=s["name"], kind=s.get("kind", "command"), passed=not reason, reason=reason, metrics=metrics
    )
