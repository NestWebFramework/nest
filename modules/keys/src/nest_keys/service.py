"""Accounts kept by their devices, their key and their passkeys.

The account's key is a 20-character code (about 98 bits), downloaded by the player as a
small file (a link and the code); the database keeps its SHA-256. Using it signs a browser
in, on any device, until the player makes a new one. Accounts never protected (no key
downloaded, no passkey) go after `unprotected_days` without play, every account after
`inactive_days`; the modules holding their data hear `account.forget` first.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any

from nest_auth import CurrentUser, active_user, create_keyless, keyless_accounts, remove_account
from sqlalchemy import delete, select, update

from nest_keys.models import AccountKey, utcnow

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: read aloud, typed from paper
CODE_LENGTH = 20


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[i : i + 4] for i in range(0, CODE_LENGTH, 4))


def clean(code: str) -> str:
    """A code as typed or pasted: spaces, dashes and capitals do not matter."""
    plain = "".join(c for c in (code or "").lower() if c.isalnum())
    plain = plain.replace("0", "o").replace("1", "l")  # a hand that wrote them anyway
    return "-".join(plain[i : i + 4] for i in range(0, len(plain), 4))


# --- the account and its key ---------------------------------------------------------


def start(db: Any, name: str = "") -> tuple[CurrentUser, str]:
    """A new account (no email, no password) and its key's code, to show once."""
    user = create_keyless(db, name)
    return user, new_key(db, user.id)


def new_key(db: Any, user_id: int) -> str:
    """A new key for the account; the old one stops working. The code, to show once."""
    code = new_code()
    with db.session() as s, s.begin():
        s.execute(delete(AccountKey).where(AccountKey.user_id == user_id))
        s.add(AccountKey(id=digest(clean(code)), user_id=user_id, created_at=utcnow(), saved=0))
    return code


def mark_saved(db: Any, user_id: int) -> None:
    with db.session() as s, s.begin():
        key = s.scalar(select(AccountKey).where(AccountKey.user_id == user_id))
        if key is not None:
            key.saved = 1


def key_of(db: Any, user_id: int) -> AccountKey | None:
    with db.session() as s:
        return s.scalar(select(AccountKey).where(AccountKey.user_id == user_id))


def by_key(db: Any, code: str) -> CurrentUser | None:
    """The account whose key this is (an active one), else None."""
    plain = clean(code)
    if len(plain.replace("-", "")) != CODE_LENGTH:
        return None
    with db.session() as s, s.begin():
        key = s.get(AccountKey, digest(plain))
        user = active_user(db, key.user_id) if key else None
        if key is None or user is None:
            return None
        key.used_at = utcnow()
        key.saved = 1  # it was kept somewhere: it is saved
        return user


# --- devices -------------------------------------------------------------------------


def device_name(user_agent: str) -> str:
    """A browser as a person names it: "Chrome pe Android", "Safari pe iPhone"."""
    ua = user_agent or ""
    system = next(
        (
            n
            for k, n in (
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Android", "Android"),
                ("Windows", "Windows"),
                ("Mac OS", "Mac"),
                ("CrOS", "Chromebook"),
                ("Linux", "Linux"),
            )
            if k in ua
        ),
        "",
    )
    browser = next(
        (
            n
            for k, n in (
                ("Edg/", "Edge"),
                ("OPR/", "Opera"),
                ("Firefox/", "Firefox"),
                ("CriOS", "Chrome"),
                ("Chrome/", "Chrome"),
                ("Safari/", "Safari"),
            )
            if k in ua
        ),
        "",
    )
    return " · ".join(x for x in (browser, system) if x)  # "" when unknown: the page says so


# --- accounts that go ----------------------------------------------------------------


def protected(db: Any, user_id: int) -> bool:
    """Whether the account can come back without this browser: its key saved, or a passkey."""
    from nest_keys.passkeys import of

    key = key_of(db, user_id)
    return bool(key and key.saved) or bool(of(db, user_id))


