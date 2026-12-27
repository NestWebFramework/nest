"""account.join: what an account has in the forum made another's, in the session given (nest_auth.joining).

One who has two accounts has one vote in a poll and one thanks to a post, and none to their own: where both
have it, that of the account that stays holds. What either had read is read; of two mutes, the one that ends later."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from nest_auth import ONE, JoinRefused, move_rows
from sqlalchemy import delete, func, select, update

from nest_forum.community import _drop_avatar
from nest_forum.models import (
    BoardFollow,
    Mark,
    Moderator,
    Mute,
    MuteIn,
    Notice,
    PollVote,
    Post,
    PostEdit,
    Prefs,
    Profile,
    PushEndpoint,
    Read,
    Report,
    Thanks,
    Topic,
    TopicFollow,
)
from nest_forum.notify import RANK


def join(ask: dict[str, Any], db: Any, storage: Any = None) -> Callable[[], None] | None:
    s, old, new = ask["s"], ask["old"], ask["new"]
    if s.scalar(select(func.count()).select_from(Moderator).where(Moderator.user_id.in_([old, new]))):
        raise JoinRefused("entrusted")  # a board is in the care of one of them
    for column in (Post.author_id, Topic.author_id, Topic.last_author_id, PostEdit.editor_id, Notice.user_id, Notice.actor_id,
                   Mute.by_id, MuteIn.by_id):
        s.execute(update(column.class_).where(column == old).values({column: new}).execution_options(synchronize_session=False))
    s.execute(delete(Notice).where(Notice.user_id == new, Notice.actor_id == new))  # nobody is told of their own
    _once(s, new)
    move_rows(s, Thanks.user_id, old, new, Thanks.post_id)
    s.execute(delete(Thanks).where(Thanks.user_id == new, Thanks.post_id.in_(select(Post.id).where(Post.author_id == new))))
    move_rows(s, PollVote.user_id, old, new, PollVote.topic_id)
    move_rows(s, Report.reporter_id, old, new, Report.post_id)
    move_rows(s, TopicFollow.user_id, old, new, TopicFollow.topic_id)
    move_rows(s, BoardFollow.user_id, old, new, BoardFollow.board_id)
    move_rows(s, Read.user_id, old, new, Read.topic_id, later=Read.seen_at)
    move_rows(s, Mark.user_id, old, new, Mark.board_id, later=Mark.at)
    move_rows(s, Mute.user_id, old, new, ONE, later=Mute.until)
    move_rows(s, MuteIn.user_id, old, new, MuteIn.scope, later=MuteIn.until)
    # the browsers told of its notices are signed out with it
    s.execute(delete(PushEndpoint).where(PushEndpoint.user_id == old))
    s.execute(update(Prefs).where(Prefs.user_id == old).values(push=False))
    move_rows(s, Prefs.user_id, old, new, ONE)
    return _profile(s, old, new, db, storage)


def _once(s: Any, user_id: int) -> None:
    """Both were told of the same post: once, for the stronger reason; read, if either read it."""
    first: dict[int, Notice] = {}
    told = select(Notice).where(Notice.user_id == user_id, Notice.kind != "step").order_by(Notice.id)
    for n in s.scalars(told.execution_options(populate_existing=True)).all():  # (moved just now, past the session)
        had = first.setdefault(n.post_id, n)
        if had is n:
            continue
        keep, drop = (n, had) if RANK.get(n.kind, 0) > RANK.get(had.kind, 0) else (had, n)
        keep.read, keep.mailed = had.read or n.read, had.mailed or n.mailed
        first[n.post_id] = keep
        s.delete(drop)
    s.flush()


def _profile(s: Any, old: int, new: int, db: Any, storage: Any) -> Callable[[], None] | None:
    """The line and the picture of the account that stays; the other's where it has none."""
    theirs, mine = s.get(Profile, old), s.get(Profile, new)
    if theirs is None:
        return None
    signature, avatar = theirs.signature, theirs.avatar
    s.delete(theirs)
    if mine is None:
        s.add(Profile(user_id=new, signature=signature, avatar=avatar))
        return None
    left = avatar if mine.avatar and avatar != mine.avatar else ""
    mine.signature, mine.avatar = mine.signature or signature, mine.avatar or avatar
    return (lambda: _drop_avatar(db, storage, left)) if left else None
