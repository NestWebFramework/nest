"""What a role that is not the administrator's may not do, and what it may again: accounts holding
a role it does not cover, permissions of the administrators alone, a module's default taken away,
the panel's Settings, keys of accounts with a role, and modules the panel does not take back."""

import re
import textwrap
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from nest_auth.models import AuditEntry, Session, User
from nest_auth.permissions import entries, grant, grants_of
from nest_auth.sessions import CurrentUser, account, create_keyless, create_user, update_account
from sqlalchemy import select, update

from nest import create_app

APP = """
module: {name: site, id: test.app.safe, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base}
modules:
  - {name: forum, route: /forum}
  - {name: shop, route: /shop}
  - {name: admin, route: /admin}
  - name: auth
    route: /cont
    config: {implies: "keeper: moderator editor"%s}
  - {name: keys, route: /intrare, config: {key_with_email: true}}
bind:
  nest.db: {providers: [db-sqlite]}
  nest.search: {providers: [search-sqlite]}
"""
SHOP = """
module: {name: shop, id: test.module.shop, type: module, version: 0.1.0}
main: shop
admin: {title: Shop, role: moderator, settings_role: keeper}
settings:
  price: {type: float, default: 0.5, max: 100}
  many: {type: int, default: 12}
  open: {type: bool, default: true}
  word: {type: str, default: "good day"}
  unset: {type: str}
  code: {type: str, secret: true}
"""
CODE = """
from fastapi import APIRouter
router, pages = APIRouter(), APIRouter()

@pages.get("/")
def home():
    return {"shop": True}

def setup(host):
    host.mount(router)
    host.admin(pages)
"""
PASSWORD = "correct horse battery"


@pytest.fixture
def make(tmp_path):
    """The site, with more of auth's configuration if a test asks; signed in as nobody."""
    opened = []

    def build(config=""):
        root = tmp_path / "site"
        (root / "modules/shop/shop").mkdir(parents=True)
        (root / "module.yml").write_text(textwrap.dedent(APP % (", " + config if config else "")), encoding="utf-8")
        (root / "modules/shop/module.yml").write_text(SHOP, encoding="utf-8")
        (root / "modules/shop/shop/__init__.py").write_text(CODE, encoding="utf-8")
        app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"),
                                        "NEST_REGISTRY_URL": "http://127.0.0.1:9"})  # (no registry is asked)
        c = TestClient(app, follow_redirects=False)
        c.__enter__()
        opened.append(c)
        c.nest, c.db = app.state.nest, app.state.nest.bindings.get("nest.db")
        c.ids = {}
        for name, roles in (("root", ("admin",)), ("keeper", ("keeper",)), ("mod", ("moderator",)),
                            ("tester", ("tester",)), ("ana", ())):
            c.ids[name] = create_user(c.db, f"{name}@example.ro", PASSWORD, name=name, roles=roles).id
        return c

    yield build
    for c in opened:
        c.__exit__(None, None, None)


def sign_in(c, name):
    c.cookies.clear()
    c.get("/healthz")
    assert send(c, "/cont/login", email=f"{name}@example.ro", password=PASSWORD).status_code == 303


def send(c, path, **data):
    c.get("/healthz")
    return c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **data})


def matrix(c):
    return c.nest.module_state["auth"]["matrix"]


def roles_of(c, name):
    return set(account(c.db, c.ids[name]).roles)


def allow(c, role, permission):
    assert matrix(c).set(c.db, role, permission, True, None)


# --- a role that gives no right --------------------------------------------------------------------


def test_a_role_that_gives_no_right_does_not_stand_in_the_way(make):
    c = make()
    giving = matrix(c).giving()
    assert {"admin", "keeper", "moderator", "editor"} <= giving and "tester" not in giving

    def who(*roles, known=True):
        return CurrentUser(id=1, email="", name="", roles=frozenset(roles), giving=giving if known else None)

    assert who("keeper").covers(("tester",)) and who("keeper").covers(("tester", "moderator"))
    assert who("moderator").covers(("tester",)) and who("moderator").covers(())
    assert not who("moderator").covers(("tester", "keeper")) and not who("keeper").covers(("admin",))
    assert not who("keeper", known=False).covers(("tester",))  # not known what it gives: it counts
    assert who("admin").covers(("admin", "tester"))
    assert not who("tester").entrusted and who("tester", "moderator").entrusted


