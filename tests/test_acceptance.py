import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from apcheck import Target, assess, write_reports
from apcheck.cli import main
from apcheck.core import discover, policy_file
from apcheck.runners import run_one, run_suite, validate

BASE = Path(__file__).resolve().parents[1]


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf8")
    return path


@pytest.mark.parametrize(
    "name,body,rule",
    [
        ("package.json", '{"main":"lib/missing.js"}', "PKG.ENTRY"),
        ("package.json", '{"bin":{"go":"./bin/run"}}', "PKG.BIN"),
        ("dsh-plugin.json", "[1]", "PKG.JSON"),
        (".codex-plugin/plugin.json", '{"skills":"./skills/"}', "PKG.ASSET"),
        (".mcp.json", "{}", "PKG.MCP"),
        ("SKILL.md", "plain", "SKILL.HEADER"),
        ("SKILL.md", "---\nname: p\n---", "SKILL.META"),
        ("SKILL.md", "---\nname: p\ndescription: foo: bar\n---", "SKILL.YAML"),
        ("src/a.py", "def (", "PY.SYNTAX"),
        ("lib/a.js", 'import x from "./absent.js"', "JS.IMPORT"),
        ("entry.js", "const x = {", "JS.PARSE"),
        ("ui/a.js", "setInterval(fn,1000)", "JS.TIMER"),
        ("ui/a.js", 'setInterval(()=>fetch("x"),1000)', "JS.POLL"),
        ("ui/a.js", "setInterval(()=>fs.readFileSync(f),20)", "JS.IO"),
        ("ui/a.js", "gzipSync(await r.arrayBuffer())", "JS.BUFFER"),
    ],
)
def test_rule(tmp_path, name, body, rule):
    put(tmp_path / name, body)
    d = assess([Target(tmp_path)])
    assert rule in {f["rule"] for f in d["findings"]}


def test_static_only(tmp_path):
    put(tmp_path / "index.js", '// import x from "./ghost.js"\n throw Error("not executed")')
    put(tmp_path / "x.py", "raise Exception()")
    put(tmp_path / "package.json", '{"main":"index","scripts":{"postinstall":"exit 15"}}')
    put(tmp_path / "node_modules/test/y.py", "invalid --")
    assert assess([Target(tmp_path)])["findings"] == []


def test_missing_and_thresholds(tmp_path):
    assert assess([Target(tmp_path / "none")])["status"] == "fail"
    assert assess([Target(tmp_path)])["status"] == "fail"
    put(tmp_path / "a.py", "pass")
    put(tmp_path / "b.py", "pass")
    d = assess([Target(tmp_path)], policy={"file_bytes": 2, "max_files": 1})
    assert {f["rule"] for f in d["findings"]} == {"SCOPE.SKIP", "SCOPE.LIMIT"}
    assert assess([Target(tmp_path, external=True)])["findings"][0]["rule"] == "SCOPE.LINK"


def test_skill_drift(tmp_path):
    for i in [1, 2]:
        put(tmp_path / str(i) / "SKILL.md", f"---\nname: same\ndescription: >-\n  Chapter: {i}\n---")
    assert len(assess([Target(tmp_path)])["findings"]) == 2


def test_policy(tmp_path):
    put(tmp_path / "a.js", "setInterval(run,1000)")
    p = put(
        tmp_path / "policy.toml",
        '[[ignore]]\nrule="JS.TIMER"\ntarget="local/example"\nfile="a.js"\nreason="checked lifecycle"',
    )
    t = Target(tmp_path, "example")
    assert assess([t], gate="review")["status"] == "fail"
    assert assess([t], policy=policy_file(p), gate="review")["status"] == "pass"
    for text in ["x=1", "max_files=0", '[[ignore]]\nrule="x"']:
        with pytest.raises(ValueError):
            policy_file(put(p, text))


def test_baseline(tmp_path):
    p = put(tmp_path / "x.py", "def (")
    t = Target(tmp_path)
    b = assess([t])
    put(p, "\n\ndef (")
    assert assess([t], gate="new", baseline=b)["status"] == "pass"
    put(tmp_path / "y.py", "bad =")
    assert assess([t], gate="new", baseline=b)["status"] == "fail"
    d = assess([Target(tmp_path, "different")], baseline=b, gate="new")
    assert any(r["rule"] == "SCOPE.MISSING" for r in d["findings"])
    with pytest.raises(ValueError):
        assess([t, t])


