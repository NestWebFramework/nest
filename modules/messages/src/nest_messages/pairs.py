"""Conversations of two (the setting ``pairs``): one for each two members, and each of them with a copy of
their own. What one deletes from their copy goes at once; what both have deleted, or the last of them, is
gone from the database. No names are kept with the messages: a page asks who they are now, and one whose
account is gone is nobody's name.

The moderators are shown copies of what one of the two chose to show, never the conversation."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from nest_auth import users_by_ids
from sqlalchemy import and_, delete, func, not_, or_, select, update
from sqlalchemy.exc import IntegrityError, StatementError

from nest.text import clip, smileys, unmarked
from nest_messages.models import (
    Block,
    Choice,
    Conversation,
    Message,
    Participant,
    Shown,
    ShownLine,
    utcnow,
)
from nest_messages.service import MessageError, _body

ANYONE, CIRCLE, NOBODY = "anyone", "circle", "nobody"
CHOICES = (ANYONE, CIRCLE, NOBODY)
PAGE = 50  # messages, or conversations, on a page
AROUND = 5  # messages before a reported one, and after it, that may be added to the report
MOST = 100  # counted no further
WORDS = 90  # signs of a message, in the line that says what an answer answers
NEAR = 20  # messages after one, on the page opened around it


@contextmanager
def _begin(db: Any) -> Iterator[Any]:
    """A transaction; if it fails, the error that reaches a log does not carry what was written."""
    try:
        with db.session() as s, s.begin():
            yield s
    except StatementError as e:
        e.hide_parameters = True
        raise


def key(a: int, b: int) -> str:
    return f"{min(a, b)}:{max(a, b)}"


@dataclass(frozen=True)
class Talk:
    """A conversation as one of the two (``mine``) has it. ``other``: the other's account, None once it is gone."""

    id: int
    mine: int
    other: int | None
    read_id: int
    cleared_id: int


class Gone(MessageError):
    """What was to be answered is not in the writer's copy any more."""


@dataclass(frozen=True)
class Quote:
    """What an answer answers, as its reader has it now: whose, and the first words."""

    id: int
    sender_id: int
    words: str


@dataclass(frozen=True)
class Row:
    talk: Talk
    last: Message
    unread: int


def _talk(s: Any, c: Conversation, user_id: int) -> Talk | None:
    mine = s.get(Participant, (c.id, user_id))
    if c.pair is None or mine is None:
        return None
    other = s.scalar(select(Participant.user_id).where(Participant.conversation_id == c.id, Participant.user_id != user_id))
    return Talk(c.id, user_id, other, mine.read_id, mine.cleared_id)


def between(db: Any, user_id: int, other_id: int) -> Talk | None:
    """The conversation of these two, as the first has it."""
    with db.session() as s:
        c = s.scalar(select(Conversation).where(Conversation.pair == key(user_id, other_id)))
        return _talk(s, c, user_id) if c is not None else None


def talk(db: Any, conversation_id: int, user_id: int) -> Talk | None:
    """A conversation by its number, only for one of its two."""
    with db.session() as s:
        c = s.get(Conversation, conversation_id)
        return _talk(s, c, user_id) if c is not None else None


# --- reading ----------------------------------------------------------------------------------


def has(user_id: Any, cleared_id: Any) -> Any:
    """Whether a message of a conversation is in the copy of one of its two."""
    return and_(Message.id > cleared_id, or_(Message.not_for.is_(None), Message.not_for != user_id))


def _mine(user_id: int) -> Any:
    """The messages in one's own copies."""
    return and_(Participant.conversation_id == Message.conversation_id, Participant.user_id == user_id, has(user_id, Participant.cleared_id))


def _copy(t: Talk) -> Any:
    """The messages in this copy of a conversation."""
    return and_(Message.conversation_id == t.id, has(t.mine, t.cleared_id))


def _new(user_id: int) -> Any:
    return and_(Message.id > Participant.read_id, Message.sender_id != user_id, Message.hidden.is_(False))


