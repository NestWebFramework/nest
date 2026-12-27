"""How far each account has read each room; the rooms made or changed while the site runs; that somebody was answered or
named. Who is here is never kept (nest_hub.live)."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import JSON, Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("hub")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class HubRead(Base):
    __tablename__ = "hub_read"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    room: Mapped[str] = mapped_column(String(60), primary_key=True)  # its slug
    last_read: Mapped[int] = mapped_column(Integer, default=0)  # the last message's number


class HubRoom(Base):
    """A room made while the site runs, or what was changed of one in the module.yml (an empty column: as written there).
    A row is never deleted: the address of a room long gone, and its key in the chat, are no other room's."""

    __tablename__ = "hub_room"

    slug: Mapped[str] = mapped_column(String(60), primary_key=True)
    space: Mapped[str] = mapped_column(String(60), default="")  # its space's key
    made: Mapped[bool] = mapped_column(Boolean, default=False)
    # by language, the site's own first
    title: Mapped[dict[str, str] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    about: Mapped[dict[str, str] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    colour: Mapped[str] = mapped_column(String(60), default="")  # none: as its space's first room
    # of one made here: space | team, for good
    audience: Mapped[str] = mapped_column(String(10), default="")
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # the line at the head of the room: its words by language (none: there is no line), an address of this site, until when
    pinned: Mapped[dict[str, str] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    pinned_to: Mapped[str] = mapped_column(String(300), default="", server_default="")
    pinned_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class HubNotice(Base):
    """A message told to an account in the site's bell (bell.py): that it answered them, or that it has their name. No words and no
    names: they are read from the message at each showing. One row for a message that does both."""

    __tablename__ = "hub_notice"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    message_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, index=True)
    kind: Mapped[str] = mapped_column(String(10))  # answer | name
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class HubLook(Base):
    """Until when an account has seen what the hub told it in the bell."""

    __tablename__ = "hub_look"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    seen_at: Mapped[datetime] = mapped_column(DateTime)
