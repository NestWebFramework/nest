"""Roles another site told of: a helper there is a helper here, in one part of this site, for as long as they are one
there.

A module that knows the other site (vouch, by its notes and its signed questions) says ``entrust_from``: what that
site's word makes of an account now, all of it. Such a role is kept apart from one given by hand (``Grant.source``), so
each is taken away without touching the other. It is never the administrator's, never one everywhere, and gives rights
only where the panel asks a step of its own (``panel_step``): coming in from another site opens nothing by itself.

It holds until a time (``Grant.until``), and is told again before it. Past that it rests: it gives nothing, and wakes
when it is told again (``CurrentUser.resting``). What the other site no longer says is taken away at once, with the
panel shut in every process and the ways into it ended, as ``permissions.entrust`` does.

An account has ways into the panel for what it was trusted with already. So a site's first word about an account that
has anything else (a role, an email to sign in with, another site's word) is taken only in a browser with the panel
open on it (``opened``): there it is one person. Otherwise whoever tied somebody else's member to an account of
their own would open that member's role with their own password (``waits_for_panel``).

The module answers ``auth.roles_asked`` ({"user", "now"}): asked as somebody with such a role opens the panel, it asks
the other site there and then, and says ``entrust_from`` with the answer.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, update

from nest_auth import permissions, sessions
from nest_auth.audit import keep
from nest_auth.models import Grant, PasswordLink, Session, User, utcnow

log = logging.getLogger("nest.auth")

GIVEN, CHANGED, ENDED, LEFT = "auth.role_given", "auth.role_changed", "auth.role_ended", "auth.role_left"


@dataclass(frozen=True)
class Told:
    """What one site told of an account: {(role, scope)}, until when it holds, and whether it does now."""

    source: str
    name: str
    held: frozenset[tuple[str, str]]
    until: datetime | None
    since: datetime

    @property
    def rests(self) -> bool:
        return self.until is None or self.until <= utcnow()


def told_by(db: Any, user_id: int) -> list[Told]:
    """What other sites told of an account, by site."""
    by: dict[str, list[Grant]] = {}
    with db.session() as s:
        for g in s.scalars(select(Grant).where(Grant.user_id == user_id, Grant.source != "").order_by(Grant.source, Grant.id)):
            by.setdefault(g.source, []).append(g)
        return [Told(source, rows[0].source_name or source, frozenset((g.role, g.scope) for g in rows),
                     min((g.until for g in rows if g.until is not None), default=None), min(g.created_at for g in rows))
                for source, rows in by.items()]


def told_accounts(db: Any) -> dict[str, set[int]]:
    """The accounts with a role another site told of, by site."""
    out: dict[str, set[int]] = {}
    with db.session() as s:
        for source, user_id in s.execute(select(Grant.source, Grant.user_id).where(Grant.source != "").distinct()):
            out.setdefault(source, set()).add(user_id)
    return out


def _part(held: Any) -> str:
    """The part of the site an entry of the log belongs to, when it is one alone."""
    scopes = {scope for _role, scope in held}
    return scopes.pop() if len(scopes) == 1 else ""


def nothing_held(s: Any, user_id: int) -> bool:
    """Whether an account is left with no role at all, everywhere or in a scope, by hand or told."""
    return not s.scalar(select(User.roles).where(User.id == user_id)) and not s.scalar(
        select(func.count(Grant.id)).where(Grant.user_id == user_id))


def _has_else(s: Any, user: User, source: str) -> bool:
    """Whether an account has a way in or a role that did not come with ``source``'s word."""
    return bool(user.email or user.roles) or bool(
        s.scalar(select(func.count(Grant.id)).where(Grant.user_id == user.id, Grant.source != source)))


def waits_for_panel(db: Any, user_id: int, source: str) -> bool:
    """Whether a first word of ``source`` about this account is taken only where the panel is open on it. Never so of
    an administrator or a staff account, who get no role from another site at all."""
    with db.session() as s:
        user = s.get(User, user_id)
        if user is None or user.staff or "admin" in (user.roles or "").split(","):
            return False
        known = s.scalar(select(func.count(Grant.id)).where(Grant.user_id == user_id, Grant.source == source))
        return not known and _has_else(s, user, source)


