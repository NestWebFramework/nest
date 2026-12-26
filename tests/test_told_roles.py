"""Roles another site told of (nest_auth.sourced): held in one part, until a time, beside those given by hand; asleep
until the panel's step as any other; gone, with the panel shut, as soon as that site no longer says them."""

from datetime import timedelta

import pytest
from nest_auth import (
    JoinRefused,
    entrust,
    entrust_from,
    held_by,
    join_accounts,
    let_enrol,
    remove_account,
    session_rights,
    sessions,
    token_id,
    told_accounts,
    told_by,
    waits_for_panel,
)
from nest_auth.joining import join_problem
from nest_auth.models import AuditEntry, Grant, Session, User, utcnow
from nest_auth.permissions import grant, ungrant
from nest_auth.sessions import update_account
from sqlalchemy import select, update
from test_panel_step import CHESS, PASSWORD, app, member, opened, post  # noqa: F401 - the fixture

MOD = ("moderator", CHESS)


def tell(app, uid, *held, hours=1.0, source="north", **more):  # noqa: F811
    until = utcnow() + timedelta(hours=hours)
    return entrust_from(app.state.nest, app.db, uid, source, set(held), until, name="North", **more)


def shut(app, uid, how=-1):  # noqa: F811 - the word of that site too old
    with app.db.session() as s, s.begin():
        s.execute(update(Grant).where(Grant.user_id == uid, Grant.source != "").values(until=utcnow() + timedelta(minutes=how)))
    app.state.nest.module_state["auth"]["matrix"].forget(uid)


def log(app):  # noqa: F811
    with app.db.session() as s:
        return [tuple(r) for r in s.execute(select(AuditEntry.who, AuditEntry.action, AuditEntry.before, AuditEntry.after)
                                            .where(AuditEntry.action.like("auth.role_%")).order_by(AuditEntry.id))]


def test_it_is_a_role_in_its_part_and_asks_the_step(app):  # noqa: F811
    c = member(app, "Mara")
    assert tell(app, c.uid, MOD) is True
    assert held_by(app.db, c.uid) == {MOD} and held_by(app.db, c.uid, by_hand=True) == set()
    assert c.get("/rooms/reports").status_code == 404 and c.get("/admin/", follow_redirects=False).status_code == 303
    page = c.get("/auth/panel").text
    assert "come in from there again" in page and "North" in page and "Ask whoever gave" not in page
    opened(app, c)
    assert c.get("/rooms/reports").status_code == 200 and c.get("/admin/auth/").status_code == 404
    assert tell(app, c.uid, MOD) is False  # told again as it was: the panel stays open
    assert c.get("/rooms/reports").status_code == 200
    assert log(app) == [("North", "auth.role_given", "", f"moderator@{CHESS}")]


def test_never_the_administrator_nor_everywhere_nor_for_ever(app):  # noqa: F811
    c = member(app, "Mara")
    for held in ({("admin", CHESS)}, {("moderator", "")}, {("moderator", "chess")}, {("Not a role", CHESS)}):
        with pytest.raises(ValueError):
            tell(app, c.uid, *held)
    with pytest.raises(ValueError):
        entrust_from(app.state.nest, app.db, c.uid, "north", {MOD}, None)
    assert held_by(app.db, c.uid) == set()
    boss = sessions.create_user(app.db, "boss@example.ro", PASSWORD, roles=("admin",))
    assert tell(app, boss.id, MOD) is False and not told_by(app.db, boss.id)
    assert tell(app, 999, MOD) is None  # nobody
    update_account(app.db, c.uid, roles=None, active=False, by=0)
    assert tell(app, c.uid, MOD) is None and not told_by(app.db, c.uid)


def test_taken_away_there_it_is_taken_away_here_and_the_panel_shut(app):  # noqa: F811
    c = member(app, "Mara")
    tell(app, c.uid, MOD)
    opened(app, c)
    sid = token_id(c.cookies["nest_session"])
    changed = []
    app.state.nest._lookups.setdefault("place.changed", []).append(("club", changed.append))
    assert tell(app, c.uid, ("warden", CHESS)) is True  # another one: the step again, its way stays
    assert not session_rights(app, sid).can_in(CHESS, "chat.moderate") and changed == [c.uid]
    assert post(c, "/auth/panel", password=PASSWORD).status_code == 303
    sid = token_id(c.cookies["nest_session"])
    assert session_rights(app, sid).can_in(CHESS, "auth.stop_longer")
    remembered = dict(sessions._known), dict(app.state.nest.module_state["auth"]["matrix"]._scoped)
    assert tell(app, c.uid) is True
    sessions._known.update(remembered[0])  # as another process, which remembers
    app.state.nest.module_state["auth"]["matrix"]._scoped.update(remembered[1])
    assert c.get("/rooms/reports").status_code == 404 and c.get("/admin/", follow_redirects=False).status_code == 404
    assert c.get("/rooms/lounge").status_code == 200  # a member still
    with app.db.session() as s:
        assert s.scalar(select(User.password_hash).where(User.id == c.uid)) is None
    assert [r[1] for r in log(app)] == ["auth.role_given", "auth.role_changed", "auth.role_ended"]


