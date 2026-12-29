"""Accounts and server-side sessions, on whatever database the application bound.

The browser holds a random token; the database holds only its SHA-256, so a
leaked database does not hand out sessions. A session slides forward while it
is used (its cookie with it: nest_auth.web) and ends at logout, on expiry, or when the account is disabled.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import time
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any

from sqlalchemy import delete, func, select, update

from nest_auth.models import Grant, HeldName, PasswordLink, RolePermission, Session, User, utcnow
from nest_auth.passwords import (
    MAX_PASSWORD,
    dummy_hash,
    hash_password,
    needs_rehash,
    verify_password,
    weak,
)

log = logging.getLogger("nest.auth")

WRONG_CURRENT = "The current password is not right."
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
SLIDE_AFTER = timedelta(hours=1)


class AccountError(ValueError):
    """A refusal a person can act on; its message is translated where it is shown."""

    def __init__(self, message: str, **params: object):
        self.message = message
        self.params = params
        super().__init__(message.format(**params) if params else message)


@dataclass(frozen=True)
class CurrentUser:
    """Who is signed in: a plain value, detached from any database session."""

    id: int
    email: str
    name: str
    roles: frozenset[str]
    # the permissions its roles hold, worked out per request from the matrix (nest_auth.permissions)
    perms: frozenset[str] = frozenset()
    # roles held in a scope only ("game:voievodate", "world:alfa") and the permissions they give there
    scoped: tuple[tuple[str, frozenset[str]], ...] = ()
    scoped_perms: tuple[tuple[str, frozenset[str]], ...] = ()
    # the roles that give any right on this site (nest_auth.permissions; None: not known, all count)
    giving: frozenset[str] | None = None
    via: str = ""  # how its session was opened: "key", by the account's key alone
    staff: bool = False  # an account for the site's work alone (User.staff)
    opened: datetime | None = None  # when its session took the panel's own step (nest_auth.step)
    # roles another site told of and has not told again in time (nest_auth.sourced): they give nothing, and are still
    # told (``entrusted``), so that whoever holds them reads why
    resting: tuple[tuple[str, frozenset[str]], ...] = ()
    # the panel asks that step and this session has not taken it: its roles are still told (``roles``, ``scoped``,
    # ``entrusted``), and none of them gives a right
    asleep: bool = False
    # asleep: what it would be once the step is taken. To tell so, never to let: ``sleeps`` alone reads it
    awake: CurrentUser | None = field(default=None, repr=False, compare=False)

    @property
    def label(self) -> str:
        return self.name or self.email

    def covers(self, roles: Any, scope: str = "") -> bool:
        """Whether it holds every one of ``roles`` (an account's): none acts on an account
        holding a role it does not hold itself (kick, suspend, orders); the administrators may.
        A role that gives no right (a closed test's: nobody else holds it) does not count. ``scope``: the
        roles it holds in that part of the site count too."""
        if self.asleep:
            return False
        if "admin" in self.roles:
            return True
        if self.giving is not None:
            roles = [r for r in roles if r == "admin" or r in self.giving]
        roles = set(roles)
        if "admin" in roles:
            return False
        held = self.roles_in(scope) if scope else set(self.roles)
        return roles <= held.union(*(IMPLIES.get(r, set()) for r in held))

    @property
    def entrusted(self) -> bool:
        """Whether one of its roles, everywhere or in a scope, gives any right (or it is staff)."""
        if self.staff:
            return True
        held = set(self.roles).union(*(roles for _sc, roles in (*self.scoped, *self.resting)))
        return bool(held if self.giving is None else held & (self.giving | {"admin"}))

    @property
    def rests(self) -> bool:
        """Whether the only roles it has are ``resting`` ones: there is nothing to open the panel for now."""
        return bool(self.resting) and not replace(self, resting=()).entrusted

    def can(self, *permissions: str) -> bool:
        """Whether it holds one of ``permissions`` (the administrators hold every one)."""
        return not self.asleep and ("admin" in self.roles or any(p in self.perms for p in permissions))

    def can_in(self, scopes: Any, *permissions: str) -> bool:
        """Whether it holds one of ``permissions`` everywhere, or in one of ``scopes`` (a world's:
        ("world:alfa", "game:voievodate"))."""
        if self.can(*permissions):
            return True
        if self.asleep:
            return False
        wanted = {scopes} if isinstance(scopes, str) else set(scopes or ())
        return any(sc in wanted and any(p in held for p in permissions) for sc, held in self.scoped_perms)

    def can_anywhere(self, *permissions: str) -> bool:
        """Whether it holds one of ``permissions`` everywhere or in any scope (who may enter a list
        it then sees only its part of)."""
        if self.asleep:
            return False
        return self.can(*permissions) or any(any(p in held for p in permissions) for _sc, held in self.scoped_perms)

    def sleeps(self, *permissions: str, scopes: Any = None) -> bool:
        """Whether one of ``permissions`` is only waiting for the panel's own step on this device (in ``scopes``; None:
        everywhere or in any part). It lets nobody do anything: a page says by it why its buttons are not there, and a
        refusal leads to the step."""
        if not self.asleep or self.awake is None:
            return False
        return self.awake.can_anywhere(*permissions) if scopes is None else self.awake.can_in(scopes, *permissions)

    def scopes_with(self, permission: str) -> set[str]:
        """The scopes where it holds ``permission`` (none when it holds it everywhere: ask ``can``)."""
        return set() if self.asleep else {sc for sc, held in self.scoped_perms if permission in held}

    def roles_in(self, scopes: Any) -> set[str]:
        """Its roles everywhere and in ``scopes``."""
        if self.asleep:
            return set()
        wanted = {scopes} if isinstance(scopes, str) else set(scopes or ())
        out = set(self.roles)
        for sc, roles in self.scoped:
            if sc in wanted:
                out |= roles
        return out

    def has(self, *roles: str) -> bool:
        if self.asleep:
            return False
        if "admin" in self.roles:
            return True
        held = set(self.roles)
        for r in self.roles:  # a role that includes others (auth's ``implies``)
            held |= IMPLIES.get(r, set())
        return any(r in held for r in roles)


# a role and those it includes (auth's ``implies`` setting): "keeper: gamemaster moderator"
IMPLIES: dict[str, set[str]] = {}


def parse_implies(text: str) -> dict[str, set[str]]:
    """``"keeper: gamemaster moderator editor; chief: moderator"`` → {role: {roles}}."""
    out: dict[str, set[str]] = {}
    for part in (text or "").split(";"):
        head, _, rest = part.partition(":")
        head = head.strip()
        if head:
            out[head] = {r for r in rest.replace(",", " ").split() if r and r != head}
    return out


def _current(user: User) -> CurrentUser:
    roles = frozenset(r for r in (user.roles or "").split(",") if r)
    return CurrentUser(id=user.id, email=user.email or "", name=user.name or "", roles=roles, staff=bool(user.staff))


def normalize_email(email: str) -> str:
    return email.strip().lower()


def token_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def count_users(db: Any) -> int:
    with db.session() as s:
        return s.scalar(select(func.count()).select_from(User)) or 0


def create_user(
    db: Any,
    email: str,
    password: str,
    *,
    name: str = "",
    roles: tuple[str, ...] = (),
    min_length: int = 10,
) -> CurrentUser:
    email = normalize_email(email)
    if not _EMAIL.match(email) or len(email) > 254:
        raise AccountError("That does not look like an email address.")
    _refuse_password(password, email, min_length)
    with db.session() as s, s.begin():
        if s.scalar(select(User.id).where(User.email == email)) is not None:
            raise AccountError("An account with this email already exists.")
        user = User(
            email=email,
            name=name.strip()[:120],
            password_hash=hash_password(password),
            roles=",".join(sorted(set(roles))),
            active=True,
            created_at=utcnow(),
        )
        s.add(user)
        s.flush()
        return _current(user)


def create_keyless(db: Any, name: str = "") -> CurrentUser:
    """An account with no email and no password: kept by its devices' sessions and its
    passkeys (the keys module). It cannot sign in with the email form."""
    with db.session() as s, s.begin():
        user = User(
            email=None,
            name=name.strip()[:120],
            password_hash=None,
            roles="",
            active=True,
            created_at=utcnow(),
        )
        s.add(user)
        s.flush()
        return _current(user)


def authenticate(db: Any, email: str, password: str) -> CurrentUser | None:
    """The account, if the password is right and the account active; None otherwise."""
    email = normalize_email(email)
    with db.session() as s, s.begin():
        user = s.scalar(select(User).where(User.email == email))
        stored = user.password_hash if user and user.password_hash else dummy_hash()
        ok = verify_password(password, stored) and bool(user and user.password_hash)
        if not (ok and user and user.active):
            return None
        user.last_login_at = utcnow()
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
            _forget()  # who it is changed: asked again of the database
        return _current(user)


def open_session(
    db: Any, user: CurrentUser, *, days: int, user_agent: str = "", slide_days: int | None = None, via: str = "",
    opened: bool = False,
) -> str:
    """A new session for the account; the browser's token (the database keeps its SHA-256).
    ``slide_days``: the session slides by these days, not the site's (a device's: a year).
    ``via``: "key" when the account's key alone opened it. ``opened``: what was shown (a password, a passkey)
    is also the step the panel asks (nest_auth.step). A staff account's lasts by STAFF, however
    it was opened."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    with db.session() as s, s.begin():
        s.execute(delete(Session).where(Session.user_id == user.id, Session.expires_at < now))
        account = s.get(User, user.id)
        if account is not None:
            account.last_login_at = now  # (by whatever way in)
            if opened and (account.roles or account.staff):
                account.panel_at = now
            if account.staff:
                days, slide_days = min(days, STAFF["days"]), None
        s.add(
            Session(
                id=token_id(token),
                user_id=user.id,
                created_at=now,
                expires_at=now + timedelta(days=days),
                last_seen_at=now,
                user_agent=user_agent[:200],
                slide_days=slide_days,
                via=via,
                opened_at=now if opened else None,
            )
        )
    return token


