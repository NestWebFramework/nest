"""Accounts kept by their devices, their key and their passkeys.

The account's key is a 20-character code (about 98 bits), downloaded by the player as a
small file (a link and the code); the database keeps its SHA-256. Using it signs a browser
in, on any device, until the player makes a new one. Accounts never protected (no key
downloaded, no passkey) go after `unprotected_days` without play, every account after
`inactive_days`; the modules holding their data hear `account.forget` first.
"""

from __future__ import annotations

import hashlib
import re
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


def code_in(text: str) -> str:
    """The code in what was pasted: the code itself, the key's link (the code after #), or the
    whole key file (its words, the link and the code) pasted at once."""
    plain = (text or "").strip()
    if "#" in plain:
        plain = plain.rsplit("#", 1)[-1]
    found = re.search(r"[a-z0-9]{4}(?:-[a-z0-9]{4}){4}", plain.lower())
    return found.group(0) if found else plain


def qr_svg(link: str) -> str:
    """The key's link as a QR code (an inline SVG, dark on white), for another device's camera
    to open. Only ever made for the signed-in owner, in the answer that carries the key."""
    import segno  # noqa: PLC0415

    return segno.make(link, error="m").svg_inline(scale=5, border=3, dark="#000", light="#fff", svgclass="keys-qr-code")


# The in-app browsers of the social apps (where an invitation's link opens): files do not
# download there, and what the page keeps stays in that app's own browser.
IN_APP = ("FBAN/", "FBAV/", "FB_IAB", "FBIOS", "FB4A", "Instagram", "Messenger", "musical_ly", "TikTok",
          "BytedanceWebview", " Line/", "Snapchat", "LinkedInApp", "Pinterest/", "Twitter for")


def in_app(user_agent: str) -> bool:
    """Whether a browser is a social app's own (Facebook, Instagram, Messenger, TikTok…)."""
    ua = user_agent or ""
    return any(mark in ua for mark in IN_APP)


# --- the account and its key ---------------------------------------------------------


def start(db: Any, name: str = "") -> tuple[CurrentUser, str]:
    """A new account (no email, no password) and its key's code, to show once."""
    user = create_keyless(db, name)
    return user, new_key(db, user.id)


def first_key(db: Any, user_id: int) -> bool:
    """Whether the key made next is the first its owner sees: there is none yet, or only the one made with the account,
    which nobody kept nor used (so nobody can have learnt it)."""
    from nest_auth.models import User

    with db.session() as s:
        key = s.scalar(select(AccountKey).where(AccountKey.user_id == user_id))
        if key is None:
            return True
        user = s.get(User, user_id)
        return not (key.saved or key.used_at or user is None or key.created_at - user.created_at > timedelta(minutes=1))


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


def drop_key(db: Any, user_id: int) -> bool:
    """The account's key stops working, with none in its place; whether it had one."""
    with db.session() as s, s.begin():
        return bool(s.execute(delete(AccountKey).where(AccountKey.user_id == user_id)).rowcount)


def by_key(db: Any, code: str) -> CurrentUser | None:
    """The account whose key this is (an active one), else None. A staff account's opens nothing: it may
    have had one before it was made staff, and comes in otherwise."""
    plain = clean(code)
    if len(plain.replace("-", "")) != CODE_LENGTH:
        return None
    with db.session() as s, s.begin():
        key = s.get(AccountKey, digest(plain))
        user = active_user(db, key.user_id) if key else None
        if key is None or user is None or user.staff:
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
    key = key_of(db, user_id)
    return bool(key and key.saved) or has_passkey(db, user_id)


def has_passkey(db: Any, user_id: int) -> bool:
    from nest_keys.passkeys import of

    return bool(of(db, user_id))


def cleanup(
    db: Any,
    forget: Any,
    *,
    unprotected_days: int = 14,
    inactive_days: int = 365,
    now: datetime | None = None,
    spare: Any = frozenset(),
    kept: Any = frozenset(),
) -> tuple[int, int]:
    """Remove the keyless accounts unused too long: (unprotected removed, inactive removed).
    ``forget(user_id)`` tells the modules holding their data first. ``spare``: accounts left alone
    however long unused (those with a role that gives rights: an administrator ends them); ``kept``: accounts with another
    way back in than a key or a passkey, no more unprotected than those that have one."""
    now = now or utcnow()
    from nest_keys.passkeys import users_with

    with db.session() as s:
        saved = set(s.scalars(select(AccountKey.user_id).where(AccountKey.saved == 1)))
        used = dict(s.execute(select(AccountKey.user_id, AccountKey.used_at)).all())
    saved |= users_with(db) | set(kept)
    gone_unprotected = gone_inactive = 0
    for uid, created, last in keyless_accounts(db):
        if uid in spare:
            continue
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
    if forget is not None:
        forget(user_id)
    forget_ways_in(db, user_id)
    remove_account(db, user_id)


