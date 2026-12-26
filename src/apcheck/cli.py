from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from .attest import add_arguments, policy_for
from .compatibility import Compatibility
from .core import Target, _assess, discover, policy_file, previous
from .maintenance import Refused, admission, state_dir
from .reports import write_reports
from .rules import RuleSet
from .runners import load_suite, run_one
from .scheduler import snapshot
from .version import VERSION


def evaluate(a, targets, policy, prior):
    rules = RuleSet.load(a.rules) if a.rules else None
    trust = policy_for(a.trusted_key, a.evidence_context, a.host_sha256)
    if a.trusted_key:
        key = a.trusted_key.resolve(strict=True)
        if key.is_relative_to(a.out.resolve()) or any(
            key.is_relative_to(t.path.expanduser().resolve()) for t in targets
        ):
            raise ValueError("supply the pinned public key outside the plugin and report trees")
    compatibility = Compatibility.load(
        a.host_evidence,
        a.require_host,
        a.max_evidence_days,
        policy=trust,
        public_key=a.trusted_key,
        min_turns=a.min_recorded_turns,
    )
    if a.fingerprint or compatibility is not None:
        # A report written after the scan would immediately invalidate its own binding.
        output = a.out.resolve()
        evidence = a.host_evidence.resolve() if a.host_evidence else None
        for target in targets:
            if target.external or (not a.fingerprint and target.host.endswith("-skills")):
                continue
            root = target.path.expanduser().resolve()
            if output.is_relative_to(root) or (evidence and evidence.is_relative_to(root)):
                raise ValueError("store reports and host evidence outside the release tree")
    if a.operation == "" or a.resolve == "":
        raise ValueError("empty maintenance ID")
    if (a.operation or a.resolve or a.expect_version) and not a.electron:
        raise ValueError("maintenance options require --electron")
    if a.operation and not a.suite:
        raise ValueError("--operation requires --suite and --execute")
    if a.resolve and a.suite:
        raise ValueError("--resolve cannot execute a suite")
    if a.electron and a.suite and not a.operation:
        raise ValueError("use a stable --operation ID for an Electron suite")
    if (a.resolve or a.operation) and not a.expect_version.strip():
        raise ValueError("specify --expect-version for maintenance or recovery")
    steps = load_suite(a.suite, a.execute) if a.suite else []
    if a.update_log:
        targets.append(Target(a.update_log, host="update-log"))
    if a.electron:
        targets.append(
            Target(
                a.electron.resolve(),
                name="host",
                host="electron",
                expected="" if a.operation else a.expect_version,
            )
        )
    runs: list[dict] = []
    names = [s["name"] for s in steps]

    def scan(planned=(), refusal=None):
        if a.electron and not (a.operation or a.resolve) and (state_dir(a.electron) / "pending").exists():
            refusal = ("PENDING", "上次维护尚未确认恢复。请核对宿主和历史。")
        result = _assess(
            targets,
            policy=policy,
            baseline=prior,
            gate=a.gate,
            probes=runs,
            planned=planned,
            refusal=refusal,
            tasks=snapshot() if a.dsh_tasks else None,
            fingerprint=a.fingerprint,
            compatibility=compatibility,
            rules=rules,
        )
        result["skipped_probes"] = names[len(runs) :]
        return result

    def execute(begin=None):
        result = scan(names)
        if result["status"] == "fail" or not steps:
            return result
        if begin:
            targets[-1] = replace(
                targets[-1], expected=a.expect_version, identity=result["inventory"][-1]["application"]
            )
            begin(targets[-1].identity)
        for step in steps:
            runs.append(run_one(step, a.suite.resolve().parent))
            if begin:
                # Check the on-disk entry before permitting the next step, even on exit 0.
                result = scan(names[len(runs) :])
                if result["status"] == "fail":
                    return result
        return result if begin else scan()

    if not (a.operation or a.resolve):
        return execute()
    try:
        with admission(a.electron, a.operation or a.resolve, bool(a.resolve)) as (begin, finish, identity):
            if a.resolve:
                targets[-1] = replace(targets[-1], identity=identity)
            result = execute(begin if a.operation else None)
            if result["status"] == "pass":
                finish()
            return result
    except Refused as exc:
        return scan(refusal=exc.args)


