"""Staff accounts: made in the panel with a link that sets their password once, signed in for less time,
without a key, left by the clean-up, ended by suspension; the team's page; the roles and rights, read
first and changed with a reason; account numbers never given again."""

import json
import re
import sqlite3
import textwrap
from datetime import timedelta

import pytest
from nest_auth import permissions, sessions, staff
from nest_auth.models import PasswordLink, Session, User, utcnow
from nest_auth.permissions import entries
from nest_auth.sessions import AccountError, account, create_keyless, create_user
from nest_keys import service as keys
from sqlalchemy import select, text, update
from test_roles_safe import PASSWORD, make, matrix, send, sign_in  # noqa: F401 - the site, a fixture

from nest import create_app

GOOD = "a long enough new phrase"


def by_email(c, email):
    with c.db.session() as s:
        return s.scalar(select(User).where(User.email == email))


def new_staff(c, name="Vera", role="moderator", why="helps with the forum", email="vera@example.ro"):
    return send(c, "/admin/auth/new", name=name, email=email, role=role, why=why)


def code_of(page):
    return re.search(r'data-link|value="[^"]*/cont/password#([^"]+)"', page.text) and re.search(
        r'value="[^"]*/cont/password#([^"]+)"', page.text).group(1)


def last(c):
    return entries(c.db, limit=1)[0]


def made(c, **kw):
    """A staff account made by the administrator, its link's code and its number."""
    sign_in(c, "root")
    page = new_staff(c, **kw)
    assert page.status_code == 200, page.text
    return code_of(page), by_email(c, kw.get("email", "vera@example.ro")).id


# --- the account and its link ----------------------------------------------------------------------


def test_a_staff_account_is_made_with_a_link_that_sets_its_password_once(make):  # noqa: F811
    c = make()
    code, uid = made(c)
    u = by_email(c, "vera@example.ro")
    assert u.staff and u.active and u.password_hash is None and u.roles == "moderator"
    assert (last(c).action, last(c).target, last(c).reason) == ("auth.staff", f"account:{uid}", "helps with the forum")
    with c.db.session() as s:  # only the secret's hash is kept
        row = s.scalar(select(PasswordLink))
        kept = json.dumps([row.id, row.secret_hash])
    assert code.partition(".")[2] not in kept and row.secret_hash == staff._hash(code.partition(".")[2])

    c.cookies.clear()
    page = c.get("/cont/password")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    for new, again in ((GOOD, "another one"), ("short", "short"), ("password123", "password123")):  # refused: not used up
        assert send(c, "/cont/password", code=code, new=new, again=again).status_code == 400
    r = send(c, "/cont/password", code=f"https://x.ro/cont/password#{code}", new=GOOD, again=GOOD)  # pasted whole
    assert r.status_code == 303 and r.headers["location"].startswith("/cont/login?ready=1")
    assert (last(c).action, last(c).user_id) == ("auth.password", uid)
    again = send(c, "/cont/password", code=code, new=GOOD + "!", again=GOOD + "!")
    assert again.status_code == 400 and "no longer works" in again.text and code not in again.text
    assert send(c, "/cont/login", email="vera@example.ro", password=GOOD).status_code == 303
    assert c.get("/admin/").status_code == 200
    assert "vera@example.ro" not in json.dumps([[e.who, e.before, e.after, e.reason, e.target] for e in entries(c.db)])


def test_a_link_ends_and_a_new_one_replaces_it(make):  # noqa: F811
    c = make("password_link_days: 1")
    first, uid = made(c)
    with c.db.session() as s:
        ends = s.scalar(select(PasswordLink.expires_at))
    assert timedelta(hours=23) < ends - utcnow() <= timedelta(days=1)
    second = code_of(send(c, f"/admin/auth/{uid}/link", why="it never arrived"))
    assert second and second != first and last(c).action == "auth.link"
    with pytest.raises(AccountError):
        staff.set_password(c.db, first, GOOD)
    with c.db.session() as s, s.begin():
        s.execute(update(PasswordLink).values(expires_at=utcnow() - timedelta(seconds=1)))
    with pytest.raises(AccountError):
        staff.set_password(c.db, second, GOOD)
    assert "its link has ended" in c.get("/admin/auth/team").text


