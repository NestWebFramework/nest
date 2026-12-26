"""A community's rooms over the chat: spaces, unread marks, who is here, live messages.

    from nest_hub import erase, latest
    latest(request)              # the last line of each room the reader may read, for a home page
    erase(request, user.id)      # all a member wrote in the rooms, deleted

Rooms made, renamed, moved and closed while the site runs: ``nest_hub.keeping``.

Without importing: ``host.lookup("hub.latest", request)``. An application that knows some web
addresses (a page of its guide) answers ``hub.card`` ({"url", "room"}: an address and the room it is
written in, whose readers all see the answer) with {title, note, colour}, and
a message with such a link shows it as a card; it may put small marks beside the names (``people.marks``).
Another module hears each message by answering the
chat's ``chat.said``.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from nest_auth import (
    active_user,
    current_user,
    icons_beside,
    icons_of,
    known_as,
    marks_beside,
    place_team,
    session_rights,
    session_token,
    token_id,
    users_by_ids,
    with_permissions,
)
from nest_chat import register
from nest_chat import service as chat
from starlette.concurrency import run_in_threadpool

from nest import ModuleHost
from nest.host import Live as Fresh
from nest.templating import local_zone
from nest_hub import keeping
from nest_hub.catalogue import Catalogue
from nest_hub.keeping import RoomError
from nest_hub.lines import line
from nest_hub.live import Live, Page
from nest_hub.marks import Marks
from nest_hub.rooms import PREFIX, HubPolicy, gate, parse, words
from nest_hub.web import day_said, erase, latest, router

__all__ = ["RoomError", "day_said", "erase", "keeping", "latest"]

EVERY = 5  # seconds between two looks at who is here and at the rooms, and two writings of the marks
STAFF_FOR = 60.0  # seconds the list of the team is believed


def _shut(room: Any) -> bool:
    return room is not None and room.closed_at is not None


def _reader(request: Any) -> list[int]:
    user = current_user(request)
    return [user.id] if user else []


def setup(host: ModuleHost) -> None:
    db = host.bound("nest.db")
    catalogue = Catalogue(db, parse(host.sections("hub")), lambda: host.state["keep_days"])
    live = Live(host.bound_if("nest.pubsub"), f"hub:{host.app_name}")
    marks = Marks(db)
    team: dict[str, Any] = {"at": None, "ids": set()}

    def names(request: Any, ids: list[int]) -> dict[int, str]:
        found = known_as(request.app.state.nest, db, ids)  # the names shown; never an email
        return {i: (u.name or f"#{i}") for i, u in found.items()}

    def staff(slug: str = "") -> set[int]:
        """Who is marked as the team in a room: as the application says (``place.team``), or whoever has a role."""
        if (told := place_team(host, f"hub:{slug}")) is not None:
            return told
        now = time.monotonic()
        if team["at"] is None or now - team["at"] > STAFF_FOR:
            team.update(at=now, ids=host.lookup("auth.entrusted") or set())
        return team["ids"]

    def say(text: Any, locale: str) -> str:
        """A room's text in a language, outside a page."""
        return words(text, host.translator(locale).scoped("hub")[0], locale)

    def limits() -> chat.Limits:
        return host.lookup("chat.limits") or chat.Limits()

    def card(url: str, room: str) -> Any:
        try:
            return host.lookup("hub.card", {"url": url, "room": room})
        except Exception:  # noqa: BLE001 - the message is shown without it
            host.log.exception("hub.card failed")
            return None

    def show(m: dict[str, Any]) -> dict[str, Any]:
        slug = str(m["room"]).removeprefix(PREFIX)
        return line(m, zone=local_zone(limits().timezone), staff=staff(slug), ask=lambda url: card(url, slug))

    def marked(said: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """These messages with the marks beside their writers' names, asked for all at once."""
        found = marks_beside(host, {int(m["speaker"][1:]) for m in said if m["speaker"][1:].isdigit()})
        return [{**m, "marks": found.get(int(m["speaker"][1:]), [])} if m["speaker"][1:].isdigit() else m for m in said]

    def pictured(said: list[dict[str, Any]], request: Any = None) -> list[dict[str, Any]]:
        """These messages with their writers' icons, asked for all at once (``request``: once for its page too)."""
        ids = {int(m["speaker"][1:]) for m in said if m["speaker"][1:].isdigit()}
        found = icons_beside(host, ids) if request is None else icons_of(request, {*ids, *_reader(request)})
        return [{**m, "icon": found.get(int(m["speaker"][1:]))} if m["speaker"][1:].isdigit() else m for m in said]

    # --- what happens in the chat, told to the open pages ---------------------------------

    def slug_of(key: str) -> str | None:
        slug = str(key).removeprefix(PREFIX)
        return slug if slug != key and slug in catalogue.rooms else None

    def said(m: Any) -> None:
        if slug := slug_of(m["room"]):
            live.tell({"kind": "said", "room": slug, "speaker": m["speaker"], "line": show(pictured(marked([m]))[0])})

    def judged(what: Any) -> None:
        if what["hidden"] and (slug := slug_of(what["room"])):
            live.tell({"kind": "gone", "room": slug, "ids": [what["id"]]})

    def blocked(what: Any) -> None:
        live.tell({"kind": "block", **{k: what[k] for k in ("user_id", "speaker", "on")}})

    host.answer("chat.said", said)
    host.answer("chat.judged", judged)
    host.answer("chat.blocked", blocked)

    # --- an account's own words, and its end ----------------------------------------------

    def wipe(user_id: int) -> int:
        gone = chat.erase(db, user_id, PREFIX)
        for key, ids in gone.items():
            if slug := slug_of(key):
                live.tell({"kind": "gone", "room": slug, "ids": ids})
        return sum(len(ids) for ids in gone.values())

    def forget(user_id: Any) -> bool:
        """account.forget: what a member wrote here goes with them, and what they read (whom they blocked: the chat)."""
        live.close(int(user_id))
        wipe(int(user_id))
        marks.forget(int(user_id))
        return True

    def copy(user_id: Any) -> dict[str, Any]:
        """account.export: how far they read in each room they read now. A mark is kept of the others too, since their first
        visit; its room's address is made of its name, which they are not to learn."""
        user = users_by_ids(db, [int(user_id)]).get(int(user_id))
        theirs = readable(host.lookup("auth.rights", user) or user, catalogue.rooms) if user else ()
        return {"read_until_message": {room: last for room, last in marks.of(int(user_id)).items() if room in theirs}}

    host.answer("account.forget", forget)
    host.answer("account.join", lambda ask: marks.join(ask["s"], ask["old"], ask["new"]))  # (what was said: the chat)
    host.answer("account.export", copy)
    host.answer("hub.latest", lambda request: latest(request))
    host.answer("hub.place", catalogue.place)

    # --- the pages' live connection -------------------------------------------------------

    def may_follow(request: Any, name: str) -> bool:  # "-": the list of rooms, of what one may read
        room = catalogue.rooms.get(name.removeprefix("hub.live."))
        return name == "hub.live.-" or (room is not None and gate(host, room, current_user(request)).read)

    def readable(user: Any, there: Any) -> frozenset[str]:
        memo: dict[Any, Any] = {}
        return frozenset(r.slug for r in there.values() if gate(host, r, user, memo).read)

    async def connect(request: Any, name: str, send: Any) -> Page | None:
        user, slug = current_user(request), name.removeprefix("hub.live.")
        live.app, there = request.app, catalogue.rooms
        page = Page(
            user.id if user else None,
            "" if slug == "-" else slug,
            await run_in_threadpool(readable, user, there),
            send,
            known=frozenset(there),
            shut=_shut(there.get(slug)),
        )
        called, icon = "", None
        if user is not None:
            if live.full(user.id):
                return None
            token = session_token(request)
            page.session = token_id(token) if token else ""
            page.blocked = await run_in_threadpool(chat.blocked, db, user.id)
            called = (await run_in_threadpool(names, request, [user.id])).get(user.id, "")
            icon = (await run_in_threadpool(icons_of, request, [user.id])).get(user.id)
        live.join(page, called, icon)
        return page

    host.realtime.topic(
        "hub.live.*", authorize=may_follow, connect=connect, disconnect=live.pages.discard
    )

    def close_gone(only: int | None = None) -> None:
        """The pages of an account barred, those opened with a sign-in since ended, those of a member who may
        read other rooms than when they were opened (a role given or taken away), and those of a room closed, opened
        again or gone since."""
        there = catalogue.rooms
        for user_id in {p.user_id for p in list(live.pages) if only is None or p.user_id == only} - {None}:
            user = active_user(db, user_id)
            if user is None:
                live.close(user_id)
                continue
            theirs = [p for p in list(live.pages) if p.user_id == user_id]
            now: dict[str, Any] = {}  # what each sign-in reads at this moment (None: it ended)
            for session in {p.session for p in theirs}:
                asks = session_rights(live.app, session) if session else with_permissions(live.app, user)
                now[session] = readable(asks, there) if asks is not None else None
            live.end([p for p in theirs if now[p.session] is None or not p.stays(now[p.session], there)])
        if only is None and (visitors := [p for p in list(live.pages) if p.user_id is None]):
            reads = readable(None, there)
            live.end([p for p in visitors if not p.stays(reads, there)])

    def rooms_changed() -> None:
        """Here, or in another worker: one made is heard from now on, on the pages open already."""
        catalogue.look()
        close_gone()

    live.look, live.rooms = close_gone, rooms_changed
    # what this member may read has changed (None: every member): their open pages are looked at now
    host.answer("place.changed", lambda user_id: live.tell({"kind": "changed", "user_id": user_id}))

    def held(may: Any, user_id: int) -> Any:
        """Until when this member may not write where ``may`` holds (nest_auth.Place), or None: a mute for
        everywhere, one for that part of the site, or what the application says."""
        ends = [may.held, chat.muted_until(db, user_id), chat.muted_until(db, user_id, scope=may.scope) if may.scope else None]
        return max((x for x in ends if x is not None), default=None)

    @host.background
    async def _often() -> None:
        live.loop, n, known = asyncio.get_running_loop(), 0, None
        while True:
            await asyncio.sleep(EVERY)
            n += 1
            try:
                live.refresh(relay=n % 5 == 0)
                await run_in_threadpool(marks.flush)
                was, known = known, await run_in_threadpool(catalogue.look)
                if n % 12 == 0 or known is not was:
                    await run_in_threadpool(close_gone)
            except Exception:  # noqa: BLE001 - the database is away: again in a moment
                host.log.exception("hub: the marks were not written, or the rooms not looked at")

    host.background(live.listen)

    @host.background(single=True)
    async def _old_messages() -> None:
        """Also in the rooms where nobody writes any more, and in those taken out of the list."""
        await asyncio.sleep(60)
        while True:
            try:
                await run_in_threadpool(chat.tidy, db, PREFIX, host.state["keep_days"])
                await run_in_threadpool(marks.forget_gone)
            except Exception:  # noqa: BLE001 - tried again later
                host.log.exception("hub: old messages were not deleted")
            await asyncio.sleep(6 * 3600)

    host.on_shutdown(marks.flush)
    host.state.update(
        base="" if host.route in (None, "/") else host.route,
        keep_days=host.live("keep_days", int),
        sign_in=host.live("sign_in", str),
        title_most=host.live("title_most", int),
        about_most=host.live("about_most", int),
        rooms_most=host.live("rooms_most", int),
        spaces=Fresh(lambda: catalogue.spaces),  # as they are when asked for
        rooms=Fresh(lambda: catalogue.rooms),
        catalogue=catalogue,
        languages=Fresh(lambda: list(dict.fromkeys([host.default_language, *host.languages]))),  # the site's own first
        say=say,
        live=live,
        marks=marks,
        names=names,
        staff=staff,
        limits=limits,
        show=show,
        marked=marked,
        pictured=pictured,
        erase=wipe,
        held=held,
    )
    register(PREFIX, HubPolicy(names))
    host.mount(router)
