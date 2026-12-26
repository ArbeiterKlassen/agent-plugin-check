from __future__ import annotations

import http.client
import io
import json
import subprocess
import sys
import tomllib
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, call
from urllib.parse import urlsplit

import pytest

from apcheck import codex_stdio as codex
from apcheck import fixture
from apcheck.host_plan import Plan, Request
from apcheck.isolation import Failure


def _client(*frames):
    raw = b"".join((json.dumps(x) + "\n").encode() for x in frames)
    return codex.Client(SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(raw)))


def _turn(index, offset=0):
    return {
        "id": str(index),
        "status": "completed",
        "items": [
            {
                "type": "userMessage",
                "content": [{"type": "text", "text": f"Local fixture question {index}"}],
            },
            {"type": "agentMessage", "text": f"Local answer marker {offset + index}"},
        ],
    }


def test_only_loopback_response_and_no_reflection():
    with codex._fixture(1) as (url, calls):
        parts = urlsplit(url)
        assert parts.hostname == "127.0.0.1"

        def post(path, headers=None):
            client = http.client.HTTPConnection(parts.hostname, parts.port, timeout=4)
            try:
                client.request("POST", path, body=b"do-not-echo", headers=headers or {})
                res = client.getresponse()
                return res.status, res.read()
            finally:
                client.close()

        route = parts.path + "/responses"
        assert post("/v1/responses")[0] == 404
        assert post(route, {"Authorization": "unexpected"})[0] == 400
        assert not calls()
        status, body = post(route)
        assert status == 200 and b"do-not-echo" not in body and b"Local answer marker 1" in body
        assert calls() == 1 and post(route)[0] == 404


@pytest.mark.parametrize(
    "message",
    [
        {},
        [],
        {"method": "permission", "id": 1},
        {"id": 1, "error": {}},
        {"id": True, "result": {}},
        {"id": 2, "result": {}},
        {"id": 1, "result": []},
    ],
)
def test_unexpected_frames_are_not_acknowledged(message):
    peer = _client(message)
    with pytest.raises(Failure):
        peer.request("thread/list")
    assert len(peer.process.stdin.getvalue().splitlines()) == 1


def test_max_frame_and_unexpected_exit():
    for frame in (b"", b"{}", b"a" * (codex.MAX_FRAME + 1)):
        peer = _client()
        peer.process.stdout = io.BytesIO(frame)
        with pytest.raises(Failure):
            peer.request("thread/list")


def test_initialization_and_tools(tmp_path):
    peer = _client(
        {"id": 1, "result": {"codexHome": str(tmp_path)}},
        {"method": "ignored"},
        {
            "id": 3,
            "result": {
                "data": [{"name": "apcheck_fixture", "tools": {"apcheck_ping": {"name": "apcheck_ping"}}}]
            },
        },
    )
    peer.initialize(tmp_path)
    peer.tools()
    for data in (
        [],
        [{"name": "apcheck_fixture", "tools": {}}],
        [{"name": "apcheck_fixture", "tools": {"apcheck_ping": None}}],
        [{"name": "apcheck_fixture", "tools": ["apcheck_ping"]}],
        [{"name": "apcheck_fixture", "tools": {"apcheck_ping": {"name": "other"}}}],
        [{}, {}],
    ):
        with pytest.raises(Failure, match="tool-unavailable"):
            _client({"id": 1, "result": {"data": data}}).tools()
    with pytest.raises(Failure, match="unsafe-state"):
        _client({"id": 1, "result": {"codexHome": str(tmp_path.parent)}}).initialize(tmp_path)


def test_wrong_profile_never_creates_work_or_config(tmp_path, monkeypatch):
    folder = tmp_path / "CODEX_HOME"
    folder.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    with pytest.raises(Failure):
        codex._configure(tmp_path, "http://127.0.0.1:9")
    assert not (tmp_path / "work").exists()
    monkeypatch.setenv("CODEX_HOME", str(folder))
    marker = folder / "existing"
    marker.write_bytes(b"untouched")
    with pytest.raises(Failure):
        codex._configure(tmp_path, "http://127.0.0.1:9")
    assert marker.read_bytes() == b"untouched"


def test_config_does_not_inherit_credentials(tmp_path, monkeypatch):
    folder = tmp_path / "CODEX_HOME"
    folder.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(folder))
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-canary")
    with codex._fixture(1) as (url, _):
        codex._configure(tmp_path, url)
        settings = tomllib.loads((folder / "config.toml").read_text(encoding="utf-8"))
        assert settings["model_provider"] == "apcheck"
        assert settings["model_providers"]["apcheck"]["base_url"] == url
        assert list(settings["mcp_servers"]) == ["apcheck_fixture"]
        assert "synthetic-canary" not in str(settings)


