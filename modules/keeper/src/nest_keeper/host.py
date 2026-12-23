"""The keeper and the host helpers (nest-host, deploy/site/): restarts, backups, upgrades,
rollbacks and restores of the sites nest-site runs, on this server and on others.

Each server is a row (Servers, in the panel): its helper's address, its token (``nh_``,
kept encrypted like the agents'), and, for a helper published through a Cloudflare tunnel,
the Cloudflare Access service token sent with every request. A watched site names its
server and its name there (``host_site``); a site without a server uses the helper of the
keeper's settings (``host_url``, ``host_token``), as before servers were kept.

Plain http is accepted only to this machine or a private network (the Docker bridge); a
helper elsewhere is reached through https (its tunnel's address).
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select, update

from nest_keeper import sites
from nest_keeper.models import KeeperServer, KeeperSite

ACTIONS = {
    "restart": "Restart",
    "backup": "Back up",
    "upgrade": "Upgrade",
    "rollback": "Roll back",
    "start": "Start",
    "stop": "Stop",
}


RESTORE = "restore"  # an action of its own: it names an archive
# every job of a site, as its page names it (some are asked for by others: a module's own pages)
SAID = {**ACTIONS, RESTORE: "Restore", "retag": "Another release", "clone": "Copied over another", "create": "Made",
        "resources": "How it runs", "mail": "Its mail", "pull": "Release fetched"}


@dataclass
class Helper:
    url: str
    token: str
    headers: dict[str, str] = field(default_factory=dict)  # Cloudflare Access's, if any
    name: str = ""  # the server's name ("": the keeper's settings)


def helper(settings: Any) -> Helper | None:
    """The host helper the keeper is given, or None (no address or no token)."""
    url = str(settings.get("host_url") or "").strip().rstrip("/")
    token = str(settings.get("host_token") or "").strip()
    if not url or not token:
        return None
    return Helper(url, token)


def check_url(url: str) -> str | None:
    """Why this address will not do for the helper, or None."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "host_url: an http(s) address is needed"
    if parts.scheme == "http" and not sites._private(parts.hostname):
        return "host_url: plain http only on this machine or a private network (the Docker bridge)"
    return None


def call_host(
    h: Helper, path: str, *, method: str = "GET", who: str = "", body: dict | None = None
) -> sites.Answer:
    problem = check_url(h.url)
    if problem:
        return sites.Answer(False, problem=problem)
    extra: dict[str, Any] = {}
    if body is not None:
        extra["body"] = body
    if h.headers:
        extra["headers"] = h.headers
    return sites.call(h.url, h.token, path, method=method, timeout=15, who=who, **extra)


def state(h: Helper, site: str) -> sites.Answer:
    return call_host(h, f"sites/{urllib.parse.quote(site)}")


def start(h: Helper, site: str, action: str, who: str) -> sites.Answer:
    if action not in ACTIONS:
        return sites.Answer(False, problem=f"no action '{action}'")
    return call_host(h, f"sites/{urllib.parse.quote(site)}/{action}", method="POST", who=who)


def backups(h: Helper, site: str) -> sites.Answer:
    """The archives in the site's data folder on its server."""
    return call_host(h, f"sites/{urllib.parse.quote(site)}/backups")


def restore(h: Helper, site: str, who: str, body: dict[str, str]) -> sites.Answer:
    """Put an archive back: {"archive": name} (one on the server), or with a "ticket" and
    its "sha256", one the helper downloads from the keeper first."""
    path = f"sites/{urllib.parse.quote(site)}/{RESTORE}"
    return call_host(h, path, method="POST", who=who, body=body)


def drop(h: Helper, site: str, who: str, name: str) -> sites.Answer:
    """An old archive deleted from the site's backups/ on its server (never its newest: the helper
    refuses it)."""
    return call_host(h, f"sites/{urllib.parse.quote(site)}/drop", method="POST", who=who, body={"archive": name})