def cleanup(
    db: Any,
    forget: Any,
    *,
    unprotected_days: int = 14,
    inactive_days: int = 365,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Remove the keyless accounts unused too long: (unprotected removed, inactive removed).
    ``forget(user_id)`` tells the modules holding their data first."""
    now = now or utcnow()
    from nest_keys.passkeys import users_with

    with db.session() as s:
        saved = set(s.scalars(select(AccountKey.user_id).where(AccountKey.saved == 1)))
        used = dict(s.execute(select(AccountKey.user_id, AccountKey.used_at)).all())
    saved |= users_with(db)
    gone_unprotected = gone_inactive = 0
    for uid, created, last in keyless_accounts(db):
        seen = max(x for x in (created, last, used.get(uid)) if x is not None)
        idle = now - seen
        if idle > timedelta(days=inactive_days):
            gone_inactive += 1
        elif uid not in saved and idle > timedelta(days=unprotected_days):
            gone_unprotected += 1
        else:
            continue
        remove(db, uid, forget)
    return gone_unprotected, gone_inactive


def remove(db: Any, user_id: int, forget: Any = None) -> None:
    """An account gone, the way every removal does it: ``forget(user_id)`` first (the modules
    holding its data hear account.forget), then its key, passkeys and ceremonies here, the
    invitation that made it no longer naming it, and the account with its sessions."""
    from nest_keys.models import Challenge, Invite, Passkey

    if forget is not None:
        forget(user_id)
    with db.session() as s, s.begin():
        for model in (AccountKey, Passkey, Challenge):
            s.execute(delete(model).where(model.user_id == user_id))
        s.execute(update(Invite).where(Invite.used_by == user_id).values(used_by=None))
    remove_account(db, user_id)


def discard(db: Any, user_id: int) -> None:
    """An account just made and not wanted after all (its character refused): gone, with
    everything of it here (it had nothing elsewhere yet)."""
    remove(db, user_id)


# --- signing the other devices out ---------------------------------------------------


def sign_out_others(db: Any, user_id: int, keep_token: str) -> None:
    """Every other browser of the account signed out (a key someone else may have)."""
    from nest_auth import close_other_sessions

    close_other_sessions(db, user_id, keep_token)


# --- an account's own data, and its own end ------------------------------------------


def _when(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") + "Z" if value else None


def export(db: Any, user_id: int, parts: list[tuple[str, Any]] = ()) -> dict[str, Any]:
    """What the site keeps of an account, for its owner to download: the account (never its
    password's hash), its signed-in devices (never a session's id), its passkeys (never their
    keys), its key (never its hash), and ``parts``, (module, dict) the application's modules
    gave (account.export), each under its module's name."""
    from nest_auth import sessions_of
    from nest_auth.models import User

    from nest_keys.passkeys import of

    with db.session() as s:
        u = s.get(User, user_id)
        if u is None:
            return {}
        account = {"id": u.id, "email": u.email, "name": u.name, "active": bool(u.active),
                   "roles": [r for r in (u.roles or "").split(",") if r],
                   "created_at": _when(u.created_at), "last_login_at": _when(u.last_login_at)}
    key = key_of(db, user_id)
    out: dict[str, Any] = {
        "account": account,
        "devices": [{"device": device_name(x.user_agent) or x.user_agent, "user_agent": x.user_agent,
                     "signed_in_at": _when(x.created_at), "last_seen_at": _when(x.last_seen_at)}
                    for x in sessions_of(db, user_id)],
        "passkeys": [{"name": p.name, "synced": bool(p.synced), "created_at": _when(p.created_at),
                      "last_used_at": _when(p.last_used_at)} for p in of(db, user_id)],
        "key": {"created_at": _when(key.created_at), "last_used_at": _when(key.used_at),
                "saved": bool(key.saved)} if key else None,
    }
    for owner, part in parts:
        if isinstance(part, dict) and owner not in ("account", "devices", "passkeys", "key"):
            out.setdefault(owner, {}).update(part)
    return out


# words that confirm an account's deletion, as typed in either language
CONFIRM_WORDS = {"ȘTERGE", "ŞTERGE", "STERGE", "DELETE"}


def confirmed(word: str) -> bool:
    return " ".join((word or "").split()).upper() in CONFIRM_WORDS


# --- invitations (a tester's way in) ---------------------------------------------------


class InviteError(ValueError):
    """An invitation refused: ``code`` names why (role, days, unknown, used, expired)."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def roles_allowed(text: str) -> list[str]:
    """The roles an invitation may give (the setting, comma separated)."""
    return [r.strip() for r in (text or "").split(",") if r.strip()]


def new_invite(db: Any, role: str, days: int, name: str = "", *, allowed: list[str]) -> str:
    """A one-time invitation giving ``role`` (one of ``allowed``), good ``days``; its code,
    to show once."""
    from nest_keys.models import Invite

    if role not in allowed:
        raise InviteError("role")
    if days <= 0:
        raise InviteError("days")
    code = new_code()
    now = utcnow()
    with db.session() as s, s.begin():
        s.add(Invite(id=digest(clean(code)), role=role, name=(name or "").strip()[:120],
                     created_at=now, expires_at=now + timedelta(days=days)))
    return code


def use_invite(db: Any, code: str, *, allowed: list[str]) -> CurrentUser:
    """The invitation used, once: a new account (no email, no password) with its role. Raises
    InviteError: unknown, used, expired, or role (no longer among those allowed)."""
    from nest_auth.sessions import update_account

    from nest_keys.models import Invite

    plain = clean(code)
    if len(plain.replace("-", "")) != CODE_LENGTH:
        raise InviteError("unknown")
    now = utcnow()
    with db.session() as s, s.begin():
        invite = s.get(Invite, digest(plain))
        if invite is None:
            raise InviteError("unknown")
        if invite.used_at is not None:
            raise InviteError("used")
        if invite.expires_at < now:
            raise InviteError("expired")
        if invite.role not in allowed:
            raise InviteError("role")
        role, name = invite.role, invite.name
        # taken before the account is made, and only if nobody took it meanwhile: two at once make one
        taken = s.execute(update(Invite).where(Invite.id == invite.id, Invite.used_at.is_(None)).values(used_at=now))
        if taken.rowcount != 1:
            raise InviteError("used")
    user = create_keyless(db, name)
    update_account(db, user.id, roles=[role], active=True, by=user.id)
    with db.session() as s, s.begin():
        s.execute(update(Invite).where(Invite.id == digest(plain)).values(used_by=user.id))
    return active_user(db, user.id) or user
