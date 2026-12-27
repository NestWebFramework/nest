"""The public boards among the site's places (nest_auth.places): where the application says who reads,
writes and moderates each (``place.access``), every page, list, count, notice, search and live reply of
the forum asks here. A board in a board is in the outermost one's place; one with a scope is none
(``forum.access`` says who its members are)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from nest_auth import Place, active_user, place_access, session_rights, session_token, token_id
from sqlalchemy import select

from nest_forum import service
from nest_forum.models import Board, Notice, Post, Topic

log = logging.getLogger("nest.forum")


def name_of(db: Any, b: Board) -> str:
    """The board's place: its own, or that of the outermost board it is in."""
    trail = service.trail(db, b) if b.parent_id is not None else []
    return f"forum:{(trail[0] if trail else b).slug}"


def may(nest: Any, db: Any, b: Board, user: Any, memo: dict[Any, Any] | None = None) -> Place | None:
    """What this member (None: a visitor) may do on the board; None where the forum's own rules hold
    (the application answers for no place, or the board has a scope)."""
    if b.scope is not None or not nest.answered("place.access"):
        return None
    return place_access(nest, user, name_of(db, b), memo)


def closed(nest: Any, db: Any, user: Any, memo: dict[Any, Any] | None = None) -> frozenset[int]:
    """The public boards this reader may not read: left out of every list, count and search."""
    if not nest.answered("place.access"):
        return frozenset()
    memo = {} if memo is None else memo
    key = ("forum.closed", getattr(user, "id", None))
    if key not in memo:
        with db.session() as s:
            rows = {i: (slug, up) for i, slug, up in s.execute(
                select(Board.id, Board.slug, Board.parent_id).where(Board.scope.is_(None)))}
        out = set()
        for i in rows:
            top, seen = i, {i}
            while (up := rows[top][1]) in rows and up not in seen:
                top = up
                seen.add(up)
            place = place_access(nest, user, f"forum:{rows[top][0]}", memo)
            if place is None or not place.read:
                out.add(i)
        memo[key] = frozenset(out)
    return memo[key]


def shut(nest: Any, db: Any, user: Any, memo: dict[Any, Any] | None = None) -> frozenset[int]:
    """The boards a member is told nothing of any more: the public ones closed to them (``closed``), and those with a scope that
    they have notices of but may not read now (``refused``). Moderators read these."""
    memo = {} if memo is None else memo
    key = ("forum.shut", user.id)
    if key not in memo:
        about = select(Topic.board_id).join(Post, Post.topic_id == Topic.id).join(Notice, Notice.post_id == Post.id).where(Notice.user_id == user.id)
        memo[key] = closed(nest, db, user, memo) | refused(nest, db, user, about)
    return memo[key]


def refused(nest: Any, db: Any, user: Any, about: Any) -> frozenset[int]:
    """Of the boards ``about`` selects, those with a scope that this member may not read now (``forum.access``, asked once a scope)."""
    if user.can("forum.moderate"):
        return frozenset()
    with db.session() as s:
        scoped = s.execute(select(Board.id, Board.scope).where(Board.scope.is_not(None), Board.id.in_(about))).all()
    reads = {scope: bool((nest.lookup("forum.access", {"user": user.id, "scope": scope}) or {}).get("read")) for scope in {scope for _i, scope in scoped}}
    return frozenset(i for i, scope in scoped if not reads[scope])


def blocked(nest: Any, user_id: int | None, memo: dict[Any, Any] | None = None) -> frozenset[int]:
    """The members this one blocked, as the application's modules say (``people.blocked``: an account's number → the numbers it
    blocked, every answer counted). Where nobody answers, the forum knows of no block."""
    if user_id is None or not nest.answered("people.blocked"):
        return frozenset()
    memo = {} if memo is None else memo
    key = ("people.blocked", user_id)
    if key not in memo:
        memo[key] = frozenset(int(i) for found in nest.gather("people.blocked", user_id) for i in found) - {user_id}
    return memo[key]


@dataclass(eq=False)
class Follower:
    """A topic's page open: whose (None: a visitor), which topic's, and how to reach it."""

    user_id: int | None
    topic: str
    send: Any
    session: str = ""  # the sign-in it was opened with (its id, not the token)
    loop: asyncio.AbstractEventLoop = field(default_factory=asyncio.get_running_loop)


class Followers:
    """The topics' pages this worker holds open, closed when their reader may read them no more."""

    def __init__(self, reads: Callable[[Any, str], bool], host: Any, db: Any) -> None:
        self.open: set[Follower] = set()
        self._reads, self._host, self._db = reads, host, db
        self._app: Any = None  # the application, once a page connected

    def connect(self, request: Any, name: str, send: Any) -> Follower:
        user = getattr(request.state, "user", None)
        token = ""
        if user is not None:
            token, self._app = session_token(request), request.app
        f = Follower(user.id if user is not None else None, name, send, token_id(token) if token else "")
        self.open.add(f)
        return f

    def look(self, user_id: int | None = None) -> None:
        """This member's pages (None: everyone's, the visitors' too: a topic may have been moved where they
        may not read) looked at again; from any thread."""
        found: dict[tuple[int | None, str, str], bool] = {}
        for f in list(self.open):
            if user_id is not None and f.user_id != user_id:
                continue
            key = (f.user_id, f.session, f.topic)
            if key not in found:
                if f.session:  # as that sign-in may read at this moment (none once it ended)
                    user = rights = session_rights(self._app, f.session)
                else:
                    user = active_user(self._db, f.user_id) if f.user_id is not None else None
                    rights = self._host.lookup("auth.rights", user) if user is not None else None
                found[key] = (user is not None or f.user_id is None) and self._reads(rights, f.topic)
            if not found[key]:
                self.open.discard(f)
                with contextlib.suppress(RuntimeError):  # its loop is closed: the page is gone
                    f.loop.call_soon_threadsafe(f.send.close)
