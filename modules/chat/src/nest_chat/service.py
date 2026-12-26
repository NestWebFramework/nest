"""The chat's work, for its own pages and for any application's routes: say something in a room,
read a room, a speaker's talks between two, read marks, blocks, reports and their judging, and
the moderators' timed mutes (a muted account says nothing until its time is out, whatever the
route it writes through: the module's or an application's own).

A room keeps its messages ``keep_days``; a talk between two (a room with members) keeps them.
Each message carries the name its speaker had then; the account behind it (``user_id``) is
only for blocks and moderation, never shown.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from nest_auth import ONE, move_rows
from nest_db import Database
from sqlalchemy import delete, func, or_, select, update

from nest_chat.models import (
    ChatBlock,
    ChatMember,
    ChatMessage,
    ChatMute,
    ChatMuteIn,
    ChatReport,
    utcnow,
)


class ChatError(ValueError):
    """Said to the speaker: empty, too long, too many at once. ``code`` names it for an
    application's own words; ``key`` and ``params`` are the module's (its locales)."""

    KEYS = {
        "empty": "Write something first.",
        "too_long": "At most {n} characters.",
        "too_many": "Too many messages; wait a moment.",
        "muted": "A moderator has kept you from writing in the chat until {until}.",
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
    timezone: str = "UTC"  # where a mute's end is told in (its local time)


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
    if user_id is not None and (until := muted_until(db, user_id)) is not None:
        raise ChatError("muted", **told(until, limits.timezone))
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


def tidy(db: Database, prefix: str, keep_days: int) -> int:
    """What is older than ``keep_days`` in every room whose key begins with ``prefix`` goes, also
    where nobody writes any more. For rooms alone: talks between two are kept. How many went."""
    cutoff = utcnow() - timedelta(days=keep_days)
    with db.session() as s, s.begin():
        return s.execute(
            delete(ChatMessage).where(
                ChatMessage.room.startswith(prefix, autoescape=True), ChatMessage.created_at < cutoff
            )
        ).rowcount


def waiting_about(db: Database, user_id: int) -> list[datetime]:
    """reports.waiting: when each report of a member's messages was made, of those no moderator has judged."""
    with db.session() as s:
        ask = select(ChatReport.created_at).join(ChatMessage, ChatMessage.id == ChatReport.message_id)
        return list(s.scalars(ask.where(ChatMessage.user_id == user_id, ChatReport.resolved.is_(False))))


def erase(db: Database, user_id: int, prefix: str) -> dict[str, list[int]]:
    """All an account wrote in the rooms whose key begins with ``prefix`` deleted, and the reports it sent
    (one not judged yet stays, without who sent it): the messages' numbers, by room (for the pages that show them)."""
    # (by its speaker too: ``forget`` may have been first, and taken its number off them)
    mine = (or_(ChatMessage.user_id == user_id, ChatMessage.speaker == f"u{user_id}"), ChatMessage.room.startswith(prefix, autoescape=True))
    out: dict[str, list[int]] = {}
    with db.session() as s, s.begin():
        for number, room in s.execute(select(ChatMessage.id, ChatMessage.room).where(*mine)):
            out.setdefault(room, []).append(number)
        s.execute(delete(ChatMessage).where(*mine))
        _no_reports(s, user_id)
    return out


def _no_reports(s: Any, user_id: int) -> None:
    s.execute(delete(ChatReport).where(ChatReport.user_id == user_id, ChatReport.resolved.is_(True)))
    s.execute(update(ChatReport).where(ChatReport.user_id == user_id).values(user_id=0))


