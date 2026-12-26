"""Members' reports and the errors caught: kept, limited, answered, grouped.

A report is plain text (control characters dropped, length and links limited) with the
context its page sent (JSON, capped). The form carries when it was shown, signed; the
writer's address is kept only as a keyed hash, enough to limit how many come from one place.
Errors are grouped by a fingerprint of their type and where they happen; a group counts,
keeps the last versions and samples, and opens again when one marked fixed is seen again.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select

from nest_issues.models import ERROR_STATUSES, STATUSES, ErrorGroup, Issue, Note, utcnow

LINK = re.compile(r"(https?://|www\.)", re.I)
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
PAGE = re.compile(r"^/[\w\-./%#?=&]{0,290}$")
KEEP_VERSIONS, KEEP_SAMPLES = 10, 5


TOO_MANY = "Too many reports in an hour; please try again later."


class IssueError(ValueError):
    """A report refused, with what to tell its writer (an English phrase, translated, and its
    params)."""

    def __init__(self, message: str, **params: Any):
        self.message, self.params = message, params
        super().__init__(message)


# --- small things --------------------------------------------------------------------------


def stamp(secret: str, now: float | None = None) -> str:
    """When the form was shown, signed."""
    t = int(now if now is not None else time.time())
    return (
        f"{t}.{hmac.new(secret.encode(), f'issues:{t}'.encode(), hashlib.sha256).hexdigest()[:16]}"
    )


def stamp_age(secret: str, value: str, now: float | None = None) -> float | None:
    """How long ago a form was shown; None for a stamp not ours."""
    t, _, sig = str(value).partition(".")
    if not t.isdigit() or not hmac.compare_digest(sig, stamp(secret, int(t)).partition(".")[2]):
        return None
    return (now if now is not None else time.time()) - int(t)


def address_hash(secret: str, address: str) -> str:
    return hmac.new(secret.encode(), f"issues-ip:{address}".encode(), hashlib.sha256).hexdigest()


def clean(text: Any) -> str:
    """Plain text: control characters out, lines trimmed, at most two blank lines in a row."""
    text = CONTROL.sub("", str(text or "").replace("\r\n", "\n").replace("\r", "\n"))
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def line(text: Any, n: int) -> str:
    return " ".join(clean(text).split())[:n]


def kinds(raw: Any) -> list[tuple[str, str]]:
    out = []
    for part in str(raw or "").split(";"):
        key, _, label = part.partition("=")
        if key.strip() and label.strip():
            out.append((key.strip(), label.strip()))
    return out


def page_path(raw: Any) -> str:
    """Where a report was sent from: a path on this site only."""
    value = str(raw or "").strip()
    return value if PAGE.match(value) and "//" not in value and ".." not in value else ""


def context_of(raw: Any, limit: int) -> dict[str, Any]:
    """The context a page sent (JSON text or a dict): a JSON object of at most ``limit``
    characters (its longest strings cut, then whatever does not fit dropped); {} otherwise."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}

    def cut(v: Any, depth: int = 0) -> Any:
        if isinstance(v, str):
            return CONTROL.sub("", v)[:1000]
        if isinstance(v, bool | int | float) or v is None:
            return v
        if depth > 3:
            return None
        if isinstance(v, list):
            return [cut(x, depth + 1) for x in v[:20]]
        if isinstance(v, dict):
            return {str(k)[:60]: cut(x, depth + 1) for k, x in list(v.items())[:40]}
        return str(v)[:200]

    out = cut(raw)
    while out and len(json.dumps(out, ensure_ascii=False)) > limit:
        out.pop(next(reversed(out)))  # the last keys go first: a page puts what matters first
    return out


def step(row: Issue, status: str, now: datetime) -> None:
    """A report brought to a status, and the time kept; what it had come to beyond it is undone."""
    order = {s: i for i, s in enumerate(STATUSES)}
    was = loads(row.steps, {})
    kept = {k: v for k, v in was.items() if order.get(k, 99) < order[status]} if isinstance(was, dict) else {}
    kept[status] = now.isoformat(timespec="seconds")
    row.status, row.steps = status, json.dumps(kept)
    if status != "wontfix":
        row.reason = ""


