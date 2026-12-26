"""Everything here is of a thing: its kind (a module's word) and its number in that module."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("track")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Step(Base):
    """A step it came to; it may come to one again."""

    __tablename__ = "track_step"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    item: Mapped[int] = mapped_column(Integer, index=True)
    step: Mapped[str] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # none: by itself (a feed said so)
    note: Mapped[str] = mapped_column(Text, default="")  # why, for everyone who reads the thing
    version: Mapped[str] = mapped_column(String(80), default="")  # the release it came with


class Support(Base):
    """A member supports it, once."""

    __tablename__ = "track_support"

    kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    item: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Tag(Base):
    """One of the short list of a part of the site (``scope``)."""

    __tablename__ = "track_tag"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    scope: Mapped[str] = mapped_column(String(120), index=True)
    titles: Mapped[str] = mapped_column(Text, default="{}")  # JSON: its name by language
    position: Mapped[int] = mapped_column(Integer, default=0)


class Tagged(Base):
    __tablename__ = "track_tagged"

    kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    item: Mapped[int] = mapped_column(Integer, primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("track_tag.id", ondelete="CASCADE"), primary_key=True, index=True)


class Joined(Base):
    """A duplicate, and the one it was joined to (never one that is itself joined)."""

    __tablename__ = "track_joined"

    kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    item: Mapped[int] = mapped_column(Integer, primary_key=True)
    into: Mapped[int] = mapped_column("into_item", Integer, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Link(Base):
    """Two things of one kind that have to do with each other, the smaller number first."""

    __tablename__ = "track_link"

    kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    item: Mapped[int] = mapped_column(Integer, primary_key=True)
    other: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
