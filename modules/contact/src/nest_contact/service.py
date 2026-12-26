"""Keeping visitors' messages, and turning robots away.

A message is plain text: control characters dropped, its length and links limited. The
form carries when it was shown, signed (a robot sends it back at once); the visitor's
address is kept only as a keyed hash, enough to limit how many messages come from one
place in an hour, not to know who wrote, and forgotten after two days.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from datetime import timedelta
from ipaddress import ip_address, ip_network
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from nest_contact.models import STATUSES, Message, utcnow

if TYPE_CHECKING:
    from nest_contact.check import Admission

DAY = 86400  # seconds a form may stay open

EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}$")
LINK = re.compile(r"(https?://|www\.)", re.I)
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
ABOUT = re.compile(r"^/[\w\-./%]{0,290}$")
TOO_MANY = "Too many messages from here; please try again later."


class ContactError(ValueError):
    """A message refused, with what to tell its writer (an English phrase, translated, and
    its params)."""

    def __init__(self, message: str, **params: Any):
        self.message, self.params = message, params
        super().__init__(message)


def _signed(secret: str, said: str) -> str:
    return f"{said}.{hmac.new(secret.encode(), f'contact:{said}'.encode(), hashlib.sha256).hexdigest()[:16]}"


def stamp(secret: str, now: float | None = None) -> str:
    """When the form was shown and which one it is (two shown in the same second are two), signed."""
    return _signed(secret, f"{int(now if now is not None else time.time())}.{secrets.token_hex(6)}")


def stamp_age(secret: str, value: str, now: float | None = None) -> float | None:
    """How long ago a form was shown; None for a stamp not ours."""
    said = str(value).rpartition(".")[0]
    t = said.partition(".")[0]
    if not (t.isascii() and t.isdigit()) or not hmac.compare_digest(str(value).encode(), _signed(secret, said).encode()):
        return None
    return (now if now is not None else time.time()) - int(t)


def address_hash(secret: str, address: str) -> str:
    return hmac.new(secret.encode(), f"contact-ip:{address}".encode(), hashlib.sha256).hexdigest()


def neighbourhood(address: str) -> str:
    """The network an address is in, of the size one is given or a small provider has (/24; of IPv6, /48)."""
    try:
        ip = ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        ip = ip.ipv4_mapped or ip
    return str(ip_network(f"{ip}/{24 if ip.version == 4 else 48}", strict=False))


def clean(text: str) -> str:
    """Plain text: control characters out, lines trimmed, at most two blank lines in a row."""
    text = CONTROL.sub("", str(text or "").replace("\r\n", "\n").replace("\r", "\n"))
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def topics(raw: Any) -> list[tuple[str, str]]:
    out = []
    for part in str(raw or "").split(";"):
        key, _, label = part.partition("=")
        if key.strip() and label.strip():
            out.append((key.strip(), label.strip()))
    return out


def about_path(raw: Any) -> str:
    """The page a visitor came from (?despre=/localitati/feldru/): a path on this site only."""
    value = str(raw or "").strip()
    return value if ABOUT.match(value) and "//" not in value and ".." not in value else ""


def check(*, email: str, body: str, max_length: int, max_links: int) -> str:
    """A message's own words, before anything costly is done for it (its photos read): its
    text cleaned; ContactError when it would be refused."""
    body = clean(body)
    email = str(email or "").strip()[:254]
    if len(body) < 10:
        raise ContactError("Please write a little more.")
    if len(body) > max_length:
        raise ContactError("The message is too long.")
    if email and not EMAIL.match(email):
        raise ContactError("That email address does not look right.")
    if len(LINK.findall(body)) > max_links:
        raise ContactError("Too many links in the message.")
    return body


def _room(s: Any, address: str, per_hour: int) -> None:
    """ContactError when ``per_hour`` messages came from this address in the last hour."""
    recent = s.scalar(
        select(func.count(Message.id)).where(
            Message.address == address, Message.created_at > utcnow() - timedelta(hours=1)
        )
    )
    if recent >= per_hour:
        raise ContactError(TOO_MANY)


def may_send_photos(db: Any, address: str, per_hour: int, tries: int) -> None:
    """A message with photos, before they are read: within the hour's messages, and within its
    tries (each counted here, sent or refused: reading a photo costs more than keeping a
    message). ContactError when not."""
    from nest_auth import make_throttle  # noqa: PLC0415 - counted in the database, for every worker

    with db.session() as s:
        _room(s, address, per_hour)
    counter = make_throttle(db, None, per_hour + tries, 3600)
    key = f"contact-photos|{address}"
    if counter.blocked(key):
        raise ContactError(TOO_MANY)
    counter.fail(key)


def add(
    db: Any,
    *,
    name: str,
    email: str,
    topic: str,
    about: str,
    body: str,
    address: str,
    allowed_topics: list[str],
    max_length: int,
    max_links: int,
    per_hour: int,
    consent: bool = False,
    user_id: int | None = None,
    admission: Admission | None = None,
) -> tuple[int, bool]:
    """A message kept: its id, and whether it is new (False: the same sent twice, kept once);
    ContactError when it is refused. ``admission``: with the setting ``check``, what lets it in."""
    body = check(email=email, body=body, max_length=max_length, max_links=max_links)
    name = clean(name).replace("\n", " ")[:120]
    email = str(email or "").strip()[:254]
    if allowed_topics and topic not in allowed_topics:
        topic = allowed_topics[-1]
    values = {"name": name, "email": email, "topic": topic[:40], "about": about_path(about), "body": body, "address": address,
              "consent": bool(consent), "user_id": user_id}  # fmt: skip
    try:
        return _keep(db, values, per_hour, admission)
    except IntegrityError:  # one form sent twice at once, the other was first
        if admission is None:
            raise
        return _keep(db, values, per_hour, admission)


def _keep(db: Any, values: dict[str, Any], per_hour: int, admission: Admission | None) -> tuple[int, bool]:
    address, body = values["address"], values["body"]
    with db.session() as s, s.begin():
        if admission is not None and (same := admission.again(s, values)) is not None:
            return same, False
        _room(s, address, per_hour)
        same = s.scalar(
            select(Message.id).where(
                Message.address == address,
                Message.body == body,
                Message.created_at > utcnow() - timedelta(days=1),
            )
        )
        if same is not None:  # sent twice (a double click, a page sent again): kept once
            return same, False
        row = Message(**values, **(admission.let_in(s, values) if admission is not None else {}))
        s.add(row)
        s.flush()
        return row.id, True


def forget_addresses(db: Any) -> int:
    """Where the messages came from, forgotten once it no longer limits anything: a day after them, twice
    that to be sure. The messages stay."""
    with db.session() as s, s.begin():
        old = Message.created_at < utcnow() - timedelta(days=2)
        return s.execute(update(Message).where(Message.address != "", old).values(address="", near="")).rowcount or 0


def _within(reach: Any, q: Any) -> Any:
    """A query of messages, kept to the subjects someone reads (subjects.Reach; None: all)."""
    return q if reach is None else reach.within(q)


def listing(db: Any, status: str = "new", limit: int = 200, reach: Any = None) -> list[Message]:
    with db.session() as s:
        q = select(Message).order_by(Message.created_at.desc()).limit(limit)
        if status in STATUSES:
            q = q.where(Message.status == status)
        return list(s.scalars(_within(reach, q)))


def with_photos(db: Any, limit: int = 200, reach: Any = None) -> list[Message]:
    """The messages with photos waiting to be published or rejected."""
    from nest_contact.models import Photo  # noqa: PLC0415

    with db.session() as s:
        waiting = select(Photo.message_id).where(Photo.status == "pending")
        q = select(Message).where(Message.id.in_(waiting)).order_by(Message.created_at.desc()).limit(limit)
        return list(s.scalars(_within(reach, q)))


def title_of(path: str) -> str:
    """A title for a page's gallery from its address: /localitati/feldru/ -> "Feldru"."""
    last = [p for p in str(path or "").split("/") if p]
    return last[-1].replace("-", " ").strip().capitalize() if last else ""


