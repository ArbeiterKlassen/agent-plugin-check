"""Synthetic records test the contract only. They are never evidence about a real host."""

import hashlib
import json
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from apcheck import Target, assess
from apcheck.cli import main
from apcheck.compatibility import CHECKS, Compatibility
from apcheck.reader import handle


@pytest.fixture
def bundle(tmp_path):
    p = tmp_path / "sample"
    p.mkdir()
    (p / "package.json").write_text('{"version":"1.0.0","main":"index.js"}')
    (p / "index.js").write_text("export const value = 5")
    (p / "样式").mkdir()
    (p / "样式/ui.css").write_bytes(b"body{}")
    return p


def digest(b):
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def record(bundle):
    inv = assess([Target(bundle)], fingerprint=True)["inventory"][0]
    snapshot = dict(thread=digest(b"thread"), last=digest(b"last"), turns=213)
    return dict(
        target=inv["name"],
        plugin_version=inv["version"],
        artifact_sha256=inv["artifact_sha256"],
        host="dsh",
        host_version="0.4.2",
        source="recorded",
        observed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        checks=dict.fromkeys(CHECKS, True),
        trace=dict(
            process_before=digest(b"old"),
            process_after=digest(b"new"),
            away_thread=digest(b"away"),
            before=snapshot.copy(),
            loaded=snapshot.copy(),
            returned=snapshot.copy(),
        ),
    )


def evidence(tmp_path, *records):
    path = tmp_path / "external.json"
    path.write_text(json.dumps(dict(schema=1, records=records)), encoding="utf-8")
    return path


def check(bundle, *records, required=("dsh@0.4.2",), age=None):
    policy = Compatibility.load(evidence(bundle.parent, *records), required, age)
    return assess([Target(bundle)], compatibility=policy)


def test_fingerprint_covers_all_assets_but_is_opt_in(bundle, record, tmp_path):
    assert "artifact_sha256" not in assess([Target(bundle)])["inventory"][0]
    assert check(bundle, record)["status"] == "pass"
    archive = tmp_path / "sample.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for item in bundle.rglob("*"):
            z.write(item, item.relative_to(tmp_path))
    inv = assess([Target(archive)], fingerprint=True)["inventory"][0]
    assert inv["artifact_sha256"] == record["artifact_sha256"]
    # Equal-sized resource change in a directory skipped by JS rules.
    (bundle / "样式/ui.css").write_bytes(b"html{}")
    result = check(bundle, record)
    assert result["status"] == "fail"
    assert result["compatibility"][0]["status"] == "mismatch"
    assert result["findings"][0]["rule"] == "HOST.MISMATCH"
    (bundle / "样式/ui.css").write_bytes(b"body{}")
    (bundle / "样式/ui.css").rename(bundle / "ui.css")
    assert check(bundle, record)["status"] == "fail"


def test_plugin_version_overrides_wrapper(bundle):
    (bundle / ".codex-plugin").mkdir()
    (bundle / ".codex-plugin/plugin.json").write_text('{"version":"0.2.0"}')
    (bundle / ".mcp.json").write_text('{"version":"9.9.9","mcpServers":{}}')
    assert assess([Target(bundle)])["inventory"][0]["version"] == "0.2.0"


def test_matrix_sanitizes_and_paginates(bundle, record):
    result = check(bundle, record, required=("dsh@0.4.2", "codex@26.12"))
    assert [r["status"] for r in result["compatibility"]] == ["missing", "pass"]
    assert result["summary"]["blockers"] == 1
    raw = json.dumps(result)
    for label in ("thread", "last", "old", "new", "away"):
        assert digest(label.encode()) not in raw

    def page(data, **options):
        response = handle(
            data,
            dict(
                method="tools/call",
                id=2,
                params=dict(name="quality_report", arguments=dict(section="compatibility", **options)),
            ),
        )
        return json.loads(response["result"]["content"][0]["text"])

    assert page(result, blockers=True)["total"] == 1
    assert page(result, limit=1)["nextOffset"] == 1
    assert page(result, offset=1)["items"][0]["host"] == "dsh"
    result.pop("compatibility")
    assert page(result)["total"] == 0


@pytest.mark.parametrize("source", ["manual", "simulated"])
def test_untrusted_not_real(bundle, record, source):
    record["source"] = source
    assert check(bundle, record)["status"] == "fail"
    record.pop("trace")
    report = check(bundle, record, required=())
    assert report["status"] == "pass"
    assert report["compatibility"][0]["status"] == "unverified"
    record["checks"]["sidebar_present"] = False
    assert check(bundle, record)["compatibility"][0]["status"] == "fail"


@pytest.mark.parametrize("field", sorted(CHECKS))
def test_any_required_failure_blocks(bundle, record, field):
    record["checks"][field] = False
    result = check(bundle, record)
    assert result["status"] == "fail"
    assert field in result["findings"][0]["message"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r["trace"]["returned"].update(last=digest(b"changed")),
        lambda r: r["trace"]["loaded"].update(turns=42),
        lambda r: r["trace"]["returned"].update(thread=digest(b"other")),
        lambda r: r["trace"].update(process_after=r["trace"]["process_before"]),
        lambda r: r["trace"].update(away_thread=r["trace"]["before"]["thread"]),
    ],
)
def test_trace_must_show_cold_start_and_return(bundle, record, mutate):
    mutate(record)
    report = check(bundle, record)
    assert report["status"] == "fail"
    assert report["compatibility"][0]["status"] == "fail"


