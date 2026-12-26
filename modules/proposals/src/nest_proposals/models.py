"""The proposals, their documents' versions and their reviews. Their steps, supporters, tags and duplicates are in the track
module (kind "proposals"), their discussion and the reviews' words in the forum."""

from __future__ import annotations

from datetime import UTC, datetime

from nest_db import model_base
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("proposals")
KIND = "proposals"  # the track module's word for them
LONG = Text().with_variant(mysql.MEDIUMTEXT(), "mysql", "mariadb")  # (TEXT holds 64 KB there)


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Proposal(Base):
    """An idea of a member's, or a document of the team's (author 0: nobody is named)."""

    __tablename__ = "proposals_proposal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shelf: Mapped[str] = mapped_column(String(60), index=True)
    form: Mapped[str] = mapped_column(String(12), default="idea")  # idea | document
    title: Mapped[str] = mapped_column(String(200))
    author_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    step: Mapped[str] = mapped_column(String(40), default="proposed", index=True)  # where it is now (track has the way)
    release: Mapped[str] = mapped_column(String(80), default="", index=True)  # the version it came with
    topic_id: Mapped[int | None] = mapped_column(Integer, nullable=True, unique=True)  # none: a draft
    open: Mapped[bool] = mapped_column(Boolean, default=False)  # a document anyone reads (never its reviews and talk)
    open_from: Mapped[int] = mapped_column(Integer, default=1)  # ... from this version on: the older were not written for them
    reviews: Mapped[bool] = mapped_column(Boolean, default=False)
    question: Mapped[str] = mapped_column(Text, default="")  # what the team would like to hear
    version: Mapped[int] = mapped_column(Integer, default=0)  # of a document: the newest
    by_hand: Mapped[bool] = mapped_column(Boolean, default=False)  # moved by the team here
    # one sent from another site (service.take): its key there, a mark of what was told last, and whether it was withdrawn there
    source: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True)
    told: Mapped[str] = mapped_column(String(64), default="")
    withdrawn: Mapped[bool] = mapped_column(Boolean, default=False)
    kept_hidden: Mapped[bool] = mapped_column(Boolean, default=False)  # a moderator had hidden it before: told again, it stays so
    answers: Mapped[str] = mapped_column(LONG, default="[]")  # JSON: what the team said of it there, [{day, text}]
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class Version(Base):
    """A document as it was put in, never changed."""

    __tablename__ = "proposals_version"
    __table_args__ = (UniqueConstraint("proposal_id", "n"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals_proposal.id", ondelete="CASCADE"), index=True)
    n: Mapped[int] = mapped_column(Integer)
    form: Mapped[str] = mapped_column(String(8), default="text")  # html | text
    body: Mapped[str] = mapped_column(LONG)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Review(Base):
    """A member's stars, for a version; their words are a post of the topic."""

    __tablename__ = "proposals_review"

    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals_proposal.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    stars: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=0)
    post_id: Mapped[int] = mapped_column(Integer, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
