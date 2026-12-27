"""A post quoted in the answer to it (the setting ``answers``): how it is kept, and how it is shown.

Kept in the answer's own text, so that one who edits it sees what is there::

    > Ana (/forum/p/12):
    > The words quoted,
    > a line each.

Only these lines are understood, a first one that names and leads to a post, then its words; every other text stays as it was
typed. The server writes them (``compose``), from the post itself: nobody is made to say what they did not. Shown, the name is
the one its writer has now, and the link is made here, from the post's number alone. Posts written in the editor carry their quotes
as the HTML it gives, which this leaves as it is."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from markupsafe import Markup, escape
from sqlalchemy import select

from nest.text import render_plain
from nest_forum.models import Post

HEAD = re.compile(r"^> (?P<who>\S[^\n]{0,119}) \([^\s()]{0,200}/p/(?P<id>\d{1,10})\):$")
FIRST_WORDS = 90  # shown above the box where one answers
WORDS = 300  # quoted of a post when nothing in it was chosen
CHOSEN = 600  # and at most of what was chosen


@dataclass(frozen=True)
class Part:
    """A piece of a post's text: its writer's own (``id`` 0), or the words quoted of another post."""

    text: str
    id: int = 0
    who: str = ""


@dataclass(frozen=True)
class Quoted:
    """The posts quoted on a page as this reader sees them: ``names`` of those they may read, ``blocked`` those whose
    writer they blocked. Any other is no longer there, whatever became of it."""

    base: str = ""
    names: dict[int, str] = field(default_factory=dict)
    blocked: Collection[int] = ()
    gone_says: str = ""
    blocked_says: str = ""


def parts(text: str) -> list[Part]:
    """A post's text in its pieces, in order."""
    out: list[Part] = []
    own: list[str] = []
    lines, at = str(text or "").replace("\r\n", "\n").split("\n"), 0
    while at < len(lines):
        head = HEAD.match(lines[at].rstrip())
        if head is None:
            own.append(lines[at])
            at += 1
            continue
        said = []
        at += 1
        while at < len(lines) and lines[at].startswith(">") and HEAD.match(lines[at].rstrip()) is None:
            said.append(lines[at][1:].removeprefix(" "))
            at += 1
        if "\n".join(own).strip():
            out.append(Part("\n".join(own)))
        own = []
        out.append(Part("\n".join(said).strip(), int(head["id"]), head["who"]))
    if "\n".join(own).strip():
        out.append(Part("\n".join(own)))
    return out


def own_words(text: str) -> str:
    """What its writer said, without what is quoted in it."""
    text = str(text or "")
    if "/p/" not in text:
        return text
    return "\n\n".join(p.text.strip() for p in parts(text) if not p.id)


def ids_in(texts: Collection[str]) -> set[int]:
    return {p.id for text in texts if "/p/" in str(text or "") for p in parts(text) if p.id}


def _short(text: str, most: int) -> str:
    return text if len(text) <= most else re.sub(r"\s+\S*$", "", text[:most]) + "…"


def first_words(p: Post, most: int = FIRST_WORDS) -> str:
    """The beginning of a post, in one line."""
    return _short(" ".join(_words(p).split()), most)


def _words(p: Post) -> str:
    """A post's own words as text: a quote is never quoted again."""
    from nest_forum import finding  # noqa: PLC0415 - which reads the quotes too

    if p.body.lstrip().startswith("<"):
        return finding.plain(re.sub(r"<blockquote\b.*?</blockquote>", "", p.body, flags=re.S | re.I))
    return own_words(p.body)


def compose(p: Post, who: str, href: str, chosen: str, body: str, *, html: bool = False, wrote: str = "") -> str:
    """An answer to ``p`` as it is kept: its words (``chosen``, when they are indeed in it), then ``body``. ``html``: as
    the editor would have written it."""
    words, chosen = _words(p).strip(), chosen.strip()
    if chosen and " ".join(chosen.split()) in " ".join(words.split()):
        words = _short(chosen, CHOSEN)
    else:
        words = _short(words, WORDS)
    lines = [line.rstrip() for line in re.sub(r"\n\s*\n", "\n", words.replace("\r\n", "\n")).split("\n")]
    who = " ".join(who.split())[:120] or "?"
    if html:
        said = Markup("<br>").join(lines)
        return str(Markup('<blockquote><p><a href="{}">{}</a> {}:</p><p>{}</p></blockquote>').format(href, who, wrote, said)) + body
    return "\n".join([f"> {who} ({href}):", *(f"> {line}" for line in lines)]) + f"\n\n{body.strip()}"


def seen(db: Any, base: str, topic_id: int, bodies: Collection[str], blocked: Collection[int], *, gone_says: str, blocked_says: str) -> tuple[Quoted, dict[int, int]]:
    """What a page needs to show the quotes in these posts of a topic, and who wrote each post quoted, for ``names`` to be
    filled. One hidden, deleted or of another topic is not among them: no quote says what became of it."""
    ids = ids_in(bodies)
    found: dict[int, int] = {}
    if ids:
        with db.session() as s:
            q = select(Post.id, Post.author_id).where(Post.id.in_(ids), Post.topic_id == topic_id, Post.hidden.is_(False))
            found = dict(s.execute(q).all())
    shut = {i for i, author in found.items() if author in blocked}
    return Quoted(base, {}, shut, gone_says, blocked_says), {i: a for i, a in found.items() if i not in shut}


def render(text: str, quoted: Quoted | None = None, base: str = "") -> Markup:
    """A plain post as HTML: its text as any plain text, a quote in it as a quote. Without ``quoted`` (a page that does not
    say who reads it) the name is the one it was written with."""
    if "/p/" not in text:
        return render_plain(text)
    out = []
    for p in parts(text):
        if not p.id:
            out.append(render_plain(p.text))
        elif quoted is not None and p.id in quoted.blocked:
            out.append(Markup('<blockquote class="forum-q forum-q-gone"><p>{}</p></blockquote>').format(quoted.blocked_says))
        elif quoted is not None and p.id not in quoted.names:
            out.append(Markup('<blockquote class="forum-q forum-q-gone"><p>{}</p></blockquote>').format(quoted.gone_says))
        else:
            who = quoted.names[p.id] if quoted is not None else p.who
            said = Markup("<br>").join(escape(line) for line in p.text.split("\n"))
            out.append(Markup('<blockquote class="forum-q"><p class="forum-q-who"><a href="{}/p/{}">{}</a></p><p class="forum-q-words">{}</p></blockquote>').format(
                quoted.base if quoted is not None else base, p.id, who, said))
    return Markup("").join(out)