def test_given_by_hand_and_told_are_kept_apart(app):  # noqa: F811
    c, nest = member(app, "Mara", ("editor", "club:cards")), app.state.nest
    assert tell(app, c.uid, MOD) is None and held_by(app.db, c.uid) == {("editor", "club:cards")}  # only where the panel is open
    tell(app, c.uid, MOD, opened=True)
    assert tell(app, c.uid, ("moderator", "club:go"), source="south") is None
    tell(app, c.uid, ("moderator", "club:go"), source="south", opened=True)
    assert grant(app.db, c.uid, *MOD) is True  # the same by hand: a row of its own
    assert held_by(app.db, c.uid, by_hand=True) == {("editor", "club:cards"), MOD}
    assert entrust(nest, app.db, c.uid, set()) == {("editor", "club:cards"), MOD}
    assert held_by(app.db, c.uid) == {MOD, ("moderator", "club:go")}
    told = {t.source: t.held for t in told_by(app.db, c.uid)}
    assert told == {"north": {MOD}, "south": {("moderator", "club:go")}}
    assert told_accounts(app.db) == {"north": {c.uid}, "south": {c.uid}}
    with app.db.session() as s:
        number = s.scalar(select(Grant.id).where(Grant.source == "north"))
    assert ungrant(app.db, number) is None and MOD in held_by(app.db, c.uid)
    entrust(nest, app.db, c.uid, {("moderator", "")})
    tell(app, c.uid), tell(app, c.uid, source="south")
    assert held_by(app.db, c.uid) == {("moderator", "")}


def test_its_ways_stay_while_any_role_is_left(app):  # noqa: F811
    c, nest = member(app, "Mara", MOD), app.state.nest
    opened(app, c)
    tell(app, c.uid, ("editor", CHESS), opened=True)
    entrust(nest, app.db, c.uid, set())
    assert post(c, "/auth/panel", password=PASSWORD).status_code == 303
    tell(app, c.uid)
    assert c.get("/auth/panel").status_code == 404


def test_a_way_left_from_before_opens_nothing(app):  # noqa: F811
    c = member(app, "Mara")
    with app.db.session() as s, s.begin():  # (set, somehow, while it was a member's)
        s.execute(update(User).where(User.id == c.uid).values(password_hash=sessions.hash_password(PASSWORD)))
    tell(app, c.uid, MOD)
    assert post(c, "/auth/panel", password=PASSWORD).status_code == 400


def test_when_the_other_site_is_silent_it_rests_and_wakes(app):  # noqa: F811
    c = member(app, "Mara")
    tell(app, c.uid, MOD)
    opened(app, c)
    shut(app, c.uid)
    assert c.get("/rooms/reports").status_code == 404
    assert c.get("/admin/", follow_redirects=False).headers["location"].startswith("/auth/panel")
    page = c.get("/auth/panel")
    assert page.status_code == 503 and "does not answer now" in page.text and 'name="password"' not in page.text
    assert post(c, "/auth/panel", password=PASSWORD).status_code == 503
    assert post(c, "/auth/panel/password", new=PASSWORD, again=PASSWORD).status_code == 403
    assert tell(app, c.uid, MOD) is False
    assert c.get("/rooms/reports").status_code == 200  # the same device, its step still good
    # one with a role of this site's own too goes on with that
    k = member(app, "Dan", ("warden", ""))
    tell(app, k.uid, ("editor", CHESS), opened=True)
    opened(app, k)
    shut(app, k.uid)
    assert k.get("/admin/", follow_redirects=False).status_code == 200
    assert "does not answer now" in k.get("/auth/panel").text


