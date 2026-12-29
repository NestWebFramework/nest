"""The hub's pages: the rooms, a room, a message's menu, the members one blocked. All work without
scripts; hub.js asks the same addresses for JSON (Accept) or for a page's content (X-Nest-Embed)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from nest_auth import (
    ActRefused,
    CurrentUser,
    Place,
    asks_why,
    current_user,
    icons_of,
    may_judge,
    place_memo,
    place_shown,
    require_user,
    stop_choices,
)
from nest_chat import (
    SIGN_WORDS,
    ChatError,
    acts,
    judge_message,
    lift_mute,
    mute_author,
    tell_changed,
    tell_gone,
    view,
)
from nest_chat import service as chat
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import bound, local_path, render, translator
from nest.host import module_state
from nest.templating import local_time, local_zone
from nest_hub import listing
from nest_hub.lines import DAYS, MONTHS, face, for_one, places, told
from nest_hub.models import utcnow
from nest_hub.rooms import Room, called, gate, pinned_now, space_of, words

router = APIRouter()
MOST = 2**31 - 1  # a message's number, as the databases keep it
UNREAD = 99  # beyond: "99+"


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "hub")


def _number(text: Any) -> int:
    """A form's whole number, 0 when it is none (or longer than any here)."""
    text = str(text or "")
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 10 else 0


def _words(request: Request) -> Any:
    """A room's text in the page's language."""
    t = translator(request)
    _ = t.scoped("hub")[0]
    return lambda text: words(text, _, t.locale)


def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


