"""Conversations, who takes part in each, and their messages."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("messages")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Conversation(Base):
    __tablename__ = "messages_conversation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_message_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Participant(Base):
    __tablename__ = "messages_participant"

    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("messages_conversation.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    # the name they bore when they joined (as the application labels them): kept, so the
    # conversation shows who they were even when their account goes by another name later
    name: Mapped[str] = mapped_column(String(120), default="")


class Message(Base):
    __tablename__ = "messages_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("messages_conversation.id", ondelete="CASCADE"), index=True
    )
    sender_id: Mapped[int] = mapped_column(Integer, index=True)
    sender_name: Mapped[str] = mapped_column(String(120), default="")  # as it was when written
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)  # by a moderator, after a report
    # when it reaches the others (a game's courier: "messages.delay"); none: at once. Its writer sees
    # it at once, the others from then on
    arrives_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class Block(Base):
    """A member who takes no more messages from another: no new conversation from them, and
    their words hidden in the conversations both are in."""

    __tablename__ = "messages_block"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    blocked_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="")  # the blocked one's, as then
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Report(Base):
    """A message a participant showed to the moderators."""

    __tablename__ = "messages_report"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages_message.id", ondelete="CASCADE"), index=True
    )
    reporter_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
