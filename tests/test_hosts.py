from __future__ import annotations

import io
import json
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from apcheck import dsh_web, host_plan, hosts, isolation
from apcheck.host_plan import Plan, Request, discover, settings
from apcheck.isolation import Failure


def plan(host="codex", reason="ready"):
    return Plan(
        Request(host),
        "/private/executable",
        "",
        "unknown" if host == "codex" else "0.3.0-rc.3",
        reason,
        "b" * 64,
        "a" * 64,
    )


def test_executable_override_requires_one_host_and_no_config(tmp_path):
    local = str(tmp_path / "codex.exe")
    assert settings(None, ["codex"], executable=local) == [Request("codex", executable=local)]
    for selected in (None, [], ["dsh", "codex"]):
        with pytest.raises(ValueError):
            settings(None, selected, executable=local)
    with pytest.raises(ValueError):
        settings(tmp_path / "unread.toml", ["codex"], executable=local)
    with pytest.raises(ValueError):
        settings(None, ["codex"], executable="./codex")


def test_load_budget_and_selection(tmp_path):
    p = tmp_path / "profile"
    p.write_text(
        'turns=100\ncycles=3\n[codex]\nversion="0.180.0-alpha.5.1"\nturns=200\ntrack=["module.js","sub/extra.mjs"]\n'
    )
    dsh, codex = settings(p)
    assert dsh.turns == 100 and codex.turns == 200 and dsh.cycles == codex.cycles == 3
    assert settings(p, ["codex"]) == [codex]
    assert codex.track == ("module.js", "sub/extra.mjs")
    p.write_text('hosts=["dsh"]')
    with pytest.raises(ValueError):
        settings(p, ["codex"])


@pytest.mark.parametrize(
    "body",
    [
        "hosts=[]",
        'hosts="dsh"',
        'hosts=["dsh","dsh"]',
        "hosts=[{}]",
        'hosts=["unsupported"]',
        'executable="foo"',
        "cycles=true",
        "turns=16",
        "timeout_s=2",
        '[codex]\nversion=["A"]',
        '[dsh]\nversion="1.0 secret"',
        '[codex]\ncommand="unsafe"',
        '[codex]\nbrowser="a"',
        '[dsh]\nexecutable="./bin"',
        '[dsh]\nexecutable="//remote/share/bin"',
        "[dsh]\nbrowser=1",
        '[codex]\ntrack=["../bin"]',
        '[dsh]\ntrack=["module.js:stream"]',
        '[dsh]\ntrack=["D:/absolute"]',
        '[dsh]\ntrack={"a"=1}',
        "#" + (" " * 65536),
    ],
    ids=lambda s: s[:28],
)
def test_bad_profiles(tmp_path, body):
    p = tmp_path / "profile"
    p.write_text(body)
    with pytest.raises(ValueError):
        settings(p)


def test_no_execution_or_path_lookup_in_plan(tmp_path, monkeypatch):
    exe = tmp_path / "codex.exe"
    exe.write_bytes(b"not run")
    exe.chmod(0o700)
    lib = tmp_path / "helper.js"
    lib.write_text("first")
    req = Request("codex", str(exe), track=("helper.js",))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("executed"))
    monkeypatch.setenv("PATH", str(tmp_path))
    first = discover(req)
    assert first.ready and discover(req) == first
    assert discover(Request("codex")).path != str(exe)
    lib.write_text("second")
    assert discover(req).fingerprint != first.fingerprint
    exe.write_bytes(b"")
    assert discover(req).reason == "invalid-installation"
    assert discover(Request("codex", str(tmp_path / "absent"))).reason == "not-found"
    with pytest.raises(host_plan.Unavailable, match="multiple-installations"):
        host_plan._choose([exe, lib])


def test_redirected_file(tmp_path):
    f = tmp_path / "real"
    f.write_bytes(b"1")
    link = tmp_path / "link"
    try:
        link.symlink_to(f)
    except OSError:
        pytest.skip("symlink permission")
    with pytest.raises(ValueError):
        host_plan._file_sha(link)


def test_mixed_report_is_incomplete_and_local(monkeypatch):
    plans = [plan("dsh", "not-found"), plan()]
    draft = hosts.report(plans, None)
    assert draft["status"] == "planned" and draft["summary"]["skipped"] == 1
    assert "/private" not in json.dumps(draft)
    monkeypatch.setattr(hosts, "discover", lambda req: plans[1])
    monkeypatch.setattr(hosts, "supervise", lambda p: ("complete", "verified", "1.2", 2))
    live = hosts.report(plans, draft["plan_sha256"])
    assert live["status"] == "incomplete"
    assert live["summary"] == dict(planned=2, completed=1, passed=1, failed=0, skipped=1)
    assert live["runs"][1]["completed_cycles"] == 2
    assert [r["status"] for r in live["runs"]] == ["skipped", "pass"]