def test_stale_mismatched_and_incomplete(bundle, record):
    stale = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert check(bundle, {**record, "observed_at": stale}, age=1)["status"] == "fail"
    assert check(bundle, {**record, "plugin_version": "2.0.0"})["status"] == "fail"
    assert check(bundle, {**record, "host_version": "0.4.1"})["status"] == "fail"
    assert check(bundle, record, age=1)["status"] == "pass"
    record.pop("trace")
    assert check(bundle, record)["status"] == "fail"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(host="invalid/host"),
        lambda r: r.update(plugin_version=""),
        lambda r: r.update(source="real"),
        lambda r: r.update(observed_at="2999-01-01T00:00:00Z"),
        lambda r: r.update(observed_at="2000-02-31T12:00:00Z"),
        lambda r: r.update(artifact_sha256="0" * 64),
        lambda r: r.update(target="other/bundle"),
        lambda r: r.update(raw_message="must-not-publish"),
        lambda r: r["checks"].update(input_editable=1),
        lambda r: r["checks"].pop("no_message"),
        lambda r: r["trace"]["before"].update(turns=True),
        lambda r: r["trace"].update(process_after="raw pid"),
        lambda r: r["trace"].update(returned=[]),
    ],
)
def test_malformed_record(bundle, record, mutate):
    mutate(record)
    with pytest.raises(ValueError):
        check(bundle, record)


def test_reject_ambiguous_evidence(tmp_path, record, bundle):
    with pytest.raises(ValueError, match="duplicate"):
        check(bundle, record, record)
    path = tmp_path / "bad.json"
    for bad in [
        b"{}",
        b'{"schema":true,"records":[]}',
        b'{"schema":1,"schema":1,"records":[]}',
        b"1" * (2 * 1024**2 + 1),
        b"\xff",
        b"[" * 5000,
    ]:
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            Compatibility.load(path, [], None)
    with pytest.raises(ValueError):
        Compatibility.load(None, ["broken"], None)
    with pytest.raises(ValueError):
        Compatibility.load(None, [], 1)
    with pytest.raises(ValueError):
        Compatibility.load(None, [f"h@{i}" for i in range(33)], None)
    with pytest.raises(ValueError, match="plugin target"):
        Compatibility.load(None, ["dsh@1"], None).matrix([], None)


def test_cli_blocks_missing_in_new_mode_and_never_waives(bundle, tmp_path, record):
    out = tmp_path / "baseline"
    args = [str(bundle), "--require-host", "dsh@0.4.2"]
    assert main(args + ["-o", str(out)]) == 1
    baseline = out / "report.json"
    assert main(args + ["--gate", "new", "--baseline", str(baseline), "-o", str(tmp_path / "next")]) == 1
    assert main(args + ["--host-evidence", str(baseline), "-o", str(out)]) == 2
    src = evidence(tmp_path, record)
    assert main(args + ["--host-evidence", str(src), "-o", str(out)]) == 0
    assert main(args + ["--host-evidence", str(src), "--max-evidence-days", "0", "-o", str(out)]) == 2
    assert main([str(bundle), "--fingerprint", "-o", str(out)]) == 0
    assert (
        json.loads(baseline.read_text("utf-8"))["inventory"][0]["artifact_sha256"]
        == record["artifact_sha256"]
    )


def test_excess_and_inconsistent_tree(bundle, monkeypatch):
    from apcheck import artifact

    for limit in [1, 2]:
        report = assess([Target(bundle)], fingerprint=True, policy={"max_files": limit})
        assert report["inventory"][0]["artifact_sha256"] == ""
        assert "HOST.ARTIFACT" in {r["rule"] for r in report["findings"]}
    original = artifact._digest

    def changing(root, files):
        result = original(root, files)
        (root / "inflight.css").write_bytes(b"changed")
        return result

    monkeypatch.setattr(artifact, "_digest", changing)
    assert assess([Target(bundle)], fingerprint=True)["status"] == "fail"


def test_symlink_in_unparsed_asset_fails_closed(bundle, tmp_path):
    src = tmp_path / "outside"
    src.write_bytes(b"not in package")
    try:
        (bundle / "outside").symlink_to(src)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert assess([Target(bundle)], fingerprint=True)["status"] == "fail"


def test_artifact_may_not_include_mutable_reports_or_evidence(bundle, tmp_path, record):
    reports = bundle / "reports"
    assert main([str(bundle), "--fingerprint", "-o", str(reports)]) == 2
    assert not reports.exists()
    src = evidence(bundle, record)
    assert main([str(bundle), "--host-evidence", str(src), "-o", str(tmp_path / "out")]) == 2


def test_link_and_change_during_read_fail_closed(bundle, monkeypatch):
    from apcheck import artifact

    with monkeypatch.context() as patch:
        patch.setattr(artifact, "linked", lambda p: p.name == "ui.css")
        assert assess([Target(bundle)], fingerprint=True)["status"] == "fail"
    original = artifact._digest

    def replace_before_open(root, files):
        (root / "样式/ui.css").write_bytes(b"edited asset")
        return original(root, files)

    monkeypatch.setattr(artifact, "_digest", replace_before_open)
    assert assess([Target(bundle)], fingerprint=True)["status"] == "fail"
