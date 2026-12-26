"""Measure trusted probes, keep immutable per-run files, and compare them offline."""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import platform
import re
import statistics
import sys
import tomllib
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any

import psutil

from .checks import linked
from .runners import METRICS
from .soak import MAX_READ, MAX_RUNS, Plan, soak
from .soak_report import render

SCHEMA = "apcheck.benchmark/1"
MAX_REPORT = 16 * 1024**2
# Only metrics for which larger numbers mean more cost. Missing values never count as zero.
COSTS = (METRICS - {"tools", "calls", "tokens"}) | {"growth_mib", "growth_handles"}
STATISTICS = {
    "median": statistics.median,
    "p95": lambda xs: sorted(xs)[math.ceil(len(xs) * 0.95) - 1],
}
Json = dict[str, Any]


def _require(ok: object, reason: str = "invalid benchmark report") -> None:
    if not ok:
        raise ValueError(reason)


def _number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class Rule:
    """Larger is worse. Thresholds use the metric's native units unless noted."""

    metric: str
    percent: float
    noise_floor: float
    min_samples: int = 5
    statistic: str = "median"
    mad_factor: float = 0

    def __post_init__(self) -> None:
        _require(isinstance(self.metric, str) and self.metric in COSTS, "unsupported metric")
        _require(isinstance(self.statistic, str) and self.statistic in STATISTICS, "unsupported statistic")
        _require(
            type(self.min_samples) is int and 1 <= self.min_samples <= MAX_RUNS, "invalid sample count"
        )
        for value in (self.percent, self.noise_floor, self.mad_factor):
            _require(_number(value) and value >= 0, "expected a finite nonnegative threshold")


@dataclass(frozen=True)
class Policy:
    rules: tuple[Rule, ...] = (Rule("duration_ms", 20, 25, mad_factor=3),)
    discard_rounds: int = 0

    def __post_init__(self) -> None:
        _require(type(self.discard_rounds) is int and self.discard_rounds >= 0, "invalid warmup count")
        _require(
            isinstance(self.rules, tuple) and self.rules and all(isinstance(r, Rule) for r in self.rules),
            "expected at least one rule",
        )
        _require(
            len({(r.metric, r.statistic) for r in self.rules}) == len(self.rules), "duplicate metric rule"
        )

    @classmethod
    def load(cls, path: Path) -> Policy:
        try:
            data = tomllib.loads(_read(path, MAX_READ).decode("utf-8-sig"))
            _require(isinstance(data.get("rule"), list) and not data.keys() - {"discard_rounds", "rule"})
            return cls(tuple(Rule(**r) for r in data["rule"]), data.get("discard_rounds", 0))
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError) as exc:
            raise ValueError("invalid policy, see docs/benchmark.md") from exc


def _read(path: Path, limit: int) -> bytes:
    _require(
        not linked(path) and path.is_file() and path.stat().st_size <= limit, "invalid or oversized file"
    )
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(len(data) <= limit, "oversized file")
    return data


def _unique(items: list[tuple[str, Any]]) -> Json:
    obj = dict(items)
    _require(len(obj) == len(items))
    return obj


def _label(name: str) -> None:
    _require(isinstance(name, str) and re.fullmatch(r"[\w.-]{1,90}", name), "use short anonymous labels")


