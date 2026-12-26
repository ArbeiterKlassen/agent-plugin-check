"""One-shot privacy adapter for a trusted, external UI test harness."""

from __future__ import annotations

import hmac
import secrets

import psutil


def _process(pid: int) -> str:
    if type(pid) is not int or pid <= 0:
        raise ValueError("expected a live host PID")
    try:
        started = psutil.Process(pid).create_time()
    except (psutil.Error, OverflowError, OSError) as exc:
        raise ValueError("cannot identify the observed host process") from exc
    return f"{pid}/{started.hex()}"


class RecoveryTrace:
    """Capture a single run in order. Never infer that a UI check passed."""

    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)
        self._rows: dict = {}

    def _tag(self, field: str, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"missing {field} observation")
        return hmac.digest(self._key, field.encode() + b"\0" + value.encode(), "sha256").hex()

    def _snapshot(self, thread: str, last: str, turns: int) -> dict:
        if type(turns) is not int or not 0 < turns < 2**53:
            raise ValueError("invalid turn count")
        return dict(thread=self._tag("thread", thread), last=self._tag("last", last), turns=turns)

    def _expect(self, count: int) -> None:
        if len(self._rows) != count or not self._key:
            raise ValueError("expected before, loaded, away, returned in order, once per run")

    def before(self, pid: int, thread: str, last: str, turns: int) -> None:
        self._expect(0)
        self._rows.update(
            process_before=self._tag("process", _process(pid)),
            before=self._snapshot(thread, last, turns),
        )

    def loaded(self, pid: int, thread: str, last: str, turns: int) -> None:
        self._expect(2)
        self._rows.update(
            process_after=self._tag("process", _process(pid)),
            loaded=self._snapshot(thread, last, turns),
        )

    def _same_host(self, pid: int) -> None:
        if self._tag("process", _process(pid)) != self._rows["process_after"]:
            raise ValueError("host changed during the switch")

    def away(self, pid: int, thread: str) -> None:
        self._expect(4)
        self._same_host(pid)
        self._rows["away_thread"] = self._tag("thread", thread)

    def returned(self, pid: int, thread: str, last: str, turns: int) -> dict:
        self._expect(5)
        self._same_host(pid)
        self._rows["returned"] = self._snapshot(thread, last, turns)
        self._key = b""
        return dict(self._rows)
