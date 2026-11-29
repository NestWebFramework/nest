"""The contact module's table: visitors' messages."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("contact")

STATUSES = ("new", "read", "archived", "spam")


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