def _runtime() -> str:
    """Do not record host names, account names, device IDs or paths."""
    values = (
        sys.implementation.name,
        platform.python_version(),
        platform.system(),
        platform.release(),
        platform.version(),
        platform.machine(),
        platform.processor(),
        psutil.cpu_count(),
        psutil.version_info,
    )
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def _inputs(paths: tuple[Path, ...]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        _require(not linked(path) and path.is_file(), "fixture must be a regular file")
        with path.open("rb") as f:
            digest.update(hashlib.file_digest(f, "sha256").digest())
    return digest.hexdigest()


@dataclass(frozen=True)
class Measurement:
    """Data from one soak execution. The caller must trust its provenance."""

    lane: str
    workload: str
    revision: str
    runtime_sha256: str
    inputs_sha256: str
    run_id: str
    report: Json

    def identity(self) -> Json:
        """Revision is intentionally excluded so that two builds can be compared."""
        return dict(
            lane=self.lane,
            workload=self.workload,
            runtime_sha256=self.runtime_sha256,
            inputs_sha256=self.inputs_sha256,
            suite_sha256=self.report["suite_sha256"],
            jobs=self.report["plan"]["jobs"],
            warmup_ms=self.report["plan"]["warmup_ms"],
            counter=self.report["counter"],
        )

    def samples(self, discard: int) -> dict[str, list[Json]]:
        for label in (self.lane, self.workload, self.revision):
            _label(label)
        report = self.report
        _require(report["schema"] == "apcheck.soak/1" and report["counter"] in ("handles", "fds"))
        _require(uuid.UUID(self.run_id).hex == self.run_id)
        datetime.strptime(report["started_utc"], "%Y-%m-%dT%H:%M:%SZ")
        _label(report["version"])
        for digest in (self.runtime_sha256, self.inputs_sha256, report["suite_sha256"]):
            _require(re.fullmatch("[0-9a-f]{64}", digest))
        plan = Plan(**report["plan"])
        summary, rows = report["summary"], report["runs"]
        _require(isinstance(rows, list) and len(rows) <= MAX_RUNS)
        for key_name in ("completed", "planned", "skipped", "failed", "retries", "recovered"):
            _require(type(summary[key_name]) is int and 0 <= summary[key_name] <= MAX_RUNS)
        _require(summary["completed"] == len(rows) and summary["planned"] == summary["skipped"] + len(rows))
        _require(report["status"] in ("pass", "fail"))
        result: dict[str, list[Json]] = {}
        if report["status"] == "fail":
            return result
        _require(report["interrupted"] is False and report["deadline_exceeded"] is False and rows)
        _require(all(summary[key] == 0 for key in ("skipped", "failed", "retries", "recovered")))
        seen = set()
        for row in rows:
            name, worker, cycle = row["name"], row["worker"], row["cycle"]
            _label(name)
            _require(type(worker) is int and 1 <= worker <= plan.jobs)
            _require(type(cycle) is int and 1 <= cycle <= plan.rounds)
            key = name, worker, cycle
            _require(key not in seen and row["passed"] is True and "recovery" not in row)
            seen.add(key)
            group = result.setdefault(name, [])
            if cycle > discard:
                group.append(row)
        plan.validate(len(result))
        _require(len(rows) == plan.jobs * plan.rounds * len(result))
        return result

    @classmethod
    def load(cls, path: Path) -> Measurement:
        """Load metadata and its bound raw report. Never infer identity from the reading machine."""
        return cls.load_record(path)[0]

    @classmethod
    def load_record(cls, path: Path) -> tuple[Measurement, Json]:
        """Return the validated measurement and its original manifest, including the recorded verdict."""
        try:
            data = json.loads(_read(path, MAX_REPORT), object_pairs_hook=_unique)
            raw = _read(path.with_name("soak.json"), MAX_REPORT)
            _require(data["schema"] == SCHEMA and data["soak_sha256"] == hashlib.sha256(raw).hexdigest())
            measurement = cls(
                data["lane"],
                data["workload"],
                data["revision"],
                data["runtime_sha256"],
                data["inputs_sha256"],
                data["run_id"],
                json.loads(raw, object_pairs_hook=_unique),
            )
            measurement.samples(0)
            _require(all(data[k] == v for k, v in measurement.identity().items()))
            _require(data["started_utc"] == measurement.report["started_utc"])
            return measurement, data
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError, AttributeError) as exc:
            raise ValueError("invalid benchmark or changed soak.json") from exc


