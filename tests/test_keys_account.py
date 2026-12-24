"""The keys module's account page, its owner's own: what the site keeps downloaded (the
modules' parts under their names, never a secret), the account deleted (the word typed, as the
purge does it, the browser signed out; never an administrator's), and one-time invitations
(from the command line and the admin panel: an account with a role, once, until they end)."""

import json
import re
import textwrap
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_keys import APP, SoftKey, browser, call, game, post, signed_in  # noqa: F401 - shared helpers, the fixture

from nest import create_app

PASSWORD = "correct horse battery"


def answer(client, name, owner, fn):
    """A module of the application answering ``name`` (as host.answer would)."""
    client.app_.state.nest._lookups.setdefault(name, []).append((owner, fn))


def login(c, email):
    c.get("/healthz")
    c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": email, "password": PASSWORD})


def test_my_data_downloaded_with_the_modules_parts_and_no_secret(game):  # noqa: F811
    post(game, "/intrare/nou", nume="Ion")
    soft = SoftKey()
    got = call(game, "/intrare/acces/inregistrare/optiuni").json()
    call(game, "/intrare/acces/inregistrare", {"ticket": got["ticket"], "credential": soft.create(got["options"])})
    answer(game, "account.export", "village", lambda uid: {"character": "Ion", "account": uid})
    answer(game, "account.export", "silent", lambda uid: None)
    page = game.get("/intrare/cont").text
    assert "Descarcă-mi datele" in page and "Șterge-mi contul" in page
    got = post(game, "/intrare/cont/date")
    assert got.status_code == 200 and "attachment" in got.headers["content-disposition"]
    data = json.loads(got.text)
    assert data["account"]["name"] == "Ion" and data["account"]["email"] is None
    assert data["village"] == {"character": "Ion", "account": data["account"]["id"]}
    assert "silent" not in data
    assert len(data["devices"]) == 1 and data["devices"][0]["last_seen_at"].endswith("Z")
    assert data["passkeys"][0]["synced"] is True and data["passkeys"][0]["created_at"]
    assert data["key"]["saved"] is False
    from nest_auth.models import Session
    from nest_keys.models import AccountKey, Passkey

    with game.db.session() as s:
        secrets = [*(x.id for x in s.query(Session)), *(x.id for x in s.query(AccountKey)),
                   *(x.id for x in s.query(Passkey))]
    assert secrets and not any(x in got.text for x in secrets)
    assert "password" not in got.text and "public_key" not in got.text
    guest = browser(game)
    assert post(guest, "/intrare/cont/date").status_code == 403


def test_my_account_deleted_only_with_the_word_and_as_the_purge_does_it(game):  # noqa: F811
    from nest_auth.models import User
    from nest_keys.models import AccountKey

    made = post(game, "/intrare/nou", nume="Ion")
    code = re.search(r"data-key-code>([a-z2-9-]{24})<", made.text).group(1)
    other = browser(game)
    post(other, "/intrare/cheie", cod=code)  # a second device
    forgotten = []
    answer(game, "account.forget", "village", forgotten.append)
    assert "ȘTERGE" in game.get("/intrare/cont/sterge").text
    wrong = post(game, "/intrare/cont/sterge", cuvant="da")
    assert wrong.status_code == 400 and "Nu s-a șters nimic" in wrong.text and signed_in(game)
    gone = post(game, "/intrare/cont/sterge", cuvant=" ștergE ")
    assert gone.status_code == 303 and gone.headers["location"] == "/intrare/?sters=1"
    assert not signed_in(game) and not signed_in(other)  # every device: its sessions are gone
    assert "Contul tău a fost șters" in game.get("/intrare/?sters=1").text
    assert len(forgotten) == 1
    with game.db.session() as s:
        assert s.query(User).count() == 0 and s.query(AccountKey).count() == 0
    assert post(browser(game), "/intrare/cheie", cod=code).status_code == 400  # its key: no more


def test_an_email_account_may_go_an_administrators_may_not(game):  # noqa: F811
    from nest_auth.sessions import create_user

    create_user(game.db, "ana@example.ro", PASSWORD)
    create_user(game.db, "root@example.ro", PASSWORD, roles=("admin",))
    admin = browser(game)
    login(admin, "root@example.ro")
    assert "Șterge-mi contul" not in admin.get("/intrare/cont").text
    refused = post(admin, "/intrare/cont/sterge", cuvant="ȘTERGE")
    assert refused.status_code == 403 and "administrator" in refused.text
    ana = browser(game)
    login(ana, "ana@example.ro")
    page = ana.get("/intrare/cont").text  # no key shown to an email's account: its data is not one
    assert "data-key-new" not in page and "cu el nu se poate intra în cont" in page
    assert post(ana, "/intrare/cont/sterge", cuvant="DELETE").status_code == 303
    from nest_auth.sessions import authenticate

    assert authenticate(game.db, "ana@example.ro", PASSWORD) is None
    assert authenticate(game.db, "root@example.ro", PASSWORD) is not None


