"""A released version announced to the keeper (POST /api/v1/releases, from nest-images push):
each site of that application learns of it, and those set to upgrade on their own are upgraded.

A site is of the application when its agent says so (its status: app.name), or, with no agent,
when its name on the server is the application's. Its upgrade is the Upgrade button's: its
server's host helper runs `nest-site upgrade` (a backup first, rolled back if it is not
healthy), noted in its actions' log as asked by the release.
"""

from __future__ import annotations

import re
from typing import Any

from nest_keeper import host, sites
from nest_keeper.models import KeeperSite

APP = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
VERSION = re.compile(r"^[0-9][0-9A-Za-z.+-]{0,79}$")


def announce(db: Any, seal: str, settings: Any, app: str, version: str, *, who: str = "release") -> list[dict[str, str]]:
    """What each site of ``app`` did with ``version``: "upgrading" (its job), "available"
    (upgraded by hand: told), "current" (it runs it), or why it could not be upgraded."""
    if not APP.match(app or "") or not VERSION.match(version or ""):
        raise sites.SiteError("a release is an application's name and a version")
    out = []
    for site in sites.listing(db, seal):
        if site.application != app:
            continue
        with db.session() as s, s.begin():
            row = s.get(KeeperSite, site.id)
            if row is not None:
                row.available = version
        if site.running == version:
            out.append({"site": site.name, "did": "current"})
            continue
        if site.upgrades != "auto" or not site.enabled:
            out.append({"site": site.name, "did": "available"})
            continue
        out.append({"site": site.name, "did": _upgrade(db, seal, settings, site, f"{who}: {app} {version}")})
    return out


def _upgrade(db: Any, seal: str, settings: Any, site: sites.Site, who: str) -> str:
    if not site.host_site:
        return "not upgraded: it has no name on its server"
    h = host.helper_for(db, seal, settings, site)
    if h is None:
        return "not upgraded: its server's helper is not set (or its token cannot be read)"
    asleep = host.awake(db, seal, site.server_id, who)
    if asleep:
        sites.note_action(db, site.id, "server.upgrade", who, False, asleep)
        return f"not upgraded: {asleep}"
    answer = host.start(h, site.host_site, "upgrade", who)
    data = answer.data if isinstance(answer.data, dict) else {}
    started = answer.code == 202 and bool(data.get("id"))
    result = f"job {data['id']}" if started else str(data.get("error") or answer.problem or "not started")
    sites.note_action(db, site.id, "server.upgrade", who, started, result)
    return f"upgrading ({result})" if started else f"not upgraded: {result}"
