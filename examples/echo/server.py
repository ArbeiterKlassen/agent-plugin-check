"""Tiny stdio fixture. Only echoes an artificial marker."""

import json
import sys

for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    method = msg["method"]
    if method == "initialize":
        result = dict(
            protocolVersion=msg["params"]["protocolVersion"],
            capabilities=dict(tools={}),
            serverInfo=dict(name="fixture", version="1"),
        )
    elif method == "tools/list":
        result = dict(
            tools=[
                dict(
                    name="echo", inputSchema=dict(type="object", properties=dict(text=dict(type="string")))
                )
            ]
        )
    elif method == "tools/call":
        result = dict(content=[dict(type="text", text=msg["params"]["arguments"]["text"])])
    else:
        sys.exit(1)
    print(json.dumps(dict(jsonrpc="2.0", id=msg["id"], result=result)), flush=True)
