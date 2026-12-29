"""Which account here a member of another site is: found, made, linked, unlinked."""

from __future__ import annotations

from collections.abc import Collection
from datetime import timedelta
from typing import Any

from nest_auth import create_keyless, hold_account, never_used, remove_account, users_by_ids
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from nest_vouch.models import Identity, Used, utcnow


def use(db: Any, nonce: str) -> bool:
    """A note's nonce marked used; False when it already was."""
    try:
        with db.session() as s, s.begin():
            s.execute(delete(Used).where(Used.at < utcnow() - timedelta(days=1)))
            s.add(Used(nonce=nonce, at=utcnow()))
    except IntegrityError:
        return False
    return True


def drop_used(db: Any) -> int:
    """The notes used more than a day ago. How many."""
    with db.session() as s, s.begin():
        return s.execute(delete(Used).where(Used.at < utcnow() - timedelta(days=1))).rowcount


def account_of(db: Any, iss: str, sub: str) -> int | None:
    """The account a member of another site is here (barred or not). An identity whose account is
    gone, removed without this module being told, is nobody's: it goes too."""
    with db.session() as s:
        uid = s.scalar(select(Identity.user_id).where(Identity.iss == iss, Identity.sub == sub))
    if uid is not None and not users_by_ids(db, [uid]):
        forget(db, uid)
        return None
    return uid


def link(db: Any, iss: str, sub: str, user_id: int) -> bool:
    """The identity made this account's; False when it is another's."""
    try:
        with db.session() as s, s.begin():
            s.add(Identity(iss=iss, sub=sub, user_id=user_id, created_at=utcnow()))
    except IntegrityError:
        return account_of(db, iss, sub) == user_id
    return True


def new_account(db: Any, iss: str, sub: str) -> int:
    """An account for a member never seen here: no email, no password, no name yet. Two of their
    browsers coming at once get the same one."""
    user = create_keyless(db)
    if link(db, iss, sub, user.id):
        return user.id
    remove_account(db, user.id)
    return account_of(db, iss, sub) or 0


def _unfinished(s: Any, user_id: int) -> bool:
    """An account made for a member never seen here who has not come in yet: no name, no way in but
    that one identity, never signed in to. Nothing is lost with it."""
    return never_used(s, user_id) and (
        s.scalar(select(func.count()).select_from(Identity).where(Identity.user_id == user_id)) == 1
    )


def unfinished(db: Any, user_id: int) -> bool:
    with db.session() as s:
        return _unfinished(s, user_id)


class _Stays(Exception):
    """The identity is not to be moved."""


def take(db: Any, iss: str, sub: str, holder: int, user_id: int) -> bool:
    """The identity moved from an account not come in to yet (``holder``) to ``user_id``; False, and
    nothing changed, when it is not there any more or the holder has a name meanwhile. The holder is
    left with nothing: whoever asked removes it."""
    try:
        with db.session() as s, s.begin():
            # (written first: of two at once the second waits, then finds it gone)
            held = Identity.iss == iss, Identity.sub == sub, Identity.user_id == holder
            if holder == user_id or s.execute(update(Identity).where(*held).values(created_at=utcnow())).rowcount != 1:
                raise _Stays
            if not _unfinished(s, holder) or not hold_account(s, user_id):
                raise _Stays
            s.execute(update(Identity).where(*held).values(user_id=user_id))
    except _Stays:
        return False
    return True


def identities(db: Any, user_id: int) -> list[Identity]:
    """The sites an account may sign in from, the first linked first."""
    with db.session() as s:
        rows = list(s.scalars(select(Identity).where(Identity.user_id == user_id).order_by(Identity.id)))
        s.expunge_all()
        return rows


def accounts_with(db: Any, issuers: Collection[str]) -> set[int]:
    """The accounts that can sign in on the word of one of ``issuers``."""
    with db.session() as s:
        return set(s.scalars(select(Identity.user_id).where(Identity.iss.in_(list(issuers)))))


class LastWayIn(Exception):
    """The identity is the only way its account can be signed in to."""


def unlink(db: Any, user_id: int, identity_id: int, *, issuers: Collection[str], other_way: bool) -> bool:
    """One of an account's identities taken off; whether there was one. LastWayIn when nothing else
    signs the account in: neither ``other_way`` nor an identity of one of ``issuers`` (those open)."""
    with db.session() as s, s.begin():
        # (all of them held, so of two taken off at once the second sees the first gone)
        rows = list(s.scalars(select(Identity).where(Identity.user_id == user_id).with_for_update()))
        going = next((i for i in rows if i.id == identity_id), None)
        if going is None:
            return False
        if not other_way and not any(i is not going and i.iss in issuers for i in rows):
            raise LastWayIn
        s.delete(going)
    return True


def join(s: Any, old: int, new: int) -> None:
    """account.join: the sites one account is signed in from open the other from now on."""
    s.execute(update(Identity).where(Identity.user_id == old).values(user_id=new))


def member_of(db: Any, user_id: int, identity_id: int) -> Identity | None:
    """One of an account's identities, by its number."""
    return next((i for i in identities(db, user_id) if i.id == identity_id), None)


def held_by(s: Any, iss: str, sub: str, user_id: int) -> bool:
    """Whether the identity is this account's, to the end of the transaction ``s``."""
    q = select(Identity.user_id).where(Identity.iss == iss, Identity.sub == sub).with_for_update()
    return s.scalar(q) == user_id


def forget(db: Any, user_id: int) -> None:
    """An account gone: its identities with it."""
    with db.session() as s, s.begin():
        s.execute(delete(Identity).where(Identity.user_id == user_id))


def export(db: Any, user_id: int) -> dict[str, Any] | None:
    """What is kept here of an account, for its owner to download."""
    rows = [{"site": i.iss, "number": i.sub, "since": i.created_at.isoformat(timespec="seconds") + "Z",
             **({} if i.waits is None else {"told_what_waits": i.waits})}
            for i in identities(db, user_id)]
    return {"identities": rows} if rows else None

