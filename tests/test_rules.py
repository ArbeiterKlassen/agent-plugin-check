"""Declarative rule packs run on the built-in scanner's bounded input only."""

import io
import json
import stat
import tarfile
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from apcheck import Target, assess
from apcheck.cli import main
from apcheck.core import policy_file
from apcheck.reports import sarif
from apcheck.rules import MAX_DIRECTORY_ENTRIES, MAX_RULES, MAX_SOURCE_BYTES, MAX_SOURCES, Rule, RuleSet

PACK = Path(__file__).resolve().parents[1] / "examples/rules"
RULE = Rule("LOCAL.IO", "python", "error", "Inspect this operation.", "forbid", "blocking()")
TEXT = """schema = 1
[[rules]]
id = "LOCAL.IO"
scope = "python"
severity = "error"
message = "Inspect this operation."
check = "forbid"
value = "blocking()"
"""


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_directory_and_sdk_agree_without_execution(tmp_path):
    plugin = tmp_path / "plugin"
    pack = tmp_path / "rules"
    marker = tmp_path / "not-executed"
    script = f"from pathlib import Path\nPath({str(marker)!r}).touch()\nblocking()\nblocking()\n"
    put(plugin / "entry.py", script)
    put(plugin / "nested.toml", TEXT)
    put(pack / "entry.py", script)
    put(pack / "z.toml", TEXT.replace("LOCAL.IO", "LOCAL.OTHER"))
    put(pack / "a.toml", TEXT)
    rules = RuleSet.load(pack)
    assert rules == RuleSet((replace(RULE, id="LOCAL.OTHER"), RULE))
    # Neither a pack under the target nor a later edit to an already loaded pack is applied.
    put(pack / "a.toml", "invalid TOML")
    plain = assess([Target(plugin)])
    assert not plain["findings"] and "custom_rules" not in plain
    report = assess([Target(plugin)], rules=rules, fingerprint=True)
    assert report["status"] == "fail"
    assert [(f["rule"], f["line"]) for f in report["findings"]] == [("LOCAL.IO", 3), ("LOCAL.OTHER", 3)]
    assert not marker.exists()
    assert "blocking()" not in json.dumps(report)
    assert str(tmp_path) not in json.dumps(report)
    assert report["inventory"][0]["artifact_sha256"]
    assert report["inventory"][0]["rule_stats"]["checks"] == 2


def test_policy_baseline_and_sarif(tmp_path):
    plugin = tmp_path / "plugin"
    file = put(plugin / "entry.py", "blocking()")
    policy = policy_file(
        put(
            tmp_path / "policy.toml",
            """
[[ignore]]
rule = "LOCAL.IO"
target = "local/plugin"
file = "entry.py"
reason = "reviewed fixture"
""",
        )
    )
    target = Target(plugin)
    review = RuleSet((replace(RULE, severity="review"),))
    baseline = assess([target], rules=review, gate="review")
    assert baseline["status"] == "fail"
    suppressed = assess([target], rules=review, policy=policy, gate="review")
    assert suppressed["summary"]["ignored"] == 1
    assert suppressed["status"] == "pass" and sarif(suppressed)["runs"][0]["results"] == []
    promoted = assess([target], rules=RuleSet((RULE,)), baseline=baseline, gate="new", policy=policy)
    (finding,) = promoted["findings"]
    assert finding["blocks"] and finding["delta"] == "new" and not finding["ignored"]
    put(file, "# new line\nblocking()")
    stable = RuleSet((replace(RULE, message="Clarified."),))
    report = assess([target], baseline=promoted, gate="new", rules=stable)
    assert report["status"] == "pass" and report["findings"][0]["delta"] == "existing"
    (result,) = sarif(report)["runs"][0]["results"]
    assert result["ruleId"] == RULE.id
    assert result["partialFingerprints"]["apcheck/v1"] == finding["id"]
    assert result["locations"][0]["physicalLocation"]["region"]["startLine"] == 2
    with pytest.raises(ValueError, match="baseline rules missing"):
        assess([target], gate="new", baseline=promoted)