def job(h: Helper, job_id: str) -> sites.Answer:
    return call_host(h, f"jobs/{urllib.parse.quote(job_id, safe='')}")


def logs(h: Helper, site: str, lines: int = 200) -> sites.Answer:
    return call_host(h, f"sites/{urllib.parse.quote(site)}/logs?lines={int(lines)}")


# --- the servers ---------------------------------------------------------------------------

ACCESS_ID = re.compile(r"^[A-Za-z0-9._-]{1,200}$")
TUNNEL = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def clean_tunnel(value: Any) -> str:
    """A Cloudflare tunnel's id (a UUID, as Zero Trust shows it), or ""."""
    value = str(value or "").strip().lower()
    if value and not TUNNEL.match(value):
        raise sites.SiteError("a Cloudflare tunnel's id is a UUID (Zero Trust, Networks, Tunnels)")
    return value


@dataclass
class Server:
    id: int
    name: str
    url: str
    has_token: bool
    token_lost: bool  # kept, but the keeper's key changed: give it again
    access_id: str
    has_access: bool
    sites: list[str] = field(default_factory=list)
    wake_via: int | None = None  # the server whose nest-host wakes this one (it sleeps)
    wake_name: str = ""  # its name in that nest-host's WAKE
    tunnel: str = ""  # its Cloudflare tunnel's id

    @property
    def sleeps(self) -> bool:
        return self.wake_via is not None


def _server(row: KeeperServer, secret: str, names: list[str]) -> Server:
    return Server(
        row.id,
        row.name,
        row.url,
        bool(row.token),
        bool(row.token) and sites.unseal(secret, row.token) is None,
        row.access_id,
        bool(row.access_id and row.access_secret),
        names,
        row.wake_via,
        row.wake_name or "",
        row.tunnel or "",
    )


def servers(db: Any, secret: str) -> list[Server]:
    with db.session() as s:
        names: dict[int, list[str]] = {}
        for sid, name in s.execute(
            select(KeeperSite.server_id, KeeperSite.name).where(KeeperSite.server_id.is_not(None))
        ):
            names.setdefault(sid, []).append(name)
        rows = s.scalars(select(KeeperServer).order_by(KeeperServer.name))
        return [_server(r, secret, sorted(names.get(r.id, []))) for r in rows]


def server(db: Any, secret: str, server_id: int) -> Server | None:
    return next((x for x in servers(db, secret) if x.id == server_id), None)


def _clean_server(name: str, url: str, token: str, access_id: str) -> tuple[str, str, str, str]:
    name = name.strip()
    if not name or len(name) > 120:
        raise sites.SiteError("a server needs a name, of at most 120 characters")
    url = sites.clean_url(url, what="helper's address")
    problem = check_url(url)
    if problem:
        raise sites.SiteError(problem)
    token = token.strip()
    if token and (not token.startswith("nh_") or len(token) > 100):
        raise sites.SiteError("the helper's token starts with nh_ (nest-host token)")
    access_id = access_id.strip()
    if access_id and not ACCESS_ID.match(access_id):
        raise sites.SiteError("Cloudflare Access: the client ID is letters, digits, dots, dashes")
    return name, url, token, access_id


WAKE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def _clean_wake(
    s: Any, server_id: int | None, wake_via: Any, wake_name: str
) -> tuple[int | None, str]:
    """Who wakes this server (another server's id) and its name there; (None, "") when it
    is always on."""
    via = int(wake_via) if str(wake_via or "").strip().isdigit() else None
    wake_name = (wake_name or "").strip().lower()
    if via is None:
        return None, ""
    if via == server_id:
        raise sites.SiteError("a server cannot wake itself: choose another on its network")
    if s.get(KeeperServer, via) is None:
        raise sites.SiteError("no such server to wake it")
    if not WAKE_NAME.match(wake_name):
        raise sites.SiteError("its name in that server's WAKE (ai-box): letters, digits, dashes")
    return via, wake_name


