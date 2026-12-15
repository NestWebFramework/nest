"""The admin panel: one shell gathering the admin pages of every module an application includes.

Modules give their pages with ``host.admin(router)``; their manifests say how
they are listed (``admin: {title, order, role, description}``). This module
claims the panel (the pages mount under its route, at <route>/<module>),
gives every template the panel's address and the pages open to the user
(``admin_root``, ``admin_nav``), and serves the panel's front page.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from nest_auth import CurrentUser, current_user, require_user

from nest import AdminPage, ModuleHost, render

__all__ = ["menu", "settings_owners", "tabs", "visible_pages"]

router = APIRouter()


def visible_pages(request: Request, user: Any) -> list[AdminPage]:
    """The admin pages the user's roles or permissions open, in their order."""
    if user is None:
        return []
    nest = request.app.state.nest
    return sorted((p for p in nest.admin_pages if p.opens_to(user, nest.permissions)), key=lambda p: (p.order, p.title))


SITE = "site"  # the panel's own pages' group (settings, modules, languages, themes)


def settings_owners(request: Request) -> set[str]:
    """The modules with settings the admin panel shows to change."""
    nest = request.app.state.nest
    return {owner for _k, owner, _n, spec in nest.settings.specs() if spec.editable}


def menu(request: Request, user: Any) -> list[dict[str, Any]]:
    """The admin panel's menu: links of their own, and groups of links (a group open when the
    page shown is in it). Groups come in the application's order (application.admin_menu),
    then by their first page's order; the panel's own pages are in the Site group."""
    nest = request.app.state.nest
    root = nest.admin_root or ""
    path = request.url.path
    links: list[tuple[str, dict[str, Any]]] = []
    from nest_admin.settings import settings_roles

    owners = settings_owners(request)
    roles = {r for m, r in settings_roles(nest).items() if m in owners}
    if not user.has("admin") and any(user.has(r) for r in roles):  # a game master: the rules
        links.append(
            (
                "",
                {
                    "href": root + "/settings",
                    "title": "Settings",
                    "here": path.startswith(root + "/settings"),
                    "own": True,
                },
            )
        )
    if user.has("admin"):
        for href, title in (
            ("/settings", "Settings"),
            ("/modules", "Modules"),
            ("/languages", "Languages"),
            ("/themes", "Themes"),
        ):
            links.append(
                (
                    SITE,
                    {
                        "href": root + href,
                        "title": title,
                        "here": path.startswith(root + href),
                        "own": True,
                    },
                )
            )
    for p in visible_pages(request, user):
        here = path.startswith(p.base) or path.rstrip("/") == f"{root}/settings/{p.module}"
        if p.pages:  # its pages, each a link of the menu: the one whose address is the longest match is here
            from nest.i18n import translator  # noqa: PLC0415

            say = translator(request).scoped(p.module)[0]
            mine = [s for s in p.pages if p.page_opens_to(user, s)]
            inside = [s for s in mine if s["path"] != "/" and path.startswith(p.base + s["path"])]
            current = max(inside, key=lambda s: len(s["path"]))["path"] if inside else ("/" if here else None)
            for s in mine:
                links.append((s["group"], {"href": p.base + (s["path"] if s["path"] != "/" else "/"),
                                           "title": say(s["title"]), "here": s["path"] == current, "own": False}))
            continue
        links.append(
            (
                p.group,
                {
                    "href": p.base + "/",
                    "title": p.title,
                    "module": p.module,
                    "here": here,
                    "own": False,
                },
            )
        )
    try:  # a module's own groups (a keeper's games, each its link), as it says them now
        for answer in nest.gather("admin.menu", request):
            for g in answer or []:
                for link in g.get("links", []):
                    links.append((g["group"], {"own": False, **link}))
    except Exception:  # noqa: BLE001 - a module's menu failing leaves the rest
        pass
    ordered = [group for group, _m in nest.admin_menu]
    out: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    for group, link in links:
        if not group:
            out.append({"id": "", "links": [link], "open": link["here"]})
            continue
        if group not in groups:
            groups[group] = {"id": group, "links": [], "open": False}
            out.append(groups[group])
        groups[group]["links"].append(link)
        groups[group]["open"] = groups[group]["open"] or link["here"]
    first = {id(g): i for i, g in enumerate(out)}  # the order they came in: their pages'
    site_last = lambda g: g["id"] == SITE  # noqa: E731 - the panel's own pages, at the end
    out.sort(
        key=lambda g: (
            site_last(g),
            ordered.index(g["id"]) if g["id"] in ordered else len(ordered),
            first[id(g)],
        )
    )
    return out