@pytest.mark.parametrize("ext", [".zip", ".tgz"])
def test_archive_uses_same_scope_and_line_numbers(tmp_path, ext):
    root = tmp_path / "plugin"
    entries = {"src/a.mjs": b"// comment\nwriteFileSync(x)", "src2/a.mjs": b"writeFileSync(y)"}
    for path, body in entries.items():
        put(root / path, body.decode())
    archive = tmp_path / ("bundle" + ext)
    if ext == ".zip":
        with zipfile.ZipFile(archive, "w") as out:
            for path, body in entries.items():
                out.writestr("package/" + path, body)
    else:
        with tarfile.open(archive, "w:gz") as tar:
            for path, body in entries.items():
                member = tarfile.TarInfo("package/" + path)
                member.size = len(body)
                tar.addfile(member, io.BytesIO(body))
    rules = RuleSet.load(PACK)
    for path in (root, archive):
        report = assess([Target(path, "plugin")], rules=rules, fingerprint=True)
        (finding,) = report["findings"]
        assert (finding["rule"], finding["line"], finding["file"]) == ("LOCAL.SYNC_WRITE", 2, "src/a.mjs")


def test_manifest_skill_and_literal_checks(tmp_path):
    put(tmp_path / "SKILL.md", "---\nname: test\ndescription: 任务\n---\n")
    put(tmp_path / "package.json", '{"version":"1"}')
    put(tmp_path / "file.py", "# blockingX\n")
    rules = RuleSet(
        (
            replace(RULE, id="LOCAL.LITERAL", value="blocking.*"),
            replace(RULE, id="LOCAL.META", scope="manifest", check="require", value='"license"'),
            replace(RULE, id="LOCAL.SIZE", scope="skill", check="max_bytes", value=36),
        )
    )
    findings = assess([Target(tmp_path)], rules=rules)["findings"]
    assert [(row["rule"], row["line"]) for row in findings] == [("LOCAL.SIZE", 1), ("LOCAL.META", 1)]


@pytest.mark.parametrize("budget", ["rule_work_bytes", "rule_findings"])
def test_budget_fails_closed_without_stopping_builtins(tmp_path, budget):
    policy = policy_file(put(tmp_path / "policy.toml", f"{budget} = 1"))
    put(tmp_path / "a.py", "blocking()")
    put(tmp_path / "b.py", "blocking()")
    put(tmp_path / "c.py", "if")
    rules = RuleSet((RULE,))
    report = assess([Target(tmp_path)], rules=rules, policy=policy)
    rows = report["findings"]
    assert [r["rule"] for r in rows][-2:] == ["SCOPE.RULE_LIMIT", "PY.SYNTAX"]
    assert report["inventory"][0]["rule_stats"]["exhausted"]
    assert (
        assess([Target(tmp_path)], rules=rules, policy=policy, baseline=report, gate="new")["status"]
        == "fail"
    )
    with pytest.raises(ValueError):
        policy_file(put(tmp_path / "policy.toml", f"{budget} = false"))


def test_oversize_selected_source_blocks_scan(tmp_path):
    put(tmp_path / "a.py", "blocking()")
    put(tmp_path / "b.py", "pass")
    assert assess([Target(tmp_path)], policy={"file_bytes": 4})["status"] == "pass"
    checked = assess([Target(tmp_path)], rules=RuleSet((RULE,)), policy={"file_bytes": 4})
    assert checked["findings"][0]["rule"] == "SCOPE.SKIP" and checked["status"] == "fail"


@pytest.mark.parametrize(
    "change",
    [
        {"id": "JS.TIMER"},
        {"severity": "pass"},
        {"check": "regex"},
        {"value": ""},
        {"value": "\x00"},
        {"check": "max_bytes", "value": True},
        {"scope": "all"},
        {"under": "../"},
        {"under": "/abs/"},
        {"under": "src"},
        {"under": "C:/"},
        {"under": "a//b/"},
        {"message": "a\nb"},
    ],
)
def test_bad_sdk_rules_rejected(change):
    with pytest.raises(ValueError):
        replace(RULE, **change)


