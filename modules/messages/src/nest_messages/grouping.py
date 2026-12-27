"""The setting ``grouped``: where each line of a conversation stands among its neighbours. A line keeps its whole head in the
page; whether that is seen, and whether a day begins over it, comes from the line before it. talk.js (``group``) says the same
of the lines that come and go while the page is open: one is not changed without the other."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from nest.templating import local_time

SOON = timedelta(minutes=5)  # after the one before it: longer, and a line has its head again
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


@dataclass(frozen=True)
class Place:
    day: str  # "2026-12-24", in the site's zone
    date: str  # the same in words, whatever day it is now
    begins: str  # what the day's line over it says ("" when the line before it is of the same day)
    follows: bool  # under the head of the line before it
    followed: bool  # the line after it is under this one's


def date(at: datetime, zone: ZoneInfo, now: datetime, say: Callable[..., str]) -> str:
    """ "Thursday, 24 December"; the year only when it is another."""
    day, month, year, weekday = (int(x) for x in local_time(at, zone, "%d %m %Y %u").split())
    form = "{weekday}, {day} {month}" if str(year) == local_time(now, zone, "%Y") else "{weekday}, {day} {month} {year}"
    return say(form, weekday=say(DAYS[weekday - 1]), day=day, month=say(MONTHS[month - 1]), year=year)


def places(lines: Sequence[Any], *, zone: ZoneInfo, now: datetime, say: Callable[..., str], new: int | None = None) -> dict[int, Place]:
    """Of each of these lines, in their order. ``new``: the one with "new messages" over it, which has its head."""
    today = local_time(now, zone, "%Y-%m-%d")
    yesterday = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    days = [local_time(m.created_at, zone, "%Y-%m-%d") for m in lines]
    follows = [
        n > 0 and days[n] == days[n - 1] and m.id != new and m.sender_id == lines[n - 1].sender_id and abs(m.created_at - lines[n - 1].created_at) <= SOON
        for n, m in enumerate(lines)
    ]
    out = {}
    for n, m in enumerate(lines):
        said = date(m.created_at, zone, now, say)
        name = {today: say("Today"), yesterday: say("Yesterday")}.get(days[n], said)
        out[m.id] = Place(days[n], said, name if n == 0 or days[n] != days[n - 1] else "", follows[n], n + 1 < len(lines) and follows[n + 1])
    return out