def add_server(
    db: Any,
    secret: str,
    *,
    name: str,
    url: str,
    token: str,
    access_id: str = "",
    access_secret: str = "",
    wake_via: Any = None,
    wake_name: str = "",
    tunnel: str = "",
) -> int:
    name, url, token, access_id = _clean_server(name, url, token, access_id)
    if not token:
        raise sites.SiteError("the helper's token is needed (nest-host token, on that server)")
    access_secret = access_secret.strip()
    if bool(access_id) != bool(access_secret):
        raise sites.SiteError("Cloudflare Access: both the client ID and its secret, or neither")
    with db.session() as s, s.begin():
        via, wake_name = _clean_wake(s, None, wake_via, wake_name)
        row = KeeperServer(
            name=name,
            url=url,
            token=sites.seal(secret, token),
            access_id=access_id,
            access_secret=sites.seal(secret, access_secret),
            wake_via=via,
            wake_name=wake_name,
            tunnel=clean_tunnel(tunnel),
        )
        s.add(row)
        s.flush()
        return row.id


def edit_server(
    db: Any,
    secret: str,
    server_id: int,
    *,
    name: str,
    url: str,
    token: str = "",
    access_id: str = "",
    access_secret: str = "",
    wake_via: Any = None,
    wake_name: str = "",
    tunnel: str = "",
) -> None:
    """Change a server; an empty token or Access secret keeps the one it has (an empty client
    ID takes Access off)."""
    name, url, token, access_id = _clean_server(name, url, token, access_id)
    access_secret = access_secret.strip()
    with db.session() as s, s.begin():
        row = s.get(KeeperServer, server_id)
        if row is None:
            raise sites.SiteError("no such server")
        if url != row.url and not token:
            raise sites.SiteError("a new address needs the helper's token given again")
        if access_id and not (access_secret or row.access_secret):
            raise sites.SiteError("Cloudflare Access: its client secret is needed too")
        row.wake_via, row.wake_name = _clean_wake(s, server_id, wake_via, wake_name)
        row.name, row.url, row.access_id = name, url, access_id
        row.tunnel = clean_tunnel(tunnel)
        if token:
            row.token = sites.seal(secret, token)
        if not access_id:
            row.access_secret = ""
        elif access_secret:
            row.access_secret = sites.seal(secret, access_secret)


def wake(db: Any, secret: str, server_id: int, who: str = "") -> sites.Answer:
    """Ask the server that wakes this one to send its magic packet."""
    with db.session() as s:
        row = s.get(KeeperServer, server_id)
        via, name = (row.wake_via, row.wake_name) if row is not None else (None, "")
    if via is None:
        return sites.Answer(False, problem="this server does not sleep: nothing to wake")
    h = helper_of(db, secret, via)
    if h is None:
        return sites.Answer(False, problem="the server that wakes it has no readable token")
    return call_host(h, f"wake/{urllib.parse.quote(name)}", method="POST", who=who)


def awake(
    db: Any,
    secret: str,
    server_id: int | None,
    who: str = "",
    wait: float = 240,
    pause: Any = time.sleep,
) -> str:
    """The server answering, woken first if it sleeps (it boots, or comes back from suspend,
    then its helper answers): "" when it answers, else why not."""
    if server_id is None:
        return ""
    with db.session() as s:
        row = s.get(KeeperServer, server_id)
        sleeps = row is not None and row.wake_via is not None
    if not sleeps:
        return ""
    h = helper_of(db, secret, server_id)
    if h is None:
        return "its token cannot be read: give it again"
    if about(h).code == 200:
        return ""
    woke = wake(db, secret, server_id, who)
    if woke.code != 202:
        data = woke.data if isinstance(woke.data, dict) else {}
        return f"it sleeps, and waking it failed: {data.get('error') or woke.problem}"
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        pause(5)
        if about(h).code == 200:
            return ""
    return f"it was woken but did not answer in {wait:.0f} s"


