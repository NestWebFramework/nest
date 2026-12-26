"""Two accounts of one person made one.

``join_accounts(nest, db, old, new)``: everything ``old`` has becomes ``new``'s, and ``old`` is gone, in one
transaction: all of it or nothing. Whoever calls it has made sure both are the same person's (the vouch
module does). Each module with rows of an account's moves its own by answering ``account.join``::

    def join(ask):
        s, old, new = ask["s"], ask["old"], ask["new"]     # the transaction's session, two account numbers
        move_rows(s, Vote.user_id, old, new, Vote.poll_id)
        return lambda: tell_the_open_pages(new)            # or None: what is to be done once it is kept

    host.answer("account.join", join)

* It works in ``ask["s"]`` alone: no session of its own, no commit, no file, nothing sent. What leaves the
  database goes in the function it returns, called after the commit.
* Where both have what one may have once, ``new``'s stays; what keeps an account from something (a mute, a
  block, by it or of it) stays in force whichever of the two had it.
* ``ask["name"]`` is what ``new`` is called, for a module that keeps names beside what was written.
* It raises JoinRefused where the two may not be made one; any other error undoes everything too.

A module that answers ``account.forget`` and not ``account.join`` holds data nobody would move: then no
accounts are joined on that site (``unjoined``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, literal, select, tuple_, update

from nest_auth import permissions, sessions
from nest_auth.audit import keep
from nest_auth.models import (
    AuditEntry,
    AuditWords,
    Grant,
    HeldName,
    PasswordLink,
    RolePermission,
    Session,
    User,
    utcnow,
)
from nest_auth.sourced import drop_told

log = logging.getLogger("nest.auth")

HELD_DAYS = 180  # the name of an account made one with another is nobody else's for so long
ONE: Any = literal(1)  # move_rows' ``beside`` for a table with one row an account
STEP = 500  # values in one question


class JoinRefused(sessions.AccountError):
    """Two accounts that are not made one; nothing was changed. ``code``: "same", "closed" (one is gone or
    suspended), "entrusted" (one has a role or looks after a part of the site), "gone" (what was to be joined
    is no longer so), "unready" (a module would lose its part), or a module's own."""

    def __init__(self, code: str, message: str = "These two accounts cannot be made one."):
        self.code = code
        super().__init__(message)


def unjoined(nest: Any) -> list[str]:
    """The modules that keep something of an account's and could not move it to another."""
    return sorted(set(nest.answering("account.forget")) - set(nest.answering("account.join")))


def accounts_behind(s: Any, user_id: int) -> set[int]:
    """The account, and the numbers of those that were made one with it, each since: the audit log keeps theirs."""
    found, new = {user_id}, {user_id}
    while new:
        rows = s.scalars(select(AuditEntry.account).where(AuditEntry.action == "auth.join", AuditEntry.target.in_([f"account:{n}" for n in new])))
        new = {n for n in rows if n is not None} - found
        found |= new
    return found


def _problem(s: Any, old: int, new: int) -> str:
    if old == new:
        return "same"
    both = [old, new]
    found = s.execute(select(User.active, User.roles, User.staff).where(User.id.in_(both))).all()
    if len(found) < 2 or not all(active for active, _roles, _staff in found):
        return "closed"
    # (what another site told of keeps nobody from it: that goes, and is told again as they come in from there)
    if any(roles or staff for _active, roles, staff in found) or s.scalar(
        select(func.count(Grant.id)).where(Grant.user_id.in_(both), Grant.source == "")
    ):
        return "entrusted"
    return ""


def join_problem(nest: Any, db: Any, old: int, new: int) -> str:
    """Why ``old`` cannot be made one with ``new``: a JoinRefused's code, "" when it can as far as is seen now."""
    if unjoined(nest):
        return "unready"
    with db.session() as s:
        return _problem(s, old, new)


