"""Catalog trends use declared, complete records and never change raw verdicts."""

import json
from copy import deepcopy

import pytest

from apcheck.catalog import Catalog, read_catalog, summary
from apcheck.core import Target, assess

UTC = "2026-01-02T03:04:05Z"


def projected(data, limit=100):
    return summary(data, "example.json", UTC, limit)


@pytest.fixture()
def audit(tmp_path):
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "package.json").write_text('{"name":"demo","version":"2.1"}')
    (plugin / "main.py").write_text("print('unfinished'")
    return assess([Target(plugin)], fingerprint=True)


def test_finding_locations_and_dispositions_in_real_report(audit):
    copy = deepcopy(audit)
    report = projected(audit)
    assert report["context"] and not report["issue"]
    row = next(item for item in report["findings"] if item["rule"] == "PY.SYNTAX")
    assert row["file"] == "main.py" and row["line"] == "1"
    assert row["blocks"] is True and not row["waived"]
    assert row["id"] and not row["clipped"]
    assert audit == copy
    item = audit["findings"][0]
    item["message"] = "x" * 301
    first = projected(audit)["findings"][0]
    item["message"] += "y"
    second = projected(audit)["findings"][0]
    assert first["message"] == second["message"] and first["content"] != second["content"]


def test_a_signature_label_cannot_masquerade_as_a_verdict(audit):
    with pytest.raises(ValueError):
        projected(dict(audit, status="verified"))


def test_audit_context_separates_settings_not_versions(audit):
    original = projected(audit)["context"]
    audit["inventory"][0].update(version="1.0", artifact_sha256="b" * 64)
    assert projected(audit)["context"] == original
    audit["gate"] = "review"
    alternate = projected(audit)["context"]
    assert alternate and alternate != original
    audit["custom_rules"] = dict(schema=1, rules=[dict(id="r", sha256="d" * 64)])
    custom = projected(audit)["context"]
    assert custom and custom != alternate
    audit["custom_rules"]["rules"][0]["sha256"] = "e" * 64
    assert projected(audit)["context"] != custom
    audit["compatibility"] = [
        dict(
            target=audit["inventory"][0]["name"],
            host="dsh",
            host_version="1.0",
            required=True,
            status="pass",
        )
    ]
    first = projected(audit)["context"]
    audit["compatibility"][0]["host_version"] = "1.1"
    assert first and first != projected(audit)["context"]
    audit["compatibility"] *= 2
    assert projected(audit)["issue"] == "invalid"


def test_probe_failure_is_not_counted_as_a_plugin_defect(tmp_path):
    (tmp_path / "package.json").write_text('{"name":"fixture","version":"1"}')
    probe = dict(name="handshake", kind="mcp", passed=False, reason="timeout")
    report = assess([Target(tmp_path)], fingerprint=True, probes=[probe])
    view = projected(report)
    assert view["context"]
    assert view["probes"][0]["status"] == "fail"
    assert view["inventory"][0]["blockers"] == 0
    assert view["findings"][0]["target"] == "probe/handshake"
    assert view["findings"][0]["blocks"]
    report["probes"].append(probe)
    assert projected(report)["issue"] == "invalid"


def test_missing_blocker_cannot_hide_a_failed_probe_or_required_host(audit):
    audit["probes"] = [dict(name="check", kind="command", passed=False)]
    assert projected(audit)["issue"] == "inconsistent"
    audit["probes"].clear()
    host = dict(
        target=audit["inventory"][0]["name"], host="dsh", host_version="1.0", required=False, status="fail"
    )
    audit["compatibility"] = [host]
    assert projected(audit)["context"]
    host["required"] = True
    for gate in ("error", "new"):
        audit["gate"] = gate
        assert projected(audit)["issue"] == "inconsistent"
    audit["findings"][0]["rule"] = "HOST.FAIL"
    assert projected(audit)["issue"] == "unbound"
    host["status"] = "unexpected"
    assert projected(audit)["issue"] == "invalid"


def test_inconsistent_gate_and_scope_do_not_create_improvements(audit):
    audit["findings"][0]["blocks"] = False
    audit["summary"]["blockers"] = 0
    audit["status"] = "pass"
    assert projected(audit)["issue"] == "inconsistent"
    audit["custom_rules"] = dict(schema=1, rules=[dict(id="r", sha256="x")])
    assert projected(audit)["issue"] == "invalid"


