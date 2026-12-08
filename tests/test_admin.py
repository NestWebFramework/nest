"""The admin panel: modules give it their pages; it shows each user the pages its roles open."""

import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user

from nest import create_app

APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base}
modules:
  - {name: content, route: /}
  - {name: redirects}
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: media, route: /media}
bind:
  nest.db: {providers: [db-sqlite]}
  nest.search: {providers: [search-sqlite]}
  nest.storage: {providers: [storage-local]}
"""


def make(tmp_path, manifest=APP):
    root = tmp_path / "site"
    root.mkdir(exist_ok=True)
    (root / "module.yml").write_text(textwrap.dedent(manifest), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


def sign_in(c, app, email, roles):
    create_user(app.state.nest.bindings.get("nest.db"), email, "correct horse battery", roles=roles)
    c.get("/healthz")
    c.cookies.clear()
    c.get("/healthz")
    c.post(
        "/cont/login",
        data={
            "csrf_token": c.cookies["nest_csrf"],
            "email": email,
            "password": "correct horse battery",
        },
    )


def test_the_panel_gathers_the_modules_pages(tmp_path):
    app = make(tmp_path)
    nest = app.state.nest
    assert nest.admin_root == "/admin"
    assert [
        (p.module, p.title, p.role, p.base) for p in sorted(nest.admin_pages, key=lambda p: p.order)
    ] == [
        ("content", "Content", "editor", "/admin/content"),
        ("redirects", "Redirects", "editor", "/admin/redirects"),
        ("auth", "Accounts", "admin", "/admin/auth"),
    ]
    with TestClient(app) as c:
        assert c.get("/admin/", follow_redirects=False).status_code == 303  # sign in first
        sign_in(c, app, "ed@example.ro", ("editor",))
        page = c.get("/admin/").text
        assert 'href="/admin/content/"' in page and 'href="/admin/redirects/"' in page
        editor = c.get("/admin/content/").text
        assert (
            'aria-current="page"' in editor and "/admin/redirects/" in editor
        )  # the panel's own menu
        assert c.get("/admin/redirects/").status_code == 200
        sign_in(c, app, "reader@example.ro", ())
        assert "Nothing here is open to you" in c.get("/admin/").text
        assert c.get("/admin/content/").status_code == 403


def test_without_the_panel_admin_pages_are_not_served(tmp_path, caplog):
    app = make(tmp_path, APP.replace("  - {name: admin, route: /admin}\n", ""))
    assert app.state.nest.admin_root is None
    assert "no module is the admin panel" in caplog.text
    with TestClient(app) as c:
        assert c.get("/admin/content/").status_code == 404


def test_accounts_in_the_panel(tmp_path):
    from nest_auth.sessions import AccountError, account, update_account

    app = make(tmp_path)
    db = app.state.nest.bindings.get("nest.db")
    with TestClient(app) as c:
        sign_in(c, app, "root@example.ro", ("admin",))
        root = account(db, 1)
        create_user(db, "ana@example.ro", "correct horse battery", roles=("editor",))
        listing = c.get("/admin/auth/?q=ana", headers={"HX-Request": "true"}).text  # the rows only
        assert "ana@example.ro" in listing and "root@example.ro" not in listing
        h = {"X-CSRF-Token": c.cookies["nest_csrf"]}
        r = c.post(
            "/admin/auth/2",
            data={"roles": "editor, moderator", "active": "1"},
            headers=h,
            follow_redirects=False,
        )
        assert r.status_code == 303 and account(db, 2).roles == ("editor", "moderator")
        r = c.post("/admin/auth/1", data={"roles": "editor", "active": "1"}, headers=h)
        assert (
            r.status_code == 400
            and "own administration" in r.text
            and "admin" in account(db, 1).roles
        )
        assert (
            c.post(
                "/admin/auth/2", data={"roles": "Bad Role!", "active": "1"}, headers=h
            ).status_code
            == 400
        )
        c.post(
            "/admin/auth/2", data={"roles": "editor"}, headers=h
        )  # not active: signed out, no sign-in
        assert account(db, 2).active is False
        with pytest.raises(AccountError, match="last administrator"):
            update_account(db, root.id, roles=[], active=True, by=999)
        assert c.get("/admin/auth/999").status_code == 404


def test_a_module_puts_a_bar_above_the_admin_pages(tmp_path):
    from markupsafe import Markup

    app = make(tmp_path)
    nest = app.state.nest
    with TestClient(app) as c:
        sign_in(c, app, "ed@example.ro", ("editor",))
        assert "test-bar" not in c.get("/admin/redirects/").text  # no module answers it
        seen = []

        def bar(request):
            seen.append(request.url.path)
            return Markup('<p class="test-bar">Lumea</p>') if "redirects" in request.url.path else None

        nest._lookups.setdefault("admin.bar", []).append(("test", bar))  # as a module's answer
        assert '<p class="test-bar">Lumea</p>' in c.get("/admin/redirects/").text
        assert "test-bar" not in c.get("/admin/content/").text and seen


def test_the_home_is_a_dashboard_of_the_modules_panels(tmp_path):
    app = make(tmp_path)
    nest = app.state.nest

    def panel(request):
        return {"title": "Lumea", "role": "editor", "facts": [{"label": "Oameni", "value": 42}],
                "head": ["Sat"], "rows": [{"cells": ["Rucăr"], "href": "/x"}], "wide": True}

    nest._lookups.setdefault("admin.dashboard", []).append(("test", panel))
    with TestClient(app) as c:
        sign_in(c, app, "ed@example.ro", ("editor",))
        home = c.get("/admin/").text
        assert "Lumea" in home and ">42<" in home and "Rucăr" in home
        assert 'dashboard-panel wide' in home and "table-wrap" not in home  # across, no scroll
        assert "This application" not in home  # the administrators' panel
        assert 'class="dashboard-group"' not in home  # the pages are in the menu alone
        sign_in(c, app, "reader2@example.ro", ("translator",))
        assert "Lumea" not in c.get("/admin/").text  # not its role
        sign_in(c, app, "root@example.ro", ("admin",))
        home = c.get("/admin/").text
        assert "Lumea" in home and "This application" in home and "Accounts" in home


def test_a_long_modules_settings_come_a_group_at_a_time_and_saving_one_keeps_the_others(tmp_path):
    """A module with many settings in groups shows one group at a time (a row of tabs); saving
    that tab changes only what it shows (an unshown checkbox is not turned off)."""
    root = tmp_path / "site"
    mod = root / "modules" / "many" / "many"
    mod.mkdir(parents=True)
    (mod / "__init__.py").write_text("def setup(host):\n    pass\n", encoding="utf-8")
    lines = ["module: {name: many, id: test.module.many, type: module, version: 0.1.0}", "main: many", "pages: false", "settings:"]
    for i in range(8):
        lines.append(f"  a{i}: {{type: int, default: {i}, group: Alpha}}")
    for i in range(6):
        lines.append(f"  b{i}: {{type: bool, default: true, group: Beta}}")
    (root / "modules" / "many" / "module.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    app = make(tmp_path, APP.replace("  - {name: media, route: /media}", "  - {name: media, route: /media}\n  - {name: many}"))
    with TestClient(app) as c:
        sign_in(c, app, "root@example.ro", ("admin",))
        page = c.get("/admin/settings/many").text
        assert 'name="many.a0"' in page and 'name="many.b0"' not in page and "group=Beta" in page
        beta = c.get("/admin/settings/many?group=Beta").text
        assert 'name="many.b0"' in beta and 'name="many.a0"' not in beta
        shown = ",".join(f"many.a{i}" for i in range(8))
        r = c.post("/admin/settings/many", data={"csrf_token": c.cookies["nest_csrf"], "many.a0": "5", "shown": shown,
                                                  "group": "Alpha", **{f"many.a{i}": str(i) for i in range(1, 8)}},
                   follow_redirects=False)
        assert r.status_code == 303 and "group=Alpha" in r.headers["location"]
        nest = app.state.nest
        assert nest.settings.get("many.a0") == 5 and nest.settings.get("many.b0") is True  # Beta untouched
