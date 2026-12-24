"""What the comments module does with its records, apart from HTTP."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from nest_auth.models import User
from sqlalchemy import BigInteger, func, literal, select, update

from nest_comments.models import STATUSES, Comment, utcnow

SUBJECT = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*:[A-Za-z0-9_-]{1,60}$")
MAX_BODY = 5000
GUEST_MOST = "Too many comments from here; try again later."
MEMBER_MOST = "You have written many comments this hour; try again later."


class CommentError(ValueError):
    def __init__(self, message: str, **params: object):
        self.message, self.params = message, params
        super().__init__(message.format(**params) if params else message)


@dataclass
class Node:
    comment: Comment
    replies: list[Node] = field(default_factory=list)


def sign(secret: str, subject: str) -> str:
    """A subject a page offers for comments, so a form cannot name another."""
    return hmac.new(secret.encode(), f"comments:{subject}".encode(), hashlib.sha256).hexdigest()[
        :32
    ]


def stamp(secret: str, now: float | None = None) -> str:
    """When a form was shown, signed: a form sent back too quickly is a robot."""
    t = str(int(now if now is not None else time.time()))
    return (
        f"{t}.{hmac.new(secret.encode(), f'stamp:{t}'.encode(), hashlib.sha256).hexdigest()[:16]}"
    )


def stamp_age(secret: str, value: str, now: float | None = None) -> float | None:
    t, _, mac = (value or "").partition(".")
    if not t.isdigit() or not hmac.compare_digest(stamp(secret, int(t)).partition(".")[2], mac):
        return None
    return (now if now is not None else time.time()) - int(t)


def address_hash(secret: str, address: str) -> str:
    """An address kept only as a keyed hash: enough to throttle, not to identify."""
    return hmac.new(secret.encode(), f"ip:{address}".encode(), hashlib.sha256).hexdigest()


def same_text(text: str) -> str:
    """A comment as it reads, whatever its case and spacing."""
    return " ".join((text or "").casefold().split())


def repeated(
    db: Any, subject: str, body: str, *, user_id: int | None, address: str, hours: float = 24
) -> Comment | None:
    """The same comment on the same subject from the same member (or, for a guest, the same
    address) within ``hours``: a double click, a resent form, a robot repeating itself."""
    want = same_text(body)
    if not want:
        return None
    since = utcnow() - timedelta(hours=hours)
    with db.session() as s:
        q = select(Comment).where(
            Comment.subject == subject,
            Comment.created_at > since,
            Comment.status != "deleted",
            Comment.user_id == user_id if user_id is not None else Comment.address == address,
        )
        return next((c for c in s.scalars(q) if same_text(c.body) == want), None)


def _in_turn(s: Any, user_id: int | None, address: str) -> None:
    """From here to the end of this transaction, no other comment of the same member (or, a
    guest's, of the same address) is counted or kept, in any worker."""
    if s.get_bind().dialect.name == "postgresql":
        whose = f"comments:{user_id}" if user_id is not None else f"comments:{address}"
        key = int.from_bytes(hashlib.sha256(whose.encode()).digest()[:8], "big", signed=True)
        s.execute(select(func.pg_advisory_xact_lock(literal(key, BigInteger))))
        return
    # the member's row, written as it is: elsewhere it is locked, and SQLite lets one writer in at
    # a time (a guest's too, though no row is theirs)
    s.execute(
        update(User).where(User.id == (user_id or 0)).values(name=User.name),
        execution_options={"synchronize_session": False},
    )
    if user_id is None:  # MariaDB: guests take turns at the oldest comment
        s.execute(select(Comment.id).order_by(Comment.id).limit(1).with_for_update())


def add(
    db: Any,
    subject: str,
    body: str,
    *,
    author_name: str,
    author_email: str = "",
    user_id: int | None = None,
    parent_id: int | None = None,
    status: str = "pending",
    address: str = "",
    max_depth: int = 3,
    per_hour: int | None = None,
) -> Comment:
    """A comment kept. ``per_hour``: so many a member (a guest's address) may send in an hour,
    counted in the same step as it is kept, so several sent at once do not pass it together;
    None: no limit. CommentError: refused."""
    body = (body or "").strip()
    name = (author_name or "").strip()[:120]
    if not SUBJECT.match(subject):
        raise CommentError("Comments are not open here.")
    if not body:
        raise CommentError("Write something first.")
    if len(body) > MAX_BODY:
        raise CommentError("A comment has at most {n} characters.", n=MAX_BODY)
    if not name:
        raise CommentError("Say who you are.")
    with db.session() as s, s.begin():
        if per_hour is not None:
            _in_turn(s, user_id, address)
            whose = Comment.user_id == user_id if user_id is not None else Comment.address == address
            since = utcnow() - timedelta(hours=1)
            sent = s.scalar(select(func.count(Comment.id)).where(whose, Comment.created_at > since)) or 0
            if sent >= per_hour:
                raise CommentError(MEMBER_MOST if user_id is not None else GUEST_MOST)
        if parent_id is not None:
            parent = s.get(Comment, parent_id)
            if parent is None or parent.subject != subject or parent.status != "approved":
                raise CommentError("That comment can no longer be answered.")
            if depth(s, parent) + 1 >= max_depth:
                parent_id = parent.parent_id  # past the deepest level, answer beside it
        c = Comment(
            subject=subject,
            parent_id=parent_id,
            user_id=user_id,
            author_name=name,
            author_email=author_email.strip()[:254],
            status=status,
            body=body,
            address=address,
            created_at=utcnow(),
        )
        s.add(c)
        s.flush()
        return c


def depth(s: Any, c: Comment) -> int:
    level, seen = 0, {c.id}
    while c.parent_id and c.parent_id not in seen:
        c = s.get(Comment, c.parent_id)
        if c is None:
            break
        seen.add(c.id)
        level += 1
    return level


def thread(db: Any, subject: str) -> tuple[list[Node], int]:
    """The approved comments of a subject, nested, oldest first; and how many there are."""
    with db.session() as s:
        rows = list(
            s.scalars(
                select(Comment)
                .where(Comment.subject == subject, Comment.status == "approved")
                .order_by(Comment.created_at, Comment.id)
            )
        )
    nodes = {c.id: Node(c) for c in rows}
    roots: list[Node] = []
    for c in rows:
        parent = nodes.get(c.parent_id) if c.parent_id else None
        (parent.replies if parent else roots).append(nodes[c.id])
    return roots, len(rows)


def counts(db: Any, subjects: list[str]) -> dict[str, int]:
    with db.session() as s:
        return dict(
            s.execute(
                select(Comment.subject, func.count())
                .where(Comment.subject.in_(subjects), Comment.status == "approved")
                .group_by(Comment.subject)
            ).all()
        )


def queue(db: Any, status: str = "pending", limit: int = 100) -> list[Comment]:
    with db.session() as s:
        return list(
            s.scalars(
                select(Comment)
                .where(Comment.status == status)
                .order_by(Comment.created_at.desc())
                .limit(limit)
            )
        )


def comment(db: Any, comment_id: int) -> Comment | None:
    with db.session() as s:
        return s.get(Comment, comment_id)


def set_status(db: Any, comment_id: int, status: str) -> Comment | None:
    if status not in STATUSES:
        raise CommentError("Unknown status '{status}'.", status=status)
    with db.session() as s, s.begin():
        c = s.get(Comment, comment_id)
        if c is not None:
            c.status = status
        return c


def forget_module(db: Any, module: str) -> int:
    """Every comment on a module's records (subjects "module.kind:id"); how many went."""
    from sqlalchemy import delete  # noqa: PLC0415

    with db.session() as s, s.begin():
        gone = s.execute(delete(Comment).where(Comment.subject.like(f"{module}.%")))
    return int(gone.rowcount or 0)