def main(argv=None):
    p = argparse.ArgumentParser(prog="apcheck", description="Local acceptance for agent plugins and skills")
    p.add_argument("--version", action="version", version=VERSION)
    p.add_argument(
        "paths", nargs="*", type=Path, help="plugin directories, .tgz, .tar.gz or .zip artifacts"
    )
    p.add_argument("--codex", type=Path, help="Codex home with plugins/cache and skills")
    p.add_argument("--dsh", type=Path, help="DSH profile containing package.json")
    p.add_argument("--skills", type=Path, action="append", default=[], help="parent of skill folders")
    p.add_argument("--suite", type=Path, help="trusted local TOML test plan")
    p.add_argument("--electron", type=Path, help="installed Electron resources directory")
    p.add_argument("--update-log", type=Path, help="audit a DSH maintenance log offline")
    p.add_argument("--dsh-tasks", action="store_true", help="query Windows DSH maintenance tasks read-only")
    p.add_argument("--expect-version", default="", help="required installed version after each step")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--operation", help="single-use maintenance ID for this host")
    group.add_argument("--resolve", help="acknowledge a recovered batch after manual verification")
    p.add_argument("--execute", action="store_true", help="allow processes declared in the suite")
    p.add_argument("--gate", choices=["error", "review", "new"], default="error")
    p.add_argument("--baseline", type=Path)
    p.add_argument(
        "--fingerprint", action="store_true", help="bind a bounded release tree including assets to SHA-256"
    )
    p.add_argument(
        "--host-evidence", type=Path, help="read offline host observations (implies --fingerprint)"
    )
    p.add_argument(
        "--require-host",
        action="append",
        default=[],
        metavar="HOST@VERSION",
        help="require a matching real-host record for each plugin; repeatable",
    )
    p.add_argument("--max-evidence-days", type=int, help="limit age of host evidence in days")
    p.add_argument("--min-recorded-turns", type=int, help="independent minimum length for captured history")
    add_arguments(p, signing=False)
    p.add_argument("--policy", type=Path)
    p.add_argument(
        "--rules",
        action="append",
        type=Path,
        default=[],
        help="local TOML rule file or directory; repeatable",
    )
    p.add_argument(
        "--list-rules", action="store_true", help="validate and list custom rules without scanning"
    )
    p.add_argument("-o", "--out", type=Path, default=Path("reports"))
    a = p.parse_args(argv)
    try:
        if a.list_rules:
            defaults = vars(p.parse_args([]))
            if not a.rules or any(
                v != defaults[k] for k, v in vars(a).items() if k not in ("rules", "list_rules")
            ):
                raise ValueError("--list-rules accepts only --rules inputs")
            print(json.dumps(RuleSet.load(a.rules).describe(), indent=2))
            return 0
        if a.execute and not a.suite:
            raise ValueError("--execute requires --suite")
        if a.gate == "new" and not a.baseline:
            raise ValueError("--gate new requires --baseline")
        if a.baseline and a.baseline.resolve() == (a.out / "report.json").resolve():
            raise ValueError("baseline must be separate")
        if a.host_evidence and any(
            a.host_evidence.resolve() == (a.out / name).resolve()
            for name in ("report.json", "junit.xml", "report.sarif", "index.html")
        ):
            raise ValueError("host evidence must be separate")
        policy = policy_file(a.policy)
        prior = previous(a.baseline)
        targets = [Target(x) for x in a.paths] + discover(a.codex, a.dsh, a.skills)
        result = evaluate(a, targets, policy, prior)
        write_reports(result, a.out)
        print(
            result["status"].upper(),
            *(f"{k}={v}" for k, v in result["summary"].items()),
            "probes=" + str(len(result["probes"])),
            "skipped=" + str(len(result["skipped_probes"])),
        )
        print(a.out / "index.html")
        return int(result["status"] == "fail")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        print(f"apcheck: {type(e).__name__} {str(e)[:160]}", file=sys.stderr)
        return 2