def talks(db: Any, user_id: int, before: int = 0) -> tuple[list[Row], bool]:
    """One's conversations that have something in them, the latest first (``before``: those whose last
    message is older than this one); whether there are more."""
    with db.session() as s:
        last = func.max(Message.id)
        q = (select(last).join(Participant, _mine(user_id)).join(Conversation, Conversation.id == Message.conversation_id)
             .where(Conversation.pair.is_not(None)).group_by(Message.conversation_id))  # fmt: skip
        if before:
            q = q.having(last < before)
        ids = list(s.scalars(q.order_by(last.desc()).limit(PAGE + 1)))
        lasts = list(s.scalars(select(Message).where(Message.id.in_(ids[:PAGE])).order_by(Message.id.desc())))
        found = [m.conversation_id for m in lasts]
        waiting = dict(s.execute(
            select(Message.conversation_id, func.count()).join(Participant, _mine(user_id))
            .where(Message.conversation_id.in_(found), _new(user_id)).group_by(Message.conversation_id)).all())  # fmt: skip
        people: dict[int, dict[int, Participant]] = {}
        for p in s.scalars(select(Participant).where(Participant.conversation_id.in_(found))):
            people.setdefault(p.conversation_id, {})[p.user_id] = p
        rows = []
        for m in lasts:
            two = people[m.conversation_id]
            mine, other = two[user_id], next((uid for uid in two if uid != user_id), None)
            rows.append(Row(Talk(m.conversation_id, user_id, other, mine.read_id, mine.cleared_id), m, waiting.get(m.conversation_id, 0)))
        return rows, len(ids) > PAGE


def unread(db: Any, user_id: int) -> int:
    """How many messages wait for a member (MOST: that many, or more)."""
    with db.session() as s:
        q = (select(Message.id).join(Participant, _mine(user_id)).join(Conversation, Conversation.id == Message.conversation_id)
             .where(Conversation.pair.is_not(None), _new(user_id)).limit(MOST))  # fmt: skip
        return int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)


def messages(db: Any, t: Talk, *, before: int = 0, after: int = 0) -> tuple[list[Message], bool]:
    """The last messages of one's copy, oldest first (before one, or after one); whether there are older."""
    with db.session() as s:
        q = select(Message).where(_copy(t), Message.id > after)
        if before:
            q = q.where(Message.id < before)
        rows = list(s.scalars(q.order_by(Message.id.desc()).limit(PAGE + 1)))
        return rows[:PAGE][::-1], len(rows) > PAGE


def first_words(body: str, most: int = WORDS, *, faces: bool = False, marks: bool = False) -> str:
    """On one line, no emoji cut in two; ``faces``: the typed ones as emoji (of the whole message, before it is cut); ``marks``: without the
    marks of what is bold."""
    body = smileys(body) if faces else body
    text = " ".join((unmarked(body) if marks else body).split())
    return text if len(text) <= most else clip(text, most).rstrip() + "…"


def quotes(db: Any, t: Talk, ids: Iterable[int], *, faces: bool = False, marks: bool = False) -> dict[int, Quote]:
    """Of these messages, those that are in this copy and no moderator has hidden: what a quoted line may show."""
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    with db.session() as s:
        rows = s.execute(select(Message.id, Message.sender_id, Message.body).where(_copy(t), Message.id.in_(wanted), Message.hidden.is_(False)))
        return {n: Quote(n, sender, first_words(body, faces=faces, marks=marks)) for n, sender, body in rows}


def around_id(db: Any, t: Talk, message_id: int) -> int:
    """``before`` for the page a message is on with some of what came after it (0: the latest page has it)."""
    with db.session() as s:
        after = select(Message.id).where(_copy(t), Message.id > message_id).order_by(Message.id)
        return s.scalar(after.offset(NEAR).limit(1)) or 0


