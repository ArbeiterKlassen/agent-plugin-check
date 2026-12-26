"""Collect an ordered UI regression over a local pipe, never logging UI payloads."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

from .attest import TrustPolicy, _LiveSigner, add_arguments, policy_for
from .compatibility import CHECKS, _host, _object, _parse
from .core import Target, assess
from .electron import inspect_entry
from .trace import RecoveryTrace

FIELDS = {"phase", "pid", "thread"}
SNAPSHOT = FIELDS | {"last", "turns", "sidebar_present", "input_editable", "no_errors"}
OBSERVATIONS = ("sidebar_present", "input_editable", "no_errors")
PHASES = ("before", "loaded", "away", "returned")


def _require(test: object) -> None:
    if not test:
        raise ValueError("invalid or inconsistent observation")


class Collector:
    """One-use recorder. A harness must independently observe all UI facts."""

    def __init__(
        self,
        plugin: Path,
        host: str,
        version: str,
        executable: Path,
        *,
        min_turns: int = 100,
        electron: Path | None = None,
        policy: TrustPolicy | None = None,
    ):
        self.host, self.version = _host(host, version)
        self.plugin = plugin.absolute()
        self.exe = executable.resolve(strict=True)
        self.electron = electron.resolve(strict=True) if electron else None
        _require(type(min_turns) is int and min_turns > 0 and self.exe.is_file())
        if self.electron:
            _require(self.electron.parent == self.exe.parent)
        self.min_turns = min_turns
        self.policy = policy
        self.inventory = self._inspect()
        self.trace = RecoveryTrace()
        self.checks = dict.fromkeys(CHECKS, False)
        self.stage = 0
        self.before_process: psutil.Process | None = None
        self.started = 0.0
        self.first_turns = 0
        self.failed = False

    def _inspect(self) -> tuple[str, str, str]:
        if self.policy is not None:
            self.policy.check_executable(self.exe)
        if self.electron:
            _require(inspect_entry(self.electron)[1] == self.version)
        result = assess([Target(self.plugin)], fingerprint=True)
        inv = result["inventory"][0]
        _require(result["status"] == "pass" and inv.get("version") and inv.get("artifact_sha256"))
        return inv["name"], inv["version"], inv["artifact_sha256"]

    def _row(self, trace=None):
        target, plugin_version, fingerprint = self.inventory
        row: dict = dict(
            host=self.host,
            host_version=self.version,
            source="recorded",
            target=target,
            plugin_version=plugin_version,
            artifact_sha256=fingerprint,
            observed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            checks=dict(self.checks),
        )
        if trace is not None:
            row["trace"] = trace
        else:
            row["checks"]["no_errors"] = False
        return row

    def observe(self, event: dict) -> dict | None:
        _require(not self.failed and self.stage < len(PHASES))
        self.failed = True
        _require(isinstance(event, dict))
        phase = PHASES[self.stage]
        fields = FIELDS if phase == "away" else SNAPSHOT
        if phase == "returned":
            fields = fields | {"plugin_loaded", "tools_ready", "no_message"}
        _require(event.keys() == fields and event["phase"] == phase)
        pid = event["pid"]
        _require(type(pid) is int and pid > 0)
        process = psutil.Process(pid)
        _require(Path(process.exe()).resolve() == self.exe and process.is_running())
        _require(self.inventory == self._inspect())
        trace = None
        if phase == "away":
            self.trace.away(pid, event["thread"])
        else:
            for field in OBSERVATIONS:
                _require(type(event[field]) is bool)
                self.checks[field] = event[field] and (phase == "before" or self.checks[field])
            args = (pid, event["thread"], event["last"], event["turns"])
            if phase == "before":
                self.trace.before(*args)
                self.before_process = process
                self.first_turns = event["turns"]
                self.checks["long_history"] = self.first_turns >= self.min_turns
                self.started = time.time()
            elif phase == "loaded":
                _require(self.before_process is not None and not self.before_process.is_running())
                _require(process.create_time() >= self.started)
                self.trace.loaded(*args)
                self.checks["cold_start"] = True
            else:
                trace = self.trace.returned(*args)
                self.checks["history_loaded"] = trace["before"] == trace["loaded"] == trace["returned"]
                for key in ("plugin_loaded", "tools_ready", "no_message"):
                    _require(type(event[key]) is bool)
                    self.checks[key] = event[key]
                self.checks["no_message"] &= self.first_turns == event["turns"]
        _require(process.is_running())
        self.stage += 1
        self.failed = False
        return self._row(trace) if trace else None

    def incomplete(self) -> dict:
        self.failed = True
        return self._row()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path)
    parser.add_argument("--host", required=True, help="host@version")
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--electron", type=Path, help="verify the Electron resources entry at every phase")
    parser.add_argument("--min-turns", type=int, default=100)
    parser.add_argument("--out", required=True, type=Path)
    add_arguments(parser, signing=True)
    args = parser.parse_args(argv)
    try:
        if args.out.resolve().is_relative_to(args.plugin.resolve()) or args.out.exists():
            parser.error("choose a new evidence file outside the plugin")
        policy = policy_for(args.signing_key, args.evidence_context, args.host_sha256)
        signer = None
        if policy is not None:
            if args.signing_key.resolve(strict=True).is_relative_to(args.plugin.resolve()):
                parser.error("keep attestation keys outside the plugin")
            signer = _LiveSigner(args.signing_key, policy)
        host, version = args.host.split("@", 1)
        collector = Collector(
            args.plugin,
            host,
            version,
            args.exe,
            min_turns=args.min_turns,
            electron=args.electron,
            policy=policy,
        )
    except (ValueError, OSError, KeyError, TypeError):
        print("preflight failed; verify target and host", file=sys.stderr)
        return 2
    row = None
    try:
        for phase in PHASES:
            print("ready " + phase, file=sys.stderr, flush=True)
            data = sys.stdin.buffer.readline(1024 * 1024 + 1)
            _require(data.endswith(b"\n") and len(data) <= 1024 * 1024)
            row = collector.observe(json.loads(data.decode("utf-8"), object_pairs_hook=_object))
    except (ValueError, OSError, KeyError, TypeError, RecursionError, OverflowError, psutil.Error):
        print("incomplete at " + phase, file=sys.stderr)
        row = collector.incomplete()
    try:
        if row is None:
            raise ValueError("missing final record")
        status = _parse(row, None, datetime.now(timezone.utc)).status
        if signer is not None and (status != "pass" or collector.failed or collector.stage != len(PHASES)):
            print("capture did not pass; no signed evidence written", file=sys.stderr)
            return 1
        document = signer.seal(row) if signer else {"schema": 1, "records": [row]}
        args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as out:
            json.dump(document, out, indent=2)
        print(status)
        return int(status != "pass")
    except (ValueError, OSError, TypeError):
        print("unable to validate or save evidence", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