def forget_ways_in(db: Any, user_id: int) -> None:
    """account.forget, whoever removes the account: its key, passkeys and ceremonies, and its number on the invitation
    that made it."""
    from nest_keys.models import Challenge, Invite, Passkey

    with db.session() as s, s.begin():
        for model in (AccountKey, Passkey, Challenge):
            s.execute(delete(model).where(model.user_id == user_id))
        s.execute(update(Invite).where(Invite.used_by == user_id).values(used_by=None))
        _made(s, user_id)


def _made(s: Any, old: int, new: int | None = None) -> None:
    """An account taken off the lists of those the invitations made, or another put in its place."""
    from nest_keys.models import Invite

    for row in s.scalars(select(Invite).where((" " + Invite.accounts + " ").like(f"% {int(old)} %"))):
        now = [str(new) if x == str(old) else x for x in row.accounts.split() if new is not None or x != str(old)]
        row.accounts = " ".join(dict.fromkeys(now))


def drop_ended(db: Any) -> int:
    """The ceremonies nobody finished in time. How many."""
    from nest_keys.models import Challenge

    with db.session() as s, s.begin():
        return s.execute(delete(Challenge).where(Challenge.expires_at < utcnow())).rowcount


def join(s: Any, old: int, new: int) -> None:
    """account.join: an account made one with another. Its key and passkeys open nothing any more (the other
    has its own); the invitation that made it names the other."""
    from nest_keys.models import Challenge, Invite, Passkey

    for model in (AccountKey, Passkey, Challenge):
        s.execute(delete(model).where(model.user_id == old))
    s.execute(update(Invite).where(Invite.used_by == old).values(used_by=new))
    _made(s, old, new)


def discard(db: Any, user_id: int) -> None:
    """An account just made and not wanted after all (its character refused): gone, with
    everything of it here (it had nothing elsewhere yet)."""
    remove(db, user_id)


# --- signing the other devices out ---------------------------------------------------


def sign_out_others(db: Any, user_id: int, keep_token: str) -> None:
    """Every other browser of the account signed out (a key someone else may have)."""
    from nest_auth import close_other_sessions

    close_other_sessions(db, user_id, keep_token)


def others_in(db: Any, user_id: int, token: str) -> int:
    """How many other browsers the account is signed in on now."""
    from nest_auth import sessions_of, token_id

    return sum(x.id != token_id(token) for x in sessions_of(db, user_id))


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

    with db.session() as s:
        u = s.get(User, user_id)
        if u is None:
            return {}
        account = {"id": u.id, "email": u.email, "name": u.name, "active": bool(u.active),
                   "roles": [r for r in (u.roles or "").split(",") if r],
                   "created_at": _when(u.created_at), "last_login_at": _when(u.last_login_at)}
    out: dict[str, Any] = {
        "account": account,
        "devices": [{"device": device_name(x.user_agent) or x.user_agent, "user_agent": x.user_agent,
                     "signed_in_at": _when(x.created_at), "last_seen_at": _when(x.last_seen_at)}
                    for x in sessions_of(db, user_id)],
        **ways_in(db, user_id),
    }
    for owner, part in parts:
        if isinstance(part, dict) and owner not in ("account", "devices", "passkeys", "key", "keys"):
            out.setdefault(owner, {}).update(part)
    return out


def ways_in(db: Any, user_id: int) -> dict[str, Any]:
    """account.export, this module's part: the passkeys (never their keys) and the account's key (never its hash)."""
    from nest_keys.passkeys import of

    key = key_of(db, user_id)
    return {
        "passkeys": [{"name": p.name, "synced": bool(p.synced), "created_at": _when(p.created_at),
                      "last_used_at": _when(p.last_used_at)} for p in of(db, user_id)],
        "key": {"created_at": _when(key.created_at), "last_used_at": _when(key.used_at),
                "saved": bool(key.saved)} if key else None,
    }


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


def check_invite(role: str, days: int, *, allowed: list[str], uses: int = 1) -> None:
    """InviteError where such an invitation may not be made."""
    if role not in allowed:
        raise InviteError("role")
    if days <= 0:
        raise InviteError("days")
    if not 1 <= int(uses) <= 1000:
        raise InviteError("uses")


def new_invite(db: Any, role: str, days: int, name: str = "", *, allowed: list[str], uses: int = 1) -> str:
    """An invitation giving ``role`` (one of ``allowed``), good ``days``, for ``uses`` accounts (one
    by default; a group's: many); its code, to show once."""
    from nest_keys.models import Invite

    check_invite(role, days, allowed=allowed, uses=uses)
    code = new_code()
    now = utcnow()
    with db.session() as s, s.begin():
        s.add(Invite(id=digest(clean(code)), role=role, name=(name or "").strip()[:120],
                     created_at=now, expires_at=now + timedelta(days=days), uses=int(uses), used=0,
                     code=code if int(uses) > 1 else None))  # a group's link is public: kept, to show again
    return code


def invite_id(code: str) -> str:
    """An invitation's id: its code's SHA-256."""
    return digest(clean(code))