def test_downloads_and_tries_are_limited_an_hour(tmp_path):
    root = tmp_path / "game"
    root.mkdir()
    (root / "module.yml").write_text(
        textwrap.dedent(APP).replace("new_accounts_per_day: 3}", "new_accounts_per_day: 3, account_actions_per_hour: 2}"),
        encoding="utf-8",
    )
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app) as c:
        post(c, "/intrare/nou")
        assert post(c, "/intrare/cont/date").status_code == 200
        assert post(c, "/intrare/cont/sterge", cuvant="nu").status_code == 400
        assert post(c, "/intrare/cont/date").status_code == 429
        assert post(c, "/intrare/cont/sterge", cuvant="ȘTERGE").status_code == 429
        assert signed_in(c)


# --- invitations ------------------------------------------------------------------------


def test_an_invitation_makes_an_account_with_its_role_once(game):  # noqa: F811
    from nest_auth.models import User
    from nest_keys.cli import invite

    link = invite(game.app_.state.nest, "tester", name="Maria", base="https://alfa.example.ro/")
    assert link.startswith("https://alfa.example.ro/intrare/invitatie#")
    code = link.split("#", 1)[1]
    assert "data-invite-form" in game.get("/intrare/invitatie").text
    came = post(game, "/intrare/invitatie", cod=code, adult="1")
    assert came.status_code == 303 and came.headers["location"] == "/joc" and signed_in(game)
    with game.db.session() as s:
        (u,) = s.query(User).all()
        assert u.roles == "tester" and u.name == "Maria" and u.email is None and u.password_hash is None
    again = post(browser(game), "/intrare/invitatie", cod=link, adult="1")  # the whole link pasted
    assert again.status_code == 400 and "a fost folosită" in again.text
    unknown = post(browser(game), "/intrare/invitatie", cod="aaaa-bbbb-cccc-dddd-eeee", adult="1")
    assert unknown.status_code == 400 and "nu e cunoscută" in unknown.text


def test_an_invitation_ends_and_gives_only_the_roles_allowed(game):  # noqa: F811
    from nest_keys import service
    from nest_keys.cli import invite
    from nest_keys.models import Invite, utcnow

    nest = game.app_.state.nest
    with pytest.raises(service.InviteError):
        invite(nest, "admin")
    with pytest.raises(service.InviteError):
        invite(nest, "tester", days=0)
    assert invite(nest, "tester").startswith("/intrare/invitatie#")  # no address known: the path
    link = invite(nest, "tester", days=1)
    with game.db.session() as s, s.begin():
        for x in s.query(Invite):
            x.expires_at = utcnow() - timedelta(minutes=1)
    ended = post(game, "/intrare/invitatie", cod=link.split("#")[1], adult="1")
    assert ended.status_code == 400 and "a expirat" in ended.text and not signed_in(game)
    # an invitation made for a role no longer allowed: refused when used
    code = service.new_invite(game.db, "editor", 3, allowed=["editor"])
    refused = post(browser(game), "/intrare/invitatie", cod=code, adult="1")
    assert refused.status_code == 400 and "nu mai e bună" in refused.text


def test_the_command_line_prints_an_invitation(tmp_path, monkeypatch, capsys):
    from nest.cli import main

    root = tmp_path / "game"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    monkeypatch.setenv("NEST_APP_WORKSPACE", str(tmp_path / "ws"))
    create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})  # its database made
    assert main(["keys", "invite", str(root), "--role", "tester", "--base", "https://alfa.example.ro"]) == 0
    assert re.search(r"^https://alfa\.example\.ro/intrare/invitatie#[a-z2-9-]{24}$", capsys.readouterr().out, re.M)
    assert main(["keys", "invite", str(root), "--role", "admin"]) == 1