def read(db: Any, t: Talk, user_id: int, upto: int) -> bool:
    """One has seen the messages up to this one. Whether that is news."""
    with db.session() as s, s.begin():
        last = s.scalar(select(func.max(Message.id)).where(Message.conversation_id == t.id)) or 0
        upto = min(int(upto), last)
        return bool(s.execute(
            update(Participant).where(Participant.conversation_id == t.id, Participant.user_id == user_id, Participant.read_id < upto)
            .values(read_id=upto)).rowcount)  # fmt: skip


# --- who may write to whom -----------------------------------------------------------------------


def choice(db: Any, user_id: int, default: str = ANYONE) -> str:
    """Whom a member lets write to them first."""
    with db.session() as s:
        who = s.scalar(select(Choice.who).where(Choice.user_id == user_id)) or default
    return who if who in CHOICES else NOBODY


def choose(db: Any, user_id: int, who: str) -> None:
    if who not in CHOICES:
        raise MessageError("Choose one of them.")
    with db.session() as s, s.begin():
        s.merge(Choice(user_id=user_id, who=who))


def blocks(db: Any, user_id: int, other_id: int) -> tuple[bool, bool]:
    """Whether the first blocked the second, and the second the first."""
    with db.session() as s:
        found = set(s.scalars(select(Block.user_id).where(
            or_(and_(Block.user_id == user_id, Block.blocked_id == other_id), and_(Block.user_id == other_id, Block.blocked_id == user_id)))))  # fmt: skip
    return user_id in found, other_id in found


def answered(db: Any, user_id: int, other_id: int) -> bool:
    """Whether the other has written to this member, and still has it in their copy: they are then in talk,
    and the member may go on writing whatever the other chose."""
    with db.session() as s:
        return s.scalar(
            select(Message.id).join(Conversation, Conversation.id == Message.conversation_id).join(Participant, _mine(other_id))
            .where(Conversation.pair == key(user_id, other_id), Message.sender_id == other_id).limit(1)
        ) is not None  # fmt: skip


def begun_lately(db: Any, user_id: int, hours: int = 24) -> int:
    """How many conversations a member began in the last day."""
    with db.session() as s:
        return int(s.scalar(select(func.count()).select_from(Conversation).where(
            Conversation.starter_id == user_id, Conversation.created_at > utcnow() - timedelta(hours=hours))) or 0)  # fmt: skip


# --- writing -------------------------------------------------------------------------------------


def text(body: str) -> str:
    return _body(str(body or "").replace("\x00", "").replace("\r\n", "\n"))


def write(db: Any, sender_id: int, to_id: int, body: str, reply_to: int = 0) -> Message:
    """A message from one to the other, in the one conversation they have (made if there is none). ``reply_to``: the
    message it answers, one of the writer's own copy of this conversation; Gone when it is not (any more)."""
    body = text(body)
    if sender_id == to_id:
        raise MessageError("Write to someone other than yourself.")
    try:
        return _write(db, sender_id, to_id, body, reply_to)
    except IntegrityError:  # begun, or deleted, by the other in the same moment: it is there now, or is not
        return _write(db, sender_id, to_id, body, reply_to)


def _write(db: Any, sender_id: int, to_id: int, body: str, reply_to: int) -> Message:
    now = utcnow()
    with _begin(db) as s:
        c = s.scalar(select(Conversation).where(Conversation.pair == key(sender_id, to_id)))
        if reply_to:
            mine = _talk(s, c, sender_id) if c is not None else None
            if mine is None or s.scalar(select(Message.id).where(_copy(mine), Message.id == reply_to, Message.hidden.is_(False))) is None:
                raise Gone("The message you were answering is not here any more. Your words are still in the box.")
        if c is None:
            c = Conversation(subject="", created_at=now, last_message_at=now, pair=key(sender_id, to_id), starter_id=sender_id)
            s.add(c)
            s.flush()
            s.add_all(Participant(conversation_id=c.id, user_id=uid, name="", read_id=0, cleared_id=0) for uid in (sender_id, to_id))
            s.flush()
        m = Message(conversation_id=c.id, sender_id=sender_id, sender_name="", body=body, created_at=now, reply_to=reply_to or None)
        s.add(m)
        s.flush()
        c.last_message_at = now
        # what came meanwhile and was not seen yet stays unread: one's own message never counts
        s.expunge(m)
        return m


