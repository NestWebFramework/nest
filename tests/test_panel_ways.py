"""The panel's own step (auth's panel_step) where the members keep their account by a key, on a site whose team was there
before it: who sets the first way in, and from where; the administrator's link; a device lost; and the pages outside
the panel, which lead to the step whoever's right is only waiting for it."""

import re
import textwrap
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from nest_auth import entrust, handoff, let_enrol, sessions, step, with_permissions
from nest_auth.models import AuditEntry, PasswordLink, Session, User, utcnow
from nest_auth.sessions import create_keyless, create_user, open_session
from nest_forum import service as forum
from nest_keys import service as keys
from sqlalchemy import select, update
from test_keys import SoftKey

from nest import create_app

PASSWORD, HUB, KEY = "correct horse battery", "http://testserver", "k" * 40
APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - name: auth
    route: /auth
    config: {panel_step: %s, panel_leads: true, panel_first_days: %d, handoff_roles: admin, grants: "moderator: forum.boards"}
  - {name: keys, route: /in, config: {after: /forum/}}
  - {name: htmx, route: /htmx}
  - {name: forum, route: /forum, config: {public_names: account, staff_mark: true}}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def make(tmp_path):
    made = []

    def start(step=True, days=0, name="club"):
        root = tmp_path / name
        root.mkdir(exist_ok=True)
        (root / "module.yml").write_text(textwrap.dedent(APP % (str(step).lower(), days)), encoding="utf-8")
        sessions._known.clear()
        app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"), "NEST_CLUB__AUTH__HANDOFF_KEY": KEY})
        app.db = app.state.nest.bindings.get("nest.db")
        client = TestClient(app)
        client.__enter__()
        made.append(client)
        app.board = forum.ensure_board(app.db, "Chess", slug="chess")
        return app

    yield start
    for c in made:
        c.__exit__(None, None, None)


def on_device(app, token="", **headers):
    c = TestClient(app, headers={"Accept-Language": "en", **headers})
    if token:
        c.cookies.set("nest_session", token, domain="testserver.local")
    c.get("/healthz")
    return c


def member(app, name, *held, via=""):
    user = create_keyless(app.db, name)
    if held:
        entrust(app.state.nest, app.db, user.id, {(r, "") for r in held})
    c = on_device(app, open_session(app.db, user, days=300, via=via))
    c.uid = user.id
    return c


def post(c, path, **data):
    return c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **data}, follow_redirects=False)


def boss(app):
    create_user(app.db, "boss@example.ro", PASSWORD, roles=("admin",), name="Boss")
    c = on_device(app)
    assert post(c, "/auth/login", email="boss@example.ro", password=PASSWORD).status_code == 303
    return c


def link_in(page):
    return re.search(r'value="http://testserver/auth/panel/way#([^"]+)"', page.text).group(1)


def set_passkey(c):
    head = {"Origin": HUB, "X-CSRF-Token": c.cookies["nest_csrf"]}
    got = c.post("/in/acces/inregistrare/optiuni", headers=head)
    if got.status_code != 200:
        return None
    device, got = SoftKey(), got.json()
    r = c.post("/in/acces/inregistrare", headers=head, json={"ticket": got["ticket"], "credential": device.create(got["options"])})
    assert r.json() == {"ok": True}
    return device


def enter(app, device, path="/in/acces", c=None):
    c = c or on_device(app)
    head = {"Origin": HUB, "X-CSRF-Token": c.cookies["nest_csrf"]}
    got = c.post(f"{path}/optiuni", headers=head).json()
    return c, c.post(path, headers=head, json={"ticket": got["ticket"], "credential": device.get(got["options"])})


def is_open(c):
    return c.get("/admin/", follow_redirects=False).status_code == 200


# --- the step turned on over a team already there ---------------------------------------------------------------


