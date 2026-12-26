from dataclasses import asdict

import pytest
from test_automation import PLAN, START, Shell

from apcheck.automation import SessionDriver
from apcheck.bridge import BridgePort
from apcheck.collector import PHASES


def test_exchange():
    shell = Shell()
    seen = set()

    def exchange(req):
        nonce = req["nonce"]
        assert nonce not in seen
        seen.add(nonce)
        action = req["action"]
        result = True
        if action == "sample":
            frame = shell.sample()
            result = (
                None
                if not frame
                else dict(asdict(frame), sidebar=sorted(frame.sidebar), tools=sorted(frame.tools))
            )
        else:
            assert req["expected"]["pid"] == shell.current.pid
            if action == "restart":
                shell.restart(shell.current)
            else:
                assert action == "select"
                shell.select(shell.current, req["thread"])
        return dict(nonce=nonce, result=result)

    driver = SessionDriver(BridgePort(exchange), PLAN)
    assert [driver.observe(p)["phase"] for p in PHASES] == list(PHASES)
    assert shell.actions == ["restart", "alternate", "original"]


@pytest.mark.parametrize("bad", [{}, False, {"tools": ["a", "a"]}, {"tools": [], "sidebar": None}])
def test_bad_row(bad):
    port = BridgePort(lambda req: dict(nonce=req["nonce"], result=bad))
    with pytest.raises(ValueError):
        port.sample()


def test_stale_response():
    port = BridgePort(lambda req: dict(nonce="old", result=True))
    with pytest.raises(ValueError):
        port.sample()
    with pytest.raises(ValueError):
        port.select(START, PLAN.original)
    with pytest.raises(ValueError):
        BridgePort(lambda req: dict(nonce=req["nonce"], result=1)).restart(START)