def loads(text: str, default: Any) -> Any:
    try:
        return json.loads(text or "")
    except ValueError:
        return default


# --- reports -------------------------------------------------------------------------------


def check(body: str, *, max_length: int, max_links: int) -> str:
    """A report's own words, before anything costly is done for it (its screenshot read): its
    text cleaned; IssueError when it would be refused."""
    body = clean(body)
    if len(body) < 10:
        raise IssueError("Please write a little more: what you did and what happened.")
    if len(body) > max_length:
        raise IssueError("The report is too long.")
    if len(LINK.findall(body)) > max_links:
        raise IssueError("Too many links in the report.")
    return body


def check_title(title: str) -> str:
    """A title others will see: IssueError when it would be refused."""
    title = line(title, 400)
    if len(title) < 5:
        raise IssueError("Please say it in a few words: the others see them first.")
    if len(title) > 120:
        raise IssueError("The short title is too long.")
    if LINK.search(title):
        raise IssueError("No links in the short title.")
    return title


def _room(s: Any, user_id: int | None, address: str, per_hour: int) -> None:
    """IssueError when this member (or this address) sent ``per_hour`` reports in the last hour."""
    whose = Issue.user_id == user_id if user_id is not None else Issue.address == address
    recent = s.scalar(
        select(func.count(Issue.id)).where(
            or_(whose, Issue.address == address), Issue.created_at > utcnow() - timedelta(hours=1)
        )
    )
    if recent >= per_hour:
        raise IssueError(TOO_MANY)


def may_send_screenshot(db: Any, user_id: int, address: str, per_hour: int, tries: int) -> None:
    """A report with a screenshot, before it is read: within the hour's reports, and within the
    member's tries (each counted here, sent or refused). IssueError when not."""
    from nest_auth import make_throttle  # noqa: PLC0415 - counted in the database, for every worker

    with db.session() as s:
        _room(s, user_id, address, per_hour)
    counter = make_throttle(db, None, per_hour + tries, 3600)
    key = f"issues-screenshot|{user_id}"
    if counter.blocked(key):
        raise IssueError(TOO_MANY)
    counter.fail(key)


def add(
    db: Any,
    *,
    kind: str,
    body: str,
    context: dict[str, Any],
    page: str,
    user_id: int | None,
    user_name: str,
    address: str,
    allowed_kinds: list[str],
    max_length: int,
    max_links: int,
    per_hour: int,
    category: str = "",
    allowed_categories: list[str] | None = None,
    title: str = "",
    share: bool | None = None,
) -> int:
    """A report kept; IssueError when it is refused. Its category, as its writer chose it (one
    of the board's, else none): the admins keep or change it when they publish it. ``share``:
    whether the other members may see it (models.Issue); it needs a ``title`` then."""
    body = check(body, max_length=max_length, max_links=max_links)
    title = line(title, 200)
    if share:
        title = check_title(title)
    if allowed_kinds and kind not in allowed_kinds:
        kind = allowed_kinds[0]
    with db.session() as s, s.begin():
        _room(s, user_id, address, per_hour)
        whose = Issue.user_id == user_id if user_id is not None else Issue.address == address
        same = s.scalar(
            select(Issue.id).where(
                whose, Issue.body == body, Issue.created_at > utcnow() - timedelta(days=1)
            )
        )
        if same is not None:  # sent twice (a double click): kept once
            return same
        version = context.get("version") or context.get("release") or ""
        row = Issue(
            kind=kind[:40],
            body=body,
            context=json.dumps(context, ensure_ascii=False),
            page=page_path(page or context.get("page")),
            version=line(version, 80),
            category=category if allowed_categories and category in allowed_categories else "",
            title=title[:120],
            share=share,
            user_id=user_id,
            user_name=line(user_name, 120),
            address=address,
        )
        s.add(row)
        s.flush()
        return row.id


def mine(db: Any, user_id: int, limit: int = 100) -> list[Issue]:
    with db.session() as s:
        q = (
            select(Issue)
            .where(Issue.user_id == user_id)
            .order_by(Issue.updated_at.desc())
            .limit(limit)
        )
        return list(s.scalars(q))