# a staff account's session: it ends unused after ``days``, and ``most`` days after it was opened
# however much it is used (auth's staff_session_days, staff_session_most_days)
STAFF: dict[str, int] = {"days": 3, "most": 14}


def session_span(user: CurrentUser, days: int) -> int:
    """How many days a session of this account lasts unused, where another's would last ``days``."""
    return min(days, STAFF["days"], STAFF["most"]) if user.staff else days


# who a session is, remembered a little while in each process: every request asks it (a game's
# player asks every few seconds), and each answer from the database waited its turn there (SQLite
# lets one thread in at a time): ~60% of a game engine's time under 250 players (2026-12-04).
# Signing out forgets it at once in the process that did it; in others within CACHE_SECONDS. A staff
# account is never remembered, nor asked for of what is (``fresh``) one with a role that gives rights:
# suspended, they are out at once in every process.
CACHE_SECONDS = 30.0
_known: dict[str, tuple[CurrentUser, float, datetime]] = {}  # session id: who, until (monotonic), expires


def _forget(sid: str | None = None) -> None:
    if sid is None:
        _known.clear()
    else:
        _known.pop(sid, None)


def known(token: str) -> CurrentUser | None:
    """Who a session is, if remembered and still fresh: no database, no thread."""
    if not token or len(token) > 128:
        return None
    hit = _known.get(token_id(token))
    if hit is not None and hit[1] > time.monotonic() and hit[2] > utcnow():
        return hit[0]
    return None


def to_vouch(user: CurrentUser | None, renew: int = 0) -> str:
    """A user written for an engine's request (the worker's word, sent with its token), and
    the days its cookie is to be given anew for, when this request slid its session."""
    if user is None:
        return ""
    import json  # noqa: PLC0415

    said = {"id": user.id, "email": user.email, "name": user.name, "roles": sorted(user.roles)}
    if user.via:
        said["via"] = user.via
    if user.staff:
        said["staff"] = True
    if user.opened is not None:
        said["opened"] = user.opened.isoformat()
    return json.dumps({**said, "renew": renew} if renew else said)


