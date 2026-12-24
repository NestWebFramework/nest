"""The panel's menu laid out by the application (application.admin_menu with links): a link to several
modules' pages, each a tab; what a role is shown; pages not made yet passed over, pages not named kept;
and, without links, the menu as it always was."""

import re
import textwrap

import pytest
from fastapi.testclient import TestClient
from test_admin import sign_in

from nest import create_app
from nest.manifest import AdminGroup

APP = """
module: {name: site, id: test.app.links, type: application, version: 0.1.0}
application:
  title: Site
  port: 8000
  theme: base
  languages: [en, ro]
%s
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: rating, route: /nota}
  - {name: shop, route: /shop}
  - {name: stock}
bind:
  nest.db: {providers: [db-sqlite]}
%s
"""

PLAIN = """
  admin_menu:
    - {group: trade, modules: [shop, stock]}
"""

LINKS = """
  admin_menu:
    - links:
        - {title: Log, pages: [auth/audit], permission: audit.view, phone: 2}
    - group: trade
      links:
        - title: Shops
          phone: 1
          pages: [later, shop/, {path: "shop/*/prices", title: Price list}, stock/, stock/gone, {path: /shop/open, title: Its door}, {path: "shop/*/till", tab: false}]
        - {title: Not yet, pages: [stock/gone, nowhere/]}
        - {title: Counts, pages: [stock/counts], permission: shop.count}
    - group: people
      for: [seller]
      links:
        - {title: Accounts, pages: [auth/]}
        - {title: Votes, pages: [rating/]}
    - group: site
      links:
        - {title: Settings, pages: [settings]}
        - {title: Look, pages: [themes, themes/regions]}
"""

WORDS = """
locales:
  - {locale: ro, file: ro.json}
"""

SHOP = """
module: {name: shop, id: test.module.shop, type: module, version: 0.1.0, title: Shop}
main: shop
pages: true
admin: {title: Shop, order: 5, role: seller, group: trade}
permissions: {shop.count: {label: Count, roles: [counter]}}
settings: {rate: {type: int, default: 1, label: Rate}}
deps: {admin: ">=0.8,<1"}
"""

STOCK = """
module: {name: stock, id: test.module.stock, type: module, version: 0.1.0, title: Stock}
main: stock
pages: false
admin:
  title: Stock
  order: 6
  role: seller
  group: trade
  pages: [{path: /, title: Stock}, {path: /counts, title: Counts}, {path: /orders, title: Orders}]
deps: {admin: ">=0.8,<1"}
"""

CODE = """
from fastapi import APIRouter, Request

from nest import render

router = APIRouter()


def page(request: Request, town: str = ""):
    return render(request, "admin/overview.html", title=town or "Rows", head=["Name"], rows=[])


for path in %s:
    router.get(path)(page)


def setup(host):
    host.admin(router)
    host.answer("admin.waiting", lambda request: {host.name: 3})
"""


def build(tmp_path, menu, words=""):
    root = tmp_path / "site"
    files = {"module.yml": APP % (menu, WORDS if words else ""), "modules/shop/module.yml": SHOP, "modules/stock/module.yml": STOCK,
             "modules/shop/shop/__init__.py": CODE % '("/", "/prices", "/{town}/prices", "/{town}/till")',
             "modules/stock/stock/__init__.py": CODE % '("/", "/counts", "/orders")'}  # fmt: skip
    if words:
        files["ro.json"] = words
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body).lstrip() if rel != "module.yml" else body, encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


@pytest.fixture
def open_as(tmp_path):
    """A panel with the menu asked for, seen by a role: open_as(menu, role) → its client."""
    kept = []

    def panel(menu=LINKS, role="admin", words=""):
        if not kept:
            c = TestClient(build(tmp_path, menu, words))
            c.__enter__()
            kept.append(c)
        kept[0].cookies.clear()
        sign_in(kept[0], kept[0].app, f"{role}@example.ro", (role,))
        return kept[0]

    yield panel
    for c in kept:
        c.__exit__(None, None, None)


def _part(html, start):
    return re.search(rf"<{start}.*?</nav>", html, re.S).group(0)


def menu_of(c, path="/admin/"):
    """The menu's groups and links: {group: [(words, address)]}, and which link is here."""
    nav = _part(c.get(path).text, 'nav class="admin-nav"')
    nav = re.sub(r' <span class="count.*?</span></span>', "", nav)
    out, group = {}, ""
    for summary, close, href, here, words in re.findall(
        r'<summary>(.*?)</summary>|(</details>)|<a href="([^"]*)"( aria-current="page")?>(.*?)</a>', nav, re.S):
        if summary:
            group = summary
        elif close:
            group = ""
        else:
            out.setdefault(group, []).append((words, href) if not here else (words, href, "here"))
    return out