def drop_told(s: Any, user_id: int, source: str = "") -> int:
    """In the transaction ``s``: what other sites (``source``: that one) told of an account goes, and the log says so;
    how many roles there were. The caller looks at the rest (``permissions.look_again``)."""
    mine = [Grant.user_id == user_id, Grant.source != "" if not source else Grant.source == source]
    rows = list(s.scalars(select(Grant).where(*mine)))
    by: dict[str, tuple[str, set[tuple[str, str]]]] = {}
    for g in rows:
        by.setdefault(g.source, (g.source_name or g.source, set()))[1].add((g.role, g.scope))
    for name, held in by.values():
        keep(s, name, LEFT, f"account:{user_id}", before=permissions.told(held), scope=_part(held))
    if rows:
        s.execute(delete(Grant).where(*mine).execution_options(synchronize_session=False))
        s.execute(update(Session).where(Session.user_id == user_id).values(opened_at=None, enrol_until=None))
    return len(rows)


def entrust_from(
    nest: Any, db: Any, user_id: int, source: str, held: Any, until: datetime | None = None, *, name: str = "",
    still: Callable[[Any], bool] = lambda _s: True, left: bool = False, opened: bool = False,
) -> bool | None:
    """What ``source`` (a site, as the module that knows it calls it; ``name``: as people do) tells of an account
    becomes ``held`` ({(role, scope)}), all of it, and holds until ``until``. Whether anything changed; None when it
    was not written: the account is gone or suspended, ``still`` (given the transaction) no longer holds, or it is that
    site's first word of an account that has something else, and the browser it came by has not the panel open
    (``opened``).

    An administrator or a staff account gets none. ``left``: it is not that site that took it away, but that the two
    are no longer tied (the log says it so). Told again as it was, only the time moves and the panel stays open."""
    held = {(str(r).strip(), str(sc).strip()) for r, sc in held}
    if not source or any(not sessions.ROLE.match(r) or r == "admin" or ":" not in sc for r, sc in held):
        raise ValueError("a role another site tells of is held in a part of this one, and is never the administrator")
    if held and until is None:
        raise ValueError("a role another site tells of holds until a time")
    now = utcnow()
    with db.session() as s, s.begin():
        if not sessions.hold_account(s, user_id, first=True) or not still(s):
            return None
        user = s.get(User, user_id)
        if user.staff or "admin" in (user.roles or "").split(","):
            held = set()
        rows = {(g.role, g.scope): g for g in s.scalars(select(Grant).where(Grant.user_id == user_id, Grant.source == source))}
        if held and not rows and not opened and _has_else(s, user, source):
            return None
        was, first = set(rows), nothing_held(s, user_id)
        woken = any(g.until is None or g.until <= now for g in rows.values())
        for key, row in rows.items():
            if key in held:
                row.until, row.source_name = until, name[:120]
            else:
                s.delete(row)
        s.add_all(Grant(user_id=user_id, role=r, scope=sc, created_at=now, source=source, source_name=name[:120], until=until)
                  for r, sc in held if (r, sc) not in rows)
        changed = was != held
        ends = False
        if changed:
            s.flush()
            # (what is left of an account's ways into a panel it had no part in before is not its helper's)
            ends = first or nothing_held(s, user_id)
            s.execute(update(Session).where(Session.user_id == user_id).values(opened_at=None, enrol_until=None))
            s.execute(delete(PasswordLink).where(PasswordLink.user_id == user_id))
            if first and held:
                user.ways_from = now
            if ends and user.email is None:
                user.password_hash = None
            act = LEFT if left else GIVEN if not was else CHANGED if held else ENDED
            keep(s, name or source, act, f"account:{user_id}", before=permissions.told(was), after=permissions.told(held), scope=_part(was | held))
    if changed or woken:
        permissions.look_again(nest, user_id, ends=ends)
    return changed


def ask_again(nest: Any, db: Any, user_id: int, *, now: bool = False) -> None:
    """The sites that told something of this account asked what they say of it at this moment (``now``: whatever
    they said a moment ago). One that does not answer changes nothing: the role holds until its time."""
    with db.session() as s:
        any_ = s.scalar(select(func.count(Grant.id)).where(Grant.user_id == user_id, Grant.source != ""))
    if any_:
        nest.gather("auth.roles_asked", {"user": user_id, "now": now})