def counts(db: Any, reach: Any = None) -> dict[str, int]:
    with db.session() as s:
        rows = s.execute(_within(reach, select(Message.status, func.count(Message.id)).group_by(Message.status))).all()
    return {k: n for k, n in rows}


def one(db: Any, message_id: int, *, read: bool = False, reach: Any = None) -> Message | None:
    """A message, marked read when it is opened (``read``); None too when its subject is not in ``reach``."""
    with db.session() as s, s.begin():
        row = s.get(Message, message_id)
        if row is not None and reach is not None and row.topic not in reach:
            return None
        if row is not None and read and row.status == "new":
            row.status, row.read_at = "read", utcnow()
        if row is not None:
            s.flush()
            s.expunge(row)
        return row


def set_status(db: Any, message_id: int, status: str) -> None:
    with db.session() as s, s.begin():
        row = s.get(Message, message_id)
        if row is not None and status in STATUSES:
            row.status = status


def all_right(db: Any, message_id: int) -> bool:
    """A message looked at (its state "check") made a new one; True for the one who did it, of two at once."""
    with db.session() as s, s.begin():
        row = update(Message).where(Message.id == message_id, Message.status == "check").values(status="new")
        return bool(s.execute(row).rowcount)


def unmailed(db: Any, reach: Any = None) -> int:
    """How many new messages were not mailed because the day's limit was reached."""
    with db.session() as s:
        return s.scalar(_within(reach, select(func.count(Message.id)).where(Message.status == "new", Message.mail == "over"))) or 0


