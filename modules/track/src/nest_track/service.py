"""What is kept of a thing's life (see models), apart from who may do it. A thing: ``kind``, ``item``.

    service.move(db, "proposals", 14, "accepted", by=user.id, note="With the next version.")
    service.life(("proposed", "accepted", "released"), service.history(db, "proposals", 14))
    service.support(db, "proposals", 14, user.id)
    service.supporters(db, "proposals", [14, 15], user.id)   # ({14: 38, 15: 2}, {14})
    service.join(db, "proposals", 15, 14)                    # 15 is the same as 14
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Collection, Iterable
from datetime import datetime
from typing import Any

from nest_auth import move_rows
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from nest_track.models import Joined, Link, Step, Support, Tag, Tagged, utcnow

NOTE_MOST, TITLE_MOST, TAGS_MOST = 1000, 40, 40


class TrackError(ValueError):
    def __init__(self, message: str, **params: object):
        self.message, self.params = message, params
        super().__init__(message.format(**params) if params else message)


# --- the steps ---------------------------------------------------------------------------------


def move(db: Any, kind: str, item: int, step: str, *, by: int | None = None, note: str = "", version: str = "",
         at: datetime | None = None) -> Step | None:
    """It comes to a step; None when it is there already (with the same version and nothing new said)."""
    note = "\n".join(" ".join(line.split()) for line in str(note or "").strip().splitlines())[:NOTE_MOST]
    version = " ".join(str(version or "").split())[:80]
    with db.session() as s, s.begin():
        last = s.scalar(select(Step).where(Step.kind == kind, Step.item == item).order_by(Step.id.desc()).limit(1))
        if last is not None and last.step == step and last.version == version and note in ("", last.note):
            return None
        row = Step(kind=kind, item=item, step=step, by_id=by, note=note, version=version, at=at or utcnow())
        s.add(row)
        s.flush()
        s.expunge(row)
        return row


def hush(db: Any, kind: str, item: int) -> None:
    """The words said at its steps deleted (it was taken back); the steps and their days stay."""
    with db.session() as s, s.begin():
        s.execute(update(Step).where(Step.kind == kind, Step.item == item).values(note=""))


def history(db: Any, kind: str, item: int) -> list[Step]:
    """Its steps, in the order it came to them."""
    return histories(db, kind, [item]).get(item, [])


def histories(db: Any, kind: str, items: Collection[int]) -> dict[int, list[Step]]:
    out: dict[int, list[Step]] = {}
    if items:
        with db.session() as s:
            for row in s.scalars(select(Step).where(Step.kind == kind, Step.item.in_(list(items))).order_by(Step.id)):
                out.setdefault(row.item, []).append(row)
    return out


def life(steps: Collection[str], rows: list[Step], *, last: Collection[str] = ()) -> list[dict[str, Any]]:
    """The way as it is drawn: every step of ``steps`` in order, each {key, state, at, note, version}: ``done``, ``now``
    or ``todo``. Where it is now is ``done`` too when it is an end (``last``; if none is said, the last of ``steps``). A
    step outside ``steps`` ("not now") where it is now stands at the end as ``aside``, after those it had reached."""
    steps, ends = list(steps), set(last) or set(list(steps)[-1:])
    now = rows[-1] if rows else None
    reached = [steps.index(r.step) for r in rows if r.step in steps]
    aside = now is not None and now.step not in steps
    at = (reached[-1] if reached else -1) if aside or not reached else steps.index(now.step)
    known = {r.step: r for r in rows}  # the latest time it came to each
    out = []
    for i, key in enumerate(steps):
        state = "todo" if i > at else "done" if i < at or aside or key in ends else "now"
        r = known.get(key) if i <= at else None
        out.append({"key": key, "state": state, "at": r.at if r else None, "note": r.note if r else "", "version": r.version if r else ""})
    if aside:
        out.append({"key": now.step, "state": "aside", "at": now.at, "note": now.note, "version": now.version})
    return out


# --- those who support it ------------------------------------------------------------------------


def _one(s: Any, kind: str, item: int) -> int:
    return s.scalar(select(Joined.into).where(Joined.kind == kind, Joined.item == item)) or item


def support(db: Any, kind: str, item: int, user_id: int, on: bool = True) -> None:
    """A member supports it (once, however often pressed), or no longer does. Of a joined one: the one it was joined to."""
    with db.session() as s, s.begin():
        item = _one(s, kind, item)
        group = [item, *s.scalars(select(Joined.item).where(Joined.kind == kind, Joined.into == item))]
        mine = (Support.kind == kind, Support.item.in_(group), Support.user_id == user_id)
        if not on:
            s.execute(delete(Support).where(*mine))
            return
        if s.scalar(select(func.count()).select_from(Support).where(*mine)):
            return
    with contextlib.suppress(IntegrityError), db.session() as s, s.begin():  # pressed twice at once: it is there
        s.add(Support(kind=kind, item=item, user_id=user_id))


def supporters(db: Any, kind: str, items: Collection[int], user_id: int | None = None) -> tuple[dict[int, int], set[int]]:
    """How many support each, those of its duplicates with them and each once; and which of them this member does."""
    if not items:
        return {}, set()
    whose = func.coalesce(Joined.into, Support.item)
    q = select(whose, Support.user_id).select_from(Support).outerjoin(Joined, (Joined.kind == Support.kind) & (Joined.item == Support.item))
    q = q.where(Support.kind == kind, whose.in_(list(items))).distinct()
    with db.session() as s:
        pairs = q.subquery()
        counts = dict(s.execute(select(pairs.c[0], func.count()).group_by(pairs.c[0])).all())
        mine = set(s.scalars(select(pairs.c[0]).where(pairs.c[1] == user_id))) if user_id else set()
    return counts, mine


def support_count(kind: str, item: Any) -> Any:
    """How many support the thing whose number is the column ``item``: to order a list by."""
    whose = func.coalesce(Joined.into, Support.item)
    return (
        select(func.count(Support.user_id.distinct())).select_from(Support)
        .outerjoin(Joined, (Joined.kind == Support.kind) & (Joined.item == Support.item))
        .where(Support.kind == kind, whose == item).correlate(item.class_).scalar_subquery()
    )  # fmt: skip


# --- duplicates ----------------------------------------------------------------------------------


def join(db: Any, kind: str, item: int, into: int) -> int:
    """``item`` is the same as ``into``: the number it is now joined to (the one ``into`` itself was, if it was). What was
    joined to it goes along."""
    with db.session() as s, s.begin():
        into = _one(s, kind, into)
        if into == item:
            raise TrackError("It cannot be joined to itself.")
        s.execute(delete(Joined).where(Joined.kind == kind, Joined.item == item))
        s.execute(update(Joined).where(Joined.kind == kind, Joined.into == item).values(into=into))
        s.add(Joined(kind=kind, item=item, into=into))
    return into


def part(db: Any, kind: str, item: int) -> None:
    """No longer a duplicate: on its own again, with its own supporters."""
    with db.session() as s, s.begin():
        s.execute(delete(Joined).where(Joined.kind == kind, Joined.item == item))


def joined(db: Any, kind: str, items: Collection[int]) -> dict[int, int]:
    """Those of these that are duplicates: {number: the one it was joined to}."""
    if not items:
        return {}
    with db.session() as s:
        return dict(s.execute(select(Joined.item, Joined.into).where(Joined.kind == kind, Joined.item.in_(list(items)))).all())


def duplicates(db: Any, kind: str, item: int) -> list[int]:
    """Those joined to it."""
    with db.session() as s:
        return list(s.scalars(select(Joined.item).where(Joined.kind == kind, Joined.into == item).order_by(Joined.item)))


def not_joined(kind: str, item: Any) -> Any:
    """A condition: the thing whose number is the column ``item`` is no duplicate."""
    return item.not_in(select(Joined.item).where(Joined.kind == kind))


# --- tags ----------------------------------------------------------------------------------------


def tags(db: Any, kind: str, scope: str) -> list[Tag]:
    with db.session() as s:
        return list(s.scalars(select(Tag).where(Tag.kind == kind, Tag.scope == scope).order_by(Tag.position, Tag.id)))


def titles(tag: Tag) -> dict[str, str]:
    return json.loads(tag.titles or "{}")


def title(tag: Tag, language: str) -> str:
    """A tag's name in a language, else in the first it has."""
    said = titles(tag)
    return said.get(language) or next(iter(said.values()), "")


