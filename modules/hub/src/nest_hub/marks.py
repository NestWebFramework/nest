"""What each member has read. Opening a room writes its mark at once, if it moved. While a room is
open its page says now and then how far it is read: these wait in memory and are written together
every few seconds (Marks.flush), not one by one. Another worker sees them after that; a worker
killed before it loses a few seconds of marks, and those messages show as new once more."""

from __future__ import annotations

import threading
from typing import Any

from nest_auth import move_rows, users_by_ids
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from nest_hub.models import HubRead


class Marks:
    def __init__(self, db: Any) -> None:
        self._db = db
        self._waiting: dict[tuple[int, str], int] = {}
        self._lock = threading.Lock()

    def of(self, user_id: int) -> dict[str, int]:
        """{room: the last message read}, for the rooms ever read."""
        with self._db.session() as s:
            q = select(HubRead.room, HubRead.last_read).where(HubRead.user_id == user_id)
            out = {room: last for room, last in s.execute(q)}
        with self._lock:
            for (who, room), last in self._waiting.items():
                if who == user_id:
                    out[room] = max(last, out.get(room, 0))
        return out

    def note(self, user_id: int, room: str, last: int) -> None:
        """Read so far; written at the next flush."""
        with self._lock:
            self._waiting[user_id, room] = max(last, self._waiting.get((user_id, room), 0))

    def flush(self) -> None:
        with self._lock:
            now, self._waiting = self._waiting, {}
        if not now:
            return
        try:
            self.write(now)
        except Exception:
            for (user_id, room), last in now.items():  # the next flush tries again
                self.note(user_id, room, last)
            raise

    def write(self, marks: dict[tuple[int, str], int]) -> None:
        """A mark only moves on, whoever writes last."""
        try:
            self._write(marks)
        except IntegrityError:  # another worker made one of the rows meanwhile: it is there now
            self._write(marks)

    def _write(self, marks: dict[tuple[int, str], int]) -> None:
        with self._db.session() as s, s.begin():
            who = {user_id for user_id, _room in marks}
            q = select(HubRead.user_id, HubRead.room, HubRead.last_read).where(HubRead.user_id.in_(who))
            have = {(user_id, room): last for user_id, room, last in s.execute(q)}
            for (user_id, room), last in marks.items():
                if (user_id, room) not in have:
                    s.add(HubRead(user_id=user_id, room=room, last_read=last))
                elif have[user_id, room] < last:
                    s.execute(
                        update(HubRead)
                        .where(HubRead.user_id == user_id, HubRead.room == room, HubRead.last_read < last)
                        .values(last_read=last)
                    )

    def join(self, s: Any, old: int, new: int) -> Any:
        """account.join: what either had read is read."""
        move_rows(s, HubRead.user_id, old, new, HubRead.room, later=HubRead.last_read)

        def those_waiting() -> None:
            with self._lock:
                theirs = {room: self._waiting.pop((who, room)) for who, room in list(self._waiting) if who == old}
            for room, last in theirs.items():
                self.note(new, room, last)

        return those_waiting

    def forget(self, user_id: int) -> None:
        with self._lock:
            for key in [k for k in self._waiting if k[0] == user_id]:
                del self._waiting[key]
        with self._db.session() as s, s.begin():
            s.execute(delete(HubRead).where(HubRead.user_id == user_id))

    def forget_gone(self) -> None:
        """What a page left open in another worker wrote after its account was gone."""
        with self._db.session() as s:
            ids = list(s.scalars(select(HubRead.user_id).distinct()))
        for at in range(0, len(ids), 500):
            some = ids[at : at + 500]
            for user_id in set(some) - users_by_ids(self._db, some).keys():
                self.forget(user_id)
