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

Where the chat's settings let a message be answered, signed, corrected or deleted by its writer, the rooms show it, live too;
what a page is told of a message is made for its reader (``live``, over ``nest_chat.view``).

Who has a room open now: ``host.lookup("hub.here", slug)``, account numbers, whatever the worker. One of whom ``people.unseen``
is true is nowhere among them, nor among those the pages list; ``people.unseen_changed`` ({user_id, unseen}) tells that it changed.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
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
from nest_chat import register, view
from nest_chat import service as chat
from starlette.concurrency import run_in_threadpool

from nest import ModuleHost, local_path
from nest.host import Live as Fresh
from nest.templating import local_zone
from nest.text import smileys, unmarked
from nest_hub import bell, keeping
from nest_hub.catalogue import Catalogue
from nest_hub.keeping import RoomError
from nest_hub.lines import accounts, line, with_each
from nest_hub.listing import word
from nest_hub.live import Live, Page
from nest_hub.marks import Marks
from nest_hub.naming import Names
from nest_hub.rooms import PREFIX, HubPolicy, gate, parse, words
from nest_hub.web import day_said, erase, first_words, latest, router

__all__ = ["RoomError", "day_said", "erase", "first_words", "keeping", "latest"]

EVERY = 5  # seconds between two looks at who is here and at the rooms, and two writings of the marks
STAFF_FOR = 60.0  # seconds the list of the team is believed
AT_ONCE = 50  # messages changed together that are told one by one; of more, the pages ask again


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
        found = known_as(request.app.state.nest if request else host, db, ids)  # the names shown; never an email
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
        """What the chat lets be done; and with ``first_days``, that it keeps which message is somebody's first."""
        found = host.lookup("chat.limits") or chat.Limits()
        return replace(found, mark_first=True) if host.state["first_days"] > 0 else found

    def worded(body: str) -> str:
        """A message's text as it is shown, but for its marks: the names in it are found by their places."""
        return smileys(body) if host.state["smileys"] else body

    def plainly(body: str) -> str:
        """Its words alone, for a line of a list, a notice, a quote."""
        return unmarked(worded(body)) if host.state["bold"] else worded(body)

    def page_of(user_id: int) -> str:
        """Where a member's own page is, if the application has such pages (``people.page``)."""
        if not host.answered("people.page"):
            return ""
        try:
            return local_path(str(host.lookup("people.page", user_id) or ""), "")
        except Exception:  # noqa: BLE001 - their name leads nowhere
            host.log.exception("people.page failed")
            return ""

    def unseen(user_id: int) -> bool:
        """Whether they do not want it said that they are here. Not known: it is not said."""
        try:
            return bool(host.lookup("people.unseen", user_id))
        except Exception:  # noqa: BLE001
            host.log.exception("people.unseen failed: not shown")
            return True

    naming = Names(host, db, lambda: bool(host.state["mentions"]))

    def card(url: str, room: str) -> Any:
        try:
            return host.lookup("hub.card", {"url": url, "room": room})
        except Exception:  # noqa: BLE001 - the message is shown without it
            host.log.exception("hub.card failed")
            return None

    def show(m: dict[str, Any], in_room: bool = False) -> dict[str, Any]:
        """``in_room``: as a line of its room, not alone or beside those of others (with ``grouped``: under its day)."""
        slug, by_day = str(m["room"]).removeprefix(PREFIX), in_room and bool(host.state["grouped"])
        if m["speaker"][:1] == "u" and m["speaker"][1:].isdigit() and (page := page_of(int(m["speaker"][1:]))):
            m = {**m, "page": page}
        return line(m, zone=local_zone(limits().timezone), staff=staff(slug), ask=lambda url: card(url, slug), by_day=by_day,
                    faces=bool(host.state["smileys"]), marks=bool(host.state["bold"]), first_days=host.state["first_days"])  # fmt: skip

    def with_names(said: list[dict[str, Any]], slug: str, *, fresh: bool = False) -> list[dict[str, Any]]:
        """These messages of a room with the members they name (``names``; not there where it is not known), looked for all at once.
        ``fresh``: anew, for those who are told."""
        found = naming.find(catalogue.rooms.get(slug), [worded(m["body"]) for m in said], fresh=fresh)
        return said if found is None else [{**m, "names": names} for m, names in zip(said, found, strict=True)]

    def renamed(said: list[dict[str, Any]], request: Any = None) -> list[dict[str, Any]]:
        """These messages, and those they answer, under the names their writers have now, not those they were written with."""
        ids = accounts(said)
        found = names(request, list(ids)) if ids else {}
        return with_each(said, lambda who, m: {"name": found.get(who) or m["name"]})

    def marked(said: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """These messages with the marks beside their writers' names, asked for all at once."""
        found = marks_beside(host, {int(m["speaker"][1:]) for m in said if m["speaker"][1:].isdigit()})
        return [{**m, "marks": found.get(int(m["speaker"][1:]), [])} if m["speaker"][1:].isdigit() else m for m in said]

    def pictured(said: list[dict[str, Any]], request: Any = None) -> list[dict[str, Any]]:
        """These messages with their writers' icons, asked for all at once (``request``: once for its page too)."""
        ids = accounts(said)
        found = icons_beside(host, ids) if request is None else icons_of(request, {*ids, *_reader(request)})
        return with_each(said, lambda who, _m: {"icon": found.get(who)} if who else {})

    # --- what happens in the chat, told to the open pages ---------------------------------

    def slug_of(key: str) -> str | None:
        slug = str(key).removeprefix(PREFIX)
        return slug if slug != key and slug in catalogue.rooms else None

    def tell_lines(event: str, slug: str, some: list[Any], *, written: bool = True) -> list[dict[str, Any]]:
        """Messages (or their numbers) with what is known of them, once for all pages: each is told what its reader may see.
        ``written``: their words are new, and whom they name is told."""
        facts = with_names(pictured(marked(renamed(view.facts(db, some, words=plainly)))), slug, fresh=written)
        for fact in facts:
            known = {k: v for k, v in fact.items() if k not in ("name", "icon", "marks", "names")}
            live.tell({"kind": "line", "event": event, "room": slug, "line": show(fact, in_room=True), "fact": known})
        return facts

    def tell_bell(slug: str, m: dict[str, Any], account: int | None) -> None:
        """Whom a message answers, and whom it names, by the bell: those who may read the room (whom they blocked: the bell knows)."""
        room, original = catalogue.rooms.get(slug), (m.get("quote") or {}).get("account")
        if room is None or account is None:
            return
        if original and original != account and naming.readers(room, [original], fresh=True):
            bell.answered(db, m["id"], room.key, original, account)
        naming.tell(room, m["id"], [whose for _start, _end, whose in m.get("names", ())], account)

    def said(m: Any) -> None:
        if not (slug := slug_of(m["room"])):
            return
        if limits().lively:
            for fact in tell_lines("said", slug, [m]):
                tell_bell(slug, fact, fact["account"])
        else:
            m = with_names(pictured(marked([m])), slug, fresh=True)[0]
            live.tell({"kind": "said", "room": slug, "speaker": m["speaker"], "line": show(m, in_room=True)})
            tell_bell(slug, m, next(iter(accounts([m])), None))

    def changed(what: Any) -> None:
        """Corrected, or with other signs under them."""
        if not (slug := slug_of(what["room"])):
            return
        if len(what["ids"]) > AT_ONCE:
            live.tell({"kind": "again", "room": slug})
        else:
            corrected = what.get("what") == "edit"
            facts = tell_lines("changed", slug, list(what["ids"]), written=corrected)
            for fact in facts if corrected and live.parted() else ():
                live.tell({"kind": "word", "room": slug, "word": word(show(fact)) | {"again": True}, "speaker": fact["speaker"]})
            for fact in facts if corrected else ():  # (a name added is told, one taken out no more; those told already are not told again)
                if "names" in fact:
                    named = [whose for _start, _end, whose in fact["names"]]
                    bell.corrected(db, fact["id"], named)
                    naming.tell(catalogue.rooms[slug], fact["id"], named, fact["account"] or 0)

    def gone(what: Any) -> None:
        """Deleted by their writer."""
        if slug := slug_of(what["room"]):
            bell.gone(db, what["ids"])
            live.tell({"kind": "gone", "room": slug, "ids": list(what["ids"])})

    def judged(what: Any) -> None:
        if what["hidden"] and (slug := slug_of(what["room"])):
            live.tell({"kind": "gone", "room": slug, "ids": [what["id"]]})

    def blocked(what: Any) -> None:
        live.tell({"kind": "block", **{k: what[k] for k in ("user_id", "speaker", "on")}})

    host.answer("chat.said", said)
    host.answer("chat.changed", changed)
    host.answer("chat.gone", gone)
    host.answer("chat.judged", judged)
    host.answer("chat.blocked", blocked)
    host.answer("people.unseen_changed", lambda what: live.tell({"kind": "unseen", "user_id": int(what["user_id"]), "on": bool(what["unseen"])}))
    host.answer("hub.here", lambda slug: live.in_room(str(slug)) if str(slug) in catalogue.rooms else None)

    bell.answer(host, db, lambda users: live.tell({"kind": "bell", "users": users}))

    # --- an account's own words, and its end ----------------------------------------------

    def wipe(user_id: int) -> int:
        under = chat.unsign(db, user_id, PREFIX)
        gone = chat.erase(db, user_id, PREFIX)
        bell.gone(db, [n for ids in gone.values() for n in ids])
        for key, ids in gone.items():
            if slug := slug_of(key):
                live.tell({"kind": "gone", "room": slug, "ids": ids})
        for key, ids in under.items():
            host.gather("chat.changed", {"room": key, "ids": ids, "what": "signs"})
        return sum(len(ids) for ids in gone.values())

    def forget(user_id: Any) -> bool:
        """account.forget: what a member wrote here goes with them, their signs, and what they read (whom they blocked: the chat)."""
        live.close(int(user_id))
        wipe(int(user_id))
        marks.forget(int(user_id))
        bell.forget(db, int(user_id))
        return True

    def join(ask: dict[str, Any]) -> Any:
        """account.join: how far they read, and what they were told (what was said: the chat)."""
        bell.join(ask["s"], ask["old"], ask["new"])
        return marks.join(ask["s"], ask["old"], ask["new"])

    def copy(user_id: Any) -> dict[str, Any]:
        """account.export: how far they read in each room they read now. A mark is kept of the others too, since their first
        visit; its room's address is made of its name, which they are not to learn."""
        user = users_by_ids(db, [int(user_id)]).get(int(user_id))
        theirs = readable(host.lookup("auth.rights", user) or user, catalogue.rooms) if user else ()
        return {"read_until_message": {room: last for room, last in marks.of(int(user_id)).items() if room in theirs}, **bell.export(db, int(user_id))}

    host.answer("account.forget", forget)
    host.answer("account.join", join)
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

    def writes(room: Any, user: Any) -> bool:
        may = gate(host, room, user) if room is not None and user is not None else None
        return may is not None and may.write and held(may, user.id) is None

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
            write=await run_in_threadpool(writes, there.get(slug), user),
        )
        called, icon, hidden = "", None, False
        if user is not None:
            if live.full(user.id):
                return None
            token = session_token(request)
            page.session = token_id(token) if token else ""
            page.blocked = await run_in_threadpool(chat.blocked, db, user.id)
            called = (await run_in_threadpool(names, request, [user.id])).get(user.id, "")
            icon = (await run_in_threadpool(icons_of, request, [user.id])).get(user.id)
            hidden = await run_in_threadpool(unseen, user.id)
        live.join(page, called, icon, unseen=hidden)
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

    def back(user_id: int) -> None:
        """One with a page open may be shown again among those who are here."""
        if not unseen(user_id) and user_id in (called := names(None, [user_id])):
            live.seen(user_id, called[user_id], icons_beside(host, [user_id]).get(user_id))

    def reads_other(user_id: int | None) -> None:
        """What this member (None: every member) may read has changed; said in this worker or in another."""
        naming.forget(user_id)
        close_gone(user_id)

    live.look, live.rooms, live.limits, live.back, live.page_of = reads_other, rooms_changed, limits, back, page_of
    live.parted = lambda: bool(host.state["last_words"])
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
                await run_in_threadpool(bell.tidy, db)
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
        pinned_most=host.live("pinned_most", int),
        last_words=host.live("last_words", bool),
        quiet_days=host.live("quiet_days", int),
        grouped=host.live("grouped", bool),
        smileys=host.live("smileys", bool),
        bold=host.live("marks", bool),
        mentions=host.live("mentions", bool),
        first_days=host.live("first_days", int),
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
        cut=lambda body, *most: view.cut(plainly(body), *most),  # the first words of a message, as its answers quote them
        worded=plainly,
        with_names=with_names,
        naming=naming,
        unseen=unseen,
        page_of=page_of,
        show=show,
        marked=marked,
        pictured=pictured,
        renamed=renamed,
        erase=wipe,
        held=held,
    )
    register(PREFIX, HubPolicy(names))
    host.mount(router)
