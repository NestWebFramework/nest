"""What a member leaves in the forum besides their posts, and where it goes: at "all I wrote deleted" (``leave``), when their
account ends (``gone``), and with the days (``tidy``); and the copy of it all (``copy``). The posts are ``service.erase``'s."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update

from nest_forum.models import (
    UNNAMED,
    Board,
    BoardFollow,
    Mark,
    Moderator,
    Mute,
    MuteIn,
    Notice,
    Poll,
    PollOption,
    PollVote,
    Post,
    PostEdit,
    PostImage,
    Prefs,
    Profile,
    PushEndpoint,
    Read,
    Report,
    Thanks,
    Topic,
    TopicFollow,
    utcnow,
)


def _set(s: Any, column: Any, was: int, value: Any) -> None:
    s.execute(update(column.class_).where(column == was).values({column: value}).execution_options(synchronize_session=False))


def leave(s: Any, user_id: int) -> None:
    """In a session: their votes, thanks, follows, notices, what they had read, the line under their posts, and the reports
    they sent. One no moderator has judged yet stays to be judged, without who sent it."""
    for column in (PollVote.user_id, Thanks.user_id, TopicFollow.user_id, BoardFollow.user_id, Notice.user_id, Read.user_id, Mark.user_id):
        s.execute(delete(column.class_).where(column == user_id))
    s.execute(delete(Report).where(Report.reporter_id == user_id, Report.resolved.is_(True)))
    _set(s, Report.reporter_id, user_id, 0)
    s.execute(update(Profile).where(Profile.user_id == user_id).values(signature=""))


def gone(db: Any, user_id: int) -> None:
    """Their account ended: nothing kept of it but the posts, if whoever ended it did not delete them."""
    with db.session() as s, s.begin():
        leave(s, user_id)
        for column in (Prefs.user_id, PushEndpoint.user_id, Mute.user_id, MuteIn.user_id, Moderator.user_id):
            s.execute(delete(column.class_).where(column == user_id))
        for column in (Mute.by_id, MuteIn.by_id, PostEdit.editor_id):
            _set(s, column, user_id, None)
        _set(s, Notice.actor_id, user_id, 0)


def tidy(db: Any, now: datetime | None = None) -> int:
    """The mutes that ended, with their reasons, and the judged reports whose sender is gone. How many went."""
    now = now or utcnow()
    with db.session() as s, s.begin():
        n = sum(s.execute(delete(table).where(table.until <= now)).rowcount for table in (Mute, MuteIn))
        return n + s.execute(delete(Report).where(Report.reporter_id == 0, Report.resolved.is_(True))).rowcount


def _at(when: datetime | None) -> str | None:
    return when.isoformat(timespec="seconds") + "Z" if when else None


def copy(db: Any, user_id: int, base: str = "") -> dict[str, Any]:
    """account.export: all of theirs in the forum. Of what others did (the reports about them) nothing is said here."""
    with db.session() as s:
        posts = s.execute(select(Post, Topic).join(Topic, Topic.id == Post.topic_id).where(Post.author_id == user_id).order_by(Post.id)).all()
        ids = select(Post.id).where(Post.author_id == user_id)
        edits: dict[int, list[Any]] = {}
        for e in s.scalars(select(PostEdit).where(PostEdit.post_id.in_(ids)).order_by(PostEdit.id)):
            edits.setdefault(e.post_id, []).append({"until": _at(e.edited_at), "text": e.body})
        pictures: dict[int, list[str]] = {}
        for i in s.scalars(select(PostImage).where(PostImage.post_id.in_(ids)).order_by(PostImage.id)):
            pictures.setdefault(i.post_id, []).append(i.key)
        titles = select(Topic.title, Topic.id)
        mutes = [*s.scalars(select(Mute).where(Mute.user_id == user_id)), *s.scalars(select(MuteIn).where(MuteIn.user_id == user_id))]
        prefs, profile = s.get(Prefs, user_id), s.get(Profile, user_id)
        topics = s.scalars(select(Topic).where(Topic.author_id == user_id).order_by(Topic.id)).all()
        polls = {p.topic_id: p.question for p in s.scalars(select(Poll).where(Poll.topic_id.in_([t.id for t in topics] or [-1])))}
        votes = select(Poll.question, PollOption.text).select_from(PollVote).join(Poll, Poll.topic_id == PollVote.topic_id)
        votes = votes.join(PollOption, PollOption.id == PollVote.option_id).where(PollVote.user_id == user_id)
        thanked = select(Post.id, Topic.title, Thanks.sign, Thanks.at).select_from(Thanks).join(Post, Post.id == Thanks.post_id).join(Topic, Topic.id == Post.topic_id)
        put = s.execute(thanked.where(Thanks.user_id == user_id).order_by(Post.id)).all()
        return {
            "topics": [{"id": t.id, "title": t.title, "at": _at(t.created_at), **({"poll": polls[t.id]} if t.id in polls else {})} for t in topics],
            "posts": [
                {"address": f"{base}/p/{p.id}", "topic": t.title, "at": _at(p.created_at), "edited": _at(p.edited_at), "hidden": p.hidden,
                 "text": p.body, "earlier": edits.get(p.id, []), "pictures": pictures.get(p.id, [])}
                for p, t in posts
            ],
            "votes": [{"poll": q, "choice": c} for q, c in s.execute(votes)],
            "supported": [{"address": f"{base}/p/{n}", "topic": t} for n, t, sign, _when in put if sign == UNNAMED],
            **({"signs": [{"address": f"{base}/p/{n}", "topic": t, "sign": sign, "at": _at(when)} for n, t, sign, when in put if sign != UNNAMED]} if any(x[2] != UNNAMED for x in put) else {}),
            "follows": {
                "topics": [t for t, _ in s.execute(titles.join(TopicFollow, TopicFollow.topic_id == Topic.id).where(TopicFollow.user_id == user_id))],
                "boards": list(s.scalars(select(Board.title).join(BoardFollow, BoardFollow.board_id == Board.id).where(BoardFollow.user_id == user_id))),
            },
            "read": [
                {"topic": t, "until": _at(at)}
                for t, at in s.execute(select(Topic.title, Read.seen_at).join(Read, Read.topic_id == Topic.id).where(Read.user_id == user_id))
            ],
            "notices": [
                {"kind": n.kind, "at": _at(n.created_at), "address": f"{base}/p/{n.post_id}", "read": n.read}
                for n in s.scalars(select(Notice).where(Notice.user_id == user_id).order_by(Notice.id))
            ],
            "reports_sent": [
                {"address": f"{base}/p/{r.post_id}", "reason": r.reason, "at": _at(r.created_at), "judged": r.resolved}
                for r in s.scalars(select(Report).where(Report.reporter_id == user_id).order_by(Report.id))
            ],
            "kept_from_writing": [{"until": _at(m.until), "reason": m.reason, "where": getattr(m, "scope", "")} for m in mutes],
            "moderates": list(s.scalars(select(Board.title).join(Moderator, Moderator.board_id == Board.id).where(Moderator.user_id == user_id))),
            "choices": {"follow_what_i_write_in": prefs.auto_follow, "daily_mail": prefs.email_daily, "on_the_device": prefs.push} if prefs else {},
            "signature": profile.signature if profile else "",
        }