def test_a_role_given_a_right_in_the_matrix_counts_from_then_on(make):
    c = make()
    allow(c, "tester", "audit.view")
    assert "tester" in matrix(c).giving()
    assert c.ids["tester"] in c.nest.lookup("auth.entrusted", None)


# --- the accounts ----------------------------------------------------------------------------------


def test_with_the_accounts_a_role_acts_only_on_those_it_covers(make):
    c = make()
    allow(c, "keeper", "auth.accounts")
    sign_in(c, "keeper")
    ids, before = c.ids, len(entries(c.db))
    assert send(c, f"/admin/auth/{ids['root']}", role="admin").status_code == 403  # deactivated
    assert send(c, f"/admin/auth/{ids['root']}/sign-out").status_code == 403
    assert send(c, f"/admin/auth/{ids['mod']}", role=["moderator", "admin"], active="1").status_code == 403
    assert send(c, f"/admin/auth/{ids['keeper']}", role=["keeper", "admin"], active="1").status_code == 403
    assert send(c, f"/admin/auth/{ids['keeper']}", role="keeper").status_code == 403  # itself, inactive
    assert send(c, f"/admin/auth/{ids['keeper']}/grant", role="moderator", scope="world:one").status_code == 403
    assert roles_of(c, "mod") == {"moderator"} and roles_of(c, "keeper") == {"keeper"}
    assert account(c.db, ids["root"]).active and account(c.db, ids["keeper"]).active
    assert len(entries(c.db)) == before  # what was refused is not written as done
    # what it covers it still does
    assert send(c, f"/admin/auth/{ids['ana']}", role="moderator", active="1").status_code == 303
    assert send(c, f"/admin/auth/{ids['tester']}", role="tester").status_code == 303
    assert roles_of(c, "ana") == {"moderator"} and not account(c.db, ids["tester"]).active
    assert len(entries(c.db)) == before + 2


def test_a_role_held_in_a_part_only_counts_too(make):
    c = make()
    allow(c, "moderator", "auth.accounts")
    grant(c.db, c.ids["ana"], "keeper", "world:one")
    (held,) = grants_of(c.db, c.ids["ana"])
    sign_in(c, "mod")
    assert send(c, f"/admin/auth/{c.ids['ana']}", active="1").status_code == 403
    assert send(c, f"/admin/auth/{c.ids['ana']}/grant/{held.id}/delete").status_code == 403
    # another account's address does not reach it either
    assert send(c, f"/admin/auth/{c.ids['tester']}/grant/{held.id}/delete").status_code == 303
    assert [g.id for g in grants_of(c.db, c.ids["ana"])] == [held.id]


def test_the_last_active_administrator_stays_one(make):
    c = make()
    for change in ({"roles": ["admin"], "active": False}, {"roles": ["keeper"], "active": True}):
        with pytest.raises(ValueError, match="last administrator"):
            update_account(c.db, c.ids["root"], by=c.ids["ana"], **change)
    assert account(c.db, c.ids["root"]).active and roles_of(c, "root") == {"admin"}


# --- the matrix ------------------------------------------------------------------------------------


