"""What the editors do, in the site's audit log: their acts in words, and what an entry, a category, a menu
and a picture are called there. None asks a reason: it is the site's own writing, its versions kept."""

from __future__ import annotations

from typing import Any

from nest_auth import act, by_field, changed, current_user, in_words
from sqlalchemy import select

from nest import admin_url, translator
from nest_content.models import Entry, Menu, MenuItem, Term

STATES = {"draft": "draft", "published": "published", "trash": "trash"}
FIELDS = {
    "title": "Title",
    "name": "Name",
    "slug": "Slug",
    "status": "Status",
    "body": "Text",
    "excerpt": "Summary",
    "description": "Description",
    "url": "Address",
}
_said = by_field(FIELDS, STATES)
ACTS: dict[str, Any] = {
    "content.entry_new": ("Page or article written", _said),
    "content.entry_save": ("Page or article changed", _said),
    "content.entry_restore": "Earlier version brought back",
    "content.entry_trash": ("Page or article put in the trash", in_words(STATES)),
    "content.entry_untrash": ("Page or article brought back from the trash", in_words(STATES)),
    "content.entry_delete": "Page or article deleted for good",
    "content.term_new": ("Category or tag added", _said),
    "content.term_save": ("Category or tag changed", _said),
    "content.term_delete": "Category or tag deleted",
    "content.media_add": "Picture added",
    "content.menu_new": "Menu added",
    "content.menu_save": "Menu renamed",
    "content.menu_delete": "Menu deleted",
    "content.item_new": "Link added to a menu",
    "content.item_save": ("Menu link changed", _said),
    "content.item_move": "Menu link moved",
    "content.item_delete": "Link taken off a menu",
}
KINDS = {
    "content.entry": (Entry, "title", "Page {n}"),
    "content.term": (Term, "name", "Category {n}"),
    "content.menu": (Menu, "title", "Menu {n}"),
    "content.menu_item": (MenuItem, "title", "Menu link {n}"),
}


def did(request: Any, user: Any, what: str, target: str, **more: Any) -> Any:
    """An editor's act, in the audit log: ``with did(request, user, "menu_new", "") as a: ...``."""
    return act(request, user, f"content.{what}", target, ask_why=False, **more)


def differs(was: dict[str, Any], now: dict[str, Any]) -> dict[str, str]:
    """``before`` and ``after`` of a thing saved; of a long text only that it changed, and how long it is."""

    def told(values: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
        out = dict(values)
        for key in ("body", "excerpt", "description"):
            if key in out and out[key] != other.get(key):
                out[key] = f"({len(out[key] or '')})"
        return out

    short_was, short_now = told(was, now), told(now, was)
    for key in ("body", "excerpt", "description"):  # as long as before, and yet another text
        if key in now and was.get(key) != now[key] and short_was.get(key) == short_now[key]:
            short_was[key] = "…"
    before, after = changed(short_was, short_now)
    return {"before": before, "after": after}


def names(asked: tuple[Any, set[tuple[str, str]]]) -> dict[tuple[str, str], dict[str, Any]]:
    """audit.names: each by its title, else by its number; opening in the editor for one who may edit."""
    request, wanted = asked
    _ = translator(request).scoped("content")[0]
    found: dict[str, dict[int, str]] = {}
    numbers: dict[str, set[int]] = {}
    for target, _scope in wanted:
        kind, _sep, n = target.partition(":")
        if kind in KINDS and n.isdecimal() and len(n) < 10:
            numbers.setdefault(kind, set()).add(int(n))
    if numbers:
        with request.app.state.nest.bindings.get("nest.db").session() as s:
            for kind, ids in numbers.items():
                table, field, _words = KINDS[kind]
                found[kind] = dict(s.execute(select(table.id, getattr(table, field)).where(table.id.in_(ids))).all())
    user = current_user(request)
    edits = user is not None and user.can("content.edit")
    paths = {"content.entry": "entries/{n}", "content.term": "terms/{n}", "content.menu": "menus/{n}"}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for target, scope in wanted:
        kind, _sep, n = target.partition(":")
        if kind == "content.media":
            out[target, scope] = {"name": n.rsplit("/", 1)[-1], "href": None}
        elif kind in KINDS and n.isdecimal() and len(n) < 10:
            there = int(n) in found.get(kind, {})
            href = admin_url(request, "content", paths[kind].format(n=n)) if edits and there and kind in paths else None
            out[target, scope] = {"name": found.get(kind, {}).get(int(n)) or _(KINDS[kind][2], n=n), "href": href}
    return out
