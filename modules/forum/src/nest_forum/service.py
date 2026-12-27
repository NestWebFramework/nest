"""What the forum does with its records, apart from HTTP."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from nest_auth import hold_account
from sqlalchemy import delete, func, select

from nest.text import slugify
from nest_forum.models import (
    UNNAMED,
    Board,
    Notice,
    Poll,
    PollOption,
    PollVote,
    Post,
    PostEdit,
    PostImage,
    Report,
    Thanks,
    Topic,
    utcnow,
)

MAX_BODY = 20000


class ForumError(ValueError):
    def __init__(self, message: str, **params: object):
        self.message, self.params = message, params
        super().__init__(message.format(**params) if params else message)


@dataclass
class BoardRow:
    board: Board
    topics: int
    posts: int
    last: Topic | None
    ids: list[int] | None = None  # the board and the boards in it (of its kind)


def ensure_board(
    db: Any,
    title: str,
    *,
    slug: str = "",
    description: str = "",
    position: int | None = None,
    scope: str | None = None,
    parent: Board | None = None,
    group: str | None = None,
    statuses: str | None = None,
    notice: str | None = None,
    support: bool | None = None,
    owner: str | None = None,
) -> Board:
    """The board of this slug (or, with a scope and no parent, the scope's own board), made
    if missing. A board made in another (``parent``) takes its scope. ``group``, ``statuses``,
    ``notice`` and ``support`` as in update_board: None leaves them as they are; ``owner``: see nest_forum.talk."""
    slug = slugify(slug or title)
    if parent is not None:
        scope = parent.scope
    with db.session() as s, s.begin():
        if scope and parent is None:
            b = s.scalar(select(Board).where(Board.scope == scope, Board.parent_id.is_(None)))
        else:
            b = s.scalar(select(Board).where(Board.slug == slug))
        if b is None:
            taken = s.scalar(select(func.count()).select_from(Board).where(Board.slug == slug))
            if taken:  # a scoped board's slug never takes another's
                slug = f"{slug}-{s.scalar(select(func.max(Board.id))) or 0}"
            count = s.scalar(select(func.count()).select_from(Board)) or 0
            b = Board(
                slug=slug,
                title=title,
                position=count if position is None else position,
                scope=scope or None,
                parent_id=parent.id if parent is not None else None,
            )
            s.add(b)
        b.title, b.description = title, description or b.description
        _choices(b, group=group, statuses=statuses, notice=notice, support=support)
        if owner is not None:
            b.owner = owner[:60]
        s.flush()
        return b


def _choices(b: Board, *, group: str | None, statuses: str | None, notice: str | None, support: bool | None) -> None:
    if group is not None:  # one of the application's groups, by its key; "": none
        b.group_key = group[:60]
    if statuses is not None:  # the states its topics may be given, separated by commas
        b.statuses = ",".join(x.strip()[:60] for x in statuses.split(",") if x.strip())[:500]
    if notice is not None:  # a line above the form for a new topic
        b.notice = " ".join(notice.split())[:500]
    if support is not None:  # whether its topics gather supporters
        b.support = support


def boards(
    db: Any, *, scoped: bool = False, parent_id: int | None = None, group: str | None = None
) -> list[BoardRow]:
    """The forum's own public boards (the index: not those another module shows on pages of
    its own), or those in one ``group``; the boards in a
    board (``parent_id``); with scoped, every board (the admin panel)."""
    with db.session() as s:
        q = select(Board).order_by(Board.position, Board.title)
        if parent_id is not None:
            q = q.where(Board.parent_id == parent_id)
        elif not scoped:
            q = q.where(Board.scope.is_(None), Board.parent_id.is_(None), Board.owner == "")
            if group is not None:
                q = q.where(Board.group_key == group)
        rows = list(s.scalars(q))
        stats = dict(
            (b, (t, p))
            for b, t, p in s.execute(
                select(Topic.board_id, func.count(), func.coalesce(func.sum(Topic.posts), 0))
                .where(Topic.hidden.is_(False))
                .group_by(Topic.board_id)
            ).all()
        )
        # a board counts the boards in it, to any depth (of its own kind: a public board never
        # shows what a scoped one under it holds), and its latest is theirs when newer
        every = list(s.execute(select(Board.id, Board.parent_id, Board.scope)).all())
        children: dict[int, list[tuple[int, Any]]] = {}
        for bid, parent, scope in every:
            if parent is not None:
                children.setdefault(parent, []).append((bid, scope))

        def tree(b: Board) -> list[int]:
            ids, stack, seen = [b.id], [b.id], {b.id}
            while stack:
                for cid, scope in children.get(stack.pop(), []):
                    if cid not in seen and scope == b.scope:
                        seen.add(cid)
                        ids.append(cid)
                        stack.append(cid)
            return ids

        out = []
        for b in rows:
            ids = tree(b)
            last = s.scalar(
                select(Topic)
                .where(Topic.board_id.in_(ids), Topic.hidden.is_(False))
                .order_by(Topic.last_post_at.desc())
                .limit(1)
            )
            topics = sum(stats.get(i, (0, 0))[0] for i in ids)
            posts = sum(int(stats.get(i, (0, 0))[1]) for i in ids)
            out.append(BoardRow(b, topics, posts, last, ids))
        return out


def trail(db: Any, b: Board) -> list[Board]:
    """The boards a board is in, the outermost first (for the way back up)."""
    out: list[Board] = []
    with db.session() as s:
        at = b.parent_id
        while at is not None and len(out) < 32:  # never a loop
            parent = s.get(Board, at)
            if parent is None:
                break
            out.insert(0, parent)
            at = parent.parent_id
        s.expunge_all()
    return out


def board(db: Any, slug: str) -> Board | None:
    with db.session() as s:
        return s.scalar(select(Board).where(Board.slug == slug))


def supporters_of(topic: Any = Topic) -> Any:
    """How many support a topic (a subquery): who thanked its opening post, its author's first."""
    opening = (
        select(func.min(Post.id))
        .where(Post.topic_id == topic.id, Post.author_id == topic.author_id)
        .correlate(topic)
        .scalar_subquery()
    )
    return select(func.count()).select_from(Thanks).where(Thanks.post_id == opening, Thanks.sign == UNNAMED).correlate(topic).scalar_subquery()


