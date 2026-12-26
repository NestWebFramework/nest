"""The panel's own step (auth's panel_step) and how far a helper's word goes (judge_by_rank, stop_most_days):
a sign-in that is not a password or a passkey opens nothing of what a role gives, on any road, until the step is
taken on that device; a role changed ends it at once; nobody judges above their role, nor longer than it may."""

import textwrap
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from nest_auth import AccountError, entrust, held_by, let_enrol, sessions
from nest_auth.models import AuditEntry, Session, User, utcnow
from nest_auth.sessions import create_keyless, open_session
from nest_chat import service as chat
from nest_chat.models import ChatMessage, ChatMuteIn
from nest_forum import moderation
from nest_forum import service as forum
from nest_forum.models import Post
from sqlalchemy import select, update
from test_keys import SoftKey

from nest import create_app

PASSWORD = "correct horse battery"
CHESS, HUB = "club:chess", "http://testserver"
APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - name: auth
    route: /auth
    config:
      panel_step: true
      judge_by_rank: true
      stop_most_days: 7
      implies: "warden: moderator"
      grants: "warden: auth.stop_longer forum.status"
      revokes: "moderator: forum.status"
  - {name: keys, route: /keys, config: {panel_only: true}}
  - {name: htmx, route: /htmx}
  - {name: chat, route: /chat}
  - {name: hub, route: /rooms}
  - {name: forum, route: /forum, config: {public_names: account, staff_mark: true}}
bind:
  nest.db: {providers: [db-sqlite]}
hub:
  spaces:
    - title: All
      rooms: [{slug: lounge, title: Lounge}, {slug: chess, title: Chess room}, {slug: back, title: Back room}]
"""


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    nest = app.state.nest

    def said(ask):
        user, place = ask["user"], ask["place"]
        scope = CHESS if "chess" in place else ""
        judge = user is not None and user.can_in(scope, "chat.moderate")
        return {"read": user is not None and (judge or not place.endswith("back")), "write": True, "judge": judge, "scope": scope}

    nest._lookups["place.access"] = [("club", said)]
    app.db = nest.bindings.get("nest.db")
    chat._sent.clear()
    sessions._known.clear()
    with TestClient(app):
        app.board = forum.ensure_board(app.db, "Chess", slug="chess")
        yield app


def member(app, name, *held):
    """One signed in as a game's account is: no email, no password, a sign-in that opens nothing."""
    user = create_keyless(app.db, name)
    if held:
        entrust(app.state.nest, app.db, user.id, set(held))
    c = TestClient(app, headers={"Accept-Language": "en"})
    c.cookies.set("nest_session", open_session(app.db, user, days=14), domain="testserver.local")
    c.get("/healthz")
    c.uid = user.id
    return c


def post(c, path, **data):
    return c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **data}, follow_redirects=False)


def opened(app, c):
    """As after the step (a password for the panel, chosen by the session let to)."""
    let_enrol(app.db, c.cookies["nest_session"])
    r = post(c, "/auth/panel/password", new=PASSWORD, again=PASSWORD)
    assert r.status_code == 303, r.text
    return c


def said_in(app, c, room="chess", text="hello"):
    r = post(c, f"/rooms/{room}", body=text)
    assert r.status_code == 303, r.text
    return chat.history(app.db, f"hub.{room}")[-1]["id"]


def reported(app, by, number):
    assert chat.report(app.db, number, by.uid, "rude")


# --- the step ----------------------------------------------------------------------------------------------


def test_what_is_not_a_helpers_is_not_found_in_the_panel(app):
    mod = opened(app, member(app, "Mara", ("moderator", CHESS)))
    assert mod.get("/admin/").status_code == 200
    for path in ("/admin/settings", "/admin/settings/auth", "/admin/modules", "/admin/themes", "/admin/languages", "/admin/auth/",
                 "/admin/auth/matrix", "/admin/auth/audit", "/admin/chat/", "/admin/forum/"):  # fmt: skip
        assert mod.get(path, follow_redirects=False).status_code == 404, path
    assert post(mod, "/admin/settings/auth").status_code == post(mod, "/admin/auth/new").status_code == 404


