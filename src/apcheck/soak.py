"""Opt-in local soak tests of trusted, repeatable probes."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import psutil

from .checks import linked
from .runners import run_one, validate
from .soak_report import render
from .version import VERSION

MAX_READ = 131072
MAX_RUNS = 500


@dataclass(frozen=True)
class Plan:
    jobs: int = 1
    rounds: int = 2
    seconds: int = 90
    warmup_ms: int = 500
    max_growth_mib: float | None = None
    max_growth_handles: int | None = None
    recover: bool = False

    def validate(self, size):
        for value, lower, upper in [
            (self.jobs, 1, 8),
            (self.rounds, 1, 100),
            (self.seconds, 1, 3600),
            (self.warmup_ms, 0, 60_000),
        ]:
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError(f"option must be an integer within {lower}..{upper}")
        if type(self.recover) is not bool:
            raise ValueError("recover must be boolean")
        if self.jobs * self.rounds * size * (1 + self.recover) > MAX_RUNS:
            raise ValueError(f"plan exceeds {MAX_RUNS} launches including possible recoveries")
        for limit in (self.max_growth_mib, self.max_growth_handles):
            if limit is not None and (type(limit) not in (int, float) or not 0 <= limit < 1e9):
                raise ValueError("invalid growth limit")
        if self.max_growth_handles is not None and type(self.max_growth_handles) is not int:
            raise ValueError("handle limit must be an integer")


def load(path, execute):
    if execute is not True:
        raise ValueError("review the trusted suite and grant --execute before running it")
    if linked(path) or not path.is_file() or path.stat().st_size > MAX_READ:
        raise ValueError("expected a regular suite file up to 128 KiB")
    with path.open("rb") as stream:
        raw = stream.read(MAX_READ + 1)
    if len(raw) > MAX_READ:
        raise ValueError("suite too large")
    try:
        data = tomllib.loads(raw.decode("utf-8-sig"))
        validate(data)
        steps = data["probe"]
        if len({s["name"] for s in steps}) != len(steps):
            raise ValueError("duplicate probe")
        for step in steps:
            # Offline, bounded repeats only. Tokenizers may download assets.
            if "encoding" in step or type(step.get("timeout", 30)) not in (int, float):
                raise ValueError("unsupported probe option")
            if not step["command"][0] or any("\x00" in arg for arg in step["command"]):
                raise ValueError("invalid command")
            if sum(c.get("repeat", 1) for c in step.get("calls", [])) > 1000:
                raise ValueError("too many calls")
            json.dumps(step.get("calls", []), allow_nan=False)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError) as exc:
        # Keep suite values, commands and arguments out of diagnostics.
        raise ValueError("invalid soak suite or unsupported option, see docs/soak.md") from exc
    return steps, hashlib.sha256(raw).hexdigest()


class Samples:
    """One sampler per process. Never estimate a trend across process restarts."""

    def __init__(self):
        self.rows: list[tuple[int, int, int | None]] = []

    def observe(self, seconds, rss, handles):
        ms = round(seconds * 1000)
        if not self.rows or ms - self.rows[-1][0] >= 100:
            self.rows.append((ms, rss, handles))

    def summary(self, warmup_ms):
        rows = [r for r in self.rows if r[0] >= warmup_ms]
        span = rows[-1][0] - rows[0][0] if rows else 0
        # Nine readings ensure at least three samples per median.
        growth = handles = None
        if len(rows) >= 9 and span >= 1000:
            n = len(rows) // 3

            def delta(values: list[int]) -> float:
                return statistics.median(values[-n:]) - statistics.median(values[:n])

            growth = delta([r[1] for r in rows]) / 1048576
            counters = [r[2] for r in rows if r[2] is not None]
            if len(counters) == len(rows):
                handles = delta(counters)
        points = self.rows[:: max(1, math.ceil(len(self.rows) / 48))]
        if points and points[-1] != self.rows[-1]:
            points.append(self.rows[-1])
        return {
            "samples": len(self.rows),
            "usable": len(rows),
            "span_ms": span,
            "growth_mib": growth,
            "growth_handles": handles,
            "series_ms_mib_handles": [[ms, round(b / 1048576, 3), h] for ms, b, h in points],
        }


def attempt(probe, base, plan, stop, remaining):
    readings = Samples()
    bounded = dict(probe, timeout=min(remaining, probe.get("timeout", 30)))
    try:
        result = run_one(bounded, base, observe=readings.observe, cancel=stop)
    except (OSError, psutil.Error, subprocess.SubprocessError, RuntimeError):
        stop.set()
        result = dict(name=probe["name"], metrics={}, passed=False, reason="runner failed")
    if result["reason"].endswith("cleanup failed") or result["metrics"].get("sampled_survivors"):
        stop.set()
    sample = readings.summary(plan.warmup_ms)
    for key, limit in [("growth_mib", plan.max_growth_mib), ("growth_handles", plan.max_growth_handles)]:
        if result["passed"] and limit is not None and (sample[key] is None or sample[key] > limit):
            result.update(
                passed=False, reason=key + (" unavailable" if sample[key] is None else " exceeded")
            )
    return dict(result, trend=sample)


def soak(suite: Path, *, execute=False, plan=Plan()):
    """Return a separate report. No approval or host compatibility record is produced."""
    steps, digest = load(suite, execute)
    plan.validate(len(steps))
    return _run(suite.resolve().parent, steps, digest, plan)


def _run(base, steps, digest, plan):
    started = time.monotonic()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    deadline = started + plan.seconds
    stop = threading.Event()
    runs: list[dict] = []
    interrupted = False

    def lane(worker):
        for cycle in range(1, plan.rounds + 1):
            for probe in steps:
                remain = deadline - time.monotonic()
                if stop.is_set() or remain <= 0:
                    return
                result = attempt(probe, base, plan, stop, remain)
                row = dict(result, worker=worker, cycle=cycle)
                if plan.recover and result["reason"].startswith(("exit ", "MCP ended without response")):
                    remain = deadline - time.monotonic()
                    if not stop.is_set() and remain > 0:
                        row["recovery"] = attempt(probe, base, plan, stop, remain)
                runs.append(row)

    with ThreadPoolExecutor(max_workers=plan.jobs) as executor:
        try:
            tasks = [executor.submit(lane, worker + 1) for worker in range(plan.jobs)]
            for task in tasks:
                task.result()
        except KeyboardInterrupt:
            interrupted = True
            stop.set()
        except Exception:
            stop.set()
            raise
    elapsed = time.monotonic() - started
    expected = len(steps) * plan.rounds * plan.jobs
    failed = sum(not r["passed"] for r in runs)
    counts = {
        "planned": expected,
        "completed": len(runs),
        "skipped": expected - len(runs),
        "failed": failed,
        "retries": sum("recovery" in r for r in runs),
        "recovered": sum(r.get("recovery", {}).get("passed", False) for r in runs),
        "rss_trends": sum(r["trend"]["growth_mib"] is not None for r in runs),
        "handle_trends": sum(r["trend"]["growth_handles"] is not None for r in runs),
    }
    over = elapsed >= plan.seconds
    return {
        "schema": "apcheck.soak/1",
        "version": VERSION,
        "suite_sha256": digest,
        "started_utc": stamp,
        "elapsed_ms": round(elapsed * 1000),
        "deadline_exceeded": over,
        "interrupted": interrupted,
        "counter": "handles" if os.name == "nt" else "fds",
        "plan": asdict(plan),
        "summary": counts,
        "status": "fail" if interrupted or over or failed or len(runs) != expected else "pass",
        "runs": sorted(runs, key=lambda r: (r["worker"], r["cycle"])),
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--suite", type=Path, required=True, help="reviewed, repeatable [[probe]] suite")
    p.add_argument("--execute", action="store_true", help="explicitly run trusted processes")
    p.add_argument("-o", "--out", type=Path, required=True, help="new report directory")
    p.add_argument("--jobs", type=int, default=1, help="independent suite workers, 1..8")
    p.add_argument("--rounds", type=int, default=2, help="rounds per worker, 1..100")
    p.add_argument("--seconds", type=int, default=90, help="shared launch and execution budget, 1..3600")
    p.add_argument("--warmup-ms", type=int, default=500, help="skip first 0..60000 ms of each process")
    p.add_argument("--max-growth-mib", type=float, help="require usable RSS trend below or at threshold")
    p.add_argument("--max-growth-handles", type=int, help="require usable descriptor trend")
    p.add_argument("--recover", action="store_true", help="retry each early exit once in a new process")
    args = vars(p.parse_args(argv))
    out, suite, execute = args.pop("out"), args.pop("suite"), args.pop("execute")
    try:
        if not execute:
            raise ValueError("review the suite and grant --execute to run trusted programs")
        plan = Plan(**args)
        steps, digest = load(suite, execute)
        plan.validate(len(steps))
        out.mkdir(parents=True, exist_ok=False)
        report = _run(suite.resolve().parent, steps, digest, plan)
        for name, body in (
            ("soak.json", json.dumps(report, ensure_ascii=False, indent=2)),
            ("index.html", render(report)),
        ):
            with (out / name).open("x", encoding="utf-8", newline="\n") as f:
                f.write(body)
    except OSError:
        print("cannot open suite or create a fresh report directory", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(report["status"].upper(), json.dumps(report["summary"]))
    return int(report["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