def from_vouch(text: str) -> tuple[CurrentUser | None, int]:
    """What ``to_vouch`` wrote: the user, and the days its cookie is to be given anew for (0: not)."""
    if not text:
        return None, 0
    import json  # noqa: PLC0415

    try:
        d = json.loads(text)
        user = CurrentUser(id=int(d["id"]), email=str(d.get("email") or ""), name=str(d.get("name") or ""),
                           roles=frozenset(str(r) for r in d.get("roles") or ()), via=str(d.get("via") or ""),
                           staff=bool(d.get("staff")),
                           opened=datetime.fromisoformat(d["opened"]) if d.get("opened") else None)
        return user, int(d.get("renew") or 0)
    except (ValueError, KeyError, TypeError):
        return None, 0


def user_for(db: Any, token: str, *, days: int) -> CurrentUser | None:
    """Who a session is, remembered or asked of the database."""
    return user_and_slide(db, token, days=days)[0]


def user_and_slide(db: Any, token: str, *, days: int, fresh: bool = False) -> tuple[CurrentUser | None, int]:
    """Who a session is and, if this very question slid it forward, the days it slid by (else
    0): its cookie is then given anew for as long, or the browser would drop it while the
    session still lives. At most once in SLIDE_AFTER a session, never for a remembered answer.
    ``fresh``: the database is asked, whatever is remembered."""
    if not token or len(token) > 128:
        return None, 0
    sid = token_id(token)
    hit = _known.get(sid)
    if not fresh and hit is not None and hit[1] > time.monotonic() and hit[2] > utcnow():
        return hit[0], 0
    found = _user_for(db, token, days=days)
    if found is None:
        _known.pop(sid, None)
        return None, 0
    if len(_known) > 20000:  # a bound: the oldest half forgotten
        for k in list(_known)[: len(_known) // 2]:
            _known.pop(k, None)
    user, until, expires, slid = found
    if user.staff:
        _known.pop(sid, None)
    else:
        _known[sid] = (user, until, expires)
    return user, slid


def _user_for(db: Any, token: str, *, days: int) -> tuple[CurrentUser, float, datetime, int] | None:
    now, slid = utcnow(), 0
    with db.session() as s, s.begin():
        session = s.get(Session, token_id(token))
        if session is None:
            return None
        if session.expires_at <= now:
            s.delete(session)
            return None
        user = s.get(User, session.user_id)
        if user is None or not user.active:
            s.delete(session)
            return None
        end = None
        if user.staff:  # by the limits as they are now, also a session opened before they or the mark were
            days, end = STAFF["days"], session.created_at + timedelta(days=STAFF["most"])
            if min(end, session.last_seen_at + timedelta(days=days)) <= now:
                s.delete(session)
                return None
        if now - session.last_seen_at > SLIDE_AFTER:
            session.last_seen_at = now
            slid = days if user.staff else session.slide_days or days
            session.expires_at = now + timedelta(days=slid)
            if end is not None:
                session.expires_at = min(session.expires_at, end)
        who = replace(_current(user), via=session.via or "", opened=session.opened_at)
        return who, time.monotonic() + CACHE_SECONDS, session.expires_at, slid


def session_user(db: Any, session_id: str) -> CurrentUser | None:
    """Who a session is, by its id (the token's SHA-256), asked of the database; it does not slide. None once
    it ended or its account may not come in."""
    with db.session() as s:
        session = s.get(Session, session_id)
        user = s.get(User, session.user_id) if session is not None and session.expires_at > utcnow() else None
        if session is None or user is None or not user.active:
            return None
        return replace(_current(user), via=session.via or "", opened=session.opened_at)


def close_session(db: Any, token: str) -> None:
    _forget(token_id(token))
    with db.session() as s, s.begin():
        s.execute(delete(Session).where(Session.id == token_id(token)))


def close_all_sessions(db: Any, user_id: int) -> None:
    _forget()  # (by account: all forgotten, asked again of the database)
    with db.session() as s, s.begin():
        s.execute(delete(Session).where(Session.user_id == user_id))


def close_other_sessions(db: Any, user_id: int, keep_token: str) -> None:
    """Sign a member out everywhere but here (after a new password, say)."""
    _forget()
    with db.session() as s, s.begin():
        s.execute(
            delete(Session).where(Session.user_id == user_id, Session.id != token_id(keep_token))
        )


@dataclass(frozen=True)
class SessionInfo:
    """A signed-in browser of an account, as its owner sees it (its id: a SHA-256)."""

    id: str
    user_agent: str
    created_at: datetime
    last_seen_at: datetime


def sessions_of(db: Any, user_id: int) -> list[SessionInfo]:
    """An account's live sessions, the last used first."""
    now = utcnow()
    with db.session() as s:
        rows = s.scalars(
            select(Session)
            .where(Session.user_id == user_id, Session.expires_at > now)
            .order_by(Session.last_seen_at.desc())
        ).all()
        return [SessionInfo(r.id, r.user_agent, r.created_at, r.last_seen_at) for r in rows]


def ended_among(db: Any, ids: Iterable[str]) -> set[str]:
    """Of these sessions (by id), those that are no more: signed out, expired, their account barred or gone. Forgotten
    here too, so that this process does not go on by what it remembers of them."""
    asked = list(ids)
    live: set[str] = set()
    now = utcnow()
    with db.session() as s:
        for k in range(0, len(asked), 500):
            live |= set(s.scalars(select(Session.id).join(User, User.id == Session.user_id).where(
                Session.id.in_(asked[k : k + 500]), Session.expires_at > now, User.active)))
    ended = set(asked) - live
    for sid in ended:
        _forget(sid)
    return ended


def close_session_id(db: Any, user_id: int, session_id: str) -> None:
    """Sign one of an account's browsers out, by its session's id."""
    with db.session() as s, s.begin():
        s.execute(delete(Session).where(Session.user_id == user_id, Session.id == session_id))


def hold_account(s: Any, user_id: int, *, first: bool = False) -> bool:
    """Whether the account is active, and it stays so to the end of the transaction ``s`` (the caller's own). ``first``: this is the
    transaction's first step, and two for one account go one after another on SQLite too, which locks nothing by reading."""
    if first:
        s.execute(update(User).where(User.id == user_id).values(active=User.active).execution_options(synchronize_session=False))
    return bool(s.scalar(select(User.active).where(User.id == user_id).with_for_update()))


def never_used(s: Any, user_id: int) -> bool:
    """An active account nobody ever came in to, nor gave anything to: no name, email, password or role. It is
    held so to the end of the transaction ``s`` (the caller's own)."""
    u = s.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
    return (u is not None and u.active and u.last_login_at is None
            and not (u.name or u.email or u.password_hash or u.roles or u.staff))


def keyless_accounts(db: Any) -> list[tuple[int, datetime, datetime | None]]:
    """The accounts with no email: (id, made, last seen by any of their sessions)."""
    with db.session() as s:
        last = dict(
            s.execute(
                select(Session.user_id, func.max(Session.last_seen_at)).group_by(Session.user_id)
            ).all()
        )
        rows = s.execute(select(User.id, User.created_at).where(User.email.is_(None))).all()
    return [(uid, made, last.get(uid)) for uid, made in rows]


def remove_account(db: Any, user_id: int) -> None:
    """An account and its sessions, gone (the modules holding its data are told first by
    whoever removes it: account.forget). The audit log keeps its number and loses its words."""
    from nest_auth.audit import account_gone  # noqa: PLC0415
    from nest_auth.sourced import drop_told  # noqa: PLC0415

    _forget()
    with db.session() as s, s.begin():
        drop_told(s, user_id)
        account_gone(s, user_id, s.scalar(select(User.name).where(User.id == user_id)) or "")
        s.execute(delete(Session).where(Session.user_id == user_id))
        s.execute(delete(HeldName).where(HeldName.user_id == user_id))
        for column in (Grant.by, PasswordLink.by, RolePermission.changed_by):  # what it gave others holds, given by nobody
            s.execute(update(column.class_).where(column == user_id).values({column: None}))
        s.execute(delete(User).where(User.id == user_id))


def rename(db: Any, user_id: int, name: str, *, hold_days: int = 0) -> None:
    """A member's own name, as an account shows it (an application may name it otherwise). ``hold_days``: the one before
    is kept from everyone else so long, in the same moment."""
    with db.session() as s, s.begin():
        user = s.get(User, user_id)
        if user is None:
            raise AccountError("That account no longer exists.")
        before, user.name = user.name, name.strip()[:120]
        no_longer_held(s)
        _hold_name(s, user_id, before or "", user.name, hold_days)
        _forget()  # who it is changed: asked again of the database


def no_longer_held(s: Any) -> None:
    """The names held long enough (HeldName) forgotten: at each start, daily, and whenever someone's name changes."""
    s.execute(delete(HeldName).where(HeldName.until <= utcnow()))


def tidy(db: Any) -> int:
    """What this module keeps for a time, past it: the sessions that ended (of those who never came back too), the links for
    a password, the hand-offs' and the failures' marks, the names held. How many sessions."""
    from nest_auth.models import Handoff  # noqa: PLC0415
    from nest_auth.throttle import drop_old  # noqa: PLC0415

    now = utcnow()
    with db.session() as s, s.begin():
        ended = s.execute(delete(Session).where(Session.expires_at <= now)).rowcount
        s.execute(delete(PasswordLink).where(PasswordLink.expires_at <= now))
        s.execute(delete(Handoff).where(Handoff.at < now - timedelta(days=1)))
        drop_old(s)
        no_longer_held(s)
    return ended


def rename_alone(db: Any, user_id: int, name: str, *, nest: Any = None) -> bool:
    """``rename`` where a name is one account's alone: False, and the old name back, when another took
    it in the same moment (each looks again after writing, so one of them sees the other)."""
    with db.session() as s:
        old = s.scalar(select(User.name).where(User.id == user_id)) or ""
    state = (nest.module_state.get("auth") or {}) if nest is not None else {}
    rename(db, user_id, name, hold_days=int(state.get("hold_names_days") or 0))
    if not name_taken(db, name, but=user_id, nest=nest):
        return True
    rename(db, user_id, old)
    return False


HELD_MOST = 5  # the names one member keeps from others by changing theirs; the oldest is let go


def _hold_name(s: Any, user_id: int, old: str, new: str, days: int) -> None:
    """The name given up is nobody else's for ``days``, unless it reads as the new one. One taken back is theirs as before;
    without ``days`` what is held already (an account joined) stays held."""
    if days <= 0:
        return
    mine = []
    for row in s.scalars(select(HeldName).where(HeldName.user_id == user_id).order_by(HeldName.until.desc(), HeldName.id.desc())):
        if _looks(row.name) in (_looks(old), _looks(new)):
            s.delete(row)
        else:
            mine.append(row)
    if old and new and _looks(old) != _looks(new):
        for row in mine[HELD_MOST - 1:]:
            s.delete(row)
        s.add(HeldName(name=old, user_id=user_id, until=utcnow() + timedelta(days=days)))


NAME_MIN, NAME_MAX = 3, 40  # characters of a name others know a member by
# what shows nothing though Unicode does not call it a control or format character: fillers, joiners,
# variation selectors, the empty braille cell, the empty note head
_UNSEEN = frozenset(map(chr, (
    0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x2800, 0x3164, 0xFFA0, 0x1D159,
    *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0),
)))
_COMMA = str.maketrans("ŞşŢţ", "ȘșȚț")  # the cedilla of old keyboards: in Romanian, the comma
_CEDILLA = str.maketrans("ȘșȚț", "ŞşŢţ")
# the alphabets with letters that look alike ("а" of Cyrillic, "ο" of Greek)
_ALIKE = frozenset({"LATIN", "CYRILLIC", "GREEK", "COPTIC", "ARMENIAN", "CHEROKEE", "LISU"})
# the letters of the others that pass for a Latin one, and the Latin oddities: a whole name may be written with them
_PASSES = (
    ("асԁеһіјӏкорԛѕуѵԝхАВСԀЕԌНІЈКМОРԚЅТУѴԜХЗ", "acdehijlkopqsuvwxABCDEGHIJKMOPQSTYVWX3"),
    ("αικνορυχγΑΒΕΖΗΙΚΜΝΟΡΤΥΧϹϲ", "aikvopuxyABEZHIKMNOPTYXCc"),
    ("օսհոցզՏՕ", "ouhngqSO"),
    ("ᎪᏴᏟᎠᎬᏀᎻᎫᏦᏞᎷᏢᎡᏚᎢᏙᎳᏃ", "ABCDEGHJKLMPRSTVWZ"),
    ("ꓐꓒꓓꓔꓖꓗꓙꓚꓜꓝꓟꓠꓡꓢꓣꓦꓧꓪꓫꓬꓮꓰꓲꓳꓴ", "BPDTGKJCZFMNLSRVHWXYAEIOU"),
    ("ıɑɡɩӀ", "iagiI"),
)
_LOOKS = {
    **{ord(a): b for theirs, latin in _PASSES for a, b in zip(theirs, latin, strict=True)},
    **{c: n[-1].lower() for c in (*range(0x0250, 0x02B0), *range(0x1D00, 0x1D30), 0xA730, 0xA731)
       if re.fullmatch(r"LATIN LETTER SMALL CAPITAL [A-Z]", n := unicodedata.name(chr(c), ""))},
}
_LOOKS |= {c: "l" for c, b in _LOOKS.items() if b == "I"} | dict.fromkeys(map(ord, "I1|¦∣│┃❘⎮ǀ׀।"), "l") | {ord("0"): "o"}
# what is written over, under or through a letter ("ǎ", "ã" and "ă" are one to the eye), and the marks that stand for an apostrophe
_OVER = re.compile("[\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f\u02b0-\u02ff]")
_BESIDE = ("CJK", "HIRAGANA", "KATAKANA", "HANGUL", "BOPOMOFO")  # no letter of theirs passes for a Latin one
# what a kept word is also written with, to be read as it and not found
_WRITTEN = str.maketrans("i!34@5$7đłøħ", "lleaasstdloh")


