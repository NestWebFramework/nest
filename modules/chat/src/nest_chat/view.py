"""A room's lines as each reader sees them: what a message answers, the signs under it, that it was corrected, and what
the reader may do about it. Asked for a whole page at once, in as many queries for fifty lines as for one.

    lines(db, service.history(db, room, user_id=me), user_id=me, limits=limits)     # a page, for its reader

Where one message is told to many open pages, ``facts`` reads it once, for nobody in particular, and ``seen_by`` makes each
reader's line of it without asking the database again (whom each reader blocked, the caller knows):

    fact = facts(db, [m])[0]                                                         # never sent to a page as it is
    for page in pages: page.tell(seen_by(fact, user_id=page.user_id, blocked=page.blocked, limits=limits))

No words are kept twice: what an answer quotes is read at each showing, as it is then, or is not shown.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

from nest_db import Database
from sqlalchemy import select

from nest.text import clip
from nest_chat.models import ChatMessage, ChatSign, utcnow
from nest_chat.service import SHOWN, Limits, as_dict, blocked, history, message

QUOTED = 90  # characters of what an answer quotes
THERE, GONE, BLOCKED = "there", "gone", "blocked"  # what became of it, for this reader


def _iso(at: datetime | None) -> str:
    return at.isoformat(timespec="seconds") + "Z" if at is not None else ""


def cut(body: str, most: int = QUOTED) -> str:
    """The first words, on one line."""
    text = " ".join(body[: most * 8].split())
    return text if len(text) <= most and len(body) <= most * 8 else f"{clip(text, most - 1).rstrip()}…"


def facts(db: Database, said: Iterable[dict[str, Any] | int], *, words: Callable[[str], str] = str) -> list[dict[str, Any]]:
    """What is to be known of these messages (as ``service.as_dict`` gives them, with whatever the caller put beside; or their
    numbers), whoever reads them; those hidden or deleted by now are left out. For the server alone (plain values, so that
    one worker may tell another): ``account`` and ``given`` say who is behind them. ``words``: what becomes of a message's text before
    its first words are cut, where they are quoted (``nest.text.smileys``); ``body`` is as it was typed."""
    said = list(said)
    numbers = [m if isinstance(m, int) else m["id"] for m in said]
    with db.session() as s:
        # (the message before its signs: a line may be newer than its version says, never older)
        rows = {m.id: m for m in s.scalars(select(ChatMessage).where(ChatMessage.id.in_(numbers), *SHOWN))}
        asked = {m.reply_to for m in rows.values() if m.reply_to is not None}
        quoted = {m.id: m for m in s.scalars(select(ChatMessage).where(ChatMessage.id.in_(asked), *SHOWN))} if asked else {}
        given: dict[int, list[list[Any]]] = {}
        for x in s.scalars(select(ChatSign).where(ChatSign.message_id.in_(list(rows))).order_by(ChatSign.created_at, ChatSign.user_id)):
            given.setdefault(x.message_id, []).append([x.sign, x.user_id, x.speaker])
        out = []
        for number, m in zip(numbers, said, strict=True):
            if (row := rows.get(number)) is None:
                continue
            out.append(
                {
                    **as_dict(row),
                    **({} if isinstance(m, int) else m),
                    "body": row.body,
                    "v": row.version,
                    "edited_at": _iso(row.edited_at),
                    "first": row.first,
                    "account": row.user_id,
                    "quote": _quote(row, quoted.get(row.reply_to or 0), words),
                    "given": given.get(number, []),
                }
            )
        return out


def _quote(m: ChatMessage, original: ChatMessage | None, words: Callable[[str], str]) -> dict[str, Any] | None:
    if m.reply_to is None:
        return None
    if original is None or original.room != m.room:  # deleted, hidden, past its days: which of them is not said
        return {"id": m.reply_to, "state": GONE}
    return {
        "id": original.id, "state": THERE, "v": original.version, "speaker": original.speaker, "name": original.name,
        "text": cut(words(original.body)), "edited": original.edited_at is not None, "account": original.user_id,
    }  # fmt: skip


def offered(limits: Limits, first: bool) -> tuple[str, ...]:
    """The signs one may put under a message; under somebody's first, those kept for it."""
    return tuple(x for x in limits.signs if x in limits.first_signs) if first and limits.first_signs else limits.signs