def test_the_team_there_before_it_sets_its_way_from_its_own_devices_and_no_later_one(make):
    app = make(step=False)
    mod, plain, late = member(app, "Mara", "moderator"), member(app, "Ana"), member(app, "Dan")
    by_key = on_device(app, open_session(app.db, sessions.account(app.db, mod.uid), days=300, via="key"))
    assert is_open(mod)
    app = make(step=True, days=14)
    mod, plain, late, by_key = (on_device(app, c.cookies["nest_session"]) for c in (mod, plain, late, by_key))
    r = mod.get("/admin/", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/auth/panel?next=/admin/")
    page = mod.get("/auth/panel?next=/admin/").text
    assert "Choose how you will come into the panel" in page and "data-passkey-register" in page
    with app.db.session() as s:
        row = s.scalar(select(AuditEntry).where(AuditEntry.action == "auth.panel_step"))
        assert row.after == "days: 14, accounts: 1" and row.user_id is None
        uid = s.scalar(select(User.id).where(User.name == "Mara"))
        assert {bool(x.enrol_until) for x in s.scalars(select(Session).where(Session.user_id == uid))} == {True}
        assert not any(s.scalars(select(Session.enrol_until).where(Session.user_id != uid)))
    # one who came in with the key after it, and one given a role after it: only by the administrator's link
    fresh = on_device(app, open_session(app.db, sessions.account(app.db, uid), days=300, via="key"))
    assert "no way into the panel on this device" in fresh.get("/auth/panel").text
    assert set_passkey(fresh) is None
    late_id = sessions.session_user(app.db, sessions.token_id(late.cookies["nest_session"])).id
    entrust(app.state.nest, app.db, late_id, {("moderator", "")})
    assert "no way into the panel on this device" in late.get("/auth/panel").text
    # set once: by the first device; the other, let to as well, then opens with it alone
    device = set_passkey(mod)
    assert device and is_open(mod)
    assert set_passkey(by_key) is None and post(by_key, "/auth/panel/password", new=PASSWORD, again=PASSWORD).status_code == 403
    _c, r = enter(app, device, "/in/acces/panou", by_key)
    assert r.json() == {"ok": True} and is_open(by_key)
    # nothing of it for a member
    assert plain.get("/admin/", follow_redirects=False).status_code == plain.get("/auth/panel").status_code == 404


def test_the_first_days_end_and_are_never_given_twice(make):
    make(step=False)
    app = make(step=True, days=14)
    step.begin(app.state.nest, app.db)  # (as the site starts)
    mod = member(app, "Mara", "moderator")
    assert "no way into the panel on this device" in mod.get("/auth/panel").text
    app = make(step=True, days=14)
    mod2 = on_device(app, mod.cookies["nest_session"])
    assert "no way into the panel on this device" in mod2.get("/auth/panel").text
    with app.db.session() as s, s.begin():
        assert len(s.scalars(select(AuditEntry).where(AuditEntry.action == "auth.panel_step")).all()) == 1
        s.execute(update(Session).values(enrol_until=utcnow() - timedelta(minutes=1)))
    assert set_passkey(mod2) is None


def test_a_role_taken_away_takes_the_leave_to_set_a_way_with_it(make):
    app = make()
    mod = member(app, "Mara", "moderator")
    let_enrol(app.db, mod.cookies["nest_session"])
    entrust(app.state.nest, app.db, mod.uid, set())
    entrust(app.state.nest, app.db, mod.uid, {("moderator", "")})
    assert set_passkey(mod) is None


# --- the administrator's link ---------------------------------------------------------------------------------


def test_the_link_lets_its_own_member_set_a_way_once_and_signs_nobody_in(make):
    app = make()
    root, mod, other = boss(app), member(app, "Mara", "moderator", via="key"), member(app, "Ion", "moderator")
    assert "Make a link to set it" in root.get(f"/admin/auth/{mod.uid}").text
    assert "no way into the panel yet" in root.get("/admin/auth/team").text
    assert post(root, f"/admin/auth/{mod.uid}/way").status_code == 400  # why?
    page = post(root, f"/admin/auth/{mod.uid}/way", why="new helper")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    code = link_in(page)
    with app.db.session() as s:
        assert code.partition(".")[2] not in s.get(PasswordLink, code.partition(".")[0]).secret_hash
        assert code not in "".join(str(x.after) + str(x.reason) for x in s.scalars(select(AuditEntry)))
    out = on_device(app)
    assert "First come in with your own account" in out.get("/auth/panel/way").text
    assert '/in/?next=/auth/panel/way"' in out.get("/auth/panel/way").text
    assert post(out, "/auth/panel/way", code=code).status_code == 401  # signs nobody in, nor is it used up
    r = post(other, "/auth/panel/way", code=code)
    assert r.status_code == 400 and "another account" in r.text
    assert set_passkey(other) is None
    # a password link's page takes it for nothing, and it sets no password
    assert post(on_device(app), "/auth/password", code=code, new=PASSWORD, again=PASSWORD).status_code == 400
    r = post(mod, "/auth/panel/way", code=f"http://testserver/auth/panel/way#{code}")
    assert (r.status_code, r.headers["location"]) == (303, "/auth/panel?next=/admin/")
    twice = on_device(app, open_session(app.db, sessions.account(app.db, mod.uid), days=300))
    assert post(twice, "/auth/panel/way", code=code).status_code == 400
    assert set_passkey(twice) is None and set_passkey(mod) and is_open(mod)
    r = post(root, f"/admin/auth/{mod.uid}/way", why="again")
    assert r.status_code == 400 and "a way into the panel already" in r.text


def test_the_link_is_the_administrators_and_only_for_the_team_with_no_email(make):
    app = make()
    root, mod, plain = boss(app), member(app, "Mara", "moderator"), member(app, "Ana")
    let_enrol(app.db, mod.cookies["nest_session"])
    assert set_passkey(mod)
    assert post(mod, f"/admin/auth/{plain.uid}/way", why="x").status_code in (403, 404)
    assert post(root, f"/admin/auth/{plain.uid}/way", why="x").status_code == 404
    me = sessions.session_user(app.db, sessions.token_id(root.cookies["nest_session"])).id
    assert post(root, f"/admin/auth/{me}/way", why="x", lost="1").status_code == 403
    staff = create_user(app.db, "vera@example.ro", PASSWORD, roles=("moderator",), name="Vera")
    assert post(root, f"/admin/auth/{staff.id}/way", why="x").status_code == 400
    page = post(root, f"/admin/auth/{plain.uid}/way", why="x")
    assert page.status_code == 404
    off = make(step=False, name="off")
    assert on_device(off).get("/auth/panel/way").status_code == 404


def test_a_suspended_member_or_one_with_no_role_any_more_uses_no_link(make):
    app = make()
    root, mod = boss(app), member(app, "Mara", "moderator")
    code = link_in(post(root, f"/admin/auth/{mod.uid}/way", why="new"))
    entrust(app.state.nest, app.db, mod.uid, set())
    assert post(mod, "/auth/panel/way", code=code).status_code == 400
    entrust(app.state.nest, app.db, mod.uid, {("moderator", "")})
    assert post(mod, "/auth/panel/way", code=code).status_code == 400  # a role changed ends it


# --- a device lost ----------------------------------------------------------------------------------------------


def test_a_lost_device_opens_nothing_and_its_member_comes_back_by_the_link(make):
    app = make()
    root, mod = boss(app), member(app, "Mara", "moderator")
    let_enrol(app.db, mod.cookies["nest_session"])
    device = set_passkey(mod)
    assert is_open(mod) and "They lost their device" in root.get(f"/admin/auth/{mod.uid}").text
    page = post(root, f"/admin/auth/{mod.uid}/way", why="phone lost", lost="1")
    code = link_in(page)
    assert f"/admin/keys/?q={mod.uid}" in page.text
    assert mod.get("/in/cont", follow_redirects=False).headers["location"] == "/in/"  # signed out
    assert enter(app, device)[1].json()["ok"] is False  # and it comes in no more
    with app.db.session() as s:
        assert [x.action for x in s.scalars(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(2))] == ["auth.way_link", "auth.lost_device"]
        assert s.get(User, mod.uid).roles == "moderator"
    # no key kept: a new one, though the account has a role (it opens nothing of it)
    given = post(root, f"/admin/keys/{mod.uid}/new-key", why="lost all").text
    key = re.search(r'<code style="font-size:1.2rem">([^<]+)</code>', given).group(1)
    back = on_device(app)
    assert '<input type="hidden" name="next" value="/auth/panel/way">' in back.get("/in/?next=/auth/panel/way").text
    r = post(back, "/in/cheie", cod=key, next="/auth/panel/way")
    assert (r.status_code, r.headers["location"]) == (303, "/auth/panel/way")
    assert not is_open(back) and back.get("/forum/reports", follow_redirects=False).status_code == 303
    assert post(back, "/auth/panel/way", code=code).status_code == 303
    assert set_passkey(back) and is_open(back)


def test_a_lost_device_of_one_with_an_email_leaves_the_password(make):
    app = make()
    root = boss(app)
    vera = create_user(app.db, "vera@example.ro", PASSWORD, roles=("moderator",), name="Vera")
    c = on_device(app)
    post(c, "/auth/login", email="vera@example.ro", password=PASSWORD)
    device = set_passkey(c)
    r = post(root, f"/admin/auth/{vera.id}/way", why="phone lost", lost="1")
    assert r.status_code == 303 and not is_open(c)
    assert enter(app, device)[1].json()["ok"] is False
    assert post(on_device(app), "/auth/login", email="vera@example.ro", password=PASSWORD).status_code == 303


# --- coming in ----------------------------------------------------------------------------------------------------


def test_a_sign_in_goes_on_to_the_panel_only(make):
    app = make()
    c = on_device(app)
    code = keys.new_key(app.db, member(app, "Ana").uid)
    for bad in ("https://evil.example/", "//evil.example", "/forum/chess/", "/adminx", "/auth/panel/../logout"):
        assert 'name="next"' not in c.get(f"/in/?next={bad}").text and "data-next" not in c.get(f"/in/?next={bad}").text, bad
        assert post(on_device(app), "/in/cheie", cod=code, next=bad).headers["location"] == "/forum/", bad
    assert "Come in as a member" in c.get("/auth/login?next=/admin/").text
    assert "Come in as a member" not in c.get("/auth/login?next=/forum/").text
    off = make(step=False, name="off")
    c = on_device(off)
    assert "Come in as a member" not in c.get("/auth/login?next=/admin/").text
    assert 'name="next"' not in c.get("/in/?next=/admin/").text


def test_a_passkey_sign_in_is_the_step_and_a_key_is_not(make):
    app = make()
    mod = member(app, "Mara", "moderator")
    let_enrol(app.db, mod.cookies["nest_session"])
    device = set_passkey(mod)
    c, r = enter(app, device)
    assert r.json()["ok"] and is_open(c)
    by_key = on_device(app)
    assert post(by_key, "/in/cheie", cod=keys.new_key(app.db, mod.uid)).headers["location"] == "/forum/"
    assert not is_open(by_key)
    assert "Open with the fingerprint, face or PIN" in by_key.get("/auth/panel").text
    account = by_key.get("/in/cont").text
    assert "rests on this device" in account and "data-passkey-register" not in account and "data-key-new" in account
    assert "rests on this device" not in c.get("/in/cont").text


def test_a_hand_off_is_the_step_and_its_old_session_is_told_where_to_come_from(make):
    app = make()
    c = on_device(app)
    t = handoff.make(KEY, "owner@example.ro", name="Owner", roles=["admin"])
    assert c.get(f"/auth/handoff?t={t}&next=/admin/", follow_redirects=False).status_code == 303
    assert is_open(c)
    with app.db.session() as s, s.begin():
        s.execute(update(Session).values(opened_at=None))
    sessions._known.clear()
    page = c.get("/auth/panel").text
    assert "comes in from the keeper" in page and "Ask whoever gave you the role" not in page


# --- the pages outside the panel ------------------------------------------------------------------------------------


def test_a_right_that_rests_leads_to_the_step_and_a_member_sees_no_change(make):
    app = make()
    mod, plain = member(app, "Mara", "moderator"), member(app, "Ana")
    topic, _post = forum.start_topic(app.db, app.board, plain.uid, "Rules", "text")
    for page in ("/forum/", "/forum/chess/", f"/forum/t/{topic.id}/{topic.slug}"):
        assert f"/auth/panel?next={page}" in mod.get(page).text and "rests on this device" in mod.get(page).text, page
        assert "/auth/panel" not in plain.get(page).text
    hide = f"/forum/t/{topic.id}/moderate"
    back = {"Referer": f"{HUB}/forum/t/{topic.id}/{topic.slug}"}
    r = mod.post(hide, data={"csrf_token": mod.cookies["nest_csrf"], "action": "hide"}, headers=back, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/auth/panel?next=/forum/t/{topic.id}/{topic.slug}&undone=1"
    assert "no way into the panel" in mod.get(r.headers["location"]).text
    far = mod.post(hide, data={"csrf_token": mod.cookies["nest_csrf"], "action": "hide"}, headers={"Referer": "https://evil.example/x"}, follow_redirects=False)
    assert far.headers["location"] == "/auth/panel?next=/&undone=1"
    r = mod.post(hide, data={"csrf_token": mod.cookies["nest_csrf"], "action": "hide"}, headers={"HX-Request": "true"}, follow_redirects=False)
    assert r.status_code == 401 and r.headers["HX-Redirect"].startswith("/auth/panel?next=")
    r = mod.post(hide, data={"csrf_token": mod.cookies["nest_csrf"], "action": "hide"}, headers={"Accept": "application/json"}, follow_redirects=False)
    assert r.status_code == 403 and "location" not in r.headers
    assert post(plain, hide, action="hide").status_code == 403
    assert post(plain, "/forum/chess/boards", title="Mine").status_code == 403
    assert post(mod, "/forum/chess/boards", title="Mine").status_code == 303
    assert forum.board(app.db, "chess-mine") is None and not forum.topic(app.db, topic.id).hidden
    let_enrol(app.db, mod.cookies["nest_session"])
    assert "was not done" in mod.get(r"/auth/panel?next=/forum/&undone=1").text
    set_passkey(mod)
    assert post(mod, hide, action="hide").status_code == 303 and forum.topic(app.db, topic.id).hidden
    assert "rests on this device" not in mod.get("/forum/chess/").text
    # what a moderator hid: not there for a member, behind the step for one whose role rests
    asleep = on_device(app, open_session(app.db, sessions.account(app.db, mod.uid), days=300))
    hidden = f"/forum/t/{topic.id}/{topic.slug}"
    assert plain.get(hidden).status_code == 404
    assert asleep.get(hidden, follow_redirects=False).headers["location"] == f"/auth/panel?next={hidden}"


def test_the_marks_name_is_not_put_off_by_the_step(make):
    """One whose posts bear the staff mark still posts under a name of the account's own, asleep too."""
    from types import SimpleNamespace

    from nest_forum import web as forum_web

    app = make()
    mod = member(app, "Mara", "moderator")
    user = step.settle(app.state.nest, with_permissions(app, sessions.session_user(app.db, sessions.token_id(mod.cookies["nest_session"]))))
    assert user.asleep and not user.can("forum.moderate") and user.sleeps("forum.moderate") and not user.sleeps("auth.accounts")
    assert forum_web._marked(SimpleNamespace(app=app), user)


def test_with_the_step_off_all_is_as_it_was(make):
    app = make(step=False)
    root, mod = boss(app), member(app, "Mara", "moderator")
    assert "The way into the panel" not in root.get(f"/admin/auth/{mod.uid}").text
    assert post(root, f"/admin/auth/{mod.uid}/way", why="x").status_code == 404
    assert post(root, f"/admin/keys/{mod.uid}/new-key", why="x").status_code == 403
    assert "/auth/panel" not in mod.get("/forum/").text
    with app.db.session() as s:
        assert s.scalar(select(AuditEntry).where(AuditEntry.action == "auth.panel_step")) is None


# --- what was set before the role ----------------------------------------------------------------------------------


def give(root, uid, role="moderator", **more):
    return post(root, f"/admin/auth/{uid}", **({"role": role} if role else {}), active="1", why="helps", **more)


def test_who_had_the_key_before_the_role_opens_nothing_with_a_passkey_of_theirs(make):
    app = make()
    root, mara = boss(app), member(app, "Mara")
    thief = on_device(app)
    assert post(thief, "/in/cheie", cod=keys.new_key(app.db, mara.uid)).status_code == 303
    planted = set_passkey(thief)
    late = thief.post("/in/acces/inregistrare/optiuni", headers={"Origin": HUB, "X-CSRF-Token": thief.cookies["nest_csrf"]}).json()
    inside, r = enter(app, planted)
    assert r.json()["ok"]
    assert give(root, mara.uid).status_code == 303
    # neither the session open by it, nor a new one, nor the step itself, nor one begun before and ended after
    assert not is_open(inside) and not is_open(enter(app, planted)[0])
    assert enter(app, planted, "/in/acces/panou", inside)[1].json() == {"ok": False, "why": "unknown"}
    head = {"Origin": HUB, "X-CSRF-Token": thief.cookies["nest_csrf"]}
    assert thief.post("/in/acces/inregistrare", headers=head, json={"ticket": late["ticket"], "credential": SoftKey().create(late["options"])}).status_code == 403
    assert "no way into the panel on this device" in inside.get("/auth/panel").text
    # the helper sets theirs by the link, on a device that had one of before too; then the owner takes the other off
    card = root.get(f"/admin/auth/{mara.uid}").text
    assert "None yet" in card and "From before the role" in card
    code = link_in(post(root, f"/admin/auth/{mara.uid}/way", why="first"))
    assert post(mara, "/auth/panel/way", code=code).status_code == 303
    mine = set_passkey(mara)
    assert is_open(mara) and is_open(enter(app, mine)[0]) and not is_open(enter(app, planted)[0])
    assert post(root, f"/admin/auth/{mara.uid}/passkey", id=planted.b64(planted.cred_id)).status_code == 400  # why?
    assert post(mara, f"/admin/auth/{mara.uid}/passkey", id=planted.b64(planted.cred_id), why="x").status_code == 404
    assert post(root, f"/admin/auth/{mara.uid}/passkey", id="another", why="x").status_code == 404
    assert post(root, f"/admin/auth/{mara.uid}/passkey", id=planted.b64(planted.cred_id), why="not theirs").status_code == 303
    assert enter(app, planted)[1].json()["ok"] is False and enter(app, mine)[1].json()["ok"]
    assert not is_open(mara)  # (shut everywhere: which session it had opened is not known)
    with app.db.session() as s:
        row = s.scalar(select(AuditEntry).where(AuditEntry.action == "auth.passkey_end"))
        assert (row.target, row.reason) == (f"account:{mara.uid}", "not theirs")


def test_so_it_is_by_every_road_a_role_comes(make):
    from nest_auth.permissions import grant
    from nest_auth.sessions import update_account

    app = make()
    root, nest = boss(app), app.state.nest
    roads = {
        "in a part": lambda uid: grant(app.db, uid, "moderator", "club:chess"),
        "by the lookups' own": lambda uid: entrust(nest, app.db, uid, {("moderator", "")}),
        "beside one that gives nothing": lambda uid: (update_account(app.db, uid, roles=["tester"], active=True, by=0),
                                                      give(root, uid, "tester", roles="moderator")),
        "a role that gives something from now on": lambda uid: (
            update_account(app.db, uid, roles=["friend"], active=True, by=0),
            post(root, "/admin/auth/matrix", shown="friend|forum.moderate", cell="friend|forum.moderate", why="they help")),
    }
    for name, road in roads.items():
        c = member(app, name)
        device = set_passkey(c)
        inside = enter(app, device)[0]
        road(c.uid)
        assert nest.lookup("auth.entrusted", c.uid), name
        assert not is_open(inside) and not is_open(enter(app, device)[0]), name
        assert step.ways(nest, app.db, c.uid) == {"passkey": False, "password": False}, name


def test_a_role_more_keeps_the_ways_and_one_changed_or_given_back_asks_the_step(make):
    app = make()
    root, mod = boss(app), member(app, "Mara", "moderator")
    let_enrol(app.db, mod.cookies["nest_session"])
    device = set_passkey(mod)
    assert is_open(mod)
    assert post(root, f"/admin/auth/{mod.uid}", role=["moderator", "editor"], active="1", why="more").status_code == 303
    assert not is_open(mod) and enter(app, device, "/in/acces/panou", mod)[1].json() == {"ok": True} and is_open(mod)
    # taken away and given back: as one new to it
    give(root, mod.uid, "")
    give(root, mod.uid)
    assert not is_open(mod) and not is_open(enter(app, device)[0])


# --- one's own passkeys ----------------------------------------------------------------------------------------------


def test_one_takes_off_a_passkey_of_their_own_only_with_the_panel_open(make):
    app = make()
    c = boss(app)
    uid = sessions.session_user(app.db, sessions.token_id(c.cookies["nest_session"])).id
    phone = set_passkey(c)
    lost, r = enter(app, phone)
    assert r.json()["ok"] and is_open(lost)
    asleep, token = on_device(app, open_session(app.db, sessions.account(app.db, uid), days=9)), phone.b64(phone.cred_id)
    assert post(asleep, "/auth/panel/passkey", id=token).status_code == 403 and "Take this device off" not in asleep.get("/auth/panel").text
    assert c.post("/auth/panel/passkey", data={"id": token}, follow_redirects=False).status_code == 403  # no form token
    page = c.get("/auth/panel").text
    assert "Take this device off" in page and token in page and "/in/cont" in page
    assert post(c, "/auth/panel/passkey", id="another").status_code == 404
    assert post(c, "/auth/panel/passkey", id=token).status_code == 303
    assert is_open(c) and not is_open(lost) and enter(app, phone)[1].json()["ok"] is False
    with app.db.session() as s:
        assert s.scalar(select(AuditEntry.user_id).where(AuditEntry.action == "auth.passkey_end")) == uid


def test_the_only_way_in_of_one_with_no_email_is_not_taken_off(make):
    app = make()
    mod = member(app, "Mara", "moderator")
    let_enrol(app.db, mod.cookies["nest_session"])
    device = set_passkey(mod)
    r = post(mod, "/auth/panel/passkey", id=device.b64(device.cred_id))
    assert r.status_code == 400 and "only way into the panel" in r.text and enter(app, device)[1].json()["ok"]
    # on another device: the way through is told, and it works
    other = on_device(app, open_session(app.db, sessions.account(app.db, mod.uid), days=9))
    assert "choose a password for the panel too" in other.get("/auth/panel").text
    assert "Your own ways into the panel" in mod.get("/admin/").text and "Your own ways into the panel" in mod.get("/in/cont").text
    assert "Your own ways into the panel" not in other.get("/in/cont").text
    assert post(mod, "/auth/panel/password", new=PASSWORD, again=PASSWORD).status_code == 303
    assert "choose a password for the panel too" not in other.get("/auth/panel").text
    assert post(other, "/auth/panel", password=PASSWORD).status_code == 303 and is_open(other)
    assert post(mod, "/auth/panel/passkey", id=device.b64(device.cred_id)).status_code == 303


def test_a_password_set_from_the_server_ends_the_passkeys(make, tmp_path, monkeypatch, capsys):
    import io
    from argparse import Namespace

    from nest_auth import cli

    app = make()
    device = set_passkey(boss(app))
    monkeypatch.setenv("NEST_APP_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr("sys.stdin", io.StringIO("another horse battery\n"))
    assert cli._set_password(Namespace(app=str(tmp_path / "club"), email="boss@example.ro", password_stdin=True)) == 0
    assert "and its passkeys" in capsys.readouterr().out
    assert enter(app, device)[1].json()["ok"] is False


# --- the hours over, in the panel -------------------------------------------------------------------------------------


def later(app):
    with app.db.session() as s, s.begin():
        s.execute(update(Session).values(opened_at=utcnow() - timedelta(hours=13)))
    sessions._known.clear()


def test_a_form_of_the_panel_after_the_hours_is_said_not_done_and_its_words_are_kept(make):
    app = make()
    root, ana = boss(app), member(app, "Ana")
    later(app)
    at = {"Referer": f"{HUB}/admin/auth/{ana.uid}?q=1"}
    sent = {"csrf_token": root.cookies["nest_csrf"], "role": "moderator", "active": "1"}
    r = root.post(f"/admin/auth/{ana.uid}", data={**sent, "why": "x"}, headers=at, follow_redirects=False)
    step_at = f"/auth/panel?next=/admin/auth/{ana.uid}%3Fq%3D1&undone=1"
    assert (r.status_code, r.headers["location"]) == (303, step_at)
    assert "was not done" in root.get(step_at).text
    why = "She answers <b>questions</b> on the forum"
    r = root.post(f"/admin/auth/{ana.uid}", data={**sent, "why": why, "password": "my secret words"}, headers=at, follow_redirects=False)
    assert r.status_code == 401 and r.headers["cache-control"] == "no-store" and "Not saved" in r.text
    assert "She answers &lt;b&gt;questions" in r.text and "<b>questions" not in r.text and "my secret words" not in r.text
    assert step_at.replace("&", "&amp;") in r.text and "admin-nav" not in r.text
    assert not sessions.account(app.db, ana.uid).roles
    # a forged one learns nothing; a script and htmx as before, htmx back to the page it stood on
    assert root.post(f"/admin/auth/{ana.uid}", data={"why": why}, headers=at, follow_redirects=False).status_code == 403
    r = root.post(f"/admin/auth/{ana.uid}", data=sent, headers={"Accept": "application/json"}, follow_redirects=False)
    assert (r.status_code, r.text) == (401, step.SHUT)
    r = root.post(f"/admin/auth/{ana.uid}", data=sent, headers={"HX-Request": "true", "HX-Current-URL": at["Referer"]}, follow_redirects=False)
    assert (r.status_code, r.headers["hx-redirect"]) == (401, step_at)
    # nobody else has such a page
    assert post(ana, f"/admin/auth/{ana.uid}", why=why).status_code == post(ana, "/auth/panel/undone", why=why).status_code == 404


def test_the_step_is_asked_in_the_language_the_panel_is_read_in(make, monkeypatch):
    monkeypatch.setitem(globals(), "APP", APP.replace("languages: [en, ro]", "languages: [ro, en], default_language: ro, language_urls: prefix"))
    app = make()
    root = boss(app)
    later(app)
    r = root.get("/admin/auth/", follow_redirects=False)
    assert r.headers["location"] == "/en/auth/panel?next=/admin/auth/"
    assert "Being signed in on the site is not enough" in root.get(r.headers["location"]).text
    root.cookies.set("nest_admin_locale", "ro", domain="testserver.local")
    assert root.get("/admin/auth/", follow_redirects=False).headers["location"] == "/auth/panel?next=/admin/auth/"


# --- wrong passwords ---------------------------------------------------------------------------------------------------


def test_wrong_passwords_on_one_device_do_not_shut_the_helper_out_on_another(make, monkeypatch):
    monkeypatch.setattr("nest_auth.web.FAIL_DELAY", 0)
    app = make()
    mod = member(app, "Mara", "moderator")
    let_enrol(app.db, mod.cookies["nest_session"])
    assert post(mod, "/auth/panel/password", new=PASSWORD, again=PASSWORD).status_code == 303

    def another():
        return on_device(app, open_session(app.db, sessions.account(app.db, mod.uid), days=9, via="key"))

    thief, own = another(), another()
    assert [post(thief, "/auth/panel", password="wrong").status_code for _ in range(4)] == [400, 400, 400, 429]
    assert "not you who tried" not in post(thief, "/auth/panel", password=PASSWORD).text
    assert post(own, "/auth/panel", password=PASSWORD).status_code == 303 and is_open(own)
    # from many devices and addresses, the account itself is paused in the end, and says what to do
    count = app.state.nest.module_state["auth"]["panel_throttle"]
    for _ in range(count.limit):
        count.fail(f"account|panel|{mod.uid}")
    r = post(another(), "/auth/panel", password=PASSWORD)
    assert r.status_code == 429 and "not you who tried" in r.text and 'href="/in/cont"' in r.text
