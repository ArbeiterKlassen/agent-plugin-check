"""Descriptive build histories. Never turn a historical report into new host evidence."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from typing import Any

Row = dict[str, Any]
_DIGEST = re.compile(r"[a-f0-9]{64}")


def _identity(*parts: Any) -> str:
    payload = json.dumps(parts, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def benchmark_series(data: Row) -> str:
    """Group descriptive samples only when protocol and warm-up match."""
    fields = ("lane", "workload", "runtime_sha256", "suite_sha256", "inputs_sha256", "counter")
    if not all(isinstance(data.get(key), str) and data[key].strip() for key in fields):
        return ""
    if not all(_DIGEST.fullmatch(data[key]) for key in fields if key.endswith("_sha256")):
        return ""
    policy = data.get("policy")
    if not isinstance(policy, dict):
        return ""
    jobs, warmup, discard = data.get("jobs"), data.get("warmup_ms"), policy.get("discard_rounds")
    if not all(type(n) is int and n >= 0 for n in (jobs, warmup, discard)) or not jobs:
        return ""
    return _identity(*(data[key] for key in fields), jobs, warmup, discard)


def _evidence(rows: list[Row], version: str, digest: str) -> str:
    if not rows:
        return "missing"
    if any(row.get("status") == "mismatch" for row in rows):
        return "mismatch"
    if any(row.get("status") not in ("pass", "missing") for row in rows):
        return "failed"
    if any(row.get("status") == "missing" for row in rows):
        return "missing"
    for row in rows:
        if row.get("plugin_version") != version or row.get("artifact_sha256") != digest:
            return "mismatch"
        if row.get("source") != "recorded" or row.get("authentication") != "verified":
            return "unconfirmed"
    return "verified" if version and _DIGEST.fullmatch(digest) else "unconfirmed"


def _by_target(rows: list[Row]) -> dict[str, list[Row]]:
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        target = row.get("target")
        if isinstance(target, str):
            grouped[target].append(row)
    return grouped


def audit_builds(report: Row, result: Row) -> None:
    """Annotate visible targets using all findings, without attributing suite failures to a plugin."""
    findings = _by_target(report.get("findings", []))
    evidence = _by_target(report.get("compatibility", []))
    seen: set[str] = set()
    for entry, raw in zip(result["inventory"], report["inventory"]):
        name, host, version, digest = (entry[key] for key in ("name", "host", "version", "artifact_sha256"))
        if not name or name in seen:
            raise ValueError("ambiguous target")
        seen.add(name)
        issues = findings.get(name, [])
        entry["errors"] = sum(row.get("severity") == "error" for row in issues)
        entry["reviews"] = sum(row.get("severity") == "review" and not row.get("ignored") for row in issues)
        entry["blockers"] = sum(row.get("blocks") is True for row in issues)
        entry["evidence"] = _evidence(evidence.get(name, []), version, digest)
        # Truncation or coercion of identity fields must never alias two distinct builds.
        named = host and raw.get("host") == host and raw.get("name") == name
        entry["series"] = _identity(host, name) if named else ""
        identified = named and version and raw.get("version") == version and _DIGEST.fullmatch(digest)
        entry["build"] = _identity(host, name, version, digest) if identified else ""
        if result["truncated"]:
            entry["evidence"] = "incomplete"
        elif not entry["build"] and entry["evidence"] == "verified":
            entry["evidence"] = "unconfirmed"