@pytest.mark.parametrize(
    ("modify", "issue"),
    [
        (lambda data: data.update(gate="new"), "unbound"),
        (lambda data: data["summary"].update(blockers=0), "inconsistent"),
        (lambda data: data["summary"].update(errors=True), "inconsistent"),
        (lambda data: data["findings"][0].update(id="invalid"), "ambiguous"),
        (lambda data: data["findings"].append(data["findings"][0]), "ambiguous"),
        (lambda data: data["findings"][0].update(rule="SCOPE.LIMIT"), "partial"),
        (lambda data: data["findings"][0].update(blocks=1), "invalid"),
        (lambda data: data["findings"][0].update(file="x" * 301), "invalid"),
        (lambda data: data["findings"][0].update(target=""), "invalid"),
        (lambda data: data["inventory"][0].update(files=False), "invalid"),
        (lambda data: data["inventory"][0].update(host=""), "invalid"),
        (lambda data: data["inventory"][0].update(skipped=1), "partial"),
        (lambda data: data.update(version=["1"]), "invalid"),
        (lambda data: data.update(probes=[{"name": "p", "kind": "mcp", "passed": 1}]), "invalid"),
        (lambda data: data.update(probes=[{"name": "p", "passed": True}]), "invalid"),
        (lambda data: data.update(custom_rules={"bad": True}), "invalid"),
        (lambda data: data.update(custom_rules={"schema": 1, "rules": {}}), "invalid"),
        (
            lambda data: data.update(
                custom_rules=dict(schema=1, rules=[dict(id="r", sha256="e" * 64)] * 2)
            ),
            "invalid",
        ),
    ],
)
def test_incomplete_audits_stay_readable_without_deltas(audit, modify, issue):
    modify(audit)
    result = projected(audit)
    assert result["issue"] == issue
    assert not result["context"]
    assert result["status"] == audit["status"]


def hosts(state="pass"):
    row = dict(
        host="dsh",
        host_version="0.3.0-rc.3",
        driver="dsh-web",
        scope="web-ui",
        status=state,
        phase="returned",
        reason="",
        duration_ms=103 if state in ("pass", "fail") else 0,
        cycles=2,
        plan_sha256="b" * 64,
        private_payload="not in the workbench",
    )
    return dict(
        schema="apcheck.hosts/1",
        version="0.8.0",
        started_utc=UTC,
        runs=[row],
        status="incomplete" if state == "skipped" else state,
        summary=dict(
            planned=1,
            completed=int(state in ("pass", "fail")),
            passed=int(state == "pass"),
            failed=int(state == "fail"),
            skipped=int(state == "skipped"),
        ),
    )


@pytest.mark.parametrize("state", ["planned", "skipped", "pass", "fail"])
def test_host_report_is_independent_and_redacted(state):
    report = hosts(state)
    result = projected(report)
    assert result["kind"] == "hosts" and result["status"] == report["status"]
    assert result["runs"][0]["series"] and "not in the workbench" not in json.dumps(result)
    assert "inventory" not in result and "compatibility" not in result
    assert result["runs"][0]["status"] == state
    assert "completed_cycles" not in result["runs"][0]


def test_planner_output_projects_without_discovery_or_execution():
    from apcheck.host_plan import Plan, Request
    from apcheck.hosts import report

    req = Request("codex", cycles=3, turns=64, timeout_s=45)
    plan = Plan(req, "private-binary", "", "1.0", "ready", "b" * 64, "a" * 64)
    missing = Plan(Request("dsh"), "", "", "unknown", "not-found", "c" * 64, "")
    data = report([plan, missing], None)
    result = projected(data)
    ready, skipped = result["runs"]
    assert result["status"] == "planned" and result["summary"]["completed"] == 0
    assert ready["series"] and ready["status"] == "planned"
    assert (ready["completed_cycles"], ready["cycles"], ready["turns"], ready["timeout_s"]) == (
        0,
        3,
        64,
        45,
    )
    assert skipped["status"] == "skipped" and not skipped["series"]
    assert "executable_sha256" not in ready and "private-binary" not in json.dumps(result)


def test_completed_cycles_are_progress_not_a_different_plan():
    first, second = hosts("pass"), hosts("fail")
    first["runs"][0].update(completed_cycles=2, turns=64, timeout_s=45)
    second["runs"][0].update(completed_cycles=1, turns=64, timeout_s=45)
    series = projected(first)["runs"][0]["series"]
    assert projected(second)["runs"][0]["series"] == series
    second["runs"][0].update(turns=128)
    assert projected(second)["runs"][0]["series"] != series
    second["runs"][0].update(turns=64, timeout_s=60)
    assert projected(second)["runs"][0]["series"] != series


