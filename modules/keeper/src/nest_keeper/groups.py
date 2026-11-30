"""The keeper's groups of sites: named by its owner, nested to any depth (Public > Transport),
each site in one group or none.

    tree(db)                 the groups in order, each with its depth and its path
    add / edit / remove      a group made, renamed, moved (never under itself), let go (its
                             groups and sites go to its parent)
    import_text(db, text)    groups and their sites from an indented text:
                                 Public
                                   Transport: gari, transportul.ro
                                 Internal: nest-lab
                             a site is matched by its name, its address or its name on the server
    sections(groups, sites)  the Sites page: each group with its sites and its counts, in order,
                             then the sites in no group
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select, update

from nest_keeper.models import KeeperGroup, KeeperSite
from nest_keeper.sites import SiteError


@dataclass
class Group:
    id: int
    name: str
    parent_id: int | None
    position: int
    folded: bool
    depth: int = 0
    path: str = ""  # Public › Transport


def tree(db: Any) -> list[Group]:
    """Every group, depth first, siblings by position then name."""
    with db.session() as s:
        rows = list(s.scalars(select(KeeperGroup)))
    known = {r.id for r in rows}
    children: dict[int | None, list[KeeperGroup]] = {}
    for r in rows:
        parent = r.parent_id if r.parent_id in known else None
        children.setdefault(parent, []).append(r)
    out: list[Group] = []

    def walk(parent: int | None, depth: int, path: str, seen: set[int]) -> None:
        for r in sorted(children.get(parent, []), key=lambda x: (x.position, x.name.lower())):
            if r.id in seen:
                continue
            here = f"{path} › {r.name}" if path else r.name
            out.append(Group(r.id, r.name, r.parent_id if r.parent_id in known else None, r.position, r.folded, depth, here))
            walk(r.id, depth + 1, here, seen | {r.id})

    walk(None, 0, "", set())
    return out


def _clean_name(name: str) -> str:
    name = " ".join(str(name or "").split())
    if not name or len(name) > 80:
        raise SiteError("a group needs a name, of at most 80 characters")
    return name


def _parent(s: Any, parent_id: Any, group_id: int | None = None) -> int | None:
    if parent_id in (None, ""):
        return None
    parent = int(parent_id)
    if s.get(KeeperGroup, parent) is None:
        raise SiteError("no such group to put it in")
    seen, at = set(), parent
    while at is not None:  # never under itself, nor under one of its own
        if at == group_id or at in seen:
            raise SiteError("a group cannot go inside itself or one of its own groups")
        seen.add(at)
        at = s.get(KeeperGroup, at).parent_id
    return parent


def add(db: Any, name: str, parent_id: Any = None, position: int | None = None) -> int:
    name = _clean_name(name)
    with db.session() as s, s.begin():
        parent = _parent(s, parent_id)
        if position is None:
            siblings = s.scalars(select(KeeperGroup.position).where(KeeperGroup.parent_id.is_(parent) if parent is None else KeeperGroup.parent_id == parent))
            position = max(list(siblings) or [-1]) + 1
        row = KeeperGroup(name=name, parent_id=parent, position=int(position))
        s.add(row)
        s.flush()
        return row.id


def edit(db: Any, group_id: int, *, name: str, parent_id: Any = None, position: Any = 0) -> None:
    name = _clean_name(name)
    with db.session() as s, s.begin():
        row = s.get(KeeperGroup, group_id)
        if row is None:
            raise SiteError("no such group")
        row.name, row.parent_id = name, _parent(s, parent_id, group_id)
        try:
            row.position = int(position or 0)
        except (TypeError, ValueError):
            raise SiteError("its place is a number") from None


def fold(db: Any, group_id: int) -> None:
    with db.session() as s, s.begin():
        row = s.get(KeeperGroup, group_id)
        if row is not None:
            row.folded = not row.folded


def remove(db: Any, group_id: int) -> None:
    """A group let go: its groups and its sites go to its parent."""
    with db.session() as s, s.begin():
        row = s.get(KeeperGroup, group_id)
        if row is None:
            return
        s.execute(update(KeeperGroup).where(KeeperGroup.parent_id == group_id).values(parent_id=row.parent_id))
        s.execute(update(KeeperSite).where(KeeperSite.group_id == group_id).values(group_id=row.parent_id))
        s.delete(row)


def _matches(row: KeeperSite, pattern: str) -> bool:
    p = pattern.lower().strip()
    host = (urlsplit(row.url).hostname or "").lower()
    return bool(p) and (p == row.name.lower() or p == host or p == (row.host_site or "").lower() or p == host.removeprefix("www."))


def import_text(db: Any, text: str) -> dict[str, Any]:
    """Groups and their sites from an indented text (two spaces or a tab a level): a line is
    a group's name, and after a colon the sites put in it (names, addresses or names on the
    server, separated by commas). Groups already there are reused by their place; a site
    named is moved into its group. What was made, placed and not found."""
    made, placed, missing = 0, [], []
    stack: list[tuple[int, int]] = []  # (indent, group id)
    lines = [ln.replace("\t", "  ").rstrip() for ln in str(text or "").splitlines()]
    with db.session() as s, s.begin():
        sites = list(s.scalars(select(KeeperSite)))
        for line in lines:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            indent = len(line) - len(line.lstrip(" "))
            name, _, listed = line.strip().partition(":")
            name = _clean_name(name)
            while stack and stack[-1][0] >= indent:
                stack.pop()
            parent = stack[-1][1] if stack else None
            q = select(KeeperGroup).where(KeeperGroup.name == name)
            q = q.where(KeeperGroup.parent_id.is_(None)) if parent is None else q.where(KeeperGroup.parent_id == parent)
            row = s.scalar(q)
            if row is None:
                siblings = s.scalars(select(KeeperGroup.position).where(KeeperGroup.parent_id.is_(None) if parent is None else KeeperGroup.parent_id == parent))
                row = KeeperGroup(name=name, parent_id=parent, position=max(list(siblings) or [-1]) + 1)
                s.add(row)
                s.flush()
                made += 1
            stack.append((indent, row.id))
            for pattern in (p for p in re.split(r"[,;]", listed) if p.strip()):
                hits = [x for x in sites if _matches(x, pattern)]
                if not hits:
                    missing.append(pattern.strip())
                for x in hits:
                    x.group_id = row.id
                    placed.append(x.name)
    return {"made": made, "placed": placed, "missing": missing}


@dataclass
class Section:
    group: Group | None  # None: the sites in no group
    sites: list[Any] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)  # its own and its groups' sites
    folded: bool = False  # it or a group above it is folded


STATES = ("up", "warn", "down", "asleep", "unknown", "paused")


def sections(groups: list[Group], sites: list[Any]) -> list[Section]:
    """The Sites page in order: each group with its own sites (the troubled first), counted
    with its groups' too, then the sites in no group."""
    known = {g.id for g in groups}
    by_group: dict[int | None, list[Any]] = {}
    for x in sites:
        by_group.setdefault(x.group_id if x.group_id in known else None, []).append(x)
    rank = {"down": 0, "warn": 1, "unknown": 2, "asleep": 3, "up": 4, "paused": 5}
    parent = {g.id: g.parent_id for g in groups}
    out, folded_above = [], set()
    for g in groups:
        mine = sorted(by_group.get(g.id, []), key=lambda x: (rank.get(x.state, 9), x.name.lower()))
        counts = dict.fromkeys(STATES, 0)
        for x in sites:
            at = x.group_id if x.group_id in known else None
            while at is not None:
                if at == g.id:
                    counts[x.state] = counts.get(x.state, 0) + 1
                    break
                at = parent.get(at)
        hidden = g.parent_id in folded_above
        if g.folded or hidden:
            folded_above.add(g.id)
        out.append(Section(g, mine, counts, hidden))
    loose = by_group.get(None, [])
    if loose:
        counts = dict.fromkeys(STATES, 0)
        for x in loose:
            counts[x.state] = counts.get(x.state, 0) + 1
        out.append(Section(None, sorted(loose, key=lambda x: (rank.get(x.state, 9), x.name.lower())), counts))
    return out
