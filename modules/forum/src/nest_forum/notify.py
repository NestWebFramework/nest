"""What members are told: topics and boards followed, notices (a reply, a new topic, a quote, a
mention), on the site, on their device (the push module), in a daily mail (the scheduler's job).

A post written tells, once each (the strongest reason kept): those its body mentions (@Name),
those whose posts it quotes (a link to /p/<id>), those following its topic (or, a new topic, its
board). Never its author; never one who may not read its board.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection
from datetime import UTC
from typing import Any

from sqlalchemy import delete, func, or_, select, update

from nest_forum.models import (
    Board,
    BoardFollow,
    Notice,
    Post,
    Prefs,
    PushEndpoint,
    Topic,
    TopicFollow,
    utcnow,
)

log = logging.getLogger("nest.forum")

RANK = {"mention": 3, "quote": 2, "reply": 1, "topic": 1}
NAMED_BY_ONE = 10  # members one post tells of their name, its edits counted
KEEP = 200  # notices kept per member (the oldest read ones go)
MENTION = re.compile(r"(?<![\w@])@([^\W\d_][\w.\-]*(?: [^\W\d_][\w.\-]*){0,2})", re.UNICODE)
QUOTED = re.compile(r"/p/(\d+)")


# --- choices and follows -----------------------------------------------------------------------


def prefs(db: Any, user_id: int) -> Prefs:
    with db.session() as s:
        p = s.get(Prefs, user_id)
        if p is None:
            return Prefs(user_id=user_id, auto_follow=True, email_daily=False, push=False)
        s.expunge(p)
        return p


def save_prefs(db: Any, user_id: int, *, auto_follow: bool, email_daily: bool, push: bool | None = None) -> None:
    with db.session() as s, s.begin():
        p = s.get(Prefs, user_id)
        if p is None:
            p = Prefs(user_id=user_id, push=False)
            s.add(p)
        p.auto_follow, p.email_daily = auto_follow, email_daily
        if push is not None:
            p.push = push


def follows_topic(db: Any, user_id: int, topic_id: int) -> bool:
    with db.session() as s:
        return s.get(TopicFollow, (user_id, topic_id)) is not None


def follows_board(db: Any, user_id: int, board_id: int) -> bool:
    with db.session() as s:
        return s.get(BoardFollow, (user_id, board_id)) is not None


def follow_topic(db: Any, user_id: int, topic_id: int, on: bool = True) -> None:
    with db.session() as s, s.begin():
        row = s.get(TopicFollow, (user_id, topic_id))
        if on and row is None:
            s.add(TopicFollow(user_id=user_id, topic_id=topic_id))
        elif not on and row is not None:
            s.delete(row)


def follow_board(db: Any, user_id: int, board_id: int, on: bool = True) -> None:
    with db.session() as s, s.begin():
        row = s.get(BoardFollow, (user_id, board_id))
        if on and row is None:
            s.add(BoardFollow(user_id=user_id, board_id=board_id))
        elif not on and row is not None:
            s.delete(row)


def followed(db: Any, user_id: int, without: Collection[int] = ()) -> tuple[list[Topic], list[Board]]:
    """The topics and boards a member follows (their settings page), but those of ``without``."""
    shut = list(without) or [-1]
    with db.session() as s:
        topics = list(s.scalars(select(Topic).join(TopicFollow, TopicFollow.topic_id == Topic.id)
                                .where(TopicFollow.user_id == user_id, Topic.board_id.not_in(shut)).order_by(Topic.last_post_at.desc()).limit(200)))
        boards = list(s.scalars(select(Board).join(BoardFollow, BoardFollow.board_id == Board.id)
                                .where(BoardFollow.user_id == user_id, Board.id.not_in(shut)).order_by(Board.title)))
        return topics, boards


def step_told(db: Any, topic_id: int, what: str, *, actor_id: int = 0, may_read: Callable[[int], bool]) -> list[int]:
    """What a topic is about came to a new step (``what``: "module:Word", translated when read): its followers and its
    author are told, but who made the step. On its opening post, for a notice leads to a post."""
    with db.session() as s, s.begin():
        t = s.get(Topic, topic_id)
        post_id = s.scalar(select(func.min(Post.id)).where(Post.topic_id == topic_id)) if t is not None else None
        if post_id is None or t.hidden:
            return []
        whom = {*s.scalars(select(TopicFollow.user_id).where(TopicFollow.topic_id == topic_id)), t.author_id} - {0, actor_id}
        told = sorted(uid for uid in whom if may_read(uid))
        s.add_all(Notice(user_id=uid, kind="step", post_id=post_id, actor_id=actor_id, what=what[:120], created_at=utcnow()) for uid in told)
        return told


# --- a post written ------------------------------------------------------------------------------


def mentioned(text: str, find: Callable[[str], Any]) -> set[int]:
    """The members a text names (@Name, @Two Names, @Three Names Long): the longest name found."""
    out: set[int] = set()
    for m in MENTION.finditer(text or ""):
        words = m.group(1).split(" ")
        for n in range(len(words), 0, -1):
            who = find(" ".join(words[:n]).rstrip(".-"))
            if who is not None:
                out.add(int(who.id))
                break
    return out


def post_written(
    db: Any,
    p: Post,
    t: Topic,
    b: Board,
    *,
    new_topic: bool,
    text: str,
    find: Callable[[str], Any],
    may_read: Callable[[int], bool],
    push: Callable[[int, dict[str, Any]], None] | None = None,
    said: Callable[[str, int], dict[str, str]] | None = None,
    named: Collection[int] | None = None,
) -> dict[int, str]:
    """Whom a new post tells and why ({member: kind}); its author follows its topic (by choice).
    ``text``: its words without marks; ``find``: a member by name; ``may_read``: whether a member
    may read its board; ``push``: a notice sent to a member's devices; ``named``: the members it names, when they are found
    already (naming), in place of ``find``."""
    told: dict[int, str] = {}

    def tell(uid: int, kind: str) -> None:
        if uid == p.author_id:
            return
        if RANK[kind] > RANK.get(told.get(uid, ""), 0):
            told[uid] = kind

    with db.session() as s:
        followers = list(s.scalars(select(TopicFollow.user_id).where(TopicFollow.topic_id == t.id)))
        if new_topic:
            followers += list(s.scalars(select(BoardFollow.user_id).where(BoardFollow.board_id == b.id)))
        quoted = [int(x) for x in QUOTED.findall(p.body or "")][:20]
        authors = list(s.scalars(select(Post.author_id).where(Post.id.in_(quoted)))) if quoted else []
    for uid in followers:
        tell(uid, "topic" if new_topic else "reply")
    for uid in authors:
        tell(uid, "quote")
    for uid in mentioned(text, find) if named is None else named:
        tell(uid, "mention")
    told = {uid: k for uid, k in told.items() if may_read(uid)}
    with db.session() as s, s.begin():
        for uid, kind in told.items():
            s.add(Notice(user_id=uid, kind=kind, post_id=p.id, actor_id=p.author_id, created_at=utcnow()))
        if prefs(db, p.author_id).auto_follow and s.get(TopicFollow, (p.author_id, t.id)) is None:
            s.add(TopicFollow(user_id=p.author_id, topic_id=t.id))
    _pushed(db, p, t, told, push, said)
    return told


def _pushed(db: Any, p: Post, t: Topic, told: dict[int, str], push: Any, said: Any) -> None:
    if push is None or not told:
        return
    wants = _push_wanted(db, list(told))
    for uid, kind in told.items():
        if uid in wants:
            try:
                push(uid, {"kind": kind, "post": p.id, "topic": t.title, **(said(kind, uid) if said else {})})
            except Exception:  # noqa: BLE001 - a device not reached: the notice is kept on the site
                log.warning("forum: a notice not pushed to member %s", uid, exc_info=True)


def name_added(
    db: Any,
    p: Post,
    t: Topic,
    *,
    was: str,
    now: str,
    find: Callable[[str], Any],
    may_read: Callable[[int], bool],
    push: Callable[[int, dict[str, Any]], None] | None = None,
    said: Callable[[str, int], dict[str, str]] | None = None,
    added: Collection[int] | None = None,
) -> list[int]:
    """A post written anew names somebody it did not name before (``was``, ``now``: its words without marks): they are told, as by a new
    post, and once by one post however often it is edited. ``added``: they are found already (naming); then NAMED_BY_ONE at most are ever
    told by one post."""
    if p.hidden or t.hidden:
        return []
    new = mentioned(now, find) - mentioned(was, find) if added is None else set(added)
    named = sorted(uid for uid in new - {p.author_id} if may_read(uid))
    told: list[int] = []
    with db.session() as s, s.begin():
        so_far = 0 if added is None else s.scalar(select(func.count()).select_from(Notice).where(Notice.post_id == p.id, Notice.kind == "mention")) or 0
        for uid in named:
            if added is not None and so_far + len(told) >= NAMED_BY_ONE:
                break
            had = s.scalar(select(Notice).where(Notice.user_id == uid, Notice.post_id == p.id, Notice.kind != "step").limit(1))
            if had is not None and had.kind == "mention":
                continue
            if had is not None:  # told of the post already: now for the stronger reason
                had.kind, had.read, had.created_at = "mention", False, utcnow()
            else:
                s.add(Notice(user_id=uid, kind="mention", post_id=p.id, actor_id=p.author_id, created_at=utcnow()))
            told.append(uid)
    _pushed(db, p, t, dict.fromkeys(told, "mention"), push, said)
    return told


def _push_wanted(db: Any, ids: list[int]) -> set[int]:
    with db.session() as s:
        return set(s.scalars(select(Prefs.user_id).where(Prefs.user_id.in_(ids), Prefs.push.is_(True))))


# --- notices -----------------------------------------------------------------------------------


def _not_by(blocked: Collection[int]) -> list[Any]:
    """But what those members did (a step of what a topic is about stays: it is not said by whoever made it)."""
    return [or_(Notice.actor_id.not_in(list(blocked)), Notice.kind == "step")] if blocked else []


def unread_count(db: Any, user_id: int, without: Collection[int] = (), blocked: Collection[int] = (), *, shown: bool = False) -> int:
    """``without``: but of these boards; ``blocked``: but what these members did; ``shown``: only those ``notices`` would show
    (none of a post or a topic hidden since)."""
    with db.session() as s:
        if shown:
            return s.scalar(_shown(select(func.count()).select_from(Notice), user_id, without, blocked).where(Notice.read.is_(False))) or 0
        q = select(func.count()).select_from(Notice).where(Notice.user_id == user_id, Notice.read.is_(False), *_not_by(blocked))
        if without:  # (nothing is told of the boards they may read no more)
            q = q.join(Post, Post.id == Notice.post_id).join(Topic, Topic.id == Post.topic_id).where(Topic.board_id.not_in(list(without)))
        return s.scalar(q) or 0


def _shown(q: Any, user_id: int, without: Collection[int], blocked: Collection[int]) -> Any:
    """A member's notices whose post is still there for them."""
    return (
        q.join(Post, Post.id == Notice.post_id).join(Topic, Topic.id == Post.topic_id)
        .where(Notice.user_id == user_id, Post.hidden.is_(False), Topic.hidden.is_(False), Topic.board_id.not_in(list(without) or [-1]), *_not_by(blocked))
    )


