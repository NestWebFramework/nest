"""The chat's work, for its own pages and for any application's routes: say something in a room,
read a room, a speaker's talks between two, read marks, blocks, reports and their judging.

A room keeps its messages ``keep_days``; a talk between two (a room with members) keeps them.
Each message carries the name its speaker had then; the account behind it (``user_id``) is
only for blocks and moderation, never shown.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from nest_db import Database
from sqlalchemy import delete, func, select, update

from nest_chat.models import ChatBlock, ChatMember, ChatMessage, ChatReport, utcnow


class ChatError(ValueError):
    """Said to the speaker: empty, too long, too many at once. ``code`` names it for an
    application's own words; ``key`` and ``params`` are the module's (its locales)."""

    KEYS = {
        "empty": "Write something first.",
        "too_long": "At most {n} characters.",
        "too_many": "Too many messages; wait a moment.",
    }

    def __init__(self, code: str, **params: Any) -> None:
        self.code, self.params = code, params
        self.key = self.KEYS.get(code, code)
        super().__init__(self.key.format(**params) if params else self.key)


@dataclass(frozen=True)
class Limits:
    max_length: int = 500
    per_minute: int = 12
    keep_days: int = 7
    history: int = 50


_sent: dict[str, deque[float]] = defaultdict(deque)  # speaker: when they last spoke (this worker)


def _limit(speaker: str, per_minute: int, now: float | None = None) -> None:
    now = time.time() if now is None else now
    q = _sent[speaker]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= per_minute:
        raise ChatError("too_many")
    q.append(now)


def as_dict(m: ChatMessage) -> dict[str, Any]:
    return {
        "id": m.id,
        "room": m.room,
        "speaker": m.speaker,
        "name": m.name,
        "body": m.body,
        "at": m.created_at.isoformat(timespec="seconds") + "Z",
    }


def say(
    db: Database,
    room: str,
    speaker: str,
    name: str,
    body: str,
    *,
    user_id: int | None = None,
    members: tuple[tuple[str, str], ...] = (),
    limits: Limits = Limits(),
) -> dict[str, Any]:
    """A message in a room; ``members``: a talk's two (speaker, name), each remembered with how
    far they read (the speaker has read their own). Old messages of a room go."""
    body = (body or "").replace("\r\n", "\n").strip()
    if not body:
        raise ChatError("empty")
    if len(body) > limits.max_length:
        raise ChatError("too_long", n=limits.max_length)
    _limit(speaker, limits.per_minute)
    with db.session() as s:
        m = ChatMessage(room=room, speaker=speaker, name=name[:120], user_id=user_id, body=body)
        s.add(m)
        s.flush()
        for who, called in members:
            row = s.get(ChatMember, (room, who))
            if row is None:
                row = ChatMember(room=room, speaker=who, name=called[:120])
                s.add(row)
            row.name = called[:120] or row.name
            row.last_at = m.created_at
            if who == speaker:
                row.last_read = m.id
        if not members:  # a room: its old messages go
            cutoff = utcnow() - timedelta(days=limits.keep_days)
            s.execute(
                delete(ChatMessage).where(ChatMessage.room == room, ChatMessage.created_at < cutoff)
            )
        s.commit()
        return as_dict(m)


def history(
    db: Database,
    room: str,
    *,
    before: int | None = None,
    limit: int = 50,
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    """A room's last messages (before a message, for more), the oldest first; none of the
    hidden, nor of those the reader blocked."""
    with db.session() as s:
        q = select(ChatMessage).where(ChatMessage.room == room, ChatMessage.hidden.is_(False))
        if before:
            q = q.where(ChatMessage.id < before)
        if user_id is not None:
            blocked = select(ChatBlock.speaker).where(ChatBlock.user_id == user_id)
            q = q.where(ChatMessage.speaker.not_in(blocked))
        rows = s.scalars(q.order_by(ChatMessage.id.desc()).limit(max(1, min(limit, 200)))).all()
        return [as_dict(m) for m in reversed(rows)]


def read(db: Database, room: str, speaker: str, upto: int) -> None:
    """A talk's member has read it so far."""
    with db.session() as s:
        s.execute(
            update(ChatMember)
            .where(
                ChatMember.room == room, ChatMember.speaker == speaker, ChatMember.last_read < upto
            )
            .values(last_read=upto)
        )
        s.commit()