def test_a_waiting_link_ends_when_the_account_is_given_more(make):  # noqa: F811
    c = make()
    code, uid = made(c)
    sessions.update_account(c.db, uid, roles=["moderator"], active=True, by=1)  # nothing more given: the link stays
    with c.db.session() as s:
        assert s.scalar(select(PasswordLink.user_id)) == uid
    sessions.update_account(c.db, uid, roles=["moderator", "editor"], active=True, by=1)
    with pytest.raises(AccountError):
        staff.set_password(c.db, code, GOOD)
    second = code_of(send(c, f"/admin/auth/{uid}/link", why="the role is another"))
    assert second and permissions.grant(c.db, uid, "keeper", "world:one")
    with pytest.raises(AccountError):
        staff.set_password(c.db, second, GOOD)


def test_wrong_codes_are_all_refused_alike_and_counted(make, monkeypatch):  # noqa: F811
    monkeypatch.setattr("nest_auth.web.FAIL_DELAY", 0)
    c = make("address_attempts: 3")
    code, _uid = made(c)
    public = code.partition(".")[0]
    c.cookies.clear()
    for wrong in ("", f"{public}.nothing", "0000000000000000." + code.partition(".")[2]):
        r = send(c, "/cont/password", code=wrong, new=GOOD, again=GOOD)
        assert r.status_code in (400, 422)
        if wrong:
            assert "no longer works" in r.text
    send(c, "/cont/password", code="x.y", new=GOOD, again=GOOD)
    paused = send(c, "/cont/password", code=code, new=GOOD, again=GOOD)
    assert paused.status_code == 429 and paused.headers["retry-after"]
    assert by_email(c, "vera@example.ro").password_hash is None


def test_what_a_new_account_must_have(make):  # noqa: F811
    c = make()
    sign_in(c, "root")
    for wrong in ({"name": ""}, {"why": ""}, {"why": "as ana@example.ro asked"}, {"role": ""}, {"role": "tester"},
                  {"role": "admin"}, {"email": "ana@example.ro"}, {"email": "not one"}):
        assert new_staff(c, **wrong).status_code == 400, wrong
    assert by_email(c, "vera@example.ro") is None


def test_nobody_makes_an_account_above_their_own_role(make):  # noqa: F811
    c = make()
    assert matrix(c).set(c.db, "moderator", "auth.accounts", True, None)
    sign_in(c, "mod")
    assert new_staff(c, role="keeper").status_code == 403
    assert new_staff(c, role="admin").status_code == 403
    assert 'value="keeper"' not in c.get("/admin/auth/new").text
    assert new_staff(c, role="moderator").status_code == 200
    _code, uid = made(c, name="Kira", email="kira@example.ro", role="keeper")
    sign_in(c, "mod")
    for path in ("link", "staff"):
        assert send(c, f"/admin/auth/{uid}/{path}", why="for me").status_code == 403
    assert send(c, f"/admin/auth/{c.ids['mod']}/link", why="for me").status_code == 403  # nor for oneself


def test_the_form_s_guard_and_token(make):  # noqa: F811
    c = make()
    for who in ("keeper", "mod", "ana"):
        sign_in(c, who)
        for path in ("/admin/auth/new", "/admin/auth/team"):
            assert c.get(path).status_code == 403
        assert new_staff(c).status_code == 403
    sign_in(c, "root")
    assert c.post("/admin/auth/new", data={"name": "Vera"}).status_code == 403  # no form token


# --- its sessions ----------------------------------------------------------------------------------


def ready(c, **kw):
    code, uid = made(c, **kw)
    staff.set_password(c.db, code, GOOD)
    return uid


