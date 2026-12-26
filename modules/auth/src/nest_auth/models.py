"""The auth module's tables: accounts and the sessions signed in with them."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("auth")


def utcnow() -> datetime:
    """Naive UTC: what every engine stores and gives back alike."""
    return datetime.now(UTC).replace(tzinfo=None)


class User(Base):
    __tablename__ = "auth_user"
    # a number once given is never given again, also after its account is gone (SQLite would give the
    # newest one's to the next): the audit log names accounts by it. PostgreSQL's sequences never do
    __table_args__ = {"sqlite_autoincrement": True}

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
    # an account for the site's work alone: shorter sessions, no key, neither cleaned up nor deleted by
    # its owner; the application keeps it out of what its members do (nest_auth.staff)
    staff: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    panel_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # when it last opened the panel (nest_auth.step)
    # when it was given its first role that gives rights (none: before this was kept, or made with it): a passkey set
    # earlier may be of anybody who had its key then, so it signs in but does not open the panel (sessions.newly_trusted)
    ways_from: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class HeldName(Base):
    """A name given up: an account's made one with another (nest_auth.joining), or changed for a new one (hold_names_days). For a while nobody's but theirs who
    had it, so that no one passes for them."""

    __tablename__ = "auth_held_name"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    user_id: Mapped[int] = mapped_column(ForeignKey("auth_user.id", ondelete="CASCADE"), index=True)
    until: Mapped[datetime] = mapped_column(DateTime)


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
    # where the panel asks a step of its own (nest_auth.step): when this session took it, and until when it may
    # set the account's first way to take it
    opened_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    enrol_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PasswordLink(Base):
    """A link that sets an account's password, once. Its code is this id and a secret; only the
    secret's SHA-256 is kept. One an account: a new one replaces the one before."""

    __tablename__ = "auth_password_link"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("auth_user.id", ondelete="CASCADE"), unique=True)
    secret_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    by: Mapped[int | None] = mapped_column(Integer, nullable=True)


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
    """What someone did that changed something: who, when, what, to what, why, before and after, and what
    came of it. Only added to (nest_auth.audit writes it, nest_auth.audit_guard keeps it so): numbers
    and short values, no names and no emails."""

    __tablename__ = "auth_audit"
    __table_args__ = (
        Index("ix_auth_audit_target", "target"),
        Index("ix_auth_audit_at", "at"),
        Index("ix_auth_audit_account", "account"),
        Index("ix_auth_audit_user", "user_id"),
        Index("ix_auth_audit_action", "action"),
        Index("ix_auth_audit_of", "of_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    who: Mapped[str] = mapped_column(String(254), default="")  # what a service calls itself; none for an account
    action: Mapped[str] = mapped_column(String(120))  # its code: "auth.accounts"
    target: Mapped[str] = mapped_column(String(200), default="")  # "account:12", "world:alfa", "role:moderator"
    scope: Mapped[str] = mapped_column(String(120), default="")  # "", "game:voievodate", "world:alfa"
    level: Mapped[str] = mapped_column(String(12), default="write")  # read, write, danger
    reason: Mapped[str] = mapped_column(String(500), default="")
    before: Mapped[str] = mapped_column(String(2000), default="")
    after: Mapped[str] = mapped_column(String(2000), default="")  # of a refusal: why it was refused
    # the account the act concerns, whatever its target is (a thing of that account's)
    account: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # asked: written before the act, done unless a row of it (of_id) says otherwise; done, refused; failed: broke off
    outcome: Mapped[str] = mapped_column(String(12), default="done", server_default="done")
    judged: Mapped[str] = mapped_column(String(40), default="", server_default="")  # a reason of the short list: its key
    of_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the row this one says the end of
    source: Mapped[str] = mapped_column(String(60), default="", server_default="")  # the log it was copied from
    words_print: Mapped[str] = mapped_column(String(64), default="", server_default="")  # of its AuditWords, salted
    # a seal over the row and the one before it: kept empty till it is made
    prev_seal: Mapped[str] = mapped_column(String(64), default="", server_default="")
    seal: Mapped[str] = mapped_column(String(64), default="", server_default="")


class AuditWords(Base):
    """What a member wrote or was called, beside the row of the audit log about it: here, for this can
    be erased (with the account, or asked for) and the log cannot. Its salt goes with it."""

    __tablename__ = "auth_audit_words"
    __table_args__ = (Index("ix_auth_audit_words_account", "account"),)

    audit_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    account: Mapped[int | None] = mapped_column(Integer, nullable=True)  # whose words
    salt: Mapped[str] = mapped_column(String(32))
    before: Mapped[str] = mapped_column(Text, default="")
    after: Mapped[str] = mapped_column(Text, default="")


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
    # one another site told of (nest_auth.sourced): which site, what it is called, and until when its word holds;
    # "" for one given by hand here
    source: Mapped[str] = mapped_column(String(60), default="", server_default="")
    source_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