def notices(db: Any, user_id: int, limit: int = 60, without: Collection[int] = (), blocked: Collection[int] = ()) -> list[tuple[Notice, Post, Topic]]:
    """``without``, ``blocked``: as in unread_count."""
    with db.session() as s:
        rows = s.execute(
            _shown(select(Notice, Post, Topic), user_id, without, blocked)
            .order_by(Notice.created_at.desc(), Notice.id.desc()).limit(limit)
        ).all()
        return [(n, p, t) for n, p, t in rows]


def mark_read(db: Any, user_id: int, notice_id: int | None = None, *, until: Any = None) -> None:
    """A member's notices read (one, or all; ``until``: those told until then); beyond KEEP, the oldest read ones go."""
    with db.session() as s, s.begin():
        q = update(Notice).where(Notice.user_id == user_id)
        if until is not None:
            q = q.where(Notice.created_at <= until, Notice.read.is_(False))
        if notice_id is not None:
            q = q.where(Notice.id == notice_id)
        s.execute(q.values(read=True))
        old = list(s.scalars(select(Notice.id).where(Notice.user_id == user_id)
                             .order_by(Notice.created_at.desc(), Notice.id.desc()).offset(KEEP)))
        if old:
            s.execute(delete(Notice).where(Notice.id.in_(old), Notice.read.is_(True)))