def test_wrong_approval_never_reaches_a_driver(monkeypatch):
    monkeypatch.setattr(hosts, "supervise", lambda plan: pytest.fail("started"))
    report = hosts.report([plan()], "0" * 64)
    assert report["status"] == "fail" and report["runs"][0]["reason"] == "plan-changed"


@pytest.mark.parametrize("after", [False, True])
def test_drift_before_or_after(monkeypatch, after):
    p = plan()
    changed = Plan(p.request, p.path, p.browser, p.version, p.reason, "a" * 64, "c" * 64)
    checks = iter([p, changed] if after else [changed])
    monkeypatch.setattr(hosts, "discover", lambda _: next(checks))

    def run(_):
        assert after
        return ("complete", "verified", "1", 2)

    monkeypatch.setattr(hosts, "supervise", run)
    report = hosts.report([p], hosts.report([p], None)["plan_sha256"])
    assert report["status"] == "fail" and report["runs"][0]["reason"] == "plan-changed"


def test_cleanup_failure_overrides_pass(monkeypatch):
    p = plan()
    monkeypatch.setattr(hosts, "discover", lambda _: p)

    def failed(_):
        raise Failure("cleanup-failed")

    monkeypatch.setattr(hosts, "supervise", failed)
    r = hosts.report([p], hosts.report([p], None)["plan_sha256"])
    assert r["status"] == "fail" and r["runs"][0]["phase"] == "cleanup"


def test_progress_protocol():
    events = [dict(phase="initialize", version="0.2"), dict(phase="register"), dict(phase="seed")]
    for cycle in (1, 2):
        events.extend(dict(phase=phase) for phase in ("launch", "register", "restore", "switch", "return"))
        events.append(dict(phase="cleanup", cycle=cycle))
    events.append(dict(phase="complete", reason="verified"))

    def result(rows, code=0, timed_out=False):
        return hosts._result(b"\n".join(json.dumps(r).encode() for r in rows), code, plan(), timed_out)

    assert result(events) == ("complete", "verified", "0.2", 2)
    assert result(events, 1)[1] == "unexpected-exit"
    assert result(events, 0, True)[1] == "timeout"
    assert result(events[:2] + events[-1:])[1] == "protocol-error"
    assert result([e for e in events if e["phase"] != "switch"])[1] == "protocol-error"
    assert result([{"reason": "unsafe-state"}], 1)[1] == "unsafe-state"
    for extra in (
        {"cycle": 2},
        {"version": "0.2 private"},
        {"phase": "url"},
        {"reason": "private"},
        {"cmd": "x"},
        None,
    ):
        with pytest.raises(Failure, match="protocol-error"):
            result([extra])
    for raw in (
        b"partial",
        b" " * 40000,
        b'{"reason":"timeout","reason":"verified"}',
        b'{"version":"123"}',
        b'{"phase":"cleanup"}',
        b'{"phase":"initialize"}',
        b'{"phase":"cleanup","cycle":1}\n{"phase":"cleanup","cycle":2}\n{"phase":"cleanup","cycle":3}',
    ):
        with pytest.raises(Failure, match="protocol-error"):
            hosts._result(raw, 0, plan(), False)


def test_cli_no_overwrite_no_paths_or_incomplete_success(tmp_path, monkeypatch, capsys):
    from xml.etree import ElementTree as ET

    monkeypatch.setattr(hosts, "discover", lambda req: plan(req.host, "not-found"))
    folder = tmp_path / "first"
    assert hosts.main(["--output", str(folder)]) == 0
    captured = capsys.readouterr()
    assert "/private" not in captured.out
    path = folder / "hosts.json"
    raw = path.read_bytes()
    fingerprint = json.loads(raw)["plan_sha256"]
    suite = ET.parse(folder / "junit.xml").getroot()
    assert suite.get("tests") == "2" and suite.get("skipped") == "2" and suite.get("failures") == "0"
    assert all(c.find("skipped") is not None for c in suite)
    assert hosts.main(["--output", str(folder)]) == 2 and path.read_bytes() == raw
    assert hosts.main(["--approve", fingerprint, "--output", str(tmp_path / "run")]) == 1
    with pytest.raises(SystemExit):
        hosts.main(["--approve", fingerprint])


