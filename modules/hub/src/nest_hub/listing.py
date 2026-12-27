"""The list of rooms with their last words (the setting ``last_words``): who said them and when, as this reader sees them, and
the rooms silent for a week (``quiet_days``) folded under one line, out of which each comes by itself when something is new in it.

It is asked of the database in as many questions for thirty rooms as for one (nest_chat.service.lasts)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from nest_chat import view

from nest_hub.lines import DAYS, MONTHS
from nest_hub.rooms import Room


def ago(at: datetime, now: datetime, zone: ZoneInfo, _: Callable[..., str]) -> str:
    """When something was said (UTC, without a zone), in few words: "now", "5 min ago", "16:40", "yesterday", "Monday", "28 Dec.".
    rooms.js (``ago``) says the same as the time goes: one is not changed without the other."""
    minutes = int((now - at).total_seconds() // 60)
    if minutes < 60:
        return _("{n} min ago", n=minutes) if minutes > 0 else _("now")
    then, today = (x.replace(tzinfo=UTC).astimezone(zone) for x in (at, now))
    days = (today.date() - then.date()).days
    if days == 0:
        return then.strftime("%H:%M")
    if days < 7:
        return _("yesterday") if days == 1 else _(DAYS[then.weekday()])
    form = "{day} {month}" if then.year == today.year else "{day} {month} {year}"
    return _(form, day=then.day, month=short(_(MONTHS[then.month - 1])), year=then.year)


def short(month: str) -> str:
    return month if len(month) <= 3 else f"{month[:3].lower() if month.islower() else month[:3]}."


def spoken(zone: ZoneInfo, _: Callable[..., str]) -> dict[str, Any]:
    """The words of ``ago``, for the script."""
    return {
        "now": _("now"), "minutes": _("{n} min ago"), "yesterday": _("yesterday"), "days": [_(x) for x in DAYS],
        "months": [short(_(x)) for x in MONTHS], "form": _("{day} {month}"), "with_year": _("{day} {month} {year}"), "zone": zone.key,
    }  # fmt: skip


def last(m: Mapping[str, Any], cut: Callable[[str], str]) -> dict[str, Any]:
    """Of a message (service.as_dict), what the list says."""
    return {"id": m["id"], "name": m["name"], "text": cut(m["body"]), "at": m["at"]}


def word(line: Mapping[str, Any]) -> dict[str, Any]:
    """The same of a line as the pages are told of it live (lines.line)."""
    return {"id": line["id"], "name": line["name"], "text": view.cut("".join(p["text"] for p in line["parts"])), "at": line["at"]}


def dress(
    spaces: list[dict[str, Any]], rooms: Mapping[str, Room], lasts: Mapping[str, dict[str, Any]], *, days: int, now: datetime, when: Callable[[datetime], str]
) -> list[dict[str, Any]]:
    """The rows of web._spaces, each with its room's ``last`` words, and the quiet ones taken out of their spaces: they are what is
    returned. Never the one the reader is in, nor one with something new, nor one just made; and where all are silent none is quiet."""
    rows = [r for space in spaces for r in space["rooms"]]
    for n, row in enumerate(rows):
        said = lasts.get(rooms[row["slug"]].key)
        at = datetime.fromisoformat(said["at"].removesuffix("Z")) if said else None
        row |= {"n": n, "last": said and {**said, "when": when(at)}, "silent": days > 0 and _silent(rooms[row["slug"]], at, now - timedelta(days=days))}
    if not any(not r["silent"] and not r["closed"] for r in rows):
        for r in rows:
            r["silent"] = r["silent"] and r["closed"]
    for n, space in enumerate(spaces):
        space["n"] = n
        for r in space["rooms"]:
            r |= {"space": n, "of": space["title"] if space["apart"] and space["title"] != r["title"] else "", "quiet": r["silent"] and not r["here"] and not r["unread"]}
        space["rooms"], quiet = _two(space["rooms"], lambda r: not r["quiet"])
        space["quiet"] = quiet
    return [r for space in spaces for r in space["quiet"]]


def _silent(room: Room, last_at: datetime | None, since: datetime) -> bool:
    if room.closed_at is not None:
        return True
    return max(x for x in (last_at, room.made_at, datetime.min) if x is not None) < since


def _two(rows: Iterable[Any], first: Callable[[Any], bool]) -> tuple[list[Any], list[Any]]:
    one, other = [], []
    for r in rows:
        (one if first(r) else other).append(r)
    return one, other