def test_it_ends_by_the_clock_alone(app):  # noqa: F811 - nobody told anything: what is remembered ends in time
    c = member(app, "Mara")
    tell(app, c.uid, MOD)
    opened(app, c)
    matrix = app.state.nest.module_state["auth"]["matrix"]
    assert matrix.scoped_of(app.db, c.uid)
    at, _ends, held, rest = matrix._scoped[c.uid]
    matrix._scoped[c.uid] = (at, utcnow() - timedelta(seconds=1), held, rest)
    with app.db.session() as s, s.begin():
        s.execute(update(Grant).values(until=utcnow() - timedelta(seconds=1)))
    assert not matrix.scoped_of(app.db, c.uid) and matrix.resting_of(app.db, c.uid)


def test_the_site_is_asked_as_the_panel_is_opened(app):  # noqa: F811
    c = member(app, "Mara")
    tell(app, c.uid, MOD)
    opened(app, c)
    says, asked = {MOD}, []

    def ask(what):
        asked.append(what)
        tell(app, what["user"], *says)

    app.state.nest._lookups["auth.roles_asked"] = [("club", ask)]
    assert post(c, "/auth/panel", password=PASSWORD).status_code == 303
    assert asked[-1] == {"user": c.uid, "now": True}
    says.clear()  # taken away there, and nothing said of it yet
    assert c.get("/rooms/reports").status_code == 200
    r = post(c, "/auth/panel", password=PASSWORD)
    assert r.status_code == 404 and c.get("/rooms/reports").status_code == 404
    n = len(asked)
    member(app, "Ana").get("/auth/panel")
    assert len(asked) == n  # nobody is asked of one with no such role


def test_where_the_panel_asks_no_step_it_gives_nothing(app):  # noqa: F811
    c = member(app, "Mara")
    tell(app, c.uid, MOD)
    opened(app, c)
    state = app.state.nest.module_state["auth"]
    state["matrix"].steps = lambda: False
    state["matrix"].forget(c.uid)
    assert not session_rights(app, token_id(c.cookies["nest_session"])).can_in(CHESS, "chat.moderate")


def test_a_suspended_account_a_deleted_one_and_two_made_one(app):  # noqa: F811
    nest, a, b, d = app.state.nest, member(app, "Mara"), member(app, "Ion"), member(app, "Dan")
    for c in (a, b, d):
        tell(app, c.uid, MOD)
    opened(app, a), opened(app, d)
    update_account(app.db, a.uid, roles=None, active=False, by=0)
    assert not told_by(app.db, a.uid)
    update_account(app.db, a.uid, roles=None, active=True, by=0)
    assert not held_by(app.db, a.uid)
    with app.db.session() as s:
        assert s.scalar(select(User.password_hash).where(User.id == a.uid)) is None
    remove_account(app.db, b.uid)
    with app.db.session() as s:
        assert not s.scalar(select(Grant.id).where(Grant.user_id == b.uid))
    other = member(app, "Dan too")
    tell(app, other.uid, MOD)
    if join_problem(nest, app.db, other.uid, d.uid) == "":
        join_accounts(nest, app.db, other.uid, d.uid)
    assert not held_by(app.db, d.uid) and d.get("/rooms/reports").status_code == 404
    with app.db.session() as s:
        assert s.scalar(select(User.password_hash).where(User.id == d.uid)) is None
    assert [r[1] for r in log(app)].count("auth.role_left") == 4
    entrust(nest, app.db, a.uid, {("editor", CHESS)})  # one given by hand still keeps an account from it
    with pytest.raises(JoinRefused):
        join_accounts(nest, app.db, a.uid, d.uid)


def test_what_no_longer_holds_is_not_written(app):  # noqa: F811
    c = member(app, "Mara")
    assert tell(app, c.uid, MOD, still=lambda _s: False) is None
    assert not held_by(app.db, c.uid)


def test_an_administrator_reads_whose_it_is_and_cannot_take_it_away_here(app):  # noqa: F811
    from fastapi.testclient import TestClient  # noqa: PLC0415

    c = member(app, "Mara")
    tell(app, c.uid, MOD)
    sessions.create_user(app.db, "boss@example.ro", PASSWORD, roles=("admin",), name="Boss")
    boss = TestClient(app, headers={"Accept-Language": "en"})
    boss.get("/healthz")
    post(boss, "/auth/login", email="boss@example.ro", password=PASSWORD)
    page = boss.get(f"/admin/auth/{c.uid}").text
    assert "from North, given and taken away there" in page and "/grant/1/delete" not in page
    post(boss, f"/admin/auth/{c.uid}/grant/1/delete", why="so")
    assert held_by(app.db, c.uid) == {MOD}
    assert "Role given by another site" in boss.get("/admin/auth/audit").text
    post(boss, f"/admin/auth/{c.uid}", why="so")  # suspended
    assert not held_by(app.db, c.uid)