def seen_by(
    fact: dict[str, Any],
    *,
    user_id: int | None,
    blocked: Collection[str],
    limits: Limits,
    write: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """One of ``facts`` as this reader sees it (None: a visitor), without who is behind it. ``write``: whether they may write
    in the room now (not muted). Added to the message:

    - ``v``: a whole number, greater after each change of its words or signs; ``edited_at`` ("" when never); ``first``; ``mine``;
    - ``quote``: None, or ``{id, state}`` and, where the state is "there", ``v, speaker, name, text, edited, mine``;
    - ``signs``: ``[{sign, n, mine}]``, in the setting's order, without those of whom the reader blocked;
    - ``may``: ``{reply, signs: [those offered], edit_until: "" or a time, delete}``.
    """
    line = {k: v for k, v in fact.items() if k not in ("account", "given")}
    mine = user_id is not None and fact["account"] == user_id
    quote = fact["quote"]
    if quote is not None and quote["state"] == THERE:
        if quote["speaker"] in blocked:
            quote = {"id": quote["id"], "state": BLOCKED}
        else:
            theirs = quote["account"]
            quote = {k: v for k, v in quote.items() if k != "account"} | {"mine": user_id is not None and theirs == user_id}
    counted = [(sign, who) for sign, who, speaker in fact["given"] if speaker not in blocked]
    signs = [
        {"sign": x, "n": n, "mine": user_id is not None and (x, user_id) in counted}
        for x in limits.signs
        if (n := sum(sign == x for sign, _who in counted))
    ]
    write, until = write and user_id is not None, ""
    if mine and write and limits.edit_minutes > 0:
        ends = datetime.fromisoformat(fact["at"].removesuffix("Z")) + timedelta(minutes=limits.edit_minutes)
        until = _iso(ends) if ends > (now or utcnow()) else ""
    may = {
        "reply": write and limits.replies,
        "signs": list(offered(limits, fact["first"])) if write and not mine else [],
        "edit_until": until,
        "delete": mine and limits.delete_own,
    }
    return {**line, "mine": mine, "quote": quote, "signs": signs, "may": may}


def lines(
    db: Database,
    said: Iterable[dict[str, Any] | int],
    *,
    user_id: int | None,
    limits: Limits,
    write: bool = True,
    words: Callable[[str], str] = str,
) -> list[dict[str, Any]]:
    """These messages for one reader (see ``seen_by``), without those of whom they blocked. ``words``: see ``facts``."""
    refused = blocked(db, user_id) if user_id is not None else set()
    found = [x for x in facts(db, said, words=words) if x["speaker"] not in refused]
    return [seen_by(x, user_id=user_id, blocked=refused, limits=limits, write=write) for x in found]


def around(db: Database, room: str, message_id: int, *, limit: int = 50, user_id: int | None = None) -> dict[str, Any] | None:
    """The room opened around a message: ``{messages, older, newer}``, the last two saying whether there are more on that side.
    None when the message is not there for this reader."""
    m = message(db, room, message_id)
    if m is None or (user_id is not None and m.speaker in blocked(db, user_id)):
        return None
    each = max(1, min(limit, 199) // 2)
    before = history(db, room, before=m.id, limit=each + 1, user_id=user_id)
    after = history(db, room, after=m.id, limit=each + 1, user_id=user_id)
    return {
        "messages": [*before[-each:], as_dict(m), *after[:each]],
        "older": len(before) > each,
        "newer": len(after) > each,
    }


def signers(db: Database, message_id: int, *, user_id: int, signs: Sequence[str]) -> list[dict[str, str]]:
    """Who put which sign under a message, for a member who may read the room (the caller has asked): ``{sign, speaker, name}``,
    by sign, each in the order they came; without whom the reader blocked, so that the names are as many as the numbers say."""
    refused = blocked(db, user_id)
    with db.session() as s:
        rows = s.scalars(select(ChatSign).where(ChatSign.message_id == message_id).order_by(ChatSign.created_at, ChatSign.user_id))
        found = [{"sign": x.sign, "speaker": x.speaker, "name": x.name} for x in rows if x.speaker not in refused and x.sign in signs]
    return sorted(found, key=lambda x: list(signs).index(x["sign"]))
