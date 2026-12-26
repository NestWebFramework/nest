"""The discussion of another module's thing (a proposal, a problem reported), kept as a topic of the forum: so its
replies are written, edited, thanked, reported, hidden, muted, searched, followed and erased as any other.

The module has a board of its own (``board``: made or taken over, ``owner`` its name). The forum's index does not list it,
and nobody begins, moves or joins topics there but the module. A topic there has an opening (the thing's own words), whatever
else the module says are not replies (``part``), and the replies. Every road to it (a link to a post, a notice, the search, the
latest) leads to the module's page, by its answer to ``forum.home``::

    host.answer("forum.home", lambda ask: page_of(ask["board"], ask["topic"]) if ask["owner"] == "proposals" else None)

    t = talk.begin(request, b, "A mill by the river", "We could grind there.", author_id=user.id)
    shown = talk.show(request, t.id)      # None: not for this reader; else shown.html, shown.n, shown.opening
    talk.say(request, t.id, user, "Good.", part="review")   # with the forum's own limits and mutes (ForumError)
    talk.stepped(request, t.id, "proposals:Accepted", user.id)

Who reads, writes and judges there is the board's rule (``place.access``, ``forum:<slug>``): ``may``. Without an answer to
``forum.home`` (the module is gone) the forum shows the topics itself."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from markupsafe import Markup
from nest_auth import current_user, users_by_ids
from sqlalchemy import func, select

from nest import translator
from nest_forum import (
    community,
    finding,
    judging,
    moderation,
    notify,
    places,
    reading,
    service,
    web,
)
from nest_forum.models import Board, Post, Topic
from nest_forum.service import ForumError

__all__ = ["OPENING", "ForumError", "May", "Talk", "ask", "begin", "board", "drop", "edit", "held", "hide", "is_hidden", "lock", "locked", "may", "names", "open_one", "open_to_all", "opening_of", "post_of", "post_shown", "posts", "posts_shown", "ready",
           "replies", "retitle", "say", "show", "shown_topics", "stepped", "take_away", "titles", "told_of_step", "topics_of"]

OPENING = "opening"


@dataclass(frozen=True)
class May:
    """What the reader may do on a board."""

    read: bool = False
    write: bool = False
    judge: bool = False
    place: Any = None  # who reads it, for auth/place.html


@dataclass(frozen=True)
class Talk:
    topic: Topic
    n: int  # the replies this reader sees
    html: Markup  # the poll, the replies, the form to write one
    opening: Markup  # the thing's own words with what may be done with them; empty when hidden from this reader
    icons: dict[int, dict[str, str]]  # the members' (nest_auth.icons_of), of those who wrote here and of ``also``
    following: bool
    may_write: bool
    moderating: bool
    poll: bool


def _db(request: Any) -> Any:
    return request.app.state.nest.bindings.get("nest.db")


def board(db: Any, slug: str, title: str, *, owner: str, **more: Any) -> Board:
    """The module's board: made if missing, taken over if the forum had one so called (its topics too: see ``topics_of``).
    ``more``: as in service.ensure_board; what the team changed since stays when it is there already."""
    b = service.board(db, slug)
    if b is not None and b.owner == owner:
        return b
    if b is not None:
        title, more = b.title, {}
    return service.ensure_board(db, title, slug=slug, owner=owner, **more)


def may(request: Any, b: Board | None) -> May:
    if b is None:
        return May()
    read, write = web._may(request, b)
    if not read:
        return May()
    return May(True, write, web._moderates(request, _db(request), b), web.place_shown(request, web.place_of(request, b)))


# --- begun, answered -----------------------------------------------------------------------------


def open_one(asker: Any, b: Board, title: str, body: str, *, author_id: int = 0, per_minute: int | None = None) -> Topic:
    """A topic opened by no request (what another site told of); ``author_id`` 0: nobody here wrote it."""
    forum = _forum(asker)
    db = forum.bound("nest.db")
    t, p = service.start_topic(db, b, author_id, title, body, part=OPENING, per_minute=per_minute)
    finding.index_posts(_index(forum), db, forum.state["base"], [p.id])
    return t


def begin(request: Any, b: Board, title: str, body: str, *, author_id: int = 0) -> Topic:
    """A topic opened with these words; those who follow the board are told. Whether its author may is asked before (``ready``)."""
    t = open_one(request.app.state.nest, b, title, body, author_id=author_id, per_minute=web._state(request)["posts_per_minute"] if author_id else None)
    if author_id:
        p = service.post(_db(request), web.community.opening_of(_db(request), t.id))
        web.tell(request, _db(request), p, t, b, new_topic=True)
    return t


def ready(request: Any, b: Board, user: Any) -> None:
    """ForumError when this member may not write there now: kept from writing, too many posts in a minute, no name yet."""
    db, state = _db(request), web._state(request)
    if web.needs_name(request, b, user):
        raise ForumError("Choose the name you post under first.")
    service.not_too_many(db, user.id, state["posts_per_minute"])
    web._not_muted(request, db, user, b)


def held(request: Any, b: Board, user: Any) -> None:
    """ForumError when a moderator keeps this member from writing there: then they give no word of support either."""
    web._not_muted(request, _db(request), user, b)


def say(request: Any, topic_id: int, user: Any, body: str, *, part: str = "") -> Post:
    """A member's post in the topic (``part``: what it is there, when it is no reply), told as any."""
    db, state = _db(request), web._state(request)
    t, b = web._topic_and_board(db, topic_id)
    ready(request, b, user)
    p = service.reply(db, topic_id, user.id, web._body(request, body), part=part, per_minute=state["posts_per_minute"])
    finding.index_posts(web.search_index(request), db, state["base"], [p.id])
    web.tell(request, db, p, t, b, new_topic=False)
    return p


