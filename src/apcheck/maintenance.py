"""Serialize cooperating writers. Keep an unresolved ticket across crashes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from contextlib import contextmanager
from pathlib import Path


def state_dir(resources: Path) -> Path:
    key = os.path.normcase(str(resources.resolve()))
    return Path.home() / ".apcheck" / "hosts" / hashlib.sha256(key.encode()).hexdigest()


class Refused(Exception):
    """An operation was not admitted. No command has run."""


@contextmanager
def _lock(folder: Path):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / "writer.lock").open("a+b") as handle:
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Refused("BUSY", "无法取得宿主独占锁。请等待当前维护结束。") from exc
        yield  # Closing the descriptor also releases the OS lock on process exit.


def _record(path: Path, text: str):
    with path.open("x", encoding="ascii") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


@contextmanager
def admission(resources: Path, ticket: str, resolve: bool = False):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,95}", ticket):
        raise ValueError("use a stable lower-case operation ID (a-z, 0-9, dot, dash, underscore)")
    folder = state_dir(resources)
    with _lock(folder):
        pending = folder / "pending"
        used = folder / ("used-" + hashlib.sha256(ticket.encode()).hexdigest())
        identity = ""
        if resolve:
            data = json.loads(pending.read_text("ascii")) if pending.exists() else {}
            if data.get("ticket") != ticket:
                raise Refused("TICKET", "待处理批次不存在或编号不匹配。")
            identity = data["identity"]
        else:
            if pending.exists():
                raise Refused("PENDING", "上次维护未完成。先核验进程、恢复入口和历史，再确认恢复。")
            if used.exists():
                raise Refused("REPLAY", "该批次已经执行或尝试过。已阻止重复触发。")

        def begin(application: str):
            _record(used, ticket)
            _record(pending, json.dumps(dict(ticket=ticket, identity=application)))

        yield begin, pending.unlink, identity


def check_log(path, report):
    """Recognize DSH maintenance events in file order, including across midnight."""
    if path.stat().st_size > 4_000_000:
        raise ValueError("update log exceeds 4 MB")
    raw = path.read_bytes()
    active = failed = False
    events = 0
    for line, row in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
        m = re.fullmatch(r"\[\d\d:\d\d:\d\d\]\s+(.+)", row)
        if not m:
            continue
        msg = m[1].lower()
        code = re.fullmatch(r"(installer|apply|reapply script) exit code:\s*(-?\d+)", msg)
        if msg.startswith("running installer:"):
            if active:
                report("UPDATE.OVERLAP", "error", path.name, line, "前一次安装尚无退出记录又开始安装。")
            active = True
        elif code:
            if code[1] == "installer":
                active = False
            failed = int(code[2]) != 0
            if failed:
                report("UPDATE.EXIT", "error", path.name, line, "维护命令返回非零退出码。")
        elif msg.startswith("started dsh"):
            if active:
                report("UPDATE.OVERLAP", "error", path.name, line, "安装尚未退出就已启动宿主。")
            if failed:
                report("UPDATE.RESTART", "error", path.name, line, "上一次维护步骤失败后仍启动了宿主。")
        elif msg.startswith("app.asar missing after install"):
            report("UPDATE.MISSING", "error", path.name, line, "安装后缺少预期的 app.asar。")
        else:
            continue
        events += 1
    if not events or active:
        report("UPDATE.INCOMPLETE", "error", path.name, 1, "无法识别维护事件或安装缺少结束记录。")
    return dict(files=1, skipped=0, bytes=len(raw), signals={"events": events}, skills=[], version="")
