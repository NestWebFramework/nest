"""The hub's part of the site's bell (``bell.rows``, ``bell.count``, ``bell.seen``; their shapes are in the README of meetings).

    told = bell.answered(db, m["id"], room.key, 7, by=12)          # m answers a message of account 7
    told = bell.named(db, m["id"], room.key, [7, 9], by=12)        # it has the names of these accounts

Both keep only that it happened (HubNotice). What the bell shows is made anew at each showing, for who reads: a message
deleted, hidden, of somebody they blocked, or in a room they may not read now is no row and is not counted, and the name and the words
are those it has now. The reactions received are not kept as notices: one soft line says how many came since the last look."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from datetime import datetime, timedelta
from string import Formatter
from typing import Any
from weakref import WeakKeyDictionary

from nest_auth import ONE, move_rows
from nest_chat import ChatBlock, ChatMessage, ChatSign
from nest_chat import service as chat
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from nest_hub.models import HubLook, HubNotice, utcnow
from nest_hub.rooms import PREFIX, called, gate

DAYS = 30  # a notice is kept, at most
ANSWER, NAME = "answer", "name"
UNNAMED = "unnamed"  # told of their name in it, which a correction took out since: no row in the bell, and not told anew by the next one
SAID = {ANSWER: "{who} answered you: “{words}”", NAME: "{who} named you: “{words}”"}


# --- that it happened -----------------------------------------------------------------------------


def named(db: Any, message_id: int, room: str, user_ids: Iterable[int], by: int) -> list[int]:
    """These accounts have their name in a message of ``by`` (an account's number) in this room (its key, or its slug). Whether they
    may read the room, the caller has asked. The one who wrote is not told of themselves, nor one who blocked them, nor anybody
    twice of one message. The accounts told now."""
    return _tell(db, message_id, room, user_ids, by, NAME)


def answered(db: Any, message_id: int, room: str, user_id: int | None, by: int) -> bool:
    """A message of ``by`` answers one of this account's. Where it has their name too, it is one row, of an answer."""
    return bool(_tell(db, message_id, room, [user_id] if user_id else [], by, ANSWER))


def _tell(db: Any, message_id: int, room: str, user_ids: Iterable[int], by: int, kind: str) -> list[int]:
    ids = {int(i) for i in user_ids if i} - {int(by)}
    if not ids:
        return []
    try:
        new = _write(db, message_id, room, ids, by, kind)
    except IntegrityError:  # the same one told by another worker meanwhile: it is there now
        new = _write(db, message_id, room, ids, by, kind)
    if new and (ring := _ring.get(db)) is not None:
        ring(new)
    return new


def _write(db: Any, message_id: int, room: str, ids: Collection[int], by: int, kind: str) -> list[int]:
    key = PREFIX + str(room).removeprefix(PREFIX)
    with db.session() as s, s.begin():
        if s.scalar(select(ChatMessage.id).where(ChatMessage.id == message_id, ChatMessage.room == key, *chat.SHOWN)) is None:
            return []
        refused = set(s.scalars(select(ChatBlock.user_id).where(ChatBlock.speaker == f"u{int(by)}", ChatBlock.user_id.in_(ids))))
        had = {n.user_id: n for n in s.scalars(select(HubNotice).where(HubNotice.message_id == message_id, HubNotice.user_id.in_(ids)))}
        for n in had.values():
            n.kind = kind if kind == ANSWER or n.kind == UNNAMED else n.kind
        new = sorted(set(ids) - refused - had.keys())
        s.add_all(HubNotice(user_id=i, message_id=message_id, kind=kind, at=utcnow()) for i in new)
        return new


def corrected(db: Any, message_id: int, still: Collection[int]) -> None:
    """A message was corrected: only these accounts have their name in it now. The others are told of it no more; that they were
    is kept, so that a message corrected over and over tells nobody twice, and no more members than it may."""
    with db.session() as s, s.begin():
        its = update(HubNotice).where(HubNotice.message_id == message_id, HubNotice.kind == NAME, HubNotice.user_id.not_in(list(still)))
        s.execute(its.values(kind=UNNAMED).execution_options(synchronize_session=False))


def gone(db: Any, ids: Collection[int]) -> None:
    """These messages were deleted: nobody is told of them any more."""
    some = list(ids)
    with db.session() as s, s.begin():
        for at in range(0, len(some), 500):
            s.execute(delete(HubNotice).where(HubNotice.message_id.in_(some[at : at + 500])))


def tidy(db: Any, now: datetime | None = None) -> int:
    """The notices older than DAYS go, and those whose message is gone (past its room's days). How many went."""
    there = select(ChatMessage.id).where(ChatMessage.gone_at.is_(None))
    with db.session() as s, s.begin():
        old = or_(HubNotice.at < (now or utcnow()) - timedelta(days=DAYS), HubNotice.message_id.not_in(there))
        return s.execute(delete(HubNotice).where(old).execution_options(synchronize_session=False)).rowcount


# --- an account's end, its copy, two made one -----------------------------------------------------


def forget(db: Any, user_id: int) -> None:
    with db.session() as s, s.begin():
        for table in (HubNotice, HubLook):
            s.execute(delete(table).where(table.user_id == user_id))


def join(s: Any, old: int, new: int) -> None:
    """account.join, in its session: what either was told; not of what is now their own."""
    s.execute(delete(HubNotice).where(HubNotice.user_id.in_([old, new]), HubNotice.kind == UNNAMED).execution_options(synchronize_session=False))
    move_rows(s, HubNotice.user_id, old, new, HubNotice.message_id)
    move_rows(s, HubLook.user_id, old, new, ONE, later=HubLook.seen_at)
    own = select(ChatMessage.id).where(ChatMessage.user_id.in_([old, new]))
    s.execute(delete(HubNotice).where(HubNotice.user_id == new, HubNotice.message_id.in_(own)).execution_options(synchronize_session=False))


def export(db: Any, user_id: int) -> dict[str, Any]:
    """account.export: that they were told, of which message and when; never its words, nor whose it is."""
    with db.session() as s:
        rows = s.scalars(select(HubNotice).where(HubNotice.user_id == user_id).order_by(HubNotice.at, HubNotice.message_id)).all()
        seen = s.scalar(select(HubLook.seen_at).where(HubLook.user_id == user_id))
        out: dict[str, Any] = {}
        if rows:
            out["told_of"] = [{"message": n.message_id, "why": n.kind, "at": _iso(n.at)} for n in rows]
        if seen:
            out["bell_seen_until"] = _iso(seen)
        return out


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="seconds") + "Z"