def tidy_name(name: str) -> str:
    """A name as it reads: one space between words, nothing invisible, ș and ț with their comma
    (two names that look the same would differ by them)."""
    name = str(name or "")
    if name.isascii() and name.isprintable():
        return " ".join(name.split())
    name = unicodedata.normalize("NFKC", name)
    seen = "".join(c for c in name if c.isspace() or (c not in _UNSEEN and unicodedata.category(c)[0] != "C"))
    # (again: what stood apart around something invisible is one letter now)
    seen, out, marks = unicodedata.normalize("NFKC", seen).translate(_COMMA), "", 0
    for c in seen:  # two marks over a letter at most: a pile of them covers the lines around
        marks = marks + 1 if unicodedata.category(c) in ("Mn", "Me") else 0
        out += c if marks <= 2 else ""
    return " ".join(out.split())


def _same(name: str) -> str:
    """A name as it is compared with others: tidy, whatever its case."""
    return tidy_name(name).casefold()


@lru_cache(maxsize=4096)
def _bare(c: str) -> str:
    """A Latin letter without the stroke or the hook that is part of it: "ł" → "l", "ƒ" → "f"."""
    found = re.match(r"LATIN (SMALL|CAPITAL) LETTER ([A-Z]) WITH ", unicodedata.name(c, ""))
    return c if found is None else found[2].lower() if found[1] == "SMALL" else found[2]