def test_the_accounts_pages_give_only_the_roles_the_site_says(app):  # noqa: F811
    from fastapi.testclient import TestClient  # noqa: PLC0415

    c = member(app, "Mara")
    sessions.create_user(app.db, "boss@example.ro", PASSWORD, roles=("admin",), name="Boss")
    boss = TestClient(app, headers={"Accept-Language": "en"})
    boss.get("/healthz")
    post(boss, "/auth/login", email="boss@example.ro", password=PASSWORD)
    form, state = f'action="/admin/auth/{c.uid}/grant"', app.state.nest.module_state["auth"]
    said = {"role": MOD[0], "scope": MOD[1], "why": "so"}
    assert state["roles_by_hand"] == "" and form in boss.get(f"/admin/auth/{c.uid}").text
    entrust(app.state.nest, app.db, c.uid, {("editor", "")})
    state["roles_by_hand"] = "admin"
    page = boss.get(f"/admin/auth/{c.uid}").text
    assert form not in page and "Roles in a part only" not in page and 'name="roles"' not in page
    assert [r for r in ("admin", "editor", "moderator", "warden") if f'name="role" value="{r}"' in page] == ["admin"]
    assert "not given on this page:" in page
    assert post(boss, f"/admin/auth/{c.uid}/grant", **said).status_code == 403
    for more in ({"role": "moderator"}, {"roles": "moderator"}, {"role": "Warden"}):
        assert post(boss, f"/admin/auth/{c.uid}", active="1", why="so", **more).status_code == 403
    assert post(boss, f"/admin/auth/{c.uid}", active="1", why="so").status_code in (200, 303)
    assert held_by(app.db, c.uid) == {("editor", "")}  # given another way: neither given nor taken away here
    # nor a second account for the panel, with any of them
    assert "/admin/auth/new" not in boss.get("/admin/auth/team").text and boss.get("/admin/auth/new").status_code == 404
    post(boss, "/admin/auth/new", name="Alt", email="alt@example.ro", role="moderator", why="so")
    with app.db.session() as s:
        assert not s.scalar(select(User.id).where(User.email == "alt@example.ro"))
    state["roles_by_hand"] = "moderator"
    assert "/admin/auth/new" in boss.get("/admin/auth/team").text and form in boss.get(f"/admin/auth/{c.uid}").text
    state["roles_by_hand"] = ""
    post(boss, f"/admin/auth/{c.uid}/grant", **said)
    assert held_by(app.db, c.uid) == {("editor", ""), MOD}


def test_one_that_rests_is_no_role_above_another_s(app):  # noqa: F811
    """What gives its holder nothing keeps nobody from deciding about them."""
    from nest_auth import covers_account, judging  # noqa: PLC0415

    boss, mod, nest = member(app, "Mara"), member(app, "Dan", MOD), app.state.nest
    opened(app, mod)
    me = session_rights(app, token_id(mod.cookies["nest_session"]))
    tell(app, boss.uid, ("warden", CHESS))
    nest.module_state["auth"]["judge_by_rank"] = True
    assert judging.barred(nest, app.db, me, boss.uid, CHESS) == judging.ABOVE and not covers_account(app.db, me, boss.uid)
    shut(app, boss.uid)
    assert judging.barred(nest, app.db, me, boss.uid, CHESS) == "" and covers_account(app.db, me, boss.uid)


def test_an_account_with_an_email_takes_one_only_signed_in_by_it(app):  # noqa: F811
    """Its password is a way in from before, and stays: whoever has it is to show it first."""
    own = sessions.create_user(app.db, "own@example.ro", PASSWORD, name="Own")
    assert waits_for_panel(app.db, own.id, "north") and tell(app, own.id, MOD) is None and not told_by(app.db, own.id)
    assert tell(app, own.id, MOD, opened=True) is True and not waits_for_panel(app.db, own.id, "north")
    assert tell(app, own.id, ("editor", CHESS)) is True  # the same site's next word needs nothing


def test_an_old_enrolment_does_not_outlive_the_role(app):  # noqa: F811
    c = member(app, "Mara")
    tell(app, c.uid, MOD)
    let_enrol(app.db, c.cookies["nest_session"])
    tell(app, c.uid), tell(app, c.uid, MOD)
    assert post(c, "/auth/panel/password", new=PASSWORD, again=PASSWORD).status_code == 403
    with app.db.session() as s:
        assert s.scalar(select(Session.enrol_until).where(Session.user_id == c.uid)) is None
