"""The hub's pages: the rooms, a room, a message's menu, the members one blocked. All work without
scripts; hub.js asks the same addresses for JSON (Accept) or for a page's content (X-Nest-Embed)."""

from __future__ import annotations

from dataclasses import replace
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
from nest_chat import ChatError, judge_message, lift_mute, mute_author
from nest_chat import service as chat
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import bound, local_path, render, translator
from nest.host import module_state
from nest.templating import local_time, local_zone
from nest_hub.lines import face
from nest_hub.models import utcnow
from nest_hub.rooms import Room, Space, gate, words

router = APIRouter()
MOST = 2**31 - 1  # a message's number, as the databases keep it
UNREAD = 99  # beyond: "99+"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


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
    who = {m["speaker"]: int(m["speaker"][1:]) for m in said if m["speaker"][:1] == "u" and m["speaker"][1:].isdigit()}
    names = _state(request)["names"](request, list(who.values())) if who else {}
    return [{**m, "name": names.get(who.get(m["speaker"], 0)) or m["name"]} for m in said]


def _lines(request: Request, db: Any, room: Room, before: int = 0) -> tuple[list[dict[str, Any]], bool]:
    """The room's last messages (before one), as shown to this reader; whether there are older."""
    user, state = current_user(request), _state(request)
    most = max(1, min(state["limits"]().history, 199))
    found = chat.history(
        db, room.key, before=before or None, limit=most + 1, user_id=user.id if user else None
    )
    me, said = f"u{user.id}" if user else "", _renamed(request, found[-most:])
    if user is not None:  # (a visitor sees the names alone)
        said = state["marked"](said)
    said = state["pictured"](said, request)
    shown = [{**state["show"](m), "mine": m["speaker"] == me} for m in said]
    return shown, len(found) > most


def _space_of(spaces: Any, room: Room) -> Space | None:
    return next((space for space in spaces if any(r.slug == room.slug for r in space.rooms)), None)


def _called(request: Request, room: Room) -> tuple[str, str]:
    """Its space's name, and its own away from its space: with that name before it where the space is apart (each of
    those may have a "General talk")."""
    say, space = _words(request), _space_of(_state(request)["spaces"], room)
    title, home = say(room.title), say(space.title) if space is not None else ""
    return home, f"{home} · {title}" if space is not None and space.apart and home != title else title


def _spaces(request: Request, db: Any, marks: dict[str, int], here: Room | None) -> list[dict[str, Any]]:
    """The rooms this reader may read, by space, with how many messages wait in each. Beside a room of a space apart,
    the other spaces apart are left out."""
    user, state, say = current_user(request), _state(request), _words(request)
    waiting: dict[str, int] = {}
    if user is not None:
        after = {r.key: marks.get(r.slug, 0) for r in state["rooms"].values() if (here is None or r.slug != here.slug) and may(request, r).read}
        waiting = chat.unread(db, after, user_id=user.id, most=UNREAD + 1)
    out, spaces = [], state["spaces"]
    mine = _space_of(spaces, here) if here is not None else None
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
            out.append({"title": say(space.title), "rooms": rooms})
    return out


def _marks(request: Request, db: Any) -> dict[str, int]:
    """How far the reader has read each room. At their first visit all that was said before it
    counts as read; a room added later is new to them from its first message."""
    user, state = current_user(request), _state(request)
    if user is None:
        return {}
    found = state["marks"].of(user.id)
    if not found:
        for r in state["rooms"].values():
            last = chat.history(db, r.key, limit=1)
            found[r.slug] = last[0]["id"] if last else 0
        state["marks"].write({(user.id, slug): last for slug, last in found.items()})
    return found