def test_what_is_the_administrators_alone_is_given_to_nobody(make):
    c = make('admin_only_permissions: "auth.accounts, auth.matrix"')
    from nest_auth.models import RolePermission

    with c.db.session() as s, s.begin():  # ticked before the site said so
        s.add(RolePermission(role="keeper", permission="auth.accounts", granted=True))
    m = matrix(c)
    m.load(c.db)
    assert "auth.accounts" not in m.holds(frozenset({"keeper"})) and "auth.accounts" in m.holds(frozenset({"admin"}))
    assert not m.set(c.db, "keeper", "auth.matrix", True, None)
    sign_in(c, "keeper")
    assert c.get("/admin/auth/").status_code == 403
    sign_in(c, "root")
    page = c.get("/admin/auth/matrix?change=1").text
    assert 'value="keeper|auth.accounts"' not in page and 'value="keeper|audit.view"' in page
    refused = send(c, "/admin/auth/matrix", shown=["keeper|audit.view", "keeper|auth.matrix"],
                   cell=["keeper|audit.view", "keeper|auth.matrix"])
    assert refused.status_code == 403 and not entries(c.db, action="auth.matrix")
    assert "audit.view" not in m.holds(frozenset({"keeper"}))  # nothing of that form was done


def test_a_module_s_default_is_taken_away_from_a_role(make):
    c = make('grants: "keeper: forum.boards", revokes: "moderator: forum.boards"')
    m = matrix(c)
    assert "moderator" in c.nest.permissions["forum.boards"]["roles"]  # the module's own word
    assert "forum.boards" not in m.holds(frozenset({"moderator"})) and "forum.boards" in m.holds(frozenset({"keeper"}))
    assert "forum.moderate" in m.holds(frozenset({"moderator"}))
    sign_in(c, "mod")
    assert c.get("/admin/forum/").status_code == 403
    allow(c, "moderator", "forum.boards")  # the matrix has the last word
    assert "forum.boards" in m.holds(frozenset({"moderator"}))


# --- the panel's Settings ---------------------------------------------------------------------------

AS_SHOWN = {"shop.price": "0.5", "shop.many": "12", "shop.open": "1", "shop.word": "good day", "shop.unset": "", "shop.code": ""}


def test_whoever_changed_settings_still_does_and_only_theirs(make):
    c = make()
    assert c.nest.permissions["panel.settings"]["roles"] == ("keeper",)
    sign_in(c, "keeper")
    assert c.get("/admin/settings").headers["location"] == "/admin/settings/shop"
    assert 'href="/admin/settings"' in c.get("/admin/").text and "/admin/settings/shop" in c.get("/admin/settings/shop").text
    assert send(c, "/admin/settings/shop", **AS_SHOWN).status_code == 303
    assert c.get("/admin/settings/auth").status_code == 403 and send(c, "/admin/settings/auth").status_code == 403
    sign_in(c, "mod")  # the right without the module's word opens nothing
    allow(c, "moderator", "panel.settings")
    assert c.get("/admin/settings/shop").status_code == 403 and c.get("/admin/settings").status_code == 403


def test_without_the_right_no_settings_page_opens(make):
    c = make('revokes: "keeper: panel.settings"')
    sign_in(c, "keeper")
    for path in ("/admin/settings", "/admin/settings/shop", "/admin/settings/themes"):
        assert c.get(path).status_code == 403, path
    assert send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.many": "3"}).status_code == 403
    assert c.nest.settings.get("shop.many") == 12 and not entries(c.db)
    assert "/admin/settings" not in c.get("/admin/").text
    sign_in(c, "root")
    assert c.get("/admin/settings/shop").status_code == 200


def acts(db, **asked):
    """The acts of the log that were done, the last first: not one refused, nor the row saying so."""
    rows = entries(db, **asked)
    refused = {r.of_id for r in rows if r.outcome in ("refused", "failed")}
    return [r for r in rows if r.of_id is None and r.id not in refused]


def test_saving_writes_only_what_changed_and_says_so(make):
    c = make()
    sign_in(c, "root")
    s = c.nest.settings
    send(c, "/admin/settings/shop", **AS_SHOWN)
    assert {k for k in AS_SHOWN if s.source(k) == "store"} == set() and not entries(c.db)
    send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.many": "13"})
    assert {k for k in AS_SHOWN if s.source(k) == "store"} == {"shop.many"}
    (row,) = entries(c.db)
    assert (row.action, row.target, row.before, row.after) == ("panel.settings", "setting:shop.many", "12", "13")
    assert (row.user_id, row.who) == (c.ids["root"], "")  # its number: the name is looked up when shown
    send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.many": "13", "reset:shop.many": "1"})
    assert s.source("shop.many") == "default"
    assert (acts(c.db)[0].before, entries(c.db)[0].after) == ("13", "12")  # (known once it is reset)
    refused = send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.many": "7", "shop.price": "dear"})
    assert refused.status_code == 400 and s.get("shop.many") == 12 and len(acts(c.db)) == 2


