"""What the messages module does with its records, apart from HTTP."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update

from nest_messages.models import Block, Conversation, Message, Participant, Report, utcnow

MAX_BODY = 10000


class MessageError(ValueError):
    def __init__(self, message: str, **params: object):
        self.message, self.params = message, params
        super().__init__(message.format(**params) if params else message)


@dataclass
class InboxRow:
    conversation: Conversation
    last: Message | None
    unread: bool
    others: list[int]
    names: dict[int, str] | None = None  # the others' names as they were when they joined


def _body(body: str) -> str:
    body = (body or "").strip()
    if not body:
        raise MessageError("Write something first.")
    if len(body) > MAX_BODY:
        raise MessageError("A message has at most {n} characters.", n=MAX_BODY)
    return body


def _arrival(now: datetime, delay: float) -> datetime | None:
    return now + timedelta(seconds=float(delay)) if delay and delay > 0 else None


def seen_by(viewer_id: int) -> Any:
    """The messages a member may see: theirs, and the others' once arrived."""
    return or_(Message.arrives_at.is_(None), Message.arrives_at <= utcnow(), Message.sender_id == viewer_id)


def start(
    db: Any,
    sender_id: int,
    recipients: list[int],
    subject: str,
    body: str,
    names: dict[int, str] | None = None,
    delay: float = 0,
) -> tuple[Conversation, Message]:
    """A new conversation; ``names``: each one's name as the application shows it now, kept
    with the conversation (who wrote, who was in it, as they were then)."""
    others = sorted(set(recipients) - {sender_id})
    if not others:
        raise MessageError("Write to someone other than yourself.")
    body = _body(body)
    names = names or {}
    now = utcnow()
    arrives = _arrival(now, delay)
    with db.session() as s, s.begin():
        refused = s.scalar(select(Block).where(Block.user_id.in_(others), Block.blocked_id == sender_id))
        if refused is not None:
            raise MessageError("{name} does not take your messages.", name=names.get(refused.user_id) or "?")
        c = Conversation(subject=(subject or "").strip()[:200], created_at=now, last_message_at=arrives or now)
        s.add(c)
        s.flush()
        s.add(Participant(conversation_id=c.id, user_id=sender_id, last_read_at=now,
                          name=(names.get(sender_id) or "")[:120]))
        for uid in others:
            s.add(Participant(conversation_id=c.id, user_id=uid, last_read_at=None,
                              name=(names.get(uid) or "")[:120]))
        m = Message(conversation_id=c.id, sender_id=sender_id, body=body, created_at=now,
                    sender_name=(names.get(sender_id) or "")[:120], arrives_at=arrives)
        s.add(m)
        s.flush()
        return c, m


def reply(db: Any, conversation_id: int, sender_id: int, body: str, sender_name: str = "", delay: float = 0) -> Message:
    body = _body(body)
    now = utcnow()
    arrives = _arrival(now, delay)
    with db.session() as s, s.begin():
        me = s.get(Participant, (conversation_id, sender_id))
        if me is None:
            raise MessageError("This conversation does not exist.")
        m = Message(conversation_id=conversation_id, sender_id=sender_id, body=body, created_at=now,
                    sender_name=(sender_name or me.name or "")[:120], arrives_at=arrives)
        s.add(m)
        s.get(Conversation, conversation_id).last_message_at = arrives or now
        s.execute(
            update(Participant)
            .where(Participant.conversation_id == conversation_id)
            .values(archived=False)
        )
        me.last_read_at = now
        s.flush()
        return m


def names(db: Any, conversation_id: int) -> dict[int, str]:
    """Each participant's name as it was when they joined (empty where none was kept)."""
    with db.session() as s:
        return dict(
            s.execute(
                select(Participant.user_id, Participant.name).where(
                    Participant.conversation_id == conversation_id
                )
            ).all()
        )


def participants(db: Any, conversation_id: int) -> list[int]:
    with db.session() as s:
        return list(
            s.scalars(
                select(Participant.user_id).where(Participant.conversation_id == conversation_id)
            )
        )


def conversation(db: Any, conversation_id: int, user_id: int) -> Conversation | None:
    """The conversation, only for someone who takes part in it."""
    with db.session() as s:
        if s.get(Participant, (conversation_id, user_id)) is None:
            return None
        return s.get(Conversation, conversation_id)


def messages(db: Any, conversation_id: int, limit: int = 200, viewer_id: int | None = None) -> list[Message]:
    """The latest messages, oldest first; for a viewer, without those of whom they blocked."""
    with db.session() as s:
        q = select(Message).where(Message.conversation_id == conversation_id)
        if viewer_id is not None:
            q = q.where(Message.sender_id.not_in(select(Block.blocked_id).where(Block.user_id == viewer_id)), seen_by(viewer_id))
        rows = list(s.scalars(q.order_by(Message.created_at.desc(), Message.id.desc()).limit(limit)))
        return rows[::-1]


def mark_read(db: Any, conversation_id: int, user_id: int) -> None:
    with db.session() as s, s.begin():
        p = s.get(Participant, (conversation_id, user_id))
        if p is not None:
            p.last_read_at = utcnow()


def archive(db: Any, conversation_id: int, user_id: int) -> None:
    with db.session() as s, s.begin():
        p = s.get(Participant, (conversation_id, user_id))
        if p is not None:
            p.archived = True


