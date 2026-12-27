"""A meeting, and who said that they come. The first stays; the second goes a day after its end (service.tidy)."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("meetings")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Meeting(Base):
    __tablename__ = "meetings_meeting"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    audience: Mapped[str] = mapped_column(String(80))  # who may see it: the application's word (service.audiences)
    titles: Mapped[str] = mapped_column(Text, default="{}")  # JSON: by language
    words: Mapped[str] = mapped_column(Text, default="{}")  # JSON: the two lines about it, by language
    starts_at: Mapped[datetime] = mapped_column(DateTime)  # UTC, as the end
    ends_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    place: Mapped[str] = mapped_column(String(300), default="")  # an address of this site
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime)
    by_id: Mapped[int | None] = mapped_column(Integer)  # who made it; none: an account that is no more
    made_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Coming(Base):
    """A member said that they come, once."""

    __tablename__ = "meetings_coming"

    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings_meeting.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime)  # when they looked at the bell last with it begun, or called off
