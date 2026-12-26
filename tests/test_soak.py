"""Synthetic, disposable probes only. Never invoke an installed plugin or host."""

import json
import sys
import time
from pathlib import Path

import psutil
import pytest

from apcheck import soak
from apcheck.soak import Plan, Samples
from apcheck.soak_report import render

SAMPLE = Path(__file__).resolve().parents[1] / "examples/soak/suite.toml"


def command(tmp_path, script, options=""):
    path = tmp_path / "trusted.toml"
    with path.open("w", encoding="utf-8") as f:
        f.write('[[probe]]\nname="sample"\ncommand=')
        f.write(json.dumps(["{python}", "-I", "-B", "-c", script]))
        f.write("\n" + options)
    return path


def test_execute_is_explicit_and_output_is_fresh(tmp_path):
    path = command(tmp_path, "open('ran','w').close()")
    out = tmp_path / "out"
    args = ["--suite", str(path), "-o", str(out)]
    assert soak.main(args) == 2
    assert not out.exists()
    with pytest.raises(ValueError):
        soak.soak(path, execute=1)
    with pytest.raises(SystemExit):
        soak.main([*args, "--exec"])
    out.mkdir()
    assert soak.main([*args, "--execute"]) == 2
    assert not (tmp_path / "ran").exists()


@pytest.mark.parametrize(
    "plan",
    [
        Plan(jobs=0),
        Plan(jobs=9),
        Plan(rounds=101),
        Plan(seconds=3601),
        Plan(warmup_ms=-1),
        Plan(max_growth_mib=float("nan")),
        Plan(max_growth_mib=-1),
        Plan(max_growth_handles=2.5),
        Plan(recover=1),
        Plan(jobs=4, rounds=100, recover=True),
    ],
)
def test_bounds(plan):
    with pytest.raises(ValueError):
        plan.validate(1)


@pytest.mark.parametrize("data", [b"[" * 1024, b"[[probe]]", b"secret=1", b"\xff", b" " * 131073])
def test_bad_suite(tmp_path, data):
    path = tmp_path / "bad.toml"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        soak.load(path, True)


def test_all_probes_validated_before_first_launch(tmp_path):
    path = command(tmp_path, "open('ran','w').close()")
    path.write_text(
        path.read_text(encoding="utf-8") + '[[probe]]\nname="oops"\ntimeout=true\ncommand=["x"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        soak.soak(path, execute=True)
    assert not (tmp_path / "ran").exists()


def test_growth_uses_medians_and_warmup():
    samples = Samples()
    for i in range(13):
        samples.observe(i / 10, (100 if i == 0 else i) * 1048576, i + 12)
    summary = samples.summary(100)
    assert summary["usable"] == 12
    assert summary["growth_mib"] == summary["growth_handles"] == 8
    assert samples.summary(400)["growth_mib"] is None
    samples.observe(1.3, 1000000, None)
    assert samples.summary(100)["growth_handles"] is None
    for i in range(2, 2000):
        samples.observe(i, 100, i)
    assert len(samples.summary(0)["series_ms_mib_handles"]) <= 49


def test_short_lived_missing_samples_fail_closed(tmp_path):
    path = command(tmp_path, "pass")
    report = soak.soak(path, execute=True, plan=Plan(rounds=1, max_growth_mib=0, recover=True))
    assert report["status"] == "fail"
    assert report["runs"][0]["reason"] == "growth_mib unavailable"
    assert not report["summary"]["retries"]


def test_recovery_keeps_failure_and_no_payload(tmp_path):
    path = command(
        tmp_path,
        """import pathlib,sys
m=pathlib.Path('marker')
if not m.exists():
    m.touch()
    print('secret output', file=sys.stderr)
    sys.exit(7)
""",
    )
    out = tmp_path / "report"
    assert soak.main(["--suite", str(path), "--execute", "--rounds", "1", "--recover", "-o", str(out)]) == 1
    raw = (out / "soak.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert data["status"] == "fail"
    assert data["summary"]["recovered"] == data["summary"]["failed"] == 1
    assert data["runs"][0]["reason"] == "exit 7"
    assert data["runs"][0]["recovery"]["passed"]
    assert "secret output" not in raw + html and "marker" not in raw + html
    assert "独立进程重试成功" in html
    data["runs"][0]["reason"] = "<script>alert(1)</script>"
    assert "<script>" not in render(data)


def test_parallel_mcp_growth(tmp_path):
    # Both processes have an independent handshake and call budget.
    path = tmp_path / "grow.toml"
    fixture = json.dumps(str(SAMPLE.with_name("fixture.py")))
    text = SAMPLE.read_text(encoding="utf-8").replace('"fixture.py"', fixture)
    path.write_text(text.replace('mode = "stable"', 'mode = "grow"'), encoding="utf-8")
    result = soak.soak(path, execute=True, plan=Plan(jobs=2, rounds=1, max_growth_mib=2))
    assert result["status"] == "fail"
    assert result["summary"]["rss_trends"] == 2
    assert [r["worker"] for r in result["runs"]] == [1, 2]
    for run in result["runs"]:
        assert run["metrics"]["calls"] == 24
        assert run["reason"] == "growth_mib exceeded"
        assert run["trend"]["growth_mib"] > 2
    assert "<polyline" in render(result)


def test_deadline_failure_does_not_retry(tmp_path):
    path = command(tmp_path, "import time; time.sleep(20)")
    started = time.monotonic()
    report = soak.soak(path, execute=True, plan=Plan(rounds=3, seconds=1, recover=True))
    assert time.monotonic() - started < 8
    assert report["deadline_exceeded"] and report["status"] == "fail"
    assert report["summary"]["skipped"] == 2
    assert report["summary"]["retries"] == 0


def test_timeout_reaps_sampled_descendant(tmp_path):
    path = command(
        tmp_path,
        """import sys, subprocess, time, pathlib
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(12)"])
pathlib.Path('pid').write_text(str(p.pid),encoding='ascii')
time.sleep(12)
""",
        "timeout=1.5",
    )
    report = soak.soak(path, execute=True, plan=Plan(rounds=1))
    (row,) = report["runs"]
    assert row["reason"] == "timeout"
    assert row["metrics"]["sampled_children"] >= 1
    pid = int((tmp_path / "pid").read_text(encoding="ascii"))
    for _ in range(60):
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        time.sleep(0.05)
    else:
        pytest.fail("child still running after timeout")


def test_no_worker_after_cancellation(tmp_path):
    path = command(tmp_path, "raise RuntimeError('should not run')")
    stop = soak.threading.Event()
    stop.set()
    spec = soak.load(path, True)[0][0]
    run = soak.run_one(spec, tmp_path, cancel=stop)
    assert run["reason"] == "cancelled"


def test_overflow_is_not_replayed(tmp_path):
    path = command(tmp_path, "import sys; sys.stdout.buffer.write(b'x'*9_000_000)")
    report = soak.soak(path, execute=True, plan=Plan(rounds=1, recover=True))
    assert report["runs"][0]["reason"] == "output limit exceeded"
    assert report["summary"]["retries"] == 0


def test_pass_cli(tmp_path):
    out = tmp_path / "pass"
    path = command(tmp_path, f"assert {sys.version_info.major} == 3")
    result = soak.main(["--suite", str(path), "--rounds", "1", "--jobs", "2", "--execute", "-o", str(out)])
    assert result == 0
    data = json.loads((out / "soak.json").read_text(encoding="utf-8"))
    assert data["status"] == "pass" and data["summary"]["completed"] == 2
    assert data["summary"]["rss_trends"] == 0
    assert data["counter"] in ("handles", "fds")
