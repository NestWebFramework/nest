"""The menu an application lays out itself (application.admin_menu with ``links``): a link that
leads to several modules' pages, each a tab above the page.

What the application names is read once (its pages' addresses, whose they are, whether they exist
yet) and kept; a page drawn then asks only which link its address belongs to and what the user may
open. A page no link names stays where its module puts it (nest_admin.menu), so none is ever lost;
a page named that no module gives yet is passed over. Naming a page opens nothing: its own guard
still answers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import Request

from nest import AdminPage, translator

# the panel's own pages and the words of their tabs (the settings: also a role's a module lets change its own)
OWN = {"settings": "Settings", "modules": "Modules", "languages": "Languages", "themes": "Themes"}


@dataclass(slots=True)
class Page:
    """A page behind a link: ``parts``, its address in the panel (``*``: any one part)."""

    parts: tuple[str, ...]
    href: str
    title: str  # as the application says it ("": the page's own)
    own_title: str
    module: str  # whose page it is ("": the panel's own, or the site's)
    permission: str
    tab: bool
    whole: bool = False  # a module's first page (its title is the module's, what waits there is counted on it)
    of: AdminPage | None = None
    sub: dict[str, str] | None = None  # its entry in the module's own list of pages (admin: pages:)

    def holds(self, rest: list[str]) -> bool:
        """Whether an address (its parts, the panel's root taken off) is this page's or below it."""
        if len(rest) < len(self.parts):
            return False
        return all(p in ("*", r) for p, r in zip(self.parts, rest, strict=False))


@dataclass(slots=True)
class Link:
    title: str
    permission: str
    roles: tuple[str, ...]
    phone: int
    pages: list[Page]


@dataclass(slots=True)
class Plan:
    """The menu's named links, by their group (its place in the application's order, its identifier)."""

    groups: list[tuple[int, str, tuple[str, ...], list[Link]]] = field(default_factory=list)
    # by an address's first part; without a link: a page a module lists itself and no link names
    by_first: dict[str, list[tuple[Link | None, Page]]] = field(default_factory=dict)

    def named(self, module: str, path: str = "/") -> bool:
        """Whether a link names this page of a module (or of the panel's own: ``module`` its address)."""
        wanted = [module, *(x for x in path.split("/") if x)]
        return any(link and [x for x in page.parts if x != "*"] == wanted for link, page in self.by_first.get(module, ()))

    def at(self, rest: list[str]) -> tuple[Link, Page] | None:
        """The link and the page an address belongs to: the longest match, the one with fewest ``*``."""
        found = [x for x in self.by_first.get(rest[0], ()) if x[1].holds(rest)] if rest else []
        best = max(found, key=lambda x: (len(x[1].parts), -x[1].parts.count("*")), default=None)
        return best if best and best[0] else None


def _addresses(router: Any) -> set[str]:
    return {r.path.rstrip("/") or "/" for r in router.routes if "GET" in (getattr(r, "methods", None) or ())}


def _page(nest: Any, spec: Any, mine: set[str]) -> Page | None:
    """What the application named, or None while nobody gives it."""
    root = nest.admin_root or ""
    common = {"title": spec.title, "permission": spec.permission, "tab": spec.tab}
    parts = tuple(x for x in spec.path.split("/") if x)
    last = parts[-1].replace("-", " ").capitalize()
    if spec.path.startswith("/"):  # the site's own, where a module is mounted
        routes = [u.instance.route for u in nest.plan.units if u.instance is not None and u.instance.route not in (None, "/")]
        if not any(spec.path == r or spec.path.startswith(r + "/") for r in routes):
            return None
        return Page(("",), spec.path, own_title=last, module="", **common)
    plain = [x for x in parts if x != "*"]
    of = next((p for p in nest.admin_pages if p.module == plain[0]), None)
    if of is None:
        if "/" + "/".join(plain) not in mine:
            return None
        return Page(parts, f"{root}/{'/'.join(plain)}", own_title=OWN.get("/".join(plain), last), module="", **common)
    path = "/" + "/".join(plain[1:])
    if spec.tab and path not in _addresses(of.router):
        return None
    sub = next((x for x in of.pages if x["path"] == path), None)
    whole = path == "/"
    title = sub["title"] if sub else of.title if whole else last
    return Page(parts, of.base + path, own_title=title, module=of.module, whole=whole, of=of, sub=sub, **common)


def plan(nest: Any) -> Plan | None:
    """The application's named links, read once; None when it names none."""
    named = getattr(nest, "admin_links", None)
    if not named:
        return None
    state = nest.module_state.setdefault("admin", {})
    if "links" not in state:
        made, mine = Plan(), state.get("addresses") or set()
        for place, group in named:
            links = []
            for spec in group.links:
                pages = [p for x in spec.pages if (p := _page(nest, x, mine)) is not None]
                link = Link(spec.title, spec.permission, tuple(spec.for_), spec.phone, pages)
                links.append(link)
                for p in pages:
                    made.by_first.setdefault(p.parts[0], []).append((link, p))
            made.groups.append((place, group.group, tuple(group.for_), links))
        for p in nest.admin_pages:
            for x in p.pages:
                if x["path"] != "/" and not made.named(p.module, x["path"]):
                    parts = (p.module, *(y for y in x["path"].split("/") if y))
                    own = Page(parts, p.base + x["path"], "", x["title"], p.module, "", True, of=p, sub=x)
                    made.by_first.setdefault(p.module, []).append((None, own))
        state["links"] = made
    return state["links"]


def rest(request: Request) -> list[str]:
    """The address shown, in parts, the panel's root taken off (none outside the panel)."""
    root = request.app.state.nest.admin_root or ""
    path = request.url.path
    return [x for x in path[len(root) :].split("/") if x] if path.startswith(root + "/") else []


class Eyes:
    """What one user is shown: each question of rights asked once a page."""

    def __init__(self, request: Request, user: Any, visible: list[AdminPage], settings: bool):
        self.user, self.visible, self.settings = user, {p.module for p in visible}, settings
        self.words = translator(request)
        self._can: dict[str, bool] = {}

    def can(self, permission: str) -> bool:
        if permission not in self._can:
            ask = getattr(self.user, "can_anywhere", None) or self.user.can
            self._can[permission] = bool(ask(permission))
        return self._can[permission]

    def page(self, p: Page) -> bool:
        if p.permission and not self.can(p.permission):
            return False
        if p.sub is not None:
            return p.of.page_opens_to(self.user, p.sub)
        if p.of is not None:
            return p.module in self.visible
        if p.parts == ("settings",):
            return self.settings
        return bool(p.permission) or self.user.has("admin")  # the panel's, the site's: as named, else the administrators'

    def tabs(self, link: Link) -> list[Page]:
        return [p for p in link.pages if p.tab and self.page(p)]

    def link(self, link: Link, roles: tuple[str, ...]) -> list[Page]:
        """The link's tabs open to the user (none: it is not shown)."""
        if (roles and not self.user.has(*roles)) or (link.roles and not self.user.has(*link.roles)):
            return []
        return [] if link.permission and not self.can(link.permission) else self.tabs(link)

    def title(self, p: Page) -> str:
        """A page's words: the application's, else its module's own (their catalog's, the title translated there)."""
        if p.title:
            return self.named(p.title)
        said = self.words.scoped(p.module or "admin")[0](p.own_title)
        return self.words.about(p.module, "admin.title", said) if p.whole else said

    def named(self, title: str) -> str:
        return self.words.about("menu", title, title)