# --- one's own copy --------------------------------------------------------------------------------


def clear(db: Any, t: Talk, user_id: int, upto: int = 0) -> None:
    """One's own copy deleted, up to the last message they saw (0: all of it). The other keeps theirs."""
    with db.session() as s, s.begin():
        last = s.scalar(select(func.max(Message.id)).where(Message.conversation_id == t.id)) or 0
        upto = min(upto or last, last)
        s.execute(update(Participant).where(
            Participant.conversation_id == t.id, Participant.user_id == user_id, Participant.cleared_id < upto).values(cleared_id=upto))  # fmt: skip
        tidy(s, t.id)


def drop(db: Any, t: Talk, user_id: int, message_id: int) -> int | None:
    """One message deleted from one's own copy; the other keeps it. The number of the one before it there (0: none),
    or None: it is not there."""
    with db.session() as s, s.begin():
        m = s.scalar(select(Message).where(_copy(t), Message.id == message_id).with_for_update())
        if m is None:
            return None
        before = s.scalar(select(func.max(Message.id)).where(_copy(t), Message.id < message_id)) or 0
        if m.not_for is None:
            m.not_for = user_id
        else:  # the other had deleted it already
            s.delete(m)
        tidy(s, t.id)
        return before


def tidy(s: Any, conversation_id: int) -> None:
    """What is in nobody's copy any more goes from the database, and the conversation with the last of it."""
    s.flush()
    copies = s.execute(select(Participant.user_id, Participant.cleared_id).where(Participant.conversation_id == conversation_id)).all()
    s.execute(delete(Message).where(Message.conversation_id == conversation_id, *(not_(has(*copy)) for copy in copies))
              .execution_options(synchronize_session=False))  # fmt: skip
    if s.scalar(select(Message.id).where(Message.conversation_id == conversation_id).limit(1)) is None:
        s.execute(delete(Participant).where(Participant.conversation_id == conversation_id))
        s.execute(delete(Conversation).where(Conversation.id == conversation_id))
        return
    # no mark stands past the last message there is: a database may give a number again, and what bore it would be hidden
    last = select(func.max(Message.id)).where(Message.conversation_id == conversation_id).scalar_subquery()
    for mark in (Participant.cleared_id, Participant.read_id):
        s.execute(update(Participant).where(Participant.conversation_id == conversation_id, mark > last).values({mark: last})
                  .execution_options(synchronize_session=False))  # fmt: skip


def forget(db: Any, user_id: int) -> None:
    """An account goes: its copies, blocks and choice with it, and what was shown of its messages. The others
    keep their copies, where its messages are nobody's by name or number."""
    with db.session() as s, s.begin():
        for cid in list(s.scalars(select(Participant.conversation_id).where(Participant.user_id == user_id))):
            s.execute(delete(Participant).where(Participant.conversation_id == cid, Participant.user_id == user_id))
            s.execute(update(Message).where(Message.conversation_id == cid, Message.sender_id == user_id).values(sender_id=0, sender_name=""))
            s.execute(update(Message).where(Message.conversation_id == cid, Message.not_for == user_id).values(not_for=None))
            s.execute(update(Conversation).where(Conversation.id == cid, Conversation.starter_id == user_id).values(starter_id=None))
            s.execute(update(Conversation).where(Conversation.id == cid, Conversation.pair.is_not(None)).values(pair=f"gone:{cid}"))
            tidy(s, cid)
        s.execute(delete(Block).where(or_(Block.user_id == user_id, Block.blocked_id == user_id)))
        s.execute(delete(Choice).where(Choice.user_id == user_id))
        drop_shown(s, Shown.sender_id == user_id)
        theirs = select(Shown.id).where(Shown.reporter_id == user_id)
        s.execute(delete(ShownLine).where(ShownLine.sender_id == user_id, ShownLine.shown_id.in_(theirs)))
        s.execute(update(Shown).where(Shown.reporter_id == user_id).values(reporter_id=0))