def save_tags(db: Any, kind: str, scope: str, rows: Iterable[tuple[int | None, dict[str, str]]]) -> list[Tag]:
    """The whole list of a part of the site, in its order: (a tag's number, or None for a new one, its name by language).
    One not in it goes, off everything that had it; so does one left without a name."""
    kept = []
    for number, said in rows:
        clean = {str(k)[:12]: " ".join(str(v).split())[:TITLE_MOST] for k, v in said.items() if str(v).strip()}
        if clean:
            kept.append((number, clean))
    if len(kept) > TAGS_MOST:
        raise TrackError("At most {n} tags.", n=TAGS_MOST)
    with db.session() as s, s.begin():
        had = {t.id: t for t in s.scalars(select(Tag).where(Tag.kind == kind, Tag.scope == scope))}
        stay = {n for n, _ in kept if n in had}
        gone = [n for n in had if n not in stay]
        if gone:
            s.execute(delete(Tagged).where(Tagged.tag_id.in_(gone)))
            s.execute(delete(Tag).where(Tag.id.in_(gone)))
        for at, (number, said) in enumerate(kept):
            words = json.dumps(said, ensure_ascii=False)
            if number in had:
                had[number].titles, had[number].position = words, at
            else:
                s.add(Tag(kind=kind, scope=scope, titles=words, position=at))
    return tags(db, kind, scope)