def unread(db: Any, user_id: int) -> int:
    """How many of a member's reports have an answer (or a new status) they have not seen."""
    with db.session() as s:
        return (
            s.scalar(
                select(func.count(Issue.id)).where(
                    Issue.user_id == user_id,
                    Issue.answered_at.is_not(None),
                    or_(Issue.seen_at.is_(None), Issue.seen_at < Issue.answered_at),
                )
            )
            or 0
        )


def one(db: Any, issue_id: int) -> Issue | None:
    with db.session() as s:
        row = s.get(Issue, issue_id)
        if row is not None:
            s.expunge(row)
        return row


def seen_by_writer(db: Any, issue_id: int) -> None:
    with db.session() as s, s.begin():
        row = s.get(Issue, issue_id)
        if row is not None:
            row.seen_at = utcnow()


def notes(db: Any, issue_id: int, *, internal: bool = True) -> list[Note]:
    with db.session() as s:
        q = select(Note).where(Note.issue_id == issue_id).order_by(Note.created_at, Note.id)
        if not internal:
            q = q.where(Note.internal.is_(False))
        return list(s.scalars(q))


def add_note(
    db: Any,
    issue_id: int,
    body: str,
    *,
    staff: bool,
    name: str = "",
    internal: bool = False,
    max_length: int = 4000,
) -> None:
    """Said on a report: its writer's addition, an admin's answer (``staff``), or an admin's
    internal note. An answer tells the writer (answered_at); an addition makes it new again
    when it was seen."""
    body = clean(body)
    if len(body) < 2:
        raise IssueError("Please write a little more: what you did and what happened.")
    if len(body) > max_length:
        raise IssueError("The report is too long.")
    with db.session() as s, s.begin():
        row = s.get(Issue, issue_id)
        if row is None:
            raise IssueError("No such report.")
        s.add(
            Note(
                issue_id=issue_id,
                staff=staff,
                internal=internal and staff,
                name=line(name, 120),
                body=body,
            )
        )
        now = utcnow()
        row.updated_at = now
        if staff and not internal:
            row.answered_at = now
            if row.status == "new":
                step(row, "seen", now)
        if not staff and row.status == "seen":
            row.status = "new"


def change(
    db: Any,
    issue_id: int,
    *,
    status: str = "",
    fixed_in: str = "",
    duplicate_of: Any = None,
    github: Any = None,
    reason: str = "",
    found_in: Any = None,
) -> bool:
    """A report's status set (with the version it was fixed in, the report it repeats, or why it
    will not be changed), the version it was found in, or its GitHub issue linked. Its writer is
    told of a status they would care for (fixed, won't fix, a duplicate)."""
    with db.session() as s, s.begin():
        row = s.get(Issue, issue_id)
        if row is None:
            return False
        now = utcnow()
        if status in STATUSES and status != row.status:
            step(row, status, now)
            if status in ("fixed", "wontfix", "duplicate"):
                row.answered_at = now
        if row.status == "wontfix" and clean(reason):
            row.reason = line(reason, 500)
        if found_in is not None and line(found_in, 80):
            row.version = line(found_in, 80)
        if status == "fixed" or fixed_in:
            row.fixed_in = line(fixed_in, 80) or row.fixed_in
        if status == "duplicate" and duplicate_of not in (None, ""):
            try:
                other = int(duplicate_of)
            except (TypeError, ValueError):
                other = 0
            row.duplicate_of = (
                other if other and other != issue_id and s.get(Issue, other) else None
            )
        if github is not None:
            row.github = line(github, 300)
        row.updated_at = now
        return True


def listing(db: Any, status: str = "new", limit: int = 200) -> list[Issue]:
    with db.session() as s:
        q = select(Issue).order_by(Issue.updated_at.desc()).limit(limit)
        if status in STATUSES:
            q = q.where(Issue.status == status)
        return list(s.scalars(q))


def counts(db: Any) -> dict[str, int]:
    with db.session() as s:
        rows = s.execute(select(Issue.status, func.count(Issue.id)).group_by(Issue.status)).all()
    return {k: n for k, n in rows}