def _page(request: Request, db: Any, room: Room | None = None, *, status: int = 200, **more: Any) -> Any:
    user, state, say = current_user(request), _state(request), _words(request)
    marks = more.pop("marks", None)
    if marks is None:
        marks = _marks(request, db)
    people = me = None
    if user is not None:
        name = state["names"](request, [user.id]).get(user.id, "")
        icon = icons_of(request, [user.id]).get(user.id)
        me = {**face(name, f"u{user.id}", icon), "staff": user.id in state["staff"](room.slug if room is not None else "")}
        state["live"].seen(user.id, name, icon)
        people = state["live"].people(chat.blocked(db, user.id))
    values = {
        "room": None,
        "latest": latest(request) if room is None else [],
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
    return render(
        request,
        "hub/hub.html",
        status_code=status,
        base=state["base"],
        say=say,
        spaces=_spaces(request, db, marks, room),
        most=UNREAD,
        people=people,
        me=me,
        writes=user is not None and request.app.state.nest.lookup("people.write", user.id) is not None,
        reports=_waiting(request, db) if user else None,
        sign_in=None if user else _sign_in(request),
        **values,
    )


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
    until = _state(request)["held"](may(request, room), user.id)
    return chat.told(until, _state(request)["limits"]().timezone)["until"] if until else ""


def _room_page(request: Request, db: Any, room: Room, *, before: int = 0, status: int = 200, **more: Any) -> Any:
    user, state = current_user(request), _state(request)
    shown, older = _lines(request, db, room, before)
    marks = _marks(request, db)
    read, new = marks.get(room.slug, 0), None
    if user is not None and shown and not before:
        new = next((m["id"] for m in shown if m["id"] > read and not m["mine"]), None)  # where they had stopped
        if shown[-1]["id"] > read:
            state["marks"].write({(user.id, room.slug): shown[-1]["id"]})
    return _page(
        request, db, room, status=status, marks=marks, lines=shown, older=older, before=before, new=new,
        staff_only=room.write != "everyone",
        write=may(request, room).write,
        muted=_muted(request, room, user) if user else "",
        max_length=state["limits"]().max_length,
        **{"error": "", "typed": "", **more},
    )  # fmt: skip


@router.get("/")
def rooms(request: Request, db: Database = bound(Database)):
    return _page(request, db)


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
            {**r, "line": state["show"](m), "room": _called(request, mine[m["room"]])[1], "slug": mine[m["room"]].slug, "id": m["id"]}
            for r, m in zip(rows, said, strict=True)
        ],
        mutes=[
            m | chat.told(m["until"], zone)
            for m in chat.mutes(db, scopes=None if "" in scopes else scopes)
            if "" in scopes or m["scope"] in scopes
        ],
        must_say=asks_why(nest),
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
            judge_message(request, db, m, bool(hide), user, reason=why, scope=may(request, mine[m.room]).scope)
    except ActRefused as e:
        said = translator(request).scoped("auth")[0](e.message, **e.params)
        return _reports(request, db, user, status=e.status_code, error=said)
    return RedirectResponse(f"{_state(request)['base']}/reports", status_code=303)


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
    db: Database = bound(Database),
):
    """``say``: what the writing box holds when the page opens (a link of the site's to say something here)."""
    return _room_page(request, db, _room(request, slug), before=before, typed=say)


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
    return await run_in_threadpool(_say, request, db, _room(request, slug), user, str(form.get("body", "")))


def _say(request: Request, db: Any, room: Room, user: CurrentUser, body: str) -> Any:
    state = _state(request)
    if room.closed_at is not None:  # while its page was open: said, not only refused
        if _wants_json(request):
            return _json({"error": _closed(request, room)}, 403)
        return _room_page(request, db, room, status=403)
    if not may(request, room).write:
        raise HTTPException(403)
    name = state["names"](request, [user.id]).get(user.id, f"u{user.id}")
    try:
        if (until := state["held"](may(request, room), user.id)) is not None:
            raise ChatError("muted", **chat.told(until, state["limits"]().timezone))
        m = chat.say(
            db, room.key, f"u{user.id}", name, body, user_id=user.id,
            limits=replace(state["limits"](), keep_days=state["keep_days"]),
        )  # fmt: skip
    except ChatError as e:
        said = translator(request).scoped("hub")[0](e.key, **e.params)
        if _wants_json(request):
            return _json({"error": said}, 400)
        return _room_page(request, db, room, status=400, error=said, typed=body)
    request.app.state.nest.gather("chat.said", m)  # the hub's own pages hear it so too
    if _wants_json(request):
        return _json({**state["show"](state["pictured"](state["marked"]([m]), request)[0]), "mine": True})
    return RedirectResponse(f"{state['base']}/{room.slug}#last", status_code=303)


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
    request: Request, slug: str, message_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    room = _room(request, slug)
    return _menu(request, db, room, _message(db, room, message_id), user)


