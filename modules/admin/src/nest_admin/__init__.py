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
from nest_auth import JUDGED, CurrentUser, asks_why, current_user, key_only, require_user

from nest import AdminPage, ModuleHost, render, translator
from nest_admin import history, notices
from nest_admin import links as named_links
from nest_admin.confirm import ask, confirmed
from nest_admin.notices import refuse
from nest_admin.times import lasted, moment, when, words

__all__ = ["ask", "confirmed", "lasted", "menu", "moment", "refuse", "settings_owners", "tabs", "visible_pages", "when"]

router = APIRouter()


STATES = {"up": "working", "ok": "in order", "warn": "needs a look", "warning": "needs a look", "down": "not working",
          "held": "on hold", "running": "under way", "paused": "paused", "unknown": "not known"}  # fmt: skip


def state_words(request: Request) -> dict[str, str]:
    """A state's own word (ui.state), when the page says no better one."""
    say = translator(request).scoped("admin")[0]
    return {kind: say(word) for kind, word in STATES.items()}


def visible_pages(request: Request, user: Any) -> list[AdminPage]:
    """The admin pages the user's roles or permissions open, in their order (found once a request)."""
    if user is None:
        return []
    kept = request.scope.setdefault("state", {}).get("admin_visible")
    if kept is None or kept[0] is not user:
        nest = request.app.state.nest
        found = sorted((p for p in nest.admin_pages if p.opens_to(user, nest.permissions)), key=lambda p: (p.order, p.title))
        kept = request.scope["state"]["admin_visible"] = (user, found)
    return list(kept[1])


ACCENTS = ("blue", "slate", "violet")  # the panel's own accents (admin.css); else the theme's
SITE = "site"  # the panel's own pages' group (settings, modules, languages, themes)


def settings_owners(request: Request) -> set[str]:
    """The modules with settings the admin panel shows to change (read once: they are declared as the
    application starts, and a game has a thousand)."""
    nest = request.app.state.nest
    kept = nest.module_state.setdefault("admin", {})
    if "owners" not in kept:
        kept["owners"] = {owner for _k, owner, _n, spec in nest.settings.specs() if spec.editable}
    return kept["owners"]


def menu(request: Request, user: Any) -> list[dict[str, Any]]:
    """The admin panel's menu: links of their own, and groups of links (a group open when the
    page shown is in it). Groups come in the application's order (application.admin_menu),
    then by their first page's order; the panel's own pages are in the Site group. The links the
    application names itself (nest_admin.links) stand first in their group; the pages they hold
    are not links of their own."""
    nest = request.app.state.nest
    root = nest.admin_root or ""
    path = request.url.path
    counts = waiting(request) if root and path.startswith(root) else {}  # (never asked on the site's pages)
    links: list[tuple[str, dict[str, Any]]] = []
    from nest_admin.settings import lets, settings_roles

    owners = settings_owners(request)
    roles = {r for m, r in settings_roles(nest).items() if m in owners}
    own_rules = not user.has("admin") and any(lets(user, r) for r in roles)  # a game master: the rules
    plan = named_links.plan(nest)
    at = plan.at(named_links.rest(request)) if plan else None

    def named(module: str, page: str = "/") -> bool:
        return plan is not None and plan.named(module, page)

    if own_rules and not named("settings"):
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
            if named(href[1:]):
                continue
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
            say = translator(request).scoped(p.module)[0]
            mine = [s for s in p.pages if p.page_opens_to(user, s)]
            inside = [s for s in mine if s["path"] != "/" and path.startswith(p.base + s["path"])]
            current = max(inside, key=lambda s: len(s["path"]))["path"] if inside else ("/" if here else None)
            for i, s in enumerate(mine):
                if named(p.module, s["path"]):
                    continue
                links.append((s["group"], {"href": p.base + (s["path"] if s["path"] != "/" else "/"),
                                           "title": say(s["title"]), "here": s["path"] == current, "own": False,
                                           "count": counts.get(p.module, 0) if i == 0 else 0}))
            continue
        if named(p.module):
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
                    "count": counts.get(p.module, 0),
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
    if plan:
        if at is not None:  # the page shown is a named link's, whoever else's address it begins with
            for _group, link in links:
                link["here"] = False
        out = named_groups(plan, named_links.Eyes(request, user, visible_pages(request, user), own_rules or user.has("admin")), at, counts)
        groups = {g["id"]: g for g in out if g["id"]}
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
            g["place"] if "place" in g else ordered.index(g["id"]) if (g["id"] or not plan) and g["id"] in ordered else len(ordered),
            first[id(g)],
        )
    )
    return out