def topics(
    db: Any,
    board_id: int,
    *,
    page: int,
    per_page: int,
    include_hidden: bool = False,
    archived: bool = False,
    status: str | None = None,
    by_support: bool = False,
) -> tuple[list[Topic], int]:
    with db.session() as s:
        q = select(Topic).where(Topic.board_id == board_id)
        q = q.where(Topic.archived.is_(archived))  # the open topics, or those put away
        if status:  # those of one status (a board's own: received, done...)
            q = q.where(Topic.status == status)
        if not include_hidden:
            q = q.where(Topic.hidden.is_(False))
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = s.scalars(
            q.order_by(Topic.pinned.desc(), *([supporters_of().desc()] if by_support else []), Topic.last_post_at.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        return list(rows), total


def topic(db: Any, topic_id: int) -> Topic | None:
    with db.session() as s:
        return s.get(Topic, topic_id)


def posts(
    db: Any, topic_id: int, *, page: int, per_page: int, include_hidden: bool = False, part: str | None = None
) -> tuple[list[Post], int]:
    """A page of a topic's posts, and how many there are; ``part``: of one part alone (Post.part)."""
    with db.session() as s:
        q = select(Post).where(Post.topic_id == topic_id)
        if part is not None:
            q = q.where(Post.part == part)
        if not include_hidden:
            q = q.where(Post.hidden.is_(False))
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = s.scalars(
            q.order_by(Post.created_at, Post.id).offset((page - 1) * per_page).limit(per_page)
        )
        return list(rows), total


def post(db: Any, post_id: int) -> Post | None:
    with db.session() as s:
        return s.get(Post, post_id)


def _check_body(body: str) -> str:
    body = (body or "").strip()
    if not body:
        raise ForumError("Write something first.")
    if len(body) > MAX_BODY:
        raise ForumError("A post has at most {n} characters.", n=MAX_BODY)
    return body


def _too_many(s: Any, author_id: int, most: int) -> None:
    since = utcnow() - timedelta(minutes=1)
    if (s.scalar(select(func.count()).select_from(Post).where(Post.author_id == author_id, Post.created_at > since)) or 0) >= most:
        raise ForumError("Slow down a little; try again in a minute.")


def not_too_many(db: Any, author_id: int, most: int) -> None:
    """ForumError when a member has already written so many posts in the last minute. (Asked before the rest is looked at;
    the count that holds is the one made as the post is written: ``per_minute``.)"""
    with db.session() as s:
        _too_many(s, author_id, most)


def _in_turn(s: Any, author_id: int, most: int) -> None:
    """The same, counted in the step the post is written in, so that several sent at once do not pass it together: the member's
    row is written as it is, and so it is locked (on SQLite one writes at a time)."""
    hold_account(s, author_id, first=True)
    _too_many(s, author_id, most)


def start_topic(db: Any, b: Board, author_id: int, title: str, body: str, *, part: str = "", per_minute: int | None = None) -> tuple[Topic, Post]:
    """``per_minute``: so many posts a member may write in a minute, this one among them (None: no limit)."""
    title = (title or "").strip()
    if not title:
        raise ForumError("A topic needs a title.")
    if len(title) > 200:
        raise ForumError("A title has at most {n} characters.", n=200)
    if b.locked or archived_in(db, b):
        raise ForumError("This board is closed.")
    body = _check_body(body)
    with db.session() as s, s.begin():
        if per_minute is not None:
            _in_turn(s, author_id, per_minute)
        now = utcnow()
        t = Topic(
            board_id=b.id,
            slug=slugify(title, max_length=180),
            title=title,
            author_id=author_id,
            created_at=now,
            last_post_at=now,
            last_author_id=author_id,
            posts=1,
        )
        s.add(t)
        s.flush()
        p = Post(topic_id=t.id, author_id=author_id, body=body, created_at=now, part=part)
        s.add(p)
        s.flush()
        return t, p


def reply(db: Any, topic_id: int, author_id: int, body: str, *, part: str = "", per_minute: int | None = None) -> Post:
    """``per_minute``: as in start_topic."""
    body = _check_body(body)
    with db.session() as s, s.begin():
        if per_minute is not None:
            _in_turn(s, author_id, per_minute)
        now = utcnow()
        t = s.get(Topic, topic_id)
        if t is None or t.hidden:
            raise ForumError("This topic no longer exists.")
        if t.locked or t.archived:
            raise ForumError("This topic is closed.")
        p = Post(topic_id=t.id, author_id=author_id, body=body, created_at=now, part=part)
        s.add(p)
        t.posts += 1
        t.last_post_at, t.last_author_id = now, author_id
        s.flush()
        return p


def activity() -> Any:
    """When a post was last written: its edit, else its making."""
    return func.coalesce(Post.edited_at, Post.created_at)


def newest_post(db: Any, topic_id: int) -> Post | None:
    """The post of a topic written or edited last (what "Latest" leads to)."""
    with db.session() as s:
        return s.scalar(select(Post).where(Post.topic_id == topic_id, Post.hidden.is_(False))
                        .order_by(activity().desc(), Post.id.desc()).limit(1))


def edit(db: Any, post_id: int, body: str, by: int | None = None) -> Post:
    """A post's new words: its topic's latest activity, up to the outermost board (a reply is not the
    only news: an announcement rewritten is one too). A hidden post's edit is told nowhere."""
    body = _check_body(body)
    with db.session() as s, s.begin():
        p = s.get(Post, post_id)
        if p is None:
            raise ForumError("This post no longer exists.")
        t = s.get(Topic, p.topic_id)
        if t is not None and t.archived:
            raise ForumError("This topic is closed.")
        p.body, p.edited_at = body, utcnow()
        if t is not None and not p.hidden:
            t.last_post_at, t.last_author_id = p.edited_at, by or p.author_id
        return p


def may_edit(p: Post, user: Any, minutes: int, moderating: bool | None = None) -> bool:
    """An author, for a while; a moderator (``moderating``: of its board, as the page knows it)."""
    if user is None:
        return False
    if user.can("forum.moderate") if moderating is None else moderating:
        return True
    return p.author_id == user.id and utcnow() - p.created_at < timedelta(minutes=minutes)


TOPIC_ACTIONS = {
    "pin": ("pinned", True),
    "unpin": ("pinned", False),
    "lock": ("locked", True),
    "unlock": ("locked", False),
    "hide": ("hidden", True),
    "show": ("hidden", False),
    "archive": ("archived", True),
    "unarchive": ("archived", False),
}


def moderate_topic(db: Any, topic_id: int, action: str) -> Topic | None:
    if action not in TOPIC_ACTIONS:
        raise ForumError("Unknown action.")
    with db.session() as s, s.begin():
        t = s.get(Topic, topic_id)
        if t is not None:
            setattr(t, *TOPIC_ACTIONS[action])
        return t


def hide_post(db: Any, post_id: int, hidden: bool = True) -> Post | None:
    with db.session() as s, s.begin():
        p = s.get(Post, post_id)
        if p is not None and p.hidden != hidden:
            p.hidden = hidden
            t = s.get(Topic, p.topic_id)
            t.posts += -1 if hidden else 1
        return p


def count_view(db: Any, topic_id: int) -> None:
    with db.session() as s, s.begin():
        t = s.get(Topic, topic_id)
        if t is not None:
            t.views += 1


def board_by_id(db: Any, board_id: int) -> Board | None:
    with db.session() as s:
        return s.get(Board, board_id)


def archived_in(db: Any, b: Board) -> bool:
    """Whether a board is put away, itself or with a board it is in (then it is too)."""
    return bool(b.archived) or any(p.archived for p in trail(db, b))


def _subtree(s: Any, board_id: int) -> list[int]:
    """A board and every board in it, to any depth."""
    out, todo = [board_id], [board_id]
    while todo and len(out) < 100_000:
        todo = list(s.scalars(select(Board.id).where(Board.parent_id.in_(todo))))
        todo = [i for i in todo if i not in out]  # never a loop
        out += todo
    return out


def subtree(db: Any, board_id: int) -> list[int]:
    """A board and every board in it, to any depth."""
    with db.session() as s:
        return _subtree(s, board_id)


def reach(db: Any, board_id: int) -> dict[str, int]:
    """What deleting a board removes: its boards (itself too), their topics and posts."""
    with db.session() as s:
        ids = _subtree(s, board_id)
        topics = select(Topic.id).where(Topic.board_id.in_(ids))
        return {
            "boards": len(ids),
            "topics": s.scalar(select(func.count()).select_from(topics.subquery())) or 0,
            "posts": s.scalar(
                select(func.count()).select_from(Post).where(Post.topic_id.in_(topics))
            )
            or 0,
        }


def archive_board(db: Any, board_id: int, archived: bool = True) -> Board | None:
    """Put a board away (or back): what is in it goes with it, as it is in it."""
    with db.session() as s, s.begin():
        b = s.get(Board, board_id)
        if b is not None:
            b.archived = archived
        return b


def update_board(
    db: Any, board_id: int, *, title: str, description: str, position: int | None = None,
    staff_topics: bool | None = None, statuses: str | None = None, group: str | None = None,
    notice: str | None = None, support: bool | None = None,
) -> Board | None:
    with db.session() as s, s.begin():
        b = s.get(Board, board_id)
        if b is not None:
            b.title, b.description = title, description
            if position is not None:
                b.position = position
            if staff_topics is not None:  # only its moderators start topics (announcements)
                b.staff_topics = staff_topics
            _choices(b, group=group, statuses=statuses, notice=notice, support=support)
        return b


def delete_board(db: Any, board_id: int) -> dict[str, int]:
    """Delete a board with every board in it, their topics and their posts (not left to
    the database's cascades, which SQLite keeps only when told to)."""
    counts = reach(db, board_id)
    with db.session() as s, s.begin():
        ids = _subtree(s, board_id)
        topics = select(Topic.id).where(Topic.board_id.in_(ids))
        s.execute(delete(Post).where(Post.topic_id.in_(topics)))
        s.execute(delete(Topic).where(Topic.board_id.in_(ids)))
        for i in reversed(ids):  # the innermost first
            s.execute(delete(Board).where(Board.id == i))
    return counts


def delete_topic(db: Any, topic_id: int) -> Topic | None:
    """Delete a topic and its posts; the topic as it was (for where to go next)."""
    with db.session() as s, s.begin():
        t = s.get(Topic, topic_id)
        if t is not None:
            s.execute(delete(Post).where(Post.topic_id == topic_id))
            s.delete(t)
            s.flush()
            s.expunge(t)
        return t


def _delete_posts(s: Any, ids: list[int]) -> None:
    for table in (PostImage, PostEdit, Report, Notice, Thanks):
        s.execute(delete(table).where(table.post_id.in_(ids)))
    s.execute(delete(Post).where(Post.id.in_(ids)))


def _counted_again(s: Any, t: Topic) -> Post | None:
    """How many posts a topic has and which is its last, after some were deleted; None: there is none left."""
    last = s.scalar(select(Post).where(Post.topic_id == t.id).order_by(Post.hidden, Post.created_at.desc()).limit(1))
    if last is not None:
        t.posts = s.scalar(select(func.count()).select_from(Post).where(Post.topic_id == t.id, Post.hidden.is_(False)))
        t.last_post_at, t.last_author_id = last.edited_at or last.created_at, last.author_id
    return last


def take_away(s: Any, ids: list[int]) -> None:
    """These posts deleted, in the session given (they have no pictures, and each topic keeps others)."""
    topics = list(s.scalars(select(Topic).where(Topic.id.in_(select(Post.topic_id).where(Post.id.in_(ids))))))
    _delete_posts(s, ids)
    for t in topics:
        _counted_again(s, t)


def erase(db: Any, user_id: int, title: str) -> tuple[list[int], list[str]]:
    """All a member wrote, on every board: their posts, those posts' earlier versions and pictures, and what else they
    left (leaving.leave: votes, thanks, follows, notices, reports). A
    topic of theirs nobody else wrote in goes whole; one with others' replies keeps those under ``title``,
    with neither their poll nor their name. The posts' ids and the pictures' keys, for whoever keeps a
    search index and the files (``nest_forum.erase`` does all of it)."""
    from nest_forum import leaving  # noqa: PLC0415

    with db.session() as s, s.begin():
        leaving.leave(s, user_id)
        mine = {i: t for i, t in s.execute(select(Post.id, Post.topic_id).where(Post.author_id == user_id))}
        started = set(s.scalars(select(Topic.id).where(Topic.author_id == user_id)))
        ids, keys = list(mine), []
        for at in range(0, len(ids), 500):  # (a database takes so many values in one question)
            some = ids[at : at + 500]
            keys += s.scalars(select(PostImage.key).where(PostImage.post_id.in_(some)))
            _delete_posts(s, some)
        for topic_id in started | set(mine.values()):
            t = s.get(Topic, topic_id)
            if t is None:
                continue
            last = _counted_again(s, t)
            if topic_id in started:
                options = select(Poll.topic_id).where(Poll.topic_id == topic_id)
                s.execute(delete(PollVote).where(PollVote.topic_id.in_(options)))
                s.execute(delete(PollOption).where(PollOption.topic_id.in_(options)))
                s.execute(delete(Poll).where(Poll.topic_id == topic_id))
            if last is None:
                s.delete(t)
                continue
            if topic_id in started:
                t.title, t.slug, t.author_id = title[:200], slugify(title, max_length=180), 0
        keys = [k for k in dict.fromkeys(keys) if not s.scalar(select(PostImage.id).where(PostImage.key == k).limit(1))]
    return ids, keys


def latest_topics(
    db: Any, n: int = 5, *, group: str | None = None, without: Collection[int] = ()
) -> list[tuple[Topic, Board]]:
    """The public topics with the newest replies (none of a private, archived or hidden
    board or topic): what the forum's block shows anywhere on the site. ``group``: of the
    boards in one of the application's groups, and in them; ``without``: but these boards'."""
    with db.session() as s:
        within = [Topic.board_id.not_in(list(without))] if without else []
        if group is not None:
            tops = s.scalars(select(Board.id).where(Board.group_key == group, Board.parent_id.is_(None), Board.scope.is_(None)))
            within += [Topic.board_id.in_([i for top in tops.all() for i in _subtree(s, top)])]
        rows = s.execute(
            select(Topic, Board)
            .join(Board, Board.id == Topic.board_id)
            .where(
                Board.scope.is_(None),
                Board.archived.is_(False),
                Topic.hidden.is_(False),
                Topic.archived.is_(False),
                *within,
            )
            .order_by(Topic.last_post_at.desc())
            .limit(max(1, min(n, 20)))
        ).all()
        return [(t, b) for t, b in rows]