def _values(rows: list[Json], metric: str) -> list[float]:
    source = "trend" if metric.startswith("growth_") else "metrics"
    values = []
    for row in rows:
        number = row[source].get(metric)
        if number is None:
            continue
        _require(_number(number) and (source == "trend" or number >= 0))
        if metric == "sampled_rss_mib" and number == 0:
            continue
        values.append(float(number))
    return values


def _compare_rule(rule: Rule, name: str, current: list[Json], prior: list[Json] | None) -> Json:
    current_values = _values(current, rule.metric)
    old = _values(prior or [], rule.metric)
    row: Json = dict(
        probe=name,
        metric=rule.metric,
        statistic=rule.statistic,
        samples=len(current_values),
        baseline_samples=len(old),
        value=None,
        baseline=None,
        delta=None,
        tolerance=None,
        status="insufficient",
    )
    if len(current_values) < rule.min_samples or len(current_values) != len(current):
        return row
    statistic = STATISTICS[rule.statistic]
    row["value"] = statistic(current_values)
    if prior is None:
        row["status"] = "baseline"
        return row
    if len(old) < rule.min_samples or len(old) != len(prior):
        return row
    center = statistics.median(old)
    mad = statistics.median(abs(v - center) for v in old)
    row["baseline"] = statistic(old)
    row["delta"] = row["value"] - row["baseline"]
    row["tolerance"] = max(
        rule.noise_floor, abs(row["baseline"]) * (rule.percent / 100), mad * rule.mad_factor
    )
    _require(_number(row["tolerance"]) and _number(row["delta"]))
    row["status"] = "regression" if row["delta"] > row["tolerance"] else "pass"
    return row


def compare(current: Measurement, baseline: Measurement | None = None, policy: Policy = Policy()) -> Json:
    """Apply the same policy to both raw sample sets. Never execute probes."""
    source = current.report
    new = current.samples(policy.discard_rounds)
    old = baseline.samples(policy.discard_rounds) if baseline else {}
    comparisons: list[Json] = []
    differences = []
    if baseline:
        reference = baseline.identity()
        differences = [k for k, v in current.identity().items() if v != reference[k]]
        if new.keys() != old.keys():
            differences.append("probes")
        if baseline.run_id == current.run_id:
            differences.append("same_run")
    if not new or (baseline and not old):
        status = "failed"
    elif differences:
        status = "incompatible"
    else:
        comparisons = [
            _compare_rule(rule, name, new[name], old.get(name))
            for name in sorted(new)
            for rule in policy.rules
        ]
        statuses = {row["status"] for row in comparisons}
        status = next(v for v in ("regression", "insufficient", "pass", "baseline") if v in statuses)
    summary = dict(
        planned=source["summary"]["planned"],
        completed=source["summary"]["completed"],
        probes=len(new),
        regressions=sum(c["status"] == "regression" for c in comparisons),
        insufficient=sum(c["status"] == "insufficient" for c in comparisons),
    )
    return dict(
        schema=SCHEMA,
        version=source["version"],
        run_id=current.run_id,
        started_utc=source["started_utc"],
        revision=current.revision,
        policy=asdict(policy),
        baseline_id=baseline.run_id if baseline else None,
        differences=differences,
        status=status,
        summary=summary,
        comparisons=comparisons,
        **current.identity(),
    )


def _history_index(directory: Path) -> list[tuple[str, str, Path]]:
    """Scan only the compact manifests. Raw samples are validated on demand."""
    entries = []
    for folder in directory.iterdir():
        if linked(folder) or not folder.is_dir():
            continue
        path = folder / "benchmark.json"
        if not path.is_file():
            continue
        record = json.loads(_read(path, MAX_REPORT), object_pairs_hook=_unique)
        _require(isinstance(record, dict) and record.get("schema") == SCHEMA)
        _require(isinstance(record.get("started_utc"), str) and isinstance(record.get("run_id"), str))
        entries.append((record["started_utc"], record["run_id"], path))
    return entries


