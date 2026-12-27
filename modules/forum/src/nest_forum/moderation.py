"""The forum's moderation: a board's own moderators, reports, timed mutes, the edits kept, topics
moved, merged and given a status, boards where only moderators start topics."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select

from nest_forum.community import opening_id
from nest_forum.models import (
    UNNAMED,
    Board,
    Moderator,
    Mute,
    MuteIn,
    Post,
    PostEdit,
    Read,
    Report,
    Thanks,
    Topic,
    utcnow,
)
from nest_forum.service import ForumError

REASON_MAX = 300


# --- who moderates -----------------------------------------------------------------------------


def moderates(db: Any, user: Any, b: Board | None) -> bool:
    """Whether this member moderates this board: the forum's moderators everywhere, a board's own
    in it and in the boards it holds."""
    if user is None:
        return False
    return user.can("forum.moderate") or (b is not None and named(db, user.id, b))


def named(db: Any, user_id: int, b: Board) -> bool:
    """Whether this member is one of the board's own moderators, or of a board it is in."""
    with db.session() as s:
        at: int | None = b.id
        for _ in range(32):  # the board, then those it is in (never a loop)
            if at is None:
                return False
            if s.get(Moderator, (at, user_id)) is not None:
                return True
            up = s.get(Board, at)
            at = up.parent_id if up is not None else None
    return False


def moderated_boards(db: Any, user_id: int) -> list[int]:
    """The boards this member moderates by name (and those in them)."""
    with db.session() as s:
        own = list(s.scalars(select(Moderator.board_id).where(Moderator.user_id == user_id)))
        out, todo = list(own), list(own)
        while todo and len(out) < 10_000:
            todo = [i for i in s.scalars(select(Board.id).where(Board.parent_id.in_(todo))) if i not in out]
            out += todo
        return out


def board_moderators(db: Any, board_id: int) -> list[int]:
    with db.session() as s:
        return list(s.scalars(select(Moderator.user_id).where(Moderator.board_id == board_id)))


def add_moderator(db: Any, board_id: int, user_id: int) -> None:
    with db.session() as s, s.begin():
        if s.get(Moderator, (board_id, user_id)) is None:
            s.add(Moderator(board_id=board_id, user_id=user_id))


def remove_moderator(db: Any, board_id: int, user_id: int) -> None:
    with db.session() as s, s.begin():
        s.execute(delete(Moderator).where(Moderator.board_id == board_id, Moderator.user_id == user_id))


# --- reports -----------------------------------------------------------------------------------


def report(db: Any, post_id: int, reporter_id: int, reason: str = "") -> bool:
    """A member shows a post to the moderators: once per post and member, never one's own, nor the words of
    a thing no member wrote (another module's: its page hides it)."""
    with db.session() as s, s.begin():
        p = s.get(Post, post_id)
        if p is None or p.author_id == reporter_id or (p.part and not p.author_id):
            return False
        if s.scalar(select(Report.id).where(Report.post_id == post_id, Report.reporter_id == reporter_id)):
            return False
        s.add(Report(post_id=post_id, reporter_id=reporter_id, reason=" ".join((reason or "").split())[:REASON_MAX]))
        return True


def open_reports(db: Any, board_ids: list[int] | None = None) -> list[dict[str, Any]]:
    """The posts reported and not yet seen to, the most reported first: each its post, topic,
    board, how many reported it and why (``board_ids``: only those boards'; None: every board)."""
    with db.session() as s:
        q = (
            select(Report.post_id, func.count(), func.min(Report.created_at))
            .where(Report.resolved.is_(False))
            .group_by(Report.post_id)
        )
        rows = s.execute(q).all()
        out = []
        for post_id, n, first in rows:
            p = s.get(Post, post_id)
            t = s.get(Topic, p.topic_id) if p is not None else None
            b = s.get(Board, t.board_id) if t is not None else None
            if b is None or (board_ids is not None and b.id not in board_ids):
                continue
            reasons = [r for r in s.scalars(select(Report.reason).where(
                Report.post_id == post_id, Report.resolved.is_(False), Report.reason != "")).all()]
            out.append({"post": p, "topic": t, "board": b, "count": int(n), "first": first, "reasons": reasons[:10]})
        out.sort(key=lambda r: (-r["count"], r["first"]))
        return out


def count_open(db: Any, board_ids: list[int] | None = None) -> int:
    return len(open_reports(db, board_ids))


def waiting_about(db: Any, user_id: int) -> list[datetime]:
    """reports.waiting: when each report of a member's posts was made, of those no moderator has judged."""
    with db.session() as s:
        ask = select(Report.created_at).join(Post, Post.id == Report.post_id)
        return list(s.scalars(ask.where(Post.author_id == user_id, Report.resolved.is_(False))))


def resolve(db: Any, post_id: int) -> None:
    """A post's reports seen to (the post hidden or kept)."""
    with db.session() as s, s.begin():
        for r in s.scalars(select(Report).where(Report.post_id == post_id, Report.resolved.is_(False))):
            r.resolved = True


# --- mutes -------------------------------------------------------------------------------------


def _mute_key(user_id: int, scope: str) -> tuple[Any, Any]:
    return (MuteIn, (scope, user_id)) if scope else (Mute, user_id)


def muted_until(db: Any, user_id: int, scope: str = "") -> datetime | None:
    """Until when a mute holds this member: one for the whole forum, or (``scope``) one for that part of the site."""
    with db.session() as s:
        m = s.get(*_mute_key(user_id, scope))
        return m.until if m is not None and m.until > utcnow() else None


