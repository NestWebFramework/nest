"""The check of the contact form (the setting ``check``), with no outside service: a little work the visitor's
browser does by itself, and for those without scripts a question.

The work: a number n for which sha256(stamp + ":" + n) begins with ``check_bits`` zero bits (static/check-worker.js
looks for it). It costs a person nothing they see, and one who sends thousands a computer's time for each. The stamp
is the server's own, signed: good for a day and for one message accepted. Which stamps were used is kept as hashes
until they would have ended anyway. The question is chosen by the stamp, not by who is asked.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_, select

from nest_contact import signs
from nest_contact.models import Message, Spent, utcnow
from nest_contact.service import DAY, ContactError, already, stamp, stamp_age, topics

BITS_MOST = 24  # a mistake in the settings does not ask a phone for an hour's work
TRIES = 10  # wrong answers an hour, from one neighbourhood
ANSWER_MOST = 100  # letters of an answer that are read, as many as the form lets one write


def bits(settings: Mapping[str, Any]) -> int:
    return min(BITS_MOST, max(1, int(settings.get("check_bits") or 0)))


def worked(value: str, n: str, bits: int) -> bool:
    """Whether ``n`` is the work done for this stamp."""
    if not (n.isascii() and n.isdigit() and len(n) <= 16):
        return False
    return int.from_bytes(hashlib.sha256(f"{value}:{n}".encode()).digest()) >> (256 - bits) == 0


def plain(text: str) -> str:
    """An answer as it is compared: no capitals, no accents, no spaces nor signs."""
    apart = unicodedata.normalize("NFKD", str(text or "")[:ANSWER_MOST].casefold())
    return "".join(c for c in apart if c.isalnum())


def questions(raw: Any) -> list[tuple[str, frozenset[str]]]:
    """The setting check_questions: "Question = answer | answer; ..."."""
    said = ((q, frozenset(filter(None, map(plain, answers.split("|"))))) for q, answers in topics(raw))
    return [(q, answers) for q, answers in said if answers]


def asked(secret: str, value: str, among: list[tuple[str, frozenset[str]]]) -> tuple[str, frozenset[str]] | None:
    """The question that goes with this stamp, and its answers; None where there are none."""
    if not among:
        return None
    return among[int.from_bytes(hmac.new(secret.encode(), f"contact-ask:{value}".encode(), hashlib.sha256).digest()[:8]) % len(among)]


def fresh(secret: str, waited: float, *, seen: str, among: list[tuple[str, frozenset[str]]], another: bool = False) -> str:
    """A new stamp for a form sent back, which asks the same question as the one before (its answer is still there), or
    ``another``. Who sends a form back has already waited: it may be sent again at once."""
    before, value = asked(secret, seen, among), ""
    for _ in range(200):
        value = stamp(secret, time.time() - waited)
        if len(among) < 2 or (asked(secret, value, among) != before) is another:
            break
    return value


def _key(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Ask(ContactError):
    """No work done, nor the question answered: the form is shown again with the question, scripts or not."""


class Used(ContactError):
    """A form sent once more with other words: a new one is needed."""


@dataclass(frozen=True)
class Admission:
    """What lets one message in: its stamp, used once, and what is looked at in it (signs.py)."""

    secret: str
    stamp: str
    near: str  # its neighbourhood, hashed
    by_question: bool
    per_hour: int
    languages: Sequence[str]
    host: str

    def again(self, s: Any, values: dict[str, Any]) -> int | None:
        """The message already kept, when this is the same one (service.already): by the same address, form, email or
        account, from wherever (a phone that lost its network between two tries). Used: the form sent another."""
        spent = s.get(Spent, _key(self.stamp)) is not None
        writer = [Message.address == values["address"]]
        writer += [getattr(Message, k) == values[k] for k in ("email", "user_id") if values[k]]
        q = select(Message.id).where(*already(values))
        same = s.scalar((q if spent else q.where(or_(*writer))).limit(1))
        if spent and same is None:
            raise Used("This form was already sent once. Please press Send again.")
        return same

    def let_in(self, s: Any, values: dict[str, Any]) -> dict[str, str]:
        """The stamp marked used, in the message's own transaction: a message refused leaves it good, and of two at
        once the database lets one in (IntegrityError). What the message is kept with besides its words."""
        why = signs.of(s, body=values["body"], address=values["address"], email=values["email"], user_id=values["user_id"],
                       near=self.near, by_question=self.by_question, crowd=max(6, 2 * self.per_hour), languages=self.languages, host=self.host)  # fmt: skip
        s.execute(delete(Spent).where(Spent.until < utcnow()))
        s.add(Spent(key=_key(self.stamp), until=utcnow() + timedelta(seconds=DAY - (stamp_age(self.secret, self.stamp) or 0) + 60)))
        s.flush()
        return {"near": self.near, "why": " ".join(why), "status": "check" if why else "new"}


def forget_spent(db: Any, now: datetime | None = None) -> int:
    """The used stamps that would have ended by now."""
    with db.session() as s, s.begin():
        return s.execute(delete(Spent).where(Spent.until < (now or utcnow()))).rowcount or 0


def problems(settings: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """What the settings say of questions nobody could answer, in English."""
    good = {q for q, _ in questions(settings.get("check_questions"))}
    parts = [p.strip() for p in str(settings.get("check_questions") or "").split(";") if p.strip()]
    return [("The question '{q}' has no answer: Question = answer | answer.", {"q": q[:80]})
            for q in (p.partition("=")[0].strip() for p in parts) if q not in good]  # fmt: skip