def history(directory: Path, *, limit: int = 20) -> list[Json]:
    """Read recent runs from direct child directories. No hidden or transitive baseline selection."""
    _require(type(limit) is int and limit > 0 and directory.is_dir(), "invalid history directory or limit")
    records = []
    for started, run_id, path in heapq.nlargest(limit, _history_index(directory)):
        current, record = Measurement.load_record(path)
        _require(current.run_id == run_id and current.report["started_utc"] == started)
        _require(
            record.get("status")
            in ("pass", "baseline", "regression", "incompatible", "insufficient", "failed")
        )
        records.append(
            dict(
                run_id=current.run_id,
                started_utc=current.report["started_utc"],
                lane=current.lane,
                workload=current.workload,
                revision=current.revision,
                status=record["status"],
                baseline_id=record.get("baseline_id"),
            )
        )
    return records


def run(
    suite: Path,
    output: Path,
    *,
    lane: str,
    workload: str,
    revision: str,
    execute: bool = False,
    inputs: tuple[Path, ...] = (),
    baseline: Measurement | None = None,
    plan: Plan = Plan(rounds=6),
    policy: Policy = Policy(),
) -> Json:
    """Only explicit execution is allowed. Create a fresh archive with the manifest written last."""
    _require(execute is True, "review the trusted suite and grant --execute")
    for label in (lane, workload, revision):
        _label(label)
    runtime = _runtime()
    fixtures = _inputs(inputs)
    output.mkdir(parents=True, exist_ok=False)
    report = soak(suite, execute=execute, plan=plan)
    _require(fixtures == _inputs(inputs), "fixture changed during measurement")
    measurement = Measurement(lane, workload, revision, runtime, fixtures, uuid.uuid4().hex, report)
    record = compare(measurement, baseline, policy)
    raw = json.dumps(report, ensure_ascii=False, allow_nan=False).encode()
    record["soak_sha256"] = hashlib.sha256(raw).hexdigest()
    manifest = json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2).encode()
    _require(max(len(manifest), len(raw)) <= MAX_REPORT, "report too large; split this run")
    for file, data in [
        ("soak.json", raw),
        ("soak.html", render(report).encode()),
        ("index.html", _html(record).encode()),
        ("benchmark.json", manifest),
    ]:
        with (output / file).open("xb") as f:
            f.write(data)
    return record


_LABELS = {
    "pass": "符合预算",
    "baseline": "已记录基线",
    "regression": "超出预算",
    "failed": "运行失败",
    "insufficient": "样本不足",
    "incompatible": "条件不一致",
}