def test_a_secret_is_recorded_without_its_value(make):
    c = make()
    sign_in(c, "root")
    for value in ("hush-hush-1", "hush-hush-2"):
        send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.code": value})
        assert c.nest.settings.get("shop.code") == value
    rows = entries(c.db)
    assert [r.target for r in rows] == ["setting:shop.code"] * 2 and {r.after for r in rows} == {"changed"}
    with c.db.session() as s:
        assert "hush" not in " ".join(f"{r.before} {r.after} {r.reason} {r.target}" for r in s.scalars(select(AuditEntry)))


@pytest.mark.parametrize("end", ["\r", "\n", "\r\n", "\x85", "\u2028", "\x0b"])
def test_a_text_does_not_write_another_module_s_setting(make, end):
    """The settings' file is a line a setting: a text with an end of line in it would set another's."""
    c = make()
    sign_in(c, "keeper")
    r = send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.word": f"hello{end}auth.grants=keeper: auth.accounts"})
    assert r.status_code == 400 and "auth.grants" not in c.nest.settings._read()
    assert c.nest.settings.source("shop.word") == "default" and not acts(c.db)


# --- keys --------------------------------------------------------------------------------------------


def key_for(c, user_id):
    from nest_keys import service

    return service.new_key(c.db, user_id)


def by_key(c, code):
    c.cookies.clear()
    assert send(c, "/intrare/cheie", cod=code).status_code == 303


def new_key(c):
    return c.post("/intrare/cheie/noua.json", headers={"X-CSRF-Token": c.cookies["nest_csrf"]})


def passkey(c, user_id):
    from nest_keys.models import Passkey

    with c.db.session() as s, s.begin():
        s.add(Passkey(id=f"pk{user_id}", user_id=user_id, public_key=b"x"))


def test_an_account_with_a_role_gets_no_key(make):
    c = make()
    for name, may in (("ana", True), ("tester", True), ("mod", False), ("root", False)):
        sign_in(c, name)
        page = c.get("/intrare/cont").text
        assert ("data-key-new" in page) is may, name
        assert new_key(c).status_code == (200 if may else 403), name
    grant(c.db, c.ids["ana"], "moderator", "world:one")  # a role in a part only is one too
    sign_in(c, "ana")
    assert new_key(c).status_code == 403


def test_the_panel_makes_a_key_only_for_an_account_without_a_role_and_records_it(make):
    from nest_keys import service

    c = make()
    plain, staff = create_keyless(c.db, "Ion").id, create_keyless(c.db, "Vasile").id
    old = key_for(c, staff)
    update_account(c.db, staff, roles=["moderator"], active=True, by=c.ids["root"])
    sign_in(c, "root")
    page = c.get("/admin/keys/").text
    assert f"/admin/keys/{plain}/new-key" in page and f"/admin/keys/{staff}/new-key" not in page
    given = send(c, f"/admin/keys/{plain}/new-key")
    code = re.search(r"/intrare/cheie#([a-z0-9-]+)", given.text).group(1)
    refused = send(c, f"/admin/keys/{staff}/new-key")
    assert refused.status_code == 403 and "/intrare/cheie#" not in refused.text
    assert service.by_key(c.db, old) is not None  # and its own still works
    invited = send(c, "/admin/keys/invite", role="tester", days="3", uses="2")
    link = re.search(r"/intrare/invitatie#([a-z0-9-]+)", invited.text).group(1)
    made, key = acts(c.db)
    assert (key.action, key.target, key.user_id) == ("keys.new_key", f"account:{plain}", c.ids["root"])
    assert made.action == "keys.invite" and "role: tester" in made.after and "uses: 2" in made.after
    said = " ".join(f"{r.target} {r.before} {r.after} {r.reason}" for r in (made, key))
    assert code not in said and link not in said