@pytest.mark.parametrize(
    ("state", "changes"),
    [
        ("pass", dict(completed_cycles=1)),
        ("skipped", dict(completed_cycles=1)),
        ("planned", dict(completed_cycles=True)),
        ("fail", dict(completed_cycles=3)),
        ("pass", dict(timeout_s=0)),
        ("fail", dict(turns="64")),
    ],
)
def test_inconsistent_driver_progress_is_rejected(state, changes):
    data = hosts(state)
    data["runs"][0].update(changes)
    with pytest.raises(ValueError):
        projected(data)


def test_host_mixed_results_and_no_resume_from_truncation():
    report = hosts("planned")
    report["runs"].append(hosts("skipped")["runs"][0])
    report["summary"].update(planned=2, skipped=1)
    assert projected(report)["status"] == "planned"
    report["runs"][0] = hosts("pass")["runs"][0]
    report["status"] = "incomplete"
    report["summary"].update(completed=1, passed=1)
    assert not any(row["series"] for row in projected(report)["runs"])
    report["runs"][1]["driver"] = "second"
    assert all(row["series"] for row in projected(report)["runs"])
    assert projected(report, 1)["truncated"] and not projected(report, 1)["runs"][0]["series"]
    report["runs"][0]["host_version"] = "unknown"
    assert not projected(report)["runs"][0]["series"]


@pytest.mark.parametrize(
    "change",
    [
        dict(host="codex"),
        dict(host_version="0.9.9"),
        dict(driver="other"),
        dict(scope="web-other"),
        dict(cycles=3),
        dict(plan_sha256="a" * 64),
    ],
)
def test_host_series_requires_same_plan_and_version(change):
    report = hosts()
    before = projected(report)["runs"][0]["series"]
    report["runs"][0].update(change)
    assert projected(report)["runs"][0]["series"] != before


@pytest.mark.parametrize(
    "modify",
    [
        lambda d: d["runs"][0].update(cycles=True),
        lambda d: d["runs"][0].update(reason="file:///not-allowed"),
        lambda d: d["runs"][0].update(plan_sha256="invalid"),
        lambda d: d["runs"][0].update(duration_ms=-1),
        lambda d: d["runs"][0].update(status="fail"),
        lambda d: d["summary"].update(completed=True),
        lambda d: d.update(status="planned"),
        lambda d: d.update(version=None),
        lambda d: d.update(runs=[None]),
        lambda d: d["runs"][0].update(status="warning"),
        lambda d: d.update(started_utc="2027-01-01"),
        lambda d: d.update(started_utc="2027-02-29T04:05:06Z"),
    ],
)
def test_inconsistent_host_reports_are_rejected(modify):
    report = hosts()
    modify(report)
    with pytest.raises(ValueError):
        projected(report)


def test_catalog_does_not_expose_ancestors_or_merge_nested_sources(tmp_path):
    child = tmp_path / "private-root"
    child.mkdir()
    for folder in (child, tmp_path):
        target = folder / "set"
        target.mkdir()
        (target / "hosts.json").write_text(json.dumps(hosts()))
    (child / "report.json").write_text('{"status":"pass","status":"fail"}')
    (child / "soak.json").write_text('{"schema":"apcheck.soak/1","summary":{},"status":"pass","x":1e400}')
    result = read_catalog(Catalog((tmp_path, child)))
    assert "private-root" not in json.dumps(result)
    assert len(result["warnings"]) == 2
    assert len(result["items"]) == 2 and {r["collection"] for r in result["items"]} == {1, 2}
    assert not any(row["duplicate"] for row in result["items"])


def test_copied_runs_are_still_visible_but_only_count_once(tmp_path):
    for folder in ("first", "copy"):
        sub = tmp_path / folder
        sub.mkdir()
        (sub / "hosts.json").write_text(json.dumps(hosts()))
    items = read_catalog(Catalog((tmp_path,)))["items"]
    assert [r["duplicate"] for r in items] == [False, True]


def test_skipped_and_unfamiliar_driver_rows():
    pending = hosts("skipped")
    pending["runs"][0].update(phase="test-v2", reason="future-check")
    assert projected(pending)["runs"][0]["reason"] == "future-check"
    pending["runs"][0]["duration_ms"] = 3
    with pytest.raises(ValueError):
        projected(pending)