def named_groups(plan: named_links.Plan, eyes: named_links.Eyes, at: Any, counts: dict[str, int]) -> list[dict[str, Any]]:
    """The links the application names, as the menu holds them: those this user is shown, each to
    the first of its pages open to them, with what waits in all of them."""
    out: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    for place, group, roles, links in plan.groups:
        for link in links:
            pages = eyes.link(link, roles)
            if not pages:
                continue
            here = at is not None and at[0] is link
            said = {"href": pages[0].href, "said": eyes.named(link.title), "title": link.title, "here": here, "own": False,
                    "count": sum(counts.get(p.module, 0) for p in pages if p.whole), "phone": link.phone}
            if not group:
                out.append({"id": "", "links": [said], "open": here, "place": place})
                continue
            if group not in groups:
                groups[group] = {"id": group, "links": [], "open": False, "place": place}
                out.append(groups[group])
            groups[group]["links"].append(said)
            groups[group]["open"] = groups[group]["open"] or here
    return out


def named_tabs(request: Request, user: Any) -> list[dict[str, Any]] | None:
    """On a page of a link the application names: the link's pages open to this user, then the
    settings of the module shown, when they may change them. None on any other page."""
    from nest_admin.settings import lets, settings_roles

    nest = request.app.state.nest
    plan = named_links.plan(nest)
    at = plan.at(named_links.rest(request)) if plan else None
    if at is None or at[1].parts == ("settings",):  # (a module's settings: its page and they, as without links)
        return None
    link, shown = at
    counts = waiting(request)
    eyes = named_links.Eyes(request, user, visible_pages(request, user), user.has("admin"))
    out = [{"href": p.href, "title": p.own_title, "said": eyes.title(p), "here": p is shown,
            "count": counts.get(p.module, 0) if p.whole else 0} for p in eyes.tabs(link)]
    if shown.module in settings_owners(request) and shown.of.settings_tab and lets(user, settings_roles(nest).get(shown.module)):
        out.append({"href": f"{nest.admin_root}/settings/{shown.module}", "title": "Settings", "said": eyes.words.scoped("admin")[0]("Settings"),
                    "here": False})
    return out if len(out) > 1 else []


def tabs(request: Request, user: Any) -> list[dict[str, Any]]:
    """On a module's admin pages: its pages, and its settings, when it has settings this user
    may change."""
    named = named_tabs(request, user)
    if named is not None:
        return named
    nest = request.app.state.nest
    root = nest.admin_root or ""
    path = request.url.path.rstrip("/")
    owners = settings_owners(request)
    from nest_admin.settings import lets, settings_roles

    roles = settings_roles(nest)
    for p in visible_pages(request, user):
        on_page, on_settings = path.startswith(p.base), path == f"{root}/settings/{p.module}"
        may = lets(user, roles.get(p.module))
        if (on_page or on_settings) and p.module in owners and may and getattr(p, "settings_tab", True):
            first = {"href": p.base + "/", "title": p.title, "module": p.module, "here": on_page}
            if named_links.plan(nest):  # its words as on the link's own row of tabs
                say = translator(request)
                first["said"] = say.about(p.module, "admin.title", say.scoped(p.module)[0](p.title))
            return [first, {"href": f"{root}/settings/{p.module}", "title": "Settings", "here": on_settings}]
    return []


