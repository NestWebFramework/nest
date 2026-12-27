"""@name in what somebody writes: where the names are, whose they are, and how they are marked.

Nothing here knows of posts, boards or readers, so any module may ask it, through ``people.named`` (see ``setup``). Two steps,
because the accounts are asked in between::

    tries = [t for text in texts for t in candidates([text])]     # what each @ may mean
    known = people(nest, db, tries)                               # {a name as it is compared: whose}
    spans([text], known)                                          # where the names stand

A name counts as typed whole: the longest one that somebody has, up to where a word ends ("@Ana Maria," is Ana Maria where there is
one, else Ana; "@Anamaria" is never Ana). A name two members have is nobody's. Names are compared as ``nest_auth`` compares them:
whatever their case, ş as ș, nothing invisible.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from html import unescape
from typing import Any

from markupsafe import Markup, escape
from nest_auth import find_named, find_user, tidy_name

MOST = 5  # members named in one text; whoever comes after them is not
TRIED = 12  # signs @ looked at in one text (the others are left as text)
ENDS = 8  # and places where the name after one may end
LONG = 80  # characters of a name, as typed
ASKED = 150  # names asked about at once, for a page
READ = 60  # of which those not in ASCII, for which every name may be read
KEPT = 600  # seconds that what was found is kept
_AT = re.compile(r"(?<![\w@])@(?=\w)")
_END = re.compile(r"[.\-]{0,3}(?![\w.\-])")  # a word ends here, whatever dot or dash stands after it
_TAG = re.compile(r"""<(/?)([A-Za-z][A-Za-z0-9]*+)(?:[^<>"']|"[^"]*"|'[^']*')*+>""")
_NOT_IN = ("a", "code", "pre", "blockquote")  # what is quoted was named where it was said

Try = tuple[int, list[tuple[int, str, str]]]  # where an @ stands; of each name it may mean, the longest first: its end, how it is compared, how it was typed


def key(name: str) -> str:
    return tidy_name(name).casefold()


def _tries(text: str) -> Iterator[Try]:
    for m in _AT.finditer(text):
        start, found = m.end(), []
        for end in range(start + 1, min(len(text), start + LONG) + 1):
            last = text[end - 1]
            if last in "\r\n@":
                break
            if last.isspace() or last in ",;:" or not _END.match(text, end) or (end < len(text) and unicodedata.category(text[end])[0] == "M"):
                continue
            found.append((end, key(text[start:end]), text[start:end]))
            if len(found) == ENDS:
                break
        yield m.start(), found[::-1]


def candidates(text: Collection[str]) -> list[Try]:
    """What each @ of a text (its pieces, in order) may mean."""
    out: list[Try] = []
    for piece in text:
        for t in _tries(piece) if "@" in piece else ():
            out.append(t)
            if len(out) == TRIED:
                return out
    return out


def spans(text: Collection[str], known: dict[str, int], most: int = MOST) -> list[list[tuple[int, int, int]]]:
    """Of each piece of a text, where its names stand and whose they are: (start, end, account), the @ with them. ``most``
    different members; one named again is marked again."""
    out, whose, left = [], set(), TRIED
    for piece in text:
        here, at = [], 0
        for start, meant in _tries(piece) if "@" in piece and left else ():
            left -= 1
            found = next(((end, known[k]) for end, k, _typed in meant if k in known), None) if start >= at else None
            if found is not None and (found[1] in whose or len(whose) < most):
                at = found[0]
                whose.add(found[1])
                here.append((start, *found))
            if not left:
                break
        out.append(here)
    return out


class Found:
    """Whose the names asked about lately are (None: nobody's), so that a page seen again asks nothing."""

    def __init__(self) -> None:
        self._kept: dict[tuple[bool, str], tuple[float, int | None]] = {}

    def get(self, accounts: bool, name: str, fresh: bool = False) -> tuple[bool, int | None]:
        at, uid = self._kept.get((accounts, name), (0.0, None))
        known = bool(at) and not fresh and time.monotonic() - at < KEPT
        return known, uid if known else None

    def put(self, accounts: bool, name: str, uid: int | None) -> int | None:
        if len(self._kept) >= 5000:
            self._kept.clear()
        self._kept[(accounts, name)] = (time.monotonic(), uid)
        return uid


def people(nest: Any, db: Any, tries: Collection[Try], *, accounts: bool = True, found: Found | None = None, fresh: bool = False) -> dict[str, int]:
    """Whose the names are that these may mean, by how they are compared. ``accounts``: by the accounts' own names first, then by those the
    application knows its people by (``people.find``); False: by the latter alone, where a text must not tell whose account a name
    belongs to. Without ``people.find`` the accounts' names are all there is. ``found``: what was found lately; ``fresh``: asked anew all the
    same (for what is being written). ASKED names at most are asked about at once: the others are nobody's until the next time."""
    own, found, left = nest.answered("people.find"), found or Found(), [ASKED, READ]
    known: dict[str, int] = {}
    seen: dict[str, int | None] = {}
    for _at, meant in tries:
        for _end, name, typed in meant:
            if name not in seen:
                there, uid = found.get(accounts, name, fresh)
                if not there and name:
                    slow = not name.isascii() and (accounts or not own)
                    if not left[0] or (slow and not left[1]):
                        break  # (never a shorter one in place of one not asked about)
                    left[0] -= 1
                    left[1] -= slow
                    uid = found.put(accounts, name, _whose(nest, db, name, typed.strip(), accounts or not own, own))
                seen[name] = uid
            if seen[name] is not None:
                known[name] = seen[name]  # type: ignore[assignment]
                break
    return known


def _whose(nest: Any, db: Any, name: str, typed: str, accounts: bool, own: bool) -> int | None:
    if accounts:
        # (a database may not know the small letter of Ș: then every name is read, and compared here)
        who = find_user(db, name) if name.isascii() else find_named(db, name)
        if who is not None:
            return who.id
    uid = nest.lookup("people.find", typed) if own else None
    return int(uid) if uid is not None else None


# --- in what a page shows -------------------------------------------------------------------------


def pieces(html: str) -> list[tuple[str, str | None]]:
    """HTML already cleaned, in order: each piece as it is written and, where names are looked for, as it reads; None for a tag, and for
    what stands in a link, in ``code``, in ``pre`` or in a quote."""
    out: list[tuple[str, str | None]] = []
    at, shut = 0, 0
    while at < len(html):
        tag = _TAG.match(html, at)
        if tag:
            if tag[2].lower() in _NOT_IN:
                shut = max(0, shut + (-1 if tag[1] else 1))
            out.append((tag[0], None))
            at = tag.end()
            continue
        if html[at] == "<":  # nothing cleaned has one: left alone from here on
            out.append((html[at:], None))
            break
        end = html.find("<", at)
        end = len(html) if end < 0 else end
        raw = html[at:end]
        out.append((raw, None if shut else unescape(raw)))
        at = end
    return out


@dataclass(frozen=True)
class Named:
    """The names in the texts of a page, as one reader sees them: ``known`` as ``people`` gives them, without those who may not
    read the place; ``me``: the reader."""

    known: dict[str, int] = field(default_factory=dict)
    me: int = 0

    def who(self, html: str) -> list[int]:
        """Whom a text names, in order."""
        said = [text for _raw, text in pieces(html) if text is not None]
        return list(dict.fromkeys(uid for here in spans(said, self.known) for _start, _end, uid in here))

    def marked(self, html: Markup) -> Markup:
        """The text with each name marked: as it was typed, escaped again; everything else byte for byte."""
        if not self.known or "@" not in html:
            return html
        parts = pieces(str(html))
        found = iter(spans([text for _raw, text in parts if text is not None], self.known))
        out = []
        for raw, text in parts:
            here = next(found) if text is not None else []
            if not here:
                out.append(raw)
                continue
            at = 0
            for start, end, uid in here:
                out.append(str(escape(text[at:start])))
                out.append(f'<bdi class="forum-named{" forum-named-me" if uid == self.me else ""}">{escape(text[start:end])}</bdi>')
                at = end
            out.append(str(escape(text[at:])))
        return Markup("".join(out))  # noqa: S704 - cleaned before; what was taken apart is escaped again


def named_in(nest: Any, db: Any, ask: dict[str, Any], found: Found | None = None) -> list[list[dict[str, int]]]:
    """people.named: ``{"texts": [plain text, ...], "most": 5, "accounts": True, "fresh": False}`` → of each text, in order, the names in it:
    ``{"start", "end", "id"}``, in characters, the @ with them. Who may read the place and who blocked whom is the caller's to look at."""
    texts = [str(t or "") for t in ask.get("texts") or ()]
    known = people(nest, db, [t for text in texts for t in candidates([text])], accounts=ask.get("accounts", True) is not False, found=found, fresh=bool(ask.get("fresh")))
    most = max(0, int(ask.get("most", MOST)))
    return [[{"start": a, "end": b, "id": uid} for a, b, uid in spans([text], known, most)[0]] for text in texts]
