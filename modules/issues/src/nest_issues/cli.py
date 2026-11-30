"""``nest issues token APP``: a token for the keeper, and the line for the site.

The token goes to the keeper; the line goes to the site's environment. Neither is stored
anywhere by this command.
"""

from __future__ import annotations

import argparse
from typing import Any


def _token(args: argparse.Namespace) -> int:
    from nest.bind import env_name
    from nest.manifest import load_manifest
    from nest_issues import tokens

    try:
        name = load_manifest(args.app).name
    except Exception:  # noqa: BLE001 - an application name given instead of a folder
        name = args.app
    token, kept = tokens.make()
    print("For the keeper (reads the reports, answers them), shown this once:")
    print(f"  {token}")
    print("For the site's environment:")
    print(f"  {env_name(name, 'issues', 'keeper_token_hash')}={kept}")
    return 0


def register(sub: Any) -> None:
    issues = sub.add_parser("issues", help="the issues' keeper token")
    actions = issues.add_subparsers(dest="issues_command", required=True)
    p = actions.add_parser("token", help="make a token (printed once) and the site's line")
    p.add_argument("app", help="the application's folder (or its name)")
    p.set_defaults(func=_token)
