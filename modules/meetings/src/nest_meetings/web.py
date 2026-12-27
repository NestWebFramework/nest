"""The meetings' pages: those ahead, one of them, who comes, and the form of whoever makes them. All of it works without
scripts. What a reader may not see is not found, whatever they ask of it."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from nest_auth import (
    CurrentUser,
    act,
    changed,
    current_user,
    icons_of,
    known_as,
    place_memo,
    place_shown,
    place_words,
    refusal,
    require_user,
)
from starlette.concurrency import run_in_threadpool

from nest import local_path, render, toast, translator
from nest.host import module_state
from nest.templating import local_time
from nest_meetings import service
from nest_meetings.models import Meeting, utcnow
from nest_meetings.service import MeetingError

router = APIRouter()
MOST = 2**31 - 1  # a meeting's number, as the databases keep it
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
LENGTHS = (30, 45, 60, 90, 120, 180, 240)
NAMED = 3  # names said in the line; the others by their number


def _db(request: Request) -> Any:
    return request.app.state.nest.bindings.get("nest.db")


def _base(request: Request) -> str:
    return module_state(request, "meetings")["base"]


def _words(request: Request) -> Any:
    return translator(request).scoped("meetings")[0]


def _gate(request: Request, audience: str) -> Any:
    return service.gate(request.app.state.nest, current_user(request), audience, place_memo(request))


def _manages(request: Request, audience: str) -> bool:
    return service.may_manage(request.app.state.nest, current_user(request), audience, place_memo(request))


def mine(request: Request) -> list[service.Audience]:
    """The audiences this reader makes meetings for."""
    if current_user(request) is None:
        return []
    return [a for a in service.audiences(request.app.state.nest).values() if _manages(request, a.key)]


# --- a meeting as a page shows it ---------------------------------------------------------------------


def _said(request: Request, m: Meeting) -> dict[str, Any]:
    """When it is, in the page's language and the site's hour."""
    zone, _ = request.app.state.nest.timezone, _words(request)
    day, month, year, weekday = (int(x) for x in local_time(m.starts_at, zone, "%d %m %Y %u").split())
    form = "{weekday}, {day} {month}" if str(year) == local_time(utcnow(), zone, "%Y") else "{weekday}, {day} {month} {year}"
    said, hour = _(form, weekday=_(DAYS[weekday - 1]), day=day, month=_(MONTHS[month - 1]), year=year), local_time(m.starts_at, zone, "%H:%M")
    return {
        "iso": m.starts_at.isoformat(timespec="minutes") + "Z", "day": said, "hour": hour, "when": _("{day}, at {hour}", day=said, hour=hour),
        "leaf": {"day": day, "month": _(MONTHS[month - 1])},
    }  # fmt: skip


def _coming(request: Request, rows: list[Meeting]) -> dict[int, dict[str, Any]]:
    """Who comes to each, as this member is told: without those they blocked, of whom neither the name nor the number shows."""
    nest, db, user = request.app.state.nest, _db(request), current_user(request)
    if user is None or not rows:
        return {}
    who = service.comers(db, [m.id for m in rows])
    apart = {int(x) for ids in nest.gather("people.blocked", user.id) for x in ids} | {user.id}
    others = {number: [uid for uid in ids if uid not in apart] for number, ids in who.items()}
    everyone = sorted({uid for ids in others.values() for uid in ids})
    names, icons = known_as(nest, db, everyone) if everyone else {}, icons_of(request, everyone)
    out = {}
    for m in rows:
        place = _gate(request, m.audience)
        people = [{"id": uid, "name": names[uid].name or f"#{uid}", "icon": icons.get(uid)} for uid in others.get(m.id, ()) if uid in names]
        told = len(people) if len(people) <= NAMED + 1 else NAMED  # (never "and 1 more": that one is named)
        out[m.id] = {
            "mine": user.id in who.get(m.id, ()), "may": place.write and _held(place) is None, "held": _held(place), "n": len(people),
            "people": people, "names": [p["name"] for p in people[:told]], "more": len(people) - told, "action": f"{_base(request)}/{m.id}/come",
        }  # fmt: skip
    return out


def _held(place: Any) -> datetime | None:
    return place.held if place.held is not None and place.held > utcnow() else None


def shown(request: Request, rows: Iterable[Meeting]) -> list[dict[str, Any]]:
    """These meetings (which the reader may see: ask before) as the README's table says."""
    rows, language, member = list(rows), translator(request).locale, current_user(request) is not None
    held = [m for m in rows if m.cancelled_at is None and service.state(m) != "over"]
    coming, out = _coming(request, held), []
    for m in rows:
        out.append({
            "number": m.id, "title": service.said(m.titles, language), "href": f"{_base(request)}/{m.id}", **_said(request, m),
            "lines": service.said(m.words, language).splitlines() if member else [],
            "starts": m.starts_at, "ends": m.ends_at, "minutes": int((m.ends_at - m.starts_at).total_seconds() // 60),
            "state": service.state(m), "cancelled": m.cancelled_at is not None, "place": m.place if member else "",
            "readers": place_shown(request, _gate(request, m.audience)), "manage": service.state(m) != "over" and _manages(request, m.audience),
            "coming": coming.get(m.id),
        })  # fmt: skip
    return out


def readable(request: Request) -> list[Meeting]:
    """Those on now and those ahead that this reader may see."""
    return [m for m in service.ahead(_db(request)) if _gate(request, m.audience).read]


def coming_up(request: Request, *, audience: str = "", most: int = 10) -> list[dict[str, Any]]:
    rows = [m for m in readable(request) if m.cancelled_at is None and audience in ("", m.audience)]
    return shown(request, rows[:most])


def next_of(request: Request, *, audience: str = "") -> dict[str, Any] | None:
    return next(iter(coming_up(request, audience=audience, most=1)), None)


# --- the pages -------------------------------------------------------------------------------------------


def _page(request: Request, template: str, *, status: int = 200, **values: Any) -> Response:
    page = render(request, f"meetings/{template}.html", status_code=status, base=_base(request), **values)
    if current_user(request) is not None:
        page.headers["cache-control"] = "private, no-store"
    return page


def _one(request: Request, number: int) -> Meeting:
    m = service.get(_db(request), number) if 0 < number <= MOST else None
    if m is None or not _gate(request, m.audience).read:
        raise HTTPException(404)
    return m


def _managed(request: Request, number: int) -> tuple[Meeting, CurrentUser]:
    """A meeting this reader may still change."""
    m, user = _one(request, number), current_user(request)
    if user is None or service.state(m) == "over" or not _manages(request, m.audience):
        _asleep(request, user, service.audiences(request.app.state.nest).get(m.audience))
        raise HTTPException(404)
    return m, user


def _asleep(request: Request, user: CurrentUser | None, *where: service.Audience | None) -> None:
    """Whoever only has to open the panel on this device is led there, not told that there is no such page."""
    if user is not None and user.sleeps("meetings.manage", scopes=[a.scope for a in where if a is not None and a.scope]):
        raise refusal(request, user, "meetings.manage", scopes=[a.scope for a in where if a is not None and a.scope])


@router.get("/")
def index(request: Request):
    return _page(request, "list", rows=shown(request, readable(request)), makes=bool(mine(request)))


@router.get("/{number:int}")
def meeting(request: Request, number: int):
    return _page(request, "meeting", meeting=shown(request, [_one(request, number)])[0])


@router.post("/{number:int}/come")
async def come(request: Request, number: int):
    form = await request.form(max_files=0, max_fields=5)
    return await run_in_threadpool(_come, request, number, str(form.get("on", "1")) == "1", str(form.get("next", "")))


def _come(request: Request, number: int, on: bool, back: str) -> Response:
    m = _one(request, number)
    user = require_user(request)
    place, _ = _gate(request, m.audience), _words(request)
    error = ""
    if on and (m.cancelled_at is not None or service.state(m) == "over"):
        error = _("This meeting is no longer held.")
    elif on and not place.write:
        raise HTTPException(403)
    elif on and _held(place) is not None:
        error = _("You cannot say that you come while you are kept from writing.")
    else:  # (taken back at any time, by whoever may see it)
        service.come(_db(request), m.id, user.id, on)
    back = local_path(back, f"{_base(request)}/{m.id}")
    if "application/json" in request.headers.get("accept", ""):
        now = shown(request, [m])[0]
        html = render(request, "meetings/_coming.html", meeting=now, back=back).body.decode() if now["coming"] else ""
        told = {"coming": bool(now["coming"] and now["coming"]["mine"]), "n": now["coming"]["n"] if now["coming"] else 0, "html": html}
        return JSONResponse(told | ({"error": error} if error else {}), status_code=409 if error else 200, headers={"Cache-Control": "no-store"})
    if error:
        toast(request, error, "warning")
    return RedirectResponse(f"{back.partition('#')[0]}#meet-{m.id}", status_code=303)


# --- made and changed ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Given:
    """The form as it was sent, checked."""

    audience: str
    titles: dict[str, str]
    words: dict[str, str]
    starts: datetime
    minutes: int
    place: str


def _languages(request: Request) -> list[str]:
    """The site's, its own first."""
    nest = request.app.state.nest
    return list(dict.fromkeys([nest.catalogs.default, *nest.site_languages]))


def _begin(request: Request) -> dict[str, Any]:
    empty = dict.fromkeys(_languages(request), "")
    return {"audience": "", "titles": empty, "words": empty, "day": "", "hour": "20:00", "minutes": 60, "place": ""}


def _of(request: Request, m: Meeting) -> dict[str, Any]:
    zone, titles, words = request.app.state.nest.timezone, service.by_language(m.titles), service.by_language(m.words)
    return {
        "audience": m.audience, "titles": {x: titles.get(x, "") for x in _languages(request)}, "words": {x: words.get(x, "") for x in _languages(request)},
        "day": local_time(m.starts_at, zone, "%Y-%m-%d"), "hour": local_time(m.starts_at, zone, "%H:%M"),
        "minutes": int((m.ends_at - m.starts_at).total_seconds() // 60), "place": m.place,
    }  # fmt: skip


def _typed(request: Request, form: Any) -> dict[str, Any]:
    minutes, languages = str(form.get("minutes", "")).strip(), _languages(request)
    return {
        "audience": str(form.get("audience", "")), "day": str(form.get("day", "")).strip()[:10], "hour": str(form.get("hour", "")).strip()[:8],
        "titles": {x: str(form.get(f"title_{x}", "")) for x in languages}, "words": {x: str(form.get(f"words_{x}", "")) for x in languages},
        "minutes": int(minutes) if minutes.isascii() and minutes.isdigit() and len(minutes) < 6 else 0, "place": str(form.get("place", "")),
    }  # fmt: skip


def _moment(request: Request, day: str, hour: str) -> datetime:
    """The site's day and hour, in UTC. An hour that a change of the clocks leaps over is none."""
    zone = request.app.state.nest.timezone
    try:
        local = datetime.strptime(f"{day} {hour[:5]}", "%Y-%m-%d %H:%M")
        moment = local.replace(tzinfo=zone).astimezone(UTC)
    except (ValueError, OverflowError):
        raise MeetingError("Choose the day and the hour.") from None
    if moment.astimezone(zone).replace(tzinfo=None) != local:
        raise MeetingError("There is no such hour on that day: the clocks change then.")
    return moment.replace(tzinfo=None)


def _given(request: Request, typed: dict[str, Any], keys: set[str]) -> Given:
    if typed["audience"] not in keys:
        raise MeetingError("Choose who may see it.")
    if not typed["titles"][_languages(request)[0]].strip():
        raise MeetingError("Give the meeting a name.")
    return Given(typed["audience"], typed["titles"], typed["words"], _moment(request, typed["day"], typed["hour"]), typed["minutes"], typed["place"])


def _form(request: Request, values: dict[str, Any], for_: list[service.Audience], *, number: int = 0, error: MeetingError | None = None) -> Response:
    language, _ = translator(request).locale, _words(request)
    lengths = sorted({*LENGTHS, values["minutes"]} - {0})
    return _page(
        request, "form", status=400 if error else 200, values=values, number=number, lengths=lengths, languages_here=_languages(request),
        audiences=[(a.key, place_words(a.label, language) or _("Members")) for a in for_], error=_(error.message, **error.params) if error else "",
        title_most=service.TITLE_MOST, words_most=service.WORDS_MOST, place_most=service.PLACE_MOST, today=local_time(utcnow(), request.app.state.nest.timezone, "%Y-%m-%d"),
    )  # fmt: skip


def _makers(request: Request) -> list[service.Audience]:
    if not (found := mine(request)):
        _asleep(request, current_user(request), *service.audiences(request.app.state.nest).values())
        raise HTTPException(404)
    return found


def _state(request: Request, given: Given) -> dict[str, str]:
    """What the log keeps of it: the site's own words, never a member's."""
    zone, own = request.app.state.nest.timezone, _languages(request)[0]
    return {
        "name": " ".join(given.titles.get(own, "").split()), "when": local_time(given.starts, zone, "%Y-%m-%d %H:%M"),
        "minutes": str(given.minutes), "place": given.place.strip(), "for": given.audience,
    }  # fmt: skip


@router.get("/new")
def new(request: Request):
    return _form(request, _begin(request), _makers(request))


@router.post("/new")
async def create(request: Request):
    return await run_in_threadpool(_create, request, await request.form(max_files=0, max_fields=40))


def _create(request: Request, form: Any) -> Response:
    makes, user = _makers(request), current_user(request)
    where, typed = {a.key: a for a in makes}, _typed(request, form)
    try:
        g = _given(request, typed, set(where))
        with act(request, user, "meetings.make", "meetings.item", reason="", ask_why=False, scope=where[g.audience].scope) as a:
            n = service.make(_db(request), g.audience, g.titles, g.words, starts=g.starts, minutes=g.minutes, place=g.place, by=user.id)
            a.done(after=changed({}, _state(request, g))[1], target=f"meetings.item:{n}")
    except MeetingError as e:
        return _form(request, typed, makes, error=e)
    return RedirectResponse(f"{_base(request)}/{n}", status_code=303)


@router.get("/{number:int}/edit")
def edit(request: Request, number: int):
    m, _user = _managed(request, number)
    return _form(request, _of(request, m), _wider(request, m), number=m.id)


def _wider(request: Request, m: Meeting) -> list[service.Audience]:
    """Those it may be made for by this reader, its own with them though the application names it no longer."""
    makes = mine(request)
    return makes if any(a.key == m.audience for a in makes) else [service.Audience(m.audience, m.audience), *makes]


@router.post("/{number:int}/edit")
async def save(request: Request, number: int):
    return await run_in_threadpool(_save, request, number, await request.form(max_files=0, max_fields=40))


def _save(request: Request, number: int, form: Any) -> Response:
    m, user = _managed(request, number)
    makes, typed, had = _wider(request, m), _typed(request, form), _of(request, m)
    where = {a.key: a for a in makes}
    try:
        g = _given(request, typed, set(where))
        if (typed["day"], typed["hour"][:5]) == (had["day"], had["hour"]):  # (left alone: an hour told twice when the clocks change stays the one it was)
            g = Given(**{**g.__dict__, "starts": m.starts_at})
        was = Given(m.audience, had["titles"], had["words"], m.starts_at, had["minutes"], m.place)
        before, after = changed(_state(request, was), _state(request, g))
        with act(request, user, "meetings.change", f"meetings.item:{m.id}", reason="", ask_why=False, scope=where[m.audience].scope, before=before, after=after):
            service.change(_db(request), m.id, g.audience, g.titles, g.words, starts=g.starts, minutes=g.minutes, place=g.place)
    except MeetingError as e:
        return _form(request, typed, makes, number=m.id, error=e)
    return RedirectResponse(f"{_base(request)}/{m.id}", status_code=303)


@router.post("/{number:int}/cancel")
async def cancel(request: Request, number: int):
    form = await request.form(max_files=0, max_fields=5)
    return await run_in_threadpool(_cancel, request, number, str(form.get("on", "1")) == "1")


def _cancel(request: Request, number: int, on: bool) -> Response:
    """Called off (``on`` 1), or held after all (0)."""
    m, user = _managed(request, number)
    if on != (m.cancelled_at is not None):
        scope = service.audiences(request.app.state.nest).get(m.audience, service.Audience(m.audience)).scope
        with act(request, user, "meetings.cancel" if on else "meetings.restore", f"meetings.item:{m.id}", reason="", ask_why=False, scope=scope):
            service.cancel(_db(request), m.id, on)
    return RedirectResponse(f"{_base(request)}/{m.id}", status_code=303)


# --- in the audit log ------------------------------------------------------------------------------------------


def names(asked: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """audit.names: a meeting by its name."""
    request, wanted = asked
    numbers = {t: int(n) for t, _scope in wanted for kind, _sep, n in [t.partition(":")] if kind == "meetings.item" and n.isdecimal() and len(n) < 10}
    found, language = service.many(_db(request), set(numbers.values())), translator(request).locale
    return {(t, scope): {"name": service.said(m.titles, language), "href": f"{_base(request)}/{m.id}" if _gate(request, m.audience).read else None}
            for t, scope in wanted if (m := found.get(numbers.get(t, 0)))}  # fmt: skip