def forget(db: Database, user_id: int) -> None:
    """account.forget: whom it blocked and who blocked it, its mutes, the reports it sent (one not judged yet stays, without
    who sent it) go. What it said stays under the name it had, unless the application deletes it (``erase``), with no
    account behind it; the mutes it gave hold, given by nobody."""
    with db.session() as s, s.begin():
        s.execute(delete(ChatBlock).where(or_(ChatBlock.user_id == user_id, ChatBlock.speaker == f"u{user_id}")))
        _no_reports(s, user_id)
        s.execute(update(ChatMessage).where(ChatMessage.user_id == user_id).values(user_id=None))
        for table in (ChatMute, ChatMuteIn):
            s.execute(delete(table).where(table.user_id == user_id))
            s.execute(update(table).where(table.by_user_id == user_id).values(by_user_id=None))


def no_longer_kept(db: Database, now: datetime | None = None) -> int:
    """The mutes that ended, with their reasons, and the judged reports whose sender is gone. How many went."""
    now = now or utcnow()
    with db.session() as s, s.begin():
        n = sum(s.execute(delete(table).where(table.until <= now)).rowcount for table in (ChatMute, ChatMuteIn))
        return n + s.execute(delete(ChatReport).where(ChatReport.user_id == 0, ChatReport.resolved.is_(True))).rowcount


def export(db: Database, user_id: int) -> dict[str, Any]:
    """account.export: what it said, whom it blocked, the reports it sent, what keeps it from writing."""

    def at(when: datetime | None) -> str | None:
        return when.isoformat(timespec="seconds") + "Z" if when else None

    with db.session() as s:
        said = s.scalars(select(ChatMessage).where(ChatMessage.user_id == user_id).order_by(ChatMessage.id))
        reported = select(ChatReport, ChatMessage.room).join(ChatMessage, ChatMessage.id == ChatReport.message_id)
        mutes = [m for table in (ChatMute, ChatMuteIn) for m in s.scalars(select(table).where(table.user_id == user_id))]
        return {
            "messages": [{"room": m.room, "at": at(m.created_at), "name": m.name, "text": m.body, "hidden": m.hidden} for m in said],
            "blocked": list(s.scalars(select(ChatBlock.speaker).where(ChatBlock.user_id == user_id).order_by(ChatBlock.speaker))),
            "reports_sent": [
                {"room": room, "message": r.message_id, "reason": r.reason, "at": at(r.created_at), "judged": r.resolved}
                for r, room in s.execute(reported.where(ChatReport.user_id == user_id).order_by(ChatReport.id))
            ],
            "kept_from_writing": [{"until": at(m.until), "reason": m.reason, "where": getattr(m, "scope", "")} for m in mutes],
        }


def join(s: Any, old: int, new: int, name: str) -> list[tuple[int, str]]:
    """account.join, in its session: what an account said, whom it blocked and who blocked it, its reports and its
    mutes (of two, the one that ends later) made another's; what it said under the site's own name for it
    (``u<number>``) is now said by the other, by ``name``. Its talks too: one both had with the same member
    becomes one, a talk between the two themselves goes. The blocks as they now are: (whose, speaker)."""
    was, now = f"u{old}", f"u{new}"
    s.execute(update(ChatMessage).where(ChatMessage.speaker == was, ChatMessage.user_id == old).values(speaker=now, name=name[:120]))
    s.execute(update(ChatMessage).where(ChatMessage.user_id == old).values(user_id=new))
    for room in list(s.scalars(select(ChatMember.room).where(ChatMember.speaker == was, ChatMember.room.like("site.talk.%")))):
        _join_talk(s, room, was, now, name)
    s.execute(delete(ChatBlock).where(ChatBlock.user_id.in_([old, new]), ChatBlock.speaker.in_([was, now])))
    move_rows(s, ChatBlock.user_id, old, new, ChatBlock.speaker)
    move_rows(s, ChatBlock.speaker, was, now, ChatBlock.user_id)
    move_rows(s, ChatReport.user_id, old, new, ChatReport.message_id)
    move_rows(s, ChatMute.user_id, old, new, ONE, later=ChatMute.until)
    move_rows(s, ChatMuteIn.user_id, old, new, ChatMuteIn.scope, later=ChatMuteIn.until)
    for table in (ChatMute, ChatMuteIn):
        s.execute(update(table).where(table.by_user_id == old).values(by_user_id=new))
    blocks = select(ChatBlock.user_id, ChatBlock.speaker).where((ChatBlock.user_id == new) | (ChatBlock.speaker == now))
    return [(user_id, speaker) for user_id, speaker in s.execute(blocks)]


