"""A post quoted in the answer to it (the setting ``answers``): how it is kept, and how it is shown.

Kept in the answer's own text, so that one who edits it sees what is there::

    > Ana (/forum/p/12):
    > The words quoted,
    > a line each.

Only these lines are understood, a first one that names and leads to a post, then its words; every other text stays as it was
typed. The server writes them (``compose``), from the post itself; since anybody may type the same, a quote is shown as one only
where that post has those words, or had them since the answer was written (``seen``): nobody is made to say what they did not. Shown,
the name is the one its writer has now, and the link is made here, from the post's number alone. Posts written in the editor carry
their quotes as the HTML it gives, which this leaves as it is."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from markupsafe import Markup, escape
from sqlalchemy import select

from nest.text import clip, html_to_text, only_emoji, render_plain, smileys, smileys_html, unmarked
from nest_forum.models import Post, PostEdit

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
    typed: str = ""  # of a quote: its lines, as they stand in the post


@dataclass(frozen=True)
class Look:
    """Whose colour a post has, a quote of it and the strip while one answers it: a number from 0 to 7 (the class
    ``forum-tone-3``), and the colour of their icon where they show one."""

    tone: int = 0
    ink: str = ""


@dataclass(frozen=True)
class Quoted:
    """The posts quoted on a page as this reader sees them: ``names`` of those they may read, ``blocked`` those whose
    writer they blocked. Any other is no longer there, whatever became of it. ``looks``: whose colour each quote has. ``not_said``:
    the quotes (a post, the words) of what that post never said: they are shown as the text they were typed as."""

    base: str = ""
    names: dict[int, str] = field(default_factory=dict)
    blocked: Collection[int] = ()
    gone_says: str = ""
    blocked_says: str = ""
    looks: dict[int, Look] = field(default_factory=dict)
    not_said: Collection[tuple[int, str]] = ()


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
        said, begins = [], at
        at += 1
        while at < len(lines) and lines[at].startswith(">") and HEAD.match(lines[at].rstrip()) is None:
            said.append(lines[at][1:].removeprefix(" "))
            at += 1
        if "\n".join(own).strip():
            out.append(Part("\n".join(own)))
        own = []
        out.append(Part("\n".join(said).strip(), int(head["id"]), head["who"], "\n".join(lines[begins:at])))
    if "\n".join(own).strip():
        out.append(Part("\n".join(own)))
    return out


def own_words(text: str) -> str:
    """What its writer said, without what is quoted in it."""
    text = str(text or "")
    if "/p/" not in text:
        return text
    return "\n\n".join(p.text.strip() for p in parts(text) if not p.id)


def _short(text: str, most: int) -> str:
    return text if len(text) <= most else re.sub(r"\s+\S*$", "", clip(text, most)) + "…"


def first_words(p: Post, most: int = FIRST_WORDS, *, faces: bool = False, marks: bool = False) -> str:
    """The beginning of a post, in one line; ``faces``: with its typed faces as emoji; ``marks``: without the marks of what is bold."""
    words = _words(p.body)
    words = smileys(words) if faces else words
    return _short(" ".join((unmarked(words) if marks else words).split()), most)


def _words(body: str) -> str:
    """A post's own words as text: a quote is never quoted again."""
    from nest_forum import finding  # noqa: PLC0415 - which reads the quotes too

    if body.lstrip().startswith("<"):
        return finding.plain(re.sub(r"<blockquote\b.*?</blockquote>", "", body, flags=re.S | re.I))
    return own_words(body)


def _has(body: str, said: str) -> bool:
    """Whether a post with this text has these words, as it was typed or as it is shown, however the lines are broken."""
    said, words = " ".join(said.split()), _words(body)
    return any(said in " ".join(x.split()) for x in (words, smileys(words), unmarked(words), unmarked(smileys(words))))


def compose(p: Post, who: str, href: str, chosen: str, body: str, *, html: bool = False, wrote: str = "", marks: bool = False) -> str:
    """An answer to ``p`` as it is kept: its words (``chosen``, when they are indeed in it), then ``body``. ``html``: as
    the editor would have written it. ``marks``: its words without the marks of what is bold, for one could be cut in two."""
    words, chosen = _words(p.body).strip(), chosen.strip()
    words = unmarked(words) if marks else words
    if chosen and _has(p.body, chosen):
        words = _short(chosen, CHOSEN)
    else:
        words = _short(words, WORDS)
    lines = [line.rstrip() for line in re.sub(r"\n\s*\n", "\n", words.replace("\r\n", "\n")).split("\n")]
    who = " ".join(who.split())[:120] or "?"
    if html:
        said = Markup("<br>").join(lines)
        return str(Markup('<blockquote><p><a href="{}">{}</a> {}:</p><p>{}</p></blockquote>').format(href, who, wrote, said)) + body
    # (a line of theirs that would begin a quote of its own stays one of their words)
    return "\n".join([f"> {who} ({href}):", *(f">  {line}" if HEAD.match(f"> {line}") else f"> {line}" for line in lines)]) + f"\n\n{body.strip()}"


