"""Portable static regression demo. No plugin process or host is started."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from apcheck import Target, assess, write_reports
from apcheck.compatibility import Compatibility


def demo(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as work:
        plugin = Path(work)
        manifest = {"name": "sample", "version": "1.0.0", "main": "index.js"}
        package = plugin / "package.json"
        package.write_text(json.dumps(manifest), encoding="utf-8")
        (plugin / "index.js").write_text("export const ready = true", encoding="utf-8")
        targets = [Target(plugin, name="example")]
        baseline = assess(targets, fingerprint=True)
        write_reports(baseline, output / "baseline")

        policy = Compatibility.load(None, ["example@1.0"], None)
        missing = assess(targets, compatibility=policy)
        write_reports(missing, output / "missing-evidence")

        manifest.update(version="1.0.1", main="missing.js")
        package.write_text(json.dumps(manifest), encoding="utf-8")
        regression = assess(targets, baseline=baseline, gate="new", fingerprint=True)
        write_reports(regression, output / "regression")
        if (
            baseline["status"] != "pass"
            or missing["status"] != "fail"
            or missing["compatibility"][0]["status"] != "missing"
            or regression["status"] != "fail"
            or not any(i["rule"] == "PKG.ENTRY" and i["blocks"] for i in regression["findings"])
        ):
            raise RuntimeError("unexpected gate decision")
        print("Static baseline passed. Missing host evidence and broken entry both blocked.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="a new report directory")
    demo(parser.parse_args().out)
