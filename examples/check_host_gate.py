"""Black-box negative controls for the installed CLI. No host is launched."""

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory


def check(root: Path) -> None:
    bundle = root / "synthetic"
    bundle.mkdir()
    (bundle / "package.json").write_text('{"version":"1.0.0","main":"index.js"}', encoding="utf-8")
    (bundle / "index.js").write_text("export const value = 5", encoding="utf-8")
    evidence = root / "synthetic.json"

    def run(label, expected, *args):
        path = root / label
        result = subprocess.run(
            ["apcheck", str(bundle), "--require-host", "fixture@1.0", "-o", str(path), *args],
            timeout=30,
        )
        if result.returncode != 1:
            raise RuntimeError(f"{label} should block with exit 1, got {result.returncode}")
        report = json.loads((path / "report.json").read_text(encoding="utf-8"))
        (row,) = report["compatibility"]
        if report["status"] != "fail" or row["status"] != expected or not row["required"]:
            raise RuntimeError(f"{label} should block as {expected}")
        return row

    row = run("no-evidence", "missing")
    observation = {
        k: row[k] for k in ("target", "plugin_version", "host", "host_version", "artifact_sha256")
    }
    checks = (
        "cold_start plugin_loaded tools_ready long_history history_loaded "
        "sidebar_present input_editable no_message no_errors"
    )
    observation.update(
        source="simulated",
        observed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        checks=dict.fromkeys(checks.split(), True),
    )
    evidence.write_text(json.dumps({"schema": 1, "records": [observation]}), encoding="utf-8")
    flags = ["--host-evidence", str(evidence)]
    run("simulation", "unverified", *flags)
    run("repeat", "unverified", *flags, "--gate", "new", "--baseline", str(root / "simulation/report.json"))
    (bundle / "panel.css").write_text("body{color:navy}", encoding="utf-8")
    run("changed-assets", "mismatch", *flags)


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        check(Path(temp))
    print("PASS: missing, simulated, repeated and wrong-artifact evidence all blocked")
