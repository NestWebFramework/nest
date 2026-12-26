"""account.join: what an account has in the messages made another's, in the session given (nest_auth.joining).

Of conversations of two (the setting ``pairs``), the two that both accounts had with the same member become one,
in the order it was written: nobody has in their copy what they had deleted, or loses what they had kept, and
nothing unread is taken for read. What the two accounts wrote to each other goes: one has no conversation with
oneself. The blocks by either and of either stay, and the narrower choice of who may write.
"""

from __future__ import annotations

from typing import Any

from nest_auth import ONE, move_rows
from sqlalchemy import delete, func, select, update

from nest_messages import pairs
from nest_messages.models import (
    Block,
    Choice,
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
    Shown,
    ShownLine,
)


def join(ask: dict[str, Any], default: str) -> set[int]:
    """``default``: whom a member lets write until they choose. The members, but for these two, whose conversation
    with either is now with the one that stays."""
    s, old, new, name = ask["s"], ask["old"], ask["new"], ask["name"][:120]
    mine = select(Participant.conversation_id).where(Participant.user_id.in_([old, new]))
    # (held first: who writes in one of them just now is waited for, or waits)
    s.execute(select(Conversation.id).where(Conversation.id.in_(mine)).order_by(Conversation.id).with_for_update()).all()

    _set(s, Message.sender_name, name, Message.sender_id == old, Message.sender_name != "")
    for column in (Message.sender_id, Message.not_for, Conversation.starter_id, Dispatch.sender_id, Dispatch.reply_to, Group.head_id,
                   Shown.sender_id, Shown.reporter_id, ShownLine.sender_id):  # fmt: skip
        move_rows(s, column, old, new)
    others = _pairs(s, old, new)
    _letters(s, old, new)
    _set(s, Participant.name, name, Participant.user_id == old, Participant.name != "")
    move_rows(s, Participant.user_id, old, new)

    # what one reported of one's own is no report
    pairs.drop_shown(s, (Shown.sender_id == new) & (Shown.reporter_id == new))
    move_rows(s, Report.reporter_id, old, new, Report.message_id)
    _delete(s, Report, Report.reporter_id == new, Report.message_id.in_(select(Message.id).where(Message.sender_id == new)))
    move_rows(s, DispatchReport.reporter_id, old, new, DispatchReport.dispatch_id)
    _delete(s, DispatchReport, DispatchReport.reporter_id == new,
            DispatchReport.dispatch_id.in_(select(Dispatch.id).where(Dispatch.sender_id == new)))  # fmt: skip
    move_rows(s, Delivery.user_id, old, new, Delivery.dispatch_id)

    _set(s, GroupMember.name, name, GroupMember.user_id == old)
    move_rows(s, GroupMember.user_id, old, new, GroupMember.group_id)
    _set(s, GroupInvite.name, name, GroupInvite.user_id == old)
    move_rows(s, GroupInvite.user_id, old, new, GroupInvite.group_id)
    _delete(s, GroupInvite, GroupInvite.user_id == new, GroupInvite.group_id.in_(select(GroupMember.group_id).where(GroupMember.user_id == new)))

    _delete(s, Block, Block.user_id.in_([old, new]), Block.blocked_id.in_([old, new]))
    _set(s, Block.name, name, Block.blocked_id == old, Block.name != "")
    move_rows(s, Block.user_id, old, new, Block.blocked_id)
    move_rows(s, Block.blocked_id, old, new, Block.user_id)
    _choice(s, old, new, default)
    return others


def _set(s: Any, column: Any, value: Any, *where: Any) -> None:
    s.execute(update(column.class_).where(*where).values({column: value}).execution_options(synchronize_session=False))


def _delete(s: Any, model: Any, *where: Any) -> None:
    s.execute(delete(model).where(*where).execution_options(synchronize_session=False))


def _drop(s: Any, conversation_id: int) -> None:
    _delete(s, Report, Report.message_id.in_(select(Message.id).where(Message.conversation_id == conversation_id)))
    _delete(s, Message, Message.conversation_id == conversation_id)
    _delete(s, Participant, Participant.conversation_id == conversation_id)
    _delete(s, Conversation, Conversation.id == conversation_id)


def _choice(s: Any, old: int, new: int, default: str) -> None:
    """The narrower of what the two chose; one who never chose has the site's own, unless the account that goes
    never did: then what the one that stays chose holds."""
    chose = dict(s.execute(select(Choice.user_id, Choice.who).where(Choice.user_id.in_([old, new]))).all())
    if old not in chose:
        return
    asked = [w if w in pairs.CHOICES else pairs.NOBODY for w in (chose[old], chose.get(new, default))]
    who = max(asked, key=pairs.CHOICES.index)  # (from the widest to the narrowest)
    move_rows(s, Choice.user_id, old, new, ONE)
    _set(s, Choice.who, who, Choice.user_id == new)