@pytest.mark.parametrize(
    "body",
    [
        TEXT + 'command="echo"\n',
        TEXT.replace("schema = 1", "schema = true"),
        TEXT.replace("python", "all"),
        TEXT + "\n[[rules]]\n",
        TEXT + "\n" + TEXT,
        TEXT + "\n" + "#" * MAX_SOURCE_BYTES,
        "schema = 1\nrules = []",
    ],
)
def test_invalid_pack_rejected(tmp_path, body):
    with pytest.raises(ValueError):
        RuleSet.load(put(tmp_path / "bad.toml", body))


def test_source_limits_and_duplicates(tmp_path):
    pack = put(tmp_path / "r.toml", TEXT)
    with pytest.raises(ValueError, match="duplicate"):
        RuleSet.load([pack, tmp_path])
    with pytest.raises(ValueError, match="too many"):
        RuleSet.load([pack] * (MAX_SOURCES + 1))
    with pytest.raises(ValueError):
        RuleSet((RULE,) * (MAX_RULES + 1))
    for index in range(MAX_DIRECTORY_ENTRIES):
        put(tmp_path / f"note{index}", "")
    with pytest.raises(ValueError, match="too many entries"):
        RuleSet.load(tmp_path)


def test_refuse_link(tmp_path):
    real = put(tmp_path / "r.toml", TEXT)
    link = tmp_path / "alias.toml"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlink creation not permitted")
    with pytest.raises(ValueError, match="links"):
        RuleSet.load(link)


@pytest.mark.parametrize(
    "mode, flags", [(stat.S_IFLNK, 0), (stat.S_IFREG, stat.FILE_ATTRIBUTE_REPARSE_POINT)]
)
def test_link_metadata_blocks_load_before_read(tmp_path, monkeypatch, mode, flags):
    source = put(tmp_path / "policy.toml", TEXT)
    original = Path.lstat

    def fake_lstat(path):
        if path == source:
            return SimpleNamespace(st_mode=mode, st_file_attributes=flags)
        return original(path)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    with pytest.raises(ValueError, match="links"):
        RuleSet.load(source)


def test_independent_target_budgets(tmp_path):
    targets = [Target(put(tmp_path / name / "test.py", "blocking()").parent) for name in ("a", "b")]
    report = assess(targets, rules=RuleSet((RULE,)), policy={"rule_findings": 1})
    assert [row["rule"] for row in report["findings"]] == ["LOCAL.IO", "LOCAL.IO"]
    assert [row["rule_stats"]["findings"] for row in report["inventory"]] == [1, 1]


def test_no_implicit_activity_on_bad_rules(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid pack must fail before loading a suite")

    monkeypatch.setattr("apcheck.cli.load_suite", forbidden)
    bad = put(tmp_path / "pack.toml", "schema = 2")
    assert main(["--rules", str(bad), "--suite", "example.toml", "--execute"]) == 2
    with pytest.raises(ValueError, match="targets"):
        assess([], rules=RuleSet((RULE,)), probes=[{"name": "example", "passed": True}])


def test_cli_list_and_assess(tmp_path, capsys):
    plugin = tmp_path / "plugin"
    put(plugin / "file.py", "blocking()")
    pack = put(tmp_path / "pack.toml", TEXT)
    args = ["--rules", str(pack)]
    assert main([*args, "--list-rules"]) == 0
    assert json.loads(capsys.readouterr().out) == RuleSet((RULE,)).describe()
    assert main([*args, "--list-rules", str(plugin)]) == 2
    assert main(["--list-rules"]) == 2
    out = tmp_path / "out"
    assert main([str(plugin), *args, "-o", str(out)]) == 1
    assert (
        json.loads((out / "report.json").read_text("utf8"))["custom_rules"] == RuleSet((RULE,)).describe()
    )
    assert main([str(plugin), *args, "--rules", str(PACK), "-o", str(out)]) == 1
    put(pack, 'secret = "a local path"')
    assert main([str(plugin), *args, "-o", str(out)]) == 2
    assert "a local path" not in capsys.readouterr().err
