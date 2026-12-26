"""How far each account has read each room; the rooms made or changed while the site runs. Who is here is never
kept (nest_hub.live)."""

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