def waiting(db: Any) -> tuple[int, Any]:
    with db.session() as s:
        return s.execute(
            select(func.count(Issue.id), func.min(Issue.created_at)).where(Issue.status == "new")
        ).one()


def remove(db: Any, issue_id: int, storage: Any = None) -> None:
    from nest_issues import screenshots  # noqa: PLC0415

    row = one(db, issue_id)
    if row is not None:
        screenshots.forget(storage, row.screenshot_key)
    with db.session() as s, s.begin():
        s.execute(delete(Issue).where(Issue.id == issue_id))


def forget_old(db: Any, keep_days: int, errors_keep_days: int, storage: Any = None) -> int:
    """Reports older than ``keep_days`` deleted (they hold what members wrote), their
    screenshots with them; error groups not seen for ``errors_keep_days``; how many reports."""
    from nest_issues import screenshots  # noqa: PLC0415

    gone = 0
    if keep_days > 0:
        cutoff = utcnow() - timedelta(days=keep_days)
        with db.session() as s:
            old = list(
                s.execute(select(Issue.id, Issue.screenshot_key).where(Issue.created_at < cutoff))
            )
        for _id, key in old:
            screenshots.forget(storage, key)
        if old:
            with db.session() as s, s.begin():
                gone = (
                    s.execute(delete(Issue).where(Issue.id.in_([i for i, _ in old]))).rowcount or 0
                )
    if errors_keep_days > 0:
        with db.session() as s, s.begin():
            s.execute(
                delete(ErrorGroup).where(
                    ErrorGroup.last_at < utcnow() - timedelta(days=errors_keep_days)
                )
            )
    return gone


# --- errors --------------------------------------------------------------------------------


def fingerprint(source: str, kind: str, location: str, message: str = "") -> str:
    """Where an error happens, as one key: its source, type and frame (the message only when
    there is no frame: a page's script error without a stack). Numbers in it do not count."""
    where = location or re.sub(r"\d+", "N", message)[:200]
    return hashlib.sha256(f"{source}|{kind}|{where}".encode()).hexdigest()[:64]


def record_error(
    db: Any,
    *,
    source: str,
    kind: str,
    message: str,
    location: str,
    version: str = "",
    sample: dict[str, Any] | None = None,
) -> int:
    """An error counted in its group (made the first time); a group marked fixed seen again in
    another version opens again. Its id."""
    kind, message, location = line(kind, 120) or "Error", line(message, 500), line(location, 300)
    version = line(version, 80)
    key = fingerprint(source, kind, location, message)
    now = utcnow()
    with db.session() as s, s.begin():
        row = s.scalar(select(ErrorGroup).where(ErrorGroup.fingerprint == key))
        if row is None:
            row = ErrorGroup(
                fingerprint=key,
                source=source[:16],
                kind=kind,
                message=message,
                location=location,
                count=0,
                first_at=now,
            )
            s.add(row)
        row.count = (row.count or 0) + 1
        row.last_at = row.updated_at = now
        row.message = message or row.message
        versions = loads(row.versions, [])
        if version and version not in versions:
            versions = [*versions, version][-KEEP_VERSIONS:]
            row.versions = json.dumps(versions)
        if sample:
            samples = [
                *loads(row.samples, []),
                {"at": now.isoformat(timespec="seconds"), **sample},
            ][-KEEP_SAMPLES:]
            row.samples = json.dumps(samples, ensure_ascii=False)[:20000]
        if row.status == "fixed" and (not row.fixed_in or version != row.fixed_in or not version):
            row.status = "open"  # it came back
        s.flush()
        return row.id


def errors(db: Any, status: str = "open", limit: int = 200) -> list[ErrorGroup]:
    with db.session() as s:
        q = select(ErrorGroup).order_by(ErrorGroup.last_at.desc()).limit(limit)
        if status in ERROR_STATUSES:
            q = q.where(ErrorGroup.status == status)
        return list(s.scalars(q))


def error(db: Any, error_id: int) -> ErrorGroup | None:
    with db.session() as s:
        row = s.get(ErrorGroup, error_id)
        if row is not None:
            s.expunge(row)
        return row


