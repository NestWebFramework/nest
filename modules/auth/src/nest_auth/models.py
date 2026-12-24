"""The auth module's tables: accounts and the sessions signed in with them."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("auth")


def utcnow() -> datetime:
    """Naive UTC: what every engine stores and gives back alike."""
    return datetime.now(UTC).replace(tzinfo=None)


class User(Base):
    __tablename__ = "auth_user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # none for an account kept by its devices and passkeys alone (the keys module)
    email: Mapped[str | None] = mapped_column(String(254), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    roles: Mapped[str] = mapped_column(String(255), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # made by a keeper's hand-off (or marked for it by whoever runs the site): only such an
    # account takes a hand-off's roles; one made otherwise with the same email is refused
    via_handoff: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class Session(Base):
    """A signed-in browser. The id is the SHA-256 of the cookie's token, never the token."""

    __tablename__ = "auth_session"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("auth_user.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    user_agent: Mapped[str] = mapped_column(String(200), default="")
    # a device's session slides by its own days (a year), others by the site's setting
    slide_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # how it was opened, where that matters: "key" (the account's key alone: not enough for the panel)
    via: Mapped[str] = mapped_column(String(12), default="", server_default="")


class Failure(Base):
    """A failed sign-in: the SHA-256 of (email, address), and when. Kept for the window only."""

    __tablename__ = "auth_failure"
    __table_args__ = (Index("ix_auth_failure_key_at", "key", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Handoff(Base):
    """A hand-off token's nonce, kept a day: a token is good once."""

    __tablename__ = "auth_handoff"

    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class RolePermission(Base):
    """The matrix's word over a module's default: a role holds a permission (granted) or not.
    Without a row, the permission's ``roles:`` in its module.yml decide."""

    __tablename__ = "auth_role_permission"

    role: Mapped[str] = mapped_column(String(60), primary_key=True)
    permission: Mapped[str] = mapped_column(String(120), primary_key=True)
    granted: Mapped[bool] = mapped_column(Boolean, default=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    changed_by: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AuditEntry(Base):
    """What someone did that changed something: who, when, what, to what, why, before and after."""

    __tablename__ = "auth_audit"
    __table_args__ = (Index("ix_auth_audit_target", "target"), Index("ix_auth_audit_at", "at"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    who: Mapped[str] = mapped_column(String(254), default="")  # the account's label then
    action: Mapped[str] = mapped_column(String(120))  # the permission or a name: "players.orders"
    target: Mapped[str] = mapped_column(String(200), default="")  # "character:12", "world:alfa", "role:moderator"
    scope: Mapped[str] = mapped_column(String(120), default="")  # "", "game:voievodate", "world:alfa"
    level: Mapped[str] = mapped_column(String(12), default="write")  # read, write, danger
    reason: Mapped[str] = mapped_column(String(500), default="")
    before: Mapped[str] = mapped_column(String(2000), default="")
    after: Mapped[str] = mapped_column(String(2000), default="")


class Grant(Base):
    """A role held in a scope only (a game, a world: "game:voievodate", "world:alfa"), beside the
    roles an account holds everywhere (``User.roles``)."""

    __tablename__ = "auth_grant"
    __table_args__ = (Index("ix_auth_grant_user", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("auth_user.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(60))
    scope: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    by: Mapped[int | None] = mapped_column(Integer, nullable=True)