def seen(db: Any, base: str, topic_id: int, rows: Collection[Post], blocked: Collection[int], *, gone_says: str, blocked_says: str) -> tuple[Quoted, dict[int, int]]:
    """What a page needs to show the quotes in these posts of a topic, and who wrote each post quoted, for ``names`` to be
    filled. One hidden, deleted or of another topic is not among them: no quote says what became of it."""
    quotes: dict[tuple[int, str], datetime] = {}  # and when the first answer with each was written
    for p in rows:
        for x in parts(p.body) if "/p/" in (p.body or "") else ():
            if x.id:
                quotes[(x.id, x.text)] = min(quotes.get((x.id, x.text), p.created_at), p.created_at)
    if not quotes:
        return Quoted(base, {}, (), gone_says, blocked_says), {}
    with db.session() as s:
        q = select(Post).where(Post.id.in_({i for i, _said in quotes}), Post.topic_id == topic_id, Post.hidden.is_(False))
        found = {p.id: p for p in s.scalars(q)}
        not_said = {(i, said) for i, said in quotes if i in found and not _said(found[i].body, said)}
        if not_said:  # corrected since, or never said
            edits: dict[int, list[PostEdit]] = {}
            for e in s.scalars(select(PostEdit).where(PostEdit.post_id.in_({i for i, _said in not_said})).order_by(PostEdit.id)):
                edits.setdefault(e.post_id, []).append(e)
            for i, said in list(not_said):
                had = edits.get(i, [])
                until = [*(e.edited_at for e in had[1:]), found[i].edited_at or found[i].created_at]
                # (what it no longer said when the answer was written is not told by a guess either)
                if any(end >= quotes[(i, said)] and _said(e.body, said) for e, end in zip(had, until, strict=False)):
                    not_said.discard((i, said))
    shut = {i for i, p in found.items() if p.author_id in blocked}
    return Quoted(base, {}, shut, gone_says, blocked_says, not_said=not_said), {i: p.author_id for i, p in found.items() if i not in shut}


def _said(body: str, said: str) -> bool:
    return _has(body, said) or (said.endswith("…") and _has(body, said[:-1]))  # (the mark of words left out: ``_short``)


def render(text: str, quoted: Quoted | None = None, base: str = "", *, faces: bool = False, marks: bool = False) -> Markup:
    """A plain post as HTML: its text as any plain text, a quote in it as a quote. Without ``quoted`` (a page that does not
    say who reads it) the name is the one it was written with. ``faces``: its typed faces as emoji. They are looked for in each piece,
    never in the name over a quote: a piece is whole lines, and a face is reckoned within its line, so it is as in the whole text."""
    if "/p/" not in text:
        return own(text, faces=faces, marks=marks)
    pieces = [Part(p.typed) if quoted is not None and (p.id, p.text) in quoted.not_said and p.id in quoted.names else p for p in parts(text)]
    alone = only_emoji(smileys("\n".join(p.text for p in pieces if not p.id))) if faces else False
    out = []
    for p in pieces:
        if not p.id:
            out.append(_own(p.text, faces, alone, marks))
        elif quoted is not None and p.id in quoted.blocked:
            out.append(Markup('<blockquote class="forum-q forum-q-gone"><p>{}</p></blockquote>').format(quoted.blocked_says))
        elif quoted is not None and p.id not in quoted.names:
            out.append(Markup('<blockquote class="forum-q forum-q-gone"><p>{}</p></blockquote>').format(quoted.gone_says))
        else:
            who = quoted.names[p.id] if quoted is not None else p.who
            words = smileys(p.text) if faces else p.text
            said = Markup("<br>").join(escape(line) for line in (unmarked(words) if marks else words).split("\n"))
            look = quoted.looks.get(p.id) if quoted is not None else None
            whose = Markup(' forum-tone-{}"{}').format(look.tone, Markup(' data-ink="{}"').format(look.ink) if look.ink else "") if look is not None else Markup('"')
            out.append(Markup('<blockquote class="forum-q{}><p class="forum-q-who"><a href="{}/p/{}">{}</a></p><p class="forum-q-words">{}</p></blockquote>').format(
                whose, quoted.base if quoted is not None else base, p.id, who, said))
    return Markup("").join(out)


def rich(html: Markup) -> Markup:
    """The editor's HTML, already cleaned, with its typed faces as emoji."""
    html = smileys_html(html)
    alone = "<img" not in html and "<blockquote" not in html and only_emoji(html_to_text(html))
    return Markup('<div class="smileys-only">{}</div>').format(html) if alone else html


def own(text: str, *, faces: bool = False, marks: bool = False) -> Markup:
    """Plain text without quotes; with ``faces``, one of nothing but one to three emoji larger (the smileys module's class)."""
    return _own(text, faces, faces and only_emoji(smileys(text)), marks)


def _own(text: str, faces: bool, alone: bool, marks: bool = False) -> Markup:
    shown = render_plain(text, faces=faces, marks=marks)
    return Markup('<div class="smileys-only">{}</div>').format(shown) if alone else shown
