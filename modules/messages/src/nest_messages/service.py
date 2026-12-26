"""What the messages module does with its records, apart from HTTP."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update

from nest_messages.models import (
    Block,
    Conversation,
    Delivery,
    Dispatch,
    DispatchReport,
    Group,
    GroupInvite,
    GroupMember,
    Message,
    Participant,
    Report,
    utcnow,
)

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
        # one who takes no more of the sender's words is left out; the others still get it
        refused = set(s.scalars(select(Block.user_id).where(Block.user_id.in_(others), Block.blocked_id == sender_id)))
        if refused and refused >= set(others):
            raise MessageError("{name} does not take your messages.", name=names.get(min(refused)) or "?")
        others = [uid for uid in others if uid not in refused]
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
        s.execute(  # a new word brings it back to everyone: out of the archive, back from deleted
            update(Participant)
            .where(Participant.conversation_id == conversation_id)
            .values(archived=False, deleted=False)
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
    wrote in, by their own last message (shown as the row's last). Three queries, however many."""
    with db.session() as s:
        q = select(Conversation, Participant).join(Participant, Participant.conversation_id == Conversation.id)
        q = q.where(Participant.user_id == user_id, Participant.deleted.is_(False))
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
        ids = [c.id for c, _ in mine]
        if not ids:
            return []
        # each one's last message the member may see (theirs only, for "sent"): the latest by id
        last_ids = select(func.max(Message.id)).where(Message.conversation_id.in_(ids), seen_by(user_id))
        if sent:
            last_ids = last_ids.where(Message.sender_id == user_id)
        last_ids = last_ids.group_by(Message.conversation_id)
        lasts = {m.conversation_id: m for m in s.scalars(select(Message).where(Message.id.in_(last_ids)))}
        kept: dict[int, dict[int, str]] = {}
        for cid, uid, name in s.execute(
            select(Participant.conversation_id, Participant.user_id, Participant.name).where(
                Participant.conversation_id.in_(ids), Participant.user_id != user_id
            )
        ).all():
            kept.setdefault(cid, {})[uid] = name
        rows = []
        for c, p in mine:
            last = lasts.get(c.id)
            if last is None and not sent:
                continue  # nothing of it has reached them yet (the courier on the road)
            names = kept.get(c.id, {})
            unread = (
                last is not None
                and last.sender_id != user_id
                and (p.last_read_at is None or (last.arrives_at or last.created_at) > p.last_read_at)
            )
            rows.append(InboxRow(c, last, False if sent else unread, list(names), names))
        return rows


def unread_count(db: Any, user_id: int) -> int:
    """Conversations with something new, and dispatches arrived and not read yet."""
    return _unread_talk(db, user_id) + sum(unread_dispatches(db, user_id).values())


def unread_talk(db: Any, user_id: int) -> int:
    """The conversations with something new, of those in the member's inbox (its tab's number)."""
    return _unread_talk(db, user_id)


