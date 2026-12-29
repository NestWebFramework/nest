"""A forum, reusable by any application: boards, topics, posts, moderation.

Reading is public unless the application turns public_read off; posting is
for members (the auth module). A board with a scope is its members' only: the
application says who they are (forum.access), and another module has such a board
made when it is first wanted (lookup forum.board: {"scope", "title", "slug"?,
"description"?} -> {"slug", "url"}). A new reply is pushed over SSE to every open
copy of its topic. Posts are plain text, or the editor's cleaned HTML when the application
has it. Moderators (the "moderator" role) pin, lock and hide; authors edit their posts for
edit_minutes. Members see what is new to them (reading), quote a post into their reply, and
search the public boards (finding: through nest.search when the application has it). The
application may put the boards in groups, each with its colour (groups), and small marks
beside the members' names (its answer to people.marks); and it may say who reads, writes and
moderates each public board (place.access, see places). An answer may be written beside the post
it answers, with its words (answers, see quoting), and a post may be given a sign (signs); whom a
reader blocked is the application's to say (people.blocked). The forum answers the site's bell (bell.rows, bell.count,
bell.seen: see bell), and finds the names in a text for whoever asks (people.named: see naming).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from markupsafe import Markup
from nest_auth import current_user
from starlette.concurrency import run_in_threadpool

from nest import ModuleHost
from nest.host import module_state
from nest_forum import bell, naming, places, quoting
from nest_forum.acts import Asking
from nest_forum.models import Post, Thanks
from nest_forum.web import router

log = logging.getLogger("nest.forum")

__all__ = ["Asking", "Post", "Thanks", "erase"]


def erase(request: Any, user_id: int) -> int:
    """All a member wrote in the forum, gone (service.erase), from its search and its files too, with their votes, thanks,
    follows and reports. How many posts. What others quoted of them stays in the others' posts."""
    from sqlalchemy import select  # noqa: PLC0415

    from nest.i18n import translator  # noqa: PLC0415
    from nest_forum import finding, service  # noqa: PLC0415
    from nest_forum.models import Topic  # noqa: PLC0415
    from nest_forum.web import search_index, storage_of  # noqa: PLC0415

    nest = request.app.state.nest
    db, index = nest.bindings.get("nest.db"), search_index(request)
    with db.session() as s:
        started = list(s.scalars(select(Topic.id).where(Topic.author_id == int(user_id))))
    title = translator(request).scoped("forum")[0]("A topic whose opening was deleted")
    ids, keys = service.erase(db, int(user_id), title)
    finding.forget_posts(index, ids)
    for topic_id in started:  # the others' replies are no longer found by the title it had
        finding.index_topic(index, db, module_state(request, "forum")["base"], topic_id)
    storage = storage_of(request)
    for key in keys if storage is not None else ():
        try:
            storage.delete(key)
        except Exception:  # noqa: BLE001 - the post is gone; the file is only left behind
            log.warning("a post's picture could not be deleted: %s", key, exc_info=True)
    return len(ids)


