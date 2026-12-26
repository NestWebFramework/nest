"""What a member is trusted with on one site, told to another: a helper there is a helper here, in one part of this
site, for as long as they are one there. Off at both ends until ``roles_to`` and ``roles_from`` name a site.

The site asked (``roles_to``) says which of its roles are told, to which site, by which word; one word at most, the first
that fits. The word goes in the signed note, only from a session that could open that site's own panel; and that site's
server answers it alone (``<route>/role``) what the word is now.

The site that asked (``roles_from``) says in which part of it that site's words are roles, and which. A role begins with
a note, never with an answer: the member came themselves, said yes to its being told, and nobody guesses. From then on
this site asks: as the panel is opened, every ``role_ask_minutes`` while it is open on some device of theirs, and every
``role_idle_minutes`` otherwise. Each answer is all there is to it (nest_auth.sourced): the same, another role, or none.
Without an answer the role holds ``role_hold_minutes`` from the last, then rests.

An account that has something else already (a role given here, another site's word, an email) takes a site's first word
only from a browser with its panel open: whose it is was shown there (nest_auth.sourced).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from nest_auth import (
    active_user,
    entrust_from,
    held_by,
    let_enrol,
    opened_here,
    panel_asks,
    panel_opened,
    told_accounts,
    told_by,
    waits_for_panel,
)
from nest_auth.models import Grant
from sqlalchemy import select, update

from nest_vouch import notes, sites
from nest_vouch.models import Identity, utcnow

log = logging.getLogger("nest.vouch")
NONE = "none"  # the answer for one who has no role that is told
AGAIN = 60.0  # seconds before a site that did not answer is asked again
MOMENT = 15.0  # seconds within which the panel's page, opened again, does not ask again
LONGEST = 64  # bytes of an answer: a word


# --- the settings ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Taken:
    """What the words of a site are here: the part of this site, and {its word: the role there}."""

    scope: str
    roles: dict[str, str]

    def of(self, word: str) -> set[tuple[str, str]]:
        role = self.roles.get(word) if word else None
        return {(role, self.scope)} if role else set()


def _pairs(text: str, slug: str, wrong: list[str]) -> list[tuple[str, str]]:
    """"keeper, gamemaster = moderator" → [("keeper", "keeper"), ("gamemaster", "moderator")]."""
    out: list[tuple[str, str]] = []
    for part in (p.strip() for p in text.split(",")):
        left, eq, right = (x.strip() for x in part.partition("="))
        right = right if eq else left
        if not notes.is_role(left) or not notes.is_role(right):
            wrong.append(f"'{slug}': each role is a word, or word = word")
        elif left in dict(out):
            wrong.append(f"'{slug}': '{left}' is written twice")
        else:
            out.append((left, right))
    return out


def _entries(text: str, parts: int, wrong: list[str]) -> list[list[str]]:
    out: list[list[str]] = []
    for entry in sites.entries(text):
        found = [p.strip() for p in entry.split("|")]
        if len(found) != parts or not sites.SLUG.fullmatch(found[0]):
            wrong.append(f"'{found[0][:40]}': an entry has {parts} parts, the first a site's short name")
        elif found[0] in {o[0] for o in out}:
            wrong.append(f"'{found[0]}' is written twice")
        else:
            out.append(found)
    return out


@lru_cache(maxsize=32)
def parse_to(text: str) -> tuple[dict[str, tuple[tuple[str, str], ...]], tuple[str, ...]]:
    """``roles_to``: {site: ((a role here, the word told), …)}, and what is wrong with what is written."""
    wrong: list[str] = []
    of = {slug: tuple(_pairs(said, slug, wrong)) for slug, said in _entries(text, 2, wrong)}
    wrong += [f"'{slug}': no site takes the administrator's role from another" for slug, pairs in of.items() if any(w == "admin" for _r, w in pairs)]
    return of, tuple(wrong)


@lru_cache(maxsize=32)
def parse_from(text: str) -> tuple[dict[str, Taken], tuple[str, ...]]:
    """``roles_from``: {site: what its words are here}, and what is wrong with what is written."""
    wrong: list[str] = []
    of = {}
    for slug, scope, said in _entries(text, 3, wrong):
        pairs = dict(_pairs(said, slug, wrong))
        if not re.fullmatch(r"[a-z][a-z0-9-]*:[a-z0-9][a-z0-9_-]*", scope) or len(scope) > 120:
            wrong.append(f"'{slug}': a role is taken only in one part of this site (kind:name)")
        elif "admin" in pairs.values():
            wrong.append(f"'{slug}': no other site makes an administrator")
        else:
            of[slug] = Taken(scope, pairs)
    return of, tuple(wrong)


def problems(values: dict[str, Any], to: dict[str, Any], of: dict[str, sites.Site]) -> list[str]:
    """What is wrong with the settings about roles, beside the sites they name (``vouch_to``, ``vouch_from``)."""
    told, wrong_to = parse_to(str(values.get("roles_to") or ""))
    taken, wrong_from = parse_from(str(values.get("roles_from") or ""))
    wrong = [*(f"roles_to: {w}" for w in wrong_to), *(f"roles_from: {w}" for w in wrong_from)]
    wrong += [f"roles_to: '{s}' is not in vouch_to" for s in told if s not in to]
    wrong += [f"roles_from: '{s}' is not in vouch_from" for s in taken if s not in of]
    wrong += [f"roles_from: the address of '{s}' does not end in /ask, so where to ask is not known"
              for s in taken if s in of and not urlsplit(of[s].address).path.endswith("/ask")]
    if taken and int(values.get("role_hold_minutes") or 0) <= max(int(values.get(n) or 0) for n in ("role_ask_minutes", "role_idle_minutes")):
        wrong.append("role_hold_minutes: a role holds longer than the time between two askings")
    if taken:
        try:
            import nest_releases.net  # noqa: F401, PLC0415
        except ImportError:
            wrong.append("roles_from: the package nest-releases is needed (it asks other sites with care)")
    return wrong


# --- the site asked --------------------------------------------------------------------------------------


def word_for(db: Any, pairs: tuple[tuple[str, str], ...], user_id: int) -> str:
    """The word told of an account now, asked of the database; "" for none, or for one that may not come in. Only of
    what it holds everywhere: a role in one part of this site says nothing outside."""
    from nest_auth.sessions import IMPLIES  # noqa: PLC0415

    user = active_user(db, user_id)
    if user is None:
        return ""
    held = set(user.roles).union(*(IMPLIES.get(r, set()) for r in user.roles))
    return next((word for role, word in pairs if role in held), "")


# --- the site that asked ---------------------------------------------------------------------------------


def source(identity: Identity) -> str:
    """What auth calls whoever told a role: the site and which of its members (an account may have two there)."""
    return f"{identity.iss}:{identity.id}"


def _silence(e: Exception) -> str:
    return str(e)[:80]


class Roles:
    """What the other sites' words are here: taken from a note, and asked about since. One a process."""

    def __init__(self, host: Any, db: Any, issuers: Callable[[], dict[str, sites.Site]]) -> None:
        self._host, self._db, self._issuers = host, db, issuers
        self._tried: dict[int, float] = {}  # identity: when it was last asked about, answered or not
        self._waits: dict[str, float] = {}  # a site that did not answer: until when it is left alone
        self._rested: set[tuple[int, str]] = set()  # told that they rest

    @property
    def _nest(self) -> Any:
        return self._host._nest

    def _set(self, name: str) -> int:
        return int(self._host.settings.get(name))

    def taken(self) -> dict[str, Taken]:
        """The sites whose words are roles here: none where the panel asks no step of its own, for coming in from
        another site would open it."""
        if not panel_asks(self._nest):
            return {}
        return parse_from(str(self._host.settings.get("roles_from") or ""))[0]

    def _tell(self, identity: Identity, user_id: int, site: sites.Site, word: str, at: Any, *, note: bool, opened: bool = False) -> bool:
        """The word as told at ``at`` made what the account has here; whether it was written. An answer only changes what
        a note began, and neither one older than what was told since."""
        name = source(identity)

        def still(s: Any) -> bool:
            row = s.scalar(select(Identity).where(Identity.id == identity.id).with_for_update())
            if row is None or row.user_id != user_id or row.iss != site.slug or (row.role_at is not None and row.role_at > at):
                return False
            if not note and s.scalar(select(Grant.id).where(Grant.user_id == user_id, Grant.source == name).limit(1)) is None:
                return False
            row.role_at, row.silent_since = at, None
            return True

        taken = self.taken().get(site.slug)
        held = taken.of(word) if taken else set()
        until = at + timedelta(minutes=self._set("role_hold_minutes"))
        done = entrust_from(self._nest, self._db, user_id, name, held, until, name=site.title, still=still, opened=opened)
        if done:
            log.info("the role of account %s on the word of %s: %s", user_id, site.slug, "changed" if held else "gone")
        return done is not None

    def noted(self, iss: str, sub: str, user_id: int, word: str, at: Any, token: str) -> bool:
        """A member came in by a note that told ``word`` ("": none was told, which says nothing: a session there may be
        too weak to tell it). ``token``: this browser's session, which may set the account's first way into the
        panel, unless somebody here entrusted it with something too: that is theirs to open. False when the role was
        not taken because the panel is not open here (see above): they are to open it and come in again."""
        site = self._issuers().get(iss)
        taken = self.taken().get(iss)
        if not word or site is None or taken is None or not taken.of(word):
            return True
        with self._db.session() as s:
            identity = s.scalar(select(Identity).where(Identity.iss == iss, Identity.sub == sub, Identity.user_id == user_id))
            if identity is not None:
                s.expunge(identity)
        if identity is None:
            return True
        name, opened = source(identity), opened_here(self._nest, self._db, token)
        if not opened and waits_for_panel(self._db, user_id, name):
            return False
        if not self._tell(identity, user_id, site, word, at, note=True, opened=opened):
            return True
        hours = self._set("role_enrol_hours")
        if hours > 0 and any(t.source == name for t in told_by(self._db, user_id)) and not held_by(self._db, user_id, by_hand=True):
            let_enrol(self._db, token, days=hours / 24)
        return True

    def shown_by(self, iss: str, sub: str, user_id: int, word: str) -> bool:
        """Whether whoever came by this member's note may act for the account with its roles from other sites: it has none,
        or all are this member's and the note told one (a session there that is too weak tells none)."""
        told = {t.source for t in told_by(self._db, user_id)}
        if not told:
            return True
        with self._db.session() as s:
            identity = s.scalar(select(Identity).where(Identity.iss == iss, Identity.sub == sub, Identity.user_id == user_id))
            taken = self.taken().get(iss)
            return identity is not None and told == {source(identity)} and taken is not None and bool(taken.of(word))

    def ask(self, identity: Identity, site: sites.Site) -> str | None:
        """What ``site`` answers now of its member: a word, "" for none; None when it does not answer, or with
        anything else than a word."""
        from nest_releases import net  # noqa: PLC0415

        parts = urlsplit(site.address)
        path = parts.path.removesuffix("/ask") + "/role"
        headers = {"User-Agent": "nest-vouch", notes.MEMBER: identity.sub,
                   notes.HEADER: notes.call(site.key, by=str(self._host.settings.get("slug")), to=site.slug, path=path, about=identity.sub)}
        try:
            body = net.get(site.origin + path, most=LONGEST, seconds=float(self._set("role_answer_seconds")),
                           private=bool(self._host.settings.get("private_networks")), accept="text/plain", also=headers).body
        except net.Refused as e:
            log.warning("%s did not say what role its member has: %s", site.slug, _silence(e))
            return None
        word = body.decode("ascii", "replace").strip()
        if word == NONE:
            return ""
        if notes.is_role(word):
            return word
        log.warning("%s did not say what role its member has: not a word", site.slug)
        return None

    def _asked(self, identity: Identity, user_id: int, site: sites.Site) -> bool:
        """Asked, and what it says made so; whether it answered."""
        at = utcnow()
        self._tried[identity.id] = time.monotonic()
        word = self.ask(identity, site)
        if word is None:
            with self._db.session() as s, s.begin():
                s.execute(update(Identity).where(Identity.id == identity.id, Identity.silent_since.is_(None)).values(silent_since=at))
            return False
        self._tell(identity, user_id, site, word, at, note=False)
        return True

    def _told(self, user_ids: set[int] | None = None) -> list[tuple[int, str, Identity | None]]:
        """Every role told: whose, by whom, and the member it is of (None: no longer tied to that account)."""
        held = [(uid, name) for name, uids in told_accounts(self._db).items() for uid in uids if user_ids is None or uid in user_ids]
        with self._db.session() as s:
            numbers = [int(n) for _uid, name in held if (n := name.rpartition(":")[2]).isdecimal()]
            rows = {source(i): i for i in s.scalars(select(Identity).where(Identity.id.in_(numbers)))} if numbers else {}
            s.expunge_all()
        return [(uid, name, i if (i := rows.get(name)) is not None and i.user_id == uid else None) for uid, name in held]

    def _gone(self, user_id: int, name: str, title: str) -> None:
        entrust_from(self._nest, self._db, user_id, name, set(), name=title, left=True)

    def opened(self, ask: dict[str, Any]) -> None:
        """auth.roles_asked: somebody with such a role opens the panel, or reads its page (not ``now``)."""
        found, taken = self._issuers(), self.taken()
        silent: set[str] = set()
        for user_id, _name, identity in self._told({int(ask["user"])}):
            site = found.get(identity.iss) if identity is not None else None
            if site is None or not site.usable or site.slug not in taken or site.slug in silent:
                continue
            if not ask.get("now") and time.monotonic() - self._tried.get(identity.id, -MOMENT) < MOMENT:
                continue
            if not self._asked(identity, user_id, site):
                silent.add(site.slug)  # (its other member's question would wait as long)

    def unlinked(self, user_id: int, identity: Identity) -> None:
        site = self._issuers().get(identity.iss)
        self._gone(user_id, source(identity), site.title if site else identity.iss)

    def round(self) -> None:
        """One look at every role told: those whose time came are asked about, those no longer tied to anything go."""
        if not panel_asks(self._nest):
            return
        found, taken, now = self._issuers(), self.taken(), utcnow()
        told, tick = self._told(), time.monotonic()
        busy = panel_opened(self._nest, self._db, {uid for uid, _n, _i in told}) if told else set()
        soon, late = (timedelta(minutes=self._set(n)) for n in ("role_ask_minutes", "role_idle_minutes"))
        for user_id, name, identity in told:
            slug = name.rpartition(":")[0]
            site = found.get(slug)
            if identity is None or slug not in taken:
                self._gone(user_id, name, site.title if site else slug)
                continue
            self._resting(user_id, name)
            if site is None or not site.usable or self._waits.get(slug, 0.0) > tick:
                continue
            due = identity.role_at is None or now - identity.role_at >= (soon if user_id in busy else late)
            if due and not self._asked(identity, user_id, site):
                self._waits[slug] = tick + AGAIN  # the others of that site wait with it

    def _resting(self, user_id: int, name: str) -> None:
        """Told once that a role began to rest: the pages it opened are looked at again."""
        rests = next((t.rests for t in told_by(self._db, user_id) if t.source == name), False)
        key = (user_id, name)
        if rests and key not in self._rested:
            self._nest.gather("place.changed", user_id)
        (self._rested.add if rests else self._rested.discard)(key)

    def state(self, user_id: Any = None) -> list[dict[str, Any]]:
        """vouch.roles: who has a role by another site's word (or the one account asked about), for a page that
        lists them: {"user", "site", "title", "roles", "since", "asked_at", "silent_since", "rests"}."""
        found, out = self._issuers(), []
        for uid, name, identity in self._told(None if user_id is None else {int(user_id)}):
            for t in told_by(self._db, uid):
                if t.source != name:
                    continue
                slug = name.rpartition(":")[0]
                site = found.get(slug)
                silent = identity.silent_since if identity is not None else None
                out.append({"user": uid, "site": slug, "title": site.title if site else t.name, "roles": sorted(t.held), "since": t.since,
                            "asked_at": identity.role_at if identity is not None else None, "silent_since": silent,
                            "rests": t.rests and silent is not None, "until": t.until})
        return out
