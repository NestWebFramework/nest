"""Who else may see a report: its writer's choice, the admins' answer to it, and what is told to
another site of the reports shown to everyone.

Asked only where the setting ``writer_choice`` is on. A writer says the other members may see a
report (its short title and its text); an admin reads it, then shows it or keeps it private, with
a word to its writer; the writer may take it back at any time, and it goes everywhere it was shown.
The kinds in ``private_kinds`` are never offered it, whatever a form says.

The other site (``feed_to``, one this site vouches to: the vouch module) asks for the reports shown,
signed with the key the two share. It is told what ``told`` holds and nothing else: not who wrote
one, from where, with what context or picture, nor who of the admins answered, nor the hour.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import func, select, update

from nest_issues.board import is_proposal
from nest_issues.models import Issue, Note, utcnow
from nest_issues.service import IssueError, check_title, clean, line, loads

FORMAT = 1
PAGE = 100  # reports in one answer; the rest are asked for next
ANSWERS = 50  # the last ones told of a report


def private_kinds(raw: Any) -> frozenset[str]:
    return frozenset(k for k in re.split(r"[\s,;]+", str(raw or "")) if k)


# --- its writer's choice ---------------------------------------------------------------------


def choose(db: Any, issue_id: int, user_id: int, *, share: bool, title: str = "", private: Iterable[str] = ()) -> bool:
    """Its writer lets the others see it (an admin reads it first), or takes it back: then it is
    shown nowhere from now on. False when it is not theirs."""
    if share:
        title = check_title(title)
    with db.session() as s, s.begin():
        row = s.get(Issue, issue_id, with_for_update=True)
        if row is None or row.user_id != user_id:
            return False
        if share:
            if row.kind in set(private) or row.held:
                raise IssueError("A report of this kind stays private." if not row.held else "The team keeps this one private.")
            if row.share is not True:
                row.share, row.title = True, title
        else:
            _back(row)
        row.updated_at = utcnow()
    return True


def _back(row: Issue) -> None:
    if row.words:  # (its title may be the writer's own; the admins may publish it again under theirs)
        row.public, row.public_title, row.public_title_en = False, "", ""
    row.share, row.words = False, False


def forget(db: Any, user_id: int) -> int:
    """A member's account is deleted: what they let the others see is shown no more."""
    with db.session() as s, s.begin():
        rows = list(s.scalars(select(Issue).where(Issue.user_id == user_id, Issue.share.is_(True))))
        for row in rows:
            _back(row)
            row.updated_at = utcnow()
        return len(rows)


# --- the admins' answer -----------------------------------------------------------------------


def _waits() -> Any:
    return Issue.share.is_(True) & Issue.words.is_(False) & Issue.held.is_(False)


def waits(row: Issue) -> bool:
    return row.share is True and not row.words and not row.held


def waiting(db: Any, limit: int = 200) -> list[Issue]:
    """Those their writers would show, not yet answered: the oldest first."""
    with db.session() as s:
        return list(s.scalars(select(Issue).where(_waits()).order_by(Issue.created_at).limit(limit)))


def how_many(db: Any, *, seen: bool = False) -> int:
    """How many wait; ``seen``: only those opened already (the new ones are counted as new)."""
    q = select(func.count(Issue.id)).where(_waits())
    with db.session() as s:
        return s.scalar(q.where(Issue.status != "new") if seen else q) or 0


def hold(db: Any, issue_id: int, word: str, name: str = "") -> None:
    """Kept private all the same: its writer is told why."""
    word = clean(word)
    if len(word) < 2:
        raise IssueError("Say in a few words why it stays private: its writer reads them.")
    if len(word) > 1000:
        raise IssueError("The report is too long.")
    with db.session() as s, s.begin():
        now = utcnow()
        done = s.execute(update(Issue).where(Issue.id == issue_id, _waits()).values(held=True, answered_at=now, updated_at=now))
        if not done.rowcount:
            raise IssueError("Its writer does not want it shown to the others.")
        s.add(Note(issue_id=issue_id, staff=True, name=line(name, 120), body=word))


# --- what another site is told -----------------------------------------------------------------


def _day(value: Any) -> str:
    return value.date().isoformat() if value else ""


def told(row: Issue, answers: list[Note], *, language: str, known: set[int]) -> dict[str, Any]:
    """One report as another site is told of it: every field here is written out by hand, so that a
    new column of the table is told nowhere until somebody adds it."""
    title = {language: row.public_title}
    if row.public_title_en and language != "en":
        title["en"] = row.public_title_en
    steps = loads(row.steps, {})
    days = {k: str(v)[:10] for k, v in steps.items()} if isinstance(steps, dict) else {}
    out: dict[str, Any] = {
        "id": row.id, "kind": row.kind, "title": title, "category": row.category, "status": row.status,
        "found_in": row.version, "sent": _day(row.created_at), "steps": days,
        "answers": [{"day": _day(n.created_at), "text": n.body} for n in answers[-ANSWERS:]],
    }
    if row.words and row.share is True:
        out["text"] = row.body
    if row.status == "fixed" and row.fixed_in:
        out["fixed_in"] = row.fixed_in
    if row.status == "wontfix" and row.reason:
        out["reason"] = row.reason
    if row.status == "duplicate" and row.duplicate_of in known:
        out["duplicate_of"] = row.duplicate_of
    return out


def page(db: Any, *, after: int, language: str, private: Iterable[str]) -> tuple[list[dict[str, Any]], int]:
    """The reports shown to everyone, from the first after ``after`` on, and where the next page
    begins (0: that was all). A proposal only with its writer's yes: its title is often their words."""
    never = set(private)
    with db.session() as s:
        everyone = {i for i, kind, share in s.execute(select(Issue.id, Issue.kind, Issue.share).where(Issue.public.is_(True)))
                    if kind not in never and (share is True or not is_proposal(kind))}
        rows = list(s.scalars(select(Issue).where(Issue.id.in_(everyone), Issue.id > after).order_by(Issue.id).limit(PAGE)))
        by: dict[int, list[Note]] = {}
        if rows:
            q = select(Note).where(Note.issue_id.in_([r.id for r in rows]), Note.public.is_(True)).order_by(Note.created_at, Note.id)
            for n in s.scalars(q):
                by.setdefault(n.issue_id, []).append(n)
        out = [told(r, by.get(r.id, []), language=language, known=everyone) for r in rows]
        return out, rows[-1].id if len(rows) == PAGE else 0
