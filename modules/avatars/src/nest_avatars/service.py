"""Who has which motif. Whoever gives one takes the turn first (models.Turn), so two at the same moment are given
theirs one after the other, on any database; the motif's own key refuses it to a second member besides."""

from __future__ import annotations

import logging
import secrets
from collections.abc import Collection, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from nest_auth import users_by_ids
from sqlalchemy import delete, select, update

from nest_avatars import draw
from nest_avatars.models import Motif, Turn

log = logging.getLogger("nest.avatars")
TRIES = 200  # motifs tried for one member; far more than are needed with tens of thousands given
UNLIKE = 12  # the first of them must be unlike every other motif, whatever its colour: with up to some two thousand
# members any two are told apart without seeing colours; with more, those of one colour always are
AT_ONCE = 200  # members given their first in one page; the others at the next


def today() -> date:
    return datetime.now(UTC).date()


class Refused(Exception):
    """Another icon not given: ``why`` is "often" (enough for a day), "stays", or "none" (no motif is left)."""

    def __init__(self, why: str):
        self.why = why
        super().__init__(why)


def _turn(s: Any) -> None:
    if not s.execute(update(Turn).where(Turn.id == 1).values(n=Turn.n + 1)).rowcount:
        s.add(Turn(id=1, n=1))
        s.flush()


def _give(s: Any, user_id: int, but: int | None = None, **more: Any) -> Motif | None:
    """A motif nobody has or lately had, in a colour where none is like it. In one's turn. ``but``: the one just given
    up, not to be given back."""
    for n in range(TRIES):
        motif = draw.new()
        near = s.execute(select(Motif.motif, Motif.colour).where(Motif.motif.in_(draw.alike(motif)))).all()
        if near and n < UNLIKE:
            continue
        free = sorted(set(range(len(draw.COLOURS))) - {colour for _m, colour in near})
        if not free or any(m == motif for m, _colour in near):
            continue
        row = Motif(motif=motif, colour=secrets.choice(free), user_id=user_id, **more)
        s.add(row)
        s.flush()
        return row
    # so many are held that none is found: the one held longest is let go now, unlike all the others as it is
    ask = select(Motif).where(Motif.user_id.is_(None), Motif.motif != (-1 if but is None else but))
    row = s.scalar(ask.order_by(Motif.until, Motif.motif).limit(1))
    log.warning("icons run out: %s", "none to give" if row is None else "one was given before its time held was over")
    if row is not None:
        row.user_id, row.until, row.changed_on, row.changes = user_id, None, more.get("changed_on"), more.get("changes", 0)
        s.flush()
    return row


def icons(db: Any, ids: Iterable[int]) -> dict[int, dict[str, str]]:
    """people.icons: these members' icons, in one question; one who has none yet is given it now."""
    ids = {int(i) for i in ids}
    if not ids:
        return {}
    ask = select(Motif.user_id, Motif.motif, Motif.colour).where(Motif.user_id.in_(ids))
    with db.session() as s:
        found = {uid: draw.icon(motif, colour) for uid, motif, colour in s.execute(ask)}
    if missing := ids - set(found):
        found |= _first(db, missing)
    return found


def _first(db: Any, ids: Collection[int]) -> dict[int, dict[str, str]]:
    there = sorted(users_by_ids(db, list(ids)))[:AT_ONCE]  # (an account gone is given none)
    if not there:
        return {}
    out = {}
    with db.session() as s, s.begin():
        _turn(s)
        had = {row.user_id: row for row in s.scalars(select(Motif).where(Motif.user_id.in_(there)))}  # by another page, meanwhile
        for uid in there:
            row = had.get(uid) or _give(s, uid)
            if row is None:
                break
            out[uid] = draw.icon(row.motif, row.colour)
    return out


def left(db: Any, user_id: int, a_day: int) -> int:
    """How many times more the member may take another today."""
    with db.session() as s:
        row = s.scalar(select(Motif).where(Motif.user_id == user_id))
        return max(0, a_day - _taken(row))


def _taken(row: Motif | None) -> int:
    return row.changes if row is not None and row.changed_on == today() else 0


def another(db: Any, user_id: int, hold_days: int, a_day: int | None = None) -> dict[str, str]:
    """Another icon for a member; the one before is held. ``a_day``: how many they may take themselves in a day; None:
    the team gives it, and it is not counted. Refused, and nothing changed."""
    with db.session() as s, s.begin():
        _turn(s)
        row = s.scalar(select(Motif).where(Motif.user_id == user_id))
        taken = _taken(row)
        if a_day is not None:
            if taken >= a_day:
                raise Refused("often")
            taken += 1
        if row is not None:
            _hold(row, hold_days)
            s.flush()
        given = _give(s, user_id, row.motif if row is not None else None, changed_on=today() if taken else None, changes=taken)
        if given is None:
            raise Refused("none")
        return draw.icon(given.motif, given.colour)


def _hold(row: Motif, days: int) -> None:
    row.user_id, row.until, row.changed_on, row.changes = None, today() + timedelta(days=days), None, 0


def forget(db: Any, user_id: int, hold_days: int) -> None:
    """The account goes: its motif is nobody's, and held."""
    with db.session() as s, s.begin():
        row = s.scalar(select(Motif).where(Motif.user_id == user_id))
        if row is not None:
            _hold(row, hold_days)


def join(s: Any, old: int, new: int, hold_days: int) -> None:
    """account.join, in its session: the one that stays keeps its icon, and the other's is held; without one, it has the other's."""
    rows = {row.user_id: row for row in s.scalars(select(Motif).where(Motif.user_id.in_((old, new))))}
    if old in rows and new in rows:
        _hold(rows[old], hold_days)
    elif old in rows:
        rows[old].user_id = new
    s.flush()


def tidy(db: Any, hold_days: int) -> None:
    """The motifs held long enough may be given again. One whose account went without a word is held too."""
    with db.session() as s, s.begin():
        s.execute(delete(Motif).where(Motif.until < today()))
    last = 0
    while True:
        with db.session() as s:
            ids = list(s.scalars(select(Motif.user_id).where(Motif.user_id > last).order_by(Motif.user_id).limit(500)))
        if not ids:
            return
        last = ids[-1]
        unlink(db, ids, hold_days)


def unlink(db: Any, ids: Collection[int], hold_days: int) -> None:
    """No motif keeps the number of an account that is gone, of these."""
    for uid in set(ids) - set(users_by_ids(db, list(ids))):
        forget(db, uid, hold_days)
