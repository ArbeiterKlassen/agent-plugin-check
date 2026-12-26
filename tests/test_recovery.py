import json
from dataclasses import replace

import pytest
from test_attest import observations
from test_attest import run as run

from apcheck import recovery as rc


def setup_run(run):
    bundle = run.base / "bundle"
    bundle.write_text("external service")
    target = rc.Installation(run.plugin, run.binary, "fixture", "2.0", components=(bundle,))
    args = target, run.trusted, run.base / "verification"
    rc.issue(*args)
    return args


def record(run, args, events=None):
    feed = iter(events or observations())
    rc.capture(*args, run.signing, lambda phase: next(feed), run.output)


def test_receipt_hashes_only_the_verified_bytes(run, monkeypatch):
    args = setup_run(run)
    record(run, args)
    expected = rc.digest(run.output)
    original = run.output.read_bytes()
    assess = rc.assess

    def replace_after_verification(*args, **kwargs):
        run.output.write_bytes(b"untrusted replacement")
        return assess(*args, **kwargs)

    monkeypatch.setattr(rc, "assess", replace_after_verification)
    with pytest.raises(ValueError):
        rc.accept(*args, run.output)
    assert not (args[2] / "accepted.json").exists()
    monkeypatch.setattr(rc, "assess", assess)
    run.output.write_bytes(original)
    rc.accept(*args, run.output)
    receipt = json.loads((args[2] / "accepted.json").read_bytes())
    assert receipt["evidence_sha256"] == expected


def test_driver(run):
    args = setup_run(run)
    order = []
    feed = iter(observations())

    class Adapter:
        def check_idle(self):
            order.append("idle")

        def restart(self):
            order.append("restart")

        def switch_away(self):
            order.append("away")

        def switch_back(self):
            order.append("returned")

        def read(self, phase):
            event = next(feed)
            assert event["phase"] == phase
            return event

    rc.capture(*args, run.signing, rc.drive(Adapter()), run.output)
    assert order == ["idle", "restart", "away", "returned"]
    assert rc.accept(*args, run.output)["status"] == "pass"
    with pytest.raises(ValueError):
        rc.accept(*args, run.output)
    for path in (run.output, *args[2].iterdir()):
        for marker in ("synthetic-last", "control-thread", str(run.base)):
            assert marker not in path.read_text()


@pytest.mark.parametrize(
    "reason", ["bundle", "expired", "future", "wrong-key", "context", "wrong-host", "tampered", "plugin"]
)
def test_integrity(run, reason):
    args = setup_run(run)
    record(run, args)
    ticket = args[2] / "ticket.json"
    if reason == "bundle":
        args[0].components[0].write_text("replaced")
    elif reason in ("expired", "future", "context"):
        obj = json.loads(ticket.read_text())
        if reason == "expired":
            obj["expires"] = 0
        if reason == "future":
            obj["start"] += 2000
        if reason == "context":
            obj["nonce"] = "a" * 64
        ticket.write_text(json.dumps(obj))
    elif reason == "wrong-key":
        run.trusted.write_bytes(b"bad")
    elif reason == "wrong-host":
        args = (replace(args[0], version="2.1"), *args[1:])
    elif reason == "plugin":
        (args[0].plugin / "index.js").write_text("changed")
    elif reason == "tampered":
        run.output.write_bytes(b"{}")
    with pytest.raises(ValueError):
        rc.accept(*args, run.output)
    assert not (args[2] / "accepted.json").exists()


@pytest.mark.parametrize(
    "field",
    [
        "input_editable",
        "sidebar_present",
        "no_errors",
        "turns",
        "tools_ready",
        "no_message",
        "plugin_loaded",
    ],
)
def test_negative(run, field):
    args = setup_run(run)
    events = observations()
    events[-1][field] = 5 if field == "turns" else False
    with pytest.raises(ValueError):
        record(run, args, events)
    assert not run.output.exists()


def test_cli(run):
    folder = run.base / "verifier"
    opts = [
        str(run.plugin),
        "--host",
        run.host,
        "--exe",
        str(run.binary),
        "--trusted-key",
        str(run.trusted),
        "--ticket",
        str(folder),
    ]
    assert rc.main(opts + ["issue"]) == 0
    assert rc.main(opts + ["issue"]) == 1
    record(run, (rc.Installation(run.plugin, run.binary, "fixture", "2.0"), run.trusted, folder))
    assert rc.main(opts + ["accept", str(run.output)]) == 0
    assert rc.main(opts + ["accept", str(run.output)]) == 1