def test_a_role_gives_nothing_on_any_road_until_the_step(app):
    plain, mod = member(app, "Ana"), member(app, "Mara", ("moderator", CHESS))
    m = said_in(app, plain)
    reported(app, mod, m)
    assert plain.get("/admin/", follow_redirects=False).status_code == 404  # no panel, for one with no role
    html = {"accept": "text/html"}  # the site's own words for a page that is not there, not the panel's
    assert "/admin/" not in plain.get("/admin/", headers=html).text and "admin-nav" not in plain.get("/admin/chat/", headers=html).text
    assert plain.get("/auth/panel").status_code == 404
    r = mod.get("/admin/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/auth/panel?next=")
    assert mod.get("/admin/", headers={"accept": "application/json"}, follow_redirects=False).status_code == 401
    r = post(mod, "/admin/chat/1", do="hide")
    assert (r.status_code, r.headers["location"]) == (303, "/auth/panel?next=/admin/&undone=1")
    assert mod.get("/rooms/reports").status_code == 404
    assert post(mod, "/rooms/reports", hide=m, why="x").status_code == 404
    assert mod.get("/rooms/back").status_code == 404  # nor the team's own room
    assert mod.get("/forum/reports", follow_redirects=False).status_code == 403  # (nor led to the step: panel_leads is off)
    assert "/auth/panel" not in mod.get("/forum/").text
    assert mod.post(f"/chat/mute/{m}", json={"hours": 24}, headers={"X-CSRF-Token": mod.cookies["nest_csrf"]}).status_code == 403
    opened(app, mod)
    assert mod.get("/rooms/reports").status_code == 200
    assert mod.get("/rooms/back").status_code == 404
    assert post(mod, "/rooms/reports", hide=m, why="x").status_code == 303


def test_a_password_sign_in_is_the_step_already(app):
    sessions.create_user(app.db, "boss@example.ro", PASSWORD, roles=("admin",), name="Boss")
    c = TestClient(app)
    c.get("/healthz")
    post(c, "/auth/login", email="boss@example.ro", password=PASSWORD)
    assert c.get("/admin/", follow_redirects=False).status_code == 200
    with app.db.session() as s, s.begin():  # and after so many hours, asked again
        s.execute(update(Session).values(opened_at=utcnow() - timedelta(hours=13)))
    assert c.get("/admin/", follow_redirects=False).status_code == 303
    assert "Your account" in c.get("/auth/panel").text
    assert post(c, "/auth/panel", password="not it at all").status_code == 400
    old = c.cookies["nest_session"]
    assert post(c, "/auth/panel", password=PASSWORD).headers["location"] == "/admin/"
    assert c.cookies["nest_session"] != old
    assert c.get("/admin/", follow_redirects=False).status_code == 200
    again = TestClient(app)
    again.cookies.set("nest_session", old)
    assert again.get("/admin/", follow_redirects=False).headers["location"].startswith("/auth/login")  # the old one is nothing now


def test_the_first_way_is_set_only_by_the_session_let_to(app):
    mod = member(app, "Mara", ("moderator", CHESS))
    assert post(mod, "/auth/panel/password", new=PASSWORD, again=PASSWORD).status_code == 403
    assert "no way into the panel" in mod.get("/auth/panel").text
    opened(app, mod)
    # another device signed in with the same game account: neither a password of its own nor a passkey
    other = TestClient(app)
    other.cookies.set("nest_session", open_session(app.db, SimpleNamespace(id=mod.uid), days=14))
    other.get("/healthz")
    let_enrol(app.db, other.cookies["nest_session"])  # (even let to: the account has a way)
    assert post(other, "/auth/panel/password", new="another long one", again="another long one").status_code == 403
    head = {"Origin": HUB, "X-CSRF-Token": other.cookies["nest_csrf"]}
    assert other.post("/keys/acces/inregistrare/optiuni", headers=head).status_code == 403
    for _ in range(3):
        assert post(other, "/auth/panel", password="wrong one here").status_code == 400
    assert post(other, "/auth/panel", password=PASSWORD).status_code == 429  # a guesser is stopped
    with app.db.session() as s:
        assert not s.scalar(select(User.email).where(User.id == mod.uid))
    assert post(TestClient(app, cookies={"nest_csrf": other.cookies["nest_csrf"]}), "/auth/login", email="", password=PASSWORD).status_code == 401


