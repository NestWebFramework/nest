"""The places a gallery's photos show, and the list a site about them asks for.

A place is a reference that does not change (``settlement:33257``, ``land:tara-nasaudului``)
with a name and a line saying what and where it is. Finding one by its name is another
module's to do (``lookup("places.find")``, see docs/develop/lookups.md); without one, an
editor writes the reference.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import delete, select

from nest_gallery.models import Collection, Photo, Place

REF = re.compile(r"^[a-z]{2,20}:[\w.-]{1,60}$")
MOST = 20  # places a gallery may have


def valid(ref: Any) -> bool:
    return bool(REF.match(str(ref or "")))


def of(db: Any, collection_id: int) -> list[dict[str, str]]:
    with db.session() as s:
        return [
            {"ref": p.ref, "name": p.name or p.ref, "detail": p.detail}
            for p in s.scalars(
                select(Place)
                .where(Place.collection_id == collection_id)
                .order_by(Place.position, Place.id)
            )
        ]


def _write(s: Any, c: Collection, places: list[dict[str, str]]) -> None:
    s.execute(delete(Place).where(Place.collection_id == c.id))
    kept = {p["ref"]: p for p in places if valid(p.get("ref"))}  # each once
    for i, p in enumerate(list(kept.values())[:MOST]):
        s.add(
            Place(
                collection_id=c.id,
                ref=p["ref"],
                name=str(p.get("name") or "")[:200],
                detail=str(p.get("detail") or "")[:200],
                position=i,
            )
        )
    c.placed = True


def save(db: Any, collection_id: int, places: list[dict[str, str]]) -> None:
    with db.session() as s, s.begin():
        c = s.get(Collection, collection_id)
        if c is not None:
            _write(s, c, places)


def parse(text: Any) -> dict[str, list[str]]:
    """The setting: ``feldru = settlement:33257; rodna = settlement:34342 land:tara-nasaudului``."""
    out: dict[str, list[str]] = {}
    for part in re.split(r"[;\n]", str(text or "")):
        slug, eq, refs = part.partition("=")
        found = [r for r in re.split(r"[\s,]+", refs) if valid(r)]
        if eq and slug.strip() and found:
            out[slug.strip()] = found
    return out


def give(db: Any, text: Any) -> int:
    """The setting's places, given once to each gallery it names whose places nobody said."""
    wanted = parse(text)
    if not wanted:
        return 0
    n = 0
    with db.session() as s, s.begin():
        for c in s.scalars(
            select(Collection).where(Collection.slug.in_(wanted), Collection.placed.is_(False))
        ):
            _write(s, c, [{"ref": r, "name": c.title} for r in wanted[c.slug]])
            n += 1
    return n


def listing(db: Any, refs: list[str] | None = None, slug: str = "", most: int = 12) -> list[dict]:
    """The published galleries of these places (``refs``; None: every gallery that has one),
    or the one at ``slug``: ``{"collection", "places", "count", "photos": the first most}``.
    An album gives its galleries' photos, one of each in turn."""
    with db.session() as s:
        shown = {
            c.id: c
            for c in s.scalars(
                select(Collection)
                .where(Collection.published)
                .order_by(Collection.position, Collection.title)
            )
        }
        places: dict[int, list[Place]] = {}
        for p in s.scalars(select(Place).order_by(Place.position, Place.id)):
            places.setdefault(p.collection_id, []).append(p)
        if slug:
            wanted = [c for c in shown.values() if c.slug == slug]
        else:
            asked = None if refs is None else set(refs)
            wanted = [
                c
                for c in shown.values()
                if any(asked is None or p.ref in asked for p in places.get(c.id, []))
            ]
        children: dict[int | None, list[int]] = {}
        for c in shown.values():
            children.setdefault(c.parent_id, []).append(c.id)

        def under(top: int) -> list[int]:
            """The gallery itself and those in it, however deep (each once)."""
            found = [top]
            for i in found:  # grows while it is read
                found += [k for k in children.get(i, []) if k not in found]
            return found

        out = []
        for c in wanted:
            groups: dict[int, list[Photo]] = {i: [] for i in under(c.id)}
            for p in s.scalars(
                select(Photo)
                .where(Photo.collection_id.in_(groups), Photo.key != "")
                .order_by(Photo.position, Photo.id)
            ):
                groups[p.collection_id].append(p)
            total = sum(len(g) for g in groups.values())
            turns = [
                g[i]
                for i in range(min(most, max((len(g) for g in groups.values()), default=0)))
                for g in groups.values()
                if i < len(g)
            ]
            if total:
                out.append(
                    {
                        "collection": c,
                        "places": [
                            {"ref": p.ref, "name": p.name or p.ref} for p in places.get(c.id, [])
                        ],
                        "count": total,
                        "photos": turns[:most],
                    }
                )
        return out
