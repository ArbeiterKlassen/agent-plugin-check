"""Invoke the installed read-only MCP reader against a temporary synthetic report."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from apcheck.reader import main


def serve() -> None:
    report = {
        "schema": 1,
        "status": "pass",
        "gate": "error",
        "summary": {"errors": 0, "blockers": 0},
        "inventory": [{"name": f"fixture-{i}", "host": "synthetic"} for i in range(32)],
        "findings": [],
        "probes": [],
    }
    with TemporaryDirectory() as work:
        path = Path(work) / "report.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        main([str(path)])


if __name__ == "__main__":
    serve()
