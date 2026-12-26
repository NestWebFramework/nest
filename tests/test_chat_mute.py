"""The chat's timed mute: a moderator keeps a member from writing for one of the choices, from
a message's menu (JSON) or from the admin panel's page; the muted member is told until when,
the others write on; an ended mute no longer holds; the moderators' pages are theirs alone."""

import contextlib
import re
import textwrap
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user
from nest_chat import service
from nest_chat.models import ChatMute, utcnow
from nest_chat.service import ChatError

from nest import create_app

PASSWORD = "correct horse battery"
APP = """
module: {name: sat, id: test.app.sat, type: application, version: 0.1.0}
application: {title: Sat, port: 8000, theme: base, languages: [ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - name: chat
    route: /taifas
    config: {timezone: Europe/Bucharest}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def app(tmp_path, monkeypatch):
    # who spoke when is kept in the process, by the member's number: each site here begins with nothing said
    monkeypatch.setattr(service, "_sent", type(service._sent)(service._sent.default_factory))
    root = tmp_path / "sat"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


def client(app, email=None, roles=(), name=""):
    c = TestClient(app)
    c.__enter__()
    db = app.state.nest.bindings.get("nest.db")
    if email:
        with contextlib.suppress(Exception):
            create_user(db, email, PASSWORD, roles=roles, name=name)
        c.get("/healthz")
        c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": email, "password": PASSWORD})
    c.db = db
    return c


def csrf(c):
    c.get("/healthz")
    return {"X-CSRF-Token": c.cookies["nest_csrf"]}


def say(c, text, room="site.room.sat"):
    return c.post(f"/taifas/{room}", json={"body": text}, headers=csrf(c))


def test_a_moderator_mutes_from_a_message_s_menu_and_the_member_is_told_until_when(app):
    ana = client(app, "ana@example.ro", name="Ana")
    ion = client(app, "ion@example.ro", name="Ion")
    mod = client(app, "mod@example.ro", roles=("moderator",), name="Mod")
    m = say(ana, "Bună seara!").json()
    # not a moderator: refused; hours not among the choices: refused
    assert ion.post(f"/taifas/mute/{m['id']}", json={"hours": 1}, headers=csrf(ion)).status_code == 403
    assert mod.post(f"/taifas/mute/{m['id']}", json={"hours": 5}, headers=csrf(mod)).status_code == 400
    assert mod.post("/taifas/mute/9999", json={"hours": 1}, headers=csrf(mod)).status_code == 404
    done = mod.post(f"/taifas/mute/{m['id']}", json={"hours": 24}, headers=csrf(mod))
    assert done.status_code == 200, done.text
    got = done.json()
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4} \d\d:\d\d", got["until"]) and got["until_iso"].endswith("Z")
    refused = say(ana, "Iar eu?")
    assert refused.status_code == 400
    assert f"Un moderator te-a oprit să scrii în taifas până la {got['until']}." in refused.json()["detail"]
    assert say(ion, "Eu scriu.").status_code == 200  # the others write on
    # the room's page: the form's refusal said politely
    page = ana.post("/taifas/site.room.sat", data={"body": "Tot eu", "csrf_token": ana.cookies["nest_csrf"]},
                    follow_redirects=True)
    assert "te-a oprit să scrii în taifas până la" in page.text and got["until"] in page.text
    # lifted
    assert ion.post(f"/taifas/unmute/{got['muted']}", headers=csrf(ion)).status_code == 403
    assert mod.post(f"/taifas/unmute/{got['muted']}", headers=csrf(mod)).status_code == 200
    assert say(ana, "Mulțumesc.").status_code == 200


def test_the_mute_holds_in_the_service_for_an_application_s_own_routes_and_ends(app):
    with TestClient(app):
        db = app.state.nest.bindings.get("nest.db")
        until = service.mute(db, 7, 1, by=1)
        with pytest.raises(ChatError) as e:
            service.say(db, "game.room.han", "game.c1", "Ion", "Salut", user_id=7)
        assert e.value.code == "muted" and e.value.params["until_iso"] == until.isoformat(timespec="seconds") + "Z"
        service.say(db, "game.room.han", "game.c2", "Ana", "Salut", user_id=8)  # another: speaks
        later = service.mute(db, 7, 168, by=1)  # a new mute replaces the older
        assert service.muted_until(db, 7) == later and len(service.mutes(db)) == 1
        with db.session() as s:  # its time is out
            s.get(ChatMute, 7).until = utcnow() - timedelta(minutes=1)
            s.commit()
        assert service.muted_until(db, 7) is None and service.mutes(db) == []
        service.say(db, "game.room.han", "game.c1", "Ion", "Iar aici", user_id=7)
        assert service.hour_choices("24, 1,x,168,1") == [1, 24, 168]


def test_the_moderation_queue_mutes_a_reported_message_s_writer_and_lists_the_mutes(app):
    ana = client(app, "ana@example.ro", name="Ana")
    ion = client(app, "ion@example.ro", name="Ion")
    mod = client(app, "mod@example.ro", roles=("moderator",), name="Mod")
    m = say(ana, "Ceva urât").json()
    ion.post(f"/taifas/report/{m['id']}", json={"reason": "vulgar"}, headers=csrf(ion))
    # the moderators' page is theirs: a member and a guest are turned away
    assert ion.get("/admin/chat/", follow_redirects=False).status_code == 403
    guest = client(app)
    assert guest.get("/admin/chat/", follow_redirects=False).status_code in (303, 401)
    assert ion.post(f"/admin/chat/{m['id']}", data={"do": "hide", "csrf_token": ion.cookies["nest_csrf"]},
                    follow_redirects=False).status_code == 403
    queue = mod.get("/admin/chat/")
    assert queue.status_code == 200 and f'/admin/chat/mute/{m["id"]}' in queue.text
    assert "1 oră" in queue.text and "1 zi" in queue.text and "7 zile" in queue.text
    assert "Nimeni nu e oprit din scris." in queue.text
    done = mod.post(f"/admin/chat/mute/{m['id']}", data={"hours": "168", "csrf_token": mod.cookies["nest_csrf"]},
                    follow_redirects=False)
    assert done.status_code == 303
    assert say(ana, "Și acum?").status_code == 400
    listed = mod.get("/admin/chat/").text
    assert "Ana" in listed and "/admin/chat/unmute/" in listed
    uid = int(re.search(r"/admin/chat/unmute/(\d+)", listed).group(1))
    mod.post(f"/admin/chat/unmute/{uid}", data={"csrf_token": mod.cookies["nest_csrf"]}, follow_redirects=False)
    assert say(ana, "Iertare.").status_code == 200


def test_nobody_mutes_an_account_with_a_role_they_do_not_hold(app):
    """From the message's menu and from the panel, and lifting a mute too: an administrator's account
    is not the moderators' to stop; the refusal is said in the reader's language."""
    boss = client(app, "boss@example.ro", roles=("admin",), name="Boss")
    mod = client(app, "mod@example.ro", roles=("moderator",), name="Mod")
    other = client(app, "other@example.ro", roles=("moderator",), name="Other")
    m = say(boss, "Bună seara!").json()
    uid = service.author(boss.db, m["id"])
    refused = mod.post(f"/taifas/mute/{m['id']}", json={"hours": 24}, headers=csrf(mod))
    assert refused.status_code == 403 and "numai un administrator" in refused.json()["detail"]
    assert mod.post(f"/admin/chat/mute/{m['id']}", data={"hours": "24"}, headers=csrf(mod)).status_code == 403
    assert service.muted_until(boss.db, uid) is None
    service.mute(boss.db, uid, 24)
    assert mod.post(f"/taifas/unmute/{uid}", headers=csrf(mod)).status_code == 403
    assert mod.post(f"/admin/chat/unmute/{uid}", headers=csrf(mod)).status_code == 403
    assert service.muted_until(boss.db, uid) is not None
    # one of the same role, and an account gone: as before
    m = say(other, "Eu scriu.").json()
    assert mod.post(f"/taifas/mute/{m['id']}", json={"hours": 24}, headers=csrf(mod)).status_code == 200
    service.mute(boss.db, 9999, 24)
    assert mod.post("/taifas/unmute/9999", headers=csrf(mod)).status_code == 200