def _looks(name: str) -> str:
    """A name as the eye takes it, and as it is said: its letters and digits alone ("Ana-Maria", "Ana Maria." and
    "AnaMaria" are one), bare of accents ("Ștefan" and "Stefan"), those that pass for one another ("I" and "l", "о" of
    Cyrillic, "rn" and "m") one. A name of signs alone is as it is."""
    name = tidy_name(name)
    if not name.isascii():
        name = "".join(map(_bare, _OVER.sub("", unicodedata.normalize("NFKD", name))))
    seen = name.translate(_LOOKS).casefold()
    said = "".join(c for c in seen if unicodedata.category(c)[0] in "LNM")
    return said.replace("rn", "m").replace("vv", "w") or seen


def _mixed(name: str) -> bool:
    """Whether a name's letters are of two alphabets that look alike, or a letter or digit of any other stands among
    them ("Moldo٧a"): no one writes so but to pass for another."""
    of = {re.split("[ -]", unicodedata.name(c, ""))[0] for c in name if not c.isascii() and unicodedata.category(c) in ("Lu", "Ll", "Lt", "Lo", "Nd")}
    if any(c.isascii() and c.isalpha() for c in name):
        of.add("LATIN")
    return bool(of & _ALIKE) and len(of.difference(_BESIDE)) > 1


def name_taken(db: Any, name: str, *, but: int | None = None, nest: Any = None) -> bool:
    """Whether someone else (not the account ``but``) already goes by this name, as both read
    (tidy_name), whatever their case, or by one that looks the same: another account, one held for the member who had
    it (HeldName), or with ``nest`` a person the application knows by it (its people.find: a game's character)."""
    wanted, looks = _same(name), _looks(name)
    if not wanted:
        return False
    with db.session() as s:  # (every name read: the database cannot tell how one reads; names change rarely)
        # (the accounts first: a name goes from an account to those held at once, so one of the two still shows it)
        for q in (select(User.id, User.name).where(User.name != ""),
                  select(HeldName.user_id, HeldName.name).where(HeldName.until > utcnow())):  # fmt: skip
            if any(uid != but and (_same(theirs) == wanted or _looks(theirs) == looks) for uid, theirs in s.execute(q)):
                return True
    if nest is None or not nest.answered("people.find"):
        return False
    name = tidy_name(name)
    found = {nest.lookup("people.find", spelt) for spelt in {name, name.translate(_CEDILLA)}}
    return bool(found - {None, but})


