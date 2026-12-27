"""Conversations, who takes part in each, and their messages."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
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
    # with the setting pairs (pairs.py): the two it is between ("3:17"), one conversation for each two;
    # "gone:<id>" once one of them has no account any more. None: a conversation of the other kind
    pair: Mapped[str | None] = mapped_column(String(50), nullable=True, unique=True)
    starter_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Participant(Base):
    __tablename__ = "messages_participant"

    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("messages_conversation.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)  # gone from their lists, till someone writes in it again
    # the name they bore when they joined (as the application labels them): kept, so the
    # conversation shows who they were even when their account goes by another name later
    name: Mapped[str] = mapped_column(String(120), default="")
    # with pairs: the last message read, and the last one deleted from one's own copy
    read_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cleared_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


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
    # with pairs: the one of the two who has it no more though it is after their cleared_id (they had deleted
    # it from one of two conversations, since made one: joining.py)
    # (or deleted this one alone)
    not_for: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # with pairs: the message of the same conversation this one answers. Its number alone, always a smaller one: what is
    # shown of it is asked at each showing, from the reader's own copy, where it may be no more
    reply_to: Mapped[int | None] = mapped_column(Integer, nullable=True)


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


class Choice(Base):
    """Whom a member lets write to them first (with pairs): anyone, circle, nobody."""

    __tablename__ = "messages_choice"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    who: Mapped[str] = mapped_column(String(10))


class Shown(Base):
    """A message one of the two showed the moderators (with pairs), with those around it they chose to
    add: copies (ShownLine), all that the moderators ever see of the conversation."""

    __tablename__ = "messages_shown"
    __table_args__ = (UniqueConstraint("message_id", "sent_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int] = mapped_column(Integer)  # which may be gone since
    sent_at: Mapped[datetime] = mapped_column(DateTime)
    sender_id: Mapped[int] = mapped_column(Integer, index=True)
    reporter_id: Mapped[int] = mapped_column(Integer, index=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    judged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)


class ShownLine(Base):
    __tablename__ = "messages_shown_line"

    shown_id: Mapped[int] = mapped_column(ForeignKey("messages_shown.id", ondelete="CASCADE"), primary_key=True)
    message_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    sender_id: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(DateTime)


class Dispatch(Base):
    """One letter to many, one way (an office's to all of a place, the administration's word):
    written once, each recipient's copy a Delivery. Its kind, seal and audience are set by the
    server from the authority it checked, never from what the sender typed, so it cannot be
    imitated: a member's own letter is never shown as one."""

    __tablename__ = "messages_dispatch"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # official | admin (an application's own kinds too)
    scope: Mapped[str] = mapped_column(String(80), default="", index=True)  # whose it is (a game's world)
    seal: Mapped[str] = mapped_column(String(160), default="")  # who it is from: an office, the administration
    mark: Mapped[str] = mapped_column(String(60), default="")  # the seal's look (a layer, a land), for the theme
    audience: Mapped[str] = mapped_column(String(200), default="")  # to whom, as said ("all of the county of Alba")
    sender_id: Mapped[int] = mapped_column(Integer, index=True)  # the account that sent it (staff, an officer)
    sender_name: Mapped[str] = mapped_column(String(120), default="")  # as signed ("" for the administration)
    reply_to: Mapped[int | None] = mapped_column(Integer, nullable=True)  # an answer goes to: the officer then
    subject: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text)
    recipients: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)  # by a moderator


class Delivery(Base):
    """A dispatch's copy for one recipient: when it reaches them (a courier), read, kept aside."""

    __tablename__ = "messages_delivery"

    dispatch_id: Mapped[int] = mapped_column(
        ForeignKey("messages_dispatch.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    arrives_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)  # its reader's copy, gone from their lists


class DispatchReport(Base):
    """A dispatch a recipient showed to the moderators (an office's letter that breaks the rules)."""

    __tablename__ = "messages_dispatch_report"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dispatch_id: Mapped[int] = mapped_column(
        ForeignKey("messages_dispatch.id", ondelete="CASCADE"), index=True
    )
    reporter_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class Group(Base):
    """Members who write to one another together (a game's neighbourhood, a band): a head, its
    members, the invitations; its talk one conversation whose participants follow the members."""

    __tablename__ = "messages_group"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(80), default="", index=True)  # whose it is (a game's world)
    kind: Mapped[str] = mapped_column(String(20), default="group")  # the application's (vecinatate, ceata)
    key: Mapped[str] = mapped_column(String(60), default="")  # what it is bound to (a place), the application's
    name: Mapped[str] = mapped_column(String(80))
    head_id: Mapped[int] = mapped_column(Integer, index=True)
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class GroupMember(Base):
    __tablename__ = "messages_group_member"

    group_id: Mapped[int] = mapped_column(ForeignKey("messages_group.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")  # as the application named them then
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class GroupInvite(Base):
    """An invitation (from the head) or a request (from one who would join), waiting for an answer."""

    __tablename__ = "messages_group_invite"

    group_id: Mapped[int] = mapped_column(ForeignKey("messages_group.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    asked: Mapped[bool] = mapped_column(Boolean, default=False)  # true: they asked to join; false: invited
    name: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