def test_an_invitation_made_by_another_module_is_recorded(make):
    c = make()
    made = c.nest.lookup("keys.invite_make", {"role": "tester", "uses": 5, "by": "the keeper", "why": "for a school"})
    (kept,) = c.nest.lookup("keys.invites", None)
    c.nest.lookup("keys.invite_extend", {"id": kept["id"], "days": 2})
    assert c.nest.lookup("keys.invite_delete", {"id": kept["id"]})
    rows = entries(c.db)
    assert [r.action for r in rows] == ["keys.invite_end", "keys.invite_more", "keys.invite"]
    assert [r.who for r in rows] == ["another module", "another module", "the keeper"] and rows[2].reason == "for a school"
    assert len({r.target for r in rows}) == 1 and made["code"] not in " ".join(r.target + r.after for r in rows)


def test_a_key_does_not_open_the_panel_where_there_is_another_way_in(make):
    c = make()
    by_key(c, key_for(c, c.ids["mod"]))
    assert c.get("/intrare/cont").status_code == 200  # the site: signed in
    for path in ("/admin/", "/admin/shop/", "/admin/forum/", "/admin/settings"):
        r = c.get(path)
        assert r.status_code == 303 and r.headers["location"].startswith("/cont/login?next=/admin"), path
    assert send(c, "/admin/settings/shop").status_code == 401
    page = c.get("/cont/login?next=/admin/").text  # told why, and how
    assert "account&#39;s key" in page and 'href="/intrare/?acces=1"' in page
    assert "data-passkey-enter" in c.get("/intrare/?acces=1").text
    # the key alone does not set itself a better way in
    for path in ("/intrare/acces/inregistrare/optiuni", "/intrare/acces/inregistrare"):
        r = c.post(path, json={}, headers={"X-CSRF-Token": c.cookies["nest_csrf"], "origin": "http://testserver"})
        assert r.status_code == 403, path
    assert "data-passkey-register" not in c.get("/intrare/cont").text
    assert send(c, "/cont/login", email="mod@example.ro", password="wrong", next="/admin/").status_code == 401
    sign_in(c, "mod")  # by the password: open
    assert c.get("/admin/shop/").status_code == 200 and "account&#39;s key" not in c.get("/cont/login").text


def test_an_account_with_only_its_key_keeps_the_panel_and_is_warned(make):
    c = make()
    staff = create_keyless(c.db, "Vasile").id
    code = key_for(c, staff)
    update_account(c.db, staff, roles=["moderator"], active=True, by=c.ids["root"])
    by_key(c, code)
    page = c.get("/admin/")
    assert page.status_code == 200 and "Only its key opens this account" in page.text and 'href="/intrare/cont"' in page.text
    options = c.post("/intrare/acces/inregistrare/optiuni", headers={"X-CSRF-Token": c.cookies["nest_csrf"], "origin": "http://testserver"})
    assert options.status_code == 200  # it may set one
    assert send(c, "/intrare/cheie/oprire").status_code == 403  # and not lose its only way in
    passkey(c, staff)
    assert c.get("/admin/").status_code == 303  # set: the key opens the site alone
    assert c.get("/intrare/cont").status_code == 200
    sign_in(c, "mod")
    assert "Only its key opens this account" not in c.get("/admin/").text


def test_a_handoff_counts_as_a_way_in_only_where_there_are_handoffs(make):
    from nest_auth import other_way_in

    c = make()
    with c.db.session() as s, s.begin():
        s.execute(update(User).where(User.id == c.ids["mod"]).values(password_hash=None, via_handoff=True))
    assert not other_way_in(c.nest, c.db, c.ids["mod"])
    c.nest.settings.set("auth.handoff_key", "k" * 40)
    assert other_way_in(c.nest, c.db, c.ids["mod"])


