"""Only synthetic process identities are used for successful paths."""

import json
import sys
import time
from pathlib import Path

import psutil
import pytest

from apcheck import collector
from apcheck.compatibility import Compatibility
from apcheck.core import Target, assess


@pytest.fixture
def plugin(tmp_path):
    p = tmp_path / "fake"
    p.mkdir()
    (p / "package.json").write_text('{"name":"fake","version":"1.0","main":"index.js"}')
    (p / "index.js").write_text("export const value = 5")
    return p


@pytest.fixture
def recorder(monkeypatch, plugin):
    class Proc:
        alive = {10}
        times = {10: time.time() - 10}

        def __init__(self, pid):
            self.pid = pid

        def is_running(self):
            return self.pid in self.alive

        def create_time(self):
            return self.times[self.pid]

        def exe(self):
            return sys.executable

    monkeypatch.setattr(psutil, "Process", Proc)
    obj = collector.Collector(plugin, "fixture", "1.0", Path(sys.executable))
    obj.observe(event("before"))
    Proc.alive = {20}
    Proc.times[20] = time.time() + 0.1
    return obj


def event(phase, **options):
    row = dict(phase=phase, pid=10 if phase == "before" else 20, thread="sensitive-id")
    if phase == "away":
        row["thread"] = "elsewhere"
    else:
        row.update(
            last="private reply", turns=105, input_editable=True, sidebar_present=True, no_errors=True
        )
    if phase == "returned":
        row.update(plugin_loaded=True, tools_ready=True, no_message=True)
    row.update(options)
    return row


@pytest.mark.parametrize(
    "stage,options,expected",
    [
        ("loaded", {}, "pass"),
        ("loaded", {"input_editable": False}, "fail"),
        ("loaded", {"last": "changed"}, "fail"),
        ("away", {"thread": "sensitive-id"}, "fail"),
        ("returned", {"turns": 106}, "fail"),
        ("returned", {"tools_ready": False}, "fail"),
        ("returned", {"plugin_loaded": False}, "fail"),
        ("returned", {"sidebar_present": False}, "fail"),
        ("returned", {"no_message": False}, "fail"),
        ("returned", {"no_errors": False}, "fail"),
    ],
)
def test_gate(recorder, stage, options, expected, tmp_path, plugin):
    for phase in ("loaded", "away", "returned"):
        row = recorder.observe(event(phase, **(options if phase == stage else {})))
    report = json.dumps({"schema": 1, "records": [row]})
    for value in ("private reply", "sensitive-id", "elsewhere", "changed"):
        assert value not in report
    out = tmp_path / "synthetic.json"
    out.write_text(report)
    policy = Compatibility.load(out, ["fixture@1.0"], 7)
    assert assess([Target(plugin)], compatibility=policy)["status"] == expected
    with pytest.raises(ValueError):
        recorder.observe(event("returned"))


@pytest.mark.parametrize("bad", ["wrong-order", "running", "old-start", "change", "invalid-type"])
def test_failed_capture_is_terminal(recorder, bad, plugin):
    row = event("loaded")
    if bad == "wrong-order":
        row = event("returned")
    if bad == "running":
        psutil.Process.alive.add(10)
    if bad == "old-start":
        psutil.Process.times[20] = recorder.started - 2
    if bad == "change":
        (plugin / "style.css").write_text("body{}")
    if bad == "invalid-type":
        row["sidebar_present"] = 1
    with pytest.raises(ValueError):
        recorder.observe(row)
    with pytest.raises(ValueError):
        recorder.observe(event("loaded"))
    assert not recorder.incomplete()["checks"]["no_errors"]


def test_incomplete_pipe(plugin, tmp_path, monkeypatch, capsys):
    import io

    out = tmp_path / "failure.json"
    args = [str(plugin), "--host", "fixture@1.0", "--exe", sys.executable, "--out", str(out)]
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"private":"not-in-log"}\n')))
    assert collector.main(args) == 1
    assert "not-in-log" not in out.read_text() + capsys.readouterr().err
    assert "trace" not in json.loads(out.read_text())["records"][0]
    with pytest.raises(SystemExit):
        collector.main(args)
