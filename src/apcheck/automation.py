"""One-shot UI driver. Ports provide independently observed state and two guarded actions."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Protocol

from .collector import PHASES


@dataclass(frozen=True)
class Frame:
    pid: int
    thread: str = field(repr=False)
    last: str | None = field(repr=False)
    turns: int
    sidebar: frozenset[str] = field(repr=False)
    editable: bool
    idle: bool
    draft_empty: bool
    no_errors: bool
    plugin: str
    tools: frozenset[str]
    sent: int

    def __post_init__(self):
        if any(type(n) is not int or not 0 <= n < 2**53 for n in (self.pid, self.turns, self.sent)):
            raise ValueError("invalid UI counters")
        if not self.pid or not self.turns:
            raise ValueError("missing process or history")
        for value in (self.sidebar, self.tools):
            if type(value) is not frozenset:
                raise ValueError("immutable observations required")
        if self.last is not None and not _label(self.last):
            raise ValueError("invalid reply marker")
        if not all(_label(v) for v in (self.thread, self.plugin, *self.sidebar, *self.tools)):
            raise ValueError("missing UI label")
        if not all(type(v) is bool for v in (self.editable, self.idle, self.draft_empty, self.no_errors)):
            raise ValueError("expected boolean UI flags")


def _label(s: object) -> bool:
    return type(s) is str and 0 < len(s) <= 512 and s.strip() == s and s.isprintable()


@dataclass(frozen=True)
class Plan:
    original: str = field(repr=False)
    alternate: str = field(repr=False)
    plugin: str
    tools: frozenset[str]
    min_turns: int = 100
    timeout: float = 60.0
    interval: float = 0.25
    stable_frames: int = 2

    def __post_init__(self):
        if self.original == self.alternate or type(self.tools) is not frozenset or not self.tools:
            raise ValueError("choose distinct threads and at least one tool")
        if not all(_label(s) for s in (self.original, self.alternate, self.plugin, *self.tools)):
            raise ValueError("invalid target")
        if type(self.min_turns) is not int or not 0 < self.min_turns < 2**53:
            raise ValueError("invalid history minimum")
        if type(self.stable_frames) is not int or self.stable_frames < 2:
            raise ValueError("at least two stable observations required")
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in (self.interval, self.timeout)):
            raise ValueError("expected finite polling times")
        if not 0 < self.interval < self.timeout:
            raise ValueError("invalid polling times")


class Port(Protocol):
    def sample(self) -> Frame | None:
        """Return a fresh frame, or None while loading. Never hide a draft or error."""
        ...

    def restart(self, expected: Frame) -> None:
        """Recheck expected state and gracefully restart this idle host only."""
        ...

    def select(self, expected: Frame, thread: str) -> None:
        """Recheck expected state and open exactly one identified sidebar item."""
        ...


class SessionDriver:
    """Pass observe to recovery.capture. Stops permanently on any ambiguous transition."""

    def __init__(self, port: Port, plan: Plan):
        self.port = port
        self.plan = plan
        self._frames: list[Frame] = []
        self._failed = False

    def _wait(self, phase: str, *, expected: Frame | None = None) -> Frame:
        p = self.plan
        deadline = time.monotonic() + p.timeout
        target = p.alternate if phase == "away" else p.original
        previous = None
        stable = 0
        while time.monotonic() < deadline:
            value = self.port.sample()
            if time.monotonic() >= deadline:
                break
            if value is not None:
                if not isinstance(value, Frame) or not (
                    value.no_errors and value.idle and value.draft_empty
                ):
                    raise ValueError("unsafe host state")
                if expected is not None and value != expected:
                    raise ValueError("host changed before action")
                if self._frames and value.sent != self._frames[0].sent:
                    raise ValueError("outbound activity detected")
                if len(self._frames) >= 2 and value.pid != self._frames[1].pid:
                    raise ValueError("unexpected process change")
                if value.thread not in (p.original, p.alternate):
                    raise ValueError("unexpected active session")
                if value.plugin != p.plugin:
                    raise ValueError("unexpected plugin identity")
                if not (
                    value.thread == target
                    and value.editable
                    and target in value.sidebar
                    and p.tools <= value.tools
                ):
                    value = None
            if value is not None:
                stable = stable + 1 if value == previous else 1
                if stable >= p.stable_frames:
                    if phase != "away":
                        if value.last is None:
                            raise ValueError("missing primary reply marker")
                        if value.turns < p.min_turns:
                            raise ValueError("insufficient history")
                        if self._frames:
                            first = self._frames[0]
                            if (value.turns, value.last) != (first.turns, first.last):
                                raise ValueError("history changed")
                    return value
            else:
                stable = 0
            previous = value
            time.sleep(min(p.interval, max(0.0, deadline - time.monotonic())))
        raise ValueError("host did not stabilize during " + phase)

    def observe(self, phase: str) -> dict:
        index = len(self._frames)
        if self._failed or index >= len(PHASES) or phase != PHASES[index]:
            self._failed = True
            raise ValueError("invalid or reused UI driver")
        self._failed = True
        if index:
            # Hashing the package between phases can take seconds. Never act on stale idle state.
            last = self._wait(PHASES[index - 1], expected=self._frames[-1])
            if phase == "loaded":
                self.port.restart(last)
            else:
                destination = self.plan.alternate if phase == "away" else self.plan.original
                if destination not in last.sidebar:
                    raise ValueError("destination is not visible")
                self.port.select(last, destination)
        value = self._wait(phase)
        if phase == "loaded" and value.pid == self._frames[0].pid:
            raise ValueError("same process after restart")
        self._frames.append(value)
        self._failed = False
        event = dict(phase=phase, pid=value.pid, thread=value.thread)
        if phase != "away":
            event.update(
                last=value.last,
                turns=value.turns,
                sidebar_present=value.thread in value.sidebar,
                input_editable=value.editable,
                no_errors=value.no_errors,
            )
        if phase == "returned":
            event.update(
                plugin_loaded=value.plugin == self.plan.plugin,
                tools_ready=self.plan.tools <= value.tools,
                no_message=value.sent == self._frames[0].sent,
            )
        return event