def talks(db: Database, speakers: list[str]) -> list[dict[str, Any]]:
    """The talks between two of these speakers, the latest first: the other's name, the last
    message, how many are unread."""
    if not speakers:
        return []
    out = []
    with db.session() as s:
        mine = s.scalars(
            select(ChatMember)
            .where(ChatMember.speaker.in_(speakers))
            .order_by(ChatMember.last_at.desc())
            .limit(100)
        ).all()
        for me in mine:
            other = s.scalars(
                select(ChatMember).where(
                    ChatMember.room == me.room, ChatMember.speaker != me.speaker
                )
            ).first()
            last = s.scalars(
                select(ChatMessage)
                .where(ChatMessage.room == me.room, ChatMessage.hidden.is_(False))
                .order_by(ChatMessage.id.desc())
                .limit(1)
            ).first()
            unread = s.scalar(
                select(func.count())
                .select_from(ChatMessage)
                .where(
                    ChatMessage.room == me.room,
                    ChatMessage.id > me.last_read,
                    ChatMessage.speaker != me.speaker,
                    ChatMessage.hidden.is_(False),
                )
            )
            out.append(
                {
                    "room": me.room,
                    "me": me.speaker,
                    "with": other.speaker if other else "",
                    "name": other.name if other else "",
                    "last": as_dict(last) if last else None,
                    "unread": int(unread or 0),
                }
            )
    return out


def block(db: Database, user_id: int, speaker: str, on: bool = True) -> None:
    with db.session() as s:
        row = s.get(ChatBlock, (user_id, speaker))
        if on and row is None:
            s.add(ChatBlock(user_id=user_id, speaker=speaker))
        elif not on and row is not None:
            s.delete(row)
        s.commit()


def blocked(db: Database, user_id: int) -> set[str]:
    with db.session() as s:
        return set(s.scalars(select(ChatBlock.speaker).where(ChatBlock.user_id == user_id)))


def report(db: Database, message_id: int, user_id: int, reason: str = "") -> bool:
    """A message reported to the moderators (once by each member); False: no such message."""
    with db.session() as s:
        if s.get(ChatMessage, message_id) is None:
            return False
        seen = s.scalars(
            select(ChatReport).where(
                ChatReport.message_id == message_id, ChatReport.user_id == user_id
            )
        ).first()
        if seen is None:
            s.add(ChatReport(message_id=message_id, user_id=user_id, reason=(reason or "")[:200]))
            s.commit()
        return True


def reports(db: Database, resolved: bool = False) -> list[dict[str, Any]]:
    """The reports to judge (or judged), each with its message and how many reported it."""
    with db.session() as s:
        rows = s.execute(
            select(ChatReport, ChatMessage)
            .join(ChatMessage, ChatMessage.id == ChatReport.message_id)
            .where(ChatReport.resolved.is_(resolved))
            .order_by(ChatReport.created_at.desc())
            .limit(200)
        ).all()
        by: dict[int, dict[str, Any]] = {}
        for r, m in rows:
            x = by.setdefault(
                m.id, {"message": as_dict(m) | {"hidden": m.hidden}, "reasons": [], "count": 0}
            )
            x["count"] += 1
            if r.reason:
                x["reasons"].append(r.reason)
        return list(by.values())


def judge(db: Database, message_id: int, hide: bool) -> None:
    """A moderator hides a reported message, or keeps it; its reports are closed."""
    with db.session() as s:
        m = s.get(ChatMessage, message_id)
        if m is not None:
            m.hidden = hide
        s.execute(
            update(ChatReport).where(ChatReport.message_id == message_id).values(resolved=True)
        )
        s.commit()


def waiting(db: Database) -> int:
    """The reported messages waiting for a moderator."""
    with db.session() as s:
        return int(
            s.scalar(
                select(func.count(func.distinct(ChatReport.message_id))).where(
                    ChatReport.resolved.is_(False)
                )
            )
            or 0
        )
