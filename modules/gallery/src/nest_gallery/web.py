"""Gallery pages, and the shortcodes that put a gallery into any page."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from nest_db import Database
from nest_media import media_url

from nest import bound, render, translator
from nest.host import module_state
from nest_gallery import places, service, texts

router = APIRouter()
index_router = APIRouter()  # mounted unless the application keeps its own page at the route


def _base(request: Request) -> str:
    return module_state(request, "gallery")["base"]


def _locale(request: Any) -> str:
    state = getattr(request, "state", None)
    return str(getattr(state, "locale", "") or "") if state is not None else ""


def _say_where(request: Request, shown: Any) -> None:
    """A gallery not yet translated, at another language's address: the original's words
    standing in, and search engines told so (its address is the same in every language)."""
    if getattr(shown, "fallback", False):
        nest = request.app.state.nest
        request.state.language_fallback = True
        request.state.alternates = {nest.catalogs.default: request.url.path}


@index_router.get("/")
def index(request: Request, db: Database = bound(Database)):
    cards = service.shown_cards(db, service.cards(db, None), _locale(request))
    return render(request, "gallery/index.html", cards=cards, base=_base(request))


@router.get("/places.json")
def at_places(
    request: Request,
    ref: list[str] = Query([]),
    gallery: str = "",
    every: bool = Query(False, alias="all"),
    photos: int = 12,
    lang: str = "",
    db: Database = bound(Database),
):
    """The galleries of these places (``?ref=settlement:33257``, repeated), for the sites
    about them to show: the ``remote-gallery`` module asks here. Or one gallery
    (``?gallery=feldru``), or every gallery that has a place (``?all=1``), so a site with
    many places asks once. Each its title, page, places, how many photos it holds and the
    first ``photos`` of them (60 at most): addresses are whole, words in ``lang``."""
    nest = request.app.state.nest
    locale = lang if lang in nest.site_languages else nest.catalogs.default
    refs = None if every else [r for r in ref if places.valid(r)][:100]
    found = (
        places.listing(db, refs, gallery[:200], max(1, min(photos, 60)))
        if every or refs or gallery
        else []
    )
    site = str(request.base_url).rstrip("/")
    language_url = module_state(request, "gallery")["language_url"]
    out = []
    for g in found:
        c = service.shown_collection(db, g["collection"], locale)
        shown = service.shown_photos(db, g["photos"], locale)
        out.append(
            {
                "slug": g["collection"].slug,
                "title": c.title,
                "url": site + language_url(f"{_base(request)}/{g['collection'].slug}/", locale),
                "places": g["places"],
                "count": g["count"],
                "photos": [
                    {
                        "small": site + media_url(request, p.key, 320),
                        "large": site + media_url(request, p.key, 960),
                        "alt": i["alt"],
                        "caption": i["caption"],
                        "credit": p.credit,
                    }
                    for p, i in zip(shown, items(c, shown), strict=True)
                ],
            }
        )
    return JSONResponse(
        {"galleries": out, **({"all": True} if every else {})},
        headers={"cache-control": "public, max-age=300"},
    )


@router.get("/{slug}/")
def collection(request: Request, slug: str, db: Database = bound(Database)):
    c = service.by_slug(db, slug)
    if c is None:
        raise HTTPException(404)
    locale = _locale(request)
    children = service.shown_cards(db, service.cards(db, c.id), locale)
    shown = [] if children else service.shown_photos(db, service.photos(db, c.id), locale)
    c = service.shown_collection(db, c, locale)
    _say_where(request, c)
    return render(
        request,
        "gallery/collection.html",
        collection=c,
        cards=children,
        photos=shown,
        photo_items=items(c, shown),
        base=_base(request),
    )


def items(c: Any, photos: list[Any]) -> list[dict[str, str]]:
    """Each photo as search engines are told of it: its real words, or its gallery's title
    and number (never a file name or a camera's record)."""
    out = []
    for i, p in enumerate(photos, 1):
        words = texts.alt(p.alt) or texts.describes(p.caption)[:120]
        out.append(
            {
                "key": p.key,
                "title": words or f"{c.title} ({i})",
                "caption": texts.caption(p.caption),
                "alt": words or f"{c.title} ({i})",
            }
        )
    return out


def embed(host: Any, request: Any, c: Any) -> str:
    """A collection inside another page: an album's tiles, or a gallery's photos."""
    db = host.bound("nest.db")
    locale = _locale(request)
    children = service.shown_cards(db, service.cards(db, c.id), locale)
    t = translator(request)
    return host.render_block(
        "gallery/embed.html",
        "embed",
        collection=service.shown_collection(db, c, locale),
        cards=children,
        photos=[] if children else service.shown_photos(db, service.photos(db, c.id), locale),
        base=host.state["base"],
        media=lambda key, width=None: media_url(request, key, width),
        _=t.gettext,
        ngettext=t.ngettext,
    )


def shortcodes(host: Any) -> None:
    """[gallery slug=...], [album slug=...], and the tags the WordPress plugins left behind."""
    db = host.bound("nest.db")

    def by_attrs(attrs: dict[str, str]) -> Any:
        if attrs.get("slug"):
            return service.by_slug(db, attrs["slug"])
        return None

    def answer(found: Any, ctx: Any) -> str:
        request = getattr(ctx, "request", ctx)
        return embed(host, request, found) if found is not None and request is not None else ""

    host.shortcode("gallery", lambda attrs, ctx: answer(by_attrs(attrs), ctx))
    host.shortcode("album", lambda attrs, ctx: answer(by_attrs(attrs), ctx))

    def legacy(source: str, key: str = "id"):
        def handler(attrs: dict[str, str], ctx: Any) -> str:
            value = attrs.get(key, "").split(",")[0].strip()
            return answer(
                service.by_alias(db, source, int(value)) if value.isdigit() else None, ctx
            )

        return handler

    host.shortcode("Best_Wordpress_Gallery", legacy("bwg_shortcode"))  # Photo Gallery (10Web)
    host.shortcode("geticus_gallery", legacy("geticus_gallery"))  # a Geticus site's galleries
    host.shortcode("nggallery", legacy("ngg_gallery"))  # NextGEN, old form
    host.shortcode("ngg", legacy("ngg_gallery", "ids"))  # NextGEN, [ngg src="galleries" ids="1"]
