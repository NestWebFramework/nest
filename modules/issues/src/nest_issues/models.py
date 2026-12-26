"""The issues module's tables: members' reports and their answers, and the errors caught."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("issues")

STATUSES = ("new", "seen", "planned", "fixed", "wontfix", "duplicate")
PROPOSALS = ("idea",)  # the kinds that are proposals (the rest: problems)
ERROR_STATUSES = ("open", "fixed", "ignored")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Issue(Base):
    """A member's report: what they wrote, the context their page sent, its status."""

    __tablename__ = "issues_issue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), default="")
    body: Mapped[str] = mapped_column(Text)
    context: Mapped[str] = mapped_column(Text, default="{}")  # JSON, as the page sent it (capped)
    page: Mapped[str] = mapped_column(String(300), default="")  # where it was sent from
    version: Mapped[str] = mapped_column(String(80), default="")  # the site's, when the page said
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    user_name: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str] = mapped_column(String(64), default="", index=True)  # a keyed hash
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    fixed_in: Mapped[str] = mapped_column(String(80), default="")
    duplicate_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    github: Mapped[str] = mapped_column(String(300), default="")  # the issue it became
    screenshot_key: Mapped[str] = mapped_column(String(300), default="")
    screenshot_kind: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # the last answer
    seen_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )  # its writer last looked
    # on the board: published by the admins, under a title of theirs (the writer's text, their
    # screenshot and context stay private for a problem; a proposal shows its text)
    public: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    public_title: Mapped[str] = mapped_column(String(200), default="")
    public_title_en: Mapped[str] = mapped_column(String(200), default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    category: Mapped[str] = mapped_column(String(40), default="")  # its place on the board (the categories setting)
    # its writer's choice (the setting writer_choice): None, never asked; False, the admins alone; True, the other
    # members too, its title and its text, once an admin has read them (see shown.py)
    title: Mapped[str] = mapped_column(String(120), default="")  # the writer's, short
    share: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    held: Mapped[bool] = mapped_column(Boolean, default=False)  # ... and the admins keep it private all the same
    words: Mapped[bool] = mapped_column(Boolean, default=False)  # on the board with its writer's text
    steps: Mapped[str] = mapped_column(Text, default="{}")  # JSON: when it came to each status it went through
    reason: Mapped[str] = mapped_column(String(500), default="")  # why it will not be changed, for everyone


class Note(Base):
    """What was said on a report after it: its writer's additions, the admins' answers (the
    writer sees them) and their internal notes (the writer never does)."""

    __tablename__ = "issues_note"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    issue_id: Mapped[int] = mapped_column(
        ForeignKey("issues_issue.id", ondelete="CASCADE"), index=True
    )
    staff: Mapped[bool] = mapped_column(Boolean, default=False)
    internal: Mapped[bool] = mapped_column(Boolean, default=False)
    name: Mapped[str] = mapped_column(String(120), default="")
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # the admins' answer on the board, for everyone (members reply through the comments module)
    public: Mapped[bool] = mapped_column(Boolean, default=False)


class ErrorGroup(Base):
    """An error caught (the server's or a page's), grouped by where it happens: how often,
    since when, in which versions, a few samples."""

    __tablename__ = "issues_error"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    source: Mapped[str] = mapped_column(String(16), default="server")  # server | client
    kind: Mapped[str] = mapped_column(String(120), default="")  # the exception's type
    message: Mapped[str] = mapped_column(String(500), default="")
    location: Mapped[str] = mapped_column(String(300), default="")  # the frame it happened in
    count: Mapped[int] = mapped_column(Integer, default=0)
    versions: Mapped[str] = mapped_column(Text, default="[]")  # JSON, the last few
    samples: Mapped[str] = mapped_column(Text, default="[]")  # JSON, the last few
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    fixed_in: Mapped[str] = mapped_column(String(80), default="")
    github: Mapped[str] = mapped_column(String(300), default="")
    first_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
