"""Finding one's way in the forum: a post's own address, the latest activity, the search.

The search uses the application's search index (nest.search) when it has one: every visible
post a document (kind "forum.post", scope "public" or its board's scope), its topic's title
for a title, its words without marks for a body; filled at the first search and kept as posts
come, change, hide or go. Without an index, the words are looked for in the posts themselves.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from markupsafe import Markup, escape
from sqlalchemy import func, or_, select

from nest.text import clip, smileys, smileys_html
from nest_forum.models import Board, Post, State, Topic
from nest_forum.quoting import own_words

KIND = "forum.post"
INDEXED = "search-v1"  # the forum_state key saying the index holds every post (this way)
STEP = 200  # hits an index gives at once
MOST = 1000  # the hits looked through when some of the boards are not the reader's to see
PUBLIC = "public"  # the scope of a public board's posts in the index


@dataclass
class Found:
    post_id: int
    topic: Topic
    board: Board
    author_id: int
    created_at: datetime
    snippet: Markup


def plain(body: str) -> str:
    """A post's words without its marks."""
    try:
        from nest_editor import plain as words  # noqa: PLC0415

        return words(body)
    except ImportError:
        return str(body or "")


def before(db: Any, p: Post, *, own_part: bool = False, hidden: bool = False) -> int:
    """How many posts of its topic stand before one (those everyone sees, and with ``hidden`` the others; ``own_part``: those
    of its part alone)."""
    with db.session() as s:
        return (
            s.scalar(
                select(func.count())
                .select_from(Post)
                .where(
                    Post.topic_id == p.topic_id,
                    *([] if hidden else [Post.hidden.is_(False)]),
                    *([Post.part == p.part] if own_part else []),
                    or_(
                        Post.created_at < p.created_at,
                        (Post.created_at == p.created_at) & (Post.id < p.id),
                    ),
                )
            )
            or 0
        )


def page_of(db: Any, p: Post, per_page: int, *, own_part: bool = False) -> int:
    """The page of its topic a post is on (counting the posts everyone sees; ``own_part``: those of its part alone)."""
    return before(db, p, own_part=own_part) // max(1, per_page) + 1


SHOWS = ("latest", "new", "unanswered", "mine")


def activity(
    db: Any, show: str, *, user_id: int | None, page: int, per_page: int, new_ids: list[int] | None = None,
    without: Collection[int] = (),
) -> tuple[list[tuple[Topic, Board]], int]:
    """The public topics, the newest activity first: all of them (latest), those new to this
    member (new: their ids given), those nobody has answered, those this member wrote in; ``without``: but these boards'."""
    with db.session() as s:
        q = (
            select(Topic, Board)
            .join(Board, Board.id == Topic.board_id)
            .where(Board.scope.is_(None), Topic.hidden.is_(False))
        )
        if without:
            q = q.where(Board.id.not_in(list(without)))
        if show == "new":
            q = q.where(Topic.id.in_(new_ids or [-1]))
        elif show == "unanswered":
            q = q.where(Topic.posts <= 1, Topic.locked.is_(False), Topic.archived.is_(False))
        elif show == "mine":
            q = q.where(
                Topic.id.in_(
                    select(Post.topic_id).where(Post.author_id == (user_id or -1), Post.hidden.is_(False))
                )
            )
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = s.execute(
            q.order_by(Topic.last_post_at.desc()).offset((page - 1) * per_page).limit(per_page)
        ).all()
        return [(t, b) for t, b in rows], total


# --- the index ---------------------------------------------------------------------------


def _documents(s: Any, base: str, post_ids: list[int]) -> tuple[list[Any], list[str]]:
    """The documents of these posts, and the ids of those that should not be found."""
    from nest_search import Document  # noqa: PLC0415

    docs, gone = [], []
    rows = {
        p.id: (p, t, b)
        for p, t, b in s.execute(
            select(Post, Topic, Board)
            .join(Topic, Topic.id == Post.topic_id)
            .join(Board, Board.id == Topic.board_id)
            .where(Post.id.in_(post_ids))
        ).all()
    }
    for pid in post_ids:
        row = rows.get(pid)
        if row is None or row[0].hidden or row[1].hidden:
            gone.append(str(pid))
            continue
        p, t, b = row
        docs.append(
            Document(
                kind=KIND,
                id=str(p.id),
                title=t.title,
                body=own_words(plain(p.body)),  # (what it quotes is found where it was said)
                url=f"{base}/p/{p.id}",
                scope=b.scope or PUBLIC,
            )
        )
    return docs, gone


def index_posts(index: Any, db: Any, base: str, post_ids: list[int]) -> None:
    """Keep these posts in the index as they are now (or out of it: hidden, gone)."""
    if index is None or not post_ids:
        return
    with db.session() as s:
        for at in range(0, len(post_ids), 500):
            docs, gone = _documents(s, base, post_ids[at : at + 500])
            if gone:
                index.remove(KIND, gone)
            if docs:
                index.index(docs)


def index_topic(index: Any, db: Any, base: str, topic_id: int) -> None:
    if index is None:
        return
    with db.session() as s:
        ids = list(s.scalars(select(Post.id).where(Post.topic_id == topic_id)))
    index_posts(index, db, base, ids)


def forget_posts(index: Any, post_ids: list[int]) -> None:
    if index is not None and post_ids:
        index.remove(KIND, [str(i) for i in post_ids])