def bar(request: Request) -> Any:
    """A bar a module puts above an admin page (its markup, or None): what the page is
    about, when that is not the page's alone (a game's masters: the world they look at).
    One module answers ``admin.bar`` (the request) with it."""
    nest = request.app.state.nest
    if not nest.answered("admin.bar"):
        return None
    return nest.lookup("admin.bar", request)


def crumbs(groups: list[dict[str, Any]], request: Request | None = None) -> list[dict[str, Any]]:
    """Where the page shown is: its group, its link (the menu's own words), then what a module
    says of its page (it answers ``admin.trail``, the request, with ``[(words, href or None), ...]``)."""
    found: list[dict[str, Any]] = []
    for g in groups:
        for link in g["links"]:
            if link.get("here") and not found:
                found = ([{"group": g["id"]}] if g["id"] else []) + [link]
    if request is not None and not found:  # a page of a link this user is not shown: at least its own name
        plan = named_links.plan(request.app.state.nest)
        at = plan.at(named_links.rest(request)) if plan else None
        if at is not None:
            found = [{"text": translator(request).about("menu", at[0].title, at[0].title), "href": None}]
    if request is not None and request.app.state.nest.answered("admin.trail"):
        try:
            said = request.app.state.nest.lookup("admin.trail", request) or []
            found += [{"text": str(text), "href": href} for text, href in said]
        except Exception:  # noqa: BLE001 - a module's trail failing leaves the menu's words
            pass
    return found


def primary(groups: list[dict[str, Any]], most: int = 3, request: Request | None = None) -> list[dict[str, Any]]:
    """The phone's bottom bar: what a module answers to ``admin.bottom`` (the request) with
    ``[{"href", "title", "here", "count"}, ...]``, four at most (``icon``: place, list, flag, bell;
    ``trouble``: its count is of what is wrong, red also under an accent of the panel's own); else the links the application
    gives a place there (``phone:``), then each of the first groups by its first link, with what waits in it (the rest behind "More")."""
    if request is not None and request.app.state.nest.answered("admin.bottom"):
        try:
            said = request.app.state.nest.lookup("admin.bottom", request)
        except Exception:  # noqa: BLE001 - a module's bar failing leaves the panel's own
            said = None
        if said:
            return [{"group": "", "here": False, "count": 0, **link} for link in said[:4]]
    placed = sorted((x for g in groups for x in g["links"] if x.get("phone")), key=lambda x: x["phone"])[:most]
    out = [{**x, "group": ""} for x in placed]
    for g in groups:
        if len(out) >= most:
            break
        if not g["links"] or g["id"] == SITE or any(x in placed for x in g["links"]):
            continue
        first = g["links"][0]
        out.append({**first, "group": g["id"], "here": g["open"], "count": sum(x.get("count") or 0 for x in g["links"])})
        if len(out) >= most:
            break
    return out


def waiting(request: Request) -> dict[str, int]:
    """What waits for someone, by module (every module's ``admin.waiting``, given the request: a
    count may be of what this user sees), asked once a request."""
    state = request.scope.setdefault("state", {})
    if "admin_waiting" not in state:
        found: dict[str, int] = {}
        for answer in request.app.state.nest.gather("admin.waiting", request):
            if isinstance(answer, dict):
                for key, value in answer.items():
                    try:
                        found[key] = found.get(key, 0) + int(value or 0)
                    except (TypeError, ValueError):  # a count that is none hides only itself
                        continue
        state["admin_waiting"] = {k: v for k, v in found.items() if v}
    return state["admin_waiting"]


def waiting_total(request: Request) -> int:
    """What waits for someone, all of it, for the bell."""
    return sum(waiting(request).values())


