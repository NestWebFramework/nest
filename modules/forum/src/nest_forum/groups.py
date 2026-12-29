"""The boards' groups, as the application's module.yml writes them (none: the index is one list).

    forum:
      groups:
        - {key: club, title: {ro: Clubul, en: The club}, colour: blue, url: /club/forum/}

A board says which it is in by the group's key (``service.ensure_board(group=...)``, or its page in the
admin panel); a board in a board is in the outer one's group. A private board (with a scope) is in none.
A title is a string, translated by the application's catalogs, or one for each language; a colour is a
name: the class forum-c-<colour>. ``url`` (none by default) is a page of the application's own that shows the
group's boards: their pages then lead back there, not to the forum's index.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from nest import translator
from nest.host import HostError, module_state
from nest_forum import service

_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
Text = str | dict[str, str]


@dataclass(frozen=True)
class Group:
    key: str
    title: Text
    colour: str
    url: str = ""


def parse(sections: list[tuple[str, Any]]) -> dict[str, Group]:
    """The groups by key, in the order they are written; HostError says what is wrong."""
    out: dict[str, Group] = {}
    for _owner, section in sections:
        found = section.get("groups") if isinstance(section, dict) else None
        if not isinstance(found, list) or set(section) != {"groups"}:
            raise HostError("forum: write the boards' groups as forum: {groups: [{key: ..., title: ...}]}")
        for raw in found:
            if not isinstance(raw, dict) or set(raw) - {"key", "title", "colour", "url"}:
                raise HostError(f"forum: a group is written as {{key, title, colour, url}}, not {raw!r}")
            key, colour, title = str(raw.get("key") or ""), str(raw.get("colour") or "slate"), raw.get("title")
            if not _NAME.fullmatch(key) or key in out:
                raise HostError(f"forum: '{key}' cannot be a group's key (small letters, digits and -, each once)")
            if not _NAME.fullmatch(colour):
                raise HostError(f"forum: group '{key}': colour is a name, not '{colour}'")
            url = str(raw.get("url") or "")
            if url and not re.fullmatch(r"/(?!/)[A-Za-z0-9/_-]*", url):
                raise HostError(f"forum: group '{key}': url is a page of this site (/club/forum/), not '{url}'")
            title = {str(k): str(v) for k, v in title.items() if v} if isinstance(title, dict) else str(title or "")
            if not title:
                raise HostError(f"forum: group '{key}' needs a title")
            out[key] = Group(key, title, colour, url)
    return out


def words(request: Any, text: Text) -> str:
    """A text of the application's in the page's language."""
    t = translator(request)
    if isinstance(text, dict):
        return text.get(t.locale) or next(iter(text.values()), "")
    return t.scoped("forum")[0](text)


def shown(request: Any, key: str) -> dict[str, str] | None:
    """A group as a page shows it: {key, title, colour, url}; None when the application has none so called."""
    group = module_state(request, "forum")["groups"].get(key or "")
    return {"key": group.key, "title": words(request, group.title), "colour": group.colour, "url": group.url} if group else None


def of(request: Any, board: Any, trail: list[Any]) -> dict[str, str] | None:
    """The group a board's pages are in: the outermost board's (``trail``: the boards it is in)."""
    return None if board.scope else shown(request, (trail[0] if trail else board).group_key)


def colours(request: Any, db: Any, boards: list[Any]) -> dict[int, str]:
    """The colour of each board's group, for a list of topics from many boards; without those in no group."""
    known = module_state(request, "forum")["groups"]
    found = {b.id: of(request, b, service.trail(db, b) if b.parent_id is not None else []) for b in boards} if known else {}
    return {i: g["colour"] for i, g in found.items() if g}


def grouped(request: Any, rows: list[Any]) -> tuple[list[Any], list[dict[str, Any]]]:
    """The index's boards (service.boards): those in no group, and the groups that have any."""
    by: dict[str, list[Any]] = {}
    known = module_state(request, "forum")["groups"]
    for r in rows:
        by.setdefault(r.board.group_key if r.board.group_key in known else "", []).append(r)
    return by.get("", []), [{**(shown(request, k) or {}), "rows": by[k]} for k in known if k in by]