def mute(db: Any, user_id: int, hours: int, by_id: int | None, reason: str = "", scope: str = "") -> datetime:
    """A member kept from writing for so many hours (a new mute replaces the older); ``scope``: in that
    part of the site alone."""
    if hours <= 0:
        raise ForumError("Choose how long.")
    until, reason = utcnow() + timedelta(hours=int(hours)), " ".join((reason or "").split())[:REASON_MAX]
    with db.session() as s, s.begin():
        m = s.get(*_mute_key(user_id, scope))
        if m is None:
            m = MuteIn(user_id=user_id, scope=scope) if scope else Mute(user_id=user_id)
            s.add(m)
        m.until, m.reason, m.by_id = until, reason, by_id
    return until


def unmute(db: Any, user_id: int, scope: str = "") -> None:
    with db.session() as s, s.begin():
        m = s.get(*_mute_key(user_id, scope))
        if m is not None:
            s.delete(m)


def muted_by(db: Any, user_id: int, scope: str = "") -> int | None:
    """Who gave the mute that holds this member now (in that part of the site); None without one."""
    with db.session() as s:
        m = s.get(*_mute_key(user_id, scope))
        return m.by_id if m is not None and m.until > utcnow() else None


def mutes(db: Any, scopes: Collection[str] | None = ()) -> list[Any]:
    """The mutes that hold now: for the whole forum, or those of these parts of the site alone (None: all)."""
    out: list[Any] = []
    with db.session() as s:
        if not scopes:
            out += s.scalars(select(Mute).where(Mute.until > utcnow()))
        if scopes is None or scopes:
            q = select(MuteIn).where(MuteIn.until > utcnow())
            out += s.scalars(q if scopes is None else q.where(MuteIn.scope.in_(list(scopes))))
    return sorted(out, key=lambda m: m.until)


def hour_choices(text: str) -> list[int]:
    """The mutes a moderator may choose, in hours ("1,24,168"): positive whole numbers, in order."""
    out = []
    for x in str(text or "").split(","):
        try:
            n = int(x.strip())
        except ValueError:
            continue
        if n > 0 and n not in out:
            out.append(n)
    return sorted(out) or [24]


# --- edits kept --------------------------------------------------------------------------------


def keep_edit(db: Any, p: Post, editor_id: int | None) -> None:
    """A post's body as it was, kept before it changes."""
    with db.session() as s, s.begin():
        s.add(PostEdit(post_id=p.id, body=p.body, edited_at=p.edited_at or p.created_at, editor_id=editor_id))


def history(db: Any, post_id: int) -> list[PostEdit]:
    with db.session() as s:
        return list(s.scalars(select(PostEdit).where(PostEdit.post_id == post_id).order_by(PostEdit.id)))


# --- topics: status, moved, merged ---------------------------------------------------------------


def statuses_of(b: Board) -> list[str]:
    return [x.strip() for x in (b.statuses or "").split(",") if x.strip()][:20]


def set_status(db: Any, topic_id: int, status: str) -> Topic | None:
    """A topic's status, one of its board's (empty: none)."""
    with db.session() as s, s.begin():
        t = s.get(Topic, topic_id)
        if t is None:
            return None
        b = s.get(Board, t.board_id)
        status = (status or "").strip()
        if status and status not in statuses_of(b):
            raise ForumError("That status is not one of this board's.")
        t.status = status or None
        return t


def move(db: Any, topic_id: int, board_id: int) -> Topic | None:
    """A topic moved to another board (its status kept only when that board has it)."""
    with db.session() as s, s.begin():
        t = s.get(Topic, topic_id)
        to = s.get(Board, board_id)
        if t is None or to is None:
            return None
        t.board_id = to.id
        if t.status and t.status not in statuses_of(to):
            t.status = None
        return t


def merge(db: Any, topic_id: int, into_id: int) -> Topic | None:
    """A topic's posts moved into another (in their order by time) and the topic gone; the
    other's counts, last post and readers' marks made anew. Where topics gather supporters,
    those of both are the one's, each once."""
    if topic_id == into_id:
        raise ForumError("A topic cannot be merged into itself.")
    with db.session() as s, s.begin():
        t, into = s.get(Topic, topic_id), s.get(Topic, into_id)
        if t is None or into is None:
            return None
        openings = [opening_id(s, t), opening_id(s, into)]
        for p in s.scalars(select(Post).where(Post.topic_id == t.id)):
            p.topic_id = into.id
        s.flush()
        if s.get(Board, into.board_id).support and (opening := opening_id(s, into)) is not None:
            theirs = set(s.scalars(select(Thanks.user_id).where(Thanks.post_id.in_([i for i in openings if i]), Thanks.sign == UNNAMED)))
            have = set(s.scalars(select(Thanks.user_id).where(Thanks.post_id == opening)))
            s.add_all(Thanks(post_id=opening, user_id=i, sign=UNNAMED) for i in theirs - have - {into.author_id})
        visible = select(Post).where(Post.topic_id == into.id, Post.hidden.is_(False))
        into.posts = s.scalar(select(func.count()).select_from(visible.subquery())) or 0
        last = s.scalar(visible.order_by(Post.created_at.desc(), Post.id.desc()).limit(1))
        if last is not None:
            into.last_post_at, into.last_author_id = last.created_at, last.author_id
        s.execute(delete(Read).where(Read.topic_id == t.id))
        s.delete(t)
        s.flush()
        s.expunge(into)
        return into