def test_a_passkey_opens_it_and_only_one_s_own(app):
    mod, other = member(app, "Mara", ("moderator", CHESS)), member(app, "Ion", ("moderator", CHESS))
    let_enrol(app.db, mod.cookies["nest_session"])
    head = {"Origin": HUB, "X-CSRF-Token": mod.cookies["nest_csrf"]}
    assert "data-passkey-register" in mod.get("/auth/panel").text
    device = SoftKey()
    got = mod.post("/keys/acces/inregistrare/optiuni", headers=head).json()
    r = mod.post("/keys/acces/inregistrare", headers=head, json={"ticket": got["ticket"], "credential": device.create(got["options"])})
    assert r.json() == {"ok": True}
    assert mod.get("/rooms/reports").status_code == 200  # setting it was the step
    with app.db.session() as s, s.begin():
        s.execute(update(Session).values(opened_at=None))
    assert mod.get("/rooms/reports").status_code == 404
    assert 'data-passkey-enter="/acces/panou"' in mod.get("/auth/panel").text
    theirs = {"Origin": HUB, "X-CSRF-Token": other.cookies["nest_csrf"]}
    got = other.post("/keys/acces/panou/optiuni", headers=theirs).json()
    bad = other.post("/keys/acces/panou", headers=theirs, json={"ticket": got["ticket"], "credential": device.get(got["options"])})
    assert bad.status_code == 400 and other.get("/rooms/reports").status_code == 404
    got = mod.post("/keys/acces/panou/optiuni", headers=head).json()
    ok = mod.post("/keys/acces/panou", headers=head, json={"ticket": got["ticket"], "credential": device.get(got["options"])})
    assert ok.json() == {"ok": True} and mod.get("/rooms/reports").status_code == 200


def test_passkeys_for_the_panel_alone_open_nothing_else(app):
    plain = member(app, "Ana")
    head = {"Origin": HUB, "X-CSRF-Token": plain.cookies["nest_csrf"]}
    for path in ("/keys/", "/keys/cont", "/keys/cheie", "/keys/invitatie", "/keys/acces"):
        assert plain.get(path, follow_redirects=False).status_code == 404, path
    for path in ("/keys/acces/optiuni", "/keys/acces", "/keys/cheie/noua.json", "/keys/acces/inregistrare/optiuni",
                 "/keys/acces/panou/optiuni", "/keys/acces/panou"):
        assert plain.post(path, headers=head, json={}).status_code == 404, path
    from nest_keys.jobs import cleanup  # noqa: PLC0415

    with app.db.session() as s, s.begin():
        s.execute(update(User).values(created_at=utcnow() - timedelta(days=900)))
    assert "none removed" in cleanup(SimpleNamespace(host=SimpleNamespace(settings={"panel_only": True})))


def test_a_role_changed_shuts_the_panel_at_once_and_taken_away_ends_its_ways(app):
    mod = opened(app, member(app, "Mara", ("moderator", CHESS)))
    nest = app.state.nest
    assert entrust(nest, app.db, mod.uid, {("moderator", CHESS), ("moderator", "")}) == {("moderator", CHESS)}
    assert mod.get("/rooms/reports").status_code == 404
    assert post(mod, "/auth/panel", password=PASSWORD).status_code == 303  # its way stays
    assert mod.get("/rooms/reports").status_code == 200
    # taken away by another process: what this one remembers does not matter
    remembered = dict(sessions._known), dict(nest.module_state["auth"]["matrix"]._scoped)
    entrust(nest, app.db, mod.uid, set())
    sessions._known.update(remembered[0])
    nest.module_state["auth"]["matrix"]._scoped.update(remembered[1])
    assert mod.get("/rooms/reports").status_code == 404
    assert mod.get("/admin/", follow_redirects=False).status_code == 404
    assert mod.get("/rooms/lounge").status_code == 200  # a member still
    assert held_by(app.db, mod.uid) == set()
    with app.db.session() as s:
        assert s.scalar(select(User.password_hash).where(User.id == mod.uid)) is None
    for held in ({("admin", "")}, {("moderator", "chess")}, {("Not a role", "")}):
        with pytest.raises(AccountError):
            entrust(nest, app.db, mod.uid, held)


