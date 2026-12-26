"""Descriptive lifecycle summaries never upgrade the original acceptance verdict."""

import copy

import pytest

from apcheck.catalog import summary
from apcheck.lifecycle import benchmark_series


def audit():
    return dict(
        schema=1,
        status="fail",
        gate="review",
        inventory=[
            dict(name="example", host="local", version="2", artifact_sha256="b" * 64),
            dict(name="peer", host="dsh", version="3"),
        ],
        summary=dict(targets=2, errors=1),
        compatibility=[
            dict(
                target="example",
                plugin_version="2",
                artifact_sha256="b" * 64,
                source="recorded",
                authentication="verified",
                status="pass",
            )
        ],
        findings=[
            dict(target="example", severity="review", ignored="reason"),
            dict(target="peer", severity="error", blocks=True),
            dict(target="example", severity="review", blocks=True),
        ],
    )


def first(data, limit=10):
    return summary(data, "report.json", "", limit)["inventory"][0]


def test_counts_by_target_without_mutating_report():
    report = audit()
    source = copy.deepcopy(report)
    projected = summary(report, "report.json", "", 10)
    build, peer = projected["inventory"]
    assert projected["status"] == "fail"
    assert (build["reviews"], build["errors"], build["blockers"]) == (1, 0, 1)
    assert (peer["reviews"], peer["errors"], peer["blockers"]) == (0, 1, 1)
    assert build["evidence"] == "verified" and peer["evidence"] == "missing"
    assert build["build"] and not peer["build"]
    assert first(report, 1)["reviews"] == 1
    assert first(report, 1)["evidence"] == "incomplete"
    assert report == source


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"status": "fail"}, "failed"),
        ({"status": "missing"}, "missing"),
        ({"artifact_sha256": "a" * 64}, "mismatch"),
        ({"plugin_version": "1"}, "mismatch"),
        ({"source": "simulated"}, "unconfirmed"),
        ({"authentication": "unsigned"}, "unconfirmed"),
    ],
)
def test_bad_row_cannot_hide_behind_good_observation(changes, expected):
    data = audit()
    rows = data["compatibility"]
    rows.append({**rows[0], **changes})
    assert first(data)["evidence"] == expected


def test_separate_series_by_origin_and_build_by_digest():
    data = audit()
    original = first(data)
    inv = data["inventory"][0]
    inv["artifact_sha256"] = "c" * 64
    edited = first(data)
    assert edited["series"] == original["series"]
    assert edited["build"] != original["build"]
    inv["host"] = "codex"
    assert first(data)["series"] != original["series"]
    inv["host"] = "d" * 301
    assert not first(data)["series"]
    assert not first(data)["build"]
    inv["host"] = "local"
    inv["version"] = "1" * 302
    assert not first(data)["build"]
    inv["name"] = "peer"
    with pytest.raises(ValueError, match="ambiguous"):
        first(data)


def test_require_matching_benchmark_identity():
    data = dict(
        lane="lab",
        workload="report",
        jobs=1,
        warmup_ms=100,
        policy=dict(discard_rounds=1),
        runtime_sha256="a" * 64,
        suite_sha256="b" * 64,
        inputs_sha256="c" * 64,
        counter="handles",
    )
    key = benchmark_series(data)
    assert key and key == benchmark_series(dict(data, revision="next"))
    for override in (
        dict(workload="other"),
        dict(lane="different"),
        dict(jobs=2),
        dict(runtime_sha256="d" * 64),
        dict(policy=dict(discard_rounds=0)),
        dict(suite_sha256="f" * 64),
        dict(warmup_ms=0),
    ):
        assert key != benchmark_series({**data, **override})
    for override in (
        dict(jobs=True),
        dict(policy=None),
        dict(policy={}),
        dict(inputs_sha256=""),
        dict(workload=None),
        dict(counter=[]),
    ):
        assert not benchmark_series({**data, **override})
