"""The rooms as they are now: those of the module.yml, with what was changed of them while the site runs, and those made
meanwhile (the table hub_room; keeping.py writes it). A site where nobody made or changed any has them as written.

They are read from memory. The process that changes them reads the table again at once; the others are told over
``nest.pubsub``, or find out within a few seconds, as each looks at the table now and then (one small question,
whatever the number of pages and messages)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any

from sqlalchemy import select

from nest_hub.models import HubRoom, utcnow
from nest_hub.rooms import Pinned, Room, Space

log = logging.getLogger("nest.hub")
OLD = 15.0  # seconds after which what is known is looked at as it is used (where no background task did it)


@dataclass(frozen=True)
class Whole:
    """Every space with all its rooms in their order, those long closed too; and each room there ever was, by its slug."""

    spaces: tuple[Space, ...]
    ever: Mapping[str, Room]


@dataclass(frozen=True)
class _Shown:
    whole: Whole
    days: int
    until: datetime | None  # when the next closed room goes
    spaces: tuple[Space, ...]
    rooms: Mapping[str, Room]


def _in_order(written: list[Room], made: list[Room], at: Mapping[str, int | None]) -> list[Room]:
    """By their positions; one without (the module.yml's, not moved since) after the room it is written after."""
    out = sorted((r for r in (*written, *made) if at.get(r.slug) is not None), key=lambda r: (at[r.slug], r.slug))
    for n, room in enumerate(written):
        if at.get(room.slug) is None:
            out.insert(out.index(written[n - 1]) + 1 if n else 0, room)
    return out


def _pinned(row: HubRoom) -> Pinned | None:
    return Pinned(row.pinned, row.pinned_to, row.pinned_until) if row.pinned else None


def arrange(written: Iterable[Space], rows: Iterable[HubRoom]) -> Whole:
    """The spaces of the module.yml with what the table says of their rooms."""
    said = {r.slug: r for r in rows}
    ever: dict[str, Room] = {}
    spaces = []
    colours = {space.key: space.rooms[0].colour for space in written if space.rooms}
    for row in said.values():
        if row.made:
            ever[row.slug] = Room(
                row.slug, row.title or row.slug, row.about or "", row.colour or colours.get(row.space, "slate"), "everyone",
                "members" if row.audience == "space" else "staff", space=row.space, made=True, closed_at=row.closed_at,
                made_at=row.created_at, pinned=_pinned(row),
            )  # fmt: skip
    for space in written:
        own = []
        for room in space.rooms:
            row = said.get(room.slug)
            if row is not None and row.made:  # what was said in it was said to the readers it was made for
                log.error("hub: a room made on the site is already called '%s': the module.yml's is left out", room.slug)
                continue
            if row is not None:
                about = room.about if row.about is None else row.about
                room = replace(room, title=row.title or room.title, about=about, closed_at=row.closed_at, pinned=_pinned(row))
            ever[room.slug] = room
            own.append(room)
        made = [r for r in ever.values() if r.made and r.space == space.key]
        at = {r.slug: said[r.slug].position for r in (*own, *made) if r.slug in said}
        spaces.append(replace(space, rooms=tuple(_in_order(own, made, at))))
    return Whole(tuple(spaces), MappingProxyType(ever))


class Catalogue:
    """``spaces`` and ``rooms``: those there are, the closed ones too (last in their space) for as long as they may be read."""

    def __init__(self, db: Any, written: tuple[Space, ...], keep_days: Callable[[], int]) -> None:
        self.db, self.written, self.keep_days = db, written, keep_days
        self._lock = threading.Lock()  # (never held over a question to the database: that has a gate of its own)
        self._whole: Whole | None = None
        self._rows: Any = None
        self._asked = self._had = 0  # the looks begun; the one whose answer is kept
        self._at = 0.0
        self._shown: _Shown | None = None

    # --- as the table is -----------------------------------------------------------------

    def look(self) -> Whole:
        """What the table says now. An answer that comes after a later look's is not kept."""
        with self._lock:
            self._asked += 1
            turn = self._asked
        try:
            with self.db.session() as s:
                rows = s.scalars(select(HubRoom).order_by(HubRoom.slug)).all()
        except Exception:
            if self._whole is None:
                raise
            log.exception("hub: the rooms were not looked at; they stay as they were known")
            self._at = time.monotonic()
            return self._whole
        now = [
            (r.slug, r.space, r.made, r.title, r.about, r.colour, r.audience, r.position, r.closed_at, r.pinned, r.pinned_to, r.pinned_until)
            for r in rows
        ]
        whole = self._whole if self._whole is not None and now == self._rows else arrange(self.written, rows)
        with self._lock:
            if turn > self._had:
                self._had, self._rows, self._whole, self._at = turn, now, whole, time.monotonic()
            return self._whole or whole

    @property
    def whole(self) -> Whole:
        """All there ever were. The same object for as long as nothing changed."""
        if self._whole is None or time.monotonic() - self._at > OLD:
            return self.look()
        return self._whole

    # --- as they are shown ---------------------------------------------------------------

    def gone_at(self, room: Room) -> datetime | None:
        """When a closed room can no longer be read, nor opened again; None: it is open."""
        return None if room.closed_at is None else room.closed_at + timedelta(days=self.keep_days())

    def there(self, room: Room, now: datetime | None = None) -> bool:
        gone = self.gone_at(room)
        return gone is None or gone > (now or utcnow())

    def _now(self) -> _Shown:
        shown, whole, days, now = self._shown, self.whole, self.keep_days(), utcnow()
        if shown is None or shown.whole is not whole or shown.days != days or (shown.until is not None and shown.until <= now):
            spaces = tuple(
                replace(space, rooms=tuple(sorted((r for r in space.rooms if self.there(r, now)), key=lambda r: r.closed_at is not None)))
                for space in whole.spaces
            )
            rooms = {r.slug: r for space in spaces for r in space.rooms}
            until = min((end for r in rooms.values() if (end := self.gone_at(r)) is not None), default=None)
            shown = self._shown = _Shown(whole, days, until, spaces, MappingProxyType(rooms))
        return shown

    @property
    def spaces(self) -> tuple[Space, ...]:
        return self._now().spaces

    @property
    def rooms(self) -> Mapping[str, Room]:
        return self._now().rooms

    def place(self, name: Any) -> dict[str, Any] | None:
        """hub.place: what an application decides by, of any room there ever was (``hub:<slug>`` or its slug)."""
        slug = str(name).removeprefix("hub:")
        room = self.whole.ever.get(slug)
        if room is None:
            return None
        return {"space": room.space, "audience": room.audience, "made": room.made, "closed": room.closed_at is not None,
                "gone": slug not in self.rooms}  # fmt: skip
