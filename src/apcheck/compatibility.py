"""Offline compatibility evidence with optional pinned, authenticated collection."""

from __future__ import annotations

import hashlib
import json
import re
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .checks import linked

if TYPE_CHECKING:
    from .attest import TrustPolicy

CHECKS = frozenset(
    "cold_start plugin_loaded tools_ready long_history history_loaded "
    "sidebar_present input_editable no_message no_errors".split()
)
_FIELDS = frozenset(
    "target plugin_version artifact_sha256 host host_version source observed_at checks".split()
)
_TRACE_KEYS = frozenset("process_before process_after before loaded away_thread returned".split())
_DIGEST = re.compile("[0-9a-f]{64}")
_VERSION = re.compile("[A-Za-z0-9][A-Za-z0-9._+~-]{0,59}")
_HOST = re.compile("[a-z][a-z0-9_-]{0,47}")
_LIMIT = 2 * 1024**2


def _require(ok: object) -> None:
    if not ok:
        raise ValueError("invalid host evidence: see docs/compatibility.md")


def _object(pairs):
    row: dict[str, Any] = {}
    for k, v in pairs:
        _require(k not in row)
        row[k] = v
    return row


def _host(host: str, version: str) -> tuple[str, str]:
    _require(isinstance(host, str) and _HOST.fullmatch(host))
    _require(isinstance(version, str) and _VERSION.fullmatch(version))
    return host, version


def _digest(value: object) -> None:
    _require(isinstance(value, str) and _DIGEST.fullmatch(value) and value != "0" * 64)


def _trace(trace: dict) -> bool:
    _require(isinstance(trace, dict) and trace.keys() == _TRACE_KEYS)
    for key in ("process_before", "process_after", "away_thread"):
        _digest(trace[key])
    for key in ("before", "loaded", "returned"):
        item = trace[key]
        _require(isinstance(item, dict) and item.keys() == {"thread", "last", "turns"})
        _digest(item["thread"])
        _digest(item["last"])
        _require(type(item["turns"]) is int and 0 < item["turns"] < 2**53)
    return (
        trace["before"] == trace["loaded"] == trace["returned"]
        and trace["away_thread"] != trace["before"]["thread"]
        and trace["process_before"] != trace["process_after"]
    )


@dataclass(frozen=True)
class Observation:
    target: str
    host: str
    host_version: str
    plugin_version: str
    artifact_sha256: str
    source: str
    observed_at: str
    status: str
    reason: str


def _parse(
    row: dict, max_age: int | None, now: datetime, *, verified: bool = False, min_turns: int | None = None
) -> Observation:
    _require(isinstance(row, dict) and row.keys() in (_FIELDS, _FIELDS | {"trace"}))
    host, version = _host(row["host"], row["host_version"])
    target, source, plugin = row["target"], row["source"], row["plugin_version"]
    _require(isinstance(target, str) and 0 < len(target) <= 512 and target.isprintable())
    _require(isinstance(plugin, str) and _VERSION.fullmatch(plugin))
    _digest(row["artifact_sha256"])
    _require(source in ("recorded", "manual", "simulated"))
    stamp = row["observed_at"]
    _require(
        isinstance(stamp, str) and re.fullmatch(r"[0-9]{4}(-[0-9]{2}){2}T[0-9]{2}(:[0-9]{2}){2}Z", stamp)
    )
    when = datetime.fromisoformat(stamp)
    _require(when <= now)
    checks = row["checks"]
    _require(
        isinstance(checks, dict)
        and checks.keys() == CHECKS
        and all(type(v) is bool for v in checks.values())
    )
    trace_ok = _trace(row["trace"]) if "trace" in row else False
    failed = sorted(k for k in checks if not checks[k])
    if failed:
        status, reason = "fail", "未通过检查：" + ", ".join(failed)
    elif source != "recorded":
        status, reason = "unverified", "人工声明或模拟结果不能替代实机回切记录。"
    elif "trace" not in row:
        status, reason = "unverified", "缺少冷启前、加载后与回切后的观察值。"
    elif not trace_ok:
        status, reason = "fail", "进程未更换、未切到其他会话，或恢复前后会话、轮数和末条回复不一致。"
    elif max_age is not None and now - when > timedelta(days=max_age):
        status, reason = "unverified", "外部记录超过要求的有效期。"
    elif min_turns is not None and row["trace"]["returned"]["turns"] < min_turns:
        status, reason = "unverified", "原会话轮数低于验收方设定的最低轮数。"
    else:
        status = "pass"
        reason = "回切记录、签名、批次及宿主摘要一致。" if verified else "外部回切记录一致，来源未验签。"
    return Observation(target, host, version, plugin, row["artifact_sha256"], source, stamp, status, reason)


