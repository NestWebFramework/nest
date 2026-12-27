"""Rooms made, renamed, moved, closed and opened again while the site runs: what an application's own page calls.

    from nest_hub import keeping
    room = keeping.make(nest, "club", {"ro": "Grădina", "en": "The garden"}, {"ro": "Flori și pomi."})
    keeping.change(nest, room.slug, title={"ro": "Livada"})
    keeping.move(nest, room.slug, "up")
    keeping.close(nest, room.slug); keeping.reopen(nest, room.slug)
    keeping.pin(nest, room.slug, {"ro": "Joi la 20: povești"}, "/intalniri/3", until)     # the line at its head
    keeping.unpin(nest, room.slug)

``nest`` is ``request.app.state.nest``. The hub has no such page and asks nobody's rights here: whoever calls has asked
whether this member may (``host.lookup("hub.place", slug)`` says which space a room is in), and keeps the audit log. A
RoomError says why not, in words to translate. These ask the database: from a thread, as any plain route.

Each decides in a transaction nobody else changes the rooms in: of two closing the last two at once, one is refused."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from nest_auth import tidy_name
from nest_chat import service as chat
from sqlalchemy import select, text

from nest import local_path
from nest.templating import local_time, local_zone
from nest.text import fold, slugify
from nest_hub.catalogue import Whole, arrange
from nest_hub.models import HubRead, HubRoom, utcnow
from nest_hub.rooms import PREFIX, RESERVED, Pinned, Room, Space, Text, pinned_now, words

log = logging.getLogger("nest.hub")
AUDIENCES = ("space", "team")
TO_MOST = 300  # characters of the address a pinned line leads to
_MINUTE = "%Y-%m-%dT%H:%M"  # as a field of a form has a moment
SLUG_MOST = 50  # and what tells it from another ("-2")
_COLOUR = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")


class RoomError(ValueError):
    """Why not: ``code`` names it for an application's own words, ``key`` and ``params`` are the module's (its locales)."""

    KEYS = {
        "no_space": "No room can be made there.",
        "no_room": "This room is no longer here.",
        "title": "Give the room a name.",
        "title_long": "The name is too long ({n} characters at most).",
        "about_long": "The description is too long ({n} characters at most).",
        "same": "There is already a room with this name here.",
        "full": "No more rooms fit here ({n} at most).",
        "audience": "Choose who reads the room.",
        "keep": "This room always stays open.",
        "last": "The last open room here cannot be closed.",
        "closed": "The room is closed.",
        "open": "The room is open.",
        "pinned": "Write the line first.",
        "pinned_long": "The line is too long ({n} characters at most).",
        "pinned_to": "Where it leads is an address of this site, beginning with /.",
        "pinned_until": "That moment is not one to come.",
    }

    def __init__(self, code: str, **params: Any) -> None:
        self.code, self.params, self.key = code, params, self.KEYS[code]
        super().__init__(self.key.format(**params))


@dataclass(frozen=True)
class May:
    """What may be done with a room now, for the buttons of a page; ``why``: what keeps it from being closed."""

    up: bool = False
    down: bool = False
    close: bool = False
    reopen: bool = False
    why: RoomError | None = None


def _state(nest: Any) -> Mapping[str, Any]:
    return nest.module_state["hub"]


# --- what is written ------------------------------------------------------------------------------


def _tidy(value: Any) -> str:
    """One line as it reads: nothing invisible, nothing that turns the direction of a text, no pile of marks over a letter;
    what shows stays as typed ("…" too)."""
    line = unicodedata.normalize("NFC", str(value or "")[:2000])
    line = "".join(" " if c.isspace() else tidy_name(c) if c in "ŞşŢţ" else c for c in line if c.isspace() or tidy_name(c))
    out, marks = "", 0
    for c in unicodedata.normalize("NFC", line):
        marks = marks + 1 if unicodedata.category(c) in ("Mn", "Me") else 0
        out += c if marks <= 2 else ""
    return " ".join(out.split())


def _written(nest: Any, value: Text, setting: str) -> dict[str, str]:
    """A text given, by language: the site's own first (a plain string is in it), others only if the site has them."""
    given = value if isinstance(value, Mapping) else {_state(nest)["languages"][0]: value}
    out = {lang: line for lang in _state(nest)["languages"] if (line := _tidy(given.get(lang)))}
    most = _state(nest)[f"{setting}_most"]
    if any(len(line) > most for line in out.values()):
        raise RoomError(f"{setting}_long", n=most)
    return out