def _unread_talk(db: Any, user_id: int) -> int:
    with db.session() as s:
        return (
            s.scalar(
                select(func.count())
                .select_from(Participant)
                .join(Conversation, Conversation.id == Participant.conversation_id)
                .where(
                    Participant.user_id == user_id,
                    Participant.archived.is_(False),
                    Participant.deleted.is_(False),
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


def blocked_by(db: Any, sender_id: int, among: list[int]) -> list[int]:
    """Who, among these, takes no more of the sender's words (one query)."""
    if not among:
        return []
    with db.session() as s:
        return list(s.scalars(select(Block.user_id).where(Block.blocked_id == sender_id, Block.user_id.in_(among))))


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


def waiting_about(db: Any, user_id: int) -> list[datetime]:
    """reports.waiting: when each report of a member's messages was made, of those no moderator has judged."""
    with db.session() as s:
        ask = select(Report.created_at).join(Message, Message.id == Report.message_id)
        return list(s.scalars(ask.where(Message.sender_id == user_id, Report.resolved.is_(False))))


def reported(db: Any, message_id: int) -> Message | None:
    """The message, if somebody reported it."""
    with db.session() as s:
        return s.scalar(select(Message).where(Message.id == message_id, Message.id.in_(select(Report.message_id))))


def judge(db: Any, message_id: int, *, hide: bool) -> bool:
    """A reported message hidden, or kept. Only a reported one (else False, nothing done): the
    moderators judge what was shown to them, not any letter by its number."""
    with db.session() as s, s.begin():
        m = s.get(Message, message_id)
        if m is None or s.scalar(select(Report.id).where(Report.message_id == message_id).limit(1)) is None:
            return False
        m.hidden = hide
        s.execute(update(Report).where(Report.message_id == message_id).values(resolved=True))
        return True


def waiting(db: Any) -> int:
    with db.session() as s:
        talk = s.scalar(select(func.count(func.distinct(Report.message_id))).where(Report.resolved.is_(False))) or 0
        sealed = s.scalar(select(func.count(func.distinct(DispatchReport.dispatch_id))).where(DispatchReport.resolved.is_(False))) or 0
        return int(talk) + int(sealed)


# -- dispatches: one letter to many, one way -----------------------------------------------

MAX_DISPATCH_BODY = 20000


@dataclass
class DispatchRow:
    dispatch: Dispatch
    delivery: Delivery | None  # the reader's copy (none: the sender's own view)
    unread: bool


def dispatch(
    db: Any,
    kind: str,
    sender_id: int,
    recipients: dict[int, float] | list[int],
    subject: str,
    body: str,
    *,
    seal: str = "",
    mark: str = "",
    audience: str = "",
    scope: str = "",
    sender_name: str = "",
    reply_to: int | None = None,
) -> Dispatch:
    """A dispatch written once and a copy for each recipient (``recipients``: account ids, or
    {account: seconds on the road}); blocks do not hold it back (an office's word, the
    administration's). The kind, seal and audience are the caller's (the server's), never a form's."""
    kind = (kind or "").strip()[:20]
    if not kind:
        raise MessageError("A dispatch needs a kind.")
    body = (body or "").strip()
    if not body:
        raise MessageError("Write something first.")
    if len(body) > MAX_DISPATCH_BODY:
        raise MessageError("A message has at most {n} characters.", n=MAX_DISPATCH_BODY)
    delays = recipients if isinstance(recipients, dict) else dict.fromkeys(recipients, 0.0)
    delays = {int(uid): float(d or 0) for uid, d in delays.items()}
    if not delays:
        raise MessageError("Nobody to send it to.")
    now = utcnow()
    with db.session() as s, s.begin():
        d = Dispatch(kind=kind, scope=(scope or "")[:80], seal=(seal or "")[:160], mark=(mark or "")[:60],
                     audience=(audience or "")[:200], sender_id=int(sender_id), sender_name=(sender_name or "")[:120],
                     reply_to=reply_to, subject=(subject or "").strip()[:200], body=body, recipients=len(delays),
                     created_at=now, hidden=False)
        s.add(d)
        s.flush()
        s.execute(
            Delivery.__table__.insert(),
            [{"dispatch_id": d.id, "user_id": uid, "arrives_at": _arrival(now, delay), "read_at": None, "archived": False}
             for uid, delay in delays.items()],
        )
        s.flush()
        s.expunge(d)
        return d


def _arrived() -> Any:
    return or_(Delivery.arrives_at.is_(None), Delivery.arrives_at <= utcnow())


def dispatches(db: Any, user_id: int, kind: str | None = None, *, archived: bool = False) -> list[DispatchRow]:
    """The dispatches that reached a member (of one kind, or all), newest first."""
    with db.session() as s:
        q = (select(Dispatch, Delivery).join(Delivery, Delivery.dispatch_id == Dispatch.id)
             .where(Delivery.user_id == user_id, Delivery.archived.is_(archived), Delivery.deleted.is_(False), _arrived()))
        if kind:
            q = q.where(Dispatch.kind == kind)
        q = q.order_by(func.coalesce(Delivery.arrives_at, Dispatch.created_at).desc(), Dispatch.id.desc()).limit(300)
        return [DispatchRow(d, v, v.read_at is None) for d, v in s.execute(q).all()]


def dispatches_sent(db: Any, user_id: int) -> list[DispatchRow]:
    with db.session() as s:
        q = select(Dispatch).where(Dispatch.sender_id == user_id).order_by(Dispatch.created_at.desc()).limit(300)
        return [DispatchRow(d, None, False) for d in s.scalars(q)]


def dispatch_kinds(db: Any, user_id: int) -> list[str]:
    """The kinds of dispatch a member has had (their folders)."""
    with db.session() as s:
        return sorted(set(s.scalars(
            select(Dispatch.kind).join(Delivery, Delivery.dispatch_id == Dispatch.id)
            .where(Delivery.user_id == user_id, Delivery.deleted.is_(False), _arrived()).distinct())))


def unread_dispatches(db: Any, user_id: int) -> dict[str, int]:
    """Arrived, not read and not set aside, by kind."""
    with db.session() as s:
        return {k: int(n) for k, n in s.execute(
            select(Dispatch.kind, func.count()).join(Delivery, Delivery.dispatch_id == Dispatch.id)
            .where(Delivery.user_id == user_id, Delivery.read_at.is_(None), Delivery.archived.is_(False), Delivery.deleted.is_(False),
                   Dispatch.hidden.is_(False), _arrived())
            .group_by(Dispatch.kind)).all()}


def dispatch_for(db: Any, dispatch_id: int, user_id: int) -> DispatchRow | None:
    """A dispatch as a member may see it: a recipient once it reached them, or its sender."""
    with db.session() as s:
        d = s.get(Dispatch, dispatch_id)
        if d is None:
            return None
        v = s.get(Delivery, (dispatch_id, user_id))
        if v is not None and not v.deleted and (v.arrives_at is None or v.arrives_at <= utcnow()):
            return DispatchRow(d, v, v.read_at is None)
        if d.sender_id == user_id:
            return DispatchRow(d, None, False)
        return None


def dispatch_read(db: Any, dispatch_id: int, user_id: int) -> None:
    with db.session() as s, s.begin():
        v = s.get(Delivery, (dispatch_id, user_id))
        if v is not None and v.read_at is None:
            v.read_at = utcnow()


def dispatch_archive(db: Any, dispatch_id: int, user_id: int, on: bool = True) -> None:
    with db.session() as s, s.begin():
        v = s.get(Delivery, (dispatch_id, user_id))
        if v is not None:
            v.archived = on


def dispatch_reads(db: Any, dispatch_id: int) -> tuple[int, int]:
    """(read, sent): how many of its recipients have read it."""
    with db.session() as s:
        read = s.scalar(select(func.count()).select_from(Delivery).where(
            Delivery.dispatch_id == dispatch_id, Delivery.read_at.is_not(None))) or 0
        total = s.scalar(select(func.count()).select_from(Delivery).where(Delivery.dispatch_id == dispatch_id)) or 0
        return int(read), int(total)


def sent_dispatches_since(db: Any, sender_id: int, kind: str, days: float) -> int:
    """How many dispatches of a kind one sent these last days (an office's letters a week)."""
    with db.session() as s:
        return int(s.scalar(select(func.count()).select_from(Dispatch).where(
            Dispatch.sender_id == sender_id, Dispatch.kind == kind,
            Dispatch.created_at > utcnow() - timedelta(days=days))) or 0)


def report_dispatch(db: Any, dispatch_id: int, reporter_id: int, reason: str = "") -> bool:
    """A recipient shows a dispatch to the moderators (once each); the administration's are not
    reported (its own)."""
    with db.session() as s, s.begin():
        d = s.get(Dispatch, dispatch_id)
        v = s.get(Delivery, (dispatch_id, reporter_id))
        if d is None or v is None or d.kind == "admin" or d.sender_id == reporter_id:
            return False
        if s.scalar(select(DispatchReport).where(DispatchReport.dispatch_id == dispatch_id,
                                                 DispatchReport.reporter_id == reporter_id)):
            return True
        s.add(DispatchReport(dispatch_id=dispatch_id, reporter_id=reporter_id, reason=(reason or "").strip()[:300],
                             created_at=utcnow(), resolved=False))
        return True


def dispatch_reports(db: Any, *, resolved: bool = False) -> list[dict[str, Any]]:
    with db.session() as s:
        rows = list(s.execute(select(DispatchReport, Dispatch).join(Dispatch, Dispatch.id == DispatchReport.dispatch_id)
                              .where(DispatchReport.resolved.is_(resolved)).order_by(DispatchReport.created_at.desc())).all())
    out: dict[int, dict[str, Any]] = {}
    for r, d in rows:
        row = out.setdefault(d.id, {"dispatch": d, "count": 0, "reasons": []})
        row["count"] += 1
        if r.reason:
            row["reasons"].append(r.reason)
    return list(out.values())


def reported_dispatch(db: Any, dispatch_id: int) -> Dispatch | None:
    with db.session() as s:
        return s.scalar(select(Dispatch).where(Dispatch.id == dispatch_id, Dispatch.id.in_(select(DispatchReport.dispatch_id))))


def judge_dispatch(db: Any, dispatch_id: int, *, hide: bool) -> bool:
    """A reported dispatch hidden from its readers, or kept; only a reported one, as ``judge``."""
    with db.session() as s, s.begin():
        d = s.get(Dispatch, dispatch_id)
        if d is None or s.scalar(select(DispatchReport.id).where(DispatchReport.dispatch_id == dispatch_id).limit(1)) is None:
            return False
        d.hidden = hide
        s.execute(update(DispatchReport).where(DispatchReport.dispatch_id == dispatch_id).values(resolved=True))
        return True


# -- groups: members who write together, one conversation following them --------------------


@dataclass
class GroupView:
    group: Group
    members: list[GroupMember]
    invites: list[GroupInvite]


def make_group(db: Any, scope: str, kind: str, key: str, name: str, head_id: int, head_name: str = "") -> Group:
    """A group with its head as its first member, and its talk (a conversation of its members)."""
    name = (name or "").strip()[:80]
    if not name:
        raise MessageError("A group needs a name.")
    now = utcnow()
    with db.session() as s, s.begin():
        c = Conversation(subject=name, created_at=now, last_message_at=now)
        s.add(c)
        s.flush()
        s.add(Participant(conversation_id=c.id, user_id=head_id, last_read_at=now, name=(head_name or "")[:120]))
        g = Group(scope=(scope or "")[:80], kind=(kind or "group")[:20], key=(key or "")[:60], name=name,
                  head_id=head_id, conversation_id=c.id, created_at=now)
        s.add(g)
        s.flush()
        s.add(GroupMember(group_id=g.id, user_id=head_id, name=(head_name or "")[:120], joined_at=now))
        s.flush()
        s.expunge(g)
        return g


def group(db: Any, group_id: int) -> GroupView | None:
    with db.session() as s:
        g = s.get(Group, group_id)
        if g is None:
            return None
        members = list(s.scalars(select(GroupMember).where(GroupMember.group_id == g.id).order_by(GroupMember.joined_at)))
        invites = list(s.scalars(select(GroupInvite).where(GroupInvite.group_id == g.id).order_by(GroupInvite.created_at)))
        return GroupView(g, members, invites)


def groups_of(db: Any, user_id: int, scope: str | None = None) -> list[GroupView]:
    """The groups a member is in (of one scope, or all)."""
    with db.session() as s:
        q = select(Group.id).join(GroupMember, GroupMember.group_id == Group.id).where(GroupMember.user_id == user_id)
        if scope is not None:
            q = q.where(Group.scope == scope)
        ids = list(s.scalars(q.order_by(Group.name)))
    return [v for v in (group(db, i) for i in ids) if v is not None]


def groups_where(db: Any, scope: str, kind: str, key: str) -> list[Group]:
    """The groups of a kind bound to a key (a place's neighbourhoods)."""
    with db.session() as s:
        return list(s.scalars(select(Group).where(Group.scope == scope, Group.kind == kind, Group.key == key).order_by(Group.name)))


def invites_for(db: Any, user_id: int, scope: str | None = None) -> list[tuple[Group, GroupInvite]]:
    """The invitations waiting for a member's answer (not their own requests)."""
    with db.session() as s:
        q = (select(Group, GroupInvite).join(GroupInvite, GroupInvite.group_id == Group.id)
             .where(GroupInvite.user_id == user_id, GroupInvite.asked.is_(False)))
        if scope is not None:
            q = q.where(Group.scope == scope)
        return list(s.execute(q.order_by(GroupInvite.created_at)).all())


def member_count(db: Any, group_id: int) -> int:
    with db.session() as s:
        return int(s.scalar(select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group_id)) or 0)


def invite(db: Any, group_id: int, user_id: int, name: str = "", *, asked: bool = False) -> bool:
    """An invitation to one (asked: their own request to join); False if already in, or waiting."""
    with db.session() as s, s.begin():
        if s.get(GroupMember, (group_id, user_id)) is not None or s.get(GroupInvite, (group_id, user_id)) is not None:
            return False
        s.add(GroupInvite(group_id=group_id, user_id=user_id, asked=asked, name=(name or "")[:120], created_at=utcnow()))
        return True


def drop_invite(db: Any, group_id: int, user_id: int) -> GroupInvite | None:
    with db.session() as s, s.begin():
        v = s.get(GroupInvite, (group_id, user_id))
        if v is not None:
            s.delete(v)
        return v


def join(db: Any, group_id: int, user_id: int, name: str = "") -> bool:
    """One becomes a member (its invitation or request answered): in the group's talk from now."""
    now = utcnow()
    with db.session() as s, s.begin():
        g = s.get(Group, group_id)
        if g is None or s.get(GroupMember, (group_id, user_id)) is not None:
            return False
        v = s.get(GroupInvite, (group_id, user_id))
        if v is not None:
            s.delete(v)
        s.add(GroupMember(group_id=group_id, user_id=user_id, name=(name or "")[:120], joined_at=now))
        if g.conversation_id is not None and s.get(Participant, (g.conversation_id, user_id)) is None:
            s.add(Participant(conversation_id=g.conversation_id, user_id=user_id, last_read_at=now, name=(name or "")[:120]))
        return True


def leave(db: Any, group_id: int, user_id: int) -> str:
    """One leaves (or is put out): out of its talk too. A head leaving hands the group to its oldest
    member; the last one leaving ends it. What happened: left, handed, ended, or not."""
    with db.session() as s, s.begin():
        g = s.get(Group, group_id)
        m = s.get(GroupMember, (group_id, user_id)) if g is not None else None
        if g is None or m is None:
            return "not"
        s.delete(m)
        if g.conversation_id is not None:
            p = s.get(Participant, (g.conversation_id, user_id))
            if p is not None:
                s.delete(p)
        s.flush()
        rest = list(s.scalars(select(GroupMember).where(GroupMember.group_id == group_id).order_by(GroupMember.joined_at)))
        if not rest:
            s.delete(g)  # its talk stays with those who were in it (none now: kept for the record)
            return "ended"
        if g.head_id == user_id:
            g.head_id = rest[0].user_id
            return "handed"
        return "left"


def hand_head(db: Any, group_id: int, user_id: int) -> bool:
    with db.session() as s, s.begin():
        g = s.get(Group, group_id)
        if g is None or s.get(GroupMember, (group_id, user_id)) is None:
            return False
        g.head_id = user_id
        return True


def groups_by_conversation(db: Any, ids: list[int]) -> dict[int, Group]:
    """The groups whose talk these conversations are (the inbox names them so)."""
    if not ids:
        return {}
    with db.session() as s:
        return {g.conversation_id: g for g in s.scalars(select(Group).where(Group.conversation_id.in_(ids)))}


# -- a member's own lists: deleted --------------------------------------------------------


def delete_conversation(db: Any, conversation_id: int, user_id: int) -> bool:
    """A conversation gone from one member's lists (the others keep theirs); a new word in it brings it back."""
    with db.session() as s, s.begin():
        p = s.get(Participant, (conversation_id, user_id))
        if p is None:
            return False
        p.deleted, p.archived, p.last_read_at = True, False, utcnow()
        return True


def delete_dispatch(db: Any, dispatch_id: int, user_id: int) -> bool:
    """A dispatch's copy gone from its reader's lists (the dispatch and its reports stay)."""
    with db.session() as s, s.begin():
        v = s.get(Delivery, (dispatch_id, user_id))
        if v is None:
            return False
        v.deleted = True
        if v.read_at is None:
            v.read_at = utcnow()
        return True