def _decode(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_object)
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid host evidence JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("host evidence must be an object")
    return data


def _read_bytes(path: Path) -> bytes:
    if linked(path) or not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size > _LIMIT:
        raise ValueError("host evidence must be a regular file <= 2 MiB")
    with path.open("rb") as f:
        raw = f.read(_LIMIT + 1)
    _require(len(raw) <= _LIMIT)
    return raw


def _read(path: Path, policy: TrustPolicy | None, public_key: Path | None) -> tuple[list, str]:
    raw = _read_bytes(path)
    fingerprint = hashlib.sha256(raw).hexdigest()
    data = _decode(raw)
    if policy is not None and public_key is not None:
        return [policy.verify(data, public_key)], fingerprint
    if data.get("schema") == 2:
        raise ValueError("signed evidence requires --trusted-key and an independent policy")
    _require(data.keys() == {"schema", "records"})
    _require(type(data["schema"]) is int and data["schema"] == 1)
    _require(isinstance(data["records"], list) and len(data["records"]) <= 1024)
    return data["records"], fingerprint


@dataclass(frozen=True)
class Compatibility:
    required: frozenset[tuple[str, str]]
    observations: dict[tuple[str, str, str], Observation]
    verified: bool = False
    evidence_sha256: str | None = None

    @classmethod
    def load(
        cls,
        path: Path | None,
        required,
        max_age: int | None,
        *,
        policy: TrustPolicy | None = None,
        public_key: Path | None = None,
        min_turns: int | None = None,
    ) -> Compatibility | None:
        verified = policy is not None
        if verified != (public_key is not None) or (verified and not path):
            raise ValueError("provide evidence, public key and policy together")
        if min_turns is not None and (not path or type(min_turns) is not int or not 1 <= min_turns < 2**53):
            raise ValueError("--min-recorded-turns requires evidence and a positive safe integer")
        if max_age is not None and (not path or type(max_age) is not int or not 1 <= max_age <= 36500):
            raise ValueError("--max-evidence-days requires --host-evidence and 1..36500 days")
        if not path and not required:
            return None
        hosts = set()
        for value in required:
            name, _, version = value.partition("@")
            hosts.add(_host(name, version))
        if len(hosts) > 32:
            raise ValueError("too many required host versions")
        if verified and not hosts:
            raise ValueError("trusted verification requires --require-host")
        evidence = {}
        now = datetime.now(timezone.utc)
        records, fingerprint = _read(path, policy, public_key) if path else ([], None)
        for item in records:
            obs = _parse(item, max_age, now, verified=verified, min_turns=min_turns)
            key = (obs.target, obs.host, obs.host_version)
            if key in evidence:
                raise ValueError("duplicate host observation")
            evidence[key] = obs
        return cls(frozenset(hosts), evidence, verified, fingerprint)

    def matrix(self, inventory: list[dict], add) -> list[dict]:
        targets = {
            i["name"]: i
            for i in inventory
            if i["host"] not in ("scheduler", "electron", "update-log")
            and not i["host"].endswith("-skills")
        }
        if not targets:
            raise ValueError("host evidence requires a plugin target")
        if len(targets) * len(self.required) > 4096:
            raise ValueError("host matrix too large; split this run")
        keys = set(self.observations)
        if any(name not in targets for name, _, _ in keys):
            raise ValueError("evidence references an unscanned plugin")
        keys.update((target, h, v) for target in targets for h, v in self.required)
        rows = []
        for target, host, version in sorted(keys):
            inv = targets[target]
            digest = inv.get("artifact_sha256", "")
            obs = self.observations.get((target, host, version))
            required = (host, version) in self.required
            if not obs:
                status, reason = "missing", "缺少该宿主版本的回切记录。"
            elif obs.plugin_version != inv["version"] or obs.artifact_sha256 != digest:
                status, reason = "mismatch", "记录的插件版本或产物摘要与当前扫描不符。"
            else:
                status, reason = obs.status, obs.reason
            if required and status != "pass":
                ref = f"{host}@{version}"
                add(target, "HOST." + status.upper(), "error", "", 1, f"{ref} · {reason}", ref)
            rows.append(
                dict(
                    target=target,
                    host=host,
                    host_version=version,
                    plugin_version=inv["version"],
                    artifact_sha256=digest,
                    source=obs.source if obs else "none",
                    authentication=("verified" if self.verified else "unsigned") if obs else "missing",
                    status=status,
                    reason=reason,
                    required=required,
                    observed_at=obs.observed_at if obs else "",
                )
            )
        return rows
