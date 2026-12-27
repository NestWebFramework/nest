"""Typed faces turned into emoji as one writes, and a button with the usual ones (see module.yml and the README).

A page with a ``<textarea data-smileys>`` includes ``smileys/script.html`` when ``smileys_on`` (a template global) is true.
What is shown is turned by ``nest.text`` (``smileys``, ``smileys_html``, ``only_emoji``), with this module or without it."""

from __future__ import annotations

import json
from typing import Any

from nest import ModuleHost, translator

__all__ = ["ROWS", "setup"]

# the button's emoji and their names, said by screen readers; none newer than Unicode 12, so that older phones have them
ROWS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Faces", (
        ("🙂", "smile"), ("😄", "laugh"), ("😆", "laughing hard"), ("😂", "tears of joy"), ("😉", "wink"), ("😊", "warm smile"),
        ("😍", "in love"), ("😎", "sunglasses"), ("😛", "tongue out"), ("🤔", "thinking"), ("😮", "surprise"), ("🙁", "sad"),
        ("😢", "crying"), ("😡", "angry"), ("😴", "asleep"),
    )),
    ("Gestures", (
        ("👍", "thumb up"), ("👎", "thumb down"), ("👏", "applause"), ("🙏", "thank you"), ("👋", "wave"), ("💪", "strength"),
        ("🤝", "handshake"), ("👌", "all right"), ("🤞", "fingers crossed"),
    )),
    ("Hearts", (
        ("❤️", "red heart"), ("🧡", "orange heart"), ("💛", "yellow heart"), ("💚", "green heart"), ("💙", "blue heart"),
        ("💔", "broken heart"),
    )),
    ("Things", (
        ("🍺", "beer"), ("☕", "coffee"), ("🔥", "fire"), ("⚔️", "crossed swords"), ("🛡️", "shield"), ("🏰", "castle"),
        ("👑", "crown"), ("🎉", "celebration"), ("⭐", "star"), ("🌹", "rose"),
    )),
)  # fmt: skip


def setup(host: ModuleHost) -> None:
    said: dict[str, str] = {}  # the rows in each language, as the script reads them

    def rows(request: Any) -> str:
        words = translator(request)
        if words.locale not in said:
            _ = words.scoped("smileys")[0]
            said[words.locale] = json.dumps([[_(title), [[x, _(name)] for x, name in row]] for title, row in ROWS], ensure_ascii=False, separators=(",", ":"))
        return said[words.locale]

    @host.context
    def _smileys(request: Any) -> dict[str, Any]:
        return {"smileys_on": True, "smileys_rows": lambda: rows(request)}
