"""Staff accounts: made for the site's work alone (``User.staff``), beside the members'.

One is made in the panel (Accounts → The team), with no password: whoever makes it sends the person a
link that sets one, once, and never knows it. It gets no key (the keys module), its sessions are
short and end on a day whatever their use (``sessions.STAFF``), no clean-up takes it and its owner does
not delete it: it ends by being suspended, so the audit log keeps telling whose acts are whose.

What a staff account may not do as a member is the application's to say: it asks ``auth.staff`` (an
account's id: whether it is one), and answers ``auth.staff_refused`` (an account's id) with the reason,
in its own words, an account it knows may not become one; None when it may.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select

from nest_auth import sessions
from nest_auth.audit import WHY_MOST  # noqa: F401 - the forms' own
from nest_auth.audit import why as reason  # noqa: F401 - why something is done, checked
from nest_auth.models import PasswordLink, Session, User, utcnow
from nest_auth.passwords import hash_password
from nest_auth.sessions import AccountError, CurrentUser

LINK_GONE = "This link no longer works: it was used, it has ended, or a newer one was made. Ask for another."


def create(db: Any, email: str, name: str, role: str) -> CurrentUser:
    """A staff account holding ``role``, with no password yet (a link sets it)."""
    email = sessions.normalize_email(email)
    if not sessions._EMAIL.match(email) or len(email) > 254:
        raise AccountError("That does not look like an email address.")
    name = sessions.tidy_name(name)[:120]
    if not name:
        raise AccountError("Give a name: the log shows it beside what the account does.")
    if not sessions.ROLE.match(role):
        raise AccountError("Choose a role.")
    with db.session() as s, s.begin():
        if s.scalar(select(User.id).where(User.email == email)) is not None:
            raise AccountError("An account with this email already exists.")
        user = User(email=email, name=name, password_hash=None, roles=role, active=True, created_at=utcnow(), staff=True)
        s.add(user)
        s.flush()
        return sessions._current(user)


def mark(db: Any, user_id: int) -> None:
    """An account of before becomes a staff one: signed out everywhere, as its sessions were a member's."""
    with db.session() as s, s.begin():
        user = s.get(User, user_id)
        if user is None:
            raise AccountError("no such account")
        user.staff = True
        s.execute(delete(PasswordLink).where(PasswordLink.user_id == user_id))  # (one made for a member: not for this)
        s.execute(delete(Session).where(Session.user_id == user_id))
    sessions._forget()


def is_staff(db: Any, user_id: Any) -> bool:
    with db.session() as s:
        return bool(s.scalar(select(User.staff).where(User.id == int(user_id))))


# --- the link that sets a password, once -----------------------------------------------------------


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_link(db: Any, user_id: int, days: int, by: int | None = None) -> tuple[str, datetime]:
    """A link's code for a staff account, to show once, and when it ends; the one before stops working."""
    with db.session() as s, s.begin():
        user = s.get(User, user_id)
        if user is None or not user.staff:
            raise AccountError("Such a link is for a staff account.")
        if not user.active:
            raise AccountError("The account is suspended: let it in again first.")
        if not user.email:
            raise AccountError("This account has no email to sign in with.")
        return keep_link(s, user_id, days, by)


def keep_link(s: Any, user_id: int, days: int, by: int | None = None) -> tuple[str, datetime]:
    """An account's link written, in place of the one it had: its code, and when it ends."""
    public, secret, now = secrets.token_hex(8), secrets.token_urlsafe(32), utcnow()
    ends = now + timedelta(days=max(1, int(days)))
    s.execute(delete(PasswordLink).where((PasswordLink.user_id == user_id) | (PasswordLink.expires_at < now)))
    s.add(PasswordLink(id=public, user_id=user_id, secret_hash=_hash(secret), created_at=now, expires_at=ends, by=by))
    return f"{public}.{secret}", ends


def link_of(s: Any, code: str) -> PasswordLink | None:
    """The link a code is of, if it still works. Compared in the same time whether the link is known or not, and
    wherever they differ."""
    public, _, secret = code_in(code).partition(".")
    link = s.get(PasswordLink, public) if public else None
    right = hmac.compare_digest(link.secret_hash if link is not None else _hash(""), _hash(secret))
    return link if right and link is not None and link.expires_at > utcnow() else None


def code_in(text: str) -> str:
    """The code of what was pasted: itself, or the whole link."""
    return str(text or "").strip().rpartition("#")[2][:200]


def set_password(db: Any, code: str, new: str, *, min_length: int = 10) -> CurrentUser:
    """The password a link's holder chose for its account; the link is used up by that alone (opened,
    or a password refused, it still works), and every session of the account ends. AccountError(LINK_GONE)
    whatever is wrong with the link."""
    with db.session() as s, s.begin():
        link = link_of(s, code)
        user = s.get(User, link.user_id) if link is not None else None
        if link is None or user is None or not user.active or not user.staff:
            raise AccountError(LINK_GONE)
        sessions._refuse_password(new, user.email or "", min_length)
        # taken by whoever deletes it: two at once never both set a password
        if s.execute(delete(PasswordLink).where(PasswordLink.id == link.id)).rowcount != 1:
            raise AccountError(LINK_GONE)
        user.password_hash = hash_password(new)
        s.execute(delete(Session).where(Session.user_id == user.id))
        done = sessions._current(user)
    sessions._forget()
    return done


def links(db: Any) -> dict[int, datetime]:
    """The accounts a link still waits for, and when each ends (one already ended too)."""
    with db.session() as s:
        return dict(s.execute(select(PasswordLink.user_id, PasswordLink.expires_at)).all())


def never_in(db: Any, email: str) -> bool:
    """Whether a staff account with this email has not signed in yet."""
    with db.session() as s:
        row = s.execute(select(User.staff, User.last_login_at).where(User.email == sessions.normalize_email(email))).first()
        return row is not None and bool(row[0]) and row[1] is None