def test_a_key_someone_else_may_have_is_stopped_by_its_owner(make):
    from nest_keys import service

    c = make()
    code = key_for(c, c.ids["mod"])
    sign_in(c, "mod")
    assert 'action="/intrare/cheie/oprire"' in c.get("/intrare/cont").text
    assert send(c, "/intrare/cheie/oprire").status_code == 303
    assert service.by_key(c.db, code) is None and entries(c.db)[0].action == "keys.stop"
    sign_in(c, "ana")
    assert send(c, "/intrare/cheie/oprire").status_code == 403  # without a role: a new key replaces it


def test_an_engine_is_told_how_the_session_was_opened():
    from nest_auth.sessions import from_vouch, to_vouch

    user = CurrentUser(id=3, email="", name="Ion", roles=frozenset({"moderator"}), via="key")
    assert from_vouch(to_vouch(user))[0].via == "key"


def test_sessions_of_before_that_a_device_holds_count_as_a_key_s(make):
    """Nothing says how they were opened: whoever has another way in signs in once more for the panel."""
    from nest_db import migrate

    c = make()
    db, m = c.db, migrate.for_entry(c.nest.plan.unit("auth").entry)
    sign_in(c, "ana")
    with db.session() as s, s.begin():
        s.add(Session(id="d" * 64, user_id=c.ids["mod"], slide_days=365, expires_at=s.scalar(select(Session.expires_at))))
    migrate.downgrade(db, m, "auth_0007")
    migrate.upgrade(db, m, "head")
    with db.session() as s:
        assert dict(s.execute(select(Session.user_id, Session.via)).all()) == {c.ids["mod"]: "key", c.ids["ana"]: ""}


# --- accounts that go -------------------------------------------------------------------------------


def test_the_clean_up_and_one_s_own_deletion_leave_an_account_with_a_role(make):
    from types import SimpleNamespace

    from nest_auth.models import utcnow
    from nest_keys import jobs

    c = make()
    staff, tester, scoped = (create_keyless(c.db, n).id for n in ("Vasile", "Ion", "Radu"))
    update_account(c.db, staff, roles=["moderator"], active=True, by=c.ids["root"])
    update_account(c.db, tester, roles=["tester"], active=True, by=c.ids["root"])
    grant(c.db, scoped, "moderator", "world:one")
    with c.db.session() as s, s.begin():
        s.execute(update(User).where(User.email.is_(None)).values(created_at=utcnow() - timedelta(days=900)))
    from nest.host import ModuleHost

    host = ModuleHost(c.nest, c.nest.plan.unit("keys"))
    jobs.cleanup(SimpleNamespace(host=host))
    assert account(c.db, staff) and account(c.db, scoped) and account(c.db, tester) is None
    for name, may in (("mod", False), ("tester", True)):
        sign_in(c, name)
        assert ("/intrare/cont/sterge" in c.get("/intrare/cont").text) is may
        assert send(c, "/intrare/cont/sterge", cuvant="DELETE").status_code == (303 if may else 403)
        assert (account(c.db, c.ids[name]) is None) is may


# --- modules the panel does not take back --------------------------------------------------------------