def edit(request: Any, post_id: int, user: Any, body: str) -> Post:
    """One's own post written anew, however late; the older words are kept for the moderators."""
    db = _db(request)
    p = service.post(db, post_id)
    if p is None or p.author_id != user.id:
        raise ForumError("This post no longer exists.")
    held(request, web._topic_and_board(db, p.topic_id)[1], user)
    moderation.keep_edit(db, p, user.id)
    p = service.edit(db, post_id, web._body(request, body), user.id)
    finding.index_posts(web.search_index(request), db, web._state(request)["base"], [p.id])
    return p


def ask(request: Any, topic_id: int, question: str, choices: str, ends: str = "") -> None:
    """A poll under the topic, which has none yet: its choices one on each line, ``ends`` its last day (2026-12-31)."""
    db = _db(request)
    if community.polls_of(db, [topic_id]):
        raise ForumError("There is a poll here already.")
    if not (question or "").strip():
        raise ForumError("A poll needs its question.")
    options = [c for c in (choices or "").splitlines() if c.strip()]
    community.open_poll(db, topic_id, question, options, web._ends(request, ends))


def lock(db: Any, topic_id: int, locked: bool = True) -> None:
    """Nobody writes there any more (its thing goes on elsewhere), or one may again."""
    service.moderate_topic(db, topic_id, "lock" if locked else "unlock")


def locked(db: Any, topic_id: int) -> bool:
    t = service.topic(db, topic_id)
    return t is None or t.locked or t.archived


def is_hidden(db: Any, topic_id: int) -> bool:
    t = service.topic(db, topic_id)
    return t is not None and t.hidden


def post_of(db: Any, post_id: int) -> Post | None:
    """A post, hidden or not; None: it is gone."""
    return service.post(db, post_id)


def open_to_all(request: Any, b: Board) -> bool:
    """Whether anyone reads the board, without an account too."""
    nest = request.app.state.nest
    place = places.may(nest, _db(request), b, None)
    return place.read if place is not None else b.scope is None and bool(web._state(request)["public_read"])


def opening_of(db: Any, topic_id: int) -> str:
    """The thing's own words as they were written; "" when a moderator hid them."""
    with db.session() as s:
        return s.scalar(select(Post.body).where(Post.topic_id == topic_id, Post.part == OPENING, Post.hidden.is_(False)).limit(1)) or ""


def stepped(request: Any, topic_id: int, what: str, actor_id: int = 0) -> None:
    told_of_step(request.app.state.nest, topic_id, what, actor_id)