def remove_server(db: Any, server_id: int) -> bool:
    """Forget a server; its sites keep being watched, with no helper of their own."""
    with db.session() as s, s.begin():
        row = s.get(KeeperServer, server_id)
        if row is None:
            return False
        s.execute(
            update(KeeperSite).where(KeeperSite.server_id == server_id).values(server_id=None)
        )
        s.execute(
            update(KeeperServer)
            .where(KeeperServer.wake_via == server_id)
            .values(wake_via=None, wake_name="")
        )
        s.delete(row)
        return True


def helper_of(db: Any, secret: str, server_id: int) -> Helper | None:
    """A server's helper, its token and Access headers unsealed (None: no readable token)."""
    with db.session() as s:
        row = s.get(KeeperServer, server_id)
        if row is None:
            return None
        token = sites.unseal(secret, row.token)
        if not token:
            return None
        headers = {}
        access = sites.unseal(secret, row.access_secret) if row.access_id else None
        if row.access_id and access:
            headers = {"CF-Access-Client-Id": row.access_id, "CF-Access-Client-Secret": access}
        return Helper(row.url, token, headers, row.name)


def helper_for(db: Any, secret: str, settings: Any, site: sites.Site) -> Helper | None:
    """The helper that acts on this site: its server's, else the keeper's settings'."""
    if site.server_id is not None:
        return helper_of(db, secret, site.server_id)
    return helper(settings)


def about(h: Helper) -> sites.Answer:
    """The helper's own answer: its host's name, its sites, the actions it allows."""
    return call_host(h, "")


# --- the servers' scripts ------------------------------------------------------------------

SCRIPT_NAMES = ("nest-host", "nest-site")


def _scripts_dir() -> Path | None:
    """Where this keeper's own nest-site and nest-host are: its image's copies, or the
    repository it runs from (a developer's)."""
    candidates = [os.environ.get("NEST_HOST_SCRIPTS", ""), "/src/nest/deploy/site"]
    candidates += [str(p / "deploy" / "site") for p in Path(__file__).resolve().parents]
    for c in candidates:
        if c and all((Path(c) / n).is_file() for n in SCRIPT_NAMES):
            return Path(c)
    return None


def own_scripts() -> dict[str, bytes]:
    found = _scripts_dir()
    return {n: (found / n).read_bytes() for n in SCRIPT_NAMES} if found else {}


def compare_scripts(answer: dict[str, Any], own: dict[str, bytes]) -> dict[str, Any]:
    """A helper's scripts against the keeper's: whether it says them (an older one does not),
    each the same or not, whether it may replace them, whether it is allowed to."""
    theirs = answer.get("scripts") if isinstance(answer.get("scripts"), dict) else None
    if not own:
        return {"known": False, "problem": "the keeper has no copy of the scripts"}
    if theirs is None:
        return {"known": False, "problem": "an older nest-host: update it by hand once"}
    each = {}
    for name in SCRIPT_NAMES:
        t = theirs.get(name) or {}
        each[name] = {
            "same": t.get("sha256") == hashlib.sha256(own[name]).hexdigest(),
            "writable": bool(t.get("writable")),
            "path": str(t.get("path") or ""),
        }
    return {
        "known": True,
        "each": each,
        "same": all(e["same"] for e in each.values()),
        "writable": all(e["writable"] for e in each.values()),
        "allowed": "self-update" in (answer.get("allow") or []),
    }


def update_scripts(h: Helper, who: str = "") -> sites.Answer:
    """The keeper's nest-site and nest-host sent to a helper, which checks and puts them in
    place, then restarts."""
    own = own_scripts()
    if not own:
        return sites.Answer(False, problem="the keeper has no copy of the scripts")
    files = {
        n: {"content": base64.b64encode(d).decode(), "sha256": hashlib.sha256(d).hexdigest()}
        for n, d in own.items()
    }
    return call_host(h, "host/update", method="POST", who=who, body={"files": files})
