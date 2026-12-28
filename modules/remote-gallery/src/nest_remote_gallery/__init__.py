"""Photos from another Nest site's galleries, on any page: ``[photos ...]`` in a text, a
block in a theme's region, ``photos_from(...)`` in a template, ``lookup("remote_gallery.photos")``
for a module. The photos stay there; each links to its gallery."""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Any

from markupsafe import Markup

from nest import ModuleHost, translator
from nest_remote_gallery import source

__all__: list[str] = []

LOOKS = ("grid", "strip", "feature")


def _some(found: list[dict], n: int, order: str) -> list[dict]:
    """``n`` photos of these galleries, one of each in turn, with the gallery each is of."""
    groups = []
    for g in found:
        photos = [{**p, "gallery": g["title"], "url": g["url"]} for p in g["photos"]]
        if order == "daily":
            day = date.today().isoformat()
            photos.sort(key=lambda p: hashlib.sha256(f"{day}|{p['large']}".encode()).digest())
        groups.append(photos)
    longest = max((len(g) for g in groups), default=0)
    return [g[i] for i in range(longest) for g in groups if i < len(g)][:n]


def setup(host: ModuleHost) -> None:
    sources = source.parse(host.settings.get("sources"))
    for s in sources:  # the page policy takes pictures from there, and from nowhere else
        host.allow_source("img-src", s.origin, slot=s.name)

    def photos(asked: Any) -> dict | None:
        """``lookup("remote_gallery.photos", {"place": "settlement:33257"})``: ``{"photos":
        [{small, large, alt, caption, credit, gallery, url}], "galleries": [{title, url,
        count}], "site", "look"}``; None when there are none. ``place``: a reference, or
        several; or ``gallery``: a slug. ``n``, ``look``, ``order``: the settings' when not
        said; ``from``: a source's name; ``lang``."""
        if not isinstance(asked, dict) or not sources:
            return None
        named = str(asked.get("from") or "").strip()
        s = next((x for x in sources if x.name == named), None) if named else sources[0]
        if s is None:
            return None
        lang = str(asked.get("lang") or "")
        slug = str(asked.get("gallery") or "").strip()
        place = asked.get("place") or ""
        refs = (
            place.replace(",", " ").split() if isinstance(place, str) else [str(r) for r in place]
        )
        found = source.one(s, slug, lang) if slug else source.of_places(s, refs, lang)
        try:
            n = int(asked.get("n") or host.settings.get("photos") or 8)
        except (TypeError, ValueError):
            n = 8
        look = str(asked.get("look") or host.settings.get("look") or "")
        shown = _some(
            found,
            max(1, min(n, source.MOST)),
            str(asked.get("order") or host.settings.get("order") or ""),
        )
        if not shown:
            return None
        return {
            "photos": shown,
            "galleries": [{k: g[k] for k in ("title", "url", "count")} for g in found],
            "site": s.site,
            "look": look if look in LOOKS else LOOKS[0],
        }

    host.answer("remote_gallery.photos", photos)

    def show(request: Any, asked: dict[str, Any]) -> Markup:
        lang = str(getattr(request.state, "locale", "") or "")
        found = photos({"lang": lang, **asked})
        if found is None:
            return Markup("")
        t = translator(request)
        return Markup(  # noqa: S704 - a template's own output, escaped there
            host.render_block(
                "remote-gallery/photos.html",
                "photos",
                title=str(asked.get("title") or ""),
                **{
                    "shown": found["photos"],
                    **{k: found[k] for k in ("galleries", "site", "look")},
                },
                _=t.gettext,
                ngettext=t.ngettext,
            )
        )

    def shortcode(attrs: dict[str, str], ctx: Any) -> str:
        request = getattr(ctx, "request", ctx)
        return str(show(request, dict(attrs))) if request is not None else ""

    host.shortcode("photos", shortcode)

    @host.context
    def _photos_from(request: Any) -> dict[str, Any]:
        # photos_from(place="settlement:33257", n=6, look="strip", title=_("Photographs"));
        # a source by its name: photos_from({"from": "morlaca", "gallery": "biserica"})
        return {"photos_from": lambda asked=None, **kw: show(request, {**(asked or {}), **kw})}