def export(db: Any, user_id: int, default: str = ANYONE) -> dict[str, Any]:
    """account.export: one's own copies of the conversations (what one had deleted from them is not there), the choice, whom
    one blocked, and what one showed the moderators. The other of the two is a number: the page of theirs says who it is."""

    def at(when: datetime | None) -> str | None:
        return when.isoformat(timespec="seconds") + "Z" if when else None

    with db.session() as s:
        two: dict[int, int] = dict(s.execute(select(Participant.conversation_id, Participant.user_id).where(
            Participant.user_id != user_id, Participant.conversation_id.in_(select(Participant.conversation_id).where(Participant.user_id == user_id)))).all())  # fmt: skip
        mine = (select(Message).join(Participant, _mine(user_id)).join(Conversation, Conversation.id == Message.conversation_id)
                .where(Conversation.pair.is_not(None)).order_by(Message.conversation_id, Message.id))  # fmt: skip
        talks_: dict[int, list[dict[str, Any]]] = {}
        said_at: dict[int, datetime] = {}  # (an answer comes after what it answers)
        for m in s.scalars(mine):
            # (one a moderator has hidden is not shown to the one it was sent to, here either)
            words = m.body if not m.hidden or m.sender_id == user_id else ""
            said = {"at": at(m.created_at), "yours": m.sender_id == user_id, "text": words, "hidden": m.hidden}
            if m.reply_to:  # when what it answers was written; none: it is not in this copy
                said["answers"] = at(said_at.get(m.reply_to))
            said_at[m.id] = m.created_at
            talks_.setdefault(m.conversation_id, []).append(said)
        return {
            "conversations": [{"with": two.get(number), "messages": said} for number, said in talks_.items()],
            "who_may_write": s.scalar(select(Choice.who).where(Choice.user_id == user_id)) or default,
            "blocked": list(s.scalars(select(Block.blocked_id).where(Block.user_id == user_id).order_by(Block.blocked_id))),
            "shown_to_the_moderators": [
                {"at": at(x.created_at), "reason": x.reason, "judged_at": at(x.judged_at)}
                for x in s.scalars(select(Shown).where(Shown.reporter_id == user_id).order_by(Shown.id))
            ],
        }


def forget_gone(db: Any) -> int:
    """What is kept of accounts there are no more, gone as in ``forget``: one written to in the moment it went, or
    removed without this module being told. How many."""
    with db.session() as s:
        ids = {uid for q in (
            select(Participant.user_id).join(Conversation, Conversation.id == Participant.conversation_id).where(Conversation.pair.is_not(None)),
            select(Block.user_id), select(Block.blocked_id), select(Choice.user_id)) for uid in s.scalars(q.distinct())}  # fmt: skip
    known, listed = set[int](), sorted(ids)
    for at in range(0, len(listed), 500):
        known |= users_by_ids(db, listed[at : at + 500]).keys()
    for user_id in sorted(ids - known):
        forget(db, user_id)
    return len(ids - known)


# --- shown to the moderators --------------------------------------------------------------------------


def around(db: Any, t: Talk, message_id: int) -> tuple[Message | None, list[Message], list[Message]]:
    """A message of one's copy, with the few before it and the few after: none that a moderator has hidden."""
    with db.session() as s:
        mine = select(Message).where(_copy(t), Message.hidden.is_(False))
        m = s.scalar(mine.where(Message.id == message_id))
        if m is None:
            return None, [], []
        before = list(s.scalars(mine.where(Message.id < message_id).order_by(Message.id.desc()).limit(AROUND)))
        after = list(s.scalars(mine.where(Message.id > message_id).order_by(Message.id).limit(AROUND)))
        return m, before[::-1], after


