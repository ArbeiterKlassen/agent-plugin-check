"""One synchronous request per sample or action on an independent, protected channel."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import asdict

from .automation import Frame


class BridgePort:
    """Transport is provided by the trusted UI harness. Never bind to a plugin endpoint."""

    def __init__(self, exchange: Callable[[dict], dict]):
        self.exchange = exchange

    def _request(self, action, **args):
        nonce = secrets.token_hex(24)
        reply = self.exchange(dict(nonce=nonce, action=action, **args))
        if type(reply) is not dict or set(reply) != {"nonce", "result"} or reply["nonce"] != nonce:
            raise ValueError("unmatched controller response")
        return reply["result"]

    def sample(self) -> Frame | None:
        data = self._request("sample")
        if data is None:
            return None
        if type(data) is not dict:
            raise ValueError("invalid controller frame")
        try:
            row = data.copy()
            for field in ("tools", "sidebar"):
                items = row[field]
                if type(items) is not list or len(items) != len(set(items)):
                    raise ValueError("duplicate or invalid controls")
                row[field] = frozenset(items)
            return Frame(**row)
        except (KeyError, TypeError):
            raise ValueError("invalid controller frame") from None

    def _act(self, action, expected, **kwargs):
        if not (expected.draft_empty and expected.idle and expected.editable and expected.no_errors):
            raise ValueError("unsafe controller state")
        payload = dict(asdict(expected), sidebar=sorted(expected.sidebar), tools=sorted(expected.tools))
        if self._request(action, expected=payload, **kwargs) is not True:
            raise ValueError("action not acknowledged")

    def restart(self, expected: Frame) -> None:
        self._act("restart", expected)

    def select(self, expected: Frame, thread: str) -> None:
        if thread not in expected.sidebar or thread == expected.thread:
            raise ValueError("unavailable destination")
        self._act("select", expected, thread=thread)
