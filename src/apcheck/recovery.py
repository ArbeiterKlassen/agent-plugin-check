"""Verifier-issued, single-use acceptance for trusted desktop UI adapters."""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import psutil

from .attest import TrustPolicy, _LiveSigner, _pem
from .collector import PHASES, Collector
from .compatibility import Compatibility, _object, _read_bytes
from .core import Target, assess


@dataclass(frozen=True)
class Installation:
    plugin: Path
    executable: Path
    host: str
    version: str
    electron: Path | None = None
    components: tuple[Path, ...] = ()


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, reason="recovery binding mismatch"):
    if not condition:
        raise ValueError(reason)


def _environment(target: Installation, public: Path, folder: Path) -> dict:
    root = target.plugin.resolve(strict=True)
    require(not folder.resolve().is_relative_to(root) and not public.resolve().is_relative_to(root))
    probe = Collector(root, target.host, target.version, target.executable, electron=target.electron)
    name, version, fingerprint = probe.inventory
    return dict(
        host=target.host,
        version=target.version,
        executable=digest(probe.exe),
        components=[digest(p) for p in target.components],
        plugin=name,
        plugin_version=version,
        fingerprint=fingerprint,
        key=hashlib.sha256(_pem(public, private=False)).hexdigest(),
    )


def issue(target: Installation, public: Path, folder: Path, *, seconds=900, min_turns=100):
    """Create one ticket under verifier control. Never accept a ticket from a plugin."""
    require(type(seconds) is int and seconds > 0 and type(min_turns) is int and 0 < min_turns < 2**53)
    binding = _environment(target, public, folder)
    start = int(time.time())
    ticket = dict(
        schema=1,
        nonce=secrets.token_hex(32),
        start=start,
        expires=start + seconds,
        min_turns=min_turns,
        binding=binding,
    )
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (folder / "ticket.json").open("x", encoding="utf-8") as f:
        json.dump(ticket, f, sort_keys=True)


def _binding(target, public, folder):
    with (folder / "ticket.json").open("rb") as stream:
        data = stream.read(65537)
    require(len(data) <= 65536)
    ticket = json.loads(data, object_pairs_hook=_object)
    require(
        isinstance(ticket, dict)
        and set(ticket) == {"schema", "nonce", "start", "expires", "min_turns", "binding"}
    )
    require(type(ticket["schema"]) is int and ticket["schema"] == 1)
    require(all(type(ticket[k]) is int for k in ("start", "expires", "min_turns")))
    require(
        0 < ticket["min_turns"] < 2**53 and isinstance(ticket["nonce"], str) and len(ticket["nonce"]) == 64
    )
    require(not (folder / "accepted.json").exists(), "ticket already consumed")
    require(ticket["binding"] == _environment(target, public, folder))
    require(ticket["start"] <= time.time() < ticket["expires"], "expired or future ticket")
    return ticket, TrustPolicy(hashlib.sha256(data).hexdigest(), ticket["binding"]["executable"])


def capture(
    target: Installation,
    public: Path,
    folder: Path,
    signing_key: Path,
    observe: Callable[[str], dict],
    output: Path,
):
    """Request four independent live observations; sign only after all guards pass."""
    for path in (signing_key, output):
        require(not path.resolve().is_relative_to(target.plugin.resolve()))
    require(not output.exists() and not output.resolve().is_relative_to(folder.resolve()))
    require(not signing_key.resolve().is_relative_to(folder.resolve()))
    ticket, policy = _binding(target, public, folder)
    signer = _LiveSigner(signing_key, policy)
    collector = Collector(
        target.plugin,
        target.host,
        target.version,
        target.executable,
        min_turns=ticket["min_turns"],
        electron=target.electron,
        policy=policy,
    )
    row = None
    for phase in PHASES:
        event = observe(phase)
        require(_binding(target, public, folder) == (ticket, policy))
        row = collector.observe(event)
        if phase != "away":
            require(
                all(event[k] for k in ("input_editable", "sidebar_present", "no_errors")),
                "UI not ready; recovery stopped",
            )
            require(event["turns"] >= ticket["min_turns"], "insufficient history")
    if row is None:
        raise ValueError("incomplete observations")
    envelope = signer.seal(row)
    require(policy.verify(envelope, public) == row)
    require(_binding(target, public, folder) == (ticket, policy))
    with output.open("x", encoding="utf-8") as f:
        json.dump(envelope, f)


def drive(adapter):
    """Adapt a trusted UI controller to capture(). No plugin-supplied commands."""

    def observe(phase):
        if phase == "before":
            adapter.check_idle()
        elif phase == "loaded":
            adapter.restart()
        elif phase == "away":
            adapter.switch_away()
        elif phase == "returned":
            adapter.switch_back()
        return adapter.read(phase)

    return observe


def accept(target: Installation, public: Path, folder: Path, evidence: Path):
    """Validate first, then consume exactly once via exclusive receipt creation."""
    ticket, policy = _binding(target, public, folder)
    matrix = Compatibility.load(
        evidence,
        [target.host + "@" + target.version],
        None,
        policy=policy,
        public_key=public,
        min_turns=ticket["min_turns"],
    )
    if matrix is None or not matrix.verified or len(matrix.observations) != 1:
        raise ValueError("a single authenticated record is required")
    obs = next(iter(matrix.observations.values()))
    require(ticket["start"] <= datetime.fromisoformat(obs.observed_at).timestamp() < ticket["expires"])
    report = assess([Target(target.plugin)], compatibility=matrix, fingerprint=True)
    require(report["status"] == "pass" and len(report["compatibility"]) == 1)
    result = report["compatibility"][0]
    require(result["authentication"] == "verified" and result["status"] == "pass")
    require(hashlib.sha256(_read_bytes(evidence)).hexdigest() == matrix.evidence_sha256)
    require(_binding(target, public, folder) == (ticket, policy))
    receipt = dict(
        schema=1,
        context=policy.context,
        evidence_sha256=matrix.evidence_sha256,
        accepted=int(time.time()),
        observed_at=obs.observed_at,
        status="pass",
    )
    with (folder / "accepted.json").open("x", encoding="utf-8") as f:
        json.dump(receipt, f)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path)
    parser.add_argument("--host", required=True)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--electron", type=Path)
    parser.add_argument("--component", type=Path, action="append", default=[])
    parser.add_argument("--ticket", type=Path, required=True)
    parser.add_argument("--trusted-key", type=Path, required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("issue")
    create.add_argument("--seconds", type=int, default=900)
    create.add_argument("--min-turns", type=int, default=100)
    check = sub.add_parser("accept")
    check.add_argument("evidence", type=Path)
    args = parser.parse_args(argv)
    try:
        host, version = args.host.split("@", 1)
        target = Installation(args.plugin, args.exe, host, version, args.electron, tuple(args.component))
        if args.action == "issue":
            issue(target, args.trusted_key, args.ticket, seconds=args.seconds, min_turns=args.min_turns)
        else:
            accept(target, args.trusted_key, args.ticket, args.evidence)
        print(args.action + " ok")
        return 0
    except (ValueError, OSError, KeyError, TypeError, OverflowError, RecursionError, psutil.Error):
        print("recovery rejected; check scope, ticket, identity, freshness and receipt")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