def test_a_staff_session_is_short_and_ends_on_a_day_whatever_opened_it(make):  # noqa: F811
    c = make("staff_session_days: 2, staff_session_most_days: 5")
    uid = ready(c)
    user = sessions.active_user(c.db, uid)
    token = sessions.open_session(c.db, user, days=365, slide_days=365)  # a device's year: not theirs
    with c.db.session() as s:
        row = s.get(Session, sessions.token_id(token))
        assert row.expires_at - row.created_at == timedelta(days=2) and row.slide_days is None

    def aged(**ago):
        with c.db.session() as s, s.begin():
            s.execute(update(Session).where(Session.id == sessions.token_id(token)).values(
                **{k: utcnow() - v for k, v in ago.items()}, expires_at=utcnow() + timedelta(days=1)))
        return sessions.user_and_slide(c.db, token, days=14)

    who, slid = aged(created_at=timedelta(days=4), last_seen_at=timedelta(days=1))
    assert who.id == uid and slid == 2
    with c.db.session() as s:  # never past its last day
        assert s.get(Session, sessions.token_id(token)).expires_at <= utcnow() + timedelta(days=1)
    assert aged(created_at=timedelta(days=5, minutes=1), last_seen_at=timedelta(0)) == (None, 0)
    token = sessions.open_session(c.db, user, days=365)
    assert aged(created_at=timedelta(days=3), last_seen_at=timedelta(days=2, minutes=1)) == (None, 0)  # unused

    ana = sessions.active_user(c.db, c.ids["ana"])  # a member's: as it was
    token = sessions.open_session(c.db, ana, days=365, slide_days=365)
    assert aged(created_at=timedelta(days=300), last_seen_at=timedelta(days=100))[1] == 365


def test_the_cookie_lasts_as_the_session_does(make):  # noqa: F811
    c = make("staff_session_days: 2")
    ready(c)
    c.cookies.clear()
    r = send(c, "/cont/login", email="vera@example.ro", password=GOOD)
    assert f"Max-Age={2 * 86400}" in r.headers["set-cookie"]


@pytest.mark.parametrize("kind", ["staff", "team"])
def test_suspended_is_signed_out_at_once_also_where_another_process_did_it(make, kind):  # noqa: F811
    c = make()
    uid = ready(c) if kind == "staff" else c.ids["mod"]
    c.cookies.clear()
    if kind == "staff":
        send(c, "/cont/login", email="vera@example.ro", password=GOOD)
    else:
        sign_in(c, "mod")
    assert c.get("/admin/").status_code == 200
    with c.db.session() as s, s.begin():  # another worker's doing: nothing forgotten in this one
        s.execute(update(User).where(User.id == uid).values(active=False))
    assert c.get("/admin/").status_code == 303


def test_a_suspension_asks_why_and_ends_the_link(make):  # noqa: F811
    c = make()
    code, uid = made(c)
    form = {"role": "moderator"}
    assert send(c, f"/admin/auth/{uid}", **form).status_code == 400  # no reason
    assert account(c.db, uid).active
    assert send(c, f"/admin/auth/{uid}", why="left the team", **form).status_code == 303
    assert not account(c.db, uid).active and last(c).reason == "left the team"
    with pytest.raises(AccountError):
        staff.set_password(c.db, code, GOOD)
    assert send(c, f"/admin/auth/{uid}/link", why="again").status_code == 400
    assert "suspended" in c.get("/admin/auth/team").text


def test_an_engine_is_told_an_account_is_staff():
    user = sessions.CurrentUser(id=3, email="", name="Vera", roles=frozenset({"moderator"}), staff=True)
    assert sessions.from_vouch(sessions.to_vouch(user))[0].staff
    assert not sessions.from_vouch(sessions.to_vouch(sessions.CurrentUser(3, "", "", frozenset())))[0].staff


# --- no key, no end but suspension -------------------------------------------------------------------


def test_a_staff_account_gets_no_key_and_nothing_removes_it(make):  # noqa: F811
    c = make()
    uid = ready(c)
    sessions.update_account(c.db, uid, roles=[], active=True, by=c.ids["root"])  # staff, its role gone
    assert uid in c.nest.lookup("auth.entrusted", None)
    c.cookies.clear()
    send(c, "/cont/login", email="vera@example.ro", password=GOOD)
    assert send(c, "/intrare/cheie/noua.json").status_code == 403
    assert send(c, "/intrare/cont/sterge", cuvant="DELETE").status_code == 403
    assert account(c.db, uid) is not None

    old = create_keyless(c.db, "Iov")  # kept by a passkey alone, long unused
    with c.db.session() as s, s.begin():
        s.execute(update(User).where(User.id == old.id).values(staff=True, created_at=utcnow() - timedelta(days=900)))
    keys.cleanup(c.db, None, spare=c.nest.lookup("auth.entrusted", None))
    assert account(c.db, old.id) is not None


def test_a_key_of_before_opens_nothing_once_the_account_is_staff(make):  # noqa: F811
    c = make()
    code = keys.new_key(c.db, c.ids["mod"])
    assert keys.by_key(c.db, code)
    sign_in(c, "root")
    assert send(c, f"/admin/auth/{c.ids['mod']}/staff", why="only looks after the site").status_code == 303
    assert keys.by_key(c.db, code) is None