def inbox(db: Any, user_id: int, *, archived: bool = False, sent: bool = False) -> list[InboxRow]:
    """The member's conversations: received (not archived), archived, or ``sent``: those they
    wrote in, by their own last message (shown as the row's last)."""
    with db.session() as s:
        q = select(Conversation, Participant).join(Participant, Participant.conversation_id == Conversation.id)
        q = q.where(Participant.user_id == user_id)
        if sent:
            mine_last = (
                select(Message.conversation_id, func.max(Message.created_at).label("at"))
                .where(Message.sender_id == user_id)
                .group_by(Message.conversation_id)
                .subquery()
            )
            q = q.join(mine_last, mine_last.c.conversation_id == Conversation.id).order_by(mine_last.c.at.desc())
        else:
            q = q.where(Participant.archived.is_(archived)).order_by(Conversation.last_message_at.desc())
        mine = list(s.execute(q).all())
        rows = []
        for c, p in mine:
            last_q = select(Message).where(Message.conversation_id == c.id, seen_by(user_id))
            if sent:
                last_q = last_q.where(Message.sender_id == user_id)
            last = s.scalar(last_q.order_by(Message.created_at.desc(), Message.id.desc()).limit(1))
            if last is None and not sent:
                continue  # nothing of it has reached them yet (the courier on the road)
            kept = dict(
                s.execute(
                    select(Participant.user_id, Participant.name).where(
                        Participant.conversation_id == c.id, Participant.user_id != user_id
                    )
                ).all()
            )
            others = list(kept)
            unread = (
                last is not None
                and last.sender_id != user_id
                and (p.last_read_at is None or (last.arrives_at or last.created_at) > p.last_read_at)
            )
            rows.append(InboxRow(c, last, False if sent else unread, others, kept))
        return rows


def unread_count(db: Any, user_id: int) -> int:
    with db.session() as s:
        return (
            s.scalar(
                select(func.count())
                .select_from(Participant)
                .join(Conversation, Conversation.id == Participant.conversation_id)
                .where(
                    Participant.user_id == user_id,
                    Participant.archived.is_(False),
                    Conversation.last_message_at
                    > func.coalesce(Participant.last_read_at, datetime(1970, 1, 1)),
                    Conversation.last_message_at <= utcnow(),  # arrived (a letter on the road: not yet)
                )
            )
            or 0
        )


def sent_recently(db: Any, user_id: int, minutes: int = 60) -> int:
    with db.session() as s:
        return (
            s.scalar(
                select(func.count())
                .select_from(Message)
                .where(
                    Message.sender_id == user_id,
                    Message.created_at > utcnow() - timedelta(minutes=minutes),
                )
            )
            or 0
        )


# -- blocks and reports --------------------------------------------------------------------


def block(db: Any, user_id: int, other_id: int, on: bool = True, name: str = "") -> None:
    """Take no more messages from another member (or take them again)."""
    if user_id == other_id:
        return
    with db.session() as s, s.begin():
        row = s.get(Block, (user_id, other_id))
        if on and row is None:
            s.add(Block(user_id=user_id, blocked_id=other_id, name=(name or "")[:120], created_at=utcnow()))
        elif not on and row is not None:
            s.delete(row)


def kept_name(db: Any, user_id: int, other_id: int) -> str:
    """Another member's name as kept in the latest conversation both are in ("" if none)."""
    with db.session() as s:
        mine = select(Participant.conversation_id).where(Participant.user_id == user_id)
        return s.scalar(
            select(Participant.name)
            .join(Conversation, Conversation.id == Participant.conversation_id)
            .where(Participant.user_id == other_id, Participant.conversation_id.in_(mine), Participant.name != "")
            .order_by(Conversation.last_message_at.desc())
            .limit(1)
        ) or ""


def blocked(db: Any, user_id: int) -> list[Block]:
    with db.session() as s:
        return list(s.scalars(select(Block).where(Block.user_id == user_id).order_by(Block.created_at.desc())))


def report(db: Any, message_id: int, reporter_id: int, reason: str = "") -> bool:
    """A participant shows a message to the moderators (once per message and reporter)."""
    with db.session() as s, s.begin():
        m = s.get(Message, message_id)
        if m is None or m.sender_id == reporter_id or s.get(Participant, (m.conversation_id, reporter_id)) is None:
            return False
        if s.scalar(select(Report).where(Report.message_id == message_id, Report.reporter_id == reporter_id)):
            return True
        s.add(Report(message_id=message_id, reporter_id=reporter_id, reason=(reason or "").strip()[:300],
                     created_at=utcnow()))
        return True


def reports(db: Any, *, resolved: bool = False) -> list[dict[str, Any]]:
    """Reported messages, each with its reports' count and reasons (the moderators' page)."""
    with db.session() as s:
        rows = list(
            s.execute(
                select(Report, Message)
                .join(Message, Message.id == Report.message_id)
                .where(Report.resolved.is_(resolved))
                .order_by(Report.created_at.desc())
            ).all()
        )
    out: dict[int, dict[str, Any]] = {}
    for r, m in rows:
        row = out.setdefault(m.id, {"message": m, "count": 0, "reasons": []})
        row["count"] += 1
        if r.reason:
            row["reasons"].append(r.reason)
    return list(out.values())


def judge(db: Any, message_id: int, *, hide: bool) -> None:
    with db.session() as s, s.begin():
        m = s.get(Message, message_id)
        if m is None:
            return
        m.hidden = hide
        s.execute(update(Report).where(Report.message_id == message_id).values(resolved=True))


def waiting(db: Any) -> int:
    with db.session() as s:
        return int(s.scalar(select(func.count(func.distinct(Report.message_id))).where(Report.resolved.is_(False))) or 0)
