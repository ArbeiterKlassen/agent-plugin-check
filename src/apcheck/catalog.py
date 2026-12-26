"""Read local report summaries without loading embedded HTML or executing probes."""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import tomllib
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .core import Target, assess
from .insights import LABEL_LIMIT, audit_details, benchmark_details, host_report, soak_series
from .lifecycle import audit_builds, benchmark_series

_VERDICTS = {
    "audit": ("pass", "fail"),
    "soak": ("pass", "fail"),
    "benchmark": ("pass", "baseline", "regression", "insufficient", "incompatible", "failed"),
}


@dataclass(frozen=True)
class Catalog:
    reports: tuple[Path, ...] = ()
    plugins: tuple[Path, ...] = ()
    max_reports: int = 100
    max_bytes: int = 8 * 1024 * 1024
    depth: int = 4
    max_entries: int = 5000
    detail_limit: int = 100

    @classmethod
    def load(cls, config: Path | None, reports=(), plugins=()) -> Catalog:
        values = {}
        if config:
            with config.open("rb") as stream:
                values = tomllib.load(stream)
            if set(values) - {f.name for f in fields(cls)}:
                raise ValueError("unknown catalog option")
        for key, extra in (("reports", reports), ("plugins", plugins)):
            paths = values.pop(key, [])
            if not isinstance(paths, list) or not all(isinstance(s, str) and s.strip() for s in paths):
                raise ValueError(f"{key} must be a list of paths")
            base = config.parent if config else Path.cwd()
            roots = dict.fromkeys(p.resolve(strict=True) for p in [*(base / s for s in paths), *extra])
            if not all(p.is_dir() for p in roots):
                raise ValueError("expected directories")
            values[key] = tuple(roots)
        if not values["reports"] and not values["plugins"]:
            raise ValueError("provide --reports, --plugin or a catalog config")
        for key in ("max_reports", "max_bytes", "depth", "max_entries", "detail_limit"):
            value = values.get(key, getattr(cls, key))
            if type(value) is not int or value < (0 if key == "depth" else 1):
                raise ValueError(f"invalid {key}")
        return cls(**values)


def plain(value: Any) -> str:
    if type(value) is str:
        return value[:LABEL_LIMIT]
    return str(value)[:LABEL_LIMIT] if type(value) in (int, float) else ""


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("ambiguous JSON")
    return obj


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite JSON value")
    return number


def project(row, keys):
    columns = keys.split() if isinstance(keys, str) else keys
    return {key: plain(row.get(key)) for key in columns}