# --- the mark ----------------------------------------------------------------------------------------


def test_an_account_of_the_team_is_marked_unless_a_module_knows_it_for_a_member_s(make):  # noqa: F811
    c = make()
    c.nest._lookups.setdefault("auth.staff_refused", []).append(
        ("shop", lambda uid: "It has bought something." if uid == c.ids["mod"] else None))
    sign_in(c, "keeper")
    sign_in(c, "root")
    page = c.get("/admin/auth/team").text
    assert f"/{c.ids['keeper']}/staff" in page and f"/{c.ids['mod']}/staff" not in page
    r = send(c, f"/admin/auth/{c.ids['mod']}/staff", why="a try")
    assert r.status_code == 400 and "It has bought something." in r.text and not account(c.db, c.ids["mod"]).staff
    assert send(c, f"/admin/auth/{c.ids['ana']}/staff", why="a try").status_code == 400  # it has no role
    assert send(c, f"/admin/auth/{c.ids['keeper']}/staff", why="").status_code == 400
    assert send(c, f"/admin/auth/{c.ids['keeper']}/staff", why="only the site's").status_code == 303
    assert account(c.db, c.ids["keeper"]).staff and last(c).action == "auth.staff"
    assert not sessions.sessions_of(c.db, c.ids["keeper"])  # signed out everywhere

    alone = create_keyless(c.db, "Iov")  # its key alone brings it back: it would be shut out
    sessions.update_account(c.db, alone.id, roles=["moderator"], active=True, by=c.ids["root"])
    assert send(c, f"/admin/auth/{alone.id}/staff", why="a try").status_code == 400


def test_the_team_s_page_lists_who_has_rights_and_not_who_is_only_marked(make):  # noqa: F811
    c = make()
    made(c)
    page = c.get("/admin/auth/team").text
    for name, there in (("root", True), ("keeper", True), ("mod", True), ("Vera", True), ("tester", False), ("ana", False)):
        assert (f">{name}</a>" in page) == there, name
    assert "waiting for its password" in page and "@example.ro" not in page


# --- a passkey offered -------------------------------------------------------------------------------


def test_a_passkey_is_offered_at_the_first_sign_in_only(make):  # noqa: F811
    c = make()
    ready(c)
    for first in (True, False):
        c.cookies.clear()
        to = send(c, "/cont/login", email="vera@example.ro", password=GOOD, next="/admin/").headers["location"]
        assert to == ("/intrare/acces?next=/admin/" if first else "/admin/")
        if first:
            page = c.get(to).text
            assert "data-passkey-register" in page and 'data-next="/admin/"' in page
            assert 'data-next="/"' in c.get("/intrare/acces?next=https://elsewhere.example").text
    sign_in(c, "ana")  # a member's first: as before
    c.cookies.clear()
    assert send(c, "/cont/login", email="mod@example.ro", password=PASSWORD, next="/").headers["location"] == "/"


# --- the roles and rights ------------------------------------------------------------------------------


def test_the_rights_are_read_first_and_changed_with_a_reason(make):  # noqa: F811
    c = make('matrix_groups: "people: auth.; forum: forum.", admin_only_permissions: "auth.matrix"')
    sign_in(c, "root")
    page = c.get("/admin/auth/matrix").text
    assert 'type="checkbox" name="cell"' not in page and "change=1" in page
    table = page[page.index("<thead>"):]
    assert table.index(">People<") < table.index(">Forum<")
    fixed = next(row for row in page.split("<tr>") if "Modules, languages and themes" in row)
    assert "fixed" in fixed and fixed.count('class="yes"') == 1  # the administrator's alone
    assert 'value="moderator|audit.view"' in c.get("/admin/auth/matrix?change=1").text

    cells = {"shown": ["moderator|audit.view", "editor|audit.view"], "cell": ["moderator|audit.view"]}
    refused = send(c, "/admin/auth/matrix", **cells)
    assert refused.status_code == 400 and not matrix(c).granted("moderator", "audit.view")
    assert re.search(r'value="moderator\|audit.view"[^>]* checked', refused.text)  # what was ticked stays ticked
    assert send(c, "/admin/auth/matrix", why="write to x@y.ro", **cells).status_code == 400
    assert send(c, "/admin/auth/matrix", why="reads what was done", **cells).status_code == 303
    assert matrix(c).granted("moderator", "audit.view") and last(c).reason == "reads what was done"


