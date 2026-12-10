"""The toy guard as a subprocess: reads an MCP tools/call request on stdin.

Exit codes follow mcp-guard-cli's convention: 0 allow, 2 deny, 64 bad input.
"""

import json
import sys

from toy_guard import check


def main():
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        params = request["params"]
        verdict = check(params["name"], params.get("arguments", {}))
    except (ValueError, KeyError, TypeError) as exc:
        print(f"bad request: {exc}", file=sys.stderr)
        return 64
    print(json.dumps({"allow": verdict == "allow", "tool": params["name"]}))
    return 0 if verdict == "allow" else 2


if __name__ == "__main__":
    sys.exit(main())