def _message(db: Any, room: Room, message_id: int) -> Any:
    m = chat.message(db, room.key, message_id) if message_id <= MOST else None
    if m is None:
        raise HTTPException(404)
    return m


def _menu(request: Request, db: Any, room: Room, m: Any, user: CurrentUser, *, status: int = 200, done: str = "", error: str = "") -> Any:
    state = _state(request)
    place, mine = may(request, room), m.user_id == user.id
    moderates = place.judge and may_judge(request, user, m.user_id, place.scope)
    return render(
        request,
        "hub/menu.html",
        status_code=status,
        action=f"{state['base']}/{room.slug}/m/{m.id}",
        back=f"{state['base']}/{room.slug}",
        line=state["show"](_renamed(request, [chat.as_dict(m)])[0]),
        mine=mine,
        write_to=request.app.state.nest.lookup("people.write", m.user_id) if m.user_id and not mine else None,
        moderates=moderates,
        choices=stop_choices(request, user, request.app.state.nest.lookup("chat.mute_hours", None) or [], place.scope)
        if moderates and m.user_id and not mine else [],
        must_say=asks_why(request.app.state.nest),
        done=done,
        error=error,
    )


@router.post("/{slug}/m/{message_id:int}")
async def act_on(
    request: Request, slug: str, message_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    form = await request.form(max_files=0, max_fields=10)
    return await run_in_threadpool(_act_on, request, db, _room(request, slug), message_id, user, form)


def _act_on(request: Request, db: Any, room: Room, message_id: int, user: CurrentUser, form: Any) -> Any:
    m, do = _message(db, room, message_id), str(form.get("do", ""))
    why = str(form.get("why", "")).strip()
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
            judge_message(request, db, m, True, user, reason=why, scope=may(request, room).scope)
        else:
            mute_author(request, db, m.id, _number(form.get("hours")), user, why, scope=may(request, room).scope)
    except ActRefused as e:
        said = translator(request).scoped("auth")[0](e.message, **e.params)
        return _menu(request, db, room, m, user, status=e.status_code, error=said)
    except HTTPException as e:  # its writer holds a role the moderator does not: said on the page
        return _menu(request, db, room, m, user, status=e.status_code, error=str(e.detail))
    return _menu(request, db, room, m, user, done=do)


# --- for the application -----------------------------------------------------------------------


def latest(request: Request) -> list[dict[str, Any]]:
    """The last line of each room the reader may read, the newest first: {slug, title, space (its title), called (the
    two together where each space is apart: "The club · General talk"), colour, href, closed, text (cut short), and the
    line as a page shows it (name, letter, tone, time, ...)}."""
    state, user, say = _state(request), current_user(request), _words(request)
    db = request.app.state.nest.bindings.get("nest.db")
    out = []
    for room in state["rooms"].values():
        if not may(request, room).read:
            continue
        for m in _renamed(request, chat.history(db, room.key, limit=1, user_id=user.id if user else None)):
            text, (space, called) = " ".join(m["body"].split()), _called(request, room)
            out.append(
                {
                    **state["show"](m),
                    "slug": room.slug,
                    "title": say(room.title),
                    "space": space,
                    "called": called,
                    "colour": room.colour,
                    "href": f"{state['base']}/{room.slug}",
                    "closed": room.closed_at is not None,
                    "text": text if len(text) <= 160 else f"{text[:159].rstrip()}…",
                }
            )
    return sorted(out, key=lambda x: x["id"], reverse=True)


def erase(request: Request, user_id: int) -> int:
    """All a member wrote in the rooms, deleted; it goes from the open pages too. How many messages."""
    return _state(request)["erase"](user_id)
