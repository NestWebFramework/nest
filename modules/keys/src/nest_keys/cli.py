"""``nest keys``: the keys module from the command line.

nest keys invite APP --role tester [--days 7] [--name NAME] [--uses N] [--base https://...]
    an invitation (one account; with --uses, a group's: so many): its link printed once (the code after #,
    kept only as its hash)
"""

from __future__ import annotations

import argparse
import os
from typing import Any


def _nest(app: str) -> Any:
    from nest.host import create_app

    return create_app(app, environ={**os.environ}).state.nest


def invite(nest: Any, role: str, *, days: int | None = None, name: str = "", base: str = "", uses: int = 1) -> str:
    """A one-time invitation on this application: its link (``base``, else the keys module's
    ``public_url``, before the module's address; only the path when neither is known).
    Raises service.InviteError (a role not among ``invite_roles``, days under one)."""
    from nest_keys import service

    settings = nest.settings
    span = int(days if days is not None else settings.get("keys.invite_days") or 7)
    allowed = service.roles_allowed(str(settings.get("keys.invite_roles") or ""))
    code = service.new_invite(nest.bindings.get("nest.db"), role, span, name, allowed=allowed, uses=uses)
    service.note_invite(nest.bindings.get("nest.db"), None, service.invite_id(code), reason="nest keys invite",
                        role=role, uses=uses, days=span)
    path = nest.module_url("keys", "invitatie") or "/invitatie"
    root = (base or str(settings.get("keys.public_url") or "")).rstrip("/")
    return f"{root}{path}#{code}"


def _invite(args: argparse.Namespace) -> int:
    from nest_keys.service import InviteError

    nest = _nest(args.app)
    try:
        link = invite(nest, args.role, days=args.days, name=args.name or "", base=args.base or "", uses=args.uses or 1)
    except InviteError as e:
        allowed = nest.settings.get("keys.invite_roles")
        why = (f"the role may be one of: {allowed}" if e.code == "role"
               else "an invitation is for 1 to 1000 people" if e.code == "uses" else "an invitation lasts a day at least")
        print(f"✗ {why}")
        return 1
    print(link)
    if link.startswith("/"):
        print("(only the path: give --base https://... or set the keys module's public_url)")
    return 0


def register(sub: Any) -> None:
    keys = sub.add_parser("keys", help="accounts kept by a key; invitations")
    actions = keys.add_subparsers(dest="keys_command", required=True)

    p = actions.add_parser("invite", help="a one-time link that makes an account with a role")
    p.add_argument("app")
    p.add_argument("--role", required=True, help="one of the keys module's invite_roles (tester)")
    p.add_argument("--days", type=int, help="how long it stays good (default: invite_days)")
    p.add_argument("--name", help="the account's name")
    p.add_argument("--uses", type=int, help="how many accounts it may make (a group's invitation; default 1)")
    p.add_argument("--base", help="the site's address (default: the keys module's public_url)")
    p.set_defaults(func=_invite)