def change_error(
    db: Any, error_id: int, *, status: str = "", fixed_in: str = "", github: Any = None
) -> bool:
    with db.session() as s, s.begin():
        row = s.get(ErrorGroup, error_id)
        if row is None:
            return False
        if status in ERROR_STATUSES:
            row.status = status
        if status == "fixed" or fixed_in:
            row.fixed_in = line(fixed_in, 80) or row.fixed_in
        if github is not None:
            row.github = line(github, 300)
        row.updated_at = utcnow()
        return True


def error_counts(db: Any) -> dict[str, int]:
    with db.session() as s:
        rows = s.execute(
            select(ErrorGroup.status, func.count(ErrorGroup.id)).group_by(ErrorGroup.status)
        ).all()
    return {k: n for k, n in rows}


def new_errors(db: Any, hours: int = 24) -> int:
    """Error groups open and seen in the last ``hours`` (the keeper's attention)."""
    with db.session() as s:
        return (
            s.scalar(
                select(func.count(ErrorGroup.id)).where(
                    ErrorGroup.status == "open",
                    ErrorGroup.last_at > utcnow() - timedelta(hours=hours),
                )
            )
            or 0
        )


# --- for the keeper ------------------------------------------------------------------------


def _iso(when: datetime | None) -> str:
    return (
        when.isoformat(timespec="microseconds") + "Z" if when else ""
    )  # exact: the keeper reads on from it


def since_of(raw: Any) -> datetime | None:
    value = str(raw or "").strip().rstrip("Z")
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def issue_shown(row: Issue, notes_of: list[Note]) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "body": row.body,
        "context": loads(row.context, {}),
        "page": row.page,
        "version": row.version,
        "user_id": row.user_id,
        "user_name": row.user_name,
        "status": row.status,
        "fixed_in": row.fixed_in,
        "duplicate_of": row.duplicate_of,
        "github": row.github,
        "screenshot": bool(row.screenshot_key),
        "public": bool(row.public),
        "public_title": row.public_title,
        "public_title_en": row.public_title_en,
        "published": _iso(row.published_at),
        "category": row.category,
        "title": row.title,
        "share": row.share,
        "held": bool(row.held),
        "words": bool(row.words),
        "reason": row.reason,
        "created": _iso(row.created_at),
        "updated": _iso(row.updated_at),
        "answered": _iso(row.answered_at),
        "notes": [
            {
                "public": bool(n.public),
                "staff": n.staff,
                "internal": n.internal,
                "name": n.name,
                "body": n.body,
                "at": _iso(n.created_at),
            }
            for n in notes_of
        ],
    }


def error_shown(row: ErrorGroup) -> dict[str, Any]:
    return {
        "id": row.id,
        "source": row.source,
        "kind": row.kind,
        "message": row.message,
        "location": row.location,
        "count": row.count,
        "versions": loads(row.versions, []),
        "samples": loads(row.samples, []),
        "status": row.status,
        "fixed_in": row.fixed_in,
        "github": row.github,
        "first": _iso(row.first_at),
        "last": _iso(row.last_at),
        "updated": _iso(row.updated_at),
    }


def changed_issues(db: Any, since: datetime | None, limit: int = 500) -> list[dict[str, Any]]:
    with db.session() as s:
        q = select(Issue).order_by(Issue.updated_at).limit(limit)
        if since is not None:
            q = q.where(Issue.updated_at > since)
        rows = list(s.scalars(q))
        by: dict[int, list[Note]] = {}
        if rows:
            for n in s.scalars(
                select(Note)
                .where(Note.issue_id.in_([r.id for r in rows]))
                .order_by(Note.created_at, Note.id)
            ):
                by.setdefault(n.issue_id, []).append(n)
        return [issue_shown(r, by.get(r.id, [])) for r in rows]


def changed_errors(db: Any, since: datetime | None, limit: int = 500) -> list[dict[str, Any]]:
    with db.session() as s:
        q = select(ErrorGroup).order_by(ErrorGroup.updated_at).limit(limit)
        if since is not None:
            q = q.where(ErrorGroup.updated_at > since)
        return [error_shown(r) for r in s.scalars(q)]
