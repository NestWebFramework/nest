"""The admin pages of the reported letters and of the ratings: the panel guards nothing by itself
(each module's pages guard themselves), and these two were open to anyone: a visitor read the
reported letters and judged them, closed and reset the ratings."""

import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user

from nest import create_app

APP = """
module: {name: site, id: test.app.guards, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base}
modules:
  - {name: messages, route: /scrisori}
  - {name: rating, route: /nota}
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app, follow_redirects=False) as c:
        db = app.state.nest.bindings.get("nest.db")
        create_user(db, "mod@example.ro", "correct horse battery", roles=("moderator",))
        create_user(db, "admin@example.ro", "correct horse battery", roles=("admin",))
        c.get("/healthz")
        yield c


def sign_in(c, email):
    r = c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": email,
                                    "password": "correct horse battery"})
    assert r.status_code in (302, 303)


def opened(c, path):
    return c.get(path).status_code == 200


def done(c, path, **data):
    r = c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **data})
    return r.status_code == 303 and "/cont" not in r.headers.get("location", "")


def test_a_visitor_neither_reads_nor_judges_the_reported_letters_nor_touches_the_ratings(site):
    assert not opened(site, "/admin/messages/")
    assert not done(site, "/admin/messages/1", do="hide")
    assert not opened(site, "/admin/rating/")
    for path, data in (("/admin/rating/inchide", {"subject": "x", "closed": "1"}),
                       ("/admin/rating/sterge", {"subject": "x"}), ("/admin/rating/uita", {"print": "p"})):
        assert not done(site, path, **data)


def test_a_moderator_judges_the_letters_but_not_the_ratings(site):
    sign_in(site, "mod@example.ro")
    assert opened(site, "/admin/messages/")
    assert not opened(site, "/admin/rating/")
    assert not done(site, "/admin/rating/sterge", subject="x")


def test_the_administrator_has_both(site):
    sign_in(site, "admin@example.ro")
    assert opened(site, "/admin/messages/") and opened(site, "/admin/rating/")