def test_benchmark_rejects_ambiguous_insufficient_and_bad_samples():
    row = dict(probe="p", metric="growth_mib", statistic="median", samples=4, status="pass", value=-0.5)
    data = dict(
        schema="apcheck.benchmark/1",
        run_id="a" * 32,
        lane="test",
        workload="parse",
        counter="handles",
        runtime_sha256="b" * 64,
        suite_sha256="c" * 64,
        inputs_sha256="d" * 64,
        jobs=2,
        warmup_ms=0,
        policy={"discard_rounds": 1},
        version="1",
        status="pass",
        started_utc=UTC,
        comparisons=[row],
        summary=dict(planned=6, completed=6, probes=1, regressions=0, insufficient=0),
    )
    assert projected(data)["comparisons"][0]["measured"]
    for changed in (
        dict(run_id="missing"),
        dict(summary=dict(data["summary"], completed=2)),
        dict(status="insufficient"),
        dict(jobs=4),
        dict(policy=dict(discard_rounds=3)),
        dict(lane=""),
        dict(summary=dict(data["summary"], probes=2)),
    ):
        assert not projected(dict(data, **changed))["comparisons"][0]["measured"]
    mixed = dict(
        data,
        status="insufficient",
        comparisons=[row, dict(row, metric="cpu_ms", status="insufficient")],
        summary=dict(data["summary"], insufficient=1),
    )
    assert [r["measured"] for r in projected(mixed)["comparisons"]] == [True, False]
    for change in (
        dict(samples=0),
        dict(samples=3),
        dict(samples=True),
        dict(status="insufficient"),
        dict(value=1e40),
        dict(value="10"),
        dict(metric="latency"),
        dict(probe="p" * 301),
    ):
        result = projected(dict(data, comparisons=[dict(row, **change)]))
        assert not result["comparisons"][0]["measured"]
    data["comparisons"].append(dict(row))
    assert not any(r["measured"] for r in projected(data)["comparisons"])


def test_real_benchmark_includes_only_undiscarded_rounds():
    from apcheck.benchmark import Measurement, Policy, compare

    raw = dict(
        schema="apcheck.soak/1",
        version="1",
        status="pass",
        counter="handles",
        started_utc=UTC,
        interrupted=False,
        deadline_exceeded=False,
        suite_sha256="e" * 64,
        plan=dict(jobs=2, rounds=6, warmup_ms=1, seconds=60, recover=False),
        summary=dict(planned=24, completed=24, failed=0, skipped=0, retries=0, recovered=0),
        runs=[
            dict(name=name, worker=w, cycle=r, passed=True, metrics={"duration_ms": 10}, trend={})
            for name in ("left", "right")
            for w in (1, 2)
            for r in range(1, 7)
        ],
    )
    run = Measurement("local", "probe", "v1", "a" * 64, "b" * 64, "c" * 32, raw)
    record = compare(run, policy=Policy(discard_rounds=1))
    complete = [row for row in projected(record)["comparisons"] if row["measured"]]
    assert complete and {row["samples"] for row in complete} == {"10"}
    assert {row["probe"] for row in complete} == {"left", "right"}


def test_soak_rejects_unfinished_repeats_and_inconsistent_totals():
    report = dict(
        schema="apcheck.soak/1",
        version="1",
        status="fail",
        started_utc=UTC,
        counter="handles",
        interrupted=False,
        deadline_exceeded=False,
        suite_sha256="a" * 64,
        plan=dict(jobs=1, rounds=2, warmup_ms=0, seconds=30, recover=True),
        summary=dict(planned=2, completed=2, failed=1, skipped=0, retries=1, recovered=1),
        runs=[
            dict(name="p", kind="command", worker=1, cycle=1, passed=False, recovery=dict(passed=True)),
            dict(name="p", kind="command", worker=1, cycle=2, passed=True),
        ],
    )
    before = projected(report)["series"]
    assert before
    assert [row["status"] for row in projected(report)["runs"]] == ["fail", "pass"]
    for changes in (
        dict(interrupted=True),
        dict(deadline_exceeded=True),
        dict(plan=dict(report["plan"], recover=False)),
        dict(runs=report["runs"][:1]),
        dict(runs=report["runs"] * 2),
        dict(summary=dict(report["summary"], failed=0)),
    ):
        assert not projected(dict(report, **changes))["series"]
    assert not projected(report, 1)["series"]
    invalid = deepcopy(report)
    invalid["runs"][0]["worker"] = 0
    assert not projected(invalid)["series"]
    report["plan"]["warmup_ms"] = 5
    assert before != projected(report)["series"]
