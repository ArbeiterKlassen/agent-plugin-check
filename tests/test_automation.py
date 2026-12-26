from dataclasses import replace

import pytest

from apcheck.automation import Frame, Plan, SessionDriver
from apcheck.collector import PHASES
from apcheck.webdriver import BrowserPort

PLAN = Plan("original", "alternate", "reviewed", frozenset({"search"}), interval=0.001, timeout=1)
START = Frame(
    19,
    PLAN.original,
    "reply",
    104,
    frozenset({"original", "alternate"}),
    True,
    True,
    True,
    True,
    PLAN.plugin,
    PLAN.tools,
    0,
)


class Shell:
    def __init__(self):
        self.current = START
        self.actions = []
        self.pending = False

    def sample(self):
        if self.pending:
            self.pending = False
            return None
        return self.current

    def restart(self, expected):
        assert self.current == expected
        self.current = replace(self.current, pid=23)
        self.pending = True
        self.actions.append("restart")

    def select(self, expected, thread):
        assert self.current == expected
        self.actions.append(thread)
        self.current = replace(START, pid=23, thread=thread, turns=1 if thread == "alternate" else 104)
        self.pending = True


def test_missing_reply_only_allowed_away():
    class Limited(Shell):
        def select(self, expected, thread):
            super().select(expected, thread)
            self.current = replace(self.current, last=None)

    driver = SessionDriver(Limited(), PLAN)
    for phase in PHASES[:3]:
        driver.observe(phase)
    with pytest.raises(ValueError, match="missing primary"):
        driver.observe("returned")


def test_driver():
    shell = Shell()
    driver = SessionDriver(shell, PLAN)
    results = [driver.observe(x) for x in PHASES]
    assert shell.actions == ["restart", "alternate", "original"]
    assert results[-1]["no_message"] and results[-1]["plugin_loaded"] and results[-1]["tools_ready"]
    assert results[2] == dict(phase="away", pid=23, thread="alternate")
    assert "original" not in repr(START) and "reply" not in repr(START)
    with pytest.raises(ValueError):
        driver.observe("before")


@pytest.mark.parametrize(
    "changes",
    [
        dict(min_turns=False),
        dict(stable_frames=1),
        dict(stable_frames=2.2),
        dict(timeout=float("nan")),
        dict(original="alternate"),
        dict(plugin=""),
        dict(interval=0),
        dict(tools=frozenset()),
        dict(tools=["ok"]),
    ],
)
def test_bad_plan(changes):
    with pytest.raises(ValueError):
        replace(PLAN, **changes)


@pytest.mark.parametrize(
    "changes",
    [
        dict(pid=True),
        dict(last=""),
        dict(turns=-1),
        dict(sent=False),
        dict(idle=1),
        dict(sidebar=["one"]),
        dict(tools=frozenset({""})),
        dict(last="z" * 513),
    ],
)
def test_bad_frame(changes):
    with pytest.raises(ValueError):
        replace(START, **changes)


@pytest.mark.parametrize(
    "changes",
    [
        dict(sent=2),
        dict(idle=False),
        dict(draft_empty=False),
        dict(thread="unrelated"),
        dict(no_errors=False),
        dict(turns=105),
        dict(last="changed"),
        dict(plugin="different"),
    ],
)
def test_cancel_before_restart(changes):
    shell = Shell()
    driver = SessionDriver(shell, PLAN)
    driver.observe("before")
    shell.current = replace(START, **changes)
    with pytest.raises(ValueError):
        driver.observe("loaded")
    assert not shell.actions
    shell.current = START
    with pytest.raises(ValueError):
        driver.observe("loaded")


@pytest.mark.parametrize(
    "changes",
    [
        dict(pid=19),
        dict(turns=106),
        dict(last="different"),
        dict(sent=3),
        dict(no_errors=False),
        dict(plugin="changed"),
        dict(thread="unexpected"),
        dict(turns=40),
    ],
)
def test_bad_restart(changes):
    class Faulty(Shell):
        def restart(self, expected):
            super().restart(expected)
            self.current = replace(self.current, **changes)

    driver = SessionDriver(Faulty(), PLAN)
    driver.observe("before")
    with pytest.raises(ValueError):
        driver.observe("loaded")


def test_stability_timeout(monkeypatch):
    shell = Shell()
    times = iter([i / 100 for i in range(1000)])
    monkeypatch.setattr("apcheck.automation.time.monotonic", lambda: next(times))
    monkeypatch.setattr("apcheck.automation.time.sleep", lambda n: None)
    shell.current = replace(START, tools=frozenset())
    with pytest.raises(ValueError, match="stabilize"):
        SessionDriver(shell, PLAN).observe("before")
    assert not shell.actions


def test_sidebar_loss():
    shell = Shell()
    shell.current = replace(START, sidebar=frozenset({"original"}))
    driver = SessionDriver(shell, PLAN)
    driver.observe("before")
    driver.observe("loaded")
    with pytest.raises(ValueError, match="visible"):
        driver.observe("away")
    assert shell.actions == ["restart"]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://localhost:14",
        "http://127.0.0.1",
        "http://127.0.0.1:12/?token=x",
        "http://user@127.0.0.1:12/",
    ],
)
def test_origin(url):
    with pytest.raises(ValueError):
        BrowserPort(url, lambda: (None, 1), lambda _: None)


def test_port():
    class Page:
        url = "http://127.0.0.1:8111/"

        def evaluate(self, script, args):
            assert "crypto.subtle" in script
            payload = dict(vars(START))
            payload.pop("pid")
            return payload

    page = Page()
    attempts = []
    port = BrowserPort(page.url, lambda: (page, START.pid), attempts.append)
    assert port.sample() == START
    port.restart(START)
    port.select(START, PLAN.alternate)
    assert attempts == [START.pid]
    with pytest.raises(ValueError):
        port.restart(replace(START, sent=1))
    page.url = "http://127.0.0.1:8112/"
    with pytest.raises(ValueError):
        port.sample()
