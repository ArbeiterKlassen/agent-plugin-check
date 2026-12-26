"""Ed25519 envelopes for one live recovery. No key generation or import-and-sign CLI."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .checks import linked
from .compatibility import _decode, _parse

PURPOSE = "apcheck/host-observation/1"
KEY_LIMIT = 16 * 1024
CONTEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
HOST_DIGEST = re.compile(r"[a-f0-9]{64}")


def add_arguments(parser: argparse.ArgumentParser, *, signing: bool) -> None:
    group = parser.add_argument_group("Authenticated recovery evidence")
    if signing:
        group.add_argument("--signing-key", type=Path, help="collector-only Ed25519 PKCS8 PEM file")
    else:
        group.add_argument(
            "--trusted-key", type=Path, help="independently pinned Ed25519 public key PEM file"
        )
    group.add_argument("--evidence-context", help="unique verifier-issued release/run ID")
    group.add_argument("--host-sha256", help="SHA-256 of the approved host executable")


def policy_for(key: Path | None, context: str | None, digest: str | None) -> TrustPolicy | None:
    if key is None and context is None and digest is None:
        return None
    if key is None or not context or not digest:
        raise ValueError("attestation needs a key, --evidence-context and --host-sha256 together")
    return TrustPolicy(context, digest)


def _require(condition: object, message: str = "invalid host attestation") -> None:
    if not condition:
        raise ValueError(message)


def _pem(path: Path, *, private: bool) -> bytes:
    """Load one bounded, regular key supplied by the operator, never by the plugin."""
    _require(not linked(path) and stat.S_ISREG(path.stat().st_mode), "invalid attestation key")
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        _require(stat.S_ISREG(info.st_mode) and info.st_size <= KEY_LIMIT, "invalid attestation key")
        if private:
            _require(info.st_nlink == 1, "private key must not be hard-linked")
            if os.name == "posix":
                _require(not info.st_mode & 0o077, "restrict private key permissions to its owner")
        data = stream.read(KEY_LIMIT + 1).strip()
    name = b"PRIVATE KEY" if private else b"PUBLIC KEY"
    _require(
        len(data) <= KEY_LIMIT
        and data.startswith(b"-----BEGIN " + name + b"-----")
        and data.endswith(b"-----END " + name + b"-----")
        and data.count(b"-----BEGIN ") == 1,
        "expected one PEM attestation key",
    )
    return data


@dataclass(frozen=True)
class TrustPolicy:
    """Trusted inputs are chosen before the run, independently of the submitted record."""

    context: str
    host_sha256: str

    def __post_init__(self) -> None:
        _require(isinstance(self.context, str) and CONTEXT.fullmatch(self.context), "invalid run context")
        _require(
            isinstance(self.host_sha256, str)
            and HOST_DIGEST.fullmatch(self.host_sha256)
            and self.host_sha256 != "0" * 64,
            "invalid pinned host digest",
        )

    def check_executable(self, executable: Path) -> None:
        with executable.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        _require(actual == self.host_sha256, "host executable does not match the pinned digest")

    def verify(self, envelope: dict, key_path: Path) -> dict:
        """Parse the exact bytes that passed verification; never reopen submitted evidence."""
        _require(isinstance(envelope, dict) and envelope.keys() == {"schema", "payload", "signature"})
        _require(type(envelope["schema"]) is int and envelope["schema"] == 2, "signed evidence required")
        _require(isinstance(envelope["payload"], str) and isinstance(envelope["signature"], str))
        _require(len(envelope["signature"]) == 88)
        try:
            key = serialization.load_pem_public_key(_pem(key_path, private=False))
            if not isinstance(key, Ed25519PublicKey):
                raise ValueError("expected an Ed25519 public key")
            signature = base64.b64decode(envelope["signature"], validate=True)
            _require(base64.b64encode(signature).decode("ascii") == envelope["signature"])
            payload = envelope["payload"].encode("utf-8")
            key.verify(signature, payload)
        except (ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm) as exc:
            raise ValueError("attestation verification failed") from exc
        return self._record(_decode(payload))

    def _record(self, claim: dict) -> dict:
        _require(
            isinstance(claim, dict) and claim.keys() == {"purpose", "context", "host_sha256", "record"}
        )
        _require(claim["purpose"] == PURPOSE)
        _require(claim["context"] == self.context, "unexpected attestation context")
        _require(claim["host_sha256"] == self.host_sha256, "unexpected attested host executable")
        row = claim["record"]
        _require(isinstance(row, dict) and row.get("source") == "recorded" and "trace" in row)
        return row


class _LiveSigner:
    """A session-scoped capability for the collector, never a generic file signing command."""

    def __init__(self, path: Path, policy: TrustPolicy):
        try:
            key = serialization.load_pem_private_key(_pem(path, private=True), password=None)
        except (TypeError, ValueError, UnsupportedAlgorithm) as exc:
            raise ValueError("cannot load attestation key") from exc
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("expected an Ed25519 private key")
        self._key: Ed25519PrivateKey | None = key
        self.policy = policy

    def seal(self, record: dict[str, Any]) -> dict[str, Any]:
        key, self._key = self._key, None
        if key is None:
            raise ValueError("signer is single-use")
        payload = json.dumps(
            dict(
                purpose=PURPOSE,
                context=self.policy.context,
                host_sha256=self.policy.host_sha256,
                record=record,
            ),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        # Validate a snapshot of the exact string being signed, not a mutable argument.
        row = self.policy._record(json.loads(payload))
        _require(
            _parse(row, None, datetime.now(timezone.utc)).status == "pass",
            "only a complete passing observation may be signed",
        )
        signature = key.sign(payload.encode("utf-8"))
        return dict(schema=2, payload=payload, signature=base64.b64encode(signature).decode("ascii"))
