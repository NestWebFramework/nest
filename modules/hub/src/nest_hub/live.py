"""The open pages of this worker, and what each is told: a message in its room, that another room
has one, a message gone, who is here. Each page gets only what its reader may see: the rooms are
checked when it connects, and what a blocked member says is left out here, on the server.

Several workers (nest serve) tell each other over ``nest.pubsub``, when the application binds it
(redis). Without it a message is live, and a member "here", only for the pages held by the same
worker: the others see the message when they next load the room.

Who is here is kept in memory alone, and only that a page of theirs was open in the last minute.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from nest_chat import Limits
from nest_chat.view import seen_by

from nest_hub.lines import face, told

log = logging.getLogger("nest.hub")
LINGER = 75.0  # seconds a member is still here after their last page closed
SHOWN = 100  # names listed at most
RETRY = 1.0
PAGES = 20  # one member's pages live at once; those beyond are not (they are read by loading them)


@dataclass(eq=False)
class Page:
    """One open page: its reader (None: a visitor), its room ("" on the list) and how to reach it."""

    user_id: int | None
    room: str
    rooms: frozenset[str]
    send: Callable[[str, str], bool]
    blocked: set[str] = field(default_factory=set)
    loop: asyncio.AbstractEventLoop = field(default_factory=asyncio.get_running_loop)
    session: str = ""  # the sign-in it was opened with (its id, not the token)
    known: frozenset[str] = frozenset()  # all the rooms there were, read by its reader or not
    shut: bool = False  # its room was closed
    write: bool = False  # its reader could write there when it was opened (each act asks again)

    def tell(self, event: str, data: str) -> None:
        with contextlib.suppress(RuntimeError):  # its loop is closed: the page is gone
            self.loop.call_soon_threadsafe(self.send, event, data)

    def stays(self, reads: frozenset[str], there: Mapping[str, Any]) -> bool:
        """Whether it may stay open now that its reader reads these rooms, of those there are: not when they gained or lost
        one there was before, nor when its own is gone, was closed or is open again. A room made since is heard from now on."""
        before = (self.known | self.rooms) & there.keys()
        if self.rooms & before != reads & before or (self.room and self.room not in reads):
            return False
        if self.room and self.shut != (there[self.room].closed_at is not None):
            return False
        self.rooms, self.known = reads, frozenset(there)
        return True


class Live:
    def __init__(self, relay: Any = None, channel: str = "") -> None:
        self.relay, self.channel = relay, channel
        self.origin = uuid.uuid4().hex  # this worker, which skips its own words coming back
        self.loop: asyncio.AbstractEventLoop | None = None
        self.pages: set[Page] = set()
        self.app: Any = None  # the application, once a page connected (its roles' permissions)
        self.look: Callable[[int | None], None] = lambda _user_id: None  # may its pages stay open?
        self.rooms: Callable[[], None] = lambda: None  # a room was made, closed or changed
        self.limits: Callable[[], Limits] = Limits  # what the chat's settings let be done
        self._here: dict[int, tuple[str, Any, float]] = {}  # account: (name, icon, last seen)
        self._shown: dict[int, tuple[str, Any]] = {}  # as the pages were last told

    # --- between workers -----------------------------------------------------------------

    def tell(self, what: dict[str, Any]) -> None:
        """To the pages of every worker; from any thread."""
        self._heard(what)
        if self.relay is not None and self.loop is not None:
            message = json.dumps({"from": self.origin, **what})
            asyncio.run_coroutine_threadsafe(self._relay(message), self.loop)

    async def _relay(self, message: str) -> None:
        try:
            await self.relay.publish(self.channel, message)
        except Exception:  # noqa: BLE001 - the server is away: this worker's pages have it
            log.warning("hub: the other workers were not told")

    async def listen(self) -> None:
        while self.relay is not None:
            try:
                async for message in self.relay.messages(self.channel):
                    try:
                        what = json.loads(message)
                        if what.get("from") != self.origin:
                            self._heard(what)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        log.warning("hub: another worker said something not understood")
            except Exception:  # noqa: BLE001 - lost the server: listen again
                log.warning("hub: lost the other workers; listening again")
            await asyncio.sleep(RETRY)

    def _heard(self, what: dict[str, Any]) -> None:
        kind = what["kind"]
        if kind == "said":
            self._said(what["room"], what["speaker"], what["line"])
        elif kind == "line":
            self._line(what["event"], what["room"], what["line"], what["fact"])
        elif kind == "gone":
            for page in list(self.pages):
                if page.room == what["room"]:
                    page.tell("gone", json.dumps(what["ids"]))
        elif kind == "again":
            for page in list(self.pages):
                if page.room == what["room"]:
                    page.tell("again", "")
        elif kind == "block":
            for page in list(self.pages):
                if page.user_id == what["user_id"]:
                    (page.blocked.add if what["on"] else page.blocked.discard)(what["speaker"])
                    page.tell("again", "")  # the page asks for its lines again
                    page.tell("here", self._names(page))
        elif kind == "changed":
            self.look(what["user_id"])
        elif kind == "rooms":
            self.rooms()
        elif kind == "here":
            for user_id, name, icon in what["people"]:
                self._here[int(user_id)] = (str(name), icon, time.monotonic())

    # --- what is said --------------------------------------------------------------------

    def _said(self, room: str, speaker: str, line: dict[str, Any]) -> None:
        theirs, mine = json.dumps(line), json.dumps({**line, "mine": True})
        seen = json.dumps({**line, "marks": []})  # a visitor learns the name alone
        for page in list(self.pages):
            own = page.user_id is not None and speaker == f"u{page.user_id}"
            if room not in page.rooms or speaker in page.blocked:
                continue
            if page.room == room:
                page.tell("said", mine if own else seen if page.user_id is None else theirs)
            elif not own:
                page.tell("new", room)

    def _line(self, event: str, room: str, line: dict[str, Any], fact: dict[str, Any]) -> None:
        """A message said, or changed since (``fact``: nest_chat.view.facts), where it may be answered and signed: told to each
        page as its reader sees it, without what those they blocked wrote or put under it."""
        quote, given = fact["quote"] or {}, fact["given"]
        speakers = {fact["speaker"], quote.get("speaker"), *(speaker for _sign, _who, speaker in given)}
        named = {fact["account"], quote.get("account"), *(who for _sign, who, _speaker in given)} - {None}
        limits, made = self.limits(), {}
        for page in list(self.pages):
            if room not in page.rooms or fact["speaker"] in page.blocked:
                continue
            if page.room != room:
                if event == "said" and fact["account"] != page.user_id:
                    page.tell("new", room)
                continue
            # (most readers see the same: it is made once for them)
            blocked = frozenset(page.blocked & speakers)
            seen = (page.user_id is None, page.user_id if page.user_id in named else None, blocked, page.write)
            if seen not in made:
                mine = seen_by(fact, user_id=page.user_id, blocked=blocked, limits=limits, write=page.write)
                made[seen] = json.dumps(told(line if page.user_id is not None else {**line, "marks": []}, mine))
            page.tell(event, made[seen])

    # --- who is here ---------------------------------------------------------------------

    def join(self, page: Page, name: str, icon: Any = None) -> None:
        self.pages.add(page)
        if page.user_id is not None:
            self.seen(page.user_id, name, icon)
            page.tell("here", self._names(page))
        page.tell("ready", "")  # from now on nothing is missed: the page asks for what came before

    def seen(self, user_id: int, name: str, icon: Any = None) -> None:
        """A member has a page open, or has just loaded one."""
        new = user_id not in self._here
        self._here[user_id] = (name, icon, time.monotonic())
        if new:
            self.tell({"kind": "here", "people": [(user_id, name, icon)]})

    def here(self) -> dict[int, str]:
        return {user_id: name for user_id, (name, _icon) in self._present().items()}

    def _present(self) -> dict[int, tuple[str, Any]]:
        """Who is here, by account: the name and the icon."""
        now = time.monotonic()
        for user_id, (_name, _icon, seen) in list(self._here.items()):
            if now - seen >= LINGER:
                self._here.pop(user_id, None)
        return {user_id: (name, icon) for user_id, (name, icon, _seen) in list(self._here.items())}

    def people(self, blocked: Iterable[str] = ()) -> dict[str, Any]:
        """Who is here as a page lists them: by name, without those its reader blocked."""
        names = [(name, f"u{i}", icon) for i, (name, icon) in self._present().items() if f"u{i}" not in blocked]
        names.sort(key=lambda x: x[0].casefold())
        return {"people": [face(*x) for x in names[:SHOWN]], "more": max(0, len(names) - SHOWN)}

    def _names(self, page: Page) -> str:
        return json.dumps(self.people(page.blocked))

    def refresh(self, relay: bool = False) -> None:
        """Every few seconds: those with a page open are still here; the pages hear of a change.
        ``relay``: the other workers too, before they think them gone."""
        now = time.monotonic()
        for page in list(self.pages):
            if (known := self._here.get(page.user_id or 0)) is not None:
                self._here[page.user_id or 0] = (*known[:2], now)
        here = self._present()
        if relay and self.relay is not None:
            mine = {p.user_id for p in list(self.pages)}
            self.tell({"kind": "here", "people": [(i, *who) for i, who in here.items() if i in mine]})
        if here == self._shown:
            return
        self._shown = here
        everyone = json.dumps(self.people())
        for page in list(self.pages):
            if page.user_id is not None:
                page.tell("here", self._names(page) if page.blocked else everyone)

    def full(self, user_id: int) -> bool:
        return sum(p.user_id == user_id for p in list(self.pages)) >= PAGES

    def close(self, user_id: int) -> None:
        """An account may read no more (barred, or gone): its pages are told nothing further."""
        self._here.pop(user_id, None)
        self.end(p for p in list(self.pages) if p.user_id == user_id)

    def end(self, pages: Iterable[Page]) -> None:
        for page in pages:
            self.pages.discard(page)
            page.tell("closed", "")