def switcher(request: Request) -> Any:
    """A module's switcher at the top of the menu (a keeper's games, a game's worlds): markup, or None."""
    nest = request.app.state.nest
    if not nest.answered("admin.switcher"):
        return None
    return nest.lookup("admin.switcher", request)


@router.get("/")
def home(request: Request, user: CurrentUser = Depends(require_user)):
    counts = waiting(request)
    from nest_admin.dashboard import panels  # noqa: PLC0415

    pages = visible_pages(request, user)
    found = panels(request, user)
    by_module = {p.module: p for p in pages}
    say = translator(request)
    tiles = [{"value": n, "label": say.about(m, "admin.title", say.scoped(m)[0](by_module[m].title)), "href": by_module[m].base + "/", "warn": True}
             for m, n in sorted(counts.items()) if m in by_module]
    if tiles:  # what waits for someone, a tile a module (those whose pages this user opens)
        found.insert(0, {"title": translator(request)("Waiting for someone"), "order": 0, "tiles": tiles})
    return render(
        request,
        "admin/home.html",
        pages=pages,
        waiting=counts,
        panels=found,
    )


def keep_way_in(request: Request, user: Any) -> str | None:
    """Where to set another way in, for an account whose key alone opens the panel (the keys module's
    page of the account); None for any other."""
    nest = request.app.state.nest
    if user is None or not nest.answered("keys.pages") or not key_only(nest, user):
        return None
    return f"{(nest.lookup('keys.pages', None) or '').rstrip('/')}/cont"


def setup(host: ModuleHost) -> None:
    host.claim_admin()
    # the roles the modules let change their settings hold the right to, unless told otherwise
    lets_in = {str(s["settings_role"]) for _m, s in host.sections("admin") if isinstance(s, dict) and s.get("settings_role")}
    declared = host.permissions["panel.settings"]
    declared["roles"] = tuple(sorted({*declared["roles"], *lets_in} - {"admin"}))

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
            "admin_crumbs": crumbs(groups, request) if inside else [],
            "admin_primary": primary(groups, request=request) if inside else [],
            "admin_waiting": waiting_total(request) if inside and user else 0,
            "admin_switcher": switcher(request) if inside and user else None,
            # the look the application chose for its panel, and the times' words and helpers
            "admin_accent": accent if (accent := str(host.settings.get("accent") or "")) in ACCENTS else "",
            "admin_way_in": lambda: keep_way_in(request, user) if inside else None,
            "admin_when": lambda value, mode="ago": when(request, value, mode),
            "admin_lasted": lambda seconds, parts=2: lasted(request, seconds, parts),
            "admin_words": words(request) if inside else {},
            "admin_states": state_words(request) if inside else {},
            # whether the audit log wants a reason for every act, and the short list for a reported message
            "admin_asks_why": inside and asks_why(request.app.state.nest),
            "admin_judged": JUDGED,
            **notices.context(request),
        }

    from nest_admin.languages import router as languages
    from nest_admin.modules import router as modules
    from nest_admin.regions import router as regions
    from nest_admin.settings import router as settings
    from nest_admin.themes import ThemePreview
    from nest_admin.themes import router as themes

    host.answer("audit.acts", lambda _key=None: history.ACTS)
    host.answer("audit.names", history.names)
    host.add_middleware(notices.NoticeMiddleware, host=host)
    host.answer("admin.error", notices.answer_error)  # a refusal inside the panel, said in the panel
    # the panel's own pages, on the page of roles and rights: the administrators', no permission opens them
    host.answer("auth.fixed_rights", lambda _key=None: [
        {"label": "Modules, languages and themes: add, change, take away", "level": "danger", "group": SITE}])

    host.state["addresses"] = {  # the panel's own pages, which a named link may lead to
        r.path for own in (settings, modules, regions, themes, languages, router) for r in own.routes if "GET" in (getattr(r, "methods", None) or ())}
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