def records(data, key):
    rows = data.get(key, [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(key)
    return rows


def summary(data, source, stamp, limit):
    if not isinstance(data, dict) or not isinstance(data.get("summary"), dict):
        raise ValueError("summary")
    schema = data.get("schema")
    if schema == "apcheck.hosts/1":
        return host_report(data, source, stamp, limit)
    if type(schema) is int and schema == 1 and isinstance(data.get("inventory"), list):
        kind = "audit"
        groups = {
            "inventory": "name host version files skipped bytes artifact_sha256",
            "compatibility": (
                "target host host_version plugin_version status authentication source observed_at reason"
            ),
            "findings": "id target severity rule file line message ignored",
            "probes": "name kind reason",
        }
        totals = "targets files errors reviews blockers ignored"
    elif schema == "apcheck.benchmark/1":
        kind = "benchmark"
        groups = {"comparisons": "probe metric statistic samples value baseline delta tolerance status"}
        totals = "planned completed probes regressions insufficient"
    elif schema == "apcheck.soak/1":
        kind = "soak"
        groups = {"runs": "name kind reason cycle worker"}
        totals = "planned completed failed retries recovered skipped"
    else:
        raise ValueError("unknown report schema")
    result = dict(
        kind=kind,
        source=source,
        stamp=stamp,
        truncated=False,
        summary=project(data["summary"], totals),
        **project(data, "status revision lane workload started_utc version gate"),
    )
    if result["status"] not in _VERDICTS[kind]:
        raise ValueError("unknown report verdict")
    for key, keys in groups.items():
        rows = records(data, key)
        result["truncated"] |= len(rows) > limit
        columns = keys.split()
        result[key] = [project(r, columns) for r in rows[:limit]]
        if key in ("runs", "probes"):
            for item, raw in zip(result[key], rows):
                passed = raw.get("passed")
                item["status"] = ("pass" if passed else "fail") if type(passed) is bool else "unconfirmed"
    if kind == "audit":
        audit_builds(data, result)
        audit_details(data, result)
    if kind == "benchmark":
        result["series"] = benchmark_series(data)
        benchmark_details(data, result)
    if kind == "soak":
        result["series"] = soak_series(data, result)
    return result


def linked(info):
    return (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def discover(config: Catalog, warnings):
    """Bound traversal even on wide trees. Never follow nested directory links."""
    remaining = config.max_entries
    files: dict[Path, float] = {}
    pending = [(root, 0) for root in config.reports]
    while pending:
        parent, depth = pending.pop()
        try:
            if linked(parent.lstat()):
                continue
            with os.scandir(parent) as entries:
                for entry in entries:
                    if remaining <= 0:
                        warnings.append("达到目录扫描上限，结果可能不完整")
                        return files
                    remaining -= 1
                    path = Path(entry.path)
                    info = entry.stat(follow_symlinks=False)
                    if linked(info):
                        continue
                    if stat.S_ISDIR(info.st_mode) and depth < config.depth:
                        pending.append((path, depth + 1))
                    if entry.name in ("report.json", "benchmark.json", "soak.json", "hosts.json"):
                        # Windows DirEntry.stat() may report zero links even for regular files.
                        if stat.S_ISREG(info.st_mode) and path.lstat().st_nlink == 1:
                            files[path] = info.st_mtime
        except OSError:
            name = f"#{config.reports.index(parent) + 1}" if parent in config.reports else parent.name
            warnings.append(f"无法完整读取目录 · {name}")
    return files


def read_catalog(config: Catalog, *, scan=False):
    warnings: list[str] = []
    items = []
    executions: set[tuple[int, bytes]] = set()
    files = discover(config, warnings)
    ordered = sorted(files, key=lambda p: (files[p], str(p)), reverse=True)
    if len(files) > config.max_reports:
        warnings.append(f"仅展示最近 {config.max_reports} 份报告")
    for path in ordered[: config.max_reports]:
        source = path.name if path.parent in config.reports else f"{path.parent.name}/{path.name}"
        try:
            info = path.lstat()
            if (
                linked(info)
                or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or not any(path.resolve().is_relative_to(root) for root in config.reports)
            ):
                raise ValueError("redirected report")
            with path.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                    raise ValueError("changed report")
                if opened.st_size > config.max_bytes:
                    raise ValueError("over-budget report")
                # Size reads to each file. The extra byte and second stat
                # detect growth during the read.
                payload = stream.read(opened.st_size + 1)
                after = os.fstat(stream.fileno())
            if (
                len(payload) != opened.st_size
                or len(payload) != after.st_size
                or opened.st_mtime_ns != after.st_mtime_ns
            ):
                raise ValueError("changed or over-budget report")
            stamp = datetime.fromtimestamp(opened.st_mtime, timezone.utc).isoformat()
            document = json.loads(
                payload, object_pairs_hook=_unique_keys, parse_float=_finite, parse_constant=_finite
            )
            item = summary(document, source, stamp, config.detail_limit)
            del document
            # Use the most specific configured root to separate independent project histories.
            # Only a one-based ordinal reaches the page. Ancestor directory names stay local.
            item["collection"] = max(
                (len(root.parts), i)
                for i, root in enumerate(config.reports, start=1)
                if path.is_relative_to(root)
            )[1]
            # A copied timing file is not independent evidence. Deterministic
            # audit reports have no run id and remain distinct file snapshots.
            if item["kind"] in ("hosts", "soak"):
                identity = (item["collection"], hashlib.sha256(payload).digest())
                item["duplicate"] = identity in executions
                executions.add(identity)
            items.append(item)
        except (ValueError, OSError, TypeError, RecursionError, OverflowError):
            warnings.append(f"已跳过无法解析或超限的报告 · {source}")
    if scan:
        for folder in config.plugins:
            try:
                if linked(folder.lstat()) or folder.resolve(strict=True) != folder or not folder.is_dir():
                    raise ValueError("plugin directory changed")
                report = assess([Target(folder)], fingerprint=True)
                items.insert(
                    0,
                    summary(
                        report,
                        folder.name,
                        datetime.now(timezone.utc).isoformat(),
                        config.detail_limit,
                    ),
                )
                items[0].update(live=True, collection=0)
            except (OSError, ValueError, RecursionError, TypeError, OverflowError):
                warnings.append(f"无法复查 · {folder.name}")
    return {"items": items, "warnings": warnings, "plugins": [p.name for p in config.plugins]}
