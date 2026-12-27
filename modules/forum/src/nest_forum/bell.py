"""The forum's part of the site's bell (``bell.rows``, ``bell.count``, ``bell.seen``; their shapes are in the README of meetings).

The rows are the member's notices (nest_forum.notify), made anew at each showing for who reads: a notice whose post is hidden or gone,
of somebody they blocked or in a place they may not read now is no row and is not counted, and the words shown are read from
the post itself. Seen here is seen on the forum's own page, and the other way round: it is the same mark."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from string import Formatter
from typing import Any

from sqlalchemy import func, select

from nest_forum import notify, places, quoting, signs
from nest_forum.models import Board, Post, Thanks, Topic, utcnow

SAID = {
    "reply": "{who} replied in {topic}",
    "topic": "{who} began {topic}",
    "quote": "{who} quoted you: “{words}”",
    "mention": "{who} named you: “{words}”",
}
WORDLESS = {"quote": "{who} quoted you in {topic}", "mention": "{who} named you in {topic}"}  # (a post of pictures alone)


def answer(host: Any) -> None:
    db = host.bound("nest.db")

    def rows(ask: dict[str, Any]) -> list[dict[str, Any]]:
        ask, limit = {**ask, "memo": {} if ask.get("memo") is None else ask["memo"]}, int(ask.get("limit") or 30)
        found = [*_notices(host, db, ask, limit), *_signs(host, db, ask)]
        return sorted(found, key=lambda r: r["at"], reverse=True)[:limit]

    def count(ask: dict[str, Any]) -> int:
        return notify.unread_count(db, ask["user"].id, *_apart(host, db, ask), shown=True)

    def seen(ask: dict[str, Any]) -> None:
        notify.mark_read(db, ask["user"].id, until=min(ask["at"], utcnow()))

    host.answer("bell.rows", rows)
    host.answer("bell.count", count)
    host.answer("bell.seen", seen)


def _apart(host: Any, db: Any, ask: dict[str, Any]) -> tuple[frozenset[int], frozenset[int]]:
    """The boards this member may not read now, and whom they blocked."""
    memo = ask.get("memo")
    return places.shut(host, db, ask["user"], memo), places.blocked(host, ask["user"].id, memo)


def _parts(sentence: str, **said: tuple[str, str]) -> list[dict[str, str]]:
    out = []
    for words, place, _spec, _conv in Formatter().parse(sentence):
        if words:
            out.append({"text": words, "as": ""})
        if place in said:
            out.append({"text": said[place][0], "as": said[place][1]})
    return out


def _notices(host: Any, db: Any, ask: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    from nest_forum import web  # noqa: PLC0415 - which names the authors of the pages too

    without, blocked = _apart(host, db, ask)
    found = notify.notices(db, ask["user"].id, limit, without=without, blocked=blocked)
    if not found:
        return []
    words = host.translator(ask.get("language") or host.default_language)
    _ = words.scoped("forum")[0]
    with db.session() as s:
        boards = {b.id: b for b in s.scalars(select(Board).where(Board.id.in_({t.board_id for _n, _p, t in found})))}
    account = host.state["public_names"] == "account"
    names: dict[tuple[bool, int], str] = {}
    for public in (True, False):  # on a board with a scope, as the application knows its people
        ids = {n.actor_id for n, _p, t in found if n.kind != "step" and n.actor_id and (boards[t.board_id].scope is None) is public}
        if ids:
            named = web.named_as(host, db, list(ids), account=public and account, nameless=words("A player"))
            names |= {(public, uid): u.label for uid, u in named.items()}
    out = []
    for n, p, t in found:
        b = boards[t.board_id]
        public = b.scope is None
        topic = (t.title, "title")
        if n.kind == "step":  # (what a topic is about came to it, whoever did it: "a module:Its word")
            module, _sep, word = n.what.partition(":")
            sentence, by = [{"text": topic[0], "as": topic[1]}, {"text": f": {words.scoped(module)[0](word)}", "as": ""}], None
        elif n.kind in SAID:
            who = (names.get((public, n.actor_id)) or _("Someone"), "who")
            said = quoting.first_words(p, faces=bool(host.state["smileys"])) if n.kind in WORDLESS else ""
            sentence = _parts(_(WORDLESS[n.kind] if n.kind in WORDLESS and not said else SAID[n.kind]), who=who, topic=topic, words=(said, "words"))
            by = n.actor_id if public and account and (public, n.actor_id) in names else None  # (an icon would tell whose a character is)
        else:
            continue
        out.append({"at": n.created_at, "kind": f"forum.{n.kind}", "parts": sentence, "href": f"{host.state['base']}/p/{p.id}", "new": not n.read,
                    "where": words.about("board", b.title, b.title), "by": by, "quiet": False})
    return out


def _signs(host: Any, db: Any, ask: dict[str, Any]) -> list[dict[str, Any]]:
    """One soft line: how many signs were put yesterday, by the site's clock, under what this member wrote. It leads to the latest of them."""
    if not signs.offered(host.state["signs"]):
        return []
    without, blocked = _apart(host, db, ask)
    zone = getattr(host._nest, "timezone", None) or UTC  # noqa: SLF001 - a module has no other way to the site's zone without a request
    today = datetime.now(zone).date()
    start, end = (datetime.combine(day, time(), zone).astimezone(UTC).replace(tzinfo=None) for day in (today - timedelta(days=1), today))
    put = (
        select(Thanks.post_id, Thanks.at, func.count().over()).join(Post, Post.id == Thanks.post_id).join(Topic, Topic.id == Post.topic_id)
        .where(Post.author_id == ask["user"].id, Thanks.at >= start, Thanks.at < end, Thanks.sign.in_(list(signs.NAMES)), Post.hidden.is_(False), Topic.hidden.is_(False),
               Topic.board_id.not_in(list(without) or [-1]), Thanks.user_id.not_in(list(blocked) or [-1]))
        .order_by(Thanks.at.desc(), Thanks.post_id.desc()).limit(1)
    )
    with db.session() as s:
        last = s.execute(put).first()
    if last is None:
        return []
    post_id, at, n = last
    words = host.translator(ask.get("language") or host.default_language).scoped("forum")
    said = words[1]("{n} reaction to your posts yesterday", "{n} reactions to your posts yesterday", n)
    return [{"at": at, "kind": "forum.signs", "parts": [{"text": said, "as": ""}], "href": f"{host.state['base']}/p/{post_id}", "new": False,
             "where": words[0]("Forum"), "by": None, "quiet": True}]