def _title(nest: Any, value: Text) -> dict[str, str]:
    out = _written(nest, value, "title")
    if _state(nest)["languages"][0] not in out or not all(any(c.isalnum() for c in line) for line in out.values()):
        raise RoomError("title")
    return out


def texts(nest: Any, value: Text) -> dict[str, str]:
    """A room's ``title`` or ``about`` by language, as a form to change it is filled: only the languages it is said in."""
    if isinstance(value, dict):
        return dict(value)
    first, *others = _state(nest)["languages"]
    own = _state(nest)["say"](value, first)
    said = {lang: _state(nest)["say"](value, lang) for lang in others}
    return {first: own, **{lang: line for lang, line in said.items() if line != own}} if own else {}


def _twice(nest: Any, title: dict[str, str], others: list[Room]) -> bool:
    """Whether somebody would read this name twice in the list, in any of the site's languages."""
    say = _state(nest)["say"]
    return any(fold(words(title, say, lang)) == fold(say(r.title, lang)) for r in others for lang in _state(nest)["languages"])


# --- decided, and told ----------------------------------------------------------------------------


@contextmanager
def _alone(nest: Any) -> Iterator[tuple[Any, dict[str, HubRoom], Whole]]:
    """A transaction in which nobody else changes the rooms: its session, the table's rows, the rooms by them."""
    db = _state(nest)["catalogue"].db
    with db.session() as s, s.begin():
        if db.dialect() == "sqlite":
            s.connection().exec_driver_sql("BEGIN IMMEDIATE")
        elif db.dialect() == "postgresql":
            s.execute(text("SELECT pg_advisory_xact_lock(hashtext('hub_room'))"))
        rows = {r.slug: r for r in s.scalars(select(HubRoom).with_for_update())}
        yield s, rows, arrange(_state(nest)["catalogue"].written, rows.values())


def _find(nest: Any, whole: Whole, slug: str) -> tuple[Room, list[Room]]:
    """A room that is there, and all those of its space (itself too), in their order."""
    there = _state(nest)["catalogue"].there
    for space in whole.spaces:
        rooms = [r for r in space.rooms if there(r)]
        for room in rooms:
            if room.slug == slug:
                return room, rooms
    raise RoomError("no_room")


def _row(s: Any, rows: dict[str, HubRoom], room: Room) -> HubRoom:
    if room.slug not in rows:
        rows[room.slug] = HubRoom(slug=room.slug, space=room.space)
        s.add(rows[room.slug])
    return rows[room.slug]


def _place(s: Any, rows: dict[str, HubRoom], order: list[Room]) -> None:
    for n, room in enumerate(order, 1):
        _row(s, rows, room).position = n


def _done(nest: Any, slug: str) -> Room:
    """Known here at once, and told to the open pages and the other workers."""
    whole = _state(nest)["catalogue"].look()
    try:
        _state(nest)["live"].tell({"kind": "rooms"})
    except Exception:  # noqa: BLE001 - it is done: the pages find out within the minute
        log.exception("hub: the open pages were not told of the rooms")
    return whole.ever[slug]


# --- the acts -------------------------------------------------------------------------------------


def make(nest: Any, space: str, title: Text, about: Text = "", audience: str = "space", *, colour: str = "", under: str = "") -> Room:
    """A new room in the space with this key, after its others (before those of the team, unless it is one).

    ``title``, ``about``: a string in the site's own language, or one for each. ``audience``: "space", those who read the rest of
    it (the members; or as the application answers ``place.access``), or "team"; it is never changed. Its address is made of its
    name, and is that of no other room there ever was: a number after it tells that there is, or was, one so called. ``under``:
    what the address begins with ("club": /club-the-garden); one for each part whose rooms the others are not to know of."""
    if audience not in AUDIENCES:
        raise RoomError("audience")
    if colour and not _COLOUR.fullmatch(colour):
        raise ValueError(f"a colour is a name, not {colour!r}")
    if not space or space not in {s.key for s in _state(nest)["catalogue"].written}:
        raise RoomError("no_space")
    called, said = _title(nest, title), _written(nest, about, "about")
    while True:
        slug = _free(nest, called, space, under)
        with _alone(nest) as (s, rows, whole):
            home: Space = next(x for x in whole.spaces if x.key == space)
            order = [r for r in home.rooms if _state(nest)["catalogue"].there(r)]
            if len(order) >= (most := _state(nest)["rooms_most"]):
                raise RoomError("full", n=most)
            if _twice(nest, called, order):
                raise RoomError("same")
            if slug in whole.ever:  # another worker made one so called meanwhile
                continue
            row = HubRoom(slug=slug, space=space, made=True, title=called, about=said, colour=colour, audience=audience)
            s.add(row)
            rows[slug] = row
            new = Room(slug, called, said, colour, "everyone", "members" if audience == "space" else "staff", space=space, made=True)
            after = [n for n, r in enumerate(order, 1) if audience == "team" or r.audience == "space"]
            order.insert(after[-1] if after else 0, new)
            _place(s, rows, order)
        return _done(nest, slug)