def move_rows(s: Any, owner: Any, old: int, new: int, beside: Any = None, later: Any = None) -> None:
    """The rows whose ``owner`` (a mapped column: ``Vote.user_id``) is ``old`` made ``new``'s. ``beside``: the
    column an account has one row for (``Vote.poll_id``; ONE: one row in all; several columns in a tuple): where
    both have it, ``new``'s stays, or with ``later`` (a column: a time, a number) the one whose value is greater."""
    model = owner.class_
    if beside is not None:
        several = isinstance(beside, tuple)
        columns = [*(beside if several else (beside,)), later if later is not None else ONE]
        theirs, mine = ({tuple(r)[:-1] if several else r[0]: r[-1] for r in s.execute(select(*columns).where(owner == who))} for who in (old, new))
        beside = tuple_(*beside) if several else beside
        both = theirs.keys() & mine.keys()
        ahead = {k for k in both if later is not None and theirs[k] > mine[k]}
        for who, going in ((new, list(ahead)), (old, list(both - ahead))):
            for at in range(0, len(going), STEP):
                s.execute(delete(model).where(owner == who, beside.in_(going[at : at + STEP])).execution_options(synchronize_session=False))
    s.execute(update(model).where(owner == old).values({owner: new}).execution_options(synchronize_session=False))


def join_accounts(nest: Any, db: Any, old: int, new: int, *, still: Callable[[Any], bool] = lambda _s: True) -> None:
    """``old`` made one with ``new``, which keeps its own name; see above. ``old`` is signed out everywhere, its
    own ways in (a password, a link for one) end, and its name is held for ``new`` (HELD_DAYS). ``still``:
    given the session, whether what the caller had seen of the two still holds. JoinRefused, or any error of
    a module's: nothing was changed, and it may be tried again."""
    if missing := unjoined(nest):
        log.error("accounts cannot be made one: %s answers account.forget and not account.join", ", ".join(missing))
        raise JoinRefused("unready")
    called = sessions.known_as(nest, db, [new]).get(new)
    with db.session() as s, s.begin():
        # (written first, the lower number first: of two at once, or of a suspension just now, one waits for the other)
        for user_id in sorted({old, new}):
            s.execute(update(User).where(User.id == user_id).values(active=User.active).execution_options(synchronize_session=False))
        if why := _problem(s, old, new):
            raise JoinRefused(why)
        if not still(s):
            raise JoinRefused("gone")
        had = drop_told(s, old) + drop_told(s, new)
        if had:  # (neither has one given by hand: the password was the panel's alone)
            s.execute(update(User).where(User.id == new, User.email.is_(None)).values(password_hash=None))
            s.execute(update(Session).where(Session.user_id == new).values(opened_at=None, enrol_until=None))
        ask = {"s": s, "old": old, "new": new, "name": (called.name if called else "") or f"#{new}"}
        after = [f for f in nest.gather("account.join", ask, strict=True) if callable(f)]
        now, name = utcnow(), s.scalar(select(User.name).where(User.id == old))
        move_rows(s, AuditWords.account, old, new)  # (erased with the account that is left)
        move_rows(s, HeldName.user_id, old, new)
        for given in (Grant.by, PasswordLink.by, RolePermission.changed_by):
            move_rows(s, given, old, new)
        if name:
            s.add(HeldName(name=name, user_id=new, until=now + timedelta(days=HELD_DAYS)))
        for model in (Session, PasswordLink, Grant):
            s.execute(delete(model).where(model.user_id == old))
        s.execute(delete(User).where(User.id == old))
        # (numbers alone; the system's row: a member's own name would be kept in the log for it)
        keep(s, None, "auth.join", f"account:{new}", account=old, before=f"#{old}", after=f"#{new}")
    if had:
        permissions.look_again(nest, new, ends=True)
    sessions._forget()
    log.info("account %s made one with account %s", old, new)
    for done in after:
        try:
            done()
        except Exception:  # noqa: BLE001 - it is kept: what is told of it may fail
            log.exception("something after account %s was made one with %s failed", old, new)
