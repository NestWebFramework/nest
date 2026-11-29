"""The contact form: a visitor's message kept for the admins, robots turned away."""

import re
import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user
from nest_contact import service

from nest import create_app

PASSWORD = "correct horse battery"
APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: Satul, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - name: contact
    route: /contact
    config: {min_seconds: 0, per_hour: 2}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app) as c:
        c.nest, c.db = app.state.nest, app.state.nest.bindings.get("nest.db")
        yield c


def fields(page: str) -> dict[str, str]:
    return dict(re.findall(r'name="(csrf_token|stamp)" value="([^"]*)"', page))


def send(c, about="", **values):
    page = c.get(f"/contact/?despre={about}").text
    data = {**fields(page), "name": "Ana", "email": "ana@example.ro", "topic": "correction",
            "about": about, "body": "Biserica din Feldru e din 1783, nu din 1790.", **values}
    return c.post("/contact/", data=data, follow_redirects=False)


def test_a_message_is_kept_for_the_admins(site):
    page = site.get("/contact/?despre=/localitati/feldru/").text
    assert "Scrieți-ne" in page and "/localitati/feldru/" in page and 'name="website"' in page
    r = send(site, about="/localitati/feldru/")
    assert r.status_code == 303 and r.headers["location"].endswith("/contact/?trimis=1")
    assert "Mulțumim" in site.get(r.headers["location"]).text
    (m,) = service.listing(site.db)
    assert m.name == "Ana" and m.about == "/localitati/feldru/" and m.topic == "correction" and m.status == "new"
    assert m.address and "127" not in m.address  # the address kept only as a keyed hash
    told = [x for answer in site.nest.gather("agent.attention") for x in (answer or []) if x["key"] == "contact.new"]
    assert told and told[0]["count"] == 1  # the keeper hears of it


def test_robots_and_floods_are_turned_away(site):
    assert send(site, website="http://spam.example").status_code == 303  # the honeypot: a quiet thank-you
    assert service.listing(site.db) == []
    assert send(site, body="hi").status_code == 400  # too short
    links = " ".join(f"http://x{i}.example" for i in range(5))
    assert "Prea multe linkuri" in send(site, body=f"Vedeți {links} aici, vă rog.").text
    assert "nu pare corectă" in send(site, email="nu-e-email").text
    assert send(site, about="//evil.example/").status_code == 303  # an outside address: not kept as its page
    assert service.listing(site.db)[0].about == ""
    send(site, body="Al doilea mesaj, cu altceva de spus.")
    assert "Prea multe mesaje" in send(site, body="Al treilea mesaj, unul de prea mult.").text  # 2 an hour
    before = len(service.listing(site.db, status=""))
    send(site, body="Biserica din Feldru e din 1783, nu din 1790.")  # sent again: kept once
    assert len(service.listing(site.db, status="")) == before
    page = site.get("/contact/").text
    bad = site.post("/contact/", data={**fields(page), "stamp": "1.nope", "body": "Un mesaj fără o ștampilă bună."})
    assert bad.status_code == 400  # a stamp not ours


def test_the_admins_read_archive_and_delete(site):
    send(site, body="Satul Nepos are o moară veche pe pârâu, la capătul satului.")
    create_user(site.db, "root@example.ro", PASSWORD, roles=("admin",))
    site.get("/healthz")
    site.post("/cont/login", data={"csrf_token": site.cookies["nest_csrf"], "email": "root@example.ro", "password": PASSWORD})
    inbox = site.get("/admin/contact/").text
    assert "moară veche" in inbox and "Noi (1)" in inbox
    (m,) = service.listing(site.db)
    page = site.get(f"/admin/contact/{m.id}").text
    assert "mailto:ana@example.ro" in page and service.one(site.db, m.id).status == "read"  # opened: read
    site.post(f"/admin/contact/{m.id}/status", data={"csrf_token": site.cookies["nest_csrf"], "status": "archived"})
    assert service.one(site.db, m.id).status == "archived"
    site.post(f"/admin/contact/{m.id}/status", data={"csrf_token": site.cookies["nest_csrf"], "status": "delete"})
    assert service.one(site.db, m.id) is None


def test_old_messages_are_forgotten(site):
    from datetime import timedelta  # noqa: PLC0415

    from nest_contact.models import Message, utcnow  # noqa: PLC0415

    send(site)
    with site.db.session() as s, s.begin():
        s.query(Message).update({Message.created_at: utcnow() - timedelta(days=400)})
    assert service.forget_old(site.db, 365) == 1 and service.listing(site.db, status="") == []