# --- numbers never given again --------------------------------------------------------------------------


def test_an_account_s_number_is_never_given_again(make):  # noqa: F811
    c = make()
    gone = create_keyless(c.db, "Iov").id
    keys.remove(c.db, gone)
    assert create_keyless(c.db, "Ion").id == gone + 1


SITE = """
module: {name: site, id: test.app.old, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base}
modules: [{name: auth, route: /cont}]
bind:
  nest.db: {providers: [db-sqlite]}
"""


def test_the_migration_keeps_the_accounts_what_hangs_from_them_and_the_numbers_given(tmp_path):
    from nest_db import migrate  # noqa: PLC0415

    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(SITE), encoding="utf-8")
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "ws"), "NEST_MIGRATE": "off"}
    nest = create_app(root, environ=env).state.nest
    db = nest.bindings.get("nest.db")
    m = next(x for x in migrate.discover(nest.plan) if x.name == "auth")
    migrate.upgrade(db, m, "auth_0008")
    with db.engine().begin() as conn:
        for uid in (1, 2):
            conn.execute(text("INSERT INTO auth_user (id, email, name, roles, active, created_at, via_handoff) "
                              "VALUES (:i, :e, 'Ana', 'editor', 1, '2026-01-01 00:00:00', 0)"), {"i": uid, "e": f"{uid}@x.ro"})
        conn.execute(text("INSERT INTO auth_session (id, user_id, created_at, expires_at, last_seen_at, user_agent) VALUES "
                          "('s', 1, '2026-01-01 00:00:00', '2036-01-01 00:00:00', '2026-01-01 00:00:00', '')"))
        conn.execute(text("INSERT INTO auth_grant (user_id, role, scope, created_at) VALUES (2, 'moderator', 'a:b', '2026-01-01 00:00:00')"))
        conn.execute(text("INSERT INTO auth_audit (at, action, target) VALUES ('2026-01-01 00:00:00', 'x', 'account:41')"))
    migrate.upgrade(db, m)
    with db.engine().begin() as conn:
        assert conn.execute(text("SELECT count(*), sum(staff) FROM auth_user")).one() == (2, 0)
        assert conn.execute(text("SELECT count(*) FROM auth_session")).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM auth_grant")).scalar() == 1
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1  # on again
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    assert create_keyless(db, "Ion").id == 42  # after the number the log still names
    with pytest.raises(Exception, match="UNIQUE"), db.engine().begin() as conn:  # the email still one account's
        conn.execute(text("INSERT INTO auth_user (email, name, roles, active, created_at) VALUES ('1@x.ro', '', '', 1, '2026-01-01')"))
    sessions.close_all_sessions(db, 1)
    sessions.remove_account(db, 2)  # the scoped roles still go with their account
    with sqlite3.connect(tmp_path / "ws/data/app.db") as raw:
        assert raw.execute("SELECT count(*) FROM auth_grant").fetchone()[0] == 0
    migrate.downgrade(db, m, "auth_0008")
    migrate.upgrade(db, m)
    assert create_user(db, "nou@x.ro", GOOD).id == 43


def test_a_password_set_by_a_link_ends_the_passkeys(make):  # noqa: F811
    """Whoever held the account before keeps no way in: only that account's, and the log says so."""
    from nest_keys.models import Passkey  # noqa: PLC0415

    c = make()
    code, uid = made(c)
    root = by_email(c, "root@example.ro").id if by_email(c, "root@example.ro") else uid + 1000
    with c.db.session() as s, s.begin():
        for n, who in enumerate((uid, uid, root)):
            s.add(Passkey(id=f"pk{n}", user_id=who, public_key=b"k", sign_count=0, created_at=utcnow()))
    c.cookies.clear()
    assert send(c, "/cont/password", code=code, new="short", again="short").status_code == 400
    assert keys.has_passkey(c.db, uid)  # refused: nothing ends
    assert send(c, "/cont/password", code=code, new=GOOD, again=GOOD).status_code == 303
    assert not keys.has_passkey(c.db, uid) and keys.has_passkey(c.db, root)
    assert last(c).after == "set by its link, its passkeys ended"