def test_an_open_page_of_the_team_s_closes_with_the_session_s_right(app):
    from nest_auth import session_rights, token_id  # noqa: PLC0415

    keeper = opened(app, member(app, "Dan", ("warden", "")))
    assert keeper.get("/rooms/back").status_code == 200
    sid = token_id(keeper.cookies["nest_session"])
    assert session_rights(app, sid).can("chat.moderate")
    entrust(app.state.nest, app.db, keeper.uid, set())
    assert not session_rights(app, sid).can("chat.moderate")
    assert session_rights(app, "gone") is None


# --- how far a helper's word goes ---------------------------------------------------------------------------


def test_nobody_judges_about_themselves_nor_above_their_role(app):
    mod, chief = opened(app, member(app, "Mara", ("moderator", CHESS))), member(app, "Dan", ("warden", ""))
    peer, away = member(app, "Ion", ("moderator", CHESS)), member(app, "Ada", ("warden", "club:cards"))
    plain = member(app, "Ana")
    numbers = {c.uid: said_in(app, c, text=f"line {c.uid}") for c in (mod, chief, peer, away)}
    for who in (mod, chief, away):
        n = numbers[who.uid]
        reported(app, plain, n)
        for act in ({"hide": n}, {"keep": n}):
            r = post(mod, "/rooms/reports", why="so", **act)
            assert r.status_code == 403, (who.uid, act)
        assert chat.message(app.db, "hub.chess", n) is not None
        head = {"X-CSRF-Token": mod.cookies["nest_csrf"]}
        assert post(mod, f"/rooms/chess/m/{n}", do="hide", why="so").status_code in (400, 403)
        assert mod.post(f"/chat/mute/{n}", json={"hours": 24}, headers=head).status_code in (400, 403)
    assert not chat.mutes(app.db, scopes=None)
    reported(app, plain, numbers[peer.uid])
    assert post(mod, "/rooms/reports", hide=numbers[peer.uid], why="so").status_code == 303  # one beside: yes
    with app.db.session() as s:  # and each refusal is in the log, under the part it was in
        rows = s.scalars(select(AuditEntry).where(AuditEntry.user_id == mod.uid, AuditEntry.outcome == "refused")).all()
        assert rows and {r.scope for r in rows} == {CHESS}


def test_the_forum_keeps_to_the_same_rule(app):
    mod, chief = opened(app, member(app, "Mara", ("moderator", CHESS))), member(app, "Dan", ("warden", CHESS))
    r = post(chief, "/forum/chess/new", title="A word", body="for all of you")
    assert r.status_code == 303, r.text
    t = int(r.headers["location"].split("/t/")[1].split("/")[0])
    with app.db.session() as s:
        p = s.scalar(select(Post.id).where(Post.topic_id == t))
    for path, data in ((f"/forum/p/{p}/hide", {"hidden": 1}), (f"/forum/t/{t}/moderate", {"action": "hide"}),
                       (f"/forum/reports/{p}/keep", {}), (f"/forum/u/{chief.uid}/mute", {"post": p, "hours": 24})):
        assert post(mod, path, why="so", **data).status_code == 403, path
    assert not forum.topic(app.db, t).hidden and not moderation.mutes(app.db, None)


