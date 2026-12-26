"""The open pages of the conversations of two, while they may be open: one whose sign-in has ended, or
whose account is barred or gone, hears nothing more within the minute."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from nest_auth import active_user, current_user, session_token, sessions_of, token_id

MOST = 20  # one member's pages live at once; the oldest beyond are no longer (they show what is new when loaded)


@dataclass(eq=False)
class Page:
    user_id: int
    session: str  # the sign-in it was opened with (its id, not the token)
    send: Any
    loop: asyncio.AbstractEventLoop

    def end(self) -> None:
        with suppress(RuntimeError):  # its loop is closed: the page is gone
            self.loop.call_soon_threadsafe(self.send.close)


class Pages:
    def __init__(self, db: Any) -> None:
        self._db, self._open = db, dict[Page, None]()  # the oldest first

    def connect(self, request: Any, _name: str, send: Callable[[str, str], bool]) -> Page | None:
        user, token = current_user(request), session_token(request)
        if user is None:
            return None
        page = Page(user.id, token_id(token) if token else "", send, asyncio.get_running_loop())
        self._open[page] = None
        self._end([p for p in self._open if p.user_id == user.id][:-MOST])
        send("ready", "")  # from now on nothing is missed: the page asks for what came before
        return page

    def discard(self, page: Page) -> None:
        self._open.pop(page, None)

    def _end(self, pages: Iterable[Page]) -> None:
        for page in list(pages):
            self._open.pop(page, None)
            page.end()

    def close(self, user_id: int) -> None:
        self._end(p for p in list(self._open) if p.user_id == user_id)

    def look(self) -> None:
        for user_id in {p.user_id for p in list(self._open)}:
            if active_user(self._db, user_id) is None:
                self.close(user_id)
                continue
            signed_in = {s.id for s in sessions_of(self._db, user_id)}
            self._end(p for p in list(self._open) if p.user_id == user_id and p.session and p.session not in signed_in)
