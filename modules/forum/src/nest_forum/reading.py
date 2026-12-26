"""What each member has read.

A topic is new to a member when its newest post is later than the latest of their marks:
the topic's own (how far they were shown it), its board's ("mark this board as read", kept
for the board and every board in it), the whole forum's (board 0: "mark everything as read",
set at their first visit, so a newcomer starts with nothing new rather than everything).
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select

from nest_forum.models import Board, Mark, Post, Read, Topic, utcnow
from nest_forum.service import activity

WHOLE = 0  # the board id of the mark over the whole forum
SCAN = 5000  # the most topics looked at for what is new (the newest first)


def _base(s: Any, user_id: int) -> datetime:
    m = s.get(Mark, (user_id, WHOLE))
    if m is None:
        m = Mark(user_id=user_id, board_id=WHOLE, at=utcnow())
        s.add(m)
        s.flush()
    return m.at


def _new_in(s: Any, user_id: int, rows: list[tuple[int, int, datetime]], base: datetime) -> set[int]:
    """Of (topic, board, last post) rows, the topics new to this member."""
    rows = [r for r in rows if r[2] > base]
    if not rows:
        return set()
    ids = [r[0] for r in rows]
    reads: dict[int, datetime] = {}
    for at in range(0, len(ids), 500):
        reads.update(
            s.execute(
                select(Read.topic_id, Read.seen_at).where(
                    Read.user_id == user_id, Read.topic_id.in_(ids[at : at + 500])
                )
            ).all()
        )
    marks = dict(
        s.execute(
            select(Mark.board_id, Mark.at).where(Mark.user_id == user_id, Mark.board_id != WHOLE)
        ).all()
    )
    return {
        tid
        for tid, bid, last in rows
        if last > max(reads.get(tid, base), marks.get(bid, base), base)
    }


def unread(db: Any, user_id: int, topics: list[Topic]) -> set[int]:
    """Of these topics, those new to this member."""
    if not topics:
        return set()
    with db.session() as s, s.begin():
        base = _base(s, user_id)
        return _new_in(s, user_id, [(t.id, t.board_id, t.last_post_at) for t in topics], base)


def new_topics(db: Any, user_id: int, *, public: bool = True, without: Collection[int] = ()) -> list[int]:
    """Every topic new to this member (of the public boards, unless told otherwise, but those in
    ``without``), the newest first: what "new posts" lists and counts."""
    with db.session() as s, s.begin():
        base = _base(s, user_id)
        q = (
            select(Topic.id, Topic.board_id, Topic.last_post_at)
            .join(Board, Board.id == Topic.board_id)
            .where(Topic.last_post_at > base, Topic.hidden.is_(False))
            .order_by(Topic.last_post_at.desc())
            .limit(SCAN)
        )
        if public:
            q = q.where(Board.scope.is_(None))
        if without:
            q = q.where(Board.id.not_in(list(without)))
        rows = [tuple(r) for r in s.execute(q).all()]
        new = _new_in(s, user_id, rows, base)
        return [r[0] for r in rows if r[0] in new]


def boards_with_new(db: Any, user_id: int) -> set[int]:
    """The boards holding a topic new to this member (each its own; the index adds up the
    boards in a board)."""
    with db.session() as s, s.begin():
        base = _base(s, user_id)
        rows = [
            tuple(r)
            for r in s.execute(
                select(Topic.id, Topic.board_id, Topic.last_post_at)
                .where(Topic.last_post_at > base, Topic.hidden.is_(False))
                .order_by(Topic.last_post_at.desc())
                .limit(SCAN)
            ).all()
        ]
        new = _new_in(s, user_id, rows, base)
        return {bid for tid, bid, _last in rows if tid in new}


def see(db: Any, user_id: int, topic_id: int, seen_at: datetime | None) -> None:
    """This member was shown the topic up to this post's time."""
    if seen_at is None:
        return
    with db.session() as s, s.begin():
        r = s.get(Read, (user_id, topic_id))
        if r is None:
            s.add(Read(user_id=user_id, topic_id=topic_id, seen_at=seen_at))
        elif seen_at > r.seen_at:
            r.seen_at = seen_at


def mark_read(db: Any, user_id: int, board_ids: list[int] | None = None) -> None:
    """Everything read: in these boards (a board and the boards in it), or in the whole forum
    (its finer marks are then of no more use, and go)."""
    now = utcnow()
    with db.session() as s, s.begin():
        if board_ids is None:
            m = s.get(Mark, (user_id, WHOLE))
            if m is None:
                s.add(Mark(user_id=user_id, board_id=WHOLE, at=now))
            else:
                m.at = now
            s.execute(delete(Read).where(Read.user_id == user_id))
            s.execute(delete(Mark).where(Mark.user_id == user_id, Mark.board_id != WHOLE))
            return
        _base(s, user_id)
        for bid in board_ids:
            m = s.get(Mark, (user_id, bid))
            if m is None:
                s.add(Mark(user_id=user_id, board_id=bid, at=now))
            else:
                m.at = now


def first_unread(db: Any, user_id: int, t: Topic) -> int | None:
    """The first post of a topic this member has not been shown as it is now (none: they have read it all)."""
    with db.session() as s, s.begin():
        base = _base(s, user_id)
        r = s.get(Read, (user_id, t.id))
        m = s.get(Mark, (user_id, t.board_id))
        seen = max(base, r.seen_at if r else base, m.at if m else base)
        return s.scalar(
            select(Post.id)
            .where(Post.topic_id == t.id, Post.hidden.is_(False), activity() > seen)  # new, or edited since
            .order_by(Post.created_at, Post.id)
            .limit(1)
        )


def forget_member(db: Any, user_id: int) -> None:
    """A member gone: what they read goes too."""
    with db.session() as s, s.begin():
        s.execute(delete(Read).where(Read.user_id == user_id))
        s.execute(delete(Mark).where(Mark.user_id == user_id))