def _join_talk(s: Any, room: str, was: str, now: str, name: str) -> None:
    """A talk of the site's own (site.talk.u<a>.u<b>) under its new name, with the one already there."""
    two = [now if x == was else x for x in room.split(".")[2:]]
    if len(set(two)) == 2:
        # (a room is asked for by either order of its two: the one there is, else as it was)
        there = [f"site.talk.{a}.{b}" for a, b in (two, two[::-1])]
        to = s.scalar(select(ChatMember.room).where(ChatMember.room.in_(there)).limit(1)) or there[0]
        s.execute(update(ChatMessage).where(ChatMessage.room == room).values(room=to))
        for m in list(s.scalars(select(ChatMember).where(ChatMember.room == room))):
            who = now if m.speaker == was else m.speaker
            have = s.get(ChatMember, (to, who))
            if have is None:
                s.add(ChatMember(room=to, speaker=who, name=name[:120] if who == now else m.name, last_read=m.last_read, last_at=m.last_at))
            else:  # nothing is taken for read that was not
                have.last_read, have.last_at = min(have.last_read, m.last_read), max(have.last_at, m.last_at)
        s.flush()
    else:
        s.execute(delete(ChatReport).where(ChatReport.message_id.in_(select(ChatMessage.id).where(ChatMessage.room == room))))
        s.execute(delete(ChatMessage).where(ChatMessage.room == room))
    s.execute(delete(ChatMember).where(ChatMember.room == room))


def message(db: Database, room: str, message_id: int) -> ChatMessage | None:
    """A message of this room, unless a moderator hid it."""
    with db.session() as s:
        return s.scalar(
            select(ChatMessage).where(
                ChatMessage.id == message_id,
                ChatMessage.room == room,
                ChatMessage.hidden.is_(False),
            )
        )


def unread(
    db: Database,
    after: dict[str, int],
    *,
    user_id: int,
    most: int = 100,
) -> dict[str, int]:
    """How many messages each room has after the last one read ({room: its number}), counted up to
    ``most``: not the reader's own, nor the hidden, nor those of whom they blocked."""
    refused = select(ChatBlock.speaker).where(ChatBlock.user_id == user_id)
    out = {}
    with db.session() as s:
        for room, last in after.items():
            q = select(ChatMessage.id).where(
                ChatMessage.room == room,
                ChatMessage.id > last,
                ChatMessage.hidden.is_(False),
                ChatMessage.user_id.is_distinct_from(user_id),
                ChatMessage.speaker.not_in(refused),
            )
            out[room] = int(s.scalar(select(func.count()).select_from(q.limit(most).subquery())) or 0)
    return out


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


def talks(
    db: Database, speakers: list[str], *, user_id: int | None = None
) -> list[dict[str, Any]]:
    """The talks between two of these speakers, the latest first: the other's name, the last
    message, how many are unread. For a reader (``user_id``), nothing said by whom they
    blocked: the talk stays in the list, marked ``blocked`` (so they may take it back), with no
    word of theirs and nothing unread."""
    if not speakers:
        return []
    out = []
    refused = blocked(db, user_id) if user_id is not None else set()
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
                .where(
                    ChatMessage.room == me.room,
                    ChatMessage.hidden.is_(False),
                    ChatMessage.speaker.not_in(refused),
                )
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
                    ChatMessage.speaker.not_in(refused),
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
                    "blocked": other is not None and other.speaker in refused,
                }
            )
    return out


def block(db: Database, user_id: int, speaker: str, on: bool = True) -> None:
    """A member hears a speaker no more (``on=False``: hears them again)."""
    with db.session() as s:
        row = s.get(ChatBlock, (user_id, speaker))
        if on and row is None:
            s.add(ChatBlock(user_id=user_id, speaker=speaker))
        elif not on and row is not None:
            s.delete(row)
        s.commit()


