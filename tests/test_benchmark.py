"""Synthetic reports for deterministic policy tests. No host is launched."""

import json
import uuid
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from apcheck import benchmark as bench
from apcheck.benchmark import Measurement, Policy, Rule, compare
from apcheck.soak import Plan


def measure(*values):
    rows = [
        dict(
            name="test",
            passed=True,
            worker=1,
            cycle=i + 1,
            metrics={"duration_ms": v, "sampled_rss_mib": 10.25},
            trend={"growth_handles": None},
        )
        for i, v in enumerate(values)
    ]
    n = len(rows)
    report = dict(
        schema="apcheck.soak/1",
        status="pass",
        version="1",
        started_utc="2026-01-01T00:00:00Z",
        counter="fds",
        suite_sha256="b" * 64,
        plan=asdict(Plan(rounds=n)),
        runs=rows,
        interrupted=False,
        deadline_exceeded=False,
        summary=dict(planned=n, completed=n, failed=0, skipped=0, retries=0, recovered=0),
    )
    return Measurement("lab-a", "one", "build-1", "c" * 64, "d" * 64, uuid.uuid4().hex, report)


def test_empty_and_too_short_are_never_pass():
    a = measure(1, 2, 3)
    b = measure(1, 2, 3, 4, 5)
    assert compare(a)["status"] == "insufficient"
    assert compare(b)["status"] == "baseline"
    assert compare(b, a)["status"] == "insufficient"
    assert compare(b, measure(1, 2, 3, 4, 5), Policy(discard_rounds=5))["status"] == "insufficient"
    with pytest.raises(ValueError):
        Policy(())
    with pytest.raises(ValueError):
        Policy((Rule("duration_ms", 1, 1), Rule("duration_ms", 4, 2)))


def test_median_warmup_and_boundary():
    baseline = measure(999, 100, 100, 100, 100, 100)
    candidate = replace(measure(1, 125, 125, 125, 125, 125), revision="build-2")
    policy = Policy(discard_rounds=1)
    report = compare(candidate, baseline, policy)
    assert report["status"] == "pass"
    (row,) = report["comparisons"]
    assert row["baseline_samples"] == row["samples"] == 5
    assert row["delta"] == row["tolerance"] == 25
    assert compare(measure(1, 126, 126, 126, 126, 126), baseline, policy)["status"] == "regression"


def test_rejudge_mad_absolute_and_tail():
    a = measure(5, 5, 10, 15, 20)
    b = measure(20, 20, 20, 20, 100)
    result = compare(
        b, a, Policy((Rule("duration_ms", 0, 1, mad_factor=2), Rule("duration_ms", 0, 1, statistic="p95")))
    )
    assert result["status"] == "regression"
    median, p95 = result["comparisons"]
    assert median["status"] == "pass" and median["tolerance"] == 10
    assert p95["status"] == "regression" and p95["delta"] == 80
    assert result["summary"]["regressions"] == 1


@pytest.mark.parametrize("value", [None, False, True, "1", -1, float("inf"), float("nan")])
def test_bad_policy_rejected(value):
    with pytest.raises(ValueError):
        Rule("duration_ms", value, 1)


@pytest.mark.parametrize("key", ["lane", "runtime_sha256", "workload", "inputs_sha256"])
def test_profile_mismatch(key):
    a = measure(1, 2, 3, 4, 5)
    b = replace(measure(1, 2, 3, 4, 5), **{key: "f" * 64})
    result = compare(b, a)
    assert result["status"] == "incompatible" and result["differences"] == [key]
    assert not result["comparisons"]
    assert compare(a, a)["differences"] == ["same_run"]


def test_suite_plan_and_counter_changes():
    a, b = measure(1, 2, 3, 4, 5), measure(1, 2, 3, 4, 5)
    b.report["suite_sha256"] = "f" * 64
    b.report["plan"]["warmup_ms"] = 990
    b.report["counter"] = "handles"
    assert set(compare(b, a)["differences"]) == {"suite_sha256", "warmup_ms", "counter"}
    a.report["status"] = "fail"
    assert compare(b, a)["status"] == "failed"


