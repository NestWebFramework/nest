"""The feed's format, and whatever is told in it made safe to keep: every text plain text of a
bounded length (escaped where it is shown), every version, day and address of the shape it should
have. What does not hold is left out, with a word on why; nothing here raises for one bad release.

    {"format": 1, "name": "…", "releases": [{"version": "1.2.0", "date": "2026-12-24",
      "title": {"en": "…"}, "text": {"en": "…"}, "url": "https://…",
      "pictures": [{"src": "https://…", "thumb": "https://…", "caption": {"en": "…"}}]}]}

A release may carry a "name" of its own, where a feed tells of several products, and the numbers of what it brings
([12, 40]), as the site where those are shown knows them: "proposals", those it carries out (the proposals module),
"issues", the problems it mends.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urlsplit

FORMAT = 1
RELEASES_MAX, PICTURES_MAX, LANGUAGES_MAX, NUMBERS_MAX = 500, 12, 12, 100
BROUGHT = ("proposals", "issues")  # lists of numbers, each optional
NAME_MAX, TITLE_MAX, CAPTION_MAX, TEXT_MAX = 60, 200, 300, 6000
_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}")
_LANGUAGE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})?")
# control characters, the marks that turn the direction of a text, halves of a letter
_UNSEEN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff\ud800-\udfff]")
_ADDRESS = re.compile(r"[!-~]{1,1000}")

Note = tuple[str, dict[str, Any]]  # words to translate, and what fills them


class FormatError(ValueError):
    """The whole is not a feed: nothing of it is taken."""

    def __init__(self, message: str, **params: Any):
        self.message, self.params = message, params
        super().__init__(message.format(**params))


@dataclass
class Told:
    """What one end told, cleaned: its releases, the versions named but not usable, the notes."""

    name: str = ""
    releases: list[dict[str, Any]] = field(default_factory=list)
    broken: set[str] = field(default_factory=set)
    notes: list[Note] = field(default_factory=list)


def line(value: Any, most: int) -> str:
    """One line of plain text."""
    if not isinstance(value, str):
        return ""
    return _cut(" ".join(_UNSEEN.sub(" ", value[: most * 8]).split()), most)


def paragraphs(value: Any, most: int = TEXT_MAX) -> str:
    """Plain text, its line ends kept."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\r\n?|[\u2028\u2029]", "\n", value[: most * 8])
    rows = [" ".join(row.split()) for row in _UNSEEN.sub(" ", text).split("\n")]
    return _cut(re.sub(r"\n{3,}", "\n\n", "\n".join(rows)).strip(), most)


def _cut(text: str, most: int) -> str:
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def said(value: Any, language: str, clean: Callable[[Any, int], str], most: int) -> dict[str, str]:
    """A text by language; one written once is in ``language``."""
    if isinstance(value, str):
        value = {language: value}
    if not isinstance(value, dict):
        return {}
    found = {}
    for code, text in value.items():
        if isinstance(code, str) and _LANGUAGE.fullmatch(code) and (text := clean(text, most)):
            found[code] = text
            if len(found) == LANGUAGES_MAX:
                break
    return found


def web(value: Any) -> str:
    """An http(s) address as it is, or ""."""
    if not isinstance(value, str) or not _ADDRESS.fullmatch(value):
        return ""
    try:
        parts = urlsplit(value)
        good = parts.scheme in ("http", "https") and parts.hostname and (parts.port or 1)
    except ValueError:
        return ""
    return value if good and "@" not in parts.netloc and "\\" not in value else ""


def origin(address: str) -> tuple[str, str, int]:
    parts = urlsplit(address)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or (443 if parts.scheme == "https" else 80)


def slug(name: str) -> str:
    """A name as it is compared and written in an address: "Jocul Meu" → jocul-meu."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-") or name.strip().lower()


def order(version: str) -> tuple[tuple[int, int, str], ...]:
    """What versions are ordered by: 0.10.0 after 0.9.1."""
    return tuple((1, int(p), "") if p.isdigit() else (0, 0, p) for p in re.findall(r"[0-9]+|[A-Za-z]+", version))


def releases(
    raw: Any,
    *,
    language: str,
    picture: Callable[[dict[str, Any]], tuple[dict[str, str] | None, Note | None]],
    link: Callable[[Any], str] = web,
    into: Told,
) -> Told:
    """The list of releases cleaned. ``picture`` finds one's files: {"src", "thumb"}, or why not."""
    if not isinstance(raw, list):
        raise FormatError("It has no list of releases.")
    if len(raw) > RELEASES_MAX:
        into.notes.append(("Only the first {n} releases are read.", {"n": RELEASES_MAX}))
    seen: set[tuple[str, str]] = set()
    for at, r in enumerate(raw[:RELEASES_MAX], 1):
        version = r.get("version") if isinstance(r, dict) else None
        if isinstance(version, float | int) and not isinstance(version, bool):  # 0.230 is read as 0.23
            into.notes.append(("Release {n}: its version is a number; write it in quotes.", {"n": at}))
            continue
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            into.notes.append(("Release {n} has no version.", {"n": at}))
            continue
        name = line(r.get("name"), NAME_MAX)
        if (slug(name), version) in seen:
            into.notes.append(("{version} is told twice: the first is kept.", {"version": version}))
            continue
        day = _day(r.get("date"))
        title = said(r.get("title"), language, line, TITLE_MAX)
        if not day or not title:
            why = "{version} has no title." if day else "{version} has no day (2026-12-31)."
            into.notes.append((why, {"version": version}))
            into.broken.add(version)
            continue
        seen.add((slug(name), version))
        one: dict[str, Any] = {"version": version, "date": day, "title": title}
        if name:
            one["name"] = name
        if text := said(r.get("text"), language, paragraphs, TEXT_MAX):
            one["text"] = text
        if url := link(r.get("url")):
            one["url"] = url
        for what in BROUGHT:
            if numbers := _numbers(r.get(what)):
                one[what] = numbers
        shown = []
        given = r.get("pictures")
        for p in given[:PICTURES_MAX] if isinstance(given, list) else []:
            files, note = picture(p) if isinstance(p, dict) else (None, ("A picture is not written as one.", {}))
            if note:
                into.notes.append(("{version}: " + note[0], {"version": version, **note[1]}))
            if files:
                shown.append({**files, "caption": said(p.get("caption"), language, line, CAPTION_MAX)})
        if shown:
            one["pictures"] = shown
        into.releases.append(one)
    into.notes = into.notes[:50]
    return into


def _numbers(value: Any) -> list[int]:
    """Whole numbers, each once."""
    if not isinstance(value, list):
        return []
    return [n for n in dict.fromkeys(x for x in value if type(x) is int) if 0 < n < 2**31][:NUMBERS_MAX]


def _day(value: Any) -> str:
    if isinstance(value, date):  # YAML's own (a time of day is let go)
        return f"{value:%Y-%m-%d}"
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return ""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def feed(raw: Any, *, language: str, picture: Callable[..., Any]) -> Told:
    """A whole feed, as another site sent it."""
    if not isinstance(raw, dict):
        raise FormatError("It is not a feed of releases.")
    if type(raw.get("format")) is not int or raw["format"] != FORMAT:
        raise FormatError("It is not of a format this version reads.")
    told = releases(raw.get("releases"), language=language, picture=picture, into=Told(line(raw.get("name"), NAME_MAX)))
    if raw["releases"] and not told.releases:
        raise FormatError("None of its releases can be read.")
    return told