def _plain(text: str) -> str:
    """Lower case, without accents: "Moderatór" reads as "moderator"."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def _spelt(text: str) -> str:
    """As a kept word is compared: "PIayhouse", "Adm1n" and "Аdmіn" read as they are meant to."""
    return _plain(tidy_name(text).translate(_LOOKS)).translate(_WRITTEN).replace("rn", "m")


def name_reserved(name: str, reserved: str) -> bool:
    """Whether a word of the name begins with one of ``reserved`` (separated by commas), also when it is
    written with letters that look like its own, or (a word of five letters or more) with gaps between them."""
    kept = tuple(w for w in (_spelt(x) for x in str(reserved or "").split(",")) if w)
    if not kept:
        return False
    words = re.split(r"[\W_]+", _spelt(name))
    return any(w.startswith(kept) for w in words) or "".join(words).startswith(tuple(w for w in kept if len(w) >= 5))


def name_problem(
    db: Any, name: str, *, user: CurrentUser | None = None, unique: bool = True, reserved: str | None = "",
    nest: Any = None,
) -> str:
    """Why this member (``user``; none: a new one) may not take a name others know them by: ""
    (they may), "reserved" (kept for those with a role), and when names are ``unique`` "length"
    (NAME_MIN to NAME_MAX), "address" (an email, a site's), "mixed" (letters of two alphabets) or
    "taken" (another account's; with ``nest``, also one the application knows someone else by). ``reserved``: the words kept (None: this
    site's own setting, asked of ``nest``)."""
    name = tidy_name(name)
    if reserved is None:
        reserved = str(((nest.module_state.get("auth") or {}) if nest is not None else {}).get("reserved_names") or "")
    if not (user is not None and user.roles) and name_reserved(name, reserved):
        return "reserved"
    if not unique:
        return ""
    if len(name) > NAME_MAX or sum(unicodedata.category(c)[0] != "M" for c in name) < NAME_MIN:
        return "length"
    if "@" in name or "://" in name:
        return "address"
    if _mixed(name):
        return "mixed"
    return "taken" if name_taken(db, name, but=user.id if user is not None else None, nest=nest) else ""


def name_for_new(nest: Any, db: Any, name: str) -> str:
    """The name a new account gets when nobody chose it for the account (a game's: its first
    character's): "" where this site's rules (unique_names, reserved_names) refuse it; the
    account then goes by what the application knows it as."""
    state = nest.module_state.get("auth") or {}
    unique, reserved = bool(state.get("unique_names")), str(state.get("reserved_names") or "")
    if not (unique or reserved):
        return name
    name = tidy_name(name)
    return "" if name_problem(db, name, unique=unique, reserved=reserved, nest=nest) else name


def _refuse_password(new: str, email: str, min_length: int) -> None:
    """AccountError when a new password is too short, too long, or easy to guess."""
    if len(new) < min_length:
        raise AccountError("A password has at least {n} characters.", n=min_length)
    if len(new) > MAX_PASSWORD:
        raise AccountError("That password is too long.")
    if why := weak(new, email):
        raise AccountError(why)


def change_password(db: Any, user_id: int, current: str, new: str, *, min_length: int = 10) -> None:
    """A member's new password, given the one they have."""
    if len(new) < min_length:
        raise AccountError("A password has at least {n} characters.", n=min_length)
    if len(new) > MAX_PASSWORD:
        raise AccountError("That password is too long.")
    with db.session() as s, s.begin():
        user = s.get(User, user_id)
        if (
            user is None
            or not user.password_hash
            or not verify_password(current, user.password_hash)
        ):
            raise AccountError(WRONG_CURRENT)
        if why := weak(new, user.email or ""):
            raise AccountError(why)
        user.password_hash = hash_password(new)
        _forget()  # who it is changed: asked again of the database


def reset_password(db: Any, email: str, new: str, *, min_length: int = 10) -> CurrentUser:
    """An account's password set by whoever runs the site (the command line): no current one
    asked, every session of the account ended."""
    if len(new) < min_length:
        raise AccountError("A password has at least {n} characters.", n=min_length)
    if len(new) > MAX_PASSWORD:
        raise AccountError("That password is too long.")
    with db.session() as s, s.begin():
        user = s.scalar(select(User).where(User.email == normalize_email(email)))
        if user is None:
            raise AccountError("No such account.")
        if why := weak(new, user.email or ""):
            raise AccountError(why)
        user.password_hash = hash_password(new)
        _forget()  # who it is changed: asked again of the database
        user_id, found = user.id, _current(user)
    close_all_sessions(db, user_id)
    return found


def users_by_ids(db: Any, ids: list[int]) -> dict[int, CurrentUser]:
    """Members by id, for modules that show who wrote what."""
    if not ids:
        return {}
    with db.session() as s:
        return {u.id: _current(u) for u in s.scalars(select(User).where(User.id.in_(set(ids))))}


def active_user(db: Any, user_id: int) -> CurrentUser | None:
    """A member by id if the account is active (a disabled one acts for nobody: its API
    tokens, say, stop working)."""
    with db.session() as s:
        user = s.get(User, user_id)
        return _current(user) if user is not None and user.active else None


def find_user(db: Any, who: str) -> CurrentUser | None:
    """An active member by email, or by name when only one has it."""
    who = (who or "").strip()
    if not who:
        return None
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == normalize_email(who), User.active))
        if user is None:
            matches = list(
                s.scalars(
                    select(User).where(func.lower(User.name) == who.lower(), User.active).limit(2)
                )
            )
            user = matches[0] if len(matches) == 1 else None
        return _current(user) if user else None


# -- the users page of the admin panel --

ROLE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")


@dataclass
class Account:
    """An account as the admin panel shows it."""

    id: int
    email: str
    name: str
    roles: tuple[str, ...]
    active: bool
    created_at: datetime
    last_login_at: datetime | None
    staff: bool = False
    has_password: bool = False
    last_visit_at: datetime | None = None  # to the hour: one stays signed in for weeks without signing in again


def _account(u: User, seen: datetime | None = None) -> Account:
    return Account(
        u.id,
        u.email,
        u.name,
        tuple(r for r in (u.roles or "").split(",") if r),
        u.active,
        u.created_at,
        u.last_login_at,
        bool(u.staff),
        bool(u.password_hash),
        max((at for at in (seen, u.last_login_at) if at), default=None),
    )


def _seen(s: Any, ids: list[int]) -> dict[int, datetime]:
    """When each of these accounts was last here, by the sessions it still has."""
    rows = select(Session.user_id, func.max(Session.last_seen_at)).where(Session.user_id.in_(ids)).group_by(Session.user_id)
    return dict(s.execute(rows).all()) if ids else {}