def test_what_waits_for_somebody_else_is_not_decided_on_any_road(app):
    """audit.may_not: a report the application passed to a higher step, asked about by every act that judges."""
    mod, ana = opened(app, member(app, "Mara", ("moderator", CHESS))), member(app, "Ana")
    n, free = said_in(app, ana, text="one line"), said_in(app, ana, text="another line")
    r = post(ana, "/forum/chess/new", title="A word", body="for all of you")
    t = int(r.headers["location"].split("/t/")[1].split("/")[0])
    with app.db.session() as s:
        p = s.scalar(select(Post.id).where(Post.topic_id == t))
    for number in (n, free):
        reported(app, member(app, f"Reader {number}"), number)
    asked, up = [], {f"chat.message:{n}", f"forum.post:{p}"}

    def may_not(what):
        _request, user, target, scope = what
        asked.append((user.id, scope))
        return "It waits for somebody above." if target in up else None

    app.state.nest._lookups["audit.may_not"] = [("club", may_not)]
    for path, data in (("/rooms/reports", {"keep": n}), ("/rooms/reports", {"hide": n}), (f"/forum/reports/{p}/keep", {}),
                       (f"/forum/p/{p}/hide", {"hidden": 1}), (f"/forum/p/{p}/edit", {"body": "other words"})):  # fmt: skip
        assert post(mod, path, why="so", **data).status_code == 403, path
    assert set(asked) == {(mod.uid, CHESS)}
    assert {r["message"]["id"] for r in chat.reports(app.db)} == {n, free}
    assert post(mod, "/rooms/reports", keep=free, why="so").status_code == 303


def test_a_moderator_s_acts_on_a_poll_and_a_post_belong_to_their_part(app):
    from nest_forum import community  # noqa: PLC0415

    mod, ana = opened(app, member(app, "Mara", ("moderator", CHESS))), member(app, "Ana")
    t = int(post(ana, "/forum/chess/new", title="A word", body="for all").headers["location"].split("/t/")[1].split("/")[0])
    community.open_poll(app.db, t, "Yes or no?", ["Yes", "No"])
    with app.db.session() as s:
        p = s.scalar(select(Post.id).where(Post.topic_id == t))
    for path, data in ((f"/forum/t/{t}/poll", {"closed": "1"}), (f"/forum/t/{t}/poll/edit", {"question": "Well?"}),
                       (f"/forum/p/{p}/edit", {"body": "other words"})):  # fmt: skip
        assert post(mod, path, why="so", **data).status_code == 303, path
    with app.db.session() as s:
        rows = s.execute(select(AuditEntry.action, AuditEntry.scope).where(AuditEntry.user_id == mod.uid, AuditEntry.action.like("forum.%"))).all()
    assert sorted(map(tuple, rows)) == [("forum.poll_close", CHESS), ("forum.poll_edit", CHESS), ("forum.post_edit", CHESS)]


def test_the_panel_s_password_is_not_guessed_on_the_account_s_page(app):
    """An account with no email has no password there: neither the form, nor a road beside the panel's few tries."""
    mod = opened(app, member(app, "Mara", ("moderator", CHESS)))
    assert "/auth/account/password" not in mod.get("/auth/account").text
    for current in ("wrong", PASSWORD):
        assert post(mod, "/auth/account/password", current=current, new=PASSWORD + "2", again=PASSWORD + "2").status_code == 404
    from nest_auth.sessions import create_user  # noqa: PLC0415

    own = create_user(app.db, "own@example.org", PASSWORD, name="Own")
    c = TestClient(app, headers={"Accept-Language": "en"})
    c.cookies.set("nest_session", open_session(app.db, own, days=14), domain="testserver.local")
    assert "/auth/account/password" in c.get("/auth/account").text
    assert post(c, "/auth/account/password", current=PASSWORD, new=PASSWORD + "2", again=PASSWORD + "2").status_code == 303