# --- conversations of two ---------------------------------------------------------------------------


def _pairs(s: Any, old: int, new: int) -> set[int]:
    others = set()
    theirs = select(Conversation.id).join(Participant, Participant.conversation_id == Conversation.id)
    for cid in list(s.scalars(theirs.where(Participant.user_id == old, Conversation.pair.is_not(None)))):
        other = s.scalar(select(Participant.user_id).where(Participant.conversation_id == cid, Participant.user_id != old))
        if other is None:  # with an account that is gone: it goes on as it is
            continue
        if other == new:
            _drop(s, cid)
            continue
        others.add(other)
        to = s.scalar(select(Conversation.id).where(Conversation.pair == pairs.key(new, other)))
        if to is None:
            _set(s, Conversation.pair, pairs.key(new, other), Conversation.id == cid)
        else:
            _one_of_two(s, cid, to, old, new, other)
    return others


def _one_of_two(s: Any, going: int, to: int, old: int, new: int, other: int) -> None:
    """The conversation ``going`` (``old``'s with ``other``) put into ``to`` (``new``'s with the same)."""
    for before, now in ((old, new), (other, other)):
        marks = {cid: tuple(s.execute(select(Participant.cleared_id, Participant.read_id).where(
            Participant.conversation_id == cid, Participant.user_id == who)).one()) for cid, who in ((going, before), (to, now))}  # fmt: skip
        first = [s.scalar(select(func.min(Message.id)).where(
            Message.conversation_id == cid, pairs.has(now, cleared), Message.id > read, Message.sender_id != now, Message.hidden.is_(False)))
            for cid, (cleared, read) in marks.items()]  # fmt: skip
        unread = [n for n in first if n is not None]
        last = s.scalar(select(func.max(Message.id)).where(Message.conversation_id.in_([going, to]))) or 0
        # deleted up to where both were; what was deleted of either after it is marked, one message at a time
        both = min(cleared for cleared, _read in marks.values())
        for cid, (cleared, _read) in marks.items():
            _set(s, Message.not_for, now, Message.conversation_id == cid, Message.id > both, Message.id <= cleared)
        s.execute(update(Participant).where(Participant.conversation_id == to, Participant.user_id == now)
                  .values(cleared_id=both, read_id=min(unread) - 1 if unread else last).execution_options(synchronize_session=False))  # fmt: skip
    begun = s.execute(select(Conversation.created_at, Conversation.starter_id, Conversation.last_message_at)
                      .where(Conversation.id.in_([going, to])).order_by(Conversation.created_at, Conversation.id)).all()  # fmt: skip
    s.execute(update(Conversation).where(Conversation.id == to).values(
        created_at=begun[0].created_at, starter_id=begun[0].starter_id, last_message_at=max(c.last_message_at for c in begun)
    ).execution_options(synchronize_session=False))  # fmt: skip
    _set(s, Message.conversation_id, to, Message.conversation_id == going)
    _drop(s, going)


# --- the letters (without the setting) -----------------------------------------------------------------


def _letters(s: Any, old: int, new: int) -> None:
    """Conversations both were in: one place in each. One between the two alone goes, unless it is a group's."""
    first, second = (select(Participant.conversation_id).where(Participant.user_id == who) for who in (old, new))
    shared = select(Conversation.id).where(Conversation.pair.is_(None), Conversation.id.in_(first), Conversation.id.in_(second))
    for cid in list(s.scalars(shared)):
        alone = s.scalar(select(func.count()).select_from(Participant).where(Participant.conversation_id == cid)) == 2
        if alone and s.scalar(select(Group.id).where(Group.conversation_id == cid).limit(1)) is None:
            _drop(s, cid)
            continue
        two = s.execute(select(Participant.last_read_at, Participant.archived, Participant.deleted)
                        .where(Participant.conversation_id == cid, Participant.user_id.in_([old, new]))).all()  # fmt: skip
        read = [p.last_read_at for p in two]
        s.execute(update(Participant).where(Participant.conversation_id == cid, Participant.user_id == new).values(
            last_read_at=None if None in read else min(read), archived=all(p.archived for p in two), deleted=all(p.deleted for p in two)
        ).execution_options(synchronize_session=False))  # fmt: skip
        _delete(s, Participant, Participant.conversation_id == cid, Participant.user_id == old)
