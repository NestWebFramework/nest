"""The application's rooms, as its module.yml writes them, and who may read and write each.

    hub:
      spaces:
        - title: The house
          rooms:
            - {slug: news, title: News, about: What is new., colour: slate, write: staff, read: everyone}
            - {slug: lounge, title: {ro: Salon, en: Lounge}, about: Talk about anything.}

A space ``apart: true`` has a world of its own: beside its rooms the list leaves out the other spaces apart
(the list's own page has them all). One with a ``key`` (a short name, for good) may be given more rooms while the site
runs (keeping.py; catalogue.py has them all as they are now). A room ``keep: true`` is never closed there.

``write``: everyone (who reads it and is a member; the default) or staff (who holds ``hub.announce``).
``read``: members (the default), everyone, visitors too, or staff (who holds ``hub.team``): for the
others there is no such room. An application that answers ``place.access`` (nest_auth.places) says instead
who reads, writes and moderates each room, and both are then only words. A text is a string, translated by the
application's catalogs, or one for each language. ``colour`` is a name: the class hub-c-<colour>.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from nest_auth import Place, current_user, place_access, place_memo
from nest_chat import Access, SitePolicy

from nest.host import HostError, module_state

PREFIX = "hub."  # the rooms' keys in the chat
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
RESERVED = {"blocked", "reports"}  # pages of the hub's own
_WRITE, _READ = ("everyone", "staff"), ("members", "everyone", "staff")

Text = str | dict[str, str]


@dataclass(frozen=True)
class Pinned:
    """The line at the head of a room, while it stands there."""

    words: Text
    to: str = ""  # an address of this site: what it speaks of
    until: datetime | None = None


@dataclass(frozen=True)
class Room:
    slug: str
    title: Text
    about: Text
    colour: str
    write: str
    read: str
    keep: bool = False
    space: str = ""  # its space's key
    made: bool = False  # while the site runs, not in the module.yml
    closed_at: datetime | None = None
    made_at: datetime | None = None  # of one made while the site runs
    pinned: Pinned | None = None  # as it was written; whether it still stands: pinned_now

    @property
    def key(self) -> str:
        return PREFIX + self.slug

    @property
    def audience(self) -> str:
        """Whom it is for: "team", or "space": whoever reads the rest of its space."""
        return "team" if self.read == "staff" else "space"


@dataclass(frozen=True)
class Space:
    title: Text
    rooms: tuple[Room, ...]
    apart: bool = False
    key: str = ""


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


def _room(raw: Any, seen: set[str], space: str) -> Room:
    if not isinstance(raw, dict):
        raise HostError(f"hub: a room is written as {{slug: ..., title: ...}}, not {raw!r}")
    slug = str(raw.get("slug") or "")
    if not _SLUG.fullmatch(slug) or slug in RESERVED:
        raise HostError(f"hub: '{slug}' cannot be a room's slug (small letters, digits and -)")
    if slug in seen:
        raise HostError(f"hub: two rooms are called '{slug}'")
    seen.add(slug)
    if extra := set(raw) - {"slug", "title", "about", "colour", "write", "read", "keep"}:
        raise HostError(f"hub: room '{slug}' has unknown keys: {', '.join(sorted(map(str, extra)))}")
    write, read = str(raw.get("write") or "everyone"), str(raw.get("read") or "members")
    if write not in _WRITE or read not in _READ:  # a mistyped "members" must not open a room
        raise HostError(f"hub: room '{slug}': write is one of {_WRITE}, read one of {_READ}")
    colour = str(raw.get("colour") or "slate")
    if not _SLUG.fullmatch(colour):
        raise HostError(f"hub: room '{slug}': colour is a name, not '{colour}'")
    if not isinstance(raw.get("keep", False), bool):
        raise HostError(f"hub: room '{slug}': keep is true or false")
    title = _text(raw.get("title"), f"room '{slug}'", needed=True)
    return Room(slug, title, _text(raw.get("about"), slug), colour, write, read, raw.get("keep", False), space)


def parse(sections: list[tuple[str, Any]]) -> tuple[Space, ...]:
    """The spaces, in the order they are written; HostError says what is wrong."""
    out, seen, keys = [], set(), set()
    for _owner, section in sections:
        spaces = section.get("spaces") if isinstance(section, dict) else None
        if not isinstance(spaces, list):
            raise HostError("hub: write the rooms as hub: {spaces: [{title: ..., rooms: [...]}]}")
        for raw in spaces:
            if not isinstance(raw, dict) or not isinstance(raw.get("rooms"), list):
                raise HostError("hub: a space has a title and a list of rooms")
            key = str(raw.get("key") or "")
            if key and (not _SLUG.fullmatch(key) or key in keys):
                raise HostError(f"hub: '{key}' cannot be a space's key (small letters, digits and -, each once)")
            keys.add(key)
            rooms = tuple(_room(r, seen, key) for r in raw["rooms"])
            out.append(Space(_text(raw.get("title"), "a space", needed=True), rooms, bool(raw.get("apart")), key))
    return tuple(out)


def pinned_now(room: Room, now: datetime) -> Pinned | None:
    """The line at the head of the room, if its time has not passed; one closed has none."""
    line = room.pinned
    return line if line is not None and room.closed_at is None and (line.until is None or line.until > now) else None


def space_of(spaces: Iterable[Space], room: Room) -> Space | None:
    return next((space for space in spaces if any(r.slug == room.slug for r in space.rooms)), None)


def called(spaces: Iterable[Space], room: Room, say: Callable[[Text], str]) -> tuple[str, str]:
    """Its space's name, and its own away from its space: with that name before it where the space is apart (each of
    those may have a "General talk"). ``say``: a text in the reader's language."""
    space = space_of(spaces, room)
    title, home = say(room.title), say(space.title) if space is not None else ""
    return home, f"{home} · {title}" if space is not None and space.apart and home != title else title


