import json
import os
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from apcheck import Target, assess
from apcheck.cli import main
from apcheck.maintenance import admission

META = {"name": "sample", "version": "1", "main": "./lib/main.js"}


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    root = tmp_path / "resources"
    (root / "app/lib").mkdir(parents=True)
    (root / "app/package.json").write_text(json.dumps(META))
    (root / "app/lib/main.js").write_text("0")
    return root


def report(tmp_path):
    return json.loads((tmp_path / "out/report.json").read_text("utf8"))


def rules(tmp_path):
    return {f["rule"] for f in report(tmp_path)["findings"]}


def args(host, ticket="one", cmd="pass", version="1"):
    root = host.parent
    plan = root / "suite.toml"
    plan.write_text(
        "".join(
            '[[probe]]\nname = "' + name + '"\ncommand = ' + json.dumps(["{python}", "-c", code]) + "\n"
            for name, code in [("install", cmd), ("next", "open('ran','a').write('x')")]
        ),
        encoding="utf8",
    )
    return [
        "--electron",
        str(host),
        "--operation",
        ticket,
        "--expect-version",
        version,
        "--suite",
        str(plan),
        "--execute",
        "-o",
        str(root / "out"),
    ]


def test_once_and_replay(host, tmp_path):
    argv = args(host)
    assert main(argv) == 0
    assert len(report(tmp_path)["probes"]) == 2
    assert main(argv) == 1
    assert rules(tmp_path) == {"UPDATE.REPLAY"}
    assert report(tmp_path)["skipped_probes"] == ["install", "next"]
    assert (tmp_path / "ran").read_text() == "x"
    assert main(args(host, "two")) == 0


def test_preflight_halts_even_with_baseline(host, tmp_path):
    (host / "app").rename(host / "app.old")
    for fake in ("default_app.asar", "app.asar.bak"):
        (host / fake).write_text("not an entry")
    argv = args(host)
    assert main(argv) == 1
    assert rules(tmp_path) == {"UPDATE.ENTRY"}
    assert report(tmp_path)["probes"] == []
    baseline = tmp_path / "prior.json"
    (tmp_path / "out/report.json").rename(baseline)
    assert main([*argv, "--baseline", str(baseline), "--gate", "new"]) == 1
    assert not (tmp_path / "ran").exists()
    (host / "app.old").rename(host / "app")
    assert main(argv) == 0


@pytest.mark.parametrize(
    ("cmd", "version", "rule"),
    [
        ("raise SystemExit(2)", "1", "RUN.FAIL"),
        ("import os;os.rename('resources/app','resources/old')", "1", "UPDATE.ENTRY"),
        ("pass", "2", "UPDATE.VERSION"),
        (
            "import json;json.dump(dict(name='unexpected',version='1',main='lib/main.js'),"
            "open('resources/app/package.json','w'))",
            "1",
            "UPDATE.IDENTITY",
        ),
    ],
)
def test_failure_never_runs_next(host, tmp_path, cmd, version, rule):
    assert main(args(host, cmd=cmd, version=version)) == 1
    assert rule in rules(tmp_path)
    assert report(tmp_path)["skipped_probes"] == ["next"]
    assert not (tmp_path / "ran").exists()
    assert main(args(host, "two")) == 1
    assert "UPDATE.PENDING" in rules(tmp_path)


def test_recovery(host, tmp_path):
    assert main(args(host, cmd="raise SystemExit(4)")) == 1
    argv = ["--electron", str(host), "-o", str(tmp_path / "out"), "--resolve"]
    assert main(argv[:-1]) == 1
    assert rules(tmp_path) == {"UPDATE.PENDING"}
    manifest = host / "app/package.json"
    manifest.write_text(json.dumps(dict(META, name="another")))
    assert main([*argv, "one", "--expect-version", "1"]) == 1
    assert "UPDATE.IDENTITY" in rules(tmp_path)
    manifest.write_text(json.dumps(META))
    assert main([*argv, "wrong", "--expect-version", "1"]) == 1
    assert "UPDATE.TICKET" in rules(tmp_path)
    assert main([*argv, "one", "--expect-version", "2"]) == 1
    assert main(args(host, "two")) == 1
    assert main([*argv, "one", "--expect-version", "1"]) == 0
    assert main(args(host)) == 1
    assert "UPDATE.REPLAY" in rules(tmp_path)
    assert main(args(host, "two")) == 0


def child(host, code):
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    subprocess.run(
        [sys.executable, "-c", code, str(host)], check=True, env=env, timeout=15, cwd=host.parent
    )


def test_cross_process(host, tmp_path):
    argv = args(host, "competing")
    with admission(host, "a"):
        child(
            host,
            """import sys
from pathlib import Path
from apcheck.cli import main
from apcheck.maintenance import admission
with admission(Path('different'), 'b'):
    assert main(['--electron', sys.argv[1], '--operation', 'competing', '--expect-version','1',
                 '--suite','suite.toml','--execute','-o','out']) == 1
""",
        )
        assert "UPDATE.BUSY" in rules(tmp_path)
        assert main(argv) == 1
        assert "UPDATE.BUSY" in rules(tmp_path)
    assert not (tmp_path / "ran").exists()
    assert main(argv) == 0


