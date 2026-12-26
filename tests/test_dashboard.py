import base64
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET

import pytest

from apcheck import Target, assess, write_reports
from apcheck.cli import main
from apcheck.version import VERSION


def extract(html):
    match = re.search('<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL)
    assert match
    return json.loads(match[1])


def test_offline_report_has_one_authorized_script(tmp_path):
    src = tmp_path / "plugin"
    src.mkdir()
    (src / "main.py").write_text("def ()", "utf8")
    target = "</ScRiPt><script>alert('unsafe')</script>&__VERSION____DATA____SCRIPT_HASH__"
    data = assess([Target(src, target)])
    data["findings"][0]["message"] += "\x0b" + target
    write_reports(data, tmp_path)
    html = (tmp_path / "index.html").read_bytes().decode("utf8")
    assert extract(html) == data
    assert target not in html and "innerHTML" not in html
    assert f"v{VERSION}</small>" in html
    scripts = re.findall("<script>(.*?)</script>", html, re.DOTALL)
    assert len(scripts) == 1
    expected = base64.b64encode(hashlib.sha256(scripts[0].encode("utf8")).digest()).decode("ascii")
    assert f"script-src 'sha256-{expected}'" in html
    assert "default-src 'none'" in html and "<script src=" not in html
    assert ET.parse(tmp_path / "junit.xml").findtext(".//failure").endswith("\ufffd" + target)


def test_skipped_probes_never_turn_into_passed_cases(tmp_path):
    src = tmp_path / "plugin"
    src.mkdir()
    (src / "main.py").write_text("pass", "utf8")
    data = assess([Target(src)])
    data["skipped_probes"] = ["cold", "second"]
    write_reports(data, tmp_path)
    root = ET.parse(tmp_path / "junit.xml").getroot()
    assert root.get("skipped") == "2" and root.get("tests") == "3"
    assert [case.get("name") for case in root.findall(".//testcase[skipped]")] == [
        "probe/cold",
        "probe/second",
    ]
    assert extract((tmp_path / "index.html").read_text("utf8"))["skipped_probes"] == ["cold", "second"]


def test_undecodable_path_still_writes_all_formats(tmp_path):
    src = tmp_path / "plugin"
    src.mkdir()
    (src / "main.py").write_text("def ()", "utf8")
    data = assess([Target(src)])
    data["findings"][0]["file"] = "dir/\udcfe.py"
    write_reports(data, tmp_path)
    assert extract((tmp_path / "index.html").read_text("utf8")) == data
    assert json.loads((tmp_path / "report.json").read_text("utf8")) == data
    row = json.loads((tmp_path / "report.sarif").read_text("utf8"))["runs"][0]["results"][0]
    assert row["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "dir/%5Cudcfe.py"
    assert "dir/\ufffd.py" in ET.parse(tmp_path / "junit.xml").findtext(".//failure")


def test_dashboard_matrix_missing_evidence_and_junit(tmp_path):
    src = tmp_path / "plugin"
    src.mkdir()
    (src / "package.json").write_text('{"name":"demo","version":"1.0.0"}', "utf8")
    report = tmp_path / "report"
    assert main([str(src), "--require-host", "codex@1.2", "-o", str(report)]) == 1
    data = extract((report / "index.html").read_text("utf8"))
    assert data == json.loads((report / "report.json").read_text("utf8"))
    assert data["compatibility"][0]["status"] == "missing"
    assert data["compatibility"][0]["required"]
    assert ET.parse(report / "junit.xml").find(".//failure").get("message") == "HOST.MISSING"


def test_failed_report_replace_cleans_only_temporary_file(tmp_path, monkeypatch):
    src = tmp_path / "plugin"
    src.mkdir()
    (src / "main.py").write_text("pass", "utf8")
    report = tmp_path / "report"
    report.mkdir()
    old = report / "report.json"
    old.write_text("prior result", "utf8")

    def blocked(*_args):
        raise PermissionError("locked")

    monkeypatch.setattr(os, "replace", blocked)
    with pytest.raises(PermissionError):
        write_reports(assess([Target(src)]), report)
    assert list(report.iterdir()) == [old]
    assert old.read_text("utf8") == "prior result"
