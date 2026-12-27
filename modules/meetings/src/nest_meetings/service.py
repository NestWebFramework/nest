"""The meetings and who comes, apart from the pages. Who may read one is asked of the application (``gate``); making,
changing and calling off ask nobody's rights here: whoever calls has asked (``Audience.managed_by``).

    n = service.make(db, "members", {"en": "An evening at the inn"}, starts=..., minutes=60, place="/rooms/inn", by=user.id)
    service.come(db, n, user.id)              # on=False takes it back
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from nest_auth import Place, move_rows, place_access, place_words
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError

from nest import local_path
from nest_meetings.models import Coming, Meeting, utcnow

log = logging.getLogger("nest.meetings")

KEEP = timedelta(days=1)  # after its end: who said they come is deleted
TITLE_MOST, WORDS_MOST, LINES_MOST, PLACE_MOST = 80, 400, 2, 300
SHORTEST, LONGEST, AHEAD_MOST = 10, 24 * 60, 366  # minutes, minutes, days
MEMBERS = "members"
_KEY = re.compile(r"[a-z0-9][a-z0-9:_-]{0,79}")

Text = str | dict[str, str]


class MeetingError(ValueError):
    def __init__(self, message: str, **params: object):
        self.message, self.params = message, params
        super().__init__(message.format(**params) if params else message)


# --- for whom ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Audience:
    key: str
    label: Text = ""  # none: the module's own word for the members
    scope: str = ""  # the part of the site whose ``meetings.manage`` makes them ("": only one held everywhere)

    def managed_by(self, user: Any) -> bool:
        return user is not None and user.can_in(self.scope or (), "meetings.manage")


def audiences(nest: Any) -> dict[str, Audience]:
    """Whom a meeting may be made for, as the application says (``meetings.audiences``); else the members."""
    if not nest.answered("meetings.audiences"):
        return {MEMBERS: Audience(MEMBERS)}
    try:
        said = nest.lookup("meetings.audiences", None) or ()
        rows = [Audience(str(r["key"]), r.get("label") or str(r["key"]), str(r.get("scope") or "")) for r in said]
    except Exception:  # noqa: BLE001 - not known for whom: none is made meanwhile
        log.exception("meetings.audiences failed")
        return {}
    if wrong := [a.key for a in rows if not _KEY.fullmatch(a.key)]:
        log.error("meetings.audiences: not a key: %s", ", ".join(map(repr, wrong)))
    return {a.key: a for a in rows if _KEY.fullmatch(a.key)}


def gate(nest: Any, user: Any, audience: str, memo: dict[Any, Any] | None = None) -> Place:
    """What this member (None: a visitor) may do with the meetings of an audience: as the application answers
    ``place.access``; else the members see those of the members, and nobody any other."""
    said = place_access(nest, user, f"meetings:{audience}", memo)
    if said is not None:
        return said
    theirs = user is not None and audience == MEMBERS
    return Place(read=theirs, write=theirs)


def may_manage(nest: Any, user: Any, audience: str, memo: dict[Any, Any] | None = None) -> bool:
    """Whether they may make, change and call off its meetings (one the application no longer names: who may everywhere)."""
    if user is None or not gate(nest, user, audience, memo).read:
        return False
    return audiences(nest).get(audience, Audience(audience)).managed_by(user)


# --- a meeting's own words and hours -----------------------------------------------------------------


def by_language(text: str) -> dict[str, str]:
    return json.loads(text or "{}")


def said(text: str, language: str) -> str:
    """A text kept by language, in this one, else in the first it has."""
    return place_words(by_language(text), language)


def state(m: Meeting, now: datetime | None = None) -> str:
    now = now or utcnow()
    return "ahead" if now < m.starts_at else "on" if now < m.ends_at else "over"


def _titles(titles: Mapping[str, str]) -> str:
    kept = {k: " ".join(str(v).split()) for k, v in titles.items() if str(v).strip()}
    if not kept:
        raise MeetingError("Give the meeting a name.")
    if any(len(v) > TITLE_MOST for v in kept.values()):
        raise MeetingError("The name is too long ({n} characters at most).", n=TITLE_MOST)
    return json.dumps(kept, ensure_ascii=False)


def _words(words: Mapping[str, str]) -> str:
    kept = {k: [line for x in str(v).splitlines() if (line := " ".join(x.split()))] for k, v in words.items()}
    if any(len(lines) > LINES_MOST for lines in kept.values()):
        raise MeetingError("Say it in {n} lines at most.", n=LINES_MOST)
    if any(sum(map(len, lines)) > WORDS_MOST for lines in kept.values()):
        raise MeetingError("What it is about is too long ({n} characters at most).", n=WORDS_MOST)
    return json.dumps({k: "\n".join(lines) for k, lines in kept.items() if lines}, ensure_ascii=False)


def _place(place: str) -> str:
    place = str(place or "").strip()
    if place and (len(place) > PLACE_MOST or not local_path(place, "")):
        raise MeetingError("The place is an address of this site, beginning with /.")
    return place


def _hours(starts: datetime, minutes: int, was: datetime | None = None) -> dict[str, datetime]:
    """``was``: when it began until now; one that is on already keeps its hour."""
    now = utcnow()
    if not SHORTEST <= minutes <= LONGEST:
        raise MeetingError("A meeting lasts from {least} minutes to {most} hours.", least=SHORTEST, most=LONGEST // 60)
    if starts != was and starts < now or starts + timedelta(minutes=minutes) <= now:
        raise MeetingError("That hour has passed.")
    if starts > now + timedelta(days=AHEAD_MOST):
        raise MeetingError("Choose a day within a year.")
    return {"starts_at": starts, "ends_at": starts + timedelta(minutes=minutes)}


# --- made, changed, called off --------------------------------------------------------------------------


def make(db: Any, audience: str, titles: Mapping[str, str], words: Mapping[str, str] | None = None, *, starts: datetime,
         minutes: int = 60, place: str = "", by: int | None = None) -> int:  # fmt: skip
    """``starts``: UTC, without a zone. The number of the meeting."""
    if not _KEY.fullmatch(audience):
        raise MeetingError("Choose who may see it.")
    m = Meeting(audience=audience, titles=_titles(titles), words=_words(words or {}), place=_place(place), by_id=by,
                **_hours(starts, minutes))  # fmt: skip
    with db.session() as s, s.begin():
        s.add(m)
        s.flush()
        return m.id


def change(db: Any, number: int, audience: str, titles: Mapping[str, str], words: Mapping[str, str], *, starts: datetime,
           minutes: int, place: str = "") -> None:  # fmt: skip
    """For others than before: the answers given are deleted, for they were given to other readers."""
    if not _KEY.fullmatch(audience):
        raise MeetingError("Choose who may see it.")
    with db.session() as s, s.begin():
        m = s.get(Meeting, number)
        if m is None or state(m) == "over":
            raise MeetingError("This meeting is over.")
        now = {"audience": audience, "titles": _titles(titles), "words": _words(words), "place": _place(place), **_hours(starts, minutes, m.starts_at)}
        if audience != m.audience:
            s.execute(delete(Coming).where(Coming.meeting_id == number))
        s.execute(update(Meeting).where(Meeting.id == number).values(**now))


def cancel(db: Any, number: int, on: bool = True) -> None:
    """Called off, or (``on`` False) held after all."""
    with db.session() as s, s.begin():
        s.execute(update(Meeting).where(Meeting.id == number, Meeting.ends_at > utcnow()).values(cancelled_at=utcnow() if on else None))


def get(db: Any, number: int) -> Meeting | None:
    with db.session() as s:
        return s.get(Meeting, number)


def many(db: Any, numbers: Collection[int]) -> dict[int, Meeting]:
    if not numbers:
        return {}
    with db.session() as s:
        return {m.id: m for m in s.scalars(select(Meeting).where(Meeting.id.in_(list(numbers))))}


def ahead(db: Any) -> list[Meeting]:
    """Those on now and those to come, the nearest first, the ones called off with them."""
    with db.session() as s:
        return list(s.scalars(select(Meeting).where(Meeting.ends_at > utcnow()).order_by(Meeting.starts_at, Meeting.id)))


# --- who comes -----------------------------------------------------------------------------------------------


def come(db: Any, number: int, user_id: int, on: bool = True) -> None:
    """They come (once, however often pressed), or no longer do. Whether they may is asked before."""
    if not on:
        with db.session() as s, s.begin():
            s.execute(delete(Coming).where(Coming.meeting_id == number, Coming.user_id == user_id))
        return
    with contextlib.suppress(IntegrityError), db.session() as s, s.begin():  # pressed twice at once: it is there
        m, now = s.get(Meeting, number), utcnow()
        if m is None or s.get(Coming, (number, user_id)) is not None:
            return
        s.add(Coming(meeting_id=number, user_id=user_id, at=now, seen_at=now if m.starts_at <= now else None))  # (who comes in late knows)


def comers(db: Any, numbers: Collection[int]) -> dict[int, list[int]]:
    """The accounts that come to each, the first to say so first."""
    out: dict[int, list[int]] = {}
    if numbers:
        with db.session() as s:
            q = select(Coming.meeting_id, Coming.user_id).where(Coming.meeting_id.in_(list(numbers))).order_by(Coming.at, Coming.user_id)
            for number, user_id in s.execute(q):
                out.setdefault(number, []).append(user_id)
    return out


def tidy(db: Any, now: datetime | None = None) -> int:
    """Who said they come to what ended a day ago is deleted."""
    with db.session() as s, s.begin():
        old = select(Meeting.id).where(Meeting.ends_at <= (now or utcnow()) - KEEP)
        return s.execute(delete(Coming).where(Coming.meeting_id.in_(old)).execution_options(synchronize_session=False)).rowcount


def reads_less(nest: Any, db: Any, user_of: Any, user_id: int | None = None) -> None:
    """What this member (None: any) may see has changed: they no longer come to what they may not see any more, where they
    could not take it back. ``user_of``: a number → the member with their rights, or None."""
    with db.session() as s:
        q = select(Coming.user_id, Coming.meeting_id, Meeting.audience).join(Meeting, Meeting.id == Coming.meeting_id)
        rows = s.execute(q if user_id is None else q.where(Coming.user_id == user_id)).all()
    who, memos = {uid: user_of(uid) for uid in {r.user_id for r in rows}}, {}
    for uid, number, audience in rows:
        if who[uid] is not None and not gate(nest, who[uid], audience, memos.setdefault(uid, {})).read:
            come(db, number, uid, on=False)


# --- the bell (the README's shapes) ----------------------------------------------------------------------------


def _begun(user_id: int, now: datetime) -> tuple[Any, ...]:
    return Coming.user_id == user_id, Meeting.cancelled_at.is_(None), Meeting.starts_at <= now, Meeting.ends_at > now - KEEP


def begun(nest: Any, db: Any, user: Any, memo: dict[Any, Any] | None = None) -> list[tuple[Meeting, bool]]:
    """The meetings they come to that have begun, the latest first, those they may see now: (a meeting, not seen yet)."""
    with db.session() as s:
        q = select(Meeting, Coming.seen_at).join(Coming, Coming.meeting_id == Meeting.id).where(*_begun(user.id, utcnow()))
        rows = s.execute(q.order_by(Meeting.starts_at.desc(), Meeting.id.desc())).all()
    memo = {} if memo is None else memo
    return [(m, seen is None or seen < m.starts_at) for m, seen in rows if gate(nest, user, m.audience, memo).read]


def called_off(nest: Any, db: Any, user: Any, memo: dict[Any, Any] | None = None) -> list[tuple[Meeting, bool]]:
    """The meetings they said they come to that were called off since, the latest first, as ``begun`` gives them."""
    with db.session() as s:
        q = select(Meeting, Coming.seen_at).join(Coming, Coming.meeting_id == Meeting.id)
        q = q.where(Coming.user_id == user.id, Meeting.cancelled_at.is_not(None), Meeting.ends_at > utcnow() - KEEP)
        rows = s.execute(q.order_by(Meeting.cancelled_at.desc(), Meeting.id.desc())).all()
    memo = {} if memo is None else memo
    return [(m, seen is None or seen < m.cancelled_at) for m, seen in rows if gate(nest, user, m.audience, memo).read]


def seen(db: Any, user_id: int, at: datetime) -> None:
    at = min(at, utcnow())
    with db.session() as s, s.begin():
        theirs = select(Meeting.id).where(or_(Meeting.starts_at <= at, Meeting.cancelled_at <= at))
        q = update(Coming).where(Coming.user_id == user_id, Coming.meeting_id.in_(theirs), or_(Coming.seen_at.is_(None), Coming.seen_at < at))
        s.execute(q.values(seen_at=at).execution_options(synchronize_session=False))


# --- an account's end, its copy, two made one ----------------------------------------------------------------------


def forget(db: Any, user_id: int) -> None:
    with db.session() as s, s.begin():
        s.execute(delete(Coming).where(Coming.user_id == user_id))
        s.execute(update(Meeting).where(Meeting.by_id == user_id).values(by_id=None))


def export(db: Any, user_id: int, language: str) -> dict[str, Any]:
    def row(m: Meeting) -> dict[str, Any]:
        return {"number": m.id, "title": said(m.titles, language), "starts": m.starts_at.isoformat(timespec="seconds") + "Z"}

    with db.session() as s:
        comes = s.execute(select(Meeting, Coming.at).join(Coming, Coming.meeting_id == Meeting.id).where(Coming.user_id == user_id).order_by(Meeting.id)).all()
        made = s.scalars(select(Meeting).where(Meeting.by_id == user_id).order_by(Meeting.id)).all()
        return {"comes_to": [{**row(m), "said_at": at.isoformat(timespec="seconds") + "Z"} for m, at in comes], "made": [row(m) for m in made]}


def join_members(s: Any, old: int, new: int) -> None:
    move_rows(s, Coming.user_id, old, new, Coming.meeting_id)
    move_rows(s, Meeting.by_id, old, new)