def _free(nest: Any, title: dict[str, str], space: str, under: str) -> str:
    """An address no room has or had: none of the table or the module.yml, nor one taken out of it since and still remembered."""
    catalogue = _state(nest)["catalogue"]
    base = slugify(f"{under} {next(iter(title.values()))}", max_length=SLUG_MOST, fallback=space[:SLUG_MOST])
    ever, n = {*catalogue.look().ever, *(r.slug for x in catalogue.written for r in x.rooms), *RESERVED}, 1
    while True:
        slug = base if n == 1 else f"{base}-{n}"
        n += 1
        if slug in ever or chat.history(catalogue.db, PREFIX + slug, limit=1):
            continue
        with catalogue.db.session() as s:
            if s.scalar(select(HubRead.room).where(HubRead.room == slug).limit(1)) is None:
                return slug


def change(nest: Any, slug: str, *, title: Text | None = None, about: Text | None = None) -> Room:
    """Another name or description (None: left as it is; its address stays). What is given as the module.yml has it is
    not kept apart: it follows the module.yml from then on."""
    with _alone(nest) as (s, rows, whole):
        room, near = _find(nest, whole, slug)
        own = next((r for x in _state(nest)["catalogue"].written for r in x.rooms if r.slug == slug and not room.made), None)
        if title is not None:
            called = _title(nest, title)
            if called != texts(nest, room.title) and _twice(nest, called, [r for r in near if r.slug != slug]):
                raise RoomError("same")
            _row(s, rows, room).title = None if own is not None and called == texts(nest, own.title) else called
        if about is not None:
            said = _written(nest, about, "about")
            _row(s, rows, room).about = None if own is not None and said == texts(nest, own.about) else said
    return _done(nest, slug)


def pin(nest: Any, slug: str, line: Text, to: str = "", until: datetime | None = None) -> Room:
    """One line at the head of the room, in place of the one there was: plain text, a string in the site's own language or one for each;
    ``to``: the address it leads to, of this site alone; ``until`` (UTC, without a zone): when it goes by itself."""
    said, to = _written(nest, line, "pinned"), str(to or "").strip()
    if _state(nest)["languages"][0] not in said:
        raise RoomError("pinned")
    if to and (len(to) > TO_MOST or not local_path(to, "")):
        raise RoomError("pinned_to")
    if until is not None and until <= utcnow():
        raise RoomError("pinned_until")
    with _alone(nest) as (s, rows, whole):
        room, _near = _find(nest, whole, slug)
        if room.closed_at is not None:
            raise RoomError("closed")
        row = _row(s, rows, room)
        row.pinned, row.pinned_to, row.pinned_until = said, to, until
    return _done(nest, slug)


def unpin(nest: Any, slug: str) -> Room:
    with _alone(nest) as (s, rows, whole):
        room, _near = _find(nest, whole, slug)
        if room.pinned is not None:
            row = _row(s, rows, room)
            row.pinned, row.pinned_to, row.pinned_until = None, "", None
    return _done(nest, slug)


def pinned(nest: Any, room: Room) -> Pinned | None:
    """The line at the head of the room now: ``words`` (by language), ``to``, ``until``; None: there is none, or its time has passed."""
    return pinned_now(room, utcnow())


