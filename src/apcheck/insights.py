"""Conservative, read-only projections for browsing local histories.

Series keys describe the comparison context exposed by each report format.
A matching key never confers trust or upgrades a release decision.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

Row = dict[str, Any]
_HEX = re.compile(r"[a-f0-9]{64}")
_FINDING = re.compile(r"[a-f0-9]{20}")
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,99}")
_RUN_ID = re.compile(r"[a-f0-9]{32}")
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)")
_MAX_JS_INT = 2**53 - 1
# Match the display limit in catalog.plain. Clipped labels are never series keys.
LABEL_LIMIT = 300


def _fingerprint(*fields: Any) -> str:
    payload = json.dumps(fields, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _label(value: Any) -> bool:
    return (
        type(value) is str
        and 0 < len(value) <= LABEL_LIMIT
        and value.strip() == value
        and value.isprintable()
    )


def _sha(value: Any) -> bool:
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _count(value: Any) -> bool:
    return type(value) is int and 0 <= value <= _MAX_JS_INT


def _counts(actual: Row, **expected: int) -> bool:
    return all(_count(actual.get(k)) and actual[k] == v for k, v in expected.items())


def _utc(value: Any) -> bool:
    if not _label(value) or not _TIME.fullmatch(value):
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() == timedelta(0)
    except ValueError:
        return False


def _rules(report: Row) -> list[tuple[str, str]] | None:
    if "custom_rules" not in report:
        return []
    pack = report["custom_rules"]
    if not isinstance(pack, dict) or type(pack.get("schema")) is not int or pack["schema"] != 1:
        return None
    rules = pack.get("rules")
    if not isinstance(rules, list):
        return None
    result: dict[str, str] = {}
    for rule in rules:
        if not isinstance(rule, dict) or not _label(rule.get("id")) or not _sha(rule.get("sha256")):
            return None
        if rule["id"] in result:
            return None
        result[rule["id"]] = rule["sha256"]
    return sorted(result.items())


def _audit_scope(report: Row) -> tuple[str, str]:
    """Only compare complete historical records under matching *visible* settings."""
    gate = report.get("gate")
    if gate not in ("review", "error", "new"):
        return "", "invalid"
    if "version" in report and not _label(report["version"]):
        return "", "invalid"
    groups = ("inventory", "probes", "compatibility", "findings")
    if not all(isinstance(report.get(k), list) for k in groups):
        return "", "invalid"
    inventory, probes, hosts = report["inventory"], report["probes"], report["compatibility"]
    rules = _rules(report)
    if rules is None:
        return "", "invalid"
    targets = set()
    for entry in inventory:
        if not all(_label(entry.get(k)) for k in ("name", "host")) or entry["name"] in targets:
            return "", "invalid"
        if not _count(entry.get("files")):
            return "", "invalid"
        if not _count(entry.get("skipped")) or entry["skipped"]:
            return "", "partial"
        targets.add(entry["name"])
    observations = []
    failures: Counter[tuple[str, str]] = Counter()
    for host in hosts:
        if not all(_label(host.get(k)) for k in ("target", "host", "host_version")):
            return "", "invalid"
        if host["target"] not in targets or type(host.get("required")) is not bool:
            return "", "invalid"
        if host.get("status") not in ("pass", "fail", "missing", "unverified", "mismatch"):
            return "", "invalid"
        if host["required"] and host["status"] != "pass":
            failures[(host["target"], "HOST." + host["status"].upper())] += 1
        observations.append((host["target"], host["host"], host["host_version"], host["required"]))
    if len(set(row[:3] for row in observations)) != len(observations):
        return "", "invalid"
    for probe in probes:
        if not _label(probe.get("name")) or not _label(probe.get("kind")):
            return "", "invalid"
        if type(probe.get("passed")) is not bool:
            return "", "invalid"
        name = "probe/" + probe["name"]
        if name in targets:
            return "", "invalid"
        targets.add(name)
        if not probe["passed"]:
            failures[(name, "RUN.FAIL")] += 1
    if not targets:
        return "", "invalid"
    issue = _audit_issue(report, targets, failures)
    if issue:
        return "", issue
    return _fingerprint(
        report.get("version"),
        gate,
        rules,
        sorted((r["name"], r["host"]) for r in inventory),
        sorted((r["name"], r["kind"]) for r in probes),
        sorted(observations),
    ), ""


def _audit_issue(report: Row, targets: set[str], failures: Counter[tuple[str, str]]) -> str:
    """Reconcile visible findings with summaries and required failures before plotting deltas."""
    inventory, findings, gate = report["inventory"], report["findings"], report["gate"]
    ids = set()
    errors = reviews = blockers = waived = 0
    for finding in findings:
        fid = finding.get("id")
        if not isinstance(fid, str) or not _FINDING.fullmatch(fid) or fid in ids:
            return "ambiguous"
        ids.add(fid)
        rule, target = finding.get("rule"), finding.get("target")
        if not _label(rule) or not _label(target):
            return "invalid"
        if rule.startswith("SCOPE."):
            return "partial"
        severity, blocks, ignored = finding.get("severity"), finding.get("blocks"), finding.get("ignored")
        if (
            target not in targets
            or severity not in ("error", "review")
            or type(blocks) is not bool
            or (ignored and (blocks or severity != "review"))
            or not isinstance(finding.get("file"), str)
            or len(finding["file"]) > LABEL_LIMIT
            or not _count(finding.get("line"))
            or not isinstance(finding.get("message"), str)
            or (ignored is not None and not isinstance(ignored, str))
        ):
            return "invalid"
        if failures and blocks and severity == "error" and (target, rule) in failures:
            failures[(target, rule)] -= 1
        should_block = not ignored and (gate == "review" or severity == "error")
        if gate != "new" and blocks != should_block:
            return "inconsistent"
        errors += severity == "error"
        reviews += severity == "review" and not ignored
        blockers += blocks
        waived += bool(ignored)
    if any(failures.values()):
        return "inconsistent"
    if report["status"] != ("fail" if blockers else "pass") or not _counts(
        report["summary"],
        targets=len(inventory),
        files=sum(x["files"] for x in inventory),
        errors=errors,
        reviews=reviews,
        blockers=blockers,
        ignored=waived,
    ):
        return "inconsistent"
    # v1 does not identify the baseline from which the new-only gate was derived.
    return "unbound" if gate == "new" else ""


def audit_details(report: Row, result: Row) -> None:
    """Expose per-issue disposition without misattributing a report-wide failure."""
    for finding, raw in zip(result["findings"], report.get("findings", [])):
        finding["blocks"] = raw["blocks"] if type(raw.get("blocks")) is bool else None
        finding["waived"] = bool(raw.get("ignored"))
        finding["clipped"] = any(
            isinstance(raw.get(key), str) and len(raw[key]) > LABEL_LIMIT
            for key in ("message", "ignored", "file")
        )
        # The browser can compare the projected text directly unless it was clipped.
        if finding["clipped"]:
            finding["content"] = _fingerprint(raw.get("message"), raw.get("ignored"))
    for observation, raw in zip(result["compatibility"], report.get("compatibility", [])):
        observation["required"] = raw["required"] if type(raw.get("required")) is bool else None
    if result["truncated"]:
        result.update(context="", issue="truncated")
    else:
        context, issue = _audit_scope(report)
        result.update(context=context, issue=issue)


def _progress(raw: Row, state: str) -> Row:
    """Keep earlier host reports readable without inventing their completed cycle count."""
    meta: Row = {}
    for key in ("turns", "timeout_s"):
        if key in raw:
            if not _count(raw[key]) or not raw[key]:
                raise ValueError("invalid driver settings")
            meta[key] = raw[key]
    if "completed_cycles" in raw:
        done = raw["completed_cycles"]
        if (
            not _count(done)
            or done > raw["cycles"]
            or (state in ("planned", "skipped") and done)
            or (state == "pass" and done != raw["cycles"])
        ):
            raise ValueError("inconsistent completed cycles")
        meta["completed_cycles"] = done
    return meta


def host_report(report: Row, source: str, stamp: str, limit: int) -> Row:
    """Allow only the documented host fields. Never include a command, address or raw log."""
    rows = report.get("runs")
    if not isinstance(rows, list) or not rows or not _utc(report.get("started_utc")):
        raise ValueError("invalid host history")
    version = report.get("version")
    if not isinstance(version, str) or not _CODE.fullmatch(version):
        raise ValueError("invalid runner version")
    fields = ("host", "host_version", "driver", "scope", "phase", "reason")
    states: Counter[str] = Counter()
    seen: Counter[str] = Counter()
    visible: list[Row] = []
    for raw in rows:
        if not isinstance(raw, dict):
            raise ValueError("invalid driver row")
        for key in fields:
            value = raw.get(key)
            if key in ("phase", "reason") and value == "":
                continue
            if not isinstance(value, str) or not _CODE.fullmatch(value):
                raise ValueError("invalid driver field")
        state = raw.get("status")
        if state not in ("pass", "fail", "skipped", "planned"):
            raise ValueError("unknown driver state")
        if not _count(raw.get("duration_ms")) or not _count(raw.get("cycles")) or not raw["cycles"]:
            raise ValueError("invalid driver measurement")
        if state in ("planned", "skipped") and raw["duration_ms"]:
            raise ValueError("unexecuted driver with duration")
        if not _sha(raw.get("plan_sha256")):
            raise ValueError("invalid plan digest")
        progress = _progress(raw, state)
        states[state] += 1
        if len(visible) >= limit:
            continue
        row = {name: raw[name] for name in (*fields, "status", "duration_ms", "cycles", "plan_sha256")}
        row.update(progress)
        row["series"] = _fingerprint(
            version,
            *(row[k] for k in ("host", "host_version", "driver", "scope", "cycles", "plan_sha256")),
            row.get("turns"),
            row.get("timeout_s"),
        )
        seen[row["series"]] += 1
        visible.append(row)
    completed = states["pass"] + states["fail"]
    if report.get("status") == "planned":
        valid = not completed
    else:
        expected = "fail" if states["fail"] else "incomplete" if states["skipped"] else "pass"
        valid = not states["planned"] and report.get("status") == expected
    totals = dict(
        planned=len(rows),
        completed=completed,
        passed=states["pass"],
        failed=states["fail"],
        skipped=states["skipped"],
    )
    if not valid or not _counts(report["summary"], **totals):
        raise ValueError("inconsistent host history")
    for row in visible:
        if len(rows) > limit or seen[row["series"]] != 1 or row["host_version"] == "unknown":
            row["series"] = ""
    return dict(
        kind="hosts",
        source=source,
        stamp=stamp,
        truncated=len(rows) > limit,
        runs=visible,
        status=report["status"],
        started_utc=report["started_utc"],
        version=version,
        summary=totals,
    )


def _benchmark_samples(report: Row) -> int:
    """Derive a complete sample count from workers, probes and discarded rounds."""
    totals, policy = report["summary"], report.get("policy")
    planned, jobs = totals.get("planned"), report.get("jobs")
    if not isinstance(policy, dict) or not _count(policy.get("discard_rounds")):
        return 0
    if not _count(planned) or not planned or not _count(jobs) or not jobs:
        return 0
    states: Counter[str] = Counter()
    probes = set()
    priority = ("regression", "insufficient", "pass", "baseline")
    for row in report.get("comparisons", []):
        if not _label(row.get("probe")) or row.get("status") not in priority:
            return 0
        probes.add(row["probe"])
        states[row["status"]] += 1
    if not probes or planned % (jobs * len(probes)):
        return 0
    if report["status"] != next(key for key in priority if states[key]) or not _counts(
        totals,
        completed=planned,
        probes=len(probes),
        regressions=states["regression"],
        insufficient=states["insufficient"],
    ):
        return 0
    return max(0, planned // len(probes) - jobs * policy["discard_rounds"])


def benchmark_details(report: Row, result: Row) -> None:
    """Protect chart keys and exclude insufficient samples from otherwise valid benchmark runs."""
    seen: Counter[tuple[str, ...]] = Counter()
    keys = ("probe", "metric", "statistic")
    run_id = report.get("run_id")
    # One measurement can be compared under more than one baseline.
    # Never present those calculations as independent measurements.
    result["measurement"] = (
        _fingerprint(run_id) if isinstance(run_id, str) and _RUN_ID.fullmatch(run_id) else ""
    )
    samples = (
        _benchmark_samples(report)
        if (
            not result["truncated"]
            and result["series"]
            and report.get("counter") in ("handles", "fds")
            and _utc(report.get("started_utc"))
            and _label(report.get("version"))
            and result["measurement"]
        )
        else 0
    )
    for row in result["comparisons"]:
        seen[tuple(row[k] for k in keys)] += 1
    for row, raw in zip(result["comparisons"], report.get("comparisons", [])):
        value = raw.get("value")
        row["measured"] = (
            samples > 0
            and raw.get("status") in ("pass", "regression", "baseline")
            and all(_label(raw.get(k)) for k in keys)
            and seen[tuple(row[k] for k in keys)] == 1
            and _count(raw.get("samples"))
            and raw["samples"] == samples
            and type(value) in (float, int)
            and abs(value) <= _MAX_JS_INT
            and math.isfinite(value)
            and (value >= 0 or row["metric"] in ("growth_mib", "growth_handles"))
        )


def soak_series(report: Row, result: Row) -> str:
    """Compare failure counts under the same plan. Soak v1 lacks a machine identity."""
    plan = report.get("plan")
    if (
        result["truncated"]
        or not isinstance(plan, dict)
        or not _sha(report.get("suite_sha256"))
        or report.get("interrupted") is not False
        or report.get("deadline_exceeded") is not False
        or not _utc(report.get("started_utc"))
        or not _label(report.get("version"))
        or report.get("counter") not in ("handles", "fds")
        or not all(_count(plan.get(k)) and plan[k] for k in ("jobs", "rounds", "seconds"))
        or not _count(plan.get("warmup_ms"))
        or type(plan.get("recover")) is not bool
    ):
        return ""
    lanes = set()
    probes = set()
    failed = retries = recovered = 0
    for raw in report.get("runs", []):
        if (
            not _label(raw.get("name"))
            or not _label(raw.get("kind"))
            or not _count(raw.get("worker"))
            or not _count(raw.get("cycle"))
            or not 1 <= raw["worker"] <= plan["jobs"]
            or not 1 <= raw["cycle"] <= plan["rounds"]
            or type(raw.get("passed")) is not bool
        ):
            return ""
        key = (raw["name"], raw["kind"])
        probes.add(key)
        lanes.add((key, raw["worker"], raw["cycle"]))
        failed += not raw["passed"]
        if "recovery" in raw:
            retry = raw["recovery"]
            if (
                not plan["recover"]
                or raw["passed"]
                or not isinstance(retry, dict)
                or type(retry.get("passed")) is not bool
            ):
                return ""
            retries += 1
            recovered += retry["passed"]
    expected = len(probes) * plan["jobs"] * plan["rounds"]
    if not expected or len(lanes) != expected or len(report["runs"]) != expected:
        return ""
    if report["status"] != ("fail" if failed else "pass") or not _counts(
        report["summary"],
        planned=expected,
        completed=expected,
        failed=failed,
        skipped=0,
        retries=retries,
        recovered=recovered,
    ):
        return ""
    return _fingerprint(report["version"], report["suite_sha256"], report["counter"], plan, sorted(probes))