def blocked(db: Database, user_id: int) -> set[str]:
    """The speakers a member blocked."""
    with db.session() as s:
        return set(s.scalars(select(ChatBlock.speaker).where(ChatBlock.user_id == user_id)))


def blocked_by(db: Database, speaker: str, among: list[int]) -> list[int]:
    """Who, among these accounts, blocked this speaker (one query): a new message is neither
    sent live to them nor told on their devices. The speaker is not told of it."""
    if not among:
        return []
    with db.session() as s:
        return list(
            s.scalars(
                select(ChatBlock.user_id).where(
                    ChatBlock.speaker == speaker, ChatBlock.user_id.in_(among)
                )
            )
        )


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
    """The reports to judge (or judged), each with its message, how many reported it and since when."""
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
                m.id,
                {
                    "message": as_dict(m) | {"hidden": m.hidden},
                    "user_id": m.user_id,  # for a mute: the moderators' page alone
                    "reasons": [],
                    "count": 0,
                    "first": r.created_at,
                },
            )
            x["count"] += 1
            x["first"] = min(x["first"], r.created_at)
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


def waiting(db: Database, may: Callable[[str], bool] | None = None) -> int:
    """The reported messages waiting for a moderator (``may``: of the rooms it says yes to)."""
    with db.session() as s:
        if may is not None:
            rooms = s.execute(
                select(ChatMessage.room, func.count(func.distinct(ChatMessage.id)))
                .join(ChatReport, ChatReport.message_id == ChatMessage.id)
                .where(ChatReport.resolved.is_(False))
                .group_by(ChatMessage.room)
            )
            return sum(n for room, n in rooms if may(room))
        return int(
            s.scalar(
                select(func.count(func.distinct(ChatReport.message_id))).where(
                    ChatReport.resolved.is_(False)
                )
            )
            or 0
        )


# --- timed mutes ---------------------------------------------------------------------------


def zone(name: str) -> ZoneInfo:
    """The time zone a mute's end is told in; UTC when the name is not known."""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def told(until: datetime, timezone: str = "UTC") -> dict[str, str]:
    """A mute's end as said to its member: ``until`` in the site's time ("12.12.2026 18:00"),
    ``until_iso`` in UTC (for a page that shows it in the reader's own)."""
    local = until.replace(tzinfo=ZoneInfo("UTC")).astimezone(zone(timezone))
    return {
        "until": local.strftime("%d.%m.%Y %H:%M"),
        "until_iso": until.isoformat(timespec="seconds") + "Z",
    }


