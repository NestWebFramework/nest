"""@name in the rooms (the setting ``mentions``): whose names stand in a message, for its marks and for the bell.

The names are found by whoever answers ``people.named`` (the forum does), by the longest that somebody has; where nobody does,
they are plain text. The name of a member who may not read the room stays as it was typed, and nobody is told: the one who wrote
learns nothing of it. Nothing is kept of what is found: it is looked for at each showing, by the names the members have then. A page
may be shown by what was found a moment ago; whoever is told of a message is looked for anew (``fresh``): a name may have passed to
another member since, or its member may no longer read the room."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterable
from typing import Any

from nest_auth import users_by_ids
from sqlalchemy import func, select

from nest_hub import bell
from nest_hub.models import HubNotice
from nest_hub.rooms import Room, gate

MOST = 5  # members named in one message
BY_ONE = 10  # told by one message, however often it is corrected
LOOKED_AT = 60  # different members named on a page, of whom it is asked whether they read the room
FOR = 30.0  # seconds it is believed that one reads a room (the bell asks again at each showing)

Name = tuple[int, int, int]  # where it begins and ends in the text, the @ with it, and whose it is


class Names:
    def __init__(self, host: Any, db: Any, on: Callable[[], bool]) -> None:
        self._host, self._db, self._on = host, db, on
        self._reads: dict[tuple[str, int], tuple[float, bool]] = {}

    def on(self) -> bool:
        """Whether names are looked for here at all."""
        return self._on() and self._host.answered("people.named")

    def find(self, room: Room | None, texts: list[str], *, fresh: bool = False) -> list[list[Name]] | None:
        """In each text, as it is shown, the names of those who read the room; None: it is not known (nobody looks for names here, or
        whoever does failed). ``fresh``: asked anew, for those who are told."""
        if room is None or not self.on():
            return None
        out: list[list[Name]] = [[] for _ in texts]
        asked = [i for i, text in enumerate(texts) if "@" in text]
        if not asked:
            return out
        try:
            found = self._host.lookup("people.named", {"texts": [texts[i] for i in asked], "most": MOST, "fresh": fresh}) or []
        except Exception:  # noqa: BLE001 - the messages are shown without
            self._host.log.exception("people.named failed")
            return None
        reads = self.readers(room, [x["id"] for some in found for x in some], fresh=fresh)
        for i, some in zip(asked, found, strict=False):
            out[i] = [(x["start"], x["end"], x["id"]) for x in some if x["id"] in reads]
        return out

    def readers(self, room: Room, ids: Iterable[int], *, fresh: bool = False) -> set[int]:
        """Those of these accounts who may read the room now (as it was known a moment ago, unless ``fresh``)."""
        now, some = time.monotonic(), list(dict.fromkeys(ids))[:LOOKED_AT]
        known = {i: said for i in some if not fresh and (said := self._reads.get((room.slug, i))) is not None and now - said[0] < FOR}
        if left := [i for i in some if i not in known]:
            users = users_by_ids(self._db, left)
            if len(self._reads) > 5000:
                self._reads.clear()
            for i in left:
                known[i] = self._reads[room.slug, i] = (now, i in users and self._may(room, users[i]))
        return {i for i in some if known[i][1]}

    def _may(self, room: Room, user: Any) -> bool:
        return gate(self._host, room, self._host.lookup("auth.rights", user) or user).read

    def forget(self, user_id: int | None) -> None:
        """What this member may read has changed (None: every member)."""
        for key in [k for k in list(self._reads) if user_id in (None, k[1])]:
            self._reads.pop(key, None)

    def tell(self, room: Room, message_id: int, ids: Collection[int], by: int) -> None:
        """To the bell of those named, once each by one message. ``ids``: as ``find`` gave them, ``fresh``."""
        if not (ids := list(dict.fromkeys(i for i in ids if i != by))):
            return
        with self._db.session() as s:
            told = int(s.scalar(select(func.count()).select_from(HubNotice).where(HubNotice.message_id == message_id)) or 0)
        if told < BY_ONE:
            bell.named(self._db, message_id, room.key, ids[: BY_ONE - told], by)
