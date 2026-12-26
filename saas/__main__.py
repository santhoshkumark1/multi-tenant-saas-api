"""CLI: create a tenant (prints its first admin key once) or serve the API.

  python -m saas --db trellis.db create-tenant "Copperleaf Studio"
  python -m saas --db trellis.db serve --port 8000
"""
from __future__ import annotations

import argparse
import sys

from .db import Database
from .tenants import create_tenant


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="saas")
    p.add_argument("--db", default="trellis.db")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-tenant"); c.add_argument("name")
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8000)
    args = p.parse_args(argv)
    db = Database(args.db)
    if args.cmd == "create-tenant":
        tid, key = create_tenant(db, args.name)
        print(f"tenant {tid} created. Admin API key (shown once):\n{key}")
        return 0
    import uvicorn

    from .api import create_app

    uvicorn.run(create_app(db), port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
