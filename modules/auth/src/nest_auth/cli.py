"""``nest auth``: accounts from the command line.

nest auth create-user APP EMAIL [--name NAME] [--role admin] [--password-stdin]
nest auth set-password APP EMAIL [--password-stdin]      a forgotten password set anew (its sessions and passkeys end)
nest auth sign-out-everywhere APP EMAIL
nest auth allow-handoff APP EMAIL [--off]   a keeper's hand-off may sign in an account made otherwise
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from typing import Any

from sqlalchemy import select


def _db(app: str) -> Any:
    from nest.host import create_app

    nest = create_app(app, environ={**os.environ}).state.nest
    return nest, nest.bindings.get("nest.db")


def _note(db: Any, action: str, user_id: int, after: str = "") -> None:
    """In the audit log, by the command's name: whoever has the server did it, and must be able to
    even while the log's table is not made yet."""
    from nest_auth.audit import record

    try:
        record(db, "nest auth", action, f"account:{user_id}", level="danger", after=after)
    except Exception as e:  # noqa: BLE001
        print(f"  not in the audit log: {type(e).__name__}")


def _create(args: argparse.Namespace) -> int:
    from nest_auth.sessions import AccountError, create_user

    nest, db = _db(args.app)
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password: ")
        if getpass.getpass("Again: ") != password:
            print("✗ the passwords differ")
            return 1
    try:
        user = create_user(
            db,
            args.email,
            password,
            name=args.name or "",
            roles=tuple(args.role or ()),
            min_length=int(nest.settings.get("auth.min_password_length")),
        )
    except AccountError as e:
        print(f"✗ {e}")
        return 1
    _note(db, "auth.accounts", user.id, ",".join(sorted(user.roles)))
    print(f"✓ {user.email} (roles: {', '.join(sorted(user.roles)) or 'none'})")
    return 0


def _set_password(args: argparse.Namespace) -> int:
    from nest_auth.sessions import AccountError, reset_password

    nest, db = _db(args.app)
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("New password: ")
        if getpass.getpass("Again: ") != password:
            print("✗ the passwords differ")
            return 1
    try:
        user = reset_password(db, args.email, password, min_length=int(nest.settings.get("auth.min_password_length")))
    except AccountError as e:
        print(f"✗ {e}")
        return 1
    # whoever has a device of theirs keeps no other way in (as with a password set by a link)
    ended = nest.lookup("auth.ways_in_end", user.id)
    _note(db, "auth.password", user.id, "set by the command line, its passkeys ended" if ended else "")
    print(f"✓ {user.email}: a new password; its sessions have ended{', and its passkeys' if ended else ''}")
    return 0


def _sign_out(args: argparse.Namespace) -> int:
    from nest_auth.models import User
    from nest_auth.sessions import close_all_sessions, normalize_email

    _nest, db = _db(args.app)
    with db.session() as s:
        user_id = s.scalar(select(User.id).where(User.email == normalize_email(args.email)))
    if user_id is None:
        print("✗ no such account")
        return 1
    close_all_sessions(db, user_id)
    _note(db, "auth.sign_out", user_id)
    print("✓ every session of that account has ended")
    return 0


def _allow_handoff(args: argparse.Namespace) -> int:
    from nest_auth.sessions import AccountError, allow_handoff

    _nest, db = _db(args.app)
    try:
        user = allow_handoff(db, args.email, not args.off)
    except AccountError as e:
        print(f"✗ {e}")
        return 1
    _note(db, "auth.handoff", user.id, "not allowed" if args.off else "allowed")
    said = "no longer signed in by a keeper's hand-off" if args.off else "a keeper's hand-off may sign it in and give it roles"
    print(f"✓ {user.email}: {said}")
    return 0


def register(sub: Any) -> None:
    auth = sub.add_parser("auth", help="accounts")
    actions = auth.add_subparsers(dest="auth_command", required=True)

    p = actions.add_parser("create-user", help="create an account")
    p.add_argument("app")
    p.add_argument("email")
    p.add_argument("--name")
    p.add_argument("--role", action="append", help="a role; repeat for several (admin has all)")
    p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    p.set_defaults(func=_create)

    p = actions.add_parser("set-password", help="set an account's password (a forgotten one); its sessions and passkeys end")
    p.add_argument("app")
    p.add_argument("email")
    p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    p.set_defaults(func=_set_password)
    p = actions.add_parser("sign-out-everywhere", help="end every session of an account")
    p.add_argument("app")
    p.add_argument("email")
    p.set_defaults(func=_sign_out)

    p = actions.add_parser("allow-handoff", help="let a keeper's hand-off sign in an account made otherwise")
    p.add_argument("app")
    p.add_argument("email")
    p.add_argument("--off", action="store_true", help="no longer")
    p.set_defaults(func=_allow_handoff)
