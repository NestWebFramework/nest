"""Who may read, write and judge in a place of the site, asked of the application in one question.

A place is a room of the hub (``hub:<slug>``) or a public board of the forum (``forum:<slug>``; a board in a
board is in the outermost one's). Without an answer to ``place.access`` each module keeps its own rules; with
one, the application's answer is the whole rule, for every road to the place (pages, lists, counts, search,
notices, live pages)::

    host.answer("place.access", lambda ask: {"read": True, "write": ask["user"] is not None})

``ask``: ``user`` (a CurrentUser with its rights, or None: a visitor), ``place``, and ``memo``, a dict kept while
one request is answered (what was read once of the member need not be read for each place). The answer:

    read, write, judge   whether they may read; write; hide, mute and see the reports there (all False if not said)
    kind                 a short name for who reads it (a CSS class: place-<kind>)
    label                who reads it, in a word or two: shown beside its name and at the writing box
    open                 whether anyone reads it, without an account
    note                 a line at the writing box
    notice               a line under its name
    scope                where the judge's word holds: "" everywhere, else a part of the site ("club:chess")
    held                 until when (UTC, without a zone) this member may not write there, or None

A text is a string, or one for each language. No answer about a place, or one that fails: closed. When what a
member may read has changed, ``gather("place.changed", user_id)`` closes their live pages at once.
``place.team`` (a place: the ids of its team) says who is marked as the team there, whether or not they may act now.
``place.wider`` ({"from", "to"}, two places) says whether "to" is read by someone who may not read "from": what
was written in "from" is not moved there.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

log = logging.getLogger("nest.auth")
_KIND = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")

Text = str | dict[str, str]


@dataclass(frozen=True)
class Place:
    read: bool = False
    write: bool = False
    judge: bool = False
    kind: str = ""
    label: Text = ""
    open: bool = False
    note: Text = ""
    notice: Text = ""
    scope: str = ""
    held: datetime | None = None


CLOSED = Place()


def _text(value: Any) -> Text:
    if isinstance(value, dict):
        return {str(k): str(v) for k, v in value.items() if v}
    return str(value or "")


def place_access(nest: Any, user: Any, place: str, memo: dict[Any, Any] | None = None) -> Place | None:
    """What ``user`` may do in ``place``; None when the application says nothing of places (each module's
    own rules hold). ``memo``: what one request keeps; the answer too."""
    if not nest.answered("place.access"):
        return None
    memo = {} if memo is None else memo
    key = ("place", place, getattr(user, "id", None))
    if key not in memo:
        try:
            said = nest.lookup("place.access", {"user": user, "place": place, "memo": memo}) or {}
            read = said.get("read") is True
            kind = str(said.get("kind") or "")
            memo[key] = Place(
                read=read,
                write=read and user is not None and said.get("write") is True,
                judge=read and user is not None and said.get("judge") is True,
                kind=kind if _KIND.fullmatch(kind) else "",
                label=_text(said.get("label")),
                open=said.get("open") is True,
                note=_text(said.get("note")),
                notice=_text(said.get("notice")),
                scope=str(said.get("scope") or ""),
                held=said.get("held"),
            ) if read else CLOSED  # fmt: skip
        except Exception:  # noqa: BLE001 - not known who may read it: nobody
            log.exception("place.access failed for %s: closed", place)
            memo[key] = CLOSED
    return memo[key]


def place_memo(request: Any) -> dict[Any, Any]:
    """What ``place_access`` keeps while this request is answered."""
    memo = getattr(request.state, "places", None)
    if memo is None:
        memo = request.state.places = {}
    return memo


def place_wider(nest: Any, was: str, to: str) -> bool:
    """Whether what was written in one place would be read by more people in the other. Not known: yes."""
    if was == to or not nest.answered("place.access"):
        return False
    try:
        return nest.lookup("place.wider", {"from": was, "to": to}) is not False
    except Exception:  # noqa: BLE001
        log.exception("place.wider failed for %s and %s: refused", was, to)
        return True


def place_team(nest: Any, place: str) -> set[int] | None:
    """The accounts marked as the team in a place (beside their names there), as the application says
    (``place.team``, a place: their ids); None when it says nothing, and each module marks its own."""
    if not nest.answered("place.team"):
        return None
    try:
        return set(nest.lookup("place.team", place) or ())
    except Exception:  # noqa: BLE001 - shown without the mark
        log.exception("place.team failed for %s", place)
        return set()


def place_words(text: Text, locale: str) -> str:
    """A place's text in the page's language."""
    if isinstance(text, dict):
        return text.get(locale) or next(iter(text.values()), "")
    return text


def place_shown(request: Any, place: Place | None) -> dict[str, Any] | None:
    """A place as a page shows it (auth/place.html), in the page's language; None when there is nothing to say."""
    from nest import translator  # noqa: PLC0415

    if place is None or not place.label:
        return None
    locale = translator(request).locale
    return {
        "kind": place.kind,
        "open": place.open,
        **{k: place_words(getattr(place, k), locale) for k in ("label", "note", "notice")},
    }
