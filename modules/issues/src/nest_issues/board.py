"""The board: what the admins published of the reports, for every member to see.

A problem is published under a title the admins write (its writer's text, screenshot and context
stay private); a proposal shows its text. Where the writers are asked who may see a report
(shown.py), its text is shown with their yes alone. Members vote with the rating module (up or down, one
each, the subject issues.issue:<id>) and reply with the comments module (short, moderated, the
same subject); the admins answer everyone here (a public answer), and its writer is told as for
any answer. A member sees in their reports the published ones they voted on (rating.voted_by).
"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Any

from sqlalchemy import func, or_, select

from nest_issues.models import PROPOSALS, Issue, Note, utcnow
from nest_issues.service import IssueError, clean, line, step

WORD = re.compile(r"\w{4,}", re.UNICODE)


def subject(issue_id: int) -> str:
    """Its subject for the rating and comments modules."""
    return f"issues.issue:{int(issue_id)}"


def is_proposal(kind: str) -> bool:
    return kind in PROPOSALS


def shows_text(row: Issue) -> bool:
    """Whether the board shows its writer's text: with their yes; or a proposal's of one who was never asked."""
    return (bool(row.words) and row.share is True) or (row.share is None and is_proposal(row.kind))


def title_of(row: Issue, lang: str = "ro") -> str:
    return (row.public_title_en if lang == "en" and row.public_title_en else row.public_title) or ""


def categories(raw: Any) -> list[tuple[str, str]]:
    """The board's categories, from the setting (key = Label; ...)."""
    out = []
    for part in str(raw or "").split(";"):
        key, _, label = part.partition("=")
        if key.strip() and label.strip():
            out.append((key.strip()[:40], label.strip()))
    return out


def grouped(items: list[tuple[Issue, dict[str, Any]]], cats: list[tuple[str, str]]) -> list[tuple[str, str, list[tuple[Issue, dict[str, Any]]]]]:
    """The board by category, in the setting's order (those in none, or in one no longer set,
    last); empty ones left out. Each keeps its order (the most supported first)."""
    known = [k for k, _ in cats]
    out = [(k, label, [x for x in items if x[0].category == k]) for k, label in cats]
    rest = [x for x in items if x[0].category not in known]
    if rest:
        out.append(("", "", rest))
    return [g for g in out if g[2]]


def publish(
    db: Any, issue_id: int, title: str, title_en: str = "", category: str | None = None, *,
    never: Collection[str] = (), words: bool = False,
) -> None:
    """A report on the board, under the admins' title (a proposal's may be its text's start).
    ``never``: the kinds that are never put there. ``words``: with its writer's text, which needs
    their yes, looked at again here: they may have taken it back meanwhile."""
    title = line(title, 200)
    with db.session() as s, s.begin():
        row = s.get(Issue, issue_id, with_for_update=True)
        if row is None:
            raise IssueError("No such report.")
        if row.kind in never:
            raise IssueError("A report of this kind stays private.")
        if words and row.share is not True:
            raise IssueError("Its writer does not want it shown to the others.")
        if not title and is_proposal(row.kind) and row.share is None:
            title = line(row.body, 120)
        if not title:
            raise IssueError("A published problem needs a title (its writer's words stay private).")
        row.public, row.public_title, row.public_title_en = True, title, line(title_en, 200)
        if words:
            row.words, row.held = True, False
        if category is not None:
            row.category = line(category, 40)
        row.published_at = row.published_at or utcnow()
        row.updated_at = utcnow()


def unpublish(db: Any, issue_id: int) -> None:
    with db.session() as s, s.begin():
        row = s.get(Issue, issue_id)
        if row is not None:
            row.held = row.held or row.words  # (taken off, it does not ask to be shown again)
            row.public, row.words, row.updated_at = False, False, utcnow()


def answer_all(db: Any, issue_id: int, body: str, name: str = "") -> None:
    """The admins' answer on the board, for everyone; its writer is told."""
    body = clean(body)
    if len(body) < 2:
        raise IssueError("Please write a little more: what you did and what happened.")
    with db.session() as s, s.begin():
        row = s.get(Issue, issue_id)
        if row is None:
            raise IssueError("No such report.")
        s.add(Note(issue_id=issue_id, public=True, staff=True, name=line(name, 120), body=body))
        now = utcnow()
        row.answered_at = row.updated_at = now
        if row.status == "new":
            step(row, "seen", now)


def answers(db: Any, issue_id: int) -> list[Note]:
    """The admins' answers to everyone on a published one."""
    with db.session() as s:
        q = (
            select(Note)
            .where(Note.issue_id == issue_id, Note.public.is_(True))
            .order_by(Note.created_at, Note.id)
        )
        return list(s.scalars(q))


def one(db: Any, issue_id: int) -> Issue | None:
    with db.session() as s:
        row = s.get(Issue, issue_id)
        if row is None or not row.public:
            return None
        s.expunge(row)
        return row


def listing(
    db: Any,
    *,
    proposals: bool | None = None,
    q: str = "",
    ids: list[int] | None = None,
    limit: int = 300,
) -> list[Issue]:
    """The published ones: problems, proposals or both; those whose titles hold ``q``'s words."""
    with db.session() as s:
        query = select(Issue).where(Issue.public.is_(True))
        if proposals is not None:
            query = query.where(
                Issue.kind.in_(PROPOSALS) if proposals else Issue.kind.not_in(PROPOSALS)
            )
        if ids is not None:
            query = query.where(Issue.id.in_(ids or [-1]))
        for word in WORD.findall(q.lower())[:5]:
            like = f"%{word}%"
            query = query.where(
                or_(
                    func.lower(Issue.public_title).like(like),
                    func.lower(Issue.public_title_en).like(like),
                )
            )
        return list(s.scalars(query.order_by(Issue.published_at.desc()).limit(limit)))


def similar(db: Any, text: str, limit: int = 5) -> list[Issue]:
    """Published ones whose titles share words with ``text`` (to vote on instead of writing)."""
    words = WORD.findall(clean(text).lower())[:12]
    if not words:
        return []
    scored = []
    for row in listing(db):
        title = f"{row.public_title} {row.public_title_en}".lower()
        score = sum(1 for w in words if w[:5] in title)
        if score:
            scored.append((score, row))
    return [r for _, r in sorted(scored, key=lambda x: -x[0])[:limit]]


def ordered(
    rows: list[Issue], summaries: dict[str, Any] | None
) -> list[tuple[Issue, dict[str, Any]]]:
    """The published ones with their votes (the rating module's summaries), the most supported first."""
    summaries = summaries or {}
    out = [(r, summaries.get(subject(r.id)) or {}) for r in rows]
    return sorted(
        out,
        key=lambda x: (
            -(x[1].get("score") or 0),
            -(x[0].published_at.timestamp() if x[0].published_at else 0),
        ),
    )