def test_a_moderator_stops_for_a_week_at_most_however_it_is_repeated(app):
    mod, chief, plain = (opened(app, member(app, "Mara", ("moderator", CHESS))), opened(app, member(app, "Dan", ("warden", CHESS))),
                         member(app, "Ana"))
    first, second = said_in(app, plain, text="one"), said_in(app, plain, text="two")
    head = {"X-CSRF-Token": mod.cookies["nest_csrf"]}

    def stop(c, n, hours):
        return post(c, f"/rooms/chess/m/{n}", do="mute", hours=hours, why="so").status_code

    def until():
        return chat.muted_until(app.db, plain.uid, scope=CHESS)

    assert stop(mod, first, 24) in (200, 303)
    assert until() is not None
    assert stop(mod, first, 168) in (200, 303)  # up to the week, counted from the first
    week = until()

    def back(days):
        """The log's stops and the one that holds, as if given so long ago."""
        from nest_auth import audit_guard  # noqa: PLC0415

        with app.db.session() as s, s.begin():
            audit_guard.take(s.connection())
            for e in s.scalars(select(AuditEntry).where(AuditEntry.action == "chat.mute")):
                e.at -= timedelta(days=days)
        with app.db.session() as s, s.begin():
            for row in s.scalars(select(ChatMuteIn)):
                row.until -= timedelta(days=days)
            for m in s.scalars(select(ChatMessage)):
                m.created_at -= timedelta(days=days)

    assert until() == week
    back(3)
    held = until()
    assert stop(mod, second, 168) == 403 and stop(mod, second, 24) in (200, 303)  # (a day more is still within the week)
    assert until() <= held
    post(mod, "/rooms/reports", who=plain.uid, scope=CHESS, why="enough")
    assert until() is None
    assert stop(mod, second, 168) == 403  # lifted and given again: the same row
    p = post(plain, "/forum/chess/new", title="Mine", body="something")
    t = int(p.headers["location"].split("/t/")[1].split("/")[0])
    with app.db.session() as s:
        n = s.scalar(select(Post.id).where(Post.topic_id == t))
    assert stop(chief, second, 168) in (200, 303)  # somebody above may
    assert post(mod, "/rooms/reports", who=plain.uid, scope=CHESS, why="no").status_code == 403  # and it is theirs to lift
    assert stop(mod, second, 1) == 403
    assert post(chief, "/rooms/reports", who=plain.uid, scope=CHESS, why="yes").status_code == 303
    back(30)
    # for what was written before it, a stop long past still counts; for something new it does not
    assert stop(mod, second, 24) == 403
    assert mod.post(f"/chat/mute/{second}", json={"hours": 24}, headers=head).status_code == 403
    assert post(mod, f"/forum/u/{plain.uid}/mute", post=n, hours=168, why="new").status_code == 303
    assert moderation.muted_until(app.db, plain.uid, CHESS) is not None


def test_a_topics_status_is_a_right_of_its_own(app):
    """forum.status: one who moderates and is without it hides and closes, and says nothing of how far it has come."""
    mod, chief, plain = (opened(app, member(app, "Mara", ("moderator", CHESS))), opened(app, member(app, "Dan", ("warden", CHESS))),
                         member(app, "Ana"))
    forum.update_board(app.db, app.board.id, title="Chess", description="", statuses="seen, done")
    t, _p = forum.start_topic(app.db, app.board, plain.uid, "A clock", "please")
    page = f"/forum/t/{t.id}/{t.slug}"
    assert f"/t/{t.id}/status" not in mod.get(page).text and f"/t/{t.id}/moderate" in mod.get(page).text
    assert post(mod, f"/forum/t/{t.id}/status", status="seen").status_code == 403
    assert post(plain, f"/forum/t/{t.id}/status", status="seen").status_code == 403
    assert f"/t/{t.id}/status" in chief.get(page).text and post(chief, f"/forum/t/{t.id}/status", status="seen").status_code == 303
    assert forum.topic(app.db, t.id).status == "seen"
    # a board's own moderator has it there
    moderation.add_moderator(app.db, app.board.id, mod.uid)
    assert post(mod, f"/forum/t/{t.id}/status", status="done").status_code == 303


def test_a_site_that_asks_for_none_of_it_is_as_it_was(app):
    state = app.state.nest.settings
    assert state.get("auth.panel_step") is True
    from nest_auth import step  # noqa: PLC0415

    nest = SimpleNamespace(module_state={"auth": {}})
    user = sessions.CurrentUser(1, "", "Ana", frozenset({"moderator"}))
    assert step.settle(nest, user) is user and user.has("moderator")