def told_of_step(asker: Any, topic_id: int, what: str, actor_id: int = 0) -> None:
    """What the topic is about came to a step (``what``: "module:Word", translated for each reader): its author and its
    followers are told, those who may still read it."""
    forum = _forum(asker)
    db = forum.bound("nest.db")
    t = service.topic(db, topic_id)
    b = service.board_by_id(db, t.board_id) if t is not None else None
    if b is None:
        return

    def reads(uid: int) -> bool:
        u = users_by_ids(db, [uid]).get(uid)
        u = (forum.lookup("auth.rights", u) or u) if u is not None else None
        ask = lambda key: forum.lookup("forum.access", key)  # noqa: E731
        return u is not None and web.access(ask, u, b, forum.state["public_read"], places.may(forum, db, b, u))[0]

    notify.step_told(db, topic_id, what, actor_id=actor_id, may_read=reads)


def retitle(asker: Any, topic_id: int, title: str, body: str | None = None) -> None:
    """The topic's title (and its opening's words) as the thing has them now."""
    forum = _forum(asker)
    db = forum.bound("nest.db")
    with db.session() as s, s.begin():
        t = s.get(Topic, topic_id)
        if t is None:
            return
        t.title, t.slug = title[:200], service.slugify(title, max_length=180)
        if body is not None:
            p = s.scalar(select(Post).where(Post.topic_id == topic_id, Post.part == OPENING).limit(1))
            if p is not None:
                p.body = body
    finding.index_topic(_index(forum), db, forum.state["base"], topic_id)


def drop(asker: Any, topic_id: int) -> None:
    """The topic with all that was said in it, gone."""
    forum = _forum(asker)
    db = forum.bound("nest.db")
    ids = finding.posts_in(db, topic_id=topic_id)
    service.delete_topic(db, topic_id)
    finding.forget_posts(_index(forum), ids)


def take_away(asker: Any, s: Any, post_ids: Collection[int]) -> Callable[[], None] | None:
    """These posts deleted in the session given, with what hangs from them (account.join, where a member had said the same
    thing twice); what is returned is to be done once that is kept: the search forgets them."""
    ids = list(post_ids)
    if not ids:
        return None
    service.take_away(s, ids)
    index = _index(_forum(asker))
    return lambda: finding.forget_posts(index, ids)


def hide(asker: Any, topic_id: int, hidden: bool = True) -> None:
    """The topic, and so the thing, seen by its moderators alone (it was withdrawn where it came from), or by all again."""
    forum = _forum(asker)
    db = forum.bound("nest.db")
    service.moderate_topic(db, topic_id, "hide" if hidden else "show")
    finding.index_topic(_index(forum), db, forum.state["base"], topic_id)
    if forum.answered("place.access"):
        forum.gather("place.changed", None)


def _forum(asker: Any) -> Any:
    """The forum's own host. ``asker``, wherever it is asked for here: the host of the module whose things these are, or the
    application (``request.app.state.nest``)."""
    return asker.host_of("forum") if hasattr(asker, "host_of") else asker.module_state["forum"]["host"]


def _index(forum: Any) -> Any:
    return forum.bound_if("nest.search")


# --- shown ----------------------------------------------------------------------------------------


def _page(request: Any, ctx: dict[str, Any], block: str) -> Markup:
    nest = request.app.state.nest
    _, ngettext = translator(request).scoped("forum")
    return Markup(nest.render_block("forum/topic.html", block, **{**nest.template_context(request), **ctx, "_": _, "ngettext": ngettext}))


def show(request: Any, topic_id: int, also: Collection[int] = ()) -> Talk | None:
    """The discussion for the module's page (which loads forum/forum.js, and htmx's sse where the layout has htmx); its pages
    are ``?page=`` of that page. ``also``: other members named on that page, whose icons are asked for with these. None when this
    reader may not read it."""
    db, user = _db(request), current_user(request)
    t = service.topic(db, topic_id)
    b = service.board_by_id(db, t.board_id) if t is not None else None
    can = may(request, b)
    if not can.read or (t.hidden and not can.judge):
        return None
    with db.session() as s:
        first = s.execute(select(Post.id, Post.author_id).where(Post.topic_id == t.id, Post.part == OPENING).limit(1)).first()
    ctx = web.shown_topic(request, db, t, b, part="", also={*also, first.author_id if first else 0}) | {"elsewhere": True}
    if user is not None:  # all of it is on this page
        with db.session() as s:
            rows = s.execute(select(Post.id, func.coalesce(Post.edited_at, Post.created_at)).where(Post.topic_id == t.id, Post.part != "")).all()
        if rows:
            reading.see(db, user.id, t.id, max(at for _id, at in rows))
            notify.read_post(db, user.id, [i for i, _at in rows])
    opening = post_shown(request, first.id) if first else Markup("")
    return Talk(t, ctx["total"], _page(request, ctx, "talk"), opening, ctx["icons"], ctx["following"], ctx["may_post"] and not t.locked, can.judge, ctx["poll"] is not None)