def _json(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


def _sign_in(request: Request) -> str:
    """Where a visitor signs in: the application's page, or the accounts' (and back here after)."""
    own = local_path(_state(request)["sign_in"], "")
    if own:  # with what follows of its own (/enter?next=/), it is left as written
        return own if "?" in own else f"{own}?next={quote(request.url.path)}"
    nest = request.app.state.nest
    return f"{nest.module_url('auth', 'login') or '/login'}?next={quote(request.url.path)}"


def may(request: Request, room: Room) -> Place:
    """What the reader may do in this room (rooms.gate), asked once a request."""
    return gate(request.app.state.nest, room, current_user(request), place_memo(request))


def _room(request: Request, slug: str) -> Room:
    """The room, if its reader may read it; a visitor is sent to sign in for the members' ones. Of the
    team's own the others learn nothing: there is no such room. Nor is there, for one who may not read
    it, where the application says who may (``place.access``)."""
    room, said = _state(request)["rooms"].get(slug), request.app.state.nest.answered("place.access")
    if room is None or ((said or room.read == "staff") and not may(request, room).read):
        raise HTTPException(404)
    if not may(request, room).read:
        if request.method == "GET" and not _wants_json(request):
            raise HTTPException(303, headers={"Location": _sign_in(request)})
        raise HTTPException(401, "sign in required")
    return room


def _renamed(request: Request, said: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The messages under the names their writers have now, not those they were written with."""
    return _state(request)["renamed"](said, request)


def _shown(request: Request, db: Any, room: Room, said: list[Any]) -> list[dict[str, Any]]:
    """Messages of this room (as the chat gives them, or their numbers) as this reader sees them there."""
    user, state = current_user(request), _state(request)
    limits, me = state["limits"](), f"u{user.id}" if user else ""
    if limits.lively:
        said = view.lines(db, said, user_id=user.id if user else None, limits=limits, write=_writes(request, room, user), words=state["worded"])
    said = state["with_names"](_renamed(request, said), room.slug)
    if user is not None:  # (a visitor sees the names alone)
        said = state["marked"](said)
    said = state["pictured"](said, request)
    lines = [for_one(state["show"](m, in_room=True), user.id if user else None) for m in said]
    if limits.lively:
        return [told(line, m) for line, m in zip(lines, said, strict=True)]
    return [{**line, "mine": m["speaker"] == me} for line, m in zip(lines, said, strict=True)]


def _most(request: Request) -> int:
    return max(1, min(_state(request)["limits"]().history, 199))


def _lines(request: Request, db: Any, room: Room, before: int = 0) -> tuple[list[dict[str, Any]], bool]:
    """The room's last messages (before one), as shown to this reader; whether there are older."""
    user, most = current_user(request), _most(request)
    found = chat.history(
        db, room.key, before=before or None, limit=most + 1, user_id=user.id if user else None
    )
    return _shown(request, db, room, found[-most:]), len(found) > most


def _held(request: Request, room: Room, user: CurrentUser) -> Any:
    """Until when the reader may not write here (a mute), or None; asked once a request."""
    known = getattr(request.state, "hub_held", None)
    if known is None:
        known = request.state.hub_held = {}
    if room.slug not in known:
        known[room.slug] = _state(request)["held"](may(request, room), user.id)
    return known[room.slug]


def _writes(request: Request, room: Room, user: CurrentUser | None) -> bool:
    return user is not None and may(request, room).write and _held(request, room, user) is None


def _called(request: Request, room: Room) -> tuple[str, str]:
    """Its space's name, and its own away from its space (rooms.called)."""
    return called(_state(request)["spaces"], room, _words(request))


def _spaces(request: Request, db: Any, marks: dict[str, int], here: Room | None) -> list[dict[str, Any]]:
    """The rooms this reader may read, by space, with how many messages wait in each. Beside a room of a space apart,
    the other spaces apart are left out."""
    user, state, say = current_user(request), _state(request), _words(request)
    waiting: dict[str, int] = {}
    if user is not None:
        after = {r.key: marks.get(r.slug, 0) for r in state["rooms"].values() if (here is None or r.slug != here.slug) and may(request, r).read}
        waiting = chat.unread(db, after, user_id=user.id, most=UNREAD + 1)
    out, spaces = [], state["spaces"]
    mine = space_of(spaces, here) if here is not None else None
    for space in spaces:
        if mine is not None and mine.apart and space.apart and space is not mine:
            continue
        rooms = [
            {
                "slug": r.slug,
                "title": say(r.title),
                "colour": r.colour,
                "href": f"{state['base']}/{r.slug}",
                "unread": waiting.get(r.key, 0),
                "here": here is not None and r.slug == here.slug,
                "closed": r.closed_at is not None,
            }
            for r in space.rooms
            if may(request, r).read
        ]
        if rooms:
            out.append({"title": say(space.title), "rooms": rooms, "apart": space.apart})
    return out


def _last_words(request: Request, db: Any, spaces: list[dict[str, Any]]) -> dict[str, Any]:
    """The same list with the last words of each room, and those silent for long apart (listing.dress)."""
    user, state = current_user(request), _state(request)
    rooms, zone, now = state["rooms"], local_zone(state["limits"]().timezone), utcnow()
    _ = translator(request).scoped("hub")[0]
    found = _renamed(request, list(chat.lasts(db, [rooms[r["slug"]].key for s in spaces for r in s["rooms"]], user_id=user.id if user else None).values()))
    lasts = {m["room"]: listing.last(m, state["cut"]) for m in found}
    quiet = listing.dress(spaces, rooms, lasts, days=state["quiet_days"], now=now, when=lambda at: listing.ago(at, now, zone, _))
    return {"quiet": quiet, "ago": listing.spoken(zone, _)}


def _marks(request: Request, db: Any) -> dict[str, int]:
    """How far the reader has read each room. At their first visit all that was said before it
    counts as read; a room added later is new to them from its first message."""
    user, state = current_user(request), _state(request)
    if user is None:
        return {}
    found = state["marks"].of(user.id)
    if not found:
        lasts = chat.lasts(db, [r.key for r in state["rooms"].values()])
        for r in state["rooms"].values():
            found[r.slug] = lasts[r.key]["id"] if r.key in lasts else 0
        state["marks"].write({(user.id, slug): last for slug, last in found.items()})
    return found


def _page(request: Request, db: Any, room: Room | None = None, *, status: int = 200, **more: Any) -> Any:
    user, state, say = current_user(request), _state(request), _words(request)
    marks, template = more.pop("marks", None), more.pop("template", "hub/hub.html")
    if marks is None:
        marks = _marks(request, db)
    people = me = None
    if user is not None:
        name = state["names"](request, [user.id]).get(user.id, "")
        icon = icons_of(request, [user.id]).get(user.id)
        me = {**face(name, f"u{user.id}", icon), "staff": user.id in state["staff"](room.slug if room is not None else "")}
        if not state["unseen"](user.id):
            state["live"].seen(user.id, name, icon, room.slug if room is not None else "")
        people = state["live"].people(chat.blocked(db, user.id), me=user.id, room=room.slug if room is not None else "",
                                      reads={r.slug for r in state["rooms"].values() if may(request, r).read})  # fmt: skip
    values = {
        "room": None,
        "lively": False,
        "faces": state["smileys"],
        "marking": state["bold"],
        "firsts": state["first_days"] > 0,
        "naming": user is not None and state["naming"].on(),
        "pages": user is not None and request.app.state.nest.answered("people.page"),
        "moment": f"{utcnow().isoformat(timespec='milliseconds')}Z",
        "latest": latest(request) if room is None and not state["last_words"] else [],
        "hidden_rooms": user is None and not request.app.state.nest.answered("place.access")
        and any(r.read == "members" for r in state["rooms"].values()),
        **more,
    }
    if room is not None:
        values["room"] = {
            "slug": room.slug, "title": say(room.title), "about": say(room.about), "colour": room.colour,
            "called": _called(request, room)[1], "closed": _closed(request, room),
        }  # fmt: skip
        values["place"] = place_shown(request, may(request, room))
        values["judges"] = may(request, room).judge
        values["pinned"] = _pinned(request, room)
    spaces = _spaces(request, db, marks, room)
    if state["last_words"]:
        values |= _last_words(request, db, spaces)
    return render(
        request,
        template,
        status_code=status,
        base=state["base"],
        at=f"{state['base']}/{room.slug}" if room is not None else "",
        say=say,
        spaces=spaces,
        most=UNREAD,
        people=people,
        me=me,
        writes=user is not None and request.app.state.nest.lookup("people.write", user.id) is not None,
        reports=_waiting(request, db) if user else None,
        sign_in=None if user else _sign_in(request),
        **values,
    )


def _pinned(request: Request, room: Room) -> dict[str, str] | None:
    """The line at the head of the room, in the reader's language."""
    line = pinned_now(room, utcnow())
    return line and {"words": _state(request)["worded"](_words(request)(line.words)), "to": line.to}


def day_said(request: Request, at: Any) -> str:
    """The day of a moment kept in UTC, with its month in words, where the site is: "26 March"; of another year, "26 March 2027"."""
    zone, _ = local_zone(_state(request)["limits"]().timezone), translator(request).scoped("hub")[0]
    day, month, year = (int(x) for x in local_time(at, zone, "%d %m %Y").split())
    said = f"{day} {_(MONTHS[month - 1])}"
    return said if str(year) == local_time(utcnow(), zone, "%Y") else f"{said} {year}"


def _closed(request: Request, room: Room) -> str:
    """That the room is closed, until which day it is there, and that its messages go as everywhere, each in its turn; "" while
    it is open."""
    gone = _state(request)["catalogue"].gone_at(room)
    if gone is None:
        return ""
    return translator(request).scoped("hub")[1](
        "The room is closed. It stays in the list until {day}, and each message is deleted {n} day after it was written.",
        "The room is closed. It stays in the list until {day}, and each message is deleted {n} days after it was written.",
        _state(request)["keep_days"], day=day_said(request, gone),
    )  # fmt: skip


def _muted(request: Request, room: Room, user: CurrentUser) -> str:
    """Until when a moderator keeps the reader from writing here; "" when nobody does."""
    until = _held(request, room, user)
    return chat.told(until, _state(request)["limits"]().timezone)["until"] if until else ""


def _room_page(
    request: Request, db: Any, room: Room, *, before: int = 0, around: int = 0, answer: int = 0, status: int = 200, **more: Any
) -> Any:
    """``around``: opened at a message of longer ago; ``answer``: the message the writing box answers."""
    user, state = current_user(request), _state(request)
    limits, error, past = state["limits"](), more.pop("error", ""), bool(before)
    _ = translator(request).scoped("hub")[0]
    shown, older = _lines(request, db, room, before)
    if around and limits.lively and all(m["id"] != around for m in shown):
        found = view.around(db, room.key, around, limit=_most(request), user_id=user.id if user else None)
        if found is None:  # deleted, hidden, of somebody blocked, or never there: which of them is not said
            status, error = 404, error or _("The message is no longer here.")
        else:
            shown, older, past = _shown(request, db, room, found["messages"]), found["older"], found["newer"]
    answered = _answered(request, db, room, answer) if answer and limits.replies and _writes(request, room, user) else None
    if answer and limits.replies and answered is None:
        error = error or _("The message you answer is no longer here.")
    marks = _marks(request, db)
    read, new = marks.get(room.slug, 0), None
    if user is not None and shown and not past:
        new = next((m["id"] for m in shown if m["id"] > read and not m["mine"]), None)  # where they had stopped
        if shown[-1]["id"] > read:
            state["marks"].write({(user.id, room.slug): shown[-1]["id"]})
    if state["grouped"]:
        zone = local_zone(limits.timezone)
        shown = places(shown, zone=zone, new=new, _=_)
        more["days"] = {**_day_words(_), "zone": zone.key}
    if limits.lively:
        more |= {"lively": True, "answered": answered, "limits": limits, "sign_words": SIGN_WORDS,
                 "latest_line": next((m["id"] for m in reversed(shown) if not m["mine"] and m["may"]["reply"]), 0) if not past else 0}  # fmt: skip
    return _page(
        request, db, room, status=status, marks=marks, lines=shown, older=older, before=past, new=new,
        staff_only=room.write != "everyone",
        write=may(request, room).write,
        muted=_muted(request, room, user) if user else "",
        max_length=limits.max_length,
        **{"error": error, "typed": "", **more},
    )  # fmt: skip


def _day_words(_: Any) -> dict[str, Any]:
    """The words a day is said with, for the script: as ``lines.date`` says it."""
    return {
        "today": _("Today"), "yesterday": _("Yesterday"), "days": [_(x) for x in DAYS], "months": [_(x) for x in MONTHS],
        "form": _("{weekday}, {day} {month}"), "with_year": _("{weekday}, {day} {month} {year}"),
    }  # fmt: skip


def _answered(request: Request, db: Any, room: Room, number: int) -> dict[str, Any] | None:
    """The message the box answers, as the line above the box says it; None: it is not there for this reader."""
    m = chat.message(db, room.key, number) if number <= MOST else None
    found = _shown(request, db, room, [chat.as_dict(m)]) if m is not None else []
    if not found:
        return None
    icon = found[0]["icon"]
    return {"id": m.id, "name": found[0]["name"], "mine": found[0]["mine"], "text": _state(request)["cut"](m.body), "ink": icon["colour"] if icon else ""}


@router.get("/")
def rooms(request: Request, list_of: str = Query("", alias="list", max_length=60), db: Database = bound(Database)):
    """``list``: for the script, the list alone as it stands beside this room ("-": on its own page)."""
    if not list_of or not _state(request)["last_words"]:
        return _page(request, db)
    room = _state(request)["rooms"].get(list_of)
    if list_of != "-" and (room is None or not may(request, room).read):
        raise HTTPException(404)
    return _page(request, db, room, template="hub/_rooms.html")


# --- what was reported in the rooms one looks after (before /{slug}: no room may be called so) ---


def _judged(request: Request) -> dict[str, Room]:
    """The rooms the reader looks after, by their keys in the chat."""
    return {r.key: r for r in _state(request)["rooms"].values() if may(request, r).judge}


def _waiting(request: Request, db: Any) -> int | None:
    """How many reported messages wait in the rooms the reader looks after; None: they look after none. An
    application with one page for all its reports says how many wait there, and where it is (``reports.open``)."""
    if request.app.state.nest.answered("reports.open"):
        return (request.app.state.nest.lookup("reports.open", request) or {}).get("count")
    mine = _judged(request)
    return chat.waiting(db, mine.__contains__) if mine else None


@router.get("/reports")
def reports(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    if theirs := request.app.state.nest.lookup("reports.open", request):
        return RedirectResponse(theirs["href"], status_code=303)
    return _reports(request, db, user)


def _reports(request: Request, db: Any, user: CurrentUser, *, status: int = 200, error: str = "") -> Any:
    mine, state, nest = _judged(request), _state(request), request.app.state.nest
    if not mine:
        raise HTTPException(404)
    scopes = {may(request, r).scope for r in mine.values()}
    zone = state["limits"]().timezone
    rows = [r for r in chat.reports(db) if r["message"]["room"] in mine]
    said = _renamed(request, [r["message"] for r in rows])
    return render(
        request,
        "hub/reports.html",
        status_code=status,
        base=state["base"],
        rows=[
            {**r, "line": for_one(state["show"](m), user.id), "room": _called(request, mine[m["room"]])[1], "slug": mine[m["room"]].slug, "id": m["id"]}
            for r, m in zip(rows, said, strict=True)
        ],
        mutes=[
            m | chat.told(m["until"], zone)
            for m in chat.mutes(db, scopes=None if "" in scopes else scopes)
            if "" in scopes or m["scope"] in scopes
        ],
        must_say=asks_why(nest),
        may_change=state["limits"]().edit_minutes > 0,
        error=error,
    )


@router.post("/reports")
async def judge_report(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A reported message hidden or kept (``hide``, ``keep``: its number), or a mute lifted (``who``, ``scope``)."""
    form = await request.form(max_files=0, max_fields=10)
    return await run_in_threadpool(_judge_report, request, db, user, form)


def _judge_report(request: Request, db: Any, user: CurrentUser, form: Any) -> Any:
    mine, why = _judged(request), str(form.get("why", "")).strip()
    if not mine:
        raise HTTPException(404)
    hide, number, who = _number(form.get("hide")), _number(form.get("keep")), _number(form.get("who"))
    try:
        if who:
            scope = str(form.get("scope", ""))
            scopes = {may(request, r).scope for r in mine.values()}
            if scope not in scopes and "" not in scopes:
                raise HTTPException(403)
            lift_mute(request, db, who, user, why, scope=scope)
        else:
            m = chat.reported(db, hide or number) if 0 < (hide or number) <= MOST else None
            if m is None or m.room not in mine:
                raise HTTPException(404)
            if _other_words(form, m):
                return _reports(request, db, user, status=409, error=translator(request).scoped("hub")[0](CORRECTED))
            judge_message(request, db, m, bool(hide), user, reason=why, scope=may(request, mine[m.room]).scope)
    except ActRefused as e:
        said = translator(request).scoped("auth")[0](e.message, **e.params)
        return _reports(request, db, user, status=e.status_code, error=said)
    return RedirectResponse(f"{_state(request)['base']}/reports", status_code=303)


CORRECTED = "The message was corrected meanwhile. Read it again before you decide."


def _other_words(form: Any, m: Any) -> bool:
    """Whether the message was corrected after the page that judges it was opened (``wording``, which it sent along)."""
    read = form.get("wording")
    return read is not None and str(read) != chat.wording(m)


# --- the members one blocked (before /{slug}: no room may be called so) ----------------------


@router.get("/blocked")
def blocked(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    ids = [int(s[1:]) for s in chat.blocked(db, user.id) if s[:1] == "u" and s[1:].isdigit()]
    names = _state(request)["names"](request, ids)
    rows = sorted(((i, names[i]) for i in ids if i in names), key=lambda x: x[1].casefold())
    return render(request, "hub/blocked.html", base=_state(request)["base"], rows=rows)


@router.post("/blocked")
async def unblock(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    who = _number((await request.form(max_files=0, max_fields=5)).get("who"))
    if not who:
        raise HTTPException(400)
    await run_in_threadpool(_block, request, db, user, f"u{who}", False)
    return RedirectResponse(f"{_state(request)['base']}/blocked", status_code=303)


def _block(request: Request, db: Any, user: CurrentUser, speaker: str, on: bool) -> None:
    chat.block(db, user.id, speaker, on)
    request.app.state.nest.gather("chat.blocked", {"user_id": user.id, "speaker": speaker, "on": on})


# --- a room ----------------------------------------------------------------------------------


@router.get("/{slug}")
def room_page(
    request: Request, slug: str, before: int = Query(0, ge=0, le=MOST), say: str = Query("", max_length=2000),
    answer: str = "", around: str = "", db: Database = bound(Database),
):
    """``say``: what the writing box holds when the page opens (a link of the site's to say something here); ``answer``: the message
    it answers; ``around``: the room opened at a message."""
    room = _room(request, slug)
    return _room_page(request, db, room, before=before, around=0 if before else _number(around), answer=0 if before else _number(answer), typed=say)


@router.get("/{slug}/lines")
def lines(request: Request, slug: str, before: int = Query(0, ge=0, le=MOST), db: Database = bound(Database)):
    """For the script: older messages, or what the room holds now."""
    room = _state(request)["rooms"].get(slug)
    if room is None or not may(request, room).read:
        raise HTTPException(404)
    shown, older = _lines(request, db, room, before)
    return _json({"lines": shown, "older": older})


@router.post("/{slug}")
async def say(request: Request, slug: str, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    form = await request.form(max_files=0, max_fields=5)
    return await run_in_threadpool(_say, request, db, _room(request, slug), user, str(form.get("body", "")), _number(form.get("reply_to")))


def _say(request: Request, db: Any, room: Room, user: CurrentUser, body: str, answer: int = 0) -> Any:
    state = _state(request)
    limits = state["limits"]()
    answer = answer if limits.replies else 0
    if room.closed_at is not None:  # while its page was open: said, not only refused
        if _wants_json(request):
            return _json({"error": _closed(request, room)}, 403)
        return _room_page(request, db, room, status=403)
    if not may(request, room).write:
        raise HTTPException(403)
    name = state["names"](request, [user.id]).get(user.id, f"u{user.id}")
    try:
        _not_held(request, room, user)
        m = chat.say(
            db, room.key, f"u{user.id}", name, body, user_id=user.id,
            limits=replace(limits, keep_days=state["keep_days"]), reply_to=answer or None,
        )  # fmt: skip
    except ChatError as e:
        said = translator(request).scoped("hub")[0](e.key, **e.params)
        if _wants_json(request):
            return _json({"error": said, **({"code": e.code} if limits.lively else {})}, 400)
        return _room_page(request, db, room, status=400, error=said, typed=body, answer=0 if e.code == "no_original" else answer)
    request.app.state.nest.gather("chat.said", m)  # the hub's own pages hear it so too
    if _wants_json(request) and limits.lively:
        shown = _shown(request, db, room, [m])
        return _json(shown[0] if shown else {"id": m["id"], "gone": True})  # (hidden or deleted already)
    if _wants_json(request):
        return _json(_shown(request, db, room, [m])[0])
    return RedirectResponse(f"{state['base']}/{room.slug}#last", status_code=303)


def _not_held(request: Request, room: Room, user: CurrentUser) -> None:
    if (until := _held(request, room, user)) is not None:
        raise ChatError("muted", **chat.told(until, _state(request)["limits"]().timezone))


@router.post("/{slug}/read")
async def read(request: Request, slug: str, user: CurrentUser = Depends(require_user)):
    """The room's page, open and looked at, has shown its messages so far."""
    room = _room(request, slug)
    upto = _number((await request.form(max_files=0, max_fields=5)).get("upto"))
    if not 0 < upto <= MOST:
        raise HTTPException(400)
    _state(request)["marks"].note(user.id, room.slug, upto)
    return _json({})


# --- a message's menu ------------------------------------------------------------------------


@router.get("/{slug}/m/{message_id:int}")
def menu(
    request: Request, slug: str, message_id: int, done: str = "", user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    room, m = _room(request, slug), _message(db, _state(request)["rooms"].get(slug), message_id)
    if done and not _state(request)["limits"]().lively:
        done = ""
    if done == "block":  # (said of what was done, not of what an address says)
        done = done if m.speaker in chat.blocked(db, user.id) else ""
    elif done:
        done = done if done == "report" and chat.has_reported(db, m.id, user.id) else ""
    return _menu(request, db, room, m, user, done=done)


def _message(db: Any, room: Room, message_id: int) -> Any:
    m = chat.message(db, room.key, message_id) if message_id <= MOST else None
    if m is None:
        raise HTTPException(404)
    return m


def _menu(
    request: Request, db: Any, room: Room, m: Any, user: CurrentUser, *, status: int = 200, done: str = "", error: str = "", typed: str | None = None
) -> Any:
    state = _state(request)
    place, mine = may(request, room), m.user_id == user.id
    moderates = place.judge and may_judge(request, user, m.user_id, place.scope)
    limits = state["limits"]()
    if limits.lively:
        line = _alone(request, db, room, m, user, done)
        more = {"signs": limits.signs, "sign_words": SIGN_WORDS, "typed": m.body if typed is None else typed, "max_length": limits.max_length,
                "minutes": _minutes_left(line["may"]["edit_until"]), "faces": state["smileys"], "marking": state["bold"],
                "wording": chat.wording(m) if limits.edit_minutes else None}  # fmt: skip
    else:
        line, more = for_one(state["show"](state["with_names"](_renamed(request, [chat.as_dict(m)]), room.slug)[0]), user.id), {}
    return render(
        request,
        "hub/message.html" if limits.lively else "hub/menu.html",
        status_code=status,
        action=f"{state['base']}/{room.slug}/m/{m.id}",
        back=f"{state['base']}/{room.slug}",
        at=f"{state['base']}/{room.slug}",
        line=line,
        mine=mine,
        write_to=request.app.state.nest.lookup("people.write", m.user_id) if m.user_id and not mine else None,
        moderates=moderates,
        choices=stop_choices(request, user, request.app.state.nest.lookup("chat.mute_hours", None) or [], place.scope)
        if moderates and m.user_id and not mine else [],
        must_say=asks_why(request.app.state.nest),
        done=done,
        error=error,
        **more,
    )


def _alone(request: Request, db: Any, room: Room, m: Any, user: CurrentUser, done: str) -> dict[str, Any]:
    """A message on its own page, as its reader sees it: 404 for one of somebody they blocked (but as it is said that they did),
    unless they look after the room."""
    state, refused = _state(request), chat.blocked(db, user.id)
    facts = view.facts(db, [chat.as_dict(m)], words=state["worded"])
    if not facts and done == "hide":  # (hidden now, by who reads this: it is said over its words)
        line = for_one(state["show"](state["pictured"](_renamed(request, [chat.as_dict(m)]), request)[0]), user.id)
        return {**line, "mine": False, "edited": False, "quote": None, "signs": [], "may": {"reply": False, "signs": [], "edit_until": "", "delete": False}}
    if not facts or (m.speaker in refused and done != "block" and not may(request, room).judge):
        raise HTTPException(404)
    seen = view.seen_by(facts[0], user_id=user.id, blocked=refused, limits=state["limits"](), write=_writes(request, room, user))
    seen = state["with_names"](state["pictured"](_renamed(request, [seen]), request), room.slug)[0]
    return told(for_one(state["show"](seen), user.id), seen)


def _minutes_left(until: str) -> int:
    """For how long one may still correct it (a last part of a minute is one)."""
    return max(0, -int((utcnow() - datetime.fromisoformat(until.removesuffix("Z"))).total_seconds() // 60)) if until else 0


@router.get("/{slug}/m/{message_id:int}/signs")
def who_signed(request: Request, slug: str, message_id: int, db: Database = bound(Database)):
    """Who put which sign under a message: for whoever may read the room and has an account; for all others there is no such address."""
    user, state = current_user(request), _state(request)
    room, limits = state["rooms"].get(slug), state["limits"]()
    if user is None or room is None or not limits.signs or not may(request, room).read:
        raise HTTPException(404)
    m = _message(db, room, message_id)
    if m.speaker in chat.blocked(db, user.id):
        raise HTTPException(404)
    found = state["pictured"](_renamed(request, view.signers(db, m.id, user_id=user.id, signs=limits.signs)), request)
    rows = [{"sign": x["sign"], **face(x["name"], x["speaker"], x.get("icon")), **_page_beside(state, x["speaker"])} for x in found]
    if _wants_json(request):
        return _json({"id": m.id, "who": rows})
    at = f"{state['base']}/{room.slug}"
    return render(request, "hub/signs.html", rows=rows, signs=limits.signs, sign_words=SIGN_WORDS, at=at, back=at)


def _page_beside(state: dict[str, Any], speaker: str) -> dict[str, str]:
    """Where the page of whoever wrote is, if they have one."""
    page = state["page_of"](int(speaker[1:])) if speaker[:1] == "u" and speaker[1:].isdigit() else ""
    return {"page": page} if page else {}


@router.post("/{slug}/m/{message_id:int}")
async def act_on(
    request: Request, slug: str, message_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    form = await request.form(max_files=0, max_fields=10)
    return await run_in_threadpool(_act_on, request, db, _room(request, slug), message_id, user, form)


def _act_on(request: Request, db: Any, room: Room, message_id: int, user: CurrentUser, form: Any) -> Any:
    m, do = _message(db, room, message_id), str(form.get("do", ""))
    why, limits = str(form.get("why", "")).strip(), _state(request)["limits"]()
    if (do == "sign" and limits.signs) or (do == "edit" and limits.edit_minutes) or (do == "delete" and limits.delete_own):
        return _change(request, db, room, m, user, do, form)
    if do in ("hide", "mute"):
        if not may(request, room).judge:
            raise HTTPException(403)
    elif do not in ("report", "block"):
        raise HTTPException(400)
    elif m.user_id == user.id:
        raise HTTPException(400, "not one's own")
    try:
        if do == "report":
            chat.report(db, m.id, user.id, why)
        elif do == "block":
            _block(request, db, user, m.speaker, True)
        elif do == "hide":
            if _other_words(form, m):
                return _menu(request, db, room, m, user, status=409, error=translator(request).scoped("hub")[0](CORRECTED))
            judge_message(request, db, m, True, user, reason=why, scope=may(request, room).scope)
        else:
            mute_author(request, db, m.id, _number(form.get("hours")), user, why, scope=may(request, room).scope)
    except ActRefused as e:
        said = translator(request).scoped("auth")[0](e.message, **e.params)
        return _menu(request, db, room, m, user, status=e.status_code, error=said)
    except HTTPException as e:  # its writer holds a role the moderator does not: said on the page
        return _menu(request, db, room, m, user, status=e.status_code, error=str(e.detail))
    if limits.lively and do in ("report", "block"):  # (a page loaded again sends nothing twice)
        return RedirectResponse(f"{_state(request)['base']}/{room.slug}/m/{m.id}?done={do}", status_code=303)
    return _menu(request, db, room, m, user, done=do)


def _change(request: Request, db: Any, room: Room, m: Any, user: CurrentUser, do: str, form: Any) -> Any:
    """A sign put or taken back (``sign``; ``on``: 1 only puts it, 0 only takes it back), one's own message corrected (``body``) or
    deleted. A script reads the line as it now is; a form is led back to the message in its room."""
    state, writes = _state(request), _writes(request, room, user)
    limits, me = state["limits"](), f"u{user.id}"
    if m.speaker in chat.blocked(db, user.id):  # (not there for them)
        raise HTTPException(404)
    try:
        if do == "sign":
            on = {"1": True, "0": False}.get(str(form.get("on", ""))) if writes else False  # what one gave may always be taken back
            name = state["names"](request, [user.id]).get(user.id, me)
            done = acts.sign(db, m.id, user.id, me, name, str(form.get("sign", "")), limits=limits, room=room.key, on=on)
            if done and done["changed"]:
                tell_changed(request, room.key, [m.id], "signs")
            elif done and not writes:
                _not_held(request, room, user)
                raise HTTPException(403)
        elif do == "edit":
            _not_held(request, room, user)
            if not writes:
                raise HTTPException(403)
            done = acts.edit(db, m.id, user.id, str(form.get("body", "")), limits=limits, room=room.key)
            if done and done["changed"]:
                tell_changed(request, room.key, [m.id], "edit")
        else:
            done = acts.delete_own(db, m.id, user.id, room=room.key)
            if done:
                tell_gone(request, room.key, [m.id])
    except ChatError as e:
        said = translator(request).scoped("hub")[0](e.key, **e.params)
        if _wants_json(request):
            return _json({"error": said, "code": e.code}, 400)
        return _menu(request, db, room, m, user, status=400, error=said, typed=str(form.get("body", "")) if do == "edit" else None)
    if not done:  # gone in the meantime, or not one's own
        raise HTTPException(404)
    if _wants_json(request):
        shown = _shown(request, db, room, [m.id]) if do != "delete" else []
        return _json({"id": m.id, "done": do, "line": shown[0] if shown else None})
    there = f"{state['base']}/{room.slug}"
    return RedirectResponse(f"{there}#last" if do == "delete" else f"{there}?around={m.id}#m-{m.id}", status_code=303)


# --- for the application -----------------------------------------------------------------------


def latest(request: Request) -> list[dict[str, Any]]:
    """The last line of each room the reader may read, the newest first: {slug, title, space (its title), called (the
    two together where each space is apart: "The club · General talk"), colour, href, closed, text (cut short), and the
    line as a page shows it (name, letter, tone, time, ...)}."""
    state, user, say = _state(request), current_user(request), _words(request)
    db = request.app.state.nest.bindings.get("nest.db")
    out = []
    theirs = [r for r in state["rooms"].values() if may(request, r).read]
    lasts = chat.lasts(db, [r.key for r in theirs], user_id=user.id if user else None)
    said = {m["room"]: m for m in _renamed(request, list(lasts.values()))}
    for room in theirs:
        for m in [said[room.key]] if room.key in said else []:
            space, called = _called(request, room)
            out.append(
                {
                    **for_one(state["show"](m), user.id if user else None),
                    "slug": room.slug,
                    "title": say(room.title),
                    "space": space,
                    "called": called,
                    "colour": room.colour,
                    "href": f"{state['base']}/{room.slug}",
                    "closed": room.closed_at is not None,
                    "text": state["cut"](m["body"], 160),
                }
            )
    return sorted(out, key=lambda x: x["id"], reverse=True)


def first_words(request: Request, days: int = 7) -> list[dict[str, Any]]:
    """The first messages members wrote in the rooms, of the last days, that nobody answered (nest_chat.service.first_unanswered), in the
    rooms this reader looks after; the oldest first: {slug, title, space, called, colour, href (the message in its room), text (cut
    short), and the line as a page shows it}. Reckoned at each asking; for a page of the team."""
    state, mine, say, user = _state(request), _judged(request), _words(request), current_user(request)
    if not mine or user is None:
        return []
    db = request.app.state.nest.bindings.get("nest.db")
    found = [m for m in chat.first_unanswered(db, mine, days=days) if m["speaker"] != f"u{user.id}"]
    out = []
    for m in state["pictured"](_renamed(request, found), request):
        room = mine[m["room"]]
        space, name = _called(request, room)
        out.append({
            **for_one(state["show"](m), user.id), "slug": room.slug, "title": say(room.title), "space": space, "called": name, "colour": room.colour,
            "href": f"{state['base']}/{room.slug}?around={m['id']}#m-{m['id']}", "text": state["cut"](m["body"], 160),
        })  # fmt: skip
    return out


def erase(request: Request, user_id: int) -> int:
    """All a member wrote in the rooms, deleted; it goes from the open pages too. How many messages."""
    return _state(request)["erase"](user_id)