# --- what the bell asks ---------------------------------------------------------------------------


_ring: WeakKeyDictionary[Any, Callable[[list[int]], None]] = WeakKeyDictionary()  # an application's database: how its open pages are told


def answer(host: Any, db: Any, ring: Callable[[list[int]], None] = lambda _users: None) -> None:
    """The three questions answered for this application. ``ring``: tells the open pages of these accounts that something is new."""
    state = host.state
    _ring[db] = ring

    def readable(ask: dict[str, Any]) -> dict[str, Any]:
        """The rooms this member may read now, by their keys in the chat."""
        memo = ask.get("memo")
        memo = {} if memo is None else memo
        return {r.key: r for r in state["rooms"].values() if gate(host, r, ask["user"], memo).read}

    def rows(ask: dict[str, Any]) -> list[dict[str, Any]]:
        there, user_id, limit = readable(ask), ask["user"].id, max(0, int(ask.get("limit") or 30))
        if not there:
            return []
        lang = ask.get("language") or host.default_language
        _, ngettext = host.translator(lang).scoped("hub")
        with db.session() as s:
            seen = _seen(s, user_id)
            found = s.execute(
                _notices(user_id, there).with_only_columns(HubNotice.kind, HubNotice.at, ChatMessage)
                .order_by(HubNotice.at.desc(), HubNotice.message_id.desc()).limit(limit)
            ).all()  # fmt: skip
            signs = _signs(s, user_id, there, state["limits"]().signs, seen)

        def place(m: Any) -> str:
            return called(state["spaces"], there[m], lambda text: state["say"](text, lang))[1]

        names = state["names"](None, sorted({m.user_id for _kind, _at, m in found if m.user_id}))
        out = []
        for kind, at, m in found:
            said = {"who": (names.get(m.user_id) or m.name, "who"), "words": (state["cut"](m.body), "words")}
            out.append(_row(at, f"hub.{kind}", _parts(_(SAID[kind]), said), _href(state, m.room, m.id), at > seen, place(m.room), m.user_id))
        if signs is not None:
            n, at, number, room, alone = signs
            said = ngettext("{n} reaction to your messages", "{n} reactions to your messages", n)
            out.append(_row(at, "hub.signs", [{"text": said, "as": ""}], _href(state, room, number), False, place(room) if alone else "", None, quiet=True))
        return sorted(out, key=lambda r: r["at"], reverse=True)[:limit]

    def count(ask: dict[str, Any]) -> int:
        there, user_id = readable(ask), ask["user"].id
        if not there:
            return 0
        with db.session() as s:
            new = _notices(user_id, there).where(HubNotice.at > _seen(s, user_id))
            return int(s.scalar(select(func.count()).select_from(new.subquery())) or 0)

    host.answer("bell.rows", rows)
    host.answer("bell.count", count)
    host.answer("bell.seen", lambda ask: look(db, ask["user"].id, ask["at"]))