def tag(db: Any, kind: str, scope: str, item: int, ids: Collection[int], *, most: int = 3) -> None:
    """The tags of a thing: these, of its part of the site's list; the others it had go."""
    known = [t.id for t in tags(db, kind, scope) if t.id in set(ids)]
    if len(known) > most:
        raise TrackError("At most {n} tags.", n=most)
    with db.session() as s, s.begin():
        s.execute(delete(Tagged).where(Tagged.kind == kind, Tagged.item == item))
        s.add_all(Tagged(kind=kind, item=item, tag_id=i) for i in known)


def tags_of(db: Any, kind: str, items: Collection[int]) -> dict[int, list[Tag]]:
    out: dict[int, list[Tag]] = {}
    if items:
        with db.session() as s:
            q = select(Tagged.item, Tag).join(Tag, Tag.id == Tagged.tag_id).where(Tagged.kind == kind, Tagged.item.in_(list(items)))
            for item, t in s.execute(q.order_by(Tag.position, Tag.id)):
                out.setdefault(item, []).append(t)
    return out


def with_tag(kind: str, item: Any, tag_id: int) -> Any:
    """A condition: the thing whose number is the column ``item`` has this tag."""
    return item.in_(select(Tagged.item).where(Tagged.kind == kind, Tagged.tag_id == tag_id))


# --- what has to do with it ------------------------------------------------------------------------


def link(db: Any, kind: str, item: int, others: Collection[int]) -> None:
    """The things it is linked to: these, both ways; the others go."""
    pairs = {(min(item, o), max(item, o)) for o in others if o != item}
    with db.session() as s, s.begin():
        s.execute(delete(Link).where(Link.kind == kind, or_(Link.item == item, Link.other == item)))
        s.add_all(Link(kind=kind, item=a, other=b) for a, b in sorted(pairs))


def linked(db: Any, kind: str, item: int) -> list[int]:
    with db.session() as s:
        rows = s.execute(select(Link.item, Link.other).where(Link.kind == kind, or_(Link.item == item, Link.other == item))).all()
    return sorted({b if a == item else a for a, b in rows})


# --- gone --------------------------------------------------------------------------------------------


def drop(db: Any, kind: str, item: int) -> None:
    """All that is kept of a thing that is no more. What was joined to it stands on its own again."""
    with db.session() as s, s.begin():
        for table in (Step, Support, Tagged, Joined, Link):
            s.execute(delete(table).where(table.kind == kind, table.item == item))
        s.execute(delete(Joined).where(Joined.kind == kind, Joined.into == item))
        s.execute(delete(Link).where(Link.kind == kind, Link.other == item))


def forget_member(db: Any, user_id: int) -> None:
    """An account that is no more supports nothing, and no step says it was theirs."""
    with db.session() as s, s.begin():
        s.execute(delete(Support).where(Support.user_id == user_id))
        s.execute(update(Step).where(Step.by_id == user_id).values(by_id=None))


def erase_support(db: Any, kind: str, user_id: int) -> None:
    """All a member left is deleted: they support nothing of this kind any more."""
    with db.session() as s, s.begin():
        s.execute(delete(Support).where(Support.kind == kind, Support.user_id == user_id))


def export(db: Any, user_id: int) -> dict[str, Any]:
    """account.export: the things a member supports, by kind and number."""
    with db.session() as s:
        rows = s.scalars(select(Support).where(Support.user_id == user_id).order_by(Support.kind, Support.item))
        return {"supports": [{"kind": r.kind, "number": r.item, "at": r.at.isoformat(timespec="seconds") + "Z"} for r in rows]}


def withdrawn_support(s: Any, kind: str, user_ids: Collection[int], items: Any) -> None:
    """In the session given: these members support none of these things any more (``items``: numbers, or a question for them)."""
    s.execute(delete(Support).where(Support.kind == kind, Support.user_id.in_(list(user_ids)), Support.item.in_(items)).execution_options(synchronize_session=False))


def join_members(s: Any, old: int, new: int) -> None:
    """account.join, in its session: what either supported is supported by the one that stays, once; the steps ``old`` moved are theirs."""
    move_rows(s, Support.user_id, old, new, (Support.kind, Support.item))
    s.execute(update(Step).where(Step.by_id == old).values(by_id=new))
