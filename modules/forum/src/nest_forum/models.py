"""The forum's tables: boards, their topics, and the topics' posts."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("forum")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Board(Base):
    __tablename__ = "forum_board"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    # whose board it is: none for a public board; "<world>/<kind>:<id>" for one only its
    # members read (a settlement's assembly), as the application says (forum.access)
    scope: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    # the board it is in (none: a board of the forum's own); a board in a board has the
    # same scope as the one it is in, so its members are the same
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("forum_board.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # put away: still read by those who may, written by no one, with every board in it
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    # only its moderators start topics (announcements); members reply
    staff_topics: Mapped[bool] = mapped_column(Boolean, default=False)
    # the states its topics may be given ("Received,In progress,Done,Declined"); empty: none
    statuses: Mapped[str] = mapped_column(String(500), default="")
    # which of the application's groups it is in (nest_forum.groups); empty: none
    group_key: Mapped[str] = mapped_column(String(60), default="")
    # a line shown above the form for a new topic
    notice: Mapped[str] = mapped_column(String(500), default="")
    # its topics gather supporters: those who thanked the opening post, one a member
    support: Mapped[bool] = mapped_column(Boolean, default=False)
    # the module whose things its topics are the discussions of (nest_forum.talk); empty: a board as any
    owner: Mapped[str] = mapped_column(String(60), default="")


class Topic(Base):
    __tablename__ = "forum_topic"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    board_id: Mapped[int] = mapped_column(
        ForeignKey("forum_board.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200))
    author_id: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_post_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    last_author_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    posts: Mapped[int] = mapped_column(Integer, default=0)
    views: Mapped[int] = mapped_column(Integer, default=0)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    # put away: read, never written again, listed apart from the board's open topics
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str | None] = mapped_column(String(60), nullable=True)  # one of its board's statuses


class Post(Base):
    __tablename__ = "forum_post"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(
        ForeignKey("forum_topic.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[int] = mapped_column(Integer, index=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    # on a board another module owns: what this post is there ("opening", "review"); empty: a reply
    part: Mapped[str] = mapped_column(String(20), default="")


class Read(Base):
    """How far a member has read a topic: the time of the newest post they were shown."""

    __tablename__ = "forum_read"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(
        ForeignKey("forum_topic.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    seen_at: Mapped[datetime] = mapped_column(DateTime)


class Mark(Base):
    """Everything before ``at`` is read: in one board (and the boards in it), or, board 0,
    in the whole forum (set at a member's first visit, so a newcomer starts with nothing new)."""

    __tablename__ = "forum_mark"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    board_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime)


class State(Base):
    """The forum's own small facts (what its search index holds)."""

    __tablename__ = "forum_state"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), default="")


class Report(Base):
    """A member shows a post to the moderators (once per post and member); resolved when a
    moderator hid the post or kept it."""

    __tablename__ = "forum_report"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("forum_post.id", ondelete="CASCADE"), index=True)
    reporter_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class Mute(Base):
    """A member kept from writing in the forum until ``until`` (a moderator's; a new one replaces it)."""

    __tablename__ = "forum_mute"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime)
    reason: Mapped[str] = mapped_column(String(300), default="")
    by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class MuteIn(Base):
    """A member kept from writing in a part of the site alone (``scope``: the application's word for it)."""

    __tablename__ = "forum_mute_in"

    scope: Mapped[str] = mapped_column(String(120), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime)
    reason: Mapped[str] = mapped_column(String(300), default="")
    by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Moderator(Base):
    """A member who moderates one board (and the boards in it), beside the forum's moderators."""

    __tablename__ = "forum_moderator"

    board_id: Mapped[int] = mapped_column(ForeignKey("forum_board.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)


class PostEdit(Base):
    """A post as it was before an edit (its moderators see the history)."""

    __tablename__ = "forum_post_edit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("forum_post.id", ondelete="CASCADE"), index=True)
    body: Mapped[str] = mapped_column(Text)
    edited_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    editor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TopicFollow(Base):
    """A member follows a topic: told of its replies."""

    __tablename__ = "forum_topic_follow"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("forum_topic.id", ondelete="CASCADE"), primary_key=True, index=True)


class BoardFollow(Base):
    """A member follows a board: told of its new topics."""

    __tablename__ = "forum_board_follow"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    board_id: Mapped[int] = mapped_column(ForeignKey("forum_board.id", ondelete="CASCADE"), primary_key=True, index=True)


class Notice(Base):
    """What a member is told: a reply in a topic followed, a new topic in a board followed, their
    post quoted, their name mentioned, a step of what a topic is about (kind "step")."""

    __tablename__ = "forum_notice"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(20))
    post_id: Mapped[int] = mapped_column(ForeignKey("forum_post.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    mailed: Mapped[bool] = mapped_column(Boolean, default=False)
    # of a "step": the module that told of it and its word, to translate ("proposals:Accepted")
    what: Mapped[str] = mapped_column(String(120), default="")


class Prefs(Base):
    """A member's choices: topics followed by writing in them, a daily mail, notices on the device."""

    __tablename__ = "forum_prefs"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    auto_follow: Mapped[bool] = mapped_column(Boolean, default=True)
    email_daily: Mapped[bool] = mapped_column(Boolean, default=False)
    push: Mapped[bool] = mapped_column(Boolean, default=False)


class PushEndpoint(Base):
    """A member's browser told of their notices (the push module's subscription, by its address)."""

    __tablename__ = "forum_push_endpoint"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)


class Profile(Base):
    """A member's forum profile: a line under their posts, their picture (a stored key)."""

    __tablename__ = "forum_profile"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signature: Mapped[str] = mapped_column(String(200), default="")
    avatar: Mapped[str] = mapped_column(String(200), default="")


UNNAMED = "old"


class Thanks(Base):
    """A member thanks a post, or puts another sign under it (once; never their own)."""

    __tablename__ = "forum_thanks"

    post_id: Mapped[int] = mapped_column(ForeignKey("forum_post.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # which sign (nest_forum.signs); UNNAMED: given where only the number is shown, so never told whose it is
    sign: Mapped[str] = mapped_column(String(20), default="thanks", server_default="thanks")
    at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # of a sign alone (nest_forum.signs), for the bell's line of yesterday's


class PostImage(Base):
    """A picture put with a post (stored, re-encoded: no metadata kept)."""

    __tablename__ = "forum_post_image"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("forum_post.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(200))
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    size: Mapped[int] = mapped_column(Integer, default=0)  # bytes kept (the limits count them)


class Poll(Base):
    """A topic's poll: its question, one choice each, closed by its author or a moderator."""

    __tablename__ = "forum_poll"

    topic_id: Mapped[int] = mapped_column(ForeignKey("forum_topic.id", ondelete="CASCADE"), primary_key=True)
    question: Mapped[str] = mapped_column(String(300))
    closed: Mapped[bool] = mapped_column(Boolean, default=False)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # then it ends by itself


class PollOption(Base):
    __tablename__ = "forum_poll_option"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("forum_poll.topic_id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0)


class PollVote(Base):
    """A member's choice in a poll (changed while it is open)."""

    __tablename__ = "forum_poll_vote"

    topic_id: Mapped[int] = mapped_column(ForeignKey("forum_poll.topic_id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    option_id: Mapped[int] = mapped_column(ForeignKey("forum_poll_option.id", ondelete="CASCADE"), index=True)
