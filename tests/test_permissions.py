"""Permissions: the modules declare them (module.yml permissions:), a role holds them by default
or by the matrix's word (Accounts → Permissions), a route asks for one (require), every admin page
is guarded at its mount by its roles or its module's permissions, and the audit log keeps who
changed what."""

import re
import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user

from nest import create_app

APP = """
module: {name: site, id: test.app.perms, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base}
modules:
  - {name: messages, route: /scrisori}
  - {name: rating, route: /nota}
  - {name: forum, route: /forum}
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
bind:
  nest.db: {providers: [db-sqlite]}
"""
PASSWORD = "correct horse battery"


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app, follow_redirects=False) as c:
        c.db = app.state.nest.bindings.get("nest.db")
        c.nest = app.state.nest
        for email, roles in (("admin@example.ro", ("admin",)), ("mod@example.ro", ("moderator",)),
                             ("ed@example.ro", ("editor",)), ("nobody@example.ro", ())):
            create_user(c.db, email, PASSWORD, roles=roles)
        c.get("/healthz")
        yield c


def sign_in(c, email):
    c.cookies.clear()
    c.get("/healthz")
    r = c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": email, "password": PASSWORD})
    assert r.status_code in (302, 303)


def status(c, path):
    return c.get(path).status_code


def matrix(c):
    return c.nest.module_state["auth"]["matrix"]


def test_the_modules_declare_their_permissions_and_the_administrators_hold_them_all(site):
    declared = site.nest.permissions
    assert {"auth.accounts", "auth.matrix", "audit.view"} <= set(declared)
    assert declared["auth.matrix"]["level"] == "danger" and declared["auth.matrix"]["module"] == "auth"
    m = matrix(site)
    assert m.holds(frozenset({"admin"})) == frozenset(declared)
    assert "audit.view" not in m.holds(frozenset({"moderator"}))


def test_a_permission_given_in_the_matrix_opens_its_page_and_only_it(site):
    sign_in(site, "mod@example.ro")
    assert status(site, "/admin/auth/audit") == 403
    assert status(site, "/admin/auth/matrix") == 403

    sign_in(site, "admin@example.ro")
    page = site.get("/admin/auth/matrix?change=1").text
    assert "audit.view" in page and "moderator" in page
    r = site.post("/admin/auth/matrix", data={"csrf_token": site.cookies["nest_csrf"],
                                               "shown": ["moderator|audit.view", "moderator|auth.matrix"],
                                               "cell": ["moderator|audit.view"], "why": "reads the log"})
    assert r.status_code == 303
    assert matrix(site).granted("moderator", "audit.view")

    sign_in(site, "mod@example.ro")
    assert status(site, "/admin/auth/audit") == 200  # the audit log: given
    assert status(site, "/admin/auth/matrix") == 403  # the matrix: not
    assert status(site, "/admin/auth/") == 403  # the accounts: not
    assert "/admin/auth/audit" in site.get("/admin/").text  # and its link in the menu

    sign_in(site, "admin@example.ro")  # taken back
    site.post("/admin/auth/matrix", data={"csrf_token": site.cookies["nest_csrf"], "shown": ["moderator|audit.view"], "why": "no longer"})
    sign_in(site, "mod@example.ro")
    assert status(site, "/admin/auth/audit") == 403


def test_a_default_taken_away_and_given_back_keeps_no_row(site):
    site.nest.permissions["forum.moderate"] = {"name": "forum.moderate", "label": "x", "level": "write",
                                               "module": "forum", "roles": ("moderator",), "description": ""}
    m = matrix(site)
    m.load(site.db)
    assert "forum.moderate" in m.holds(frozenset({"moderator"}))
    assert m.set(site.db, "moderator", "forum.moderate", False, None)
    assert "forum.moderate" not in m.holds(frozenset({"moderator"}))
    assert m.set(site.db, "moderator", "forum.moderate", True, None)
    assert m.overrides == {}  # back at its default: no row kept
    assert not m.set(site.db, "admin", "forum.moderate", False, None)  # the administrators keep everything


def test_a_change_of_roles_is_in_the_audit_log(site):
    sign_in(site, "admin@example.ro")
    from nest_auth.models import User  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    with site.db.session() as s:
        uid = s.scalar(select(User.id).where(User.email == "nobody@example.ro"))
    site.post(f"/admin/auth/{uid}", data={"csrf_token": site.cookies["nest_csrf"], "role": ["moderator"], "active": "1"})
    log = site.get("/admin/auth/audit").text
    assert f'href="/admin/auth/{uid}"' in log and "→ moderator" in log and 'title="auth.accounts"' in log