def remove(db: Any, message_id: int, storage: Any = None) -> None:
    """A message deleted, its photos' files with it."""
    from nest_contact import photos  # noqa: PLC0415

    photos.forget(db, storage, [message_id])
    with db.session() as s, s.begin():
        s.execute(delete(Message).where(Message.id == message_id))


def forget_old(db: Any, keep_days: int, storage: Any = None) -> int:
    """The messages older than ``keep_days`` deleted (they hold personal data), their
    photos' files with them; how many."""
    from nest_contact import photos  # noqa: PLC0415

    if keep_days <= 0:
        return 0
    cutoff = utcnow() - timedelta(days=keep_days)
    with db.session() as s:
        old = list(s.scalars(select(Message.id).where(Message.created_at < cutoff)))
    if not old:
        return 0
    photos.forget(db, storage, old)
    with db.session() as s, s.begin():
        gone = s.execute(delete(Message).where(Message.id.in_(old)))
        return gone.rowcount or 0


def written_by(db: Any, user_id: int) -> list[Message]:
    """The messages a member signed with their account."""
    with db.session() as s:
        return list(s.scalars(select(Message).where(Message.user_id == user_id).order_by(Message.id)))


def erase(db: Any, user_id: int, storage: Any = None) -> int:
    """The messages a member signed with their account deleted, their photos' files with them; how many."""
    from nest_contact import photos  # noqa: PLC0415

    ids = [m.id for m in written_by(db, user_id)]
    if ids:
        photos.forget(db, storage, ids)
        with db.session() as s, s.begin():
            s.execute(delete(Message).where(Message.id.in_(ids)))
    return len(ids)


def waiting(db: Any, reach: Any = None, statuses: tuple[str, ...] = ("new", "check")) -> tuple[int, Any]:
    """How many wait for somebody of the team, and since when: the new, and those to be looked at first."""
    q = select(func.count(Message.id), func.min(Message.created_at)).where(Message.status.in_(statuses))
    with db.session() as s:
        return s.execute(_within(reach, q)).one()
