"""MCP over stdio for a local client:

    REFARCH_API_TOKEN=rfa_... service/.venv/bin/python -m refarch_service.mcp_stdio

The token is one of your API tokens (POST /api/tokens) and selects the user the tools act as. It talks to the same
database as the web service (REFARCH_DATABASE_URL). A hosted client uses POST /mcp on the web service instead.
"""
from __future__ import annotations

import json
import os
import sys

from .config import Settings
from .mcp import handle
from .service import Service


def main():
    svc = Service(Settings.from_env())
    actor = svc.user_for_token(os.environ.get("REFARCH_API_TOKEN", ""))
    if not actor:
        print("REFARCH_API_TOKEN is missing or not a valid token", file=sys.stderr)
        return 2
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            out = handle(svc, actor, msg)
        if out is not None:
            sys.stdout.write(json.dumps(out, default=str) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