def look(db: Any, user_id: int, at: datetime) -> None:
    """What happened until ``at`` is no longer new to them; one in the future counts as now, one before the last look as nothing."""
    at = min(at, utcnow())
    for _turn in range(2):
        try:
            with db.session() as s, s.begin():
                its = update(HubLook).where(HubLook.user_id == user_id)
                if s.scalar(select(HubLook.user_id).where(HubLook.user_id == user_id)) is None:
                    s.add(HubLook(user_id=user_id, seen_at=at))
                else:
                    s.execute(its.where(HubLook.seen_at < at).values(seen_at=at))
            return
        except IntegrityError:  # another page of theirs was first: it is there now
            continue


def _seen(s: Any, user_id: int) -> datetime:
    """Until when they have seen it; for one who never looked, all that is kept is new."""
    return s.scalar(select(HubLook.seen_at).where(HubLook.user_id == user_id)) or datetime(1970, 1, 1)


def _whom_not(user_id: int) -> Any:
    return select(ChatBlock.speaker).where(ChatBlock.user_id == user_id)


def _notices(user_id: int, there: Collection[str]) -> Any:
    """Their notices that may be shown to them now. (A number given again by the database is another message, younger than the notice.)"""
    return (
        select(HubNotice.message_id).select_from(HubNotice)
        .join(ChatMessage, ChatMessage.id == HubNotice.message_id)
        .where(
            HubNotice.user_id == user_id, HubNotice.kind != UNNAMED, HubNotice.at > utcnow() - timedelta(days=DAYS), ChatMessage.created_at <= HubNotice.at, *chat.SHOWN,
            ChatMessage.room.in_(list(there)), ChatMessage.user_id.is_distinct_from(user_id), ChatMessage.speaker.not_in(_whom_not(user_id)),
        )
    )  # fmt: skip


def _signs(s: Any, user_id: int, there: Collection[str], signs: Collection[str], seen: datetime) -> Any:
    """How many reactions their messages got since: (how many, when the latest, under which message, in which room, whether all in that one)."""
    if not signs:
        return None
    since = max(seen, utcnow() - timedelta(days=DAYS))
    every = func.count().over(), func.min(ChatMessage.room).over(), func.max(ChatMessage.room).over()
    row = s.execute(
        select(ChatSign.created_at, ChatMessage.id, ChatMessage.room, *every).join(ChatMessage, ChatMessage.id == ChatSign.message_id)
        .where(ChatMessage.user_id == user_id, *chat.SHOWN, ChatMessage.room.in_(list(there)), ChatSign.created_at > since, ChatSign.sign.in_(list(signs)),
               ChatSign.user_id != user_id, ChatSign.speaker.not_in(_whom_not(user_id)))
        .order_by(ChatSign.created_at.desc(), ChatSign.message_id.desc()).limit(1)
    ).first()  # fmt: skip
    if row is None:
        return None
    at, number, room, n, first, last = row
    return n, at, number, room, first == last


def _href(state: Any, key: str, number: int) -> str:
    return f"{state['base']}/{key.removeprefix(PREFIX)}?around={number}#m-{number}"


def _parts(sentence: str, said: dict[str, tuple[str, str]]) -> list[dict[str, str]]:
    out = []
    for words, place, _spec, _conv in Formatter().parse(sentence):
        if words:
            out.append({"text": words, "as": ""})
        if place in said:
            out.append({"text": said[place][0], "as": said[place][1]})
    return out


def _row(at: datetime, kind: str, parts: list[dict[str, str]], href: str, new: bool, where: str, by: int | None, *, quiet: bool = False) -> dict[str, Any]:
    return {"at": at, "kind": kind, "parts": parts, "href": href, "new": new, "where": where, "by": by, "quiet": quiet}