def _admin_pages(app):
    """Every admin page's GET routes without a parameter in their path."""
    for page in app.state.nest.admin_pages:
        for r in page.router.routes:
            path = getattr(r, "path", "")
            if "GET" in (getattr(r, "methods", None) or ()) and "{" not in path:
                yield page.base + path


def test_no_admin_page_answers_a_role_that_does_not_hold_it(site):
    """The route walk: a visitor reaches none; each role only the pages its roles or permissions open."""
    nest = site.nest
    pages = {p.module: p for p in nest.admin_pages}
    paths = sorted(set(_admin_pages(site.app)))
    assert paths
    site.cookies.clear()
    for path in paths:
        assert status(site, path) != 200, f"a visitor reached {path}"
    for email, roles in (("nobody@example.ro", set()), ("mod@example.ro", {"moderator"}), ("ed@example.ro", {"editor"})):
        sign_in(site, email)
        for path in paths:
            module = path[len(nest.admin_root) + 1:].split("/", 1)[0]
            page = pages.get(module)
            if page is None:
                continue  # the panel's own pages (settings, modules...): the administrators'
            allowed = bool(roles & page.roles())
            if not allowed:
                assert status(site, path) != 200, f"{email} reached {path}"


def _posts(app):
    """Every address of the panel a form may be sent to, its parameters filled in: (path, module)."""
    from nest_admin import languages, modules, regions, settings, themes  # noqa: PLC0415

    root = app.state.nest.admin_root
    own = [r for part in (languages, modules, regions, settings, themes) for r in part.router.routes]
    found = [(root + r.path, "") for r in own if "POST" in (r.methods or ())]
    found += [(p.base + r.path, p.module) for p in app.state.nest.admin_pages for r in p.router.routes if "POST" in (r.methods or ())]
    return sorted({(re.sub(r"{\w+:int}", "999999", re.sub(r"{\w+}", "none", path)), module) for path, module in found})


def test_no_form_of_the_panel_is_taken_from_a_role_that_does_not_hold_it(site):
    """The same walk for what changes something. Only refusals are walked (a guard answers before
    the handler), so nothing is done: a role is asked nowhere it may enter."""
    nest = site.nest
    pages = {p.module: p for p in nest.admin_pages}
    posts = _posts(site.app)
    assert len(posts) > 20 and any(m == "" and "/settings/" in p for p, m in posts)
    site.cookies.clear()
    site.get("/healthz")
    form = {"csrf_token": site.cookies["nest_csrf"]}
    for path, _module in posts:
        assert site.post(path, data=form).status_code == 401, f"a visitor's form was taken at {path}"
    for email, role in (("nobody@example.ro", ""), ("mod@example.ro", "moderator"), ("ed@example.ro", "editor")):
        sign_in(site, email)
        form = {"csrf_token": site.cookies["nest_csrf"]}
        held = matrix(site).holds(frozenset({role} - {""}))
        for path, module in posts:
            module = module or path[len(nest.admin_root) + 1:].split("/", 1)[0]
            page = pages.get(module)
            if page is not None and (role in page.roles() or any(nest.permissions[p]["module"] == module for p in held)):
                continue
            assert site.post(path, data=form).status_code == 403, f"{email}'s form was taken at {path}"


def test_what_waits_shows_on_the_home_to_whoever_may_open_its_page(site):
    """A reported message waits for the moderators: a tile on their panel's home, linked to its page."""
    from nest_auth.models import User  # noqa: PLC0415
    from nest_messages import service as messages  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    with site.db.session() as s:
        ids = {e: s.scalar(select(User.id).where(User.email == e)) for e in ("nobody@example.ro", "ed@example.ro")}
    messages.start(site.db, ids["nobody@example.ro"], [ids["ed@example.ro"]], "Bună", "vorbe urâte")
    from nest_messages.models import Message  # noqa: PLC0415

    with site.db.session() as s:
        mid = s.scalar(select(Message.id).order_by(Message.id.desc()))
    assert messages.report(site.db, mid, ids["ed@example.ro"], "urât")
    sign_in(site, "mod@example.ro")
    home = site.get("/admin/").text
    assert "/admin/messages/" in home and "tile" in home
    sign_in(site, "ed@example.ro")  # an editor does not judge messages: no tile
    assert 'href="/admin/messages/"' not in site.get("/admin/").text
