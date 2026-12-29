"""How much waits for a member on one site, told to the other: a number beside its name there, never the words nor who
wrote them. Off at both ends until ``waits_to`` and ``waits_from`` name a site.

The site where something waits (``waits_to``) asks each member once whether the site they came from may be told; until
their yes nothing is, and a no, or the link taken off, ends it. The application there says how much waits for an account
(``vouch.waits``: an account's id → a number).

The other site's server (``waits_from``) asks for all of them at once (``<route>/waits``): the numbers of those who said
yes and have something waiting. It names nobody in asking, so nobody learns from it who is here or when. It asks only
when somebody here has a page open, at most once in ``FRESH`` seconds, and keeps the answer in memory alone.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from nest_auth import active_user
from sqlalchemy import select, update

from nest_vouch import notes, sites
from nest_vouch.models import Identity

log = logging.getLogger("nest.vouch")
FRESH = 45.0  # seconds an answer is good for
AGAIN = 60.0  # seconds before a site that did not answer is asked again
SECONDS = 4.0  # how long an answer is waited for
MOST = 200_000  # bytes of an answer
TOP = 99  # a larger number is told as this one


def named(text: str) -> tuple[str, ...]:
    """The sites a setting names, separated by commas or spaces."""
    return tuple(dict.fromkeys((text or "").replace(",", " ").replace(";", " ").split()))


def problems(values: dict[str, Any], to: dict[str, Any], of: dict[str, sites.Site]) -> list[str]:
    told, asked = named(str(values.get("waits_to") or "")), named(str(values.get("waits_from") or ""))
    wrong = [f"waits_to: '{s}' is not in vouch_from" for s in told if s not in of]
    wrong += [f"waits_from: '{s}' is not in vouch_to" for s in asked if s not in to]
    if len(asked) > 1:
        wrong.append("waits_from: one site")
    wrong += [f"waits_from: the address of '{s}' does not end in /back, so where to ask is not known"
              for s in asked if s in to and not to[s].begins]
    if asked:
        try:
            import nest_releases.net  # noqa: F401, PLC0415
        except ImportError:
            wrong.append("waits_from: the package nest-releases is needed (it asks other sites with care)")
    return wrong


# --- where something waits ---------------------------------------------------------------------------------


def asked_of(db: Any, user_id: int, told: tuple[str, ...]) -> list[Identity]:
    """An account's identities of the sites that may be told; each one's ``waits``: True, False, or None, not asked yet."""
    if not told:
        return []
    with db.session() as s:
        rows = list(s.scalars(select(Identity).where(Identity.user_id == user_id, Identity.iss.in_(told)).order_by(Identity.id)))
        s.expunge_all()
        return rows


def answer(db: Any, user_id: int, iss: str, yes: bool) -> bool:
    """Whether that site may be told of this account; False when the account is not linked to it."""
    with db.session() as s, s.begin():
        return bool(s.execute(update(Identity).where(Identity.user_id == user_id, Identity.iss == iss).values(waits=yes)).rowcount)


def lines(db: Any, iss: str, waits: Callable[[int], Any]) -> str:
    """What the site ``iss`` is told: a line for each of its members who said yes and has something waiting, their number
    there and how much. An account that may not come in here is left out."""
    with db.session() as s:
        rows = s.execute(select(Identity.sub, Identity.user_id).where(Identity.iss == iss, Identity.waits.is_(True)).order_by(Identity.id)).all()
    out = []
    for sub, user_id in rows:
        if active_user(db, user_id) is None:
            continue
        n = min(TOP, max(0, int(waits(user_id) or 0)))
        if n:
            out.append(f"{sub} {n}\n")
    return "".join(out)


# --- the site one came from --------------------------------------------------------------------------------


def read(body: bytes) -> dict[str, int]:
    """The answer read; ValueError for anything that is not one."""
    out: dict[str, int] = {}
    for line in body.decode("ascii").splitlines():
        sub, _, n = line.partition(" ")
        if not notes.is_word(sub) or not n.isdecimal() or len(n) > 3:
            raise ValueError("not an answer")
        out[sub] = min(TOP, int(n))
    return out


class Waiting:
    """What waits for this site's members on the other one. One a process."""

    def __init__(self, host: Any, receivers: Callable[[], dict[str, sites.Site]]) -> None:
        self._host, self._receivers = host, receivers
        self._said: dict[str, int] = {}
        self._due = 0.0  # when it may be asked again
        self._one = threading.Lock()  # one asks; whoever comes meanwhile gets what is known

    def site(self) -> sites.Site | None:
        asked = named(str(self._host.settings.get("waits_from") or ""))
        site = self._receivers().get(asked[0]) if asked else None
        return site if site is not None and site.usable and site.begins else None

    def of(self, user_id: int) -> int:
        site = self.site()
        if site is None:
            return 0
        if time.monotonic() >= self._due and self._one.acquire(blocking=False):
            try:
                self._ask(site)
            finally:
                self._one.release()
        return self._said.get(notes.subject(str(self._host.settings.get("subject_secret")), site.slug, user_id), 0)

    def _ask(self, site: sites.Site) -> None:
        from urllib.parse import urlsplit  # noqa: PLC0415

        from nest_releases import net  # noqa: PLC0415

        path = urlsplit(site.address).path.removesuffix("/back") + "/waits"
        headers = {"User-Agent": "nest-vouch", notes.HEADER: notes.call(site.key, by=str(self._host.settings.get("slug")), to=site.slug, path=path)}
        try:
            self._said = read(net.get(site.origin + path, most=MOST, seconds=SECONDS, private=bool(self._host.settings.get("private_networks")),
                                      accept="text/plain", also=headers).body)
            self._due = time.monotonic() + FRESH
        except (net.Refused, ValueError) as e:  # nothing is shown rather than what may be long read
            self._said, self._due = {}, time.monotonic() + AGAIN
            log.warning("%s did not say what waits for its members: %s", site.slug, str(e)[:80])
