"""Small text helpers every content module needs."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from html import unescape
from html.parser import HTMLParser

from markupsafe import Markup, escape


def fold(text: str) -> str:
    """Lower case without diacritics: "Știință" → "stiinta"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def slugify(text: str, *, max_length: int = 190, fallback: str = "item") -> str:
    """An address segment: "Biserica din Morlaca" → "biserica-din-morlaca"."""
    return re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")[:max_length].strip("-") or fallback


_URL = re.compile(r"https?://[^\s<>\"']{1,500}")


def _linked(text: str, link_rel: str) -> str:
    """Text on its way into HTML: escaped, its web addresses links."""
    parts, pos = [], 0
    for m in _URL.finditer(text):
        url = m.group(0).rstrip(".,;:!?)")
        parts.append(str(escape(text[pos : m.start()])))
        parts.append(f'<a href="{escape(url)}" rel="{link_rel}">{escape(url)}</a>')
        pos = m.start() + len(url)
    return "".join([*parts, str(escape(text[pos:]))])


def render_plain(text: str, *, link_rel: str = "nofollow ugc noopener", faces: bool = False, marks: bool = False) -> Markup:
    """Text someone typed, as safe HTML: escaped, paragraphs, line breaks, web links; ``faces``: its ":)" as emoji (``smileys``);
    ``marks``: its ``*words*`` bold, and the like (``marked``)."""
    if faces:
        text = smileys(text)  # (it leaves alone every word with an address in it)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", (text or "").strip()) if p.strip()]
    out = []
    for p in paragraphs:
        said = "".join(_styled(_linked(p[a:b], link_rel), style) for a, b, style in marked(p)) if marks else _linked(p, link_rel)
        out.append("<p>" + said.replace("\n", "<br>") + "</p>")
    return Markup("".join(out))


# --- words marked bold, slanted, struck -------------------------------------------------------------
# As in the messengers people know: *bold*, _slanted_, ~struck~ (doubled, too). The smileys module's script (smileys.js) reads them
# the same way in the browser: a change here is made there too, and tests/marks_cases.json is read by the tests of both.

STYLES = {"*": "b", "_": "i", "~": "s"}
_TAGS = {"b": "strong", "i": "em", "s": "s"}
_MARK = re.compile(r"\*+|_+|~+|\n")
_WHERE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_WHERE_ENDS = ".,;:!?…)]}»”’*_~"  # what ends a sentence, or a mark, not an address


def marked(text: str) -> list[tuple[int, int, str]]:
    """The pieces of a text without its marks: (start, end, style), in order; the style is of the letters b, i, s ("" for none). A mark
    opens before a word and closes after one, within a line; every other ``*``, and those in an address, stay as they are typed. In one
    pass, whatever the text. Text in, places out: escape each piece afterwards."""
    if not any(c in text for c in STYLES):
        return [(0, len(text), "")] if text else []
    hidden = _WHERE.sub(lambda m: "x" * len(m[0].rstrip(_WHERE_ENDS)) + m[0][len(m[0].rstrip(_WHERE_ENDS)) :], text)
    opened: dict[str, tuple[int, int]] = {}
    turns: list[tuple[int, int, str]] = []  # where a mark stands, and the style that begins or ends there
    for m in _MARK.finditer(hidden):
        start, end = m.span()
        if m[0] == "\n":
            opened.clear()
        if m[0] == "\n" or end - start > 2:
            continue
        before, after, kind = hidden[start - 1 : start], hidden[end : end + 1], m[0][0]
        at = opened.get(kind)
        if at and at[1] - at[0] == end - start and not before.isspace() and not after.isalnum():
            opened = {k: x for k, x in opened.items() if x[0] < at[0]}  # (what was opened within it and not closed is no mark)
            turns += (*at, STYLES[kind]), (start, end, STYLES[kind])
        elif after and not after.isspace() and not before.isalnum():
            opened[kind] = (start, end)
    out: list[tuple[int, int, str]] = []
    pos, on = 0, set()
    for start, end, style in sorted(turns):
        if start > pos:
            out.append((pos, start, "".join(sorted(on))))
        on ^= {style}
        pos = end
    if pos < len(text):
        out.append((pos, len(text), "".join(sorted(on))))
    return out


def unmarked(text: str) -> str:
    """The words alone, without the marks: for a line of a list, a notice, a quote."""
    return "".join(text[a:b] for a, b, _style in marked(text or ""))