def setup(host: ModuleHost) -> None:
    from nest_forum.acts import ACTS, names
    from nest_forum.admin import admin
    from nest_forum.groups import parse

    host.state["groups"] = parse(host.sections("forum"))
    host.state["url"] = "" if host.route in (None, "/") else host.route
    host.admin(admin)  # an overview in the admin panel

    @host.context
    def _forum_block(request: Any) -> dict[str, Any]:
        from nest_forum import service  # noqa: PLC0415
        from nest_forum.web import closed, moved  # noqa: PLC0415

        def forum_latest(n: Any = 5) -> list[Any]:
            """The newest public topics (the forum's block): [(topic, board)]."""
            try:
                count = int(n or 5)
            except (TypeError, ValueError):
                count = 5
            return service.latest_topics(host.bound("nest.db"), count, without=closed(request))

        from nest import translator  # noqa: PLC0415

        t = translator(request)
        # a board's name or line in the page's language, where the site's catalog has it ("board@<as it is written>")
        return {"forum_latest": forum_latest, "board_says": lambda text: t.about("board", text, text),
                "forum_moved": lambda: moved(request),  # the public boards' other site, where they have moved (web.moved)
                "forum_faces": bool(host.state["smileys"]), "forum_marks": bool(host.state["marks"])}  # (typed faces as emoji: a writing box has their button)

    def may_follow(request: Any, name: str) -> bool:
        return reads(current_user(request), name)

    def reads(user: Any, name: str) -> bool:
        """A topic's live replies, to those who may read its board."""
        from nest_forum import service  # noqa: PLC0415
        from nest_forum.web import access  # noqa: PLC0415

        try:
            topic_id = int(name.rsplit(".", 1)[1])
        except (IndexError, ValueError):
            return False
        if topic_id >= 2**31:  # no row has it (a database would fail on it)
            return False
        db = host.bound("nest.db")
        t = service.topic(db, topic_id)
        b = service.board_by_id(db, t.board_id) if t is not None else None
        if t is None or b is None:
            return False
        place = places.may(host, db, b, user)
        if place is not None and t.hidden and not place.judge:
            return False
        ask = lambda key: host.lookup("forum.access", key)  # noqa: E731
        return access(ask, user, b, host.state["public_read"], place)[0]

    def board_for(key: Any) -> dict[str, str] | None:
        """forum.board: a board with this scope, made if missing, and its address."""
        from nest_forum import service  # noqa: PLC0415

        if not isinstance(key, dict) or not key.get("scope") or not key.get("title"):
            return None
        b = service.ensure_board(
            host.bound("nest.db"),
            str(key["title"]),
            slug=str(key.get("slug") or key["title"]),
            description=str(key.get("description") or ""),
            scope=str(key["scope"]),
        )
        return {"slug": b.slug, "url": f"{host.state['base']}/{b.slug}/"}

    def forget(user_id: Any) -> bool:
        """account.forget: all of theirs goes with them (leaving.gone); their posts stay as written, unless the
        application deletes them first (``erase``)."""
        from nest_forum import community, leaving  # noqa: PLC0415

        leaving.gone(host.bound("nest.db"), int(user_id))
        community.forget_member(host.bound("nest.db"), int(user_id), host.bound_if("nest.storage"))
        return True

    def join(ask: dict[str, Any]) -> Any:
        from nest_forum import joining  # noqa: PLC0415

        return joining.join(ask, host.bound("nest.db"), host.bound_if("nest.storage"))

    host.answer("account.forget", forget)
    host.answer("account.join", join)

    def copy(user_id: Any) -> dict[str, Any]:
        from nest_forum import leaving  # noqa: PLC0415

        return leaving.copy(host.bound("nest.db"), int(user_id), host.state["base"])

    host.answer("account.export", copy)

    def waiting_about(user_id: Any) -> list[Any]:
        from nest_forum import moderation  # noqa: PLC0415

        return moderation.waiting_about(host.bound("nest.db"), int(user_id))

    host.answer("reports.waiting", waiting_about)
    host.answer("audit.acts", lambda _key=None: ACTS)  # what the moderators did, in the audit log
    host.answer("audit.names", names)
    # the topics' pages kept open: closed when their member may read them no more, at once when told
    # (place.changed: a member's id, None for all), within the minute for what nobody told
    followers = places.Followers(reads, host, host.bound("nest.db"))
    host.realtime.topic(
        "forum.topic.*", authorize=may_follow, connect=followers.connect, disconnect=followers.open.discard
    )
    host.answer("place.changed", lambda user_id: followers.look(user_id))

    @host.background
    async def _look() -> None:
        while True:
            await asyncio.sleep(60)
            if host.answered("place.access"):
                try:
                    await run_in_threadpool(followers.look)
                except Exception:  # noqa: BLE001 - the database is away: again in a minute
                    log.exception("forum: the open pages were not looked at")

    @host.background(single=True)
    async def _daily() -> None:
        """The mutes that ended go with their reasons, also where nobody asks after them."""
        from nest_forum import leaving  # noqa: PLC0415

        await asyncio.sleep(60)
        while True:
            try:
                await run_in_threadpool(leaving.tidy, host.bound("nest.db"))
            except Exception:  # noqa: BLE001 - tried again later
                log.exception("forum: the ended mutes were not deleted")
            await asyncio.sleep(24 * 3600)

    host.answer("forum.board", board_for)
    bell.answer(host)
    host.state["found"] = naming.Found()
    host.answer("people.named", lambda ask: naming.named_in(host, host.bound("nest.db"), ask, host.state["found"]))
    host.state.update(
        host=host,  # for what another module asks with no request at hand (talk)
        base="" if host.route in (None, "/") else host.route,
        public_read=host.live("public_read", bool),
        edit_minutes=host.live("edit_minutes", int),
        posts_per_page=host.live("posts_per_page", int),
        topics_per_page=host.live("topics_per_page", int),
        posts_per_minute=host.live("posts_per_minute", int),
        mute_hours=host.live("mute_hours", str),
        pictures=host.live("pictures", bool),
        avatars=host.live("avatars", bool),
        avatar_tries=host.live("avatar_tries", int),
        picture_types=host.live("picture_types", str),
        picture_mb=host.live("picture_mb", int),
        picture_px=host.live("picture_px", int),
        pictures_per_post=host.live("pictures_per_post", int),
        pictures_member_mb=host.live("pictures_member_mb", int),
        pictures_total_mb=host.live("pictures_total_mb", int),
        public_names=host.live("public_names", str),
        staff_mark=host.live("staff_mark", bool),
        signs=host.live("signs", str),
        signs_per_minute=host.live("signs_per_minute", int),
        answers=host.live("answers", bool),
        moved=host.live("moved", str),
        moved_to=host.live("moved_to", str),
        moved_title=host.live("moved_title", str),
        smileys=host.live("smileys", bool),
        marks=host.live("marks", bool),
        mentions=host.live("mentions", bool),
        realtime=host.realtime,
    )

    def shown(body: Any, quoted: Any = None) -> Markup:
        """A post as shown: written in the editor (when the application has it), its cleaned HTML;
        else its plain text in paragraphs, as always; with ``answers``, what it quotes as a quote (``quoted``:
        as this reader sees those posts, quoting.Quoted); with ``smileys``, its typed faces as emoji; with ``marks``, its ``*words*`` bold."""
        text, faces, marks = str(body or ""), bool(host.state["smileys"]), bool(host.state["marks"])
        if text.lstrip().startswith("<"):  # only the editor's posts are kept as HTML (cleaned on saving)
            try:
                from nest_editor import rich_text  # noqa: PLC0415

                html = rich_text(text)  # cleaned again: safe whatever the body
                return quoting.rich(html) if faces else html
            except ImportError:
                pass
        return quoting.render(text, quoted or None, host.state["base"], faces=faces, marks=marks) if host.state["answers"] else quoting.own(text, faces=faces, marks=marks)

    def forum_text(body: Any, quoted: Any = None, named: Any = None) -> Markup:
        """A post as a page shows it (``shown``); ``named``: with the names in it marked (naming.Named). Where ``quoted`` does not say
        whether they are real (the reports, a post's history), quotes stand as they were typed: a moderator is not led by one made up."""
        html = shown(body, quoted) if quoted is not None or str(body or "").lstrip().startswith("<") else quoting.own(str(body or ""), faces=bool(host.state["smileys"]), marks=bool(host.state["marks"]))
        return named.marked(html) if named else html

    host.state["shown"] = shown
    host.template_filter("forum_text", forum_text)
    host.mount(router)