def tabs_of(c, path):
    page = c.get(path).text
    if 'class="tabs admin-tabs"' not in page:
        return []
    found = re.findall(r'<a href="([^"]*)"( aria-current="page")?>([^<]*)', _part(page, 'nav class="tabs admin-tabs"'))
    return [(words.strip(), href, "here") if here else (words.strip(), href) for href, here, words in found]


def test_a_menu_without_links_is_as_it_was_to_the_letter(open_as):
    """What every other application has: this markup was written down before links were."""
    c = open_as(PLAIN)
    page = c.get("/admin/shop/").text
    count = ' <span class="count warn">3<span class="visually-hidden"> waiting</span></span>'
    assert _part(page, 'nav class="admin-nav"') == (
        '<nav class="admin-nav" aria-label="Admin panel">\n      <a href="/admin/">Overview</a>\n'
        '      <details class="admin-group" open>\n        <summary>Trade</summary>\n        <div class="admin-group-links">'
        f'<a href="/admin/shop/" aria-current="page">Shop{count}</a><a href="/admin/stock/">Stock{count}</a>'
        '<a href="/admin/stock/counts">Counts</a><a href="/admin/stock/orders">Orders</a></div>\n      </details>'
        '      <details class="admin-group">\n        <summary>Community</summary>\n        <div class="admin-group-links">'
        '<a href="/admin/rating/">Ratings</a></div>\n      </details>'
        '      <details class="admin-group">\n        <summary>Site</summary>\n        <div class="admin-group-links">'
        '<a href="/admin/settings">Settings</a><a href="/admin/modules">Modules</a><a href="/admin/languages">Languages</a>'
        '<a href="/admin/themes">Themes</a><a href="/admin/auth/">Accounts</a>'
        '<a href="/admin/auth/team">The team</a><a href="/admin/auth/matrix">Roles and rights</a>'
        '<a href="/admin/auth/audit">Audit log</a></div>\n      </details>    </nav>'
    )
    assert _part(page, 'nav class="tabs admin-tabs"') == (
        '<nav class="tabs admin-tabs" aria-label="Sections">\n<a href="/admin/shop/" aria-current="page">Shop</a>'
        '<a href="/admin/settings/shop">Settings</a></nav>'
    )
    assert re.sub(r"<[^>]+>|\s+", " ", _part(page, 'nav class="panel-bottom"')).split() == \
        "⌂ Overview 6 Trade (6 waiting) • Community ⋯ More".split()


def test_the_applications_links_and_nothing_lost(open_as):
    c = open_as()
    menu = menu_of(c)
    assert list(menu) == ["", "Trade", "People", "Site"]
    assert menu[""] == [("Overview", "/admin/", "here"), ("Log", "/admin/auth/audit")]  # a link that stands alone
    # the first page there is; a link with none yet is not shown; a page no link names is kept in its module's group
    assert menu["Trade"] == [("Shops", "/admin/shop/"), ("Counts", "/admin/stock/counts"), ("Orders", "/admin/stock/orders")]
    assert menu["People"] == [("Accounts", "/admin/auth/"), ("Votes", "/admin/rating/")]
    assert menu["Site"][:2] == [("Settings", "/admin/settings"), ("Look", "/admin/themes")]
    assert {"/admin/modules", "/admin/languages", "/admin/auth/matrix"} <= {x[1] for x in menu["Site"][2:]}
    assert "nowhere" not in str(menu) and "gone" not in str(menu)


def test_a_links_pages_are_tabs_and_one_link_is_here(open_as):
    c = open_as()
    every = [("Shop", "/admin/shop/"), ("Price list", "/admin/shop/prices"), ("Stock", "/admin/stock/"), ("Its door", "/shop/open")]
    settings = ("Settings", "/admin/settings/shop")
    assert tabs_of(c, "/admin/shop/") == [(*every[0], "here"), *every[1:], settings]
    assert tabs_of(c, "/admin/shop/deva/prices") == [every[0], (*every[1], "here"), *every[2:], settings]  # one of its places
    assert [t for t in tabs_of(c, "/admin/shop/deva/till") if "here" in t] == []  # the link's, without a tab
    for path, link in (("/admin/shop/deva/prices", "Shops"), ("/admin/shop/deva/till", "Shops"), ("/admin/stock/", "Shops"),
                       ("/admin/stock/counts", "Counts"), ("/admin/stock/orders", "Orders"), ("/admin/auth/audit", "Log"),
                       ("/admin/auth/", "Accounts"), ("/admin/settings/shop", "Settings"), ("/admin/themes/regions", "Look")):
        here = [x[0] for links in menu_of(c, path).values() for x in links if "here" in x]
        assert here == [link], path
    assert tabs_of(c, "/admin/stock/counts") == []  # one page: no row of one tab
    assert tabs_of(c, "/admin/settings/shop") == [("Shop", "/admin/shop/"), ("Settings", "/admin/settings/shop", "here")]
    trail = re.sub(r"<[^>]+>|\s+", " ", _part(c.get("/admin/shop/deva/prices").text, 'nav class="panel-crumbs"'))
    assert trail.split() == "Overview › Trade › Shops › deva".split()