def test_crash_latches(host, tmp_path):
    child(
        host,
        """import sys,os
from pathlib import Path
from apcheck.maintenance import admission
with admission(Path(sys.argv[1]),'lost') as (begin,finish,identity):
    begin("sample")
    os._exit(0)
""",
    )
    assert main(args(host)) == 1
    assert rules(tmp_path) == {"UPDATE.PENDING"}


@pytest.mark.parametrize("entry", ["../outside", "/absolute", "C:\\escape", "", "no.js", 1])
def test_bad_entry(host, entry):
    (host / "app/package.json").write_text(json.dumps(dict(META, main=entry)))
    assert assess([Target(host, host="electron")])["status"] == "fail"


def test_asar(host):
    data = json.dumps(META).encode()
    files = {
        "package.json": {"size": len(data), "offset": "0"},
        "lib": {"files": {"main.js": {"size": 1, "offset": str(len(data))}}},
    }

    def pack():
        s = json.dumps(dict(files=files)).encode()
        pad = s + b"\0" * (-len(s) % 4)
        return struct.pack("<4I", 4, len(pad) + 8, len(pad) + 4, len(s)) + pad + data

    path = host / "app.asar"
    target = Target(host, host="electron")
    for bad in (b"", b"bad", pack(), struct.pack("<4I", 4, 2**30, 0, 0)):
        path.write_bytes(bad)
        assert assess([target])["status"] == "fail"
    path.write_bytes(pack() + b"0")
    assert assess([target])["inventory"][0]["signals"] == {"app.asar": 1}
    files["lib"]["files"]["main.js"]["unpacked"] = True
    path.write_bytes(pack())
    assert assess([target])["status"] == "fail"
    (host / "app.asar.unpacked/lib").mkdir(parents=True)
    (host / "app.asar.unpacked/lib/main.js").write_bytes(b"0")
    assert assess([target])["status"] == "pass"


def test_incident(tmp_path):
    log = tmp_path / "update.log"
    log.write_text("""[23:24:24] installer exit code: 0
[23:39:51] apply exit code: 0
[00:00:38] apply exit code: 2
[00:00:39] running installer: private-location
[00:00:41] started DSH after maintenance
[00:01:30] installer exit code: 2
[00:01:33] app.asar missing after install
""")
    out = tmp_path / "out"
    assert main(["--update-log", str(log), "-o", str(out)]) == 1
    assert [f["line"] for f in report(tmp_path)["findings"]] == [3, 5, 5, 6, 7]
    assert rules(tmp_path) == {"UPDATE.EXIT", "UPDATE.OVERLAP", "UPDATE.RESTART", "UPDATE.MISSING"}
    assert ET.parse(out / "junit.xml").getroot().get("failures") == "1"
    assert len(json.loads((out / "report.sarif").read_text("utf8"))["runs"][0]["results"]) == 5
    assert all("private-location" not in p.read_text("utf8") for p in out.iterdir())
    log.write_text("[12:00:00] running installer: abc\n")
    assert main(["--update-log", str(log), "-o", str(out)]) == 1
    assert "UPDATE.INCOMPLETE" in rules(tmp_path)


def test_bad_args(host, tmp_path):
    argv = args(host)
    assert main(argv[2:]) == 2
    assert main(argv[:2] + argv[4:]) == 2
    assert main(argv[:4] + argv[6:]) == 2
    assert main(argv[:6]) == 2
    assert main(args(host, "../invalid")) == 2
    assert not (tmp_path / "ran").exists()


def test_scheduled_tasks(host, tmp_path, monkeypatch):
    rows = [
        dict(name="DSHInstall", state="Ready", scheduled=False, last="2026-01-01T23:59:00"),
        dict(name="DSHRestart", state="Ready", scheduled=False, last="2026-01-01T23:59:00"),
        dict(name="DSHUpdate", state="Disabled", scheduled=True, last=""),
    ]
    monkeypatch.setattr("apcheck.cli.snapshot", lambda: rows)
    argv = [*args(host), "--dsh-tasks"]
    rows[0]["scheduled"] = True
    rows[1]["state"] = "Running"
    assert main(argv) == 1
    assert rules(tmp_path) == {"UPDATE.TASK_ACTIVE", "UPDATE.TASK_PENDING"}
    assert report(tmp_path)["probes"] == []
    assert not (tmp_path / "ran").exists()
    rows[0]["scheduled"] = False
    rows[1]["state"] = "Ready"
    assert main(argv) == 0
    assert report(tmp_path)["inventory"][0]["signals"]["历史同秒启动组数"] == 1


def test_scheduler_unavailable_is_not_a_pass(host, tmp_path, monkeypatch):
    def unavailable():
        raise ValueError("unavailable")

    monkeypatch.setattr("apcheck.cli.snapshot", unavailable)
    assert main([*args(host), "--dsh-tasks"]) == 2
    assert not (tmp_path / "ran").exists()


def test_scheduled_between_steps(host, tmp_path, monkeypatch):
    rows = iter([[], [dict(name="DSHInstall", state="Queued", last="", scheduled=False)]])
    monkeypatch.setattr("apcheck.cli.snapshot", lambda: next(rows))
    assert main([*args(host), "--dsh-tasks"]) == 1
    assert report(tmp_path)["skipped_probes"] == ["next"]
    assert not (tmp_path / "ran").exists()
