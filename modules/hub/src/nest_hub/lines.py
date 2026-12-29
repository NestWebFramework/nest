"""A message as a page shows it, whoever reads it: plain values, no HTML (the template, and the
script with textContent, put them in the page)."""

from __future__ import annotations

import json
import re
import zlib
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from nest.text import marked, only_emoji, smileys

_URL = re.compile(r"https?://[^\s<>\"'`]{1,2000}", re.IGNORECASE)
_AFTER = ".,;:!?…)]}»”’*_"  # what ends a sentence, not an address
CARDS = 3  # at most, under one message
TONES = 8  # the avatars' colours (hub.css)
SOON = timedelta(minutes=5)  # after the one before it: longer, and a message has its head again
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def _links(url: str) -> bool:
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:
        return False


def parts(body: str, names: Iterable[tuple[int, int, int]] = (), *, marks: bool = False) -> list[dict[str, Any]]:
    """The text cut where it has web addresses: [{text}, {text, href}, ...], and where it has members' names (``names``: start, end,
    whose): {text, named}, whose number ``for_one`` takes away again. A name within an address is none. ``marks``: a piece marked bold, slanted or struck has its ``style``
    (nest.text.marked: letters of b, i, s), and the marks themselves are gone."""
    out: list[dict[str, Any]] = []
    at, names = 0, list(names)

    def plain(start: int, end: int) -> None:
        for a, b, whose in names:
            if start <= a and b <= end:
                if a > start:
                    out.append({"text": body[start:a]})
                out.append({"text": body[a:b], "named": whose})
                start = b
        if start < end:
            out.append({"text": body[start:end]})

    for m in _URL.finditer(body):
        url = m.group().rstrip(_AFTER)
        if not _links(url):
            continue
        plain(at, m.start())
        out.append({"text": url, "href": url})
        at = m.start() + len(url)
    plain(at, len(body))
    return _with_marks(body, out) if marks else out


