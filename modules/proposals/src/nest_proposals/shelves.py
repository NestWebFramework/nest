"""The shelves, as the application's module.yml writes them.

    proposals:
      shelves:
        - key: chess                 # in the addresses
          title: {en: Chess, ro: Șah}
          board: chess-ideas         # the forum's board its discussions are on: who reads and writes there does here
          group: chess               # optional: the forum's group of that board
          about: What you would like.  # optional: a line under the title
          scope: "club:chess"        # optional: the part of the site a role may be held in (proposals.manage)
          product: Chess             # optional: whose releases (the releases module) mark its proposals
          news: /chess/news/         # optional: the page that shows those releases (#<anchor> of each)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from nest.host import HostError

_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
Text = str | dict[str, str]
FIELDS = {"key", "title", "board", "group", "about", "scope", "product", "news"}


@dataclass(frozen=True)
class Shelf:
    key: str
    title: Text
    board: str
    group: str = ""
    about: Text = ""
    scope: str = ""
    product: str = ""
    news: str = ""


def parse(sections: list[tuple[str, Any]]) -> dict[str, Shelf]:
    out: dict[str, Shelf] = {}
    for _owner, section in sections:
        rows = section.get("shelves") if isinstance(section, dict) else None
        if not isinstance(rows, list) or set(section) != {"shelves"}:
            raise HostError("proposals: write the shelves as proposals: {shelves: [{key: ..., title: ..., board: ...}]}")
        for raw in rows:
            if not isinstance(raw, dict) or set(raw) - FIELDS:
                raise HostError(f"proposals: a shelf is written with {', '.join(sorted(FIELDS))}, not {raw!r}")
            key, board = str(raw.get("key") or ""), str(raw.get("board") or "")
            if not _KEY.fullmatch(key) or key in out:
                raise HostError(f"proposals: '{key}' cannot be a shelf's key (small letters, digits and -, each once)")
            if not _KEY.fullmatch(board) or board in {s.board for s in out.values()}:
                raise HostError(f"proposals: shelf '{key}' needs a board of its own (small letters, digits and -)")
            if not raw.get("title"):
                raise HostError(f"proposals: shelf '{key}' needs a title")
            out[key] = Shelf(**{k: v if isinstance(v, dict) else str(v or "") for k, v in raw.items()})
    return out


def said(text: Text, language: str) -> str:
    if isinstance(text, dict):
        return text.get(language) or next(iter(text.values()), "")
    return text