def test_an_administrator_makes_an_invitation_in_the_panel(tmp_path):
    from nest_auth.sessions import create_user

    root = tmp_path / "game"
    root.mkdir()
    app_text = textwrap.dedent(APP).replace("modules:\n", "modules:\n  - {name: admin, route: /admin}\n", 1)
    (root / "module.yml").write_text(app_text, encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    create_user(app.state.nest.bindings.get("nest.db"), "root@example.ro", PASSWORD, roles=("admin",))
    with TestClient(app) as c:
        login(c, "root@example.ro")
        page = c.get("/admin/keys/").text
        assert "O invitație de unică folosință" in page and "<option>tester</option>" in page
        assert post(c, "/admin/keys/invite", role="admin", days="3").status_code == 200  # refused, said
        made = post(c, "/admin/keys/invite", role="tester", days="3", name="Maria")
        link = re.search(r"<code>(http://testserver/intrare/invitatie#[a-z2-9-]{24})</code>", made.text).group(1)
        assert "expiră în 3 zile" in made.text
    with TestClient(app) as tester:
        assert post(tester, "/intrare/invitatie", cod=link.split("#")[1], adult="1").headers["location"] == "/joc"
    with TestClient(app) as stranger:
        assert post(stranger, "/admin/keys/invite", role="tester").status_code in (302, 303, 401, 403)


def test_a_group_s_invitation_makes_an_account_for_each_till_its_places_are_taken(game):  # noqa: F811
    """A group's invitation (posted, say): an account of their own for each who opens it, up to its
    places; the age said first; extended (more places, more days) by its keeper; each use counted
    against the network's new accounts of the day, as a start is."""
    from nest_keys import service
    from nest_keys.cli import invite

    nest = game.app_.state.nest
    link = invite(nest, "tester", uses=2, name="Grupul de pe Facebook")
    code = link.split("#")[1]
    young = post(browser(game), "/intrare/invitatie", cod=code)  # the age not said
    assert young.status_code == 400 and "vârsta" in young.text
    first, second = browser(game), browser(game)
    assert post(first, "/intrare/invitatie", cod=code, adult="1").status_code == 303
    assert post(second, "/intrare/invitatie", cod=code, adult="1").status_code == 303
    third = post(browser(game), "/intrare/invitatie", cod=code, adult="1")
    assert third.status_code == 400 and "toate locurile" in third.text  # its two places taken
    (row,) = service.list_invites(game.db)
    assert (row["uses"], row["used"], row["full"], row["name"]) == (2, 2, True, "Grupul de pe Facebook")
    more = service.extend_invite(game.db, row["id"], uses=1, days=3)
    assert (more["uses"], more["full"]) == (3, False)
    with pytest.raises(service.InviteError):
        service.extend_invite(game.db, row["id"])  # nothing added
    # the network's new accounts of the day (3 here): two used already by this network
    assert post(browser(game), "/intrare/invitatie", cod=code, adult="1").status_code == 303
    four = invite(nest, "tester", uses=5).split("#")[1]
    blocked = post(browser(game), "/intrare/invitatie", cod=four, adult="1")
    assert blocked.status_code == 429 and "Prea multe conturi noi" in blocked.text


def test_a_group_s_invitation_names_no_account_after_itself(game):  # noqa: F811
    """A group's invitation's name is its label (where it was posted), never its accounts' names;
    an invitation made for one person still names that person's account."""
    from nest_keys import service

    group = service.new_invite(game.db, "tester", 3, "Facebook 2", allowed=["tester"], uses=5)
    one = service.new_invite(game.db, "tester", 3, "Maria", allowed=["tester"])
    assert service.use_invite(game.db, group, allowed=["tester"]).name == ""
    assert service.use_invite(game.db, one, allowed=["tester"]).name == "Maria"


def test_a_new_account_never_takes_a_name_someone_has_where_names_are_unique(game):  # noqa: F811
    """Its character's (or its invitation's) name is another's: the account has none of its own,
    and goes by what the application knows it as."""
    from nest_auth import create_keyless, users_by_ids
    from nest_keys import service

    nest = game.app_.state.nest

    def begin(name):
        uid = keyless_ids(game.db)
        post(browser(game), "/intrare/nou", nume=name)
        (new,) = keyless_ids(game.db) - uid
        return users_by_ids(game.db, [new])[new].name

    create_keyless(game.db, "Paznic")
    assert begin("Paznic") == "Paznic"  # as before, unless the site says so
    nest.settings.set("auth.unique_names", True)
    assert begin("paznic\ufe0f") == "" and begin("  Ilinca  Munteanu") == "Ilinca Munteanu"
    one = service.new_invite(game.db, "tester", 3, "Paznic", allowed=["tester"])
    before = keyless_ids(game.db)
    assert post(browser(game), "/intrare/invitatie", cod=one, adult="1").status_code == 303
    (new,) = keyless_ids(game.db) - before
    assert users_by_ids(game.db, [new])[new].name == ""


def keyless_ids(db):
    from nest_auth import keyless_accounts

    return {uid for uid, _made, _last in keyless_accounts(db)}


def test_an_email_account_makes_a_key_only_where_the_site_allows_it(game):  # noqa: F811
    """key_with_email: off, its page shows no key and none is made; on, the key signs in another
    browser, and the page says what more it opens for an account with a role beyond an invitation's."""
    from nest_auth.sessions import create_user, update_account

    ana_user = create_user(game.db, "ana@example.ro", PASSWORD, name="Ana")
    ana = browser(game)
    login(ana, "ana@example.ro")

    def asked():
        return ana.post("/intrare/cheie/noua.json", headers={"X-CSRF-Token": ana.cookies["nest_csrf"]})

    assert asked().status_code == 403
    game.app_.state.nest.settings.set("keys.key_with_email", True)
    page = ana.get("/intrare/cont").text
    assert "data-key-new" in page and "administrarea lui" not in page
    code = asked().json()["code"]
    phone = browser(game)
    assert post(phone, "/intrare/cheie", cod=code).status_code == 303 and signed_in(phone)
    for roles, said in ((["tester"], False), (["tester", "moderator"], True)):
        update_account(game.db, ana_user.id, roles=roles, active=True, by=ana_user.id)
        fresh = browser(game)
        login(fresh, "ana@example.ro")
        assert ("administrarea lui" in fresh.get("/intrare/cont").text) is said


def test_what_asks_the_other_modules_is_answered_by_the_engine(tmp_path):
    """Under nest serve with an engine: the data downloaded and the account deleted ask the modules
    of the process that holds their state; the page and everything else stay the worker's."""
    import httpx

    from nest.engine import EngineProxy

    root = tmp_path / "game"
    (root / "modules/worlds").mkdir(parents=True)
    (root / "modules/worlds/module.yml").write_text(textwrap.dedent("""
        module: {name: worlds, id: test.module.worlds, type: module, version: 0.1.0, title: Worlds}
        main: worlds
        one_process: true
        """), encoding="utf-8")
    (root / "modules/worlds/worlds.py").write_text(textwrap.dedent("""
        from fastapi import APIRouter
        router = APIRouter()
        GONE = []

        def setup(host):
            host.mount(router)
            engine = host.role == "engine"
            host.answer("account.export", lambda uid: {"character": "Ion"} if engine else {})
            host.answer("account.forget", lambda uid: GONE.append(uid) if engine else None)
            host.answer("worlds.gone", lambda _=None: GONE)
        """), encoding="utf-8")
    manifest = textwrap.dedent(APP).replace("modules:\n", "modules:\n  - {name: worlds, route: /worlds}\n", 1)
    assert "worlds" in manifest
    (root / "module.yml").write_text(manifest, encoding="utf-8")
    ws = {"NEST_APP_WORKSPACE": str(tmp_path / "ws")}
    engine = create_app(root, environ={**ws, "NEST_ROLE": "engine"})
    worker = create_app(root, environ={**ws, "NEST_ROLE": "web", "NEST_ENGINE_URL": "http://engine"})
    with TestClient(engine), TestClient(worker) as c:
        proxy = worker.middleware_stack
        while not isinstance(proxy, EngineProxy):
            proxy = proxy.app
        proxy._client = httpx.AsyncClient(transport=httpx.ASGITransport(app=engine), base_url="http://engine")
        post(c, "/intrare/nou", nume="Ion")
        assert "x-nest-process" not in c.get("/intrare/cont").headers
        got = post(c, "/intrare/cont/date")
        assert got.headers["x-nest-process"] == "engine" and got.headers["cache-control"] == "no-store"
        assert got.json()["worlds"] == {"character": "Ion"} and got.json()["account"]["name"] == "Ion"
        scope = {"type": "http", "path": "/en/intrare/cont/date", "method": "POST", "headers": []}
        assert proxy._mine(scope) is ("en" in worker.state.nest.site_languages)
        assert not proxy._mine({**scope, "path": "/intrare/cont/date", "method": "GET"})
        assert not proxy._mine({**scope, "path": "/xx/intrare/cont/date"})
        refused = c.post("/intrare/cont/date", data={"csrf_token": "no"})
        assert refused.status_code == 403
        gone = post(c, "/intrare/cont/sterge", cuvant="DELETE")
        assert gone.status_code == 303 and engine.state.nest.gather("worlds.gone") == [[1]] and "nest_session" not in c.cookies
