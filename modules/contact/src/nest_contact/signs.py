"""Why a message that came through is looked at first (the state "check", with the setting ``check``): it is kept and
shown, not mailed, until one of the team says it is all right. Few signs, each one a sentence to whoever reads it; no
marks added up, nothing asked elsewhere.

    same      the same words, or nearly, came lately from another address, by somebody else (or by one writer, from several)
    links     links to other sites, in a message sent without scripts (by the question)
    alphabet  no letter of an alphabet the site's languages are written in
    near      many messages in a few minutes from neighbouring addresses
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from nest_contact.models import Message, utcnow

WHY = {
    "same": "The same words, or nearly the same, came lately from somewhere else too.",
    "links": "It has links to other sites and was sent from a browser without scripts.",
    "alphabet": "It is written in an alphabet the site's languages do not use.",
    "near": "Many messages came within a few minutes from neighbouring addresses.",
}

ENOUGH = 60  # letters: under these, two people may well say the same ("I cannot sign in to my account")
ALIKE = 0.7  # of the runs of three words of both texts, how many are in both
LATELY = timedelta(days=2)  # as long as the hash of an address is kept
COMPARED = 100  # messages
AT_ONCE = timedelta(minutes=10)
LINKED = re.compile(r"(?:https?://|\bwww\.)([^\s/\\?#<>\"']+)", re.I)
READ = 2000  # letters of a text that are compared: the longest cost no more than a page

# The alphabets of the languages not written in Latin letters (as Unicode names them); any other language: Latin.
ALPHABETS = {
    "ARABIC": "ar fa ur ps ckb ug sd", "ARMENIAN": "hy", "BENGALI": "bn as", "CYRILLIC": "ru uk bg be mk sr kk ky mn tg tt",
    "DEVANAGARI": "hi mr ne sa", "ETHIOPIC": "am ti", "GEORGIAN": "ka", "GREEK": "el", "GUJARATI": "gu", "GURMUKHI": "pa",
    "HANGUL": "ko", "HEBREW": "he yi", "HIRAGANA": "ja", "KATAKANA": "ja", "CJK": "zh ja ko yue", "KANNADA": "kn", "KHMER": "km",
    "LAO": "lo", "MALAYALAM": "ml", "MYANMAR": "my", "ORIYA": "or", "SINHALA": "si", "TAMIL": "ta", "TELUGU": "te", "THAI": "th",
    "TIBETAN": "bo dz",
}  # fmt: skip
BOTH = {"sr", "mn", "kk"}  # written in Latin letters too


def alphabets(languages: Iterable[str]) -> set[str]:
    used = set()
    for language in (tag.lower().partition("-")[0] for tag in languages):
        own = {name for name, tags in ALPHABETS.items() if language in tags.split()}
        used |= own | ({"LATIN"} if not own or language in BOTH else set())
    return used


def foreign(text: str, languages: Iterable[str]) -> bool:
    """Whether every letter is of an alphabet none of these languages uses (a link says nothing of it)."""
    letters = [c for c in unicodedata.normalize("NFKC", LINKED.sub(" ", text)) if c.isalpha()]
    used = alphabets(languages)
    return bool(letters) and not any(unicodedata.name(c, "").partition(" ")[0] in used for c in letters)


def elsewhere(text: str, host: str) -> bool:
    """Whether it links to another site than this one."""
    # what stands before an @ is a name, not the site
    bare = lambda name: name.lower().rpartition("@")[2].partition(":")[0].removeprefix("www.").rstrip(".,;)")  # noqa: E731
    return any(bare(name) != bare(host) for name in LINKED.findall(text))


def words(text: str) -> list[str]:
    """A text's beginning as it is compared: small letters, without accents, signs and numbers."""
    apart = unicodedata.normalize("NFKD", text[:READ].casefold())[: 2 * READ]  # one sign may stand for eighteen letters
    return re.findall(r"[^\W\d_]+", "".join(c for c in apart if not unicodedata.combining(c)))


def _runs(said: list[str]) -> set[tuple[str, ...]]:
    return {tuple(said[i : i + 3]) for i in range(max(1, len(said) - 2))}


def alike(one: list[str], other: list[str]) -> bool:
    """Whether two texts are the same, or nearly: a name or a word changed here and there."""
    if one == other:
        return True
    a, b = _runs(one), _runs(other)
    return len(a & b) >= ALIKE * len(a | b)


def _elsewhere_too(s: Any, said: list[str], address: str, email: str, user_id: int | None) -> bool:
    """Whether somebody else said this lately, from another address. One writer (the same email or account) who says it again
    from another network, a word corrected, is no sign; from a third one, it is: anybody may write an email there."""
    others = (select(Message.body, Message.address, Message.email, Message.user_id)
              .where(Message.address != "", Message.address != address, Message.created_at > utcnow() - LATELY)
              .order_by(Message.id.desc()).limit(COMPARED))  # fmt: skip
    own = set()
    for body, where, mail, user in s.execute(others):
        if alike(said, words(body)):
            if not (email and mail == email) and not (user_id and user == user_id):
                return True
            own.add(where)
    return len(own) > 1


def of(s: Any, *, body: str, address: str, email: str = "", user_id: int | None = None, near: str, by_question: bool, crowd: int,
       languages: Iterable[str], host: str) -> list[str]:  # fmt: skip
    """The signs a message has, before it is kept; ``crowd``: how many from one neighbourhood at once are many."""
    out, said = [], words(body)
    if sum(map(len, said)) >= ENOUGH and _elsewhere_too(s, said, address, email, user_id):
        out.append("same")
    if by_question and elsewhere(body, host):
        out.append("links")
    if foreign(body, languages):
        out.append("alphabet")
    if s.scalar(select(func.count(Message.id)).where(Message.near == near, Message.created_at > utcnow() - AT_ONCE)) >= crowd:
        out.append("near")
    return out