def tabs(request: Request, user: Any) -> list[dict[str, Any]]:
    """On a module's admin pages: its pages, and its settings, when it has settings this user
    may change."""
    nest = request.app.state.nest
    root = nest.admin_root or ""
    path = request.url.path.rstrip("/")
    owners = settings_owners(request)
    from nest_admin.settings import settings_roles

    roles = settings_roles(nest)
    for p in visible_pages(request, user):
        on_page, on_settings = path.startswith(p.base), path == f"{root}/settings/{p.module}"
        role = roles.get(p.module)
        may = user.has("admin") or (role and user.has(role))
        if (on_page or on_settings) and p.module in owners and may and getattr(p, "settings_tab", True):
            return [
                {"href": p.base + "/", "title": p.title, "module": p.module, "here": on_page},
                {"href": f"{root}/settings/{p.module}", "title": "Settings", "here": on_settings},
            ]
    return []


def bar(request: Request) -> Any:
    """A bar a module puts above an admin page (its markup, or None): what the page is
    about, when that is not the page's alone (a game's masters: the world they look at).
    One module answers ``admin.bar`` (the request) with it."""
    nest = request.app.state.nest
    if not nest.answered("admin.bar"):
        return None
    return nest.lookup("admin.bar", request)


def crumbs(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Where the page shown is: its group, then its link (the menu's own words)."""
    for g in groups:
        for link in g["links"]:
            if link.get("here"):
                return ([{"group": g["id"]}] if g["id"] else []) + [link]
    return []


def primary(groups: list[dict[str, Any]], most: int = 3) -> list[dict[str, Any]]:
    """The phone's bottom bar: each of the first groups by its first link (the rest behind "⋯")."""
    out = []
    for g in groups:
        if not g["links"] or g["id"] == SITE:
            continue
        first = g["links"][0]
        out.append({**first, "group": g["id"], "here": g["open"]})
        if len(out) >= most:
            break
    return out


def waiting_total(request: Request) -> int:
    """What waits for someone (admin.waiting, every module's), for the bell."""
    total = 0
    try:
        for answer in request.app.state.nest.gather("admin.waiting"):
            if isinstance(answer, dict):
                total += sum(int(v) for v in answer.values() if v)
    except Exception:  # noqa: BLE001 - a module's count failing hides only the number
        return 0
    return total


def switcher(request: Request) -> Any:
    """A module's switcher at the top of the menu (a keeper's games, a game's worlds): markup, or None."""
    nest = request.app.state.nest
    if not nest.answered("admin.switcher"):
        return None
    return nest.lookup("admin.switcher", request)


@router.get("/")
def home(request: Request, user: CurrentUser = Depends(require_user)):
    waiting: dict[str, int] = {}  # what waits for someone, by module ("admin.waiting")
    for answer in request.app.state.nest.gather("admin.waiting"):
        if isinstance(answer, dict):
            waiting.update({k: int(v) for k, v in answer.items() if v})
    from nest_admin.dashboard import panels  # noqa: PLC0415

    pages = visible_pages(request, user)
    found = panels(request, user)
    by_module = {p.module: p for p in pages}
    tiles = [{"value": n, "label": by_module[m].title, "href": by_module[m].base + "/", "warn": True}
             for m, n in sorted(waiting.items()) if m in by_module and n]
    if tiles:  # what waits for someone, a tile a module (those whose pages this user opens)
        from nest.i18n import translator  # noqa: PLC0415

        found.insert(0, {"title": translator(request)("Waiting for someone"), "order": 0, "tiles": tiles})
    return render(
        request,
        "admin/home.html",
        pages=pages,
        waiting=waiting,
        panels=found,
    )


def setup(host: ModuleHost) -> None:
    host.claim_admin()

    @host.context
    def _panel(request: Request) -> dict[str, Any]:
        root = request.app.state.nest.admin_root
        user = current_user(request)
        inside = bool(root) and request.url.path.startswith(root)
        groups = menu(request, user) if user else []
        return {
            "admin_root": root,
            "admin_nav": visible_pages(request, user) if user else [],
            "admin_menu": groups,
            "admin_tabs": tabs(request, user) if user else [],
            "admin_bar": bar(request) if user else None,
            # the panel's frame: where one is, the phone's bottom bar, what waits, a module's switcher
            "admin_crumbs": crumbs(groups) if inside else [],
            "admin_primary": primary(groups) if inside else [],
            "admin_waiting": waiting_total(request) if inside and user else 0,
            "admin_switcher": switcher(request) if inside and user else None,
        }

    from nest_admin.languages import router as languages
    from nest_admin.modules import router as modules
    from nest_admin.regions import router as regions
    from nest_admin.settings import router as settings
    from nest_admin.themes import ThemePreview
    from nest_admin.themes import router as themes

    host.state["sign"] = host.sign  # the theme preview's cookie
    host.add_middleware(ThemePreview, unsign=host.unsign)

    @host.context
    def _preview(request: Request) -> dict[str, Any]:
        return {"theme_preview": getattr(request.state, "theme_preview", None)}

    host.mount(settings)
    host.mount(modules)
    host.mount(regions)  # before the themes' /themes/{name} routes
    host.mount(themes)
    host.mount(languages)
    host.mount(router)
