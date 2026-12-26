"""The copy of all a site keeps of an account, for one who asked for theirs: made by an administrator (the button on the
account's page, nest_auth.users) and sent by whoever answered. Each module adds its part by answering ``account.export``
(an account's number → a dict, or None; one that fails leaves no copy at all, never one with a part missing). Under an
engine (nest.engine) the parts only it holds are in the copy its member downloads (the keys module's), not in this: what the account wrote and chose, whole; of what others wrote about it, at most
that they did and when, never their words or who they are."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import or_, select

from nest_auth.models import AuditEntry, AuditWords, Grant, HeldName, Session, User


def _at(when: datetime | None) -> str | None:
    return when.isoformat(timespec="seconds") + "Z" if when else None


def copy_of(nest: Any, db: Any, user_id: int) -> dict[str, Any]:
    """{"account", "devices", "decisions", …, and each module's part under its name}; {} when there is no such account. Never
    a password's hash, nor anything one could sign in with."""
    with db.session() as s:
        u = s.get(User, user_id)
        if u is None:
            return {}
        about = select(AuditEntry, AuditWords).outerjoin(AuditWords, (AuditWords.audit_id == AuditEntry.id) & (AuditWords.account == user_id))
        about = about.where(or_(AuditEntry.account == user_id, AuditEntry.target == f"account:{user_id}")).order_by(AuditEntry.id)
        out: dict[str, Any] = {
            "account": {
                "id": u.id, "name": u.name, "email": u.email, "active": bool(u.active), "staff": bool(u.staff),
                "roles": [r for r in (u.roles or "").split(",") if r], "created_at": _at(u.created_at), "last_sign_in": _at(u.last_login_at),
                "has_password": u.password_hash is not None,
            },
            "roles_in_a_part": [{"role": g.role, "scope": g.scope, "since": _at(g.created_at), **({"told_by": g.source_name or g.source, "until": _at(g.until)} if g.source else {})} for g in s.scalars(select(Grant).where(Grant.user_id == user_id))],
            "names_held": [{"name": h.name, "until": _at(h.until)} for h in s.scalars(select(HeldName).where(HeldName.user_id == user_id).order_by(HeldName.id))],
            "devices": [
                {"browser": x.user_agent, "signed_in_at": _at(x.created_at), "last_seen_at": _at(x.last_seen_at), "until": _at(x.expires_at)}
                for x in s.scalars(select(Session).where(Session.user_id == user_id).order_by(Session.created_at))
            ],
            # what was decided about it (not by whom), and the words of theirs kept beside that
            "decisions": [
                {"at": _at(e.at), "act": e.action, "reason": e.reason, "before": e.before, "after": e.after, "outcome": e.outcome,
                 **({"your_words": [x for x in (w.before, w.after) if x]} if w is not None else {})}
                for e, w in s.execute(about)
            ],
            "acts_of_theirs_in_the_log": [
                {"at": _at(at), "act": action} for at, action in s.execute(select(AuditEntry.at, AuditEntry.action).where(AuditEntry.user_id == user_id).order_by(AuditEntry.id))
            ],
        }  # fmt: skip
    for name, part in nest.gather_named("account.export", user_id, strict=True):  # (whole, or an error)
        if part:
            out[name if name not in out else f"{name} (module)"] = part
    return out
