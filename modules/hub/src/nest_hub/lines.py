"""A message as a page shows it, whoever reads it: plain values, no HTML (the template, and the
script with textContent, put them in the page)."""

from __future__ import annotations

import re
import zlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

_URL = re.compile(r"https?://[^\s<>\"'`]{1,2000}", re.IGNORECASE)
_AFTER = ".,;:!?…)]}»”’*_"  # what ends a sentence, not an address
CARDS = 3  # at most, under one message
TONES = 8  # the avatars' colours (hub.css)


def _links(url: str) -> bool:
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:
        return False


def parts(body: str) -> list[dict[str, str]]:
    """The text cut where it has web addresses: [{text}, {text, href}, ...]."""
    out: list[dict[str, str]] = []
    at = 0
    for m in _URL.finditer(body):
        url = m.group().rstrip(_AFTER)
        if not _links(url):
            continue
        if m.start() > at:
            out.append({"text": body[at : m.start()]})
        out.append({"text": url, "href": url})
        at = m.start() + len(url)
    if at < len(body):
        out.append({"text": body[at:]})
    return out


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


def when(at: str, zone: ZoneInfo) -> str:
    """The hour of today's messages, the day too of the older ones."""
    local = datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(zone)
    today = datetime.now(UTC).astimezone(zone).date()
    if local.date() == today:
        return local.strftime("%H:%M")
    return local.strftime("%d.%m %H:%M" if local.year == today.year else "%d.%m.%Y %H:%M")


def line(m: dict[str, Any], *, zone: ZoneInfo, staff: set[int], ask: Callable[[str], Any]) -> dict[str, Any]:
    """A message of the chat (service.as_dict) as shown; the speaker's own number is not told."""
    found = parts(m["body"])
    who = m["speaker"][1:]
    return {
        "id": m["id"],
        **face(m["name"], m["speaker"], m.get("icon")),
        "staff": who.isdigit() and int(who) in staff,
        "marks": m.get("marks", []),
        "at": m["at"],
        "time": when(m["at"], zone),
        "parts": found,
        "cards": cards(found, ask),
    }
