"""The contact module's tables: visitors' messages, the photos sent with them, the forms used and the mails of the day."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("contact")

STATUSES = ("new", "read", "archived", "spam", "check")  # check: looked at before it is new (signs.py)
PHOTO_STATUSES = ("pending", "published", "rejected")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Message(Base):
    """A visitor's message: who (as they said), about what, from which page, its text."""

    __tablename__ = "contact_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str] = mapped_column(String(254), default="")
    topic: Mapped[str] = mapped_column(String(40), default="")
    about: Mapped[str] = mapped_column(String(300), default="")  # the page it came from
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    address: Mapped[str] = mapped_column(String(64), default="", index=True)  # a keyed hash
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # its writer agreed that the photos sent with it may be published, with their name
    consent: Mapped[bool] = mapped_column(Boolean, default=False)
    # the account it was signed with, when its writer asked for it (the setting member_name)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    near: Mapped[str] = mapped_column(String(64), default="", index=True)  # its address's neighbourhood, a keyed hash too
    why: Mapped[str] = mapped_column(String(100), default="")  # the signs it was looked at for (signs.WHY), by spaces
    mail: Mapped[str] = mapped_column(String(8), default="")  # "", "sent" (once), "over" (the day's limit was reached), "failed"


class Spent(Base):
    """The stamp of a form whose message was accepted, as a hash: a form is good once. Kept until it would have ended."""

    __tablename__ = "contact_spent"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime, index=True)


class MailPlace(Base):
    """One of the ``mail_most_a_day`` places for a mail, and when it was last taken: each at most once in 24 hours."""

    __tablename__ = "contact_mail_place"

    place: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    at: Mapped[datetime] = mapped_column(DateTime)


class Photo(Base):
    """A photo sent with a message: cleaned (read whole, written again without its metadata),
    kept privately (storage under private/, which the media module never serves) until an
    admin publishes it into a gallery or rejects it; its file goes with its message."""

    __tablename__ = "contact_photo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("contact_message.id", ondelete="CASCADE"), index=True
    )
    key: Mapped[str] = mapped_column(String(300), default="")  # "" once published or rejected
    kind: Mapped[str] = mapped_column(String(40), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    published_key: Mapped[str] = mapped_column(String(500), default="")  # the gallery's copy
    published_url: Mapped[str] = mapped_column(String(500), default="")  # its gallery's page
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