def test_web_bundle_fingerprint(tmp_path):
    with pytest.raises(host_plan.Unavailable):
        host_plan._web_assets(tmp_path)
    js = tmp_path / "index.js"
    js.write_bytes(b"first")
    (tmp_path / "index.css").write_bytes(b"style")
    first = host_plan._web_assets(tmp_path)
    js.write_bytes(b"second")
    assert len(first) == 2 and host_plan._web_assets(tmp_path) != first


def test_sandbox_does_not_inherit_secrets_or_use_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "unexpected")
    monkeypatch.setenv("NODE_OPTIONS", "bad")
    with isolation.sandbox() as folder:
        env = isolation.environment(folder)
        assert not env.keys() & {
            "OPENAI_API_KEY",
            "NODE_OPTIONS",
            "PYTHONPATH",
            "GIT_CONFIG",
            "SSH_AUTH_SOCK",
        }
        for k in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP", "CODEX_HOME"):
            assert Path(env[k]).is_relative_to(folder) and Path(env[k]).is_dir()
        assert folder.parent == tmp_path.resolve()
    assert not folder.exists()
    monkeypatch.setenv("TMPDIR", ".")
    with pytest.raises(Failure):
        with isolation.sandbox():
            pytest.fail("accepted a relative workspace")


def test_owned_worker_and_grandchild_stop_on_timeout(tmp_path):
    script = """import subprocess,sys,time
sys.stdin.readline()
p=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(20)'])
print(p.pid,flush=True)
time.sleep(20)
"""
    with (tmp_path / "out").open("x+b") as output:
        with isolation.owned_worker(
            [sys.executable, "-I", "-c", script], tmp_path, isolation.environment(tmp_path), output
        ) as p:
            with pytest.raises(subprocess.TimeoutExpired):
                p.communicate(input=b"go\n", timeout=2)
        assert p.poll() is not None
        output.seek(0)
        pid = int(output.read(30))
    for _ in range(40):
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        time.sleep(0.05)
    else:
        pytest.fail("stray worker descendant")


def test_real_supervision_rejects_non_host_without_reading_user_files(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    p = discover(Request("codex", str(Path(sys.executable).resolve())))
    assert p.ready
    assert hosts.supervise(p)[1] == "unsupported-version"
    assert not list(tmp_path.iterdir())


def test_web_history_preserves_the_loaded_suffix():
    rows = []
    for i in range(1, 129):
        rows.append((str(i), "user", f"Local fixture 128 question {i}"))
        rows.append((str(i), "assistant-step", f"Local answer 128 marker {i}"))
    assert dsh_web._segment(rows[-50:], 128) == 104
    assert dsh_web._segment(rows, 128) == 1
    for altered in (
        [],
        rows[:4] + rows[6:],
        rows[:4] + rows[3:],
        rows[:4] + rows[6:8] + rows[4:6] + rows[8:],
        rows + rows[-2:],
        rows[:-1],
        rows[1:],
        rows[:5] + [("3", "assistant-step", "Local answer 3 marker 3")] + rows[6:],
        rows[:4] + [("2", "user", "Local fixture 128 question 3")] + rows[5:],
        rows[:5] + [("3", "assistant-step", "Local answer 128 marker 3 extra")] + rows[6:],
    ):
        with pytest.raises(Failure, match="history-changed"):
            dsh_web._segment(altered, 128)


def test_web_address_is_bounded_and_exact():
    import threading

    found = []
    ready = threading.Event()
    dsh_web._observe(
        io.BytesIO(b"https://example.org/page\nhttp://127.0.0.1:8123/local-only\n"), found, ready
    )
    assert ready.is_set() and found == ["http://127.0.0.1:8123/local-only"]
    for url in (
        "http://127.0.0.1.example.org:8000/x",
        "https://127.0.0.1:8000/a",
        "http://u@127.0.0.1:8000/",
    ):
        with pytest.raises(Failure, match="unsafe-state"):
            dsh_web._exercise(None, url, 128, None, None)
    from unittest.mock import Mock

    page = Mock()
    dsh_web._row(page, 3)
    page.get_by_text.assert_called_once_with("APCheck sample 3", exact=True)
    page.get_by_role.return_value.filter.assert_called_once_with(has=page.get_by_text.return_value)