def read_post(db: Any, user_id: int, post_ids: list[int]) -> None:
    """A member saw these posts (their topic's page): their notices read."""
    if post_ids:
        with db.session() as s, s.begin():
            s.execute(update(Notice).where(Notice.user_id == user_id, Notice.post_id.in_(post_ids)).values(read=True))


# --- push --------------------------------------------------------------------------------------


ENDPOINTS_MOST = 10  # a member's browsers told of their notices: past it, the oldest goes


def add_endpoint(db: Any, user_id: int, endpoint: str) -> None:
    """A member's browser told of their notices from now on (again: the latest of them)."""
    endpoint = str(endpoint or "")[:1000]
    if not endpoint.startswith("https://"):
        return
    with db.session() as s, s.begin():
        # (one there already is put in anew: now of this member, and the latest registered)
        s.execute(delete(PushEndpoint).where(PushEndpoint.endpoint == endpoint))
        s.add(PushEndpoint(user_id=user_id, endpoint=endpoint))
        s.flush()
        old = s.scalars(select(PushEndpoint.id).where(PushEndpoint.user_id == user_id)
                        .order_by(PushEndpoint.id.desc()).offset(ENDPOINTS_MOST)).all()
        if old:
            s.execute(delete(PushEndpoint).where(PushEndpoint.id.in_(old)))
        for p in [s.get(Prefs, user_id)]:
            if p is None:
                s.add(Prefs(user_id=user_id, auto_follow=True, email_daily=False, push=True))
            else:
                p.push = True


