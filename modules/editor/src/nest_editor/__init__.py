"""A small rich text editor for what members write, cleaned on the server.

``clean(html)``: what a member sent, kept only within a short allow-list (paragraphs, breaks,
bold, italic, underline, struck, a heading, lists, a quote, links to http(s), mailto or this
site), every link given ``rel="nofollow noopener"``. ``rich_text(body)``: a body as HTML to show:
an HTML body cleaned again (what is stored was cleaned, this is the second line), a plain one in
paragraphs (escaped). ``is_html(body)``: whether a body was written in the editor.

Any form's ``<textarea data-rich>`` becomes the editor (``editor.js``); a module includes the
script with ``{% include "editor/script.html" %}`` when ``editor_on`` (a template global) is
true, so it works with or without the module.
"""

from __future__ import annotations

import re
from typing import Any

import nh3
from markupsafe import Markup, escape

from nest import ModuleHost

__all__ = ["clean", "is_html", "plain", "rich_text"]

TAGS = {"p", "br", "strong", "b", "em", "i", "u", "s", "h3", "ul", "ol", "li", "blockquote", "a"}
ATTRIBUTES = {"a": {"href"}}
SCHEMES = {"http", "https", "mailto"}
_TAG = re.compile(r"^\s*<(p|br|strong|b|em|i|u|s|h3|ul|ol|li|blockquote|a|div)\b", re.I)


def is_html(body: str | None) -> bool:
    return bool(body) and bool(_TAG.match(body))


def clean(markup: str | None) -> str:
    """What may be kept of a member's HTML (empty paragraphs and spaces at the ends dropped)."""
    if not markup:
        return ""
    text = nh3.clean(
        str(markup).replace("<div>", "<p>").replace("</div>", "</p>"),
        tags=TAGS,
        attributes=ATTRIBUTES,
        url_schemes=SCHEMES,
        link_rel="nofollow noopener",
        strip_comments=True,
    )
    text = re.sub(r"<p>(\s|<br\s*/?>|&nbsp;)*</p>", "", text).strip()
    return text


def plain(markup: str | None) -> str:
    """The words of a body, without its marks (a preview, a count of its length)."""
    if not markup:
        return ""
    if not is_html(markup):
        return str(markup)
    text = re.sub(r"<(br|/p|/li|/h3|/blockquote)\s*/?>", "\n", str(markup), flags=re.I)
    return re.sub(r"<[^>]+>", "", nh3.clean(text, tags=set())).replace("&nbsp;", " ").strip()


def rich_text(body: str | None) -> Markup:
    """A body to show: written in the editor, its HTML (cleaned again); plain, its paragraphs."""
    if not body:
        return Markup("")
    if is_html(body):
        return Markup(clean(body))  # noqa: S704 - cleaned by the allow-list just above
    paragraphs = [p for p in re.split(r"\n\s*\n", str(body).strip()) if p.strip()]
    return Markup("".join(f"<p>{escape(p).replace(chr(10), Markup('<br>'))}</p>" for p in paragraphs))  # noqa: S704


def setup(host: ModuleHost) -> None:
    host.template_filter("rich_text", rich_text)
    host.template_filter("plain_text", plain)
    host.answer("editor.clean", clean)

    @host.context
    def _editor(_request: Any) -> dict[str, Any]:
        return {"editor_on": True}
