"""Exercise the actual Codex app-server with deterministic, local-only responses."""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .host_plan import VERSION_PATTERN, Plan
from .host_worker import unique_fields
from .isolation import Failure
from .version import VERSION

MAX_FRAME = 2 * 1024 * 1024
PAGE = 32


def _response(number: int) -> bytes:
    text = f"Local answer marker {number}"
    msg = {
        "type": "message",
        "id": f"msg_{number}",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }
    res = {
        "id": f"resp_{number}",
        "object": "response",
        "model": "fixture-only",
        "status": "in_progress",
        "output": [],
    }
    frames: list[tuple[str, dict]] = [
        ("response.created", {"response": res}),
        (
            "response.output_item.added",
            {"output_index": 0, "item": {**msg, "status": "in_progress", "content": []}},
        ),
        (
            "response.output_text.delta",
            {"output_index": 0, "content_index": 0, "item_id": msg["id"], "delta": text},
        ),
        ("response.output_item.done", {"output_index": 0, "item": msg}),
        ("response.completed", {"response": {**res, "status": "completed", "output": [msg]}}),
    ]
    events = []
    for index, (event, data) in enumerate(frames):
        body = json.dumps({"type": event, "sequence_number": index, **data})
        events.append(f"event: {event}\ndata: {body}\n\n")
    return "".join(events).encode()


@contextmanager
def _fixture(limit: int):
    # No prompts are stored or reflected. Only this process knows the ephemeral route.
    token = secrets.token_hex(24)
    calls = 0

    class Reply(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, format, *args):
            pass

        def do_POST(self):
            nonlocal calls
            raw = self.headers.get("Content-Length", "")
            if self.path != "/" + token + "/v1/responses" or calls >= limit:
                self.send_error(404)
                return
            if (
                not re.fullmatch(r"[0-9]{1,8}", raw)
                or not 1 <= int(raw) <= 16 * 1024 * 1024
                or self.headers.get("Transfer-Encoding")
                or self.headers.get("Authorization")
            ):
                self.send_error(400)
                return
            if len(self.rfile.read(int(raw))) != int(raw):
                return
            calls += 1
            payload = _response(calls)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with HTTPServer(("127.0.0.1", 0), Reply) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/{token}/v1", lambda: calls
        finally:
            server.shutdown()
            thread.join(timeout=3)


class Client:
    """One outstanding request at a time. Never approve a server request."""

    def __init__(self, process):
        self.process = process
        self.seq = 0
        self.completed = None
        self.awaiting = False

    def _next(self):
        line = self.process.stdout.readline(MAX_FRAME + 1)
        if not line:
            raise Failure("unexpected-exit")
        if len(line) > MAX_FRAME or not line.endswith(b"\n"):
            raise Failure("protocol-error")
        msg = json.loads(line, object_pairs_hook=unique_fields)
        if not isinstance(msg, dict) or ("method" in msg and "id" in msg):
            raise Failure("protocol-error")
        if msg.get("method") == "turn/completed":
            if not self.awaiting or self.completed is not None:
                raise Failure("protocol-error")
            self.completed = msg["params"]
        return msg

    def request(self, method, **params):
        self.seq += 1
        data = {"method": method, "params": params}
        if method != "initialized":
            data["id"] = self.seq
        self.process.stdin.write((json.dumps(data) + "\n").encode())
        self.process.stdin.flush()
        if method == "initialized":
            return {}
        while True:
            msg = self._next()
            if "id" not in msg:
                continue
            if (
                type(msg["id"]) is not int
                or msg["id"] != self.seq
                or "error" in msg
                or not isinstance(msg.get("result"), dict)
            ):
                raise Failure("protocol-error")
            return msg["result"]

    def initialize(self, profile):
        info = self.request(
            "initialize",
            clientInfo={"name": "apcheck", "title": "Acceptance", "version": VERSION},
            capabilities={"experimentalApi": True},
        )
        if Path(info["codexHome"]).resolve(strict=True) != profile.resolve(strict=True):
            raise Failure("unsafe-state")
        self.request("initialized")

    def tools(self):
        result = self.request("mcpServerStatus/list", detail="full")
        if len(result["data"]) != 1 or result.get("nextCursor"):
            raise Failure("tool-unavailable")
        server = result["data"][0]
        tools = server.get("tools")
        if (
            server.get("name") != "apcheck_fixture"
            or not isinstance(tools, dict)
            or set(tools) != {"apcheck_ping"}
            or not isinstance(tools["apcheck_ping"], dict)
            or tools["apcheck_ping"].get("name") != "apcheck_ping"
        ):
            raise Failure("tool-unavailable")

    def seed(self, cwd, count):
        thread = self.request("thread/start", cwd=str(cwd), approvalPolicy="never", sandbox="read-only")
        if thread.get("modelProvider") != "apcheck" or thread.get("model") != "fixture-only":
            raise Failure("unsafe-state")
        tid = thread["thread"]["id"]
        if not isinstance(tid, str) or not tid:
            raise Failure("protocol-error")
        anchors = []
        for index in range(1, count + 1):
            self.awaiting = True
            turn = self.request(
                "turn/start",
                threadId=tid,
                input=[{"type": "text", "text": f"Local fixture question {index}"}],
            )
            while self.completed is None:
                if "id" in self._next():
                    raise Failure("protocol-error")
            done = self.completed
            self.completed = None
            self.awaiting = False
            if (
                done["threadId"] != tid
                or not isinstance(turn["turn"]["id"], str)
                or not turn["turn"]["id"]
                or turn["turn"]["id"] in anchors
                or done["turn"]["id"] != turn["turn"]["id"]
                or done["turn"]["status"] != "completed"
            ):
                raise Failure("protocol-error")
            anchors.append(turn["turn"]["id"])
        return tid, anchors

    def listing(self, ids):
        result = self.request("thread/list", limit=4)
        if (
            len(result["data"]) != len(ids)
            or set(ids) != {row["id"] for row in result["data"]}
            or result.get("nextCursor")
        ):
            raise Failure("history-changed")

    def verify(self, tid, anchors, offset):
        thread = self.request("thread/resume", threadId=tid)["thread"]
        if thread["id"] != tid:
            raise Failure("history-changed")
        remaining = len(anchors)
        cursor = None
        seen: set[str] = set()
        while True:
            page = self.request(
                "thread/turns/list", threadId=tid, limit=PAGE, cursor=cursor, sortDirection="desc"
            )
            if not 0 < len(page["data"]) <= min(remaining, PAGE):
                raise Failure("history-changed")
            for turn in page["data"]:
                _verify_turn(turn, remaining, offset, seen)
                if turn["id"] != anchors[remaining - 1]:
                    raise Failure("history-changed")
                remaining -= 1
            cursor = page.get("nextCursor")
            if not cursor:
                break
        if remaining:
            raise Failure("history-changed")