def remove_endpoint(db: Any, user_id: int, endpoint: str) -> None:
    with db.session() as s, s.begin():
        s.execute(delete(PushEndpoint).where(PushEndpoint.user_id == user_id, PushEndpoint.endpoint == endpoint))
        if not s.scalar(select(func.count()).select_from(PushEndpoint).where(PushEndpoint.user_id == user_id)):
            p = s.get(Prefs, user_id)
            if p is not None:
                p.push = False


def endpoints(db: Any, user_id: int) -> list[str]:
    with db.session() as s:
        return list(s.scalars(select(PushEndpoint.endpoint).where(PushEndpoint.user_id == user_id)))


# --- the daily mail ----------------------------------------------------------------------------


def daily(db: Any, *, emails: Callable[[list[int]], dict[int, str]], send: Callable[[str, str, str], bool],
          words: Callable[[int, list[tuple[Notice, Post, Topic]]], tuple[str, str]],
          without: Callable[[int], Collection[int]] = lambda _uid: (),
          blocked: Callable[[int], Collection[int]] = lambda _uid: ()) -> int:
    """The day's mail to each member who asked for it: their notices not yet read nor mailed, in
    one message (``words``: its subject and text; ``without``: the boards one may not read; ``blocked``: whom
    they blocked); how many were sent."""
    with db.session() as s:
        wanting = list(s.scalars(select(Prefs.user_id).where(Prefs.email_daily.is_(True))))
    if not wanting:
        return 0
    with db.session() as s:
        waiting = {uid for uid in s.scalars(select(Notice.user_id).where(
            Notice.user_id.in_(wanting), Notice.read.is_(False), Notice.mailed.is_(False)).distinct())}
    sent = 0
    addresses = emails(sorted(waiting))
    for uid in sorted(waiting):
        rows = [r for r in notices(db, uid, without=without(uid), blocked=blocked(uid)) if not r[0].read and not r[0].mailed]
        if not rows or not addresses.get(uid):
            continue
        subject, text = words(uid, rows)
        if send(addresses[uid], subject, text):
            sent += 1
            with db.session() as s, s.begin():
                s.execute(update(Notice).where(Notice.id.in_([n.id for n, _p, _t in rows])).values(mailed=True))
    return sent


def utc(when: Any) -> Any:
    return when.replace(tzinfo=UTC)
