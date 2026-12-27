"""A room's messages and the signs under them, who takes part in a talk (and how far they have read), blocks, reports."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("chat")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class ChatMessage(Base):
    __tablename__ = "chat_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    room: Mapped[str] = mapped_column(String(160), index=True)
    speaker: Mapped[str] = mapped_column(String(80), index=True)  # who spoke, as the app names them
    name: Mapped[str] = mapped_column(String(120))  # the name shown, as it was then
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # never shown
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)  # by a moderator
    # the message it answers: no foreign key, for the answer stays when that one goes, and says so
    reply_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # one more at each change of its words or signs
    first: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # its account's first in the rooms
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_body: Mapped[str | None] = mapped_column(Text, nullable=True)  # as first written, if corrected: for who judges
    # deleted by its writer: the row stays, with no words (SQLite would give its number to the next message)
    gone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ChatSign(Base):
    """A member's sign under a message (a like, a thank you): one for each member. With who they are in the room and the
    name shown, as a message has them."""

    __tablename__ = "chat_sign"

    message_id: Mapped[int] = mapped_column(ForeignKey("chat_message.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    speaker: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(120))
    sign: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ChatMember(Base):
    """One of a talk's two (rooms have no members: whoever may enter): their last read message."""

    __tablename__ = "chat_member"

    room: Mapped[str] = mapped_column(String(160), primary_key=True)
    speaker: Mapped[str] = mapped_column(String(80), primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    last_read: Mapped[int] = mapped_column(Integer, default=0)
    last_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class ChatBlock(Base):
    """A member no longer sees a speaker's messages."""

    __tablename__ = "chat_block"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    speaker: Mapped[str] = mapped_column(String(80), primary_key=True)


class ChatReport(Base):
    __tablename__ = "chat_report"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("chat_message.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # the words it was made about (and as first written, if corrected by then): the message may be corrected or deleted since
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_body: Mapped[str | None] = mapped_column(Text, nullable=True)


class ChatMute(Base):
    """An account a moderator keeps from writing in the chat until a time (one at a time:
    a new mute replaces the older)."""

    __tablename__ = "chat_mute"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime, index=True)
    by_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the moderator
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ChatMuteIn(Base):
    """An account kept from writing in a part of the site alone (``scope``: "club:chess", the application's
    word for it); one at a time in each part. A mute without a part is a ChatMute."""

    __tablename__ = "chat_mute_in"

    scope: Mapped[str] = mapped_column(String(120), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime, index=True)
    by_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
