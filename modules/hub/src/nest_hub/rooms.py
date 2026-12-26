"""The application's rooms, as its module.yml writes them, and who may read and write each.

    hub:
      spaces:
        - title: The house
          rooms:
            - {slug: news, title: News, about: What is new., colour: slate, write: staff, read: everyone}
            - {slug: lounge, title: {ro: Salon, en: Lounge}, about: Talk about anything.}

``write``: everyone (who reads it and is a member; the default) or staff (who holds ``hub.announce``).
``read``: members (the default), everyone, visitors too, or staff (who holds ``hub.team``): for the
others there is no such room. A text is a string, translated by the
application's catalogs, or one for each language. ``colour`` is a name: the class hub-c-<colour>.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from nest_auth import current_user
from nest_chat import Access, SitePolicy

from nest.host import HostError, module_state

PREFIX = "hub."  # the rooms' keys in the chat
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
_RESERVED = {"blocked"}  # a page of the hub's own
_WRITE, _READ = ("everyone", "staff"), ("members", "everyone", "staff")

Text = str | dict[str, str]


@dataclass(frozen=True)
class Room:
    slug: str
    title: Text
    about: Text
    colour: str
    write: str
    read: str

    @property
    def key(self) -> str:
        return PREFIX + self.slug


@dataclass(frozen=True)
class Space:
    title: Text
    rooms: tuple[Room, ...]


def words(text: Text, _: Any, locale: str) -> str:
    """A room's text in the reader's language."""
    if isinstance(text, dict):
        return text.get(locale) or next(iter(text.values()), "")
    return _(text) if text else ""


def _text(value: Any, where: str, *, needed: bool = False) -> Text:
    if isinstance(value, dict):
        value = {str(k): str(v) for k, v in value.items() if v}
    elif value is not None:
        value = str(value)
    if needed and not value:
        raise HostError(f"hub: {where} needs a title")
    return value or ""


def _room(raw: Any, seen: set[str]) -> Room:
    if not isinstance(raw, dict):
        raise HostError(f"hub: a room is written as {{slug: ..., title: ...}}, not {raw!r}")
    slug = str(raw.get("slug") or "")
    if not _SLUG.fullmatch(slug) or slug in _RESERVED:
        raise HostError(f"hub: '{slug}' cannot be a room's slug (small letters, digits and -)")
    if slug in seen:
        raise HostError(f"hub: two rooms are called '{slug}'")
    seen.add(slug)
    if extra := set(raw) - {"slug", "title", "about", "colour", "write", "read"}:
        raise HostError(f"hub: room '{slug}' has unknown keys: {', '.join(sorted(map(str, extra)))}")
    write, read = str(raw.get("write") or "everyone"), str(raw.get("read") or "members")
    if write not in _WRITE or read not in _READ:  # a mistyped "members" must not open a room
        raise HostError(f"hub: room '{slug}': write is one of {_WRITE}, read one of {_READ}")
    colour = str(raw.get("colour") or "slate")
    if not _SLUG.fullmatch(colour):
        raise HostError(f"hub: room '{slug}': colour is a name, not '{colour}'")
    title = _text(raw.get("title"), f"room '{slug}'", needed=True)
    return Room(slug, title, _text(raw.get("about"), slug), colour, write, read)


def parse(sections: list[tuple[str, Any]]) -> tuple[Space, ...]:
    """The spaces, in the order they are written; HostError says what is wrong."""
    out, seen = [], set()
    for _owner, section in sections:
        spaces = section.get("spaces") if isinstance(section, dict) else None
        if not isinstance(spaces, list):
            raise HostError("hub: write the rooms as hub: {spaces: [{title: ..., rooms: [...]}]}")
        for raw in spaces:
            if not isinstance(raw, dict) or not isinstance(raw.get("rooms"), list):
                raise HostError("hub: a space has a title and a list of rooms")
            rooms = tuple(_room(r, seen) for r in raw["rooms"])
            out.append(Space(_text(raw.get("title"), "a space", needed=True), rooms))
    return tuple(out)


def reads(room: Room, user: Any) -> bool:
    if room.read == "staff":
        return user is not None and user.can("hub.team")
    return user is not None or room.read == "everyone"


def writes(room: Room, user: Any) -> bool:
    return user is not None and reads(room, user) and (room.write == "everyone" or user.can("hub.announce"))


class HubPolicy(SitePolicy):
    """The hub's rooms in the chat: the members' own names, as in the site's rooms. The rooms are
    asked of the running application (the chat's register is one for the whole process)."""

    def access(self, request: Any, room: str) -> Access | None:
        found = module_state(request, "hub")["rooms"].get(room.removeprefix(PREFIX))
        user = current_user(request)
        if found is None or not reads(found, user):
            return None
        if user is None:  # a visitor reads, and that is all
            return Access("", "", write=False)
        me = f"u{user.id}"
        name = self.names(request, [user.id]).get(user.id, me)
        return Access(me, name, write=writes(found, user), user_id=user.id)

    def judges(self, request: Any, room: str) -> bool:
        """The team's rooms: only by who reads them (one taken out of the list since: the team too)."""
        found, user = module_state(request, "hub")["rooms"].get(room.removeprefix(PREFIX)), current_user(request)
        return user is not None and (reads(found, user) if found else user.can("hub.team"))

    def keep_days(self, request: Any, room: str) -> int:
        return module_state(request, "hub")["keep_days"]