def post_shown(request: Any, post_id: int) -> Markup:
    """One post as the forum shows it, with what this reader may do about it; empty when it is hidden from them."""
    return posts_shown(request, [post_id]).get(post_id, Markup(""))


def posts_shown(request: Any, post_ids: Collection[int]) -> dict[int, Markup]:
    """Posts of one topic, each as the forum shows it; without those hidden from this reader."""
    db, user = _db(request), current_user(request)
    with db.session() as s:
        rows = list(s.scalars(select(Post).where(Post.id.in_(list(post_ids) or [-1]))))
    if not rows:
        return {}
    t, b = web._topic_and_board(db, rows[0].topic_id)
    can = may(request, b)
    rows = [p for p in rows if p.topic_id == t.id and can.read and (can.judge or not (p.hidden or t.hidden))]
    state, names_ = web._state(request), web.names_for(request, db, b, [p.author_id for p in rows])
    ctx = {
        "names": names_, "staff": web.staff_of(request, b, names_), "base": state["base"], "moderating": can.judge, "topic": t, "n": 0,
        "mute_hours": judging.choices(request, user, web._scope(request, b)) if can.judge else [], "asks_why": can.judge and web.asks_why(request.app.state.nest),
        "may_edit": lambda x: bool(x.author_id) and can.write and not t.archived and service.may_edit(x, user, state["edit_minutes"], can.judge),
        **web._post_extras(request, db, b, rows, user),
    }  # fmt: skip
    return {p.id: _page(request, {**ctx, "p": p, "may_report": user is not None and bool(p.author_id), "opening": p.id if p.part else 0}, "post") for p in rows}


def names(request: Any, b: Board, ids: Collection[int]) -> dict[int, str]:
    """The names these members have on that board."""
    return {uid: u.label for uid, u in web.names_for(request, _db(request), b, [i for i in set(ids) if i]).items()}


# --- for the module's lists --------------------------------------------------------------------------


def shown_topics(topic_id: Any) -> Any:
    """A condition: the topic whose number is the column ``topic_id`` is there, and no moderator hid it."""
    return topic_id.in_(select(Topic.id).where(Topic.hidden.is_(False)))


def titles(db: Any, topic_ids: Collection[int]) -> dict[int, tuple[str, int]]:
    """{topic: (its title, its author)}, of those that are there."""
    with db.session() as s:
        return {i: (title, author) for i, title, author in s.execute(select(Topic.id, Topic.title, Topic.author_id).where(Topic.id.in_(list(topic_ids) or [-1])))}


def replies(db: Any, topic_ids: Collection[int]) -> dict[int, int]:
    """How many replies each has."""
    with db.session() as s:
        q = select(Post.topic_id, func.count()).where(Post.topic_id.in_(list(topic_ids) or [-1]), Post.hidden.is_(False), Post.part == "")
        return dict(s.execute(q.group_by(Post.topic_id)).all())


def posts(db: Any, post_ids: Collection[int]) -> dict[int, Post]:
    """Those of these posts nobody hid."""
    with db.session() as s:
        return {p.id: p for p in s.scalars(select(Post).where(Post.id.in_(list(post_ids) or [-1]), Post.hidden.is_(False)))}


def topics_of(db: Any, board_id: int) -> list[Topic]:
    """A board's topics, the oldest first (those a board taken over had already; their openings are marked as such here)."""
    with db.session() as s, s.begin():
        rows = list(s.scalars(select(Topic).where(Topic.board_id == board_id).order_by(Topic.id)))
        for t in rows:
            if s.scalar(select(func.count()).select_from(Post).where(Post.topic_id == t.id, Post.part == OPENING)):
                continue
            first = s.scalar(select(Post).where(Post.topic_id == t.id, Post.author_id == t.author_id).order_by(Post.id).limit(1))
            if first is not None:
                first.part = OPENING
        s.flush()
        s.expunge_all()
    return rows