def list_accounts(
    db: Any, q: str = "", *, limit: int = 50, offset: int = 0
) -> tuple[list[Account], int]:
    """Accounts, newest first, those whose email or name holds ``q``; and how many there are."""
    with db.session() as s:
        query = select(User)
        if q:
            like = f"%{q.lower()}%"
            query = query.where(
                func.lower(User.email).like(like) | func.lower(User.name).like(like)
            )
        total = s.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = list(s.scalars(query.order_by(User.id.desc()).limit(limit).offset(offset)))
        seen = _seen(s, [u.id for u in rows])
        return [_account(u, seen.get(u.id)) for u in rows], total


def account(db: Any, user_id: int) -> Account | None:
    with db.session() as s:
        u = s.get(User, user_id)
        return _account(u, _seen(s, [u.id]).get(u.id)) if u else None


def newly_trusted(s: Any, user: User, roles: Iterable[str], giving: Iterable[str] | None = None) -> bool:
    """In the transaction ``s``, before an account is given ``roles`` (everywhere or in a scope) beside those it has: whether
    it had none that gives rights until now. Then what was set on it says who plays or writes here, not who is trusted:
    whoever had its key may have set a passkey of their own. So what is there does not open the panel (``User.ways_from``),
    the password kept for the panel alone ends, and what its sessions had open is shut. It signs in as before.
    ``giving``: the roles that give rights (``Matrix.giving``); not said, any role it did not have counts as its first."""
    had, given = {r for r in (user.roles or "").split(",") if r}, set(roles)
    had |= set(s.scalars(select(Grant.role).where(Grant.user_id == user.id)))
    if user.staff or not (given - had if giving is None else given & set(giving) and not had & set(giving)):
        return False
    trust_from_now(s, user)
    return True


def trust_from_now(s: Any, user: User) -> None:
    """What ``newly_trusted`` does, to an account known to be so."""
    user.ways_from = utcnow()
    if user.email is None:
        user.password_hash = None
    s.execute(update(Session).where(Session.user_id == user.id).values(opened_at=None, enrol_until=None))


def ways_from(db: Any, user_id: int) -> datetime | None:
    """Since when what is set on an account counts as a way into the panel (None: whatever it has)."""
    with db.session() as s:
        return s.scalar(select(User.ways_from).where(User.id == user_id))


def update_account(
    db: Any, user_id: int, *, roles: list[str] | None, active: bool, by: int, giving: Iterable[str] | None = None
) -> Account:
    """Change an account's roles (None: as they are at that moment) and whether it is active, never
    locking the panel out. A role given, changed or taken away shuts what its sessions had opened of the
    panel, as ``permissions.entrust`` does; ``giving``: as ``newly_trusted`` takes it.

    Nobody takes away their own admin role or deactivates themselves, and the
    last active administrator stays one. A deactivated account is signed out
    everywhere.
    """
    from nest_auth.sourced import drop_told, nothing_held  # noqa: PLC0415

    kept = roles is None
    roles = sorted({r.strip().lower() for r in roles or () if r.strip()})
    bad = [r for r in roles if not ROLE.match(r)]
    if bad:
        raise AccountError(f"a role is a short word of letters, digits and dashes, not {bad[0]!r}")
    with db.session() as s, s.begin():
        u = s.get(User, user_id)
        if u is None:
            raise AccountError("no such account")
        if kept:
            roles = [r for r in (u.roles or "").split(",") if r]
        was_admin = "admin" in (u.roles or "").split(",") and u.active
        stays_admin = "admin" in roles and active
        if user_id == by and was_admin and not stays_admin:
            raise AccountError(
                "you cannot take away your own administration, or deactivate yourself"
            )
        if was_admin and not stays_admin:
            admins = [
                x
                for x in s.scalars(select(User).where(User.active))
                if "admin" in (x.roles or "").split(",")
            ]
            if len(admins) <= 1:
                raise AccountError("this is the last administrator")
        had = {r for r in (u.roles or "").split(",") if r}
        if set(roles) - had:  # a link made while it could do less opens nothing more
            s.execute(delete(PasswordLink).where(PasswordLink.user_id == user_id))
            newly_trusted(s, u, roles, giving)
        if had - set(roles):  # nor is a way into the panel set later for one taken away
            s.execute(update(Session).where(Session.user_id == user_id).values(enrol_until=None))
        if had != set(roles):
            s.execute(update(Session).where(Session.user_id == user_id).values(opened_at=None))
        u.roles = ",".join(roles)
        _forget()  # who it is changed: asked again of the database
        u.active = bool(active)
        if not active:
            _forget()
            s.execute(delete(Session).where(Session.user_id == user_id))
            s.execute(delete(PasswordLink).where(PasswordLink.user_id == user_id))
            if drop_told(s, user_id) and nothing_held(s, user_id) and u.email is None:
                u.password_hash = None  # (the panel's alone; the role is told anew when it comes in again)
        return _account(u)


# -- people as an application shows them --
#
# Community modules (messages, the forum, comments) show members and find them by name. An
# application may have its own way of naming them: a game knows its players by their
# characters. It answers two lookups, "people.label" (account id -> the name shown) and
# "people.find" (a name -> account id); then the modules use those, and never show or match an
# email. Without answers, members are shown and found by their account. A third, "people.marks",
# puts small marks beside the names (marks_beside); a fourth, "people.icons", an icon (icons_beside).


def known_as(nest: Any, db: Any, ids: list[int]) -> dict[int, CurrentUser]:
    """Members by id, labelled as the application shows them (people.label), else by account."""
    found = users_by_ids(db, ids)
    if not nest.answered("people.label"):
        return found
    out = {}
    for uid, user in found.items():
        label = nest.lookup("people.label", uid)
        out[uid] = replace(user, name=label or "?", email="")  # the email never shows
    return out


MARKS = 6  # beside one name, at most