def test_the_panel_does_not_take_back_a_module_that_only_goes_up(make, monkeypatch):
    from nest_admin import changes, modules

    from nest.modules import history

    c = make()
    asked = []
    monkeypatch.setattr(modules, "_run_nest", lambda request, args, who: (asked.append(args), (True, ["✓ done"]))[1])
    monkeypatch.setattr(changes, "start", lambda nest, run, args, who, **kw: asked.append(args) or {"state": "running"})
    sign_in(c, "root")
    page = c.get("/admin/modules/auth").text
    assert "Down to nothing" not in page and "Down to here" not in page
    assert "Down to nothing" in c.get("/admin/modules/keys").text  # another module: as before
    for target in ("auth_0005", "base", "-1", "auth_0008-1", "auth_000", "auth_0008"):
        assert send(c, "/admin/modules/auth/migrate", target=target).status_code == 403, target
    for version in ("0.1.0", "nonsense"):
        assert send(c, "/admin/modules/auth/version", version=version).status_code == 403, version
    assert send(c, "/admin/modules/auth/uninstall", confirm="auth").status_code == 403
    for name in ("nest.module.auth", "nest-auth", "auth=0.1.0"):  # by another name
        assert send(c, f"/admin/modules/{name}/version", version="0.1.0").status_code == 404, name
        assert send(c, f"/admin/modules/{name}/migrate", target="base").status_code == 404, name
    assert asked == [] and history(c.nest.workspace)[0]["outcome"] == "refused"
    # up is open, and so is another module, both ways
    assert send(c, "/admin/modules/auth/version", version="99.0.0").status_code == 200
    assert send(c, "/admin/modules/auth/migrate", target="head").status_code == 200
    assert send(c, "/admin/modules/keys/migrate", target="base").status_code == 200
    assert asked == [["version", "auth=99.0.0"], ["migrate", "auth", "head"], ["migrate", "keys", "base"]]


# --- two at once, and numbers that are none -----------------------------------------------------------


def test_what_another_worker_saved_is_not_put_back(make):
    """Two workers keep the settings each in its memory: a save writes the file as it is now."""
    from nest.manifest import SettingSpec
    from nest.settings import SettingsStore

    c = make()
    path = c.nest.workspace / "data" / "two.conf"

    def worker():
        s = SettingsStore(path, "site", {}, "secret")
        s.declare("shop", {k: SettingSpec(type="str", default="as it was", secret=k == "code") for k in ("word", "other", "code")})
        return s

    one, two = worker(), worker()
    one.set("shop.word", "one's")
    two.set("shop.other", "two's")
    one.set("shop.code", "hush")
    two.reset("shop.word")
    now = worker()
    assert [now.get(f"shop.{k}") for k in ("word", "other", "code")] == ["as it was", "two's", "hush"]


def test_a_setting_is_saved_where_the_folder_takes_no_lock(make, monkeypatch):
    """A workspace on a network share: a folder's lock is refused there, and a save goes on without it."""
    import errno
    import fcntl

    def refused(*_):
        raise OSError(errno.EBADF, "no lock on a folder here")

    c = make()
    monkeypatch.setattr(fcntl, "flock", refused)
    c.nest.settings.set("shop.word", "kept")
    assert c.nest.settings.get("shop.word") == "kept"
    c.nest.settings.reset("shop.word")
    assert c.nest.settings.source("shop.word") == "default"


@pytest.mark.parametrize("number", ["nan", "inf", "-inf"])
def test_a_setting_is_no_number_that_is_not_finite(make, number):
    c = make()
    sign_in(c, "keeper")
    assert send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.price": number}).status_code == 400
    assert c.nest.settings.get("shop.price") == 0.5 and not acts(c.db)


def test_suspending_leaves_the_roles_as_they_are_at_that_moment(make):
    c = make()
    update_account(c.db, c.ids["mod"], roles=None, active=False, by=c.ids["root"])
    assert roles_of(c, "mod") == {"moderator"} and not account(c.db, c.ids["mod"]).active
    with pytest.raises(ValueError, match="last administrator"):
        update_account(c.db, c.ids["root"], roles=None, active=False, by=c.ids["ana"])


def test_a_mute_asks_about_a_role_held_in_a_part_only(make):
    from nest_forum import moderation

    c = make()
    grant(c.db, c.ids["ana"], "keeper", "world:one")
    sign_in(c, "mod")
    assert send(c, f"/forum/u/{c.ids['ana']}/mute", hours="24").status_code == 403
    assert not moderation.mutes(c.db)
    assert send(c, f"/forum/u/{c.ids['tester']}/mute", hours="24").status_code == 303
    assert [m.user_id for m in moderation.mutes(c.db)] == [c.ids["tester"]]