def pin_fields(request: Any, room: Room, typed: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """``pin`` for the template hub/_pin_fields.html, the fields of that page's own form: as the line is, or as they were ``typed``."""
    nest, typed = request.app.state.nest, dict(typed or {})
    line, languages = pinned(nest, room), _state(nest)["languages"]
    said = texts(nest, line.words) if line else {}
    until = local_time(line.until, _zone(nest), _MINUTE) if line and line.until else ""
    return {
        "there": line is not None,
        "words": [{"lang": lang, "value": str(typed.get(f"pinned_{lang}", said.get(lang, "")))} for lang in languages],
        "to": str(typed.get("pinned_to", line.to if line else "")),
        "until": str(typed.get("pinned_until", until)),
        "most": _state(nest)["pinned_most"], "to_most": TO_MOST,
    }  # fmt: skip


def pin_typed(request: Any, form: Mapping[str, Any]) -> dict[str, Any]:
    """What those fields held, as ``pin`` takes it: ``pin(nest, slug, **pin_typed(request, form))``. An address copied whole from this
    site's own bar is taken as its path. The hour is the site's."""
    nest = request.app.state.nest
    to, until = str(form.get("pinned_to") or "").strip(), str(form.get("pinned_until") or "").strip()
    here = str(request.base_url).rstrip("/")
    if to.startswith(f"{here}/"):
        to = to.removeprefix(here)
    moment = None
    if until:
        try:
            moment = datetime.fromisoformat(until).replace(tzinfo=_zone(nest)).astimezone(UTC).replace(tzinfo=None)
        except (ValueError, OverflowError):
            raise RoomError("pinned_until") from None
    return {"line": {lang: str(form.get(f"pinned_{lang}") or "") for lang in _state(nest)["languages"]}, "to": to, "until": moment}


def _zone(nest: Any) -> Any:
    return local_zone(_state(nest)["limits"]().timezone)


def move(nest: Any, slug: str, way: str) -> bool:
    """One place "up" or "down" among the open rooms with the same readers; False: it is the first, or the last, already."""
    if way not in ("up", "down"):
        raise ValueError(f"up or down, not {way!r}")
    with _alone(nest) as (s, rows, whole):
        room, order = _find(nest, whole, slug)
        if room.closed_at is not None:
            raise RoomError("closed")
        other = _beside(room, order, way)
        if other is None:
            return False
        a, b = order.index(room), order.index(other)
        order[a], order[b] = order[b], order[a]
        _place(s, rows, order)
    _done(nest, slug)
    return True


def _beside(room: Room, near: list[Room], way: str) -> Room | None:
    like = [r for r in near if r.closed_at is None and r.audience == room.audience]
    at = like.index(room) + (1 if way == "down" else -1)
    return like[at] if 0 <= at < len(like) else None


def _stays(room: Room, near: list[Room]) -> RoomError | None:
    """What keeps an open room from being closed."""
    if room.keep:
        return RoomError("keep")
    talk = room.write == "everyone"  # then one where only the team writes does not stand for it
    others = (r for r in near if r.closed_at is None and r.audience == "space" and r.slug != room.slug and (r.write == "everyone" or not talk))
    return RoomError("last") if room.audience == "space" and not any(others) else None


def close(nest: Any, slug: str) -> Room:
    """Nobody writes in it any more. It is read for ``keep_days`` more, and may be opened again in that time; then it is gone."""
    with _alone(nest) as (s, rows, whole):
        room, near = _find(nest, whole, slug)
        if room.closed_at is not None:
            raise RoomError("closed")
        if (why := _stays(room, near)) is not None:
            raise why
        _row(s, rows, room).closed_at = utcnow().replace(microsecond=0)
    return _done(nest, slug)


def reopen(nest: Any, slug: str) -> Room:
    with _alone(nest) as (s, rows, whole):
        room, _near = _find(nest, whole, slug)
        if room.closed_at is None:
            raise RoomError("open")
        _row(s, rows, room).closed_at = None
    return _done(nest, slug)


def may(nest: Any, slug: str) -> May:
    """What may be done with a room as it is now (each act asks again)."""
    room, near = _find(nest, _state(nest)["catalogue"].whole, slug)
    if room.closed_at is not None:
        return May(reopen=True, why=RoomError("closed"))
    why = _stays(room, near)
    return May(_beside(room, near, "up") is not None, _beside(room, near, "down") is not None, why is None, False, why)


def spaces(nest: Any) -> tuple[Space, ...]:
    """The spaces with their rooms, for that page: the open ones in their order, then the closed that may still be read.
    Whoever asks reads them all here: show each member only what they may see."""
    return _state(nest)["catalogue"].spaces


def gone_at(nest: Any, room: Room) -> Any:
    """Until when (UTC, without a zone) a closed room is read and may be opened again; None: it is open."""
    return _state(nest)["catalogue"].gone_at(room)