def test_seed_requires_the_local_provider_and_completed_turn():
    start = {
        "id": 1,
        "result": {"thread": {"id": "a"}, "model": "fixture-only", "modelProvider": "apcheck"},
    }
    created = {"id": 2, "result": {"turn": {"id": "id"}}}
    completed = {
        "method": "turn/completed",
        "params": {"threadId": "a", "turn": {"id": "id", "status": "completed"}},
    }
    for frames in ((created, completed), (completed, created)):
        peer = _client(start, *frames)
        assert peer.seed(".", 1) == ("a", ["id"])
    with pytest.raises(Failure, match="protocol-error"):
        _client(completed, start, created).seed(".", 1)
    with pytest.raises(Failure, match="protocol-error"):
        _client(
            start,
            {"id": 2, "result": {"turn": {"id": True}}},
            {
                "method": "turn/completed",
                "params": {"threadId": "a", "turn": {"id": True, "status": "completed"}},
            },
        ).seed(".", 1)
    completed["params"]["threadId"] = "other"
    with pytest.raises(Failure, match="protocol-error"):
        _client(start, created, completed).seed(".", 1)
    start["result"]["modelProvider"] = "unexpected"
    peer = _client(start)
    with pytest.raises(Failure, match="unsafe-state"):
        peer.seed(".", 1)
    assert b"turn/start" not in peer.process.stdin.getvalue()


def test_check_all_pages_and_middle_turn():
    turns = [_turn(i, 100) for i in range(35, 0, -1)]

    def read(items):
        peer = _client(
            {"id": 1, "result": {"thread": {"id": "T"}}},
            {"id": 2, "result": {"data": items[:32], "nextCursor": "more"}},
            {"id": 3, "result": {"data": items[32:]}},
        )
        peer.verify("T", [str(i) for i in range(1, 36)], 100)

    read(turns)
    with pytest.raises(Failure, match="history-changed"):
        read([dict(t, id="other" + t["id"]) for t in turns])
    with pytest.raises(Failure, match="history-changed"):
        read(turns[:-1])
    turns[11]["id"] = turns[10]["id"]
    with pytest.raises(Failure, match="history-changed"):
        read(turns)
    turns[11] = _turn(24, 100)
    turns[15]["items"][0]["content"][0]["text"] = "wrong history"
    with pytest.raises(Failure, match="history-changed"):
        read(turns)


def test_listing_and_resume_check_continuity():
    _client({"id": 1, "result": {"data": [{"id": "a"}, {"id": "b"}]}}).listing(["b", "a"])
    for value in ({"data": [{"id": "b"}]}, {"data": [{"id": "a"}, {"id": "b"}], "nextCursor": "x"}):
        with pytest.raises(Failure):
            _client({"id": 1, "result": value}).listing(["a", "b"])
    with pytest.raises(Failure):
        _client({"id": 1, "result": {"thread": {"id": "other"}}}).verify("T", ["1"], 0)


def test_driver_lifecycle(monkeypatch, tmp_path):
    root = tmp_path
    folder = root / "CODEX_HOME"
    folder.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(folder))
    monkeypatch.setattr(codex, "_version", lambda path: "1.2")
    clients = [Mock(), Mock(), Mock()]
    clients[0].seed.side_effect = [("long", ["a"] * 128), ("short", ["b"] * 3)]
    pool = iter(clients)

    @contextmanager
    def server(path, root):
        yield next(pool)

    @contextmanager
    def fixture(n):
        yield "http://127.0.0.1:9", lambda: n

    monkeypatch.setattr(codex, "_server", server)
    monkeypatch.setattr(codex, "_fixture", fixture)
    plan = Plan(Request("codex"), "exe", "", "unknown", "ready", "x", "y")
    mark = Mock()
    codex.run(plan, root, mark)
    assert mark.call_args_list[-1] == call("cleanup", cycle=2)
    for client in clients[1:]:
        assert client.verify.call_args_list == [
            call("long", ["a"] * 128, 0),
            call("short", ["b"] * 3, 128),
            call("long", ["a"] * 128, 0),
        ]
        assert client.listing.call_count == 2 and client.tools.call_count == 2


def test_inert_fixture_no_actions():
    messages = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "mock"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call"},
        {"id": 4, "method": "ping"},
    ]
    p = subprocess.run(
        [sys.executable, "-I", "-B", fixture.__file__],
        input=b"".join((json.dumps(r) + "\n").encode() for r in messages),
        capture_output=True,
        check=True,
        timeout=10,
    )
    init, tools, action, ping = map(json.loads, p.stdout.splitlines())
    assert init["result"]["protocolVersion"] == "mock"
    assert tools["result"]["tools"][0]["name"] == "apcheck_ping"
    assert action["error"]["code"] == -32601 and ping["result"] == {}