def _styled(html: str, style: str) -> str:
    for s in reversed(style):
        html = f"<{_TAGS[s]}>{html}</{_TAGS[s]}>"
    return html


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("p", "div", "br", "li", "blockquote", "tr"):
            self.parts.append("\n\n" if tag in ("p", "div", "blockquote") else "\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(markup: str) -> str:
    """Imported HTML as plain text: tags dropped, entities decoded, paragraphs kept."""
    parser = _Text()
    parser.feed(markup or "")
    parser.close()
    text = re.sub(r"[ \t]+", " ", "".join(parser.parts))
    return re.sub(r"\n\s*\n\s*", "\n\n", text).strip()


# --- typed faces and emoji ------------------------------------------------------------------------
# The smileys module's script (smileys.js) does the same in the browser: a change here is made there too, and
# tests/smileys_cases.json is read by the tests of both.

SMILEYS = {
    ":)": "🙂", ":-)": "🙂", ":D": "😄", ":-D": "😄", ";)": "😉", ";-)": "😉", ":(": "🙁", ":-(": "🙁",
    ":'(": "😢", ":’(": "😢", ":P": "😛", ":p": "😛", ":O": "😮", ":o": "😮", "<3": "❤\ufe0f", "XD": "😆", "xD": "😆",
    ":))": "😂", ":-))": "😂", ":((": "😢", ":-((": "😢",
}  # fmt: skip
_FACE = r"[:;]-?\)|:[-'’]?\(|:-?D|:[PpOo]|<3|[Xx]D"
_HAS_FACE = re.compile(_FACE)
_SIGN = re.compile(r"[:;][-'’]?\(+|[:;]-?\)+|:-?D+|:[PpOo]|<3|[Xx]D+|[()]")
_WORD = re.compile(r"[^ \t\n\r\f\v\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\r\n]")
_ADDRESS = re.compile(r"""://|^[("'<\[]*www\.[^.]""")
_DECIMAL = re.compile(r"[.,][0-9]")  # "<3.5"
_NOT_BEFORE = "\"#$%&'()*+-/:;<=>@[\\]^_`{|}~"  # a bracket's face may follow a word at once ("da:)"), but none of these


def _emoji(face: str) -> str | None:
    """Of ":)))" as of ":))", of "XDDD" as of "XD"."""
    last = face[-1]
    once = face.rstrip(last) + last
    return (SMILEYS.get(once + last) if len(face) > len(once) else None) or SMILEYS.get(once)


def _faces(text: str) -> Iterator[tuple[int, int, str]]:
    """Where the typed faces are, and the emoji of each; in one pass, whatever the text."""
    if not _HAS_FACE.search(text):
        return
    opened = 0  # brackets open on this line: the one that closes them is no smile
    for w in _WORD.finditer(text):
        word = w[0]
        if word in "\r\n":
            opened = 0
            continue
        address = _ADDRESS.search(word)
        for m in _SIGN.finditer(word):
            face, end = m[0], m.end()
            closes = min(opened, face.count(")"))  # "(thanks :))": a smile, then the bracket's end
            emoji = _emoji(face[: len(face) - closes]) if len(face) > closes else None
            ends = end == len(word) or (word[end] in ".,!?…" and not _DECIMAL.match(word, end))
            if (
                emoji
                and not address
                and (m.start() == 0 or (face[-1] in "()" and word[m.start() - 1] not in _NOT_BEFORE))
                and ends
            ):
                yield w.start() + m.start(), w.start() + end - closes, emoji
                opened -= closes
            elif face[-1] == "(":
                if face[0] == "(" or not ends:  # ":((" is sad too, and opens nothing
                    opened += face.count("(")
            elif face[-1] == ")":
                opened -= closes


def smileys(text: str) -> str:
    """Plain text with its typed faces as emoji: "da :)" → "da 🙂". Text in, text out: escape it afterwards. Give it the whole
    text, before that is cut in lines, parts or links: "(see here:)" and an address stay as they are."""
    out, at = [], 0
    for start, end, emoji in _faces(text or ""):
        out += text[at:start], emoji
        at = end
    return "".join(out) + text[at:] if out else text


_INLINE = {"a", "abbr", "b", "code", "del", "em", "i", "ins", "mark", "s", "small", "span", "strong", "sub", "sup", "u"}
_TAG = re.compile(r"""</?([A-Za-z][A-Za-z0-9]*+)(?:[^<>"']|"[^"]*"|'[^']*')*+>""")
_ENTITY = re.compile(r"&#?[A-Za-z0-9]++;")


def _said(entity: re.Match[str]) -> str:
    """The character an entity stands for. One of none, of several or of no sense is still one thing, whose ";" is no eye."""
    said = unescape(entity[0]) if len(entity[0]) <= 33 else ""
    return said if len(said) == 1 else "\ufffd"


def smileys_html(markup: str) -> str:
    """The same for HTML already cleaned (an editor's): in its text alone, not in a link, in ``code`` or in ``pre``. The rest
    stays byte for byte; what it is given as Markup it gives as Markup."""
    raw = str(markup or "")
    if not _HAS_FACE.search(_ENTITY.sub(_said, raw)):
        return markup
    text: list[str] = []  # what is read, and of each character: where it is written, and in which piece of text
    starts: list[int] = []
    ends: list[int] = []
    pieces: list[int] = []

    def read(said: str, start: int, end: int, piece: int) -> None:
        text.append(said)
        whole = len(said) != end - start
        starts.extend([start] if whole else range(start, end))
        ends.extend([end] if whole else range(start + 1, end + 1))
        pieces.extend([piece] * len(said))

    at, piece, shut = 0, 0, 0
    while at < len(raw):
        tag = _TAG.match(raw, at)
        if tag:
            name = tag[1].lower()
            if name in ("a", "code", "pre"):
                shut = max(0, shut + (-1 if raw[at + 1] == "/" else 1))
            if name not in _INLINE:
                read("\n", at, tag.end(), 0)
            at, piece = tag.end(), piece + 1
            continue
        if raw[at] == "<":  # nothing cleaned has one: left alone from here on
            break
        end = raw.find("<", at)
        end = len(raw) if end < 0 else end
        mine = 0 if shut else piece + 1
        for m in _ENTITY.finditer(raw, at, end):
            read(raw[at : m.start()], at, m.start(), mine)
            read(_said(m), m.start(), m.end(), mine)
            at = m.end()
        read(raw[at:end], at, end, mine)
        at = end
    out, at = [], 0
    for start, end, emoji in _faces("".join(text)):
        if pieces[start] and pieces[start] == pieces[end - 1]:
            out += raw[at : starts[start]], emoji
            at = ends[end - 1]
    return type(markup)("".join(out) + raw[at:]) if out else markup


_EMOJI = (
    "(?:[\U0001f000-\U0001f1e5\U0001f200-\U0001f3fa\U0001f400-\U0001faff\u231a\u231b\u23e9-\u23f3\u23f8-\u23fa\u2600-\u27bf"
    "\u2b05-\u2b07\u2b1b\u2b1c\u2b50\u2b55]|[\u00a9\u00ae\u203c\u2049\u2122\u2139\u2190-\u21ff\u25a0-\u25ff\u2934\u2935\u3030\u303d"
    "\u3297\u3299](?=\ufe0f))[\ufe0f\U0001f3fb-\U0001f3ff]{0,2}[\U000e0020-\U000e007f]{0,8}"
)
_ONE = rf"(?:{_EMOJI}(?:\u200d{_EMOJI}){{0,9}}|[\U0001f1e6-\U0001f1ff]{{2}}|[0-9#*]\ufe0f?\u20e3)"
_ONLY = re.compile(rf"(?:{_ONE}[ \t\r\n]*){{1,3}}")


def only_emoji(text: str) -> bool:
    """Whether a text is one to three emoji and nothing else (a page may show them larger). ":)" is not yet one: ask it of
    what ``smileys`` gave."""
    return bool(_ONLY.fullmatch((text or "").strip(" \t\r\n")))


def clip(text: str, most: int) -> str:
    """The first ``most`` characters at most, without cutting an emoji of several (a family, a flag, ❤️) or a letter from
    its marks: such a one is left out whole."""
    if len(text) <= most:
        return text
    at = most = max(0, most)
    while at and (_joins(text[at]) or text[at - 1] == "\u200d"):
        at -= 1
        if most - at > 80:  # no emoji is so long
            return text[:most]
    flags = at
    while flags and "\U0001f1e6" <= text[flags - 1] <= "\U0001f1ff":
        flags -= 1
    if (at - flags) % 2 and "\U0001f1e6" <= text[at] <= "\U0001f1ff":
        at -= 1
    return text[:at]


def _joins(ch: str) -> bool:
    return ch == "\u200d" or "\U0001f3fb" <= ch <= "\U0001f3ff" or "\U000e0020" <= ch <= "\U000e007f" or unicodedata.category(ch) in ("Mn", "Me")