def _html(record: Json) -> str:
    """Keep the overall performance verdict distinct from the underlying soak result."""

    def value(number: float | None) -> str:
        return "—" if number is None else f"{number:,.3f}".rstrip("0").rstrip(".")

    rows = []
    for c in record["comparisons"]:
        sample = f"{c['baseline_samples']} / {c['samples']}"
        description = " · ".join(escape(c[k]) for k in ("probe", "statistic"))
        numbers = "".join(f"<td>{value(c[k])}</td>" for k in ("baseline", "value", "delta", "tolerance"))
        rows.append(
            f"<tr><th>{escape(c['metric'])}<small>{description}</small></th><td>{sample}</td>{numbers}"
            f'<td><b class="{c["status"]}">{_LABELS[c["status"]]}</b></td></tr>'
        )
    table = (
        '<div tabindex="0"><table><thead><tr><th>指标与探针</th><th>样本 基线 / 本次</th><th>基线</th>'
        "<th>本次</th><th>差值</th><th>容差</th><th>结果</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )
    reason = "核对稳定性明细后重新运行。"
    if record["differences"]:
        reason = "以下条件不一致，请使用同一环境下的独立测量。 " + escape(", ".join(record["differences"]))
    status = record["status"]
    subtitle = "　/　".join(escape(record[k]) for k in ("lane", "workload", "revision"))
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>性能基准 · Agent Plugin Check</title>
<style>
:root{{color-scheme:light dark;--paper:#f8f8f6;--ink:#172a38;--accent:#116353;--alert:#a83629;--line:#c8d0d5}}
@media(prefers-color-scheme:dark){{:root{{--paper:#131c25;--ink:#e7edf3;--accent:#87dccc;--alert:#ffac98;--line:#526371}}}}
body{{background:var(--paper);color:var(--ink);font:15px/1.6 system-ui,sans-serif;
max-width:1080px;padding:4vw;margin:auto;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}}
header,footer{{display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;font-size:13px}}
header{{border-top:4px solid var(--ink);padding-top:12px;letter-spacing:1px}}
h1{{font-size:clamp(23px,3vw,34px);margin:2em 0 0}}
a,.pass,.baseline{{color:var(--accent)}}b{{color:var(--alert)}}
div{{overflow:auto;margin:2.6em 0}}table{{border-collapse:collapse;width:100%;white-space:nowrap}}
td,th{{text-align:right;padding:14px 12px;border-bottom:1px solid var(--line)}}th:first-child{{text-align:left}}
small{{display:block;font-weight:400;opacity:.78}}footer{{border-top:1px solid var(--line);margin-top:3em;padding-top:1em}}
</style><header><strong>AGENT PLUGIN CHECK / 性能基准</strong><time>{escape(record["started_utc"])}</time></header>
<h1><b class="{status}">{_LABELS[status]}</b></h1><p>{subtitle}</p>
{table if rows else f"<p>{reason}</p>"}
<p>耗时含进程启动与退出。RSS 和读写量为进程树采样值。差值超过容差时判为退化。</p>
<footer><span>批次 {record["run_id"][:12]}</span><a href="soak.html">查看稳定性明细 →</a></footer></html>"""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    capture = sub.add_parser(
        "run", allow_abbrev=False, help="execute a trusted suite and archive a measurement"
    )
    capture.add_argument("--suite", type=Path, required=True)
    capture.add_argument("--out", "-o", type=Path, required=True, help="new directory under history root")
    capture.add_argument("--execute", action="store_true")
    capture.add_argument(
        "--lane", required=True, help="stable anonymous machine and workload context label"
    )
    capture.add_argument("--workload", required=True, help="stable test data and protocol label")
    capture.add_argument("--revision", required=True, help="tested software version or revision label")
    capture.add_argument(
        "--input", type=Path, action="append", default=[], help="fixture file to bind, repeatable"
    )
    capture.add_argument("--jobs", type=int, default=1)
    capture.add_argument("--rounds", type=int, default=6)
    capture.add_argument("--seconds", type=int, default=90)
    capture.add_argument("--warmup-ms", type=int, default=500)
    offline = sub.add_parser("compare", allow_abbrev=False, help="compare two benchmark.json files offline")
    offline.add_argument("candidate", type=Path)
    for command in (capture, offline):
        command.add_argument(
            "--baseline", type=Path, required=command is offline, help="approved benchmark.json"
        )
        command.add_argument("--policy", type=Path)
    listing = sub.add_parser("history", allow_abbrev=False, help="list recorded results")
    listing.add_argument("directory", type=Path)
    listing.add_argument("--limit", type=int, default=20)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "history":
            print(json.dumps(history(args.directory, limit=args.limit)))
            return 0
        policy = Policy.load(args.policy) if args.policy else Policy()
        baseline = Measurement.load(args.baseline) if args.baseline else None
        if args.action == "compare":
            result = compare(Measurement.load(args.candidate), baseline, policy)
        else:
            plan = Plan(args.jobs, args.rounds, args.seconds, args.warmup_ms)
            result = run(
                args.suite,
                args.out,
                execute=args.execute,
                lane=args.lane,
                workload=args.workload,
                revision=args.revision,
                inputs=tuple(args.input),
                plan=plan,
                baseline=baseline,
                policy=policy,
            )
        print(json.dumps(result, allow_nan=False))
        return int(result["status"] not in ("pass", "baseline"))
    except OSError:
        print("cannot read inputs or create a fresh output directory", file=sys.stderr)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
    except (TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        print("invalid measurement data", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
