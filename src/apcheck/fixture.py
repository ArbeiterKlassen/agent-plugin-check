"""Test-only stdio fixture. No external actions or model calls."""

import json
import sys


def main():
    while line := sys.stdin.buffer.readline(1048577):
        if len(line) > 1048576:
            return
        msg = json.loads(line)
        if "id" not in msg:
            continue
        method = msg["method"]
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        if method == "initialize":
            reply["result"] = {
                "protocolVersion": msg["params"]["protocolVersion"],
                "serverInfo": {"name": "apcheck-fixture", "version": "1"},
                "capabilities": {"tools": {}},
            }
        elif method == "tools/list":
            reply["result"] = {
                "tools": [
                    {
                        "name": "apcheck_ping",
                        "description": "An inert registration marker",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                ]
            }
        elif method == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "Unsupported"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