def posts_in(db: Any, *, topic_id: int | None = None, board_ids: list[int] | None = None) -> list[int]:
    """The ids of a topic's posts, or of the posts in these boards (before they are deleted)."""
    with db.session() as s:
        q = select(Post.id)
        if topic_id is not None:
            q = q.where(Post.topic_id == topic_id)
        else:
            q = q.where(Post.topic_id.in_(select(Topic.id).where(Topic.board_id.in_(board_ids or [-1]))))
        return list(s.scalars(q))


def reindex(index: Any, db: Any, base: str) -> int:
    """The whole forum into the index again; how many posts it holds."""
    if index is None:
        return 0
    index.clear(KIND)
    with db.session() as s:
        ids = list(s.scalars(select(Post.id).order_by(Post.id)))
    index_posts(index, db, base, ids)
    with db.session() as s, s.begin():
        st = s.get(State, INDEXED)
        if st is None:
            s.add(State(key=INDEXED, value="1"))
    return len(ids)


def ensure_indexed(index: Any, db: Any, base: str) -> None:
    """The index filled once (the posts written before it was kept)."""
    if index is None:
        return
    with db.session() as s:
        done = s.get(State, INDEXED) is not None
    if not done:
        reindex(index, db, base)


# --- the search --------------------------------------------------------------------------


def search(
    index: Any, db: Any, base: str, text: str, *, scope: str = PUBLIC, page: int = 1, per_page: int = 20,
    without: Collection[int] = (), faces: bool = False,
) -> tuple[list[Found], int]:
    """The posts these words are in (every word; the last may be the start of one). ``without``: but these
    boards'; then only the MOST best are looked through, and the count is of what may be read. ``faces``: typed faces
    as emoji in the words shown (they are looked for as they were typed)."""
    text = (text or "").strip()[:200]
    if not text:
        return [], 0
    if index is not None:
        ensure_indexed(index, db, base)
        if without:
            hits: list[Any] = []
            while len(hits) < MOST:
                hits += (more := index.query(text, kind=KIND, scope=scope, limit=STEP, offset=len(hits)))
                if len(more) < STEP:
                    break
            snippets = {int(h.id): h.snippet_html() for h in hits if h.id.isdigit()}
            found = [f for f in _rows(db, list(snippets), scope, faces) if f.board.id not in without]
            shown = found[(page - 1) * per_page : page * per_page]
            return [replace_snippet(f, snippets.get(f.post_id), faces) for f in shown], len(found)
        total = index.count(text, kind=KIND, scope=scope)
        hits = index.query(text, kind=KIND, scope=scope, limit=per_page, offset=(page - 1) * per_page)
        snippets = {int(h.id): h.snippet_html() for h in hits if h.id.isdigit()}
        found = _rows(db, list(snippets), scope, faces)
        return [replace_snippet(f, snippets.get(f.post_id), faces) for f in found], total
    return _like(db, text, scope=scope, page=page, per_page=per_page, without=without, faces=faces)


def replace_snippet(f: Found, snippet: Markup | None, faces: bool = False) -> Found:
    if snippet:
        f.snippet = smileys_html(snippet) if faces else snippet
    return f


def _rows(db: Any, post_ids: list[int], scope: str, faces: bool = False) -> list[Found]:
    """The posts found, as they are now (those since hidden or gone left out), in that order."""
    if not post_ids:
        return []
    with db.session() as s:
        q = (
            select(Post, Topic, Board)
            .join(Topic, Topic.id == Post.topic_id)
            .join(Board, Board.id == Topic.board_id)
            .where(Post.id.in_(post_ids), Post.hidden.is_(False), Topic.hidden.is_(False))
        )
        q = q.where(Board.scope.is_(None)) if scope == PUBLIC else q.where(Board.scope == scope)
        rows = {p.id: (p, t, b) for p, t, b in s.execute(q).all()}
    out = []
    for pid in post_ids:
        if pid in rows:
            p, t, b = rows[pid]
            out.append(Found(p.id, t, b, p.author_id, p.created_at, _cut(own_words(plain(p.body)), faces=faces)))
    return out


def _cut(text: str, n: int = 220, *, faces: bool = False) -> Markup:
    text = " ".join((smileys(text) if faces else text).split())
    return escape(text if len(text) <= n else (clip(text, n) if faces else text[:n]).rsplit(" ", 1)[0] + "…")


def _like(
    db: Any, text: str, *, scope: str, page: int, per_page: int, without: Collection[int] = (), faces: bool = False
) -> tuple[list[Found], int]:
    """Without an index: every word in the post or its topic's title (as written: no folding)."""
    words = [w for w in text.lower().split() if w][:8]
    with db.session() as s:
        q = (
            select(Post.id)
            .join(Topic, Topic.id == Post.topic_id)
            .join(Board, Board.id == Topic.board_id)
            .where(Post.hidden.is_(False), Topic.hidden.is_(False))
        )
        q = q.where(Board.scope.is_(None)) if scope == PUBLIC else q.where(Board.scope == scope)
        if without:
            q = q.where(Board.id.not_in(list(without)))
        for w in words:
            like = f"%{w.replace('%', '').replace('_', '')}%"
            q = q.where(or_(func.lower(Post.body).like(like), func.lower(Topic.title).like(like)))
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        ids = list(
            s.scalars(q.order_by(Post.created_at.desc()).offset((page - 1) * per_page).limit(per_page))
        )
    return _rows(db, ids, scope, faces), total


def search_index(request: Any) -> Any:
    """The application's search index, if it has one."""
    try:
        return request.app.state.nest.bindings.get("nest.search")
    except LookupError:
        return None