def marks_beside(nest: Any, ids: Iterable[int]) -> dict[int, list[dict[str, Any]]]:
    """The small marks the application puts beside these members' names: {id: [{text, colour}]},
    those with none left out. It answers people.marks, asked once for all the ids of a page, with
    {id: [{"text": a string, or one for each language, "colour": a name}]}; without an answer (or
    with one that fails) nobody has any."""
    ids = set(ids)
    if not ids:
        return {}
    try:
        said = nest.lookup("people.marks", sorted(ids)) or {}
        return {uid: marks for uid in ids if (marks := [m for x in said.get(uid) or () if (m := _mark(x))][:MARKS])}
    except Exception:  # noqa: BLE001 - the names are shown without them
        log.exception("people.marks failed")
        return {}


def _mark(said: Any) -> dict[str, Any] | None:
    text = said.get("text")
    if isinstance(text, dict):
        text = {str(k): str(v)[:80] for k, v in text.items() if v}
    else:
        text = str(text or "")[:80]
    colour = str(said.get("colour") or "")
    return {"text": text, "colour": colour if re.fullmatch(r"[a-z0-9-]{1,60}", colour) else "slate"} if text else None


def icons_beside(nest: Any, ids: Iterable[int]) -> dict[int, dict[str, str]]:
    """These members' icons, those with none left out. Who has them answers people.icons, asked once for all
    the ids of a page, with {id: {"box": an svg's viewBox, "colour": "#rrggbb", its ground, "path": what is drawn on
    it in white, by a pen one unit wide}}; without an answer (or with one that fails) nobody has any, and a page shows
    what it showed before. Drawn by auth/icon.html; for a page, ask icons_of."""
    ids = set(ids)
    if not ids or not nest.answered("people.icons"):
        return {}
    try:
        said = nest.lookup("people.icons", sorted(ids)) or {}
        return {uid: icon for uid in ids if (icon := _icon(said.get(uid)))}
    except Exception:  # noqa: BLE001 - the names are shown without them
        log.exception("people.icons failed")
        return {}


def icons_of(request: Any, ids: Iterable[int]) -> dict[int, dict[str, str]]:
    """icons_beside for a page: whoever was asked about once (the reader, whose own stands in the menu too) is not
    asked about again in the same request."""
    known = getattr(request.state, "people_icons", None)
    if known is None:
        known = request.state.people_icons = {}
    ids = set(ids)
    if new := ids - set(known):
        known.update(dict.fromkeys(new) | icons_beside(request.app.state.nest, new))
    return {uid: icon for uid in ids if (icon := known[uid])}


_ICON = {"box": r"-?[0-9.]{1,8}( -?[0-9.]{1,8}){3}", "colour": r"#[0-9a-f]{6}", "path": r"[MmHhVvLlZz0-9 .,-]{1,4000}"}


def _icon(said: Any) -> dict[str, str] | None:
    """An answer's icon, if it is one: nothing else reaches a page, or a script."""
    icon = {k: str(said.get(k) or "") for k in _ICON} if isinstance(said, dict) else {}
    return icon if icon and all(re.fullmatch(_ICON[k], v) for k, v in icon.items()) else None


def find_person(nest: Any, db: Any, who: str, *, email: bool = True) -> CurrentUser | None:
    """A member by the name the application knows them by (people.find), else by account; ``email`` False:
    by the name alone, so that no page tells whose an address is."""
    if nest.answered("people.find"):
        uid = nest.lookup("people.find", (who or "").strip())
        return known_as(nest, db, [uid]).get(uid) if uid is not None else None
    return find_user(db, who) if email else find_named(db, who)


def find_named(db: Any, name: str) -> CurrentUser | None:
    """The one active member who goes by this name, as both read (tidy_name), whatever their case."""
    wanted = _same(name)
    if not wanted:
        return None
    with db.session() as s:  # (every name read, as in name_taken)
        rows = s.execute(select(User.id, User.name).where(User.name != "", User.active))
        ids = [uid for uid, theirs in rows if _same(theirs) == wanted]
        return _current(s.get(User, ids[0])) if len(ids) == 1 else None


class HandoffRefused(AccountError):
    """A hand-off naming an account it did not make: refused, never given its roles."""


def handoff_account(
    db: Any, email: str, name: str, roles: set[str], managed: set[str], giving: Iterable[str] | None = None
) -> CurrentUser | None:
    """The account a hand-off signs in (made at the first, with no password, and marked as the
    hand-off's): its roles among ``managed`` (those hand-offs may give) become ``roles``, the
    others it holds are kept. None when the account exists and is not active; HandoffRefused
    when an account with that email was made otherwise (registered, made from the command
    line): a hand-off never takes it over (``nest auth allow-handoff`` lets it, on purpose)."""
    email = normalize_email(email)
    if not _EMAIL.match(email) or len(email) > 254:
        return None
    with db.session() as s, s.begin():
        user = s.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(email=email, name=(name or "").strip()[:120], password_hash=None, roles="",
                        active=True, created_at=utcnow(), via_handoff=True)
            s.add(user)
        elif not user.via_handoff:
            raise HandoffRefused("An account with this email was not made by a hand-off.")
        elif not user.active:
            return None
        had = user.roles or ""
        kept = {r for r in had.split(",") if r and r not in managed}
        s.flush()
        newly_trusted(s, user, kept | (set(roles) & managed), giving)
        user.roles = ",".join(sorted(kept | (set(roles) & managed)))[:255]
        if name and not user.name:
            user.name = name.strip()[:120]
        user.last_login_at = utcnow()
        _forget()  # its roles may have changed: asked again of the database
        s.flush()
        if user.roles != had:  # in the audit log with the change itself, by the hand-off
            from nest_auth.audit import keep  # noqa: PLC0415

            keep(s, "hand-off", "auth.accounts", f"account:{user.id}", level="danger", before=had, after=user.roles)
        return _current(user)


def allow_handoff(db: Any, email: str, on: bool = True) -> CurrentUser:
    """Mark an account made otherwise as the hand-offs' (or no longer): whoever runs the site
    says a keeper may sign it in and give it roles. AccountError when there is none."""
    with db.session() as s, s.begin():
        user = s.scalar(select(User).where(User.email == normalize_email(email)))
        if user is None:
            raise AccountError("no such account")
        user.via_handoff = bool(on)
        s.flush()
        return _current(user)