def show(db: Any, t: Talk, user_id: int, message_id: int, more: set[int], reason: str = "") -> bool:
    """One message of the other's shown to the moderators, with those of the few around it (``more``) the
    reader chose. Once: shown again, it stays as it was. False: there is no such message."""
    m, before, after = around(db, t, message_id)
    if m is None or not m.sender_id or m.sender_id == user_id:
        return False
    lines = [m, *(x for x in (*before, *after) if x.id in more)]
    try:
        with _begin(db) as s:
            if s.scalar(select(Shown.id).where(Shown.message_id == m.id, Shown.sent_at == m.created_at)) is not None:
                return True
            shown = Shown(message_id=m.id, sent_at=m.created_at, sender_id=m.sender_id, reporter_id=user_id,
                          reason=clip(" ".join(str(reason or "").replace("\x00", "").split()), 300), created_at=utcnow(), hidden=False)  # fmt: skip
            s.add(shown)
            s.flush()
            s.add_all(ShownLine(shown_id=shown.id, message_id=x.id, sender_id=x.sender_id, body=x.body, sent_at=x.created_at) for x in lines)
    except IntegrityError:  # pressed twice
        pass
    return True


def _theirs(s: Any, judge_id: int, may: Any) -> Any:
    """The condition for what this moderator judges: nothing of their own, or as ``may`` says of whoever wrote it."""
    if may is None:
        return Shown.sender_id != judge_id
    return Shown.sender_id.not_in([uid for uid in s.scalars(select(Shown.sender_id).distinct()) if uid is not None and not may(uid)])


def shown(db: Any, judge_id: int, *, judged: bool = False, may: Callable[[int], bool] | None = None) -> list[tuple[Shown, list[ShownLine]]]:
    """What was shown to the moderators and waits, or was judged, but for what concerns the moderator who
    asks (``may``: whether they judge what this account wrote): each with its lines, in their order."""
    with db.session() as s:
        q = select(Shown).where(_theirs(s, judge_id, may)).where(Shown.judged_at.is_not(None) if judged else Shown.judged_at.is_(None))
        rows = list(s.scalars(q.order_by(Shown.id.desc()).limit(200)))
        lines: dict[int, list[ShownLine]] = {}
        for x in s.scalars(select(ShownLine).where(ShownLine.shown_id.in_([r.id for r in rows])).order_by(ShownLine.message_id)):
            lines.setdefault(x.shown_id, []).append(x)
        return [(r, lines.get(r.id, [])) for r in rows]


def shown_one(db: Any, shown_id: int) -> Shown | None:
    with db.session() as s:
        return s.get(Shown, shown_id)


def judge(db: Any, shown_id: int, *, hide: bool) -> int | None:
    """What was shown is judged: the message hidden from both, or kept. Its conversation, if it is still there."""
    with db.session() as s, s.begin():
        r = s.get(Shown, shown_id)
        if r is None:
            return None
        r.hidden, r.judged_at = hide, utcnow()
        m = s.scalar(select(Message).where(  # (a number given again to another message is not this one)
            Message.id == r.message_id, Message.created_at == r.sent_at, Message.sender_id == r.sender_id))  # fmt: skip
        if m is None:
            return None
        m.hidden = hide
        return m.conversation_id


def waiting(db: Any, judge_id: int, may: Callable[[int], bool] | None = None) -> int:
    """How many wait for this moderator: none is shown what concerns themselves (``may``: as in ``shown``)."""
    with db.session() as s:
        return int(s.scalar(select(func.count()).select_from(Shown).where(Shown.judged_at.is_(None), _theirs(s, judge_id, may))) or 0)


def drop_shown(s: Any, which: Any) -> int:
    ids = list(s.scalars(select(Shown.id).where(which)))
    s.execute(delete(ShownLine).where(ShownLine.shown_id.in_(ids)))
    s.execute(delete(Shown).where(Shown.id.in_(ids)))
    return len(ids)


def drop_judged(db: Any, days: int, now: datetime | None = None) -> int:
    """The copies the moderators judged more than ``days`` ago, deleted; how many."""
    with db.session() as s, s.begin():
        return drop_shown(s, Shown.judged_at < (now or utcnow()) - timedelta(days=days))
