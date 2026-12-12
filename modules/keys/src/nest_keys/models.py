"""The keys module's tables. Nothing here can be used if it leaks: the account's key is kept
as its SHA-256 (random, long), a passkey as its public key."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import DateTime, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("keys")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class AccountKey(Base):
    """The account's key: a link (and its code) that signs in any device, until replaced."""

    __tablename__ = "keys_account_key"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # SHA-256 of the code
    user_id: Mapped[int] = mapped_column(Integer, index=True, unique=True)  # auth's account
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    saved: Mapped[int] = mapped_column(Integer, default=0)  # the player said it is saved


class Passkey(Base):
    """A passkey (WebAuthn): its id and public key; the private key never leaves the device
    (or the person's Apple, Google, Microsoft account that syncs it)."""

    __tablename__ = "keys_passkey"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)  # credential id, base64url
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary)
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    transports: Mapped[str] = mapped_column(String(120), default="")
    name: Mapped[str] = mapped_column(String(120), default="")
    synced: Mapped[int] = mapped_column(
        Integer, default=0
    )  # backed up (synced) or this device only
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Challenge(Base):
    """A WebAuthn ceremony under way: its challenge, for five minutes, used once."""

    __tablename__ = "keys_challenge"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # SHA-256 of the ticket
    challenge: Mapped[bytes] = mapped_column(LargeBinary)
    purpose: Mapped[str] = mapped_column(String(10))  # register, enter
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Invite(Base):
    """An invitation (a tester's, or a group's): a link that makes an account with a role, so many
    times (once, by default), until it ends. Kept as its code's SHA-256."""

    __tablename__ = "keys_invite"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # SHA-256 of the code
    role: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # (its last use)
    used_by: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the account it made (its last)
    uses: Mapped[int] = mapped_column(Integer, default=1, server_default="1")  # how many it may make (a group's: many)
    used: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # how many it made
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)  # a group's: kept (its link is public), shown again
    accounts: Mapped[str] = mapped_column(Text, default="", server_default="")  # the accounts it made, ids by spaces
