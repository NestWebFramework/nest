"""What a member does to a message after it was said: a sign under it, their own corrected, their own deleted.

Each asks the message to be there (``room``: in that room; None is answered where there is none for them), the member
not to be muted, and only so many a minute. Whether the member may read and write the room, the caller has asked; and a
mute that holds in one part of the site alone, as for ``service.say``. The caller then tells the open pages
(``nest_chat.tell_changed``, ``tell_gone``).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from nest_db import Database
from sqlalchemy import delete, func, select, update

from nest_chat.models import ChatMessage, ChatSign, utcnow
from nest_chat.service import MOST, SHOWN, ChatError, Limits, _limit, muted_until, told, worded
from nest_chat.view import offered


def _here(message_id: int, room: str | None) -> list[Any]:
    return [ChatMessage.id == message_id, *SHOWN, *([ChatMessage.room == room] if room is not None else [])]


def _done(m: ChatMessage, changed: bool, **more: Any) -> dict[str, Any]:
    return {"id": m.id, "room": m.room, "v": m.version, "changed": changed, **more}


def sign(
    db: Database,
    message_id: int,
    user_id: int,
    speaker: str,
    name: str,
    given: str,
    *,
    limits: Limits,
    room: str | None = None,
    on: bool | None = None,
) -> dict[str, Any] | None:
    """A member's sign under a message: another takes the place of the one they had, the same again is taken back. ``on``: True
    only puts it, False only takes it back (for a script, whose request may be sent twice). A muted member may take theirs
    back, and that is all. ``{id, room, v, changed, sign}`` (``sign``: theirs now, or ""); ChatError: ``no_sign`` (not one of
    those offered here), ``own``, ``muted``, ``too_often``."""
    if given not in limits.signs:
        raise ChatError("no_sign")
    if not 0 < message_id <= MOST:
        return None
    _limit(f"sign:{user_id}", limits.signs_per_minute, code="too_often")
    until = muted_until(db, user_id)
    with db.session() as s:
        # written first: of two signs at once, one waits for the other (nothing is kept unless committed below)
        if not s.execute(update(ChatMessage).where(*_here(message_id, room)).values(version=ChatMessage.version + 1)).rowcount:
            return None
        m = s.scalars(select(ChatMessage).where(ChatMessage.id == message_id)).one()
        had = s.get(ChatSign, (message_id, user_id))
        same = had is not None and had.sign == given
        if (same and on is True) or (not same and on is False):
            s.rollback()
            m = s.get(ChatMessage, message_id)
            return _done(m, False, sign=had.sign if had is not None else "") if m is not None else None
        if same:
            s.delete(had)
        else:
            if m.user_id == user_id:
                raise ChatError("own")
            if until is not None:
                raise ChatError("muted", **told(until, limits.timezone))
            if given not in offered(limits, m.first):
                raise ChatError("no_sign")
            if had is None:
                s.add(ChatSign(message_id=message_id, user_id=user_id, speaker=speaker[:80], name=name[:120], sign=given))
            else:
                had.sign, had.name, had.created_at = given, name[:120], utcnow()
        s.flush()
        done = _done(m, True, sign="" if same else given)
        s.commit()
        return done


def edit(
    db: Database, message_id: int, user_id: int, body: str, *, limits: Limits, room: str | None = None, now: datetime | None = None
) -> dict[str, Any] | None:
    """One's own message corrected, for ``edit_minutes`` after it was written; its first wording is kept beside it, for whoever
    judges a report. ``{id, room, v, changed}``; ChatError: ``empty``, ``too_long``, ``muted``, ``too_late``, ``too_often``."""
    if limits.edit_minutes <= 0 or not 0 < message_id <= MOST:
        return None
    body = worded(body, limits)
    if (until := muted_until(db, user_id)) is not None:
        raise ChatError("muted", **told(until, limits.timezone))
    _limit(f"edit:{user_id}", limits.per_minute, code="too_often")
    now = now or utcnow()
    mine, since = [*_here(message_id, room), ChatMessage.user_id == user_id], now - timedelta(minutes=limits.edit_minutes)
    with db.session() as s:
        # (in one statement: the wording kept is the one it takes the place of, whatever else is written meanwhile)
        words = {"first_body": func.coalesce(ChatMessage.first_body, ChatMessage.body), "body": body, "edited_at": now, "version": ChatMessage.version + 1}
        fits = update(ChatMessage).where(*mine, ChatMessage.created_at > since, ChatMessage.body != body).values(**words)
        changed = bool(s.execute(fits.execution_options(synchronize_session=False)).rowcount)
        m = s.scalar(select(ChatMessage).where(*mine))
        if m is None:
            return None
        if not changed and m.created_at <= since:
            raise ChatError("too_late")
        done = _done(m, changed)
        s.commit()
        return done


def delete_own(db: Database, message_id: int, user_id: int, *, room: str | None = None, now: datetime | None = None) -> dict[str, Any] | None:
    """One's own message deleted: its words and its signs go, and it is shown nowhere; what is left (that there was one) goes
    with the room's days. If it was reported, the report has its copy; the writer is not told. ``{id, room}``."""
    if not 0 < message_id <= MOST:
        return None
    with db.session() as s, s.begin():
        gone = {"body": "", "first_body": None, "edited_at": None, "gone_at": now or utcnow(), "version": ChatMessage.version + 1}
        its = update(ChatMessage).where(*_here(message_id, room), ChatMessage.user_id == user_id).values(**gone)
        if not s.execute(its.execution_options(synchronize_session=False)).rowcount:
            return None
        s.execute(delete(ChatSign).where(ChatSign.message_id == message_id))
        return {"id": message_id, "room": s.scalar(select(ChatMessage.room).where(ChatMessage.id == message_id))}