def place_of(room: Room) -> str:
    """The room among the site's places (nest_auth.places)."""
    return f"hub:{room.slug}"


def gate(nest: Any, room: Room, user: Any, memo: dict[Any, Any] | None = None) -> Place:
    """What this member (None: a visitor) may do in the room: as the application answers
    ``place.access``, or else by the room's own ``read`` and ``write``. In one closed nobody writes."""
    said = place_access(nest, user, place_of(room), memo)
    if said is not None:
        return said if room.closed_at is None else replace(said, write=False)
    can = getattr(user, "can", lambda _right: False)  # (an account with no rights read: a member)
    read = can("hub.team") if room.read == "staff" else user is not None or room.read == "everyone"
    return Place(
        read=read,
        write=read and room.closed_at is None and user is not None and (room.write == "everyone" or can("hub.announce")),
        judge=read and can("chat.moderate"),
        open=room.read == "everyone",
    )


class HubPolicy(SitePolicy):
    """The hub's rooms in the chat: the members' own names, as in the site's rooms. The rooms are
    asked of the running application (the chat's register is one for the whole process)."""

    def access(self, request: Any, room: str) -> Access | None:
        found = module_state(request, "hub")["rooms"].get(room.removeprefix(PREFIX))
        user = current_user(request)
        if found is None or not (may := gate(request.app.state.nest, found, user, place_memo(request))).read:
            return None
        if user is None:  # a visitor reads, and that is all
            return Access("", "", write=False)
        me = f"u{user.id}"
        name = self.names(request, [user.id]).get(user.id, me)
        write = may.write and module_state(request, "hub")["held"](may, user.id) is None
        return Access(me, name, write=write, user_id=user.id)

    def judges(self, request: Any, room: str) -> bool:
        """Only who sees to the room (one taken out of the list since: the team)."""
        found, user = module_state(request, "hub")["rooms"].get(room.removeprefix(PREFIX)), current_user(request)
        if user is None:
            return False
        return gate(request.app.state.nest, found, user, place_memo(request)).judge if found else user.can("hub.team")

    def keep_days(self, request: Any, room: str) -> int:
        return module_state(request, "hub")["keep_days"]
