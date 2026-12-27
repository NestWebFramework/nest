"""The signs members put under a post (the setting ``signs``; none: thanks alone, as nest_forum.community has them).

One a member under a post: another takes its place, the same again takes it back. Numbers are for whoever reads the post,
names (``who``) for the accounts among them; both without those the reader blocked. They are kept with the thanks:
one given where names are not shown (``UNNAMED``: before there were signs, or in support of a topic) stays a number for good,
and nobody's total is ever counted."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from nest_forum.models import UNNAMED, Post, Thanks, utcnow
from nest_forum.service import ForumError

NAMES = {"like": "I like it", "thanks": "Thanks", "laugh": "I laughed", "bravo": "Bravo", "wonder": "It surprises me"}
AT_FIRST = ("like", "thanks", "bravo")  # the ones under somebody's first post: none that could be taken for mockery


@dataclass
class Under:
    """The signs under one post, as one reader sees them."""

    n: dict[str, int] = field(default_factory=dict)  # how many of each, in the site's order
    unnamed: int = 0  # the older thanks
    mine: str = ""
    may: tuple[str, ...] = ()  # those this reader may put; none: not here, or not they
    back: bool = False  # they may put none now, and take theirs back all the same


def offered(text: Any) -> tuple[str, ...]:
    """The setting's signs ("like thanks bravo"), those there are."""
    return tuple(k for k in dict.fromkeys(re.split(r"[\s,]+", str(text or "").lower())) if k in NAMES)


def first_posts(db: Any, authors: Collection[int]) -> set[int]:
    """Of each of these members, the first post they wrote in the forum."""
    with db.session() as s:
        return set(s.scalars(select(func.min(Post.id)).where(Post.author_id.in_({a for a in authors if a} or {-1})).group_by(Post.author_id)))


def of(db: Any, rows: Collection[Post], known: Collection[str], user_id: int | None, *, blocked: Collection[int] = (), may: bool = False) -> dict[int, Under]:
    """The signs under these posts. ``may``: whether this reader may put any here (their own posts apart); one kept from writing
    may still take theirs back."""
    out = {p.id: Under() for p in rows}
    if not out:
        return out
    counts: dict[int, dict[str, int]] = {}
    with db.session() as s:
        q = select(Thanks.post_id, Thanks.sign, func.count()).where(Thanks.post_id.in_(list(out)))
        if blocked:
            q = q.where(Thanks.user_id.not_in(list(blocked)))
        for post_id, sign, n in s.execute(q.group_by(Thanks.post_id, Thanks.sign)):
            counts.setdefault(post_id, {})[sign] = n
        mine = dict(s.execute(select(Thanks.post_id, Thanks.sign).where(Thanks.post_id.in_(list(out)), Thanks.user_id == user_id)).all()) if user_id else {}
    first = first_posts(db, {p.author_id for p in rows}) if may else set()
    for p in rows:
        u, had = out[p.id], counts.get(p.id, {})
        u.n = {k: had[k] for k in NAMES if had.get(k)}  # one no longer offered still counts
        u.unnamed = had.get(UNNAMED, 0)
        u.mine = mine.get(p.id, "") if mine.get(p.id) != UNNAMED else ""
        u.back = bool(u.mine and not may)
        if may and p.author_id != user_id:
            u.may = tuple(k for k in known if p.id not in first or k in AT_FIRST)
    return out


def put(db: Any, post_id: int, user_id: int, sign: str, known: Collection[str]) -> str:
    """A member's sign under a post; the one there now ("": taken back)."""
    try:
        return _put(db, post_id, user_id, sign, known)
    except (IntegrityError, StaleDataError):  # pressed twice at once: theirs is there by now, or gone; this one is what they want
        return _put(db, post_id, user_id, sign, known, again=False)


def take_back(db: Any, post_id: int, user_id: int, sign: str) -> bool:
    """A member's sign taken back, if it is this one that stands there."""
    with db.session() as s, s.begin():
        return bool(s.execute(delete(Thanks).where(Thanks.post_id == post_id, Thanks.user_id == user_id, Thanks.sign == sign, Thanks.sign != UNNAMED)).rowcount)


def _put(db: Any, post_id: int, user_id: int, sign: str, known: Collection[str], again: bool = True) -> str:
    with db.session() as s, s.begin():
        p = s.get(Post, post_id)
        if p is None or p.author_id == user_id:
            raise ForumError("Not one's own post.")
        row = s.get(Thanks, (post_id, user_id))
        if row is not None and row.sign == sign and again:
            s.delete(row)
            return ""
        first = s.scalar(select(func.min(Post.id)).where(Post.author_id == p.author_id)) if p.author_id else None
        if sign not in known or (first == post_id and sign not in AT_FIRST):
            raise ForumError("No such sign.")
        if row is None:
            s.add(Thanks(post_id=post_id, user_id=user_id, sign=sign, at=utcnow()))
        else:
            row.sign, row.at = sign, utcnow()
        return sign


def who(db: Any, post_id: int, blocked: Collection[int] = ()) -> tuple[list[tuple[str, int]], int]:
    """(the sign, the member) of each, those of one sign together; and how many are without a name."""
    with db.session() as s:
        rows = [(sign, uid) for uid, sign in s.execute(
            select(Thanks.user_id, Thanks.sign).where(Thanks.post_id == post_id).order_by(Thanks.user_id)) if uid not in blocked]
    order = [*NAMES, UNNAMED]
    named = sorted((r for r in rows if r[0] in NAMES), key=lambda r: order.index(r[0]))
    return named, sum(sign == UNNAMED for sign, _uid in rows)
