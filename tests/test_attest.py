"""Synthetic four-phase control with disposable keys and no desktop involvement."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import tempfile
import time
from pathlib import Path

import psutil
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apcheck import cli, collector
from apcheck.attest import TrustPolicy, _LiveSigner
from apcheck.compatibility import Compatibility


def ephemeral_pair(directory: Path) -> tuple[Path, Path]:
    key = Ed25519PrivateKey.generate()
    signing, trusted = directory / "signing.pem", directory / "trusted.pem"
    signing.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    signing.chmod(0o600)
    trusted.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return signing, trusted


def observations():
    result = []
    for phase in collector.PHASES:
        event = dict(phase=phase, pid=19 if phase == "before" else 23, thread="control-thread")
        if phase == "away":
            event.update(thread="different-thread")
        else:
            event.update(
                last="synthetic-last", turns=246, sidebar_present=True, input_editable=True, no_errors=True
            )
        if phase == "returned":
            event.update(plugin_loaded=True, tools_ready=True, no_message=True)
        result.append(event)
    return result


class Run:
    def __init__(self, base: Path):
        self.base = base
        self.signing, self.trusted = ephemeral_pair(base)
        self.plugin = base / "fake"
        self.plugin.mkdir()
        (self.plugin / "package.json").write_text('{"name":"fake","version":"1.0","main":"index.js"}')
        (self.plugin / "index.js").write_text("export const value = 5")
        self.output = base / "envelope.json"
        self.report = base / "report"
        self.binary = base / "simulated-host"
        self.binary.write_bytes(b"fixture only")
        self.context = "protected-job-37"
        self.host = "fixture@2.0"
        self.digest = hashlib.sha256(self.binary.read_bytes()).hexdigest()

    def common(self):
        return ["--evidence-context", self.context, "--host-sha256", self.digest]

    def collect(self, monkeypatch, events, *, signed=True):
        raw = b"".join(json.dumps(item).encode() + b"\n" for item in events)
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
        args = [str(self.plugin), "--host", self.host, "--exe", str(self.binary), "--out", str(self.output)]
        if signed:
            args += ["--signing-key", str(self.signing), *self.common()]
        return collector.main(args)

    def verify_args(self, *, signed=True):
        args = [
            str(self.plugin),
            "--host-evidence",
            str(self.output),
            "--require-host",
            self.host,
            "--out",
            str(self.report),
        ]
        if signed:
            args += ["--trusted-key", str(self.trusted), *self.common()]
        return args

    def policy(self):
        return TrustPolicy(self.context, self.digest)

    def matrix(self):
        return json.loads((self.report / "report.json").read_text(encoding="utf-8"))["compatibility"][0]


@pytest.fixture
def run(monkeypatch):
    # Keep even temporary PEMs out of persistent pytest artifacts.
    with tempfile.TemporaryDirectory() as work:
        case = Run(Path(work))

        class FixtureProcess:
            active = 19
            creation_time = time.time() + 100.0

            def __init__(self, pid):
                self.pid = pid
                FixtureProcess.active = pid

            def create_time(self):
                return 1.0 if self.pid == 19 else FixtureProcess.creation_time

            def exe(self):
                return str(case.binary)

            def is_running(self):
                return self.pid == self.active

        monkeypatch.setattr(psutil, "Process", FixtureProcess)
        yield case


@pytest.fixture
def signed(run, monkeypatch):
    assert run.collect(monkeypatch, observations()) == 0
    return run


def test_cli_round_trip(signed):
    assert cli.main(signed.verify_args()) == 0
    row = signed.matrix()
    assert row["authentication"] == "verified"
    assert row["status"] == "pass"
    assert "未验签" not in row["reason"]
    raw = (signed.report / "report.json").read_text(encoding="utf-8")
    bundle = json.loads(signed.output.read_text())
    for item in (
        signed.context,
        signed.digest,
        "signature",
        "signing.pem",
        "trusted.pem",
        "control-thread",
        "synthetic-last",
        bundle["signature"],
    ):
        assert item not in raw
    assert "control-thread" not in bundle["payload"] and "synthetic-last" not in bundle["payload"]


def test_legacy_record_only_works_without_trust(run, monkeypatch):
    assert run.collect(monkeypatch, observations(), signed=False) == 0
    assert cli.main(run.verify_args()) == 2
    assert cli.main(run.verify_args(signed=False)) == 0
    assert run.matrix()["authentication"] == "unsigned"


@pytest.mark.parametrize(
    "error",
    [
        "missing-policy",
        "missing-host",
        "wrong-host",
        "wrong-key",
        "unknown-context",
        "malformed-key",
        "tamper",
        "bad-signature",
        "extra-key",
        "duplicate-outer",
        "schema",
        "no-evidence",
        "trust-in-target",
    ],
)
def test_bad_provenance_never_reports_success(signed, error):
    obj = json.loads(signed.output.read_text())
    args = signed.verify_args()
    if error == "missing-policy":
        args = signed.verify_args(signed=False)
    elif error == "missing-host":
        del args[args.index("--require-host") : args.index("--require-host") + 2]
    elif error == "wrong-host":
        args[args.index(signed.digest)] = "a" * 64
    elif error == "wrong-key":
        ephemeral_pair(signed.base)
    elif error == "unknown-context":
        args[args.index(signed.context)] = "another-build"
    elif error == "malformed-key":
        signed.trusted.write_bytes(b"not PEM")
    elif error == "tamper":
        obj["payload"] += " "
    elif error == "bad-signature":
        obj["signature"] = "!" * 88
    elif error == "extra-key":
        obj["public_key"] = signed.trusted.read_text()
    elif error == "schema":
        obj["schema"] = True
    elif error == "no-evidence":
        del args[args.index("--host-evidence") : args.index("--host-evidence") + 2]
    elif error == "trust-in-target":
        key = signed.plugin / "submitted.pem"
        key.write_bytes(signed.trusted.read_bytes())
        args[args.index(str(signed.trusted))] = str(key)
    raw = json.dumps(obj)
    if error == "duplicate-outer":
        raw = '{"schema":2,' + raw[1:]
    signed.output.write_text(raw)
    assert cli.main(args) == 2
    assert not signed.report.exists()


@pytest.mark.parametrize(
    "bad",
    [
        "crash",
        "lost-input",
        "not-enough-history",
        "mismatched-window",
        "wrong-host",
        "wrong-key",
        "key-in-target",
        "missing-context",
    ],
)
def test_failed_capture_does_not_issue_envelope(run, monkeypatch, bad):
    events = observations()
    if bad == "crash":
        events.pop()
    elif bad == "lost-input":
        events[1]["input_editable"] = False
    elif bad == "not-enough-history":
        for event in events:
            if "turns" in event:
                event["turns"] = 1
    elif bad == "mismatched-window":
        events[2]["thread"] = events[0]["thread"]
    elif bad == "wrong-host":
        run.binary.write_bytes(b"changed")
    elif bad == "wrong-key":
        run.signing = run.trusted
    elif bad == "key-in-target":
        run.signing = run.plugin / "fixture.pem"
        run.signing.write_bytes(b"not a key")
        with pytest.raises(SystemExit):
            run.collect(monkeypatch, events)
        assert not run.output.exists()
        return
    else:
        run.context = ""
    assert run.collect(monkeypatch, events) in (1, 2)
    assert not run.output.exists()


@pytest.mark.parametrize("source", ["manual", "simulated"])
def test_signer_and_verifier_disallow_non_host_claims(signed, source):
    envelope = json.loads(signed.output.read_text())
    payload = json.loads(envelope["payload"])
    record = payload["record"]
    record["source"] = source
    signer = _LiveSigner(signed.signing, signed.policy())
    with pytest.raises(ValueError):
        signer.seal(record)
    with pytest.raises(ValueError, match="single-use"):
        signer.seal(record)
    # A legitimate key by itself must not promote a manual/simulated source.
    fixture_key = serialization.load_pem_private_key(signed.signing.read_bytes(), password=None)
    envelope["payload"] = json.dumps(payload)
    envelope["signature"] = base64.b64encode(fixture_key.sign(envelope["payload"].encode())).decode()
    signed.output.write_text(json.dumps(envelope))
    assert cli.main(signed.verify_args()) == 2


def test_signed_bytes_cannot_be_substituted_after_validation(signed, monkeypatch):
    original = TrustPolicy.verify

    def substitute(self, document, key):
        data = original(self, document, key)
        signed.output.write_text("changed on disk after signature check")
        return data

    monkeypatch.setattr(TrustPolicy, "verify", substitute)
    assert cli.main(signed.verify_args()) == 0
    assert signed.matrix()["authentication"] == "verified"
    assert cli.main(signed.verify_args()) == 2


def test_verified_identity_does_not_hide_artifact_drift(signed):
    (signed.plugin / "style.css").write_text("body{}")
    assert cli.main(signed.verify_args()) == 1
    row = signed.matrix()
    assert (row["status"], row["authentication"]) == ("mismatch", "verified")


def test_partial_policy_rejected(signed):
    with pytest.raises(ValueError):
        Compatibility.load(signed.output, [signed.host], None, policy=signed.policy())
    with pytest.raises(ValueError):
        Compatibility.load(signed.output, [signed.host], None, public_key=signed.trusted)
    with pytest.raises(ValueError):
        TrustPolicy("", signed.digest)


def test_verifier_applies_its_own_minimum(signed):
    flags = signed.verify_args() + ["--min-recorded-turns"]
    assert cli.main(flags + ["0"]) == 2
    assert cli.main(flags + ["247"]) == 1
    assert signed.matrix()["status"] == "unverified"
    assert signed.matrix()["authentication"] == "verified"
    assert cli.main(flags + ["246"]) == 0


def test_missing_pin_is_rejected(signed):
    assert cli.main(signed.verify_args(signed=False) + ["--trusted-key", str(signed.trusted)]) == 2


def test_collector_rechecks_host_identity_on_every_phase(run):
    capture = collector.Collector(run.plugin, "fixture", "2.0", run.binary, policy=run.policy())
    capture.observe(observations()[0])
    run.binary.write_bytes(b"unexpected update")
    with pytest.raises(ValueError, match="pinned digest"):
        capture.observe(observations()[1])
    assert capture.failed