def test_discovery(tmp_path):
    c = tmp_path / "codex"
    d = tmp_path / "dsh"
    put(c / "plugins/cache/market/demo/1/.codex-plugin/plugin.json", '{"name":"demo"}')
    put(c / "skills/test/SKILL.md", "---\nname: t\ndescription: sample\n---")
    p = put(d / "package.json", '{"dependencies":{"dep":"1"},"dsh":{"profile":{"bundles":["dep"]}}}')
    put(d / "node_modules/dep/lib/index.js", "const a=1;")
    targets = discover(c, d)
    assert len(targets) == 3
    assert assess(targets)["status"] == "pass"
    put(p, '{"dependencies":{"../bad":"1"}}')
    with pytest.raises(ValueError):
        discover(dsh=d)


def test_formats(tmp_path):
    put(tmp_path / "bad.py", "def (")
    d = assess([Target(tmp_path, "</script><script>1</script>")])
    write_reports(d, tmp_path)
    assert json.loads((tmp_path / "report.json").read_text("utf8")) == d
    assert json.loads((tmp_path / "report.sarif").read_text("utf8"))["version"] == "2.1.0"
    assert ET.parse(tmp_path / "junit.xml").getroot().get("failures") == "1"
    assert "</script><script>1" not in (tmp_path / "index.html").read_text("utf8")


def test_cli(tmp_path):
    out = tmp_path / "out"
    assert main([]) == 2
    assert main(["--execute"]) == 2
    assert main(["--gate", "new"]) == 2
    args = [str(tmp_path), "-o", str(out)]
    assert main(args) == 1
    put(tmp_path / "x.py", "pass")
    assert main(args) == 0
    assert main([*args, "--baseline", str(out / "report.json")]) == 2
    assert main([str(tmp_path), "--baseline", str(out / "report.json"), "-o", str(tmp_path / "next")]) == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "oops"},
        {"envv": {}},
        {"timeout": 0},
        {"name": "bad name"},
        {"command": "echo"},
        {"limits": {"fake": 2}},
        {"encoding": "foo"},
        {"required": ["tool"]},
        {"kind": "mcp", "calls": [{}]},
        {"kind": "mcp", "required": "bad"},
    ],
)
def test_invalid(changes):
    with pytest.raises(ValueError):
        validate({"probe": [dict({"name": "test", "command": ["x"]}, **changes)]})


def test_suite(tmp_path):
    suite = BASE / "examples/suite.toml"
    with pytest.raises(ValueError):
        run_suite(suite)
    results = run_suite(suite, True)
    assert all(r["passed"] for r in results), results
    assert results[0]["metrics"]["calls"] == 3
    assert main(["--suite", str(suite), "--execute", "-o", str(tmp_path)]) == 0


@pytest.mark.parametrize(
    "script,reason",
    [
        ("raise SystemExit(7)", "exit 7"),
        ("import time;time.sleep(5)", "timeout"),
        ('print("unreported marker"*800000)', "output limit"),
    ],
)
def test_negative_command(tmp_path, script, reason):
    res = run_one(dict(name="test", command=["{python}", "-c", script], timeout=1.5), tmp_path)
    assert not res["passed"] and reason in res["reason"]
    assert "unreported marker" not in str(res)
    d = assess([], probes=[res])
    assert assess([], probes=[res], gate="new", baseline=d)["status"] == "fail"


@pytest.mark.parametrize(
    "extra,reason",
    [
        ({"required": ["missing"]}, "required tool"),
        ({"limits": {"tools": 0}}, "exceeds"),
        ({"calls": [{"tool": "absent"}]}, "unknown test"),
        ({"calls": [{"tool": "echo", "args": {"text": "secret marker"}, "contains": "xxx"}]}, "assertion"),
    ],
)
def test_negative_mcp(extra, reason):
    result = run_one(
        dict(name="test", kind="mcp", command=["{python}", "echo/server.py"], **extra), BASE / "examples"
    )
    assert not result["passed"] and reason in result["reason"]
    assert "secret marker" not in str(result)