def invite_target(invite: str) -> str:
    """An invitation as the audit log names it: by the start of its id, never its code."""
    return f"invitation:{invite[:12]}"


def note_invite(db: Any, user: Any, invite: str, *, action: str = "keys.invite", reason: str = "", **what: Any) -> None:
    """What was done to an invitation by no page of the panel, in the audit log (``user``: what the
    other module or the command calls itself)."""
    from nest_auth import record

    record(db, user, action, invite_target(invite), reason=reason, after=", ".join(f"{k}: {v}" for k, v in what.items()))


def list_invites(db: Any, *, most: int = 200) -> list[dict[str, Any]]:
    """The invitations, the newest first: for whom, its role, how many it may make and has made,
    when it ends, its last use (never its code: only its hash names it)."""
    from sqlalchemy import select  # noqa: PLC0415

    from nest_keys.models import Invite

    now = utcnow()
    with db.session() as s:
        rows = s.execute(select(Invite).order_by(Invite.created_at.desc()).limit(most)).scalars().all()
        return [{
            "id": r.id, "role": r.role, "name": r.name, "uses": int(r.uses or 1), "used": int(r.used or 0),
            "created_at": r.created_at.isoformat(timespec="minutes"), "expires_at": r.expires_at.isoformat(timespec="minutes"),
            "used_at": r.used_at.isoformat(timespec="minutes") if r.used_at else None,
            "ended": r.expires_at < now, "full": int(r.used or 0) >= int(r.uses or 1),
            "code": r.code,  # a group's (its link public); a one-person invitation's is never kept
            "accounts": [int(x) for x in (r.accounts or "").split() if x.isdigit()],
        } for r in rows]


def delete_invite(db: Any, invite_id: str) -> bool:
    """An invitation taken back: its link no longer works (the accounts it made stay)."""
    from nest_keys.models import Invite

    with db.session() as s, s.begin():
        r = s.get(Invite, str(invite_id))
        if r is None:
            return False
        s.delete(r)
    return True


def extend_invite(db: Any, invite_id: str, *, uses: int = 0, days: int = 0) -> dict[str, Any] | None:
    """An invitation given more places (``uses``: added to how many it may make) and/or more days
    (added to its end, counted from now when it has ended). None: no such invitation."""
    from nest_keys.models import Invite

    if not (0 <= int(uses) <= 1000 and 0 <= int(days) <= 90) or not (uses or days):
        raise InviteError("extend")
    with db.session() as s, s.begin():
        r = s.get(Invite, str(invite_id))
        if r is None:
            return None
        if int(r.uses or 1) + int(uses) > 1000:
            raise InviteError("uses")
        r.uses = int(r.uses or 1) + int(uses)
        if days:
            r.expires_at = max(r.expires_at, utcnow()) + timedelta(days=int(days))
    return next((x for x in list_invites(db) if x["id"] == invite_id), None)


def invite_of(db: Any, code: str) -> Any:
    """An invitation by its code (None: unknown): what its page says (a group's, how many left)."""
    from nest_keys.models import Invite

    plain = clean(code)
    if len(plain.replace("-", "")) != CODE_LENGTH:
        return None
    with db.session() as s:
        return s.get(Invite, digest(plain))


def use_invite(db: Any, code: str, *, allowed: list[str], name_for: Any = None) -> CurrentUser:
    """The invitation used, once more: a new account (no email, no password) with its role. Raises
    InviteError: unknown, used (all its uses taken), expired, or role (no longer allowed).
    ``name_for(name)``: the name the account may have of the invitation's ("": none of its own)."""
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
        if int(invite.used or 0) >= int(invite.uses or 1):
            raise InviteError("used")
        if invite.expires_at < now:
            raise InviteError("expired")
        if invite.role not in allowed:
            raise InviteError("role")
        role = invite.role
        name = invite.name if int(invite.uses or 1) <= 1 else ""  # a group's name is its label, never its accounts'
        # a use taken before the account is made, and only while one is left: two at once never pass its count
        taken = s.execute(update(Invite).where(Invite.id == invite.id, Invite.used < Invite.uses)
                          .values(used=Invite.used + 1, used_at=now))
        if taken.rowcount != 1:
            raise InviteError("used")
    user = create_keyless(db, name_for(name) if name_for is not None and name else name)
    update_account(db, user.id, roles=[role], active=True, by=user.id)
    with db.session() as s, s.begin():
        row = s.get(Invite, digest(plain))
        if row is not None:
            row.used_by = user.id
            row.accounts = f"{row.accounts or ''} {user.id}".strip()[-12000:]
    return active_user(db, user.id) or user


def end_passkeys(db: Any, user_id: int) -> int:
    """An account's passkeys ended, all of them: how many."""
    from nest_keys.models import Passkey

    with db.session() as s, s.begin():
        return s.execute(delete(Passkey).where(Passkey.user_id == user_id)).rowcount