def hour_choices(text: Any) -> list[int]:
    """The mutes a moderator may choose, in hours ("1,24,168"): positive whole numbers, in order."""
    out = []
    for part in str(text or "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit() and int(part) > 0 and int(part) not in out:
            out.append(int(part))
    return sorted(out)


def _mute_key(user_id: int, scope: str) -> tuple[Any, Any]:
    return (ChatMuteIn, (scope, user_id)) if scope else (ChatMute, user_id)


def mute(
    db: Database,
    user_id: int,
    hours: int,
    by: int | None = None,
    reason: str = "",
    *,
    scope: str = "",
    now: datetime | None = None,
) -> datetime:
    """Keep an account from writing for ``hours`` (replacing a mute it had): everywhere, or in one
    part of the site (``scope``, up to the application: whoever writes there asks ``muted_until``
    with it). Its end."""
    until = (now or utcnow()) + timedelta(hours=hours)
    with db.session() as s:
        row = s.get(*_mute_key(user_id, scope))
        if row is None:
            row = ChatMuteIn(user_id=user_id, scope=scope) if scope else ChatMute(user_id=user_id)
            s.add(row)
        row.until, row.by_user_id = until, by
        row.reason, row.created_at = (reason or "")[:200], now or utcnow()
        s.commit()
    return until


def unmute(db: Database, user_id: int, scope: str = "") -> None:
    with db.session() as s:
        row = s.get(*_mute_key(user_id, scope))
        if row is not None:
            s.delete(row)
            s.commit()


def muted_until(db: Database, user_id: int, *, scope: str = "", now: datetime | None = None) -> datetime | None:
    """When the account may write again, if a mute holds it now (everywhere; with ``scope``, in that
    part of the site); else None (an ended mute is removed as it is found)."""
    now = now or utcnow()
    with db.session() as s:
        row = s.get(*_mute_key(user_id, scope))
        if row is None:
            return None
        if row.until <= now:
            s.delete(row)
            s.commit()
            return None
        return row.until


def muted_by(db: Database, user_id: int, scope: str = "") -> int | None:
    """Who gave the mute that holds the account now (in that part of the site); None without one."""
    with db.session() as s:
        row = s.get(*_mute_key(user_id, scope))
        return row.by_user_id if row is not None and row.until > utcnow() else None


def mutes(db: Database, *, scopes: Collection[str] | None = (), now: datetime | None = None) -> list[dict[str, Any]]:
    """The mutes holding now, the soonest to end first: the account, the name it last spoke
    under, until when, who muted it and why; those for everywhere (``scope``: ""), or those of these
    parts of the site alone (``scopes``; None: all there are)."""
    now = now or utcnow()
    with db.session() as s:
        rows: list[Any] = []
        if scopes is None or not scopes:
            rows += s.scalars(select(ChatMute).where(ChatMute.until > now).order_by(ChatMute.until).limit(200))
        if scopes is None or scopes:
            q = select(ChatMuteIn).where(ChatMuteIn.until > now).order_by(ChatMuteIn.until).limit(200)
            rows += s.scalars(q if scopes is None else q.where(ChatMuteIn.scope.in_(list(scopes))))
        out = []
        for r in sorted(rows, key=lambda r: r.until):
            name = s.scalar(
                select(ChatMessage.name)
                .where(ChatMessage.user_id == r.user_id)
                .order_by(ChatMessage.id.desc())
                .limit(1)
            )
            out.append(
                {
                    "user_id": r.user_id,
                    "name": name or f"#{r.user_id}",
                    "until": r.until,
                    "by": r.by_user_id,
                    "reason": r.reason,
                    "scope": getattr(r, "scope", ""),
                }
            )
        return out


def reported(db: Database, message_id: int) -> ChatMessage | None:
    """The message, if somebody reported it: the moderators judge what was shown to them, not any message
    (of a talk between two, say) by its number."""
    with db.session() as s:
        return s.scalar(select(ChatMessage).where(
            ChatMessage.id == message_id, ChatMessage.id.in_(select(ChatReport.message_id))))


def room_of(db: Database, message_id: int) -> str | None:
    with db.session() as s:
        return s.scalar(select(ChatMessage.room).where(ChatMessage.id == message_id))


def said_at(db: Database, message_id: int) -> datetime | None:
    with db.session() as s:
        return s.scalar(select(ChatMessage.created_at).where(ChatMessage.id == message_id))


def around(db: Database, m: ChatMessage, each: int = 1) -> tuple[list[ChatMessage], list[ChatMessage]]:
    """The messages before and after one in its room, so many on each side: for whoever judges it (the hidden too)."""
    with db.session() as s:
        here = select(ChatMessage).where(ChatMessage.room == m.room)
        before = s.scalars(here.where(ChatMessage.id < m.id).order_by(ChatMessage.id.desc()).limit(each)).all()
        after = s.scalars(here.where(ChatMessage.id > m.id).order_by(ChatMessage.id).limit(each)).all()
        return list(reversed(before)), list(after)


def author(db: Database, message_id: int) -> int | None:
    """The account behind a message (None: no such message, or none behind it)."""
    with db.session() as s:
        m = s.get(ChatMessage, message_id)
        return m.user_id if m is not None else None
