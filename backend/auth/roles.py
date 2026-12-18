"""Change who may run analyses.

    python -m backend.auth.roles list
    python -m backend.auth.roles set someone@example.org admin
    python -m backend.auth.roles set someone@example.org researcher

Reads the same database the app does (`DATABASE_URL`, else `outputs/veritrade.db`). New
accounts start as researchers; accounts that existed before roles were introduced were made
admins by the schema migration, so nobody lost the ability to run.
"""
from __future__ import annotations

import argparse
import sys

from .service import ROLES, AuthError, list_users, set_role


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.auth.roles",
                                 description="List accounts or change an account's role.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="every account with its role")
    s = sub.add_parser("set", help="give an account a role")
    s.add_argument("email")
    s.add_argument("role", choices=ROLES)
    a = ap.parse_args(argv)

    if a.cmd == "list":
        for u in list_users():
            print(f"{u.role:<11} {u.email}")
        return 0
    try:
        u = set_role(a.email, a.role)
    except AuthError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(f"{u.email} is now {u.role}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