def test_empty_samples_and_missing_counter():
    a = measure(0, 0, 0, 0, 0)
    b = measure(0, 0, 0, 0, 0)
    b.report["runs"][0]["metrics"]["sampled_rss_mib"] = 0
    policy = Policy(
        (Rule("growth_handles", 10, 4), Rule("sampled_rss_mib", 1, 2), Rule("duration_ms", 1, 2))
    )
    result = compare(b, a, policy)
    assert result["status"] == "insufficient"
    assert result["summary"]["insufficient"] == 2
    assert [row["samples"] for row in result["comparisons"]] == [0, 4, 5]
    assert result["comparisons"][2]["status"] == "pass"


@pytest.mark.parametrize(
    "change", [{"cycle": 2}, {"worker": -1}, {"worker": True}, {"passed": False}, {"recovery": {}}]
)
def test_corrupt_rows(change):
    m = measure(1, 2, 3, 4, 5)
    m.report["runs"][0].update(change)
    with pytest.raises(ValueError):
        compare(m)


def test_refuse_untrusted_execution_and_bad_policy(tmp_path):
    with pytest.raises(ValueError, match="execute"):
        bench.run(tmp_path / "absent", tmp_path / "new", lane="x", workload="y", revision="r")
    assert not (tmp_path / "new").exists()
    policy = tmp_path / "p.toml"
    policy.write_text("unknown=1\n")
    with pytest.raises(ValueError, match="policy"):
        Policy.load(policy)
    assert bench.main(["history", str(tmp_path), "--limit", "0"]) == 2


def test_archive_replay_and_history(tmp_path, monkeypatch, capsys):
    fake = measure(5, 5, 5, 5, 5, 5)
    monkeypatch.setattr(bench, "soak", lambda *a, **kw: fake.report)
    monkeypatch.setattr(bench, "render", lambda report: "mock soak")
    policy = tmp_path / "p.toml"
    policy.write_text('discard_rounds=1\n[[rule]]\nmetric="duration_ms"\npercent=20\nnoise_floor=2\n')
    args = [
        "run",
        "--suite",
        "fixture.toml",
        "--lane",
        "test",
        "--revision",
        "one",
        "--workload",
        "example",
        "--execute",
        "--policy",
        str(policy),
        "--input",
        str(policy),
    ]
    current, prior = tmp_path / "current", tmp_path / "prior"
    assert bench.main([*args, "-o", str(prior)]) == 0
    assert bench.main([*args, "-o", str(prior)]) == 2
    base = ["--baseline", str(prior / "benchmark.json")]
    fake.report["runs"][-1]["metrics"]["duration_ms"] = 999
    fake.report["started_utc"] = "2026-01-02T00:00:00Z"
    assert bench.main([*args, *base, "-o", str(current)]) == 0
    assert "符合预算" in (current / "index.html").read_text(encoding="utf-8")
    assert bench.main(["compare", str(current / "benchmark.json"), *base]) == 0
    capsys.readouterr()
    assert bench.main(["history", str(tmp_path)]) == 0
    items = json.loads(capsys.readouterr().out)
    assert {row["status"] for row in items} == {"baseline", "pass"}
    (prior / "soak.json").write_bytes(b"{}")
    assert bench.history(tmp_path, limit=1) == items[:1]
    with pytest.raises(ValueError, match="changed soak"):
        bench.history(tmp_path, limit=2)
    assert "fixture.toml" not in (current / "benchmark.json").read_text()
    (current / "soak.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="changed soak"):
        bench.history(tmp_path, limit=1)
    assert bench.main(["compare", str(current / "benchmark.json"), *base]) == 2


def test_no_activity_for_bad_report(tmp_path):
    directory = tmp_path / "bad"
    directory.mkdir()
    manifest = directory / "benchmark.json"
    manifest.write_text('{"schema":"1","schema":"2"}')
    with pytest.raises(ValueError):
        Measurement.load(manifest)
    assert bench.main(["history", str(tmp_path)]) == 2


def test_release_examples():
    root = Path(__file__).resolve().parents[1] / "examples/benchmark"
    assert len(Policy.load(root / "policy.toml").rules) == 3
    assert (root / "fixture.py").is_file() and (root / "suite.toml").is_file()
