"""Discover installed hosts. Only execute a previously reviewed, unchanged plan."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .host_plan import DRIVERS, PACKAGE, VERSION_PATTERN, Plan, digest, discover, settings
from .host_worker import PHASES, REASONS, sequence, unique_fields
from .isolation import Failure, environment, owned_worker, sandbox
from .version import VERSION

BOOTSTRAP = (
    "import sys;sys.path.insert(0,sys.argv[1]);from apcheck.host_worker import main;sys.exit(main())"
)
MAX_EVENTS = 32 * 1024


def _result(data: bytes, code: int, plan: Plan, timed_out: bool):
    phase, version, cycles = "launch", plan.version, 0
    reason = ""
    observed = []
    if len(data) > MAX_EVENTS:
        raise Failure("protocol-error")
    for raw in data.splitlines():
        try:
            event = json.loads(raw, object_pairs_hook=unique_fields)
        except (ValueError, RecursionError):
            raise Failure("protocol-error") from None
        if not isinstance(event, dict) or event.keys() - {"phase", "reason", "version", "cycle"} or reason:
            raise Failure("protocol-error")
        if "phase" not in event and (set(event) != {"reason"} or event.get("reason") == "verified"):
            raise Failure("protocol-error")
        if "phase" in event:
            phase = event["phase"]
            if not isinstance(phase, str) or phase not in PHASES:
                raise Failure("protocol-error")
            if (
                ("cycle" in event) != (phase == "cleanup")
                or ("version" in event) != (phase == "initialize" and plan.request.host == "codex")
                or ("reason" in event) != (phase == "complete")
                or (phase == "complete" and event.get("reason") != "verified")
            ):
                raise Failure("protocol-error")
            observed.append(phase)
        if "version" in event:
            version = event["version"]
            if (
                plan.request.host != "codex"
                or phase != "initialize"
                or plan.version != version
                and plan.version != "unknown"
                or not isinstance(version, str)
                or not VERSION_PATTERN.fullmatch(version)
            ):
                raise Failure("protocol-error")
        if "cycle" in event:
            if (
                type(event["cycle"]) is not int
                or event["cycle"] != cycles + 1
                or event["cycle"] > plan.request.cycles
                or event.get("phase") != "cleanup"
            ):
                raise Failure("protocol-error")
            cycles += 1
        if "reason" in event:
            reason = event["reason"]
            if not isinstance(reason, str) or reason not in REASONS:
                raise Failure("protocol-error")
    if timed_out:
        reason = "timeout"
    elif not reason or (code != 0 and reason == "verified"):
        reason = "unexpected-exit"
    elif reason == "verified" and (
        phase != "complete"
        or observed != sequence(plan.request.host, plan.request.cycles)
        or cycles != plan.request.cycles
        or version == "unknown"
        or (plan.request.version and version != plan.request.version)
    ):
        reason = "protocol-error"
    return phase, reason, version, cycles


def supervise(plan: Plan):
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", "-c", BOOTSTRAP, str(PACKAGE.parent)]
    message = (json.dumps(asdict(plan)) + "\n").encode()
    if len(message) > 65536:
        raise Failure("unsafe-state")
    timed_out = False
    with sandbox() as root:
        env = environment(root)
        with (root / "progress").open("x+b") as output:
            with owned_worker(cmd, root, env, output) as proc:
                try:
                    proc.communicate(input=message, timeout=plan.request.timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
            output.seek(0)
            events = output.read(MAX_EVENTS + 1)
    return _result(events, proc.returncode, plan, timed_out)


def _row(plan: Plan):
    req = plan.request
    driver, scope = DRIVERS[req.host]
    return {
        "host": req.host,
        "host_version": plan.version,
        "driver": driver,
        "scope": scope,
        "status": "planned" if plan.ready else "skipped",
        "phase": "discover",
        "reason": plan.reason,
        "duration_ms": 0,
        "cycles": req.cycles,
        "completed_cycles": 0,
        "turns": req.turns,
        "timeout_s": req.timeout_s,
        "plan_sha256": plan.fingerprint,
        "executable_sha256": plan.executable_sha256,
    }


def _run(plan: Plan, row):
    start = time.monotonic_ns()
    phase, reason, version, cycles = "preflight", "run-error", plan.version, 0
    try:
        # Discovery already preceded approval comparison. Check again directly
        # before each host (the other drill can run for several minutes).
        if discover(plan.request).fingerprint != plan.fingerprint:
            raise Failure("plan-changed")
        phase = "launch"
        phase, reason, version, cycles = supervise(plan)
        if discover(plan.request).fingerprint != plan.fingerprint:
            phase, reason = "cleanup", "plan-changed"
    except Failure as exc:
        reason = str(exc)
        if reason == "cleanup-failed":
            phase = "cleanup"
    except (OSError, ValueError, subprocess.SubprocessError):
        reason = "run-error"
    row.update(
        status="pass" if reason == "verified" else "fail",
        phase=phase,
        reason=reason,
        host_version=version,
        completed_cycles=cycles,
        duration_ms=(time.monotonic_ns() - start) // 1_000_000,
    )


def report(plans: list[Plan], approval: str | None):
    started = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    fingerprint = digest([plan.fingerprint for plan in plans])
    runs = [_row(p) for p in plans]
    changed = approval is not None and approval != fingerprint
    if approval is not None:
        for plan, row in zip(plans, runs):
            if changed:
                row.update(status="fail", phase="preflight", reason="plan-changed")
            elif plan.ready:
                _run(plan, row)
    counts = {state: sum(r["status"] == state for r in runs) for state in ("pass", "fail", "skipped")}
    status = (
        "planned"
        if approval is None
        else "fail"
        if counts["fail"]
        else "incomplete"
        if counts["skipped"]
        else "pass"
    )
    return {
        "schema": "apcheck.hosts/1",
        "version": VERSION,
        "started_utc": started,
        "status": status,
        "plan_sha256": fingerprint,
        "summary": {
            "planned": len(runs),
            "completed": counts["pass"] + counts["fail"],
            "passed": counts["pass"],
            "failed": counts["fail"],
            "skipped": counts["skipped"],
        },
        "runs": runs,
    }


def junit(result) -> bytes:
    """Only public summary fields. Planned and unavailable hosts count as skipped."""
    rows = result["runs"]
    suite = ET.Element(
        "testsuite",
        name="apcheck.hosts",
        tests=str(len(rows)),
        failures=str(sum(r["status"] == "fail" for r in rows)),
        skipped=str(sum(r["status"] in {"planned", "skipped"} for r in rows)),
        time=f"{sum(r['duration_ms'] for r in rows) / 1000:.3f}",
    )
    for r in rows:
        case = ET.SubElement(
            suite, "testcase", classname=r["scope"], name=r["driver"], time=f"{r['duration_ms'] / 1000:.3f}"
        )
        if r["status"] != "pass":
            ET.SubElement(
                case,
                "failure" if r["status"] == "fail" else "skipped",
                message=f"{r['status']} {r['phase']} {r['reason']}",
            )
    return ET.tostring(suite, encoding="utf-8", xml_declaration=True)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument(
        "--config", type=Path, help="Local TOML profile with exact executable paths or budgets"
    )
    cli.add_argument("--executable", help="Absolute executable for one --host, without --config")
    cli.add_argument(
        "--host",
        action="append",
        choices=tuple(DRIVERS),
        help="Narrow selection. Repeat for multiple hosts",
    )
    cli.add_argument("--show-paths", action="store_true", help="Include local paths in console review only")
    cli.add_argument("--output", type=Path, help="New directory for hosts.json (required with --approve)")
    cli.add_argument(
        "--approve", metavar="SHA256", help="Run only if the entire plan still has this digest"
    )
    opts = cli.parse_args(argv)
    if opts.approve is not None and (not opts.output or not re.fullmatch("[0-9a-f]{64}", opts.approve)):
        cli.error("--approve requires a lowercase plan SHA-256 and --output NEW_DIRECTORY")
    try:
        requests = settings(opts.config, opts.host, executable=opts.executable)
        plans = [discover(request) for request in requests]
        if opts.output:
            opts.output.mkdir(mode=0o700, parents=True, exist_ok=False)
        result = report(plans, opts.approve)
        if opts.output:
            with (opts.output / "junit.xml").open("xb") as xml:
                xml.write(junit(result))
            with (opts.output / "hosts.json").open("x", encoding="utf-8", newline="\n") as out:
                json.dump(result, out, indent=2, ensure_ascii=True)
                out.write("\n")
    except (ValueError, OSError, RuntimeError):
        print("Check profile, local input files and new output directory.", file=sys.stderr)
        return 2
    for p, r in zip(plans, result["runs"]):
        print(
            f"{r['host']} {r['host_version']} [{r['scope']}] {r['status']} {r['phase']} {r['reason']} "
            f"({r['completed_cycles']}/{r['cycles']} cycles, {r['turns']} turns, {r['duration_ms']} ms)"
        )
        if p.executable_sha256:
            print("  executable_sha256", p.executable_sha256)
        if opts.show_paths:
            print("  local", json.dumps([p.path, p.browser, *p.request.track], ensure_ascii=True))
    print("plan_sha256", result["plan_sha256"])
    print("status", result["status"])
    return 0 if result["status"] in {"planned", "pass"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