def _with_marks(body: str, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The pieces of a text (which make it whole, in order) cut where a mark is."""
    out, at, pieces, n = [], 0, marked(body), 0
    for p in found:
        end = at + len(p["text"])
        while n < len(pieces) and pieces[n][1] <= at:
            n += 1
        for start, stop, style in pieces[n:]:
            if start >= end:
                break
            out.append({**p, "text": body[max(start, at) : min(stop, end)], **({"style": style} if style else {})})
        at = end
    return out


def for_one(line: dict[str, Any], user_id: int | None) -> dict[str, Any]:
    """A line (``line``) for its reader (None: a visitor), without the numbers of those it names: ``named`` is "me" or "other". A
    visitor is not led to its writer's page."""
    if user_id is None and "page" in line:
        line = {k: v for k, v in line.items() if k != "page"}
    if not any("named" in p for p in line.get("parts", ())):
        return line
    return {**line, "parts": [{**p, "named": "me" if p["named"] == user_id else "other"} if "named" in p else p for p in line["parts"]]}


def names_in(line: dict[str, Any]) -> set[int]:
    """The accounts a line names (as ``line`` gives it)."""
    return {p["named"] for p in line.get("parts", ()) if "named" in p}


def face(name: str, speaker: str, icon: dict[str, str] | None = None) -> dict[str, Any]:
    """Their icon, where the application has them (nest_auth.icons_beside); else a letter and a colour, always the
    same for one member."""
    letter = next((c for c in name if c.isalnum()), "?").upper()
    return {"name": name, "letter": letter, "tone": zlib.crc32(speaker.encode()) % TONES, "icon": icon}


def cards(found: list[dict[str, str]], ask: Callable[[str], Any]) -> list[dict[str, str]]:
    """What the application says of the addresses it knows (hub.card): nothing is fetched."""
    out = []
    for url in dict.fromkeys(p["href"] for p in found if "href" in p):
        said = ask(url)
        if isinstance(said, dict) and said.get("title"):
            colour = str(said.get("colour") or "slate")
            out.append(
                {
                    "href": url,
                    "title": str(said["title"])[:200],
                    "note": str(said.get("note") or "")[:200],
                    "colour": colour if re.fullmatch(r"[a-z0-9-]{1,60}", colour) else "slate",
                }
            )
        if len(out) == CARDS:
            break
    return out


def _local(at: str, zone: ZoneInfo) -> datetime:
    return datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(zone)


def when(at: str, zone: ZoneInfo) -> str:
    """The hour of today's messages, the day too of the older ones."""
    local = _local(at, zone)
    today = datetime.now(UTC).astimezone(zone).date()
    if local.date() == today:
        return local.strftime("%H:%M")
    return local.strftime("%d.%m %H:%M" if local.year == today.year else "%d.%m.%Y %H:%M")


def line(m: dict[str, Any], *, zone: ZoneInfo, staff: set[int], ask: Callable[[str], Any], by_day: bool = False, faces: bool = False, marks: bool = False, first_days: int = 0) -> dict[str, Any]:
    """A message of the chat (service.as_dict) as shown; the speaker's own number is not told. ``by_day``: it stands under a
    line with its day, and has the hour alone. ``faces``: a typed ":)" is an emoji (``alone``: there is nothing but one to three).
    ``marks``: ``*words*`` are bold (``parts``).
    ``first_days``: for how long somebody's first message is marked (``first``). Where it names members (``m["names"]``) the line is
    not for a page yet: see ``for_one``."""
    body = smileys(m["body"]) if faces else m["body"]
    found = parts(body, m.get("names") or (), marks=marks)
    who = m["speaker"][1:]
    said = {
        "id": m["id"],
        **face(m["name"], m["speaker"], m.get("icon")),
        "staff": who.isdigit() and int(who) in staff,
        "marks": m.get("marks", []),
        "at": m["at"],
        "time": when(m["at"], zone),
        "parts": found,
        "cards": cards(found, ask),
    }
    if by_day:
        local = _local(m["at"], zone)
        said |= {"time": local.strftime("%H:%M"), "day": local.strftime("%Y-%m-%d")}
    if faces and only_emoji(body):
        said["alone"] = True
    if first_days > 0:
        said["first"] = bool(m.get("first")) and datetime.now(UTC) - _local(m["at"], ZoneInfo("UTC")) < timedelta(days=first_days)
    if m.get("page"):
        said["page"] = m["page"]
    return said


# --- answers, signs, corrections (where the chat's settings let there be any) -----------------


def told(line: dict[str, Any], seen: dict[str, Any]) -> dict[str, Any]:
    """The same line (``for_one``) with what its reader sees under it and may do about it (``seen``: nest_chat.view.seen_by). ``typed``: one's own
    that may still be corrected, as it was typed, where it is shown otherwise. ``v`` grows with each
    change of the message; ``key`` is another whenever anything of the line is shown otherwise to this reader."""
    quote = seen["quote"]
    if quote is not None and quote["state"] == "there":  # (whose it is: the name, and the colour of their icon)
        icon = quote.get("icon")
        quote = {k: quote[k] for k in ("id", "state", "name", "text", "edited", "mine")} | {"ink": icon["colour"] if icon else ""}
    out = {**line, "mine": seen["mine"], "edited": bool(seen["edited_at"]), "quote": quote, "signs": seen["signs"], "may": seen["may"]}
    if seen["may"]["edit_until"] and seen["body"] != "".join(p["text"] for p in line["parts"]):
        out["typed"] = seen["body"]
    key = f"{zlib.crc32(json.dumps(out, sort_keys=True).encode()):08x}"
    if quote is not None and quote["state"] == "there":
        out["quote"] = quote | {"v": seen["quote"]["v"]}
    return {**out, "v": seen["v"], "key": key}


def accounts(said: Iterable[dict[str, Any]]) -> set[int]:
    """Who wrote these messages, and what they answer."""
    speakers = {x["speaker"] for m in said for x in (m, m.get("quote")) if x and "speaker" in x}
    return {int(s[1:]) for s in speakers if s[:1] == "u" and s[1:].isdigit()}


def _number(speaker: str) -> int:
    return int(speaker[1:]) if speaker[:1] == "u" and speaker[1:].isdigit() else 0


def with_each(said: Iterable[dict[str, Any]], give: Callable[[int, dict[str, Any]], dict[str, Any]]) -> list[dict[str, Any]]:
    """These messages, and what each answers, with something of their writers' beside (``give``: their account, what is there → more)."""
    out = []
    for m in said:
        quote = m.get("quote")
        if quote and "speaker" in quote:
            m = {**m, "quote": {**quote, **give(_number(quote["speaker"]), quote)}}
        out.append({**m, **give(_number(m["speaker"]), m)})
    return out


# --- messages in groups, by days --------------------------------------------------------------


def date(day: str, today: str, _: Callable[..., str]) -> str:
    """A day (2026-12-24) in words: Today, Yesterday, "Thursday, 24 December"; the year only when it is another. hub.js
    (``dated``) says the same."""
    at, now = datetime.strptime(day, "%Y-%m-%d"), datetime.strptime(today, "%Y-%m-%d")
    if at == now or at == now - timedelta(days=1):
        return _("Today") if at == now else _("Yesterday")
    form = "{weekday}, {day} {month}" if at.year == now.year else "{weekday}, {day} {month} {year}"
    return _(form, weekday=_(DAYS[at.weekday()]), day=at.day, month=_(MONTHS[at.month - 1]), year=at.year)


def places(lines: list[dict[str, Any]], *, zone: ZoneInfo, new: int | None, _: Callable[..., str]) -> list[dict[str, Any]]:
    """The lines of a page (``line``, by_day), each with where it stands among its neighbours: ``begins``, what the day's line over it
    says ("" when there is none); ``follows``, under the head of the one before it; ``followed``. ``new``: the one with "new
    messages" over it, which has its head. hub.js (``arrange``) says the same of the lines that come and go: one is not
    changed without the other."""
    today, out = datetime.now(UTC).astimezone(zone).strftime("%Y-%m-%d"), []
    for n, m in enumerate(lines):
        was = lines[n - 1] if n else None
        same = was is not None and was["day"] == m["day"]
        follows = bool(
            same and m["id"] != new and (was["name"], was["tone"]) == (m["name"], m["tone"])
            and abs(_local(m["at"], zone) - _local(was["at"], zone)) <= SOON
        )
        if follows:
            out[-1]["followed"] = True
        out.append({**m, "begins": "" if same else date(m["day"], today, _), "follows": follows, "followed": False})
    return out
