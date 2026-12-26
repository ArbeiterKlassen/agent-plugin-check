from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

from .version import VERSION


def sarif(data):
    results = []
    for f in data["findings"]:
        if f["ignored"]:
            continue
        row = dict(
            ruleId=f["rule"],
            level="error" if f["severity"] == "error" else "warning",
            message=dict(text=f["message"]),
            partialFingerprints={"apcheck/v1": f["id"]},
            properties={"target": f["target"], "gateBlocker": f["blocks"]},
        )
        if f["file"]:
            row["locations"] = [
                dict(
                    physicalLocation=dict(
                        artifactLocation=dict(uri=quote(f["file"], errors="backslashreplace")),
                        region=dict(startLine=f["line"]),
                    )
                )
            ]
        results.append(row)
    return dict(
        version="2.1.0",
        runs=[dict(tool=dict(driver=dict(name="Agent Plugin Check", version=VERSION)), results=results)],
    )


def junit(data):
    rows = data["findings"]
    skipped = data.get("skipped_probes", [])
    blockers = defaultdict(list)
    for row in rows:
        if row["blocks"]:
            blockers[row["target"]].append(row)
    names = sorted(
        {i["name"] for i in data["inventory"]}
        | {"probe/" + i["name"] for i in data["probes"]}
        | {r["target"] for r in rows}
    )
    suite = ET.Element(
        "testsuite", name="apcheck", tests=str(len(names) + len(skipped)), skipped=str(len(skipped))
    )
    failures = 0
    for name in names:
        case = ET.SubElement(suite, "testcase", name=name, classname="apcheck")
        issues = blockers.get(name)
        if issues:
            failures += 1
            ET.SubElement(case, "failure", message=issues[0]["rule"]).text = "\n".join(
                f"{r['file']}:{r['line']} {r['message']}" for r in issues
            )
    for name in skipped:
        case = ET.SubElement(suite, "testcase", name="probe/" + name, classname="apcheck.probe")
        ET.SubElement(case, "skipped", message="Not run after a blocked check or failed maintenance step")
    suite.set("failures", str(failures))
    # XML 1.0 refuses several characters that can occur in an error or POSIX filename.
    xml = ET.tostring(suite, encoding="unicode")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "\ufffd", xml)


def _dashboard(raw: str) -> str:
    template = Path(__file__).with_name("dashboard.html").read_text("utf8")
    before, marker, after = template.partition("<script>")
    script, end, _ = after.partition("</script>")
    if not marker or not end or template.count("<script>") != 1 or "__DATA__" not in before:
        raise ValueError("invalid dashboard script boundary")
    # Hash only the fixed viewer. Render all report values as text, never executable code.
    integrity = base64.b64encode(hashlib.sha256(script.encode("utf8")).digest()).decode("ascii")
    safe = raw.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return (
        template.replace("__SCRIPT_HASH__", integrity)
        .replace("__VERSION__", VERSION)
        .replace("__DATA__", safe)
    )


def write_reports(data, out):
    out = Path(out)
    out.mkdir(exist_ok=True, parents=True)
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    html = _dashboard(raw)
    for filename, body in {
        "report.json": raw,
        "report.sarif": json.dumps(sarif(data), ensure_ascii=False),
        "junit.xml": junit(data),
        "index.html": html,
    }.items():
        # A POSIX filename or child process can contribute an unpaired surrogate.
        # Preserve its JSON escape without forcing ASCII escapes on all report text.
        f = NamedTemporaryFile(
            "w", encoding="utf8", errors="backslashreplace", newline="\n", dir=out, delete=False
        )
        try:
            with f:
                f.write(body)
            os.replace(f.name, out / filename)
        except (OSError, UnicodeError):
            Path(f.name).unlink(missing_ok=True)
            raise