def _verify_turn(turn, index: int, offset: int, seen: set[str]):
    items = turn["items"]
    if (
        not isinstance(turn.get("id"), str)
        or not turn["id"]
        or turn["id"] in seen
        or turn.get("status") != "completed"
        or [part["type"] for part in items] != ["userMessage", "agentMessage"]
        or len(items[0]["content"]) != 1
        or items[0]["content"][0].get("type") != "text"
        or items[0]["content"][0].get("text") != f"Local fixture question {index}"
        or items[1].get("text") != f"Local answer marker {offset + index}"
    ):
        raise Failure("history-changed")
    seen.add(turn["id"])


@contextmanager
def _server(path: str, root: Path):
    with subprocess.Popen(
        [path, "app-server", "--listen", "stdio://"],
        cwd=root / "work",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        try:
            client = Client(proc)
            client.initialize(root / "CODEX_HOME")
            yield client
        finally:
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.wait(timeout=10)
            except (subprocess.TimeoutExpired, OSError):
                proc.kill()
                raise Failure("cleanup-failed") from None
        if proc.returncode:
            raise Failure("unexpected-exit")


def _configure(root: Path, url: str):
    profile = root / "CODEX_HOME"
    if profile.resolve() != Path(os.environ["CODEX_HOME"]).resolve() or any(profile.iterdir()):
        raise Failure("unsafe-state")
    (root / "work").mkdir()
    # Do not let an operator-specified temporary parent become the test project.
    (root / "work" / ".git").mkdir()
    with (profile / "config.toml").open("x", encoding="utf-8") as file:
        file.write(f"""check_for_update_on_startup=false
model_provider="apcheck"
model="fixture-only"
[model_providers.apcheck]
name="Local diagnostic"
base_url={json.dumps(url)}
wire_api="responses"
[analytics]
enabled=false
[feedback]
enabled=false
[mcp_servers.apcheck_fixture]
command={json.dumps(sys.executable, ensure_ascii=False)}
args=["-I","-B",{json.dumps(str(Path(__file__).with_name("fixture.py")), ensure_ascii=False)}]
required=true
startup_timeout_sec=15
""")


def _version(path: str) -> str:
    proc = subprocess.run(
        [path, "--version"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    match = re.fullmatch(rb"codex-cli ([0-9A-Za-z._+-]{1,99})\s*", proc.stdout)
    if proc.returncode or not match or not VERSION_PATTERN.fullmatch(match[1].decode()):
        raise Failure("unsupported-version")
    return match[1].decode()


def run(plan: Plan, root: Path, mark):
    n = plan.request.turns
    with _fixture(n + 3) as (url, calls):
        _configure(root, url)
        # Even --version can create CODEX_HOME/tmp. Validate the empty home first.
        version = _version(plan.path)
        mark("initialize", version=version)
        if plan.request.version and version != plan.request.version:
            raise Failure("unsupported-version")
        with _server(plan.path, root) as client:
            client.listing([])
            mark("register")
            client.tools()
            mark("seed")
            long_id, long_turns = client.seed(root / "work", n)
            short_id, short_turns = client.seed(root / "work", 3)
            if calls() != n + 3 or long_id == short_id:
                raise Failure("protocol-error")
        for cycle in range(1, plan.request.cycles + 1):
            mark("launch")
            with _server(plan.path, root) as client:
                mark("register")
                client.tools()
                mark("restore")
                client.listing([long_id, short_id])
                client.verify(long_id, long_turns, 0)
                mark("switch")
                client.verify(short_id, short_turns, n)
                mark("return")
                client.verify(long_id, long_turns, 0)
                client.listing([long_id, short_id])
                client.tools()
            mark("cleanup", cycle=cycle)