def test_each_role_is_shown_its_links(open_as):
    c = open_as(role="seller")
    menu = menu_of(c)
    assert menu["Trade"] == [("Shops", "/admin/shop/"), ("Orders", "/admin/stock/orders")]  # counting is not theirs
    assert "People" not in menu and menu[""] == [("Overview", "/admin/", "here")]  # shown to sellers, but no page of it opens
    assert "Its door" not in [t[0] for t in tabs_of(c, "/admin/shop/")]  # the site's own, no permission named: the administrators'
    c = open_as(role="counter")
    assert "Shops" in str(menu_of(c)) and c.get("/admin/auth/").status_code == 403
    assert menu_of(c, "/admin/shop/")["Trade"][0][0] == "Shops"
    # a link hidden is hidden, not forbidden: the page opens, and says where one is
    assert c.get("/admin/shop/").status_code == 200


@pytest.mark.parametrize("menu", [LINKS, PLAIN])
def test_the_foot_of_the_menu_says_who_and_in_what_role(open_as, menu):
    """With the application's own links; without them it is as it was, and so it is outside the panel."""
    c = open_as(menu, "seller")
    foot = c.get("/admin/").text.split('class="panel-rail-foot"')[1].split("</aside>")[0]
    assert ("<small class=\"muted\">seller</small>" in foot) is (menu is LINKS) and "Sign out" in foot
    assert 'class="who"' not in c.get("/cont/account").text


def test_what_waits_and_the_phones_bar(open_as):
    c = open_as()
    page = c.get("/admin/").text
    assert re.search(r'>Shops <span class="count warn">6<', page)  # all that waits behind it
    bar = re.sub(r"<[^>]+>|\s+", " ", _part(page, 'nav class="panel-bottom"')).split()
    assert bar == "⌂ Overview 6 Shops (6 waiting) • Log • People ⋯ More".split()  # those given a place, then the groups
    tab = re.search(r'<a href="/admin/stock/">Stock <span class="count warn">3<', c.get("/admin/shop/").text)
    assert tab


def test_the_names_are_the_catalogs(open_as):
    words = '{"menu@Shops": "Prăvălii", "menu@Overview": "Acasă", "menu@Price list": "Prețuri", "group@trade": "Negoț", "stock@admin.title": "Marfa", "Shops": "altceva"}'
    c = open_as(words=words)
    c.headers["Accept-Language"] = "ro"
    menu = menu_of(c)
    assert menu[""][0][0] == "Acasă" and menu["Negoț"][0][0] == "Prăvălii"
    assert [t[0] for t in tabs_of(c, "/admin/shop/")][:3] == ["Shop", "Prețuri", "Marfa"]
    assert "Prăvălii" in _part(c.get("/admin/shop/").text, 'nav class="panel-bottom"')


def test_a_menu_is_checked_as_it_is_read():
    group = AdminGroup.model_validate({"group": "a", "for": ["x"], "links": [{"title": "T", "pages": ["m/", {"path": "m/*/p", "tab": False}]}]})
    assert group.for_ == ["x"] and [p.path for p in group.links[0].pages] == ["m/", "m/*/p"]
    for wrong in ({}, {"modules": ["a"]}, {"group": "a", "links": [{"title": "T", "pages": []}]}, {"links": [{"pages": ["m/"]}]},
                  {"links": [{"title": "T", "pages": ["https://evil.example/"]}]}, {"links": [{"title": "T", "pages": ["//evil"]}]},
                  {"links": [{"title": "T", "pages": ["../m"]}]}, {"links": [{"title": "T", "pages": ["m/"], "role": "x"}]}):
        with pytest.raises(ValueError):
            AdminGroup.model_validate(wrong)
