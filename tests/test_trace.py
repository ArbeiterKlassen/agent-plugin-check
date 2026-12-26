import json
import os

import pytest

from apcheck.compatibility import _trace
from apcheck.trace import RecoveryTrace


def test_same_process_is_not_cold_start():
    pid = os.getpid()
    trace = RecoveryTrace()
    trace.before(pid, "original", "body", 4)
    trace.loaded(pid, "original", "body", 4)
    trace.away(pid, "other")
    assert not _trace(trace.returned(pid, "original", "body", 4))


def test_one_key_per_run_no_contents(monkeypatch):
    monkeypatch.setattr("apcheck.trace._process", lambda pid: f"identity-{pid}")
    runs = []
    for _ in range(2):
        trace = RecoveryTrace()
        args = ("same-sensitive-value", "same-sensitive-value", 27)
        trace.before(101, *args)
        trace.loaded(202, *args)
        with pytest.raises(ValueError):
            trace.away(303, "wrong-process")
        trace.away(202, "elsewhere")
        output = trace.returned(202, *args)
        assert _trace(output)
        assert output["before"]["last"] != output["before"]["thread"]
        assert all(s not in json.dumps(output) for s in ("sensitive", "elsewhere", "identity-"))
        runs.append(output)
        with pytest.raises(ValueError):
            trace.before(101, *args)
    assert runs[0]["before"]["thread"] != runs[1]["before"]["thread"]


def test_invalid_observations():
    trace = RecoveryTrace()
    with pytest.raises(ValueError):
        trace.loaded(os.getpid(), "id", "body", 1)
    for args in [(-1, "id", "body", 1), (os.getpid(), "id", " ", 1), (os.getpid(), "id", "body", True)]:
        with pytest.raises(ValueError):
            trace.before(*args)
