"""Synthetic stdio plugin for repeatable soak checks. No external dependencies."""

import json
import sys
import time

buffers = []
for line in sys.stdin:
    obj = json.loads(line)
    if "id" not in obj:
        continue
    method = obj["method"]
    if method == "initialize":
        result = {"protocolVersion": obj["params"]["protocolVersion"]}
    elif method == "tools/list":
        result = {"tools": [{"name": "tick", "inputSchema": {"type": "object"}}]}
    elif method == "tools/call":
        mode = obj["params"]["arguments"].get("mode", "stable")
        if mode == "grow":
            buffers.append(bytearray(1024 * 1024))
        elif mode == "crash":
            sys.exit(7)
        time.sleep(0.1)
        result = {"content": [{"type": "text", "text": "OK"}]}
    else:
        sys.exit(2)
    print(json.dumps({"jsonrpc": "2.0", "id": obj["id"], "result": result}), flush=True)
