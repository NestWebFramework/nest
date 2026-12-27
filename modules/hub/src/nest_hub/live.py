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
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from nest_chat import Limits
from nest_chat.view import seen_by

from nest_hub.lines import face, for_one, names_in, told
from nest_hub.listing import word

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
        self.back: Callable[[int], None] = lambda _user_id: None  # one with a page open here is shown as being here again
        self.parted: Callable[[], bool] = lambda: False  # the list of rooms has their last words, and who is in each stands beside that one
        self.page_of: Callable[[int], str] = lambda _user_id: ""  # where a member's own page is
        self._here: dict[int, tuple[str, Any, float]] = {}  # account: (name, icon, last seen)
        self._where: dict[int, dict[str, float]] = {}  # account: the rooms they have open, and when that was last known
        self._hidden: dict[int, float] = {}  # who asked just now not to be shown: what another worker said before is not believed
        self._shown: Any = {}  # as the pages were last told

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
            self._word(what["room"], {"gone": what["ids"]})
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
        elif kind == "word":
            self._word(what["room"], what["word"], what["speaker"])
        elif kind == "bell":
            for page in list(self.pages):
                if page.user_id in what["users"]:
                    page.tell("bell", "")
        elif kind == "rooms":
            self.rooms()
        elif kind == "here":
            now = time.monotonic()
            for user_id, name, icon, *rooms in what["people"]:
                if now - self._hidden.get(int(user_id), -LINGER) >= LINGER:
                    self._here[int(user_id)] = (str(name), icon, now)
                    self._in(int(user_id), rooms[0] if rooms else (), came=bool(what.get("came")))
        elif kind == "unseen":
            self._unseen(int(what["user_id"]), bool(what["on"]))

    # --- what is said --------------------------------------------------------------------

    def _said(self, room: str, speaker: str, line: dict[str, Any]) -> None:
        named = names_in(line)
        theirs, mine = json.dumps(for_one(line, 0)), json.dumps({**for_one(line, 0), "mine": True})
        seen = json.dumps(for_one({**line, "marks": []}, None))  # a visitor learns the name alone
        for page in list(self.pages):
            own = page.user_id is not None and speaker == f"u{page.user_id}"
            if room not in page.rooms or speaker in page.blocked:
                continue
            if page.room == room:
                if page.user_id in named:
                    page.tell("said", json.dumps({**for_one(line, page.user_id), **({"mine": True} if own else {})}))
                else:
                    page.tell("said", mine if own else seen if page.user_id is None else theirs)
            elif not own:
                page.tell("new", room)
        if self.parted():
            self._word(room, word(line), speaker)

    def _word(self, room: str, said: dict[str, Any], speaker: str = "") -> None:
        """For the list of rooms on every page whose reader reads this one: its last words (``word``), or the numbers of those that went."""
        if self.parted():
            told = json.dumps({"room": room, **said})
            for page in list(self.pages):
                if room in page.rooms and speaker not in page.blocked:
                    page.tell("word", told)

    def _line(self, event: str, room: str, line: dict[str, Any], fact: dict[str, Any]) -> None:
        """A message said, or changed since (``fact``: nest_chat.view.facts), where it may be answered and signed: told to each
        page as its reader sees it, without what those they blocked wrote or put under it."""
        quote, given = fact["quote"] or {}, fact["given"]
        speakers = {fact["speaker"], quote.get("speaker"), *(speaker for _sign, _who, speaker in given)}
        named = {fact["account"], quote.get("account"), *(who for _sign, who, _speaker in given), *names_in(line)} - {None}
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
                made[seen] = json.dumps(told(for_one(line if page.user_id is not None else {**line, "marks": []}, page.user_id), mine))
            page.tell(event, made[seen])
        if event == "said" and self.parted():
            self._word(room, word(line), fact["speaker"])

    # --- who is here ---------------------------------------------------------------------

    def join(self, page: Page, name: str, icon: Any = None, *, unseen: bool = False) -> None:
        """``unseen``: its reader does not want it said that they are here."""
        self.pages.add(page)
        if page.user_id is not None:
            if not unseen:
                self.seen(page.user_id, name, icon, page.room)
            page.tell("here", self._names(page))
        page.tell("ready", "")  # from now on nothing is missed: the page asks for what came before

    def seen(self, user_id: int, name: str, icon: Any = None, room: str = "") -> None:
        """A member has a page open, or has just loaded one: of this room, or the list (""). Who does not want it said, the caller has asked."""
        rooms = self._open(user_id) | ({room} if room else set())
        new = user_id not in self._here or rooms != set(self._where.get(user_id, ()))
        self._hidden.pop(user_id, None)
        self._here[user_id] = (name, icon, time.monotonic())
        self._in(user_id, rooms, came=True)
        if new:
            self.tell({"kind": "here", "people": [(user_id, name, icon, sorted(rooms))], "came": True})

    def _open(self, user_id: int) -> set[str]:
        """The rooms they have open on this worker."""
        return {p.room for p in list(self.pages) if p.user_id == user_id and p.room}

    def _in(self, user_id: int, rooms: Iterable[str], *, came: bool) -> None:
        """They are in these rooms now; ``came``: and no more in those they came from."""
        rooms, now = set(rooms), time.monotonic()
        kept = {} if came else self._where.get(user_id, {})
        self._where[user_id] = {**kept, **dict.fromkeys(rooms | (self._open(user_id) if came else set()), now)}

    def in_room(self, room: str) -> list[int]:
        """The accounts that have a page of this room open now, on any worker (one gone lingers a little), without those who do not
        want it said. Whoever asks looks at who may know it: the room may be one they do not read, or have somebody they blocked."""
        now, here = time.monotonic(), self._present()
        return sorted(i for i, rooms in list(self._where.items()) if i in here and now - rooms.get(room, -LINGER) < LINGER)

    def _unseen(self, user_id: int, on: bool) -> None:
        """They want it no longer said that they are here, or let it be said again."""
        if on:
            self._hidden[user_id] = time.monotonic()
            self._where.pop(user_id, None)
            if self._here.pop(user_id, None) is not None:
                self._tell_here()
        else:
            self._hidden.pop(user_id, None)
            if any(p.user_id == user_id for p in list(self.pages)):
                self.back(user_id)

    def here(self) -> dict[int, str]:
        return {user_id: name for user_id, (name, _icon) in self._present().items()}

    def _present(self) -> dict[int, tuple[str, Any]]:
        """Who is here, by account: the name and the icon."""
        now = time.monotonic()
        for user_id, (_name, _icon, seen) in list(self._here.items()):
            if now - seen >= LINGER:
                self._here.pop(user_id, None)
                self._where.pop(user_id, None)
        return {user_id: (name, icon) for user_id, (name, icon, _seen) in list(self._here.items())}

    def _rooms_of(self, user_id: int) -> frozenset[str]:
        """The rooms they have open, on any worker."""
        now = time.monotonic()
        return frozenset(room for room, at in list(self._where.get(user_id, {}).items()) if now - at < LINGER)

    def people(self, blocked: Iterable[str] = (), *, me: int | None = None, room: str = "", reads: Collection[str] = ()) -> dict[str, Any]:
        """Who is here as a page lists them: by name, without those its reader blocked. Where the list has the rooms' last words
        (``parted``): by name those in its room alone, and ``here``, how many there are in all the rooms its reader reads and on the list
        of them; 0 when that is only the reader, and nothing at all of one who is in no room but those they do not read."""
        present, more = self._present(), {}
        if self.parted():
            where = {i: self._rooms_of(i) for i in present if f"u{i}" not in blocked}
            near = {i for i, rooms in where.items() if not rooms or not rooms.isdisjoint(reads)}
            more["here"] = len(near) if near - {me} else 0
            present = {i: present[i] for i in near if room and room in where[i]}
        names = [(name, f"u{i}", icon) for i, (name, icon) in present.items() if f"u{i}" not in blocked]
        names.sort(key=lambda x: x[0].casefold())
        shown = [face(*x) | ({"page": page} if (page := self.page_of(int(x[1][1:]))) else {}) for x in names[:SHOWN]]
        return {"people": shown, "more": max(0, len(names) - SHOWN), **more}

    def _names(self, page: Page) -> str:
        return json.dumps(self.people(page.blocked, me=page.user_id, room=page.room, reads=page.rooms))

    def refresh(self, relay: bool = False) -> None:
        """Every few seconds: those with a page open are still here; the pages hear of a change.
        ``relay``: the other workers too, before they think them gone."""
        now = time.monotonic()
        for page in list(self.pages):
            if (known := self._here.get(page.user_id or 0)) is not None:
                self._here[page.user_id or 0] = (*known[:2], now)
                if page.room:
                    self._where.setdefault(page.user_id or 0, {})[page.room] = now
        here = self._present()
        if relay and self.relay is not None:
            mine = {p.user_id for p in list(self.pages)}
            self.tell({"kind": "here", "people": [(i, *who, sorted(self._open(i))) for i, who in here.items() if i in mine]})
        if self._as_shown(here) != self._shown:
            self._tell_here()

    def _as_shown(self, here: dict[int, tuple[str, Any]]) -> Any:
        return (here, {i: self._rooms_of(i) for i in here}) if self.parted() else here

    def _tell_here(self) -> None:
        self._shown = self._as_shown(self._present())
        parted, everyone = self.parted(), json.dumps(self.people())
        for page in list(self.pages):
            if page.user_id is not None:
                page.tell("here", self._names(page) if page.blocked or parted else everyone)

    def full(self, user_id: int) -> bool:
        return sum(p.user_id == user_id for p in list(self.pages)) >= PAGES

    def close(self, user_id: int) -> None:
        """An account may read no more (barred, or gone): its pages are told nothing further."""
        self._here.pop(user_id, None)
        self._where.pop(user_id, None)
        self.end(p for p in list(self.pages) if p.user_id == user_id)

    def end(self, pages: Iterable[Page]) -> None:
        for page in pages:
            self.pages.discard(page)
            page.tell("closed", "")
