"""Read a single preselected report over stdio. Never run a test or accept a path over RPC."""

import argparse
import json
import sys
from pathlib import Path

from .core import previous
from .version import VERSION


def handle(data, req):
    method = req.get("method")
    params = req.get("params", {})
    if "id" not in req:
        return None
    envelope = dict(jsonrpc="2.0", id=req["id"])
    result: dict
    if method == "initialize":
        result = dict(
            protocolVersion="2024-11-05",
            capabilities={"tools": {}},
            serverInfo={"name": "apcheck-report", "version": VERSION},
        )
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {
            "tools": [
                {
                    "name": "quality_report",
                    "description": "Read a fixed local acceptance report. Returns summary or a bounded page, without code or raw probe logs.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "section": {
                                "enum": ["summary", "findings", "inventory", "probes", "compatibility"]
                            },
                            "offset": {"type": "integer", "minimum": 0},
                            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                            "blockers": {"type": "boolean"},
                        },
                        "additionalProperties": False,
                    },
                    "annotations": {"readOnlyHint": True, "openWorldHint": False},
                }
            ]
        }
    elif method == "tools/call":
        args = params.get("arguments", {})
        key = args.get("section", "summary")
        start = args.get("offset", 0)
        limit = args.get("limit", 10)
        if (
            params.get("name") != "quality_report"
            or key not in ("summary", "findings", "probes", "inventory", "compatibility")
            or type(start) is not int
            or start < 0
            or type(limit) is not int
            or not 1 <= limit <= 20
            or set(args) - {"section", "offset", "limit", "blockers"}
        ):
            raise ValueError()
        if key == "summary":
            page = {
                "gate": data["gate"],
                "status": data["status"],
                "summary": data["summary"],
                "probes": len(data["probes"]),
            }
        else:
            rows = data.get("compatibility", []) if key == "compatibility" else data[key]
            if key == "findings" and args.get("blockers"):
                rows = [f for f in rows if f["blocks"]]
            if key == "compatibility" and args.get("blockers"):
                rows = [r for r in rows if r["required"] and r["status"] != "pass"]
            items: list = []
            for row in rows[start : start + limit]:
                if len(json.dumps([*items, row], ensure_ascii=False)) > 8000:
                    if not items:
                        items.append({"omitted": "oversized item", "index": start})
                    break
                items.append(row)
            end = start + len(items)
            page = {"items": items, "total": len(rows), "nextOffset": end if end < len(rows) else None}
        result = {"content": [{"type": "text", "text": json.dumps(page, ensure_ascii=False)}]}
    else:
        return {**envelope, "error": {"code": -32601, "message": "Unknown method"}}
    return {**envelope, "result": result}


def main(argv=None):
    cli = argparse.ArgumentParser()
    cli.add_argument("report", type=Path)
    path = cli.parse_args(argv).report
    data = previous(path)
    for line in sys.stdin.buffer:
        obj = {}
        try:
            obj = json.loads(line)
            out = handle(data, obj)
        except (KeyError, AttributeError, TypeError, ValueError, RecursionError):
            out = {
                "jsonrpc": "2.0",
                "id": obj.get("id") if isinstance(obj, dict) else None,
                "error": {"code": -32602, "message": "Invalid request"},
            }
        if out is not None:
            print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
