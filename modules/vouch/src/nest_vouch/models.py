"""The vouch module's tables: which account another site's member is here, and the notes already
used. What the other site calls a member (``sub``) means nothing anywhere else."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("vouch")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Identity(Base):
    """A member of another site (``iss``, ``sub``) and the account here they sign in as."""

    __tablename__ = "vouch_identity"
    __table_args__ = (UniqueConstraint("iss", "sub"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    iss: Mapped[str] = mapped_column(String(40))
    sub: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(Integer, index=True)  # auth's account
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # of a site that tells what its members are trusted with (nest_vouch.roles): when it last did, and since when it
    # does not answer
    role_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    silent_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # whether that site may be told how much waits for them here (nest_vouch.waits); None: they were not asked yet
    waits: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class Used(Base):
    """A note's nonce, kept a day: a note is good once."""

    __tablename__ = "vouch_used"

    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
