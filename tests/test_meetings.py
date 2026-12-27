"""The meetings: who sees one and who makes one, as the application says it or without a word from it; what a visitor is told; who
comes, and whom one who blocked somebody does not see; the bell's three questions; what goes the day after; an account's end."""

import json
import os
import re
import textwrap
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from nest_auth import join_accounts
from nest_auth.models import AuditEntry, RolePermission
from nest_auth.permissions import grant
from nest_auth.sessions import active_user, create_user
from nest_db import migrate
from nest_meetings import coming_up, next_of, service, web
from nest_meetings.models import Base, Coming, Meeting, utcnow
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.engine import make_url

from nest import create_app

PASSWORD = "correct horse battery"
APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [en, ro], timezone: Europe/Bucharest}
modules:
  - {name: auth, route: /auth}
  - {name: htmx, route: /htmx}
  - {name: meetings, route: /meetings}
bind:
  nest.db: {providers: [db-sqlite]}
"""
AUDIENCES = [{"key": "members", "label": {"en": "Members", "ro": "Membri"}}, {"key": "open", "label": "Anyone"},
             {"key": "chess", "label": {"en": "Chess players", "ro": "Șahiști"}, "scope": "club:chess"}]  # fmt: skip


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    app.db = app.state.nest.bindings.get("nest.db")
    return app


@pytest.fixture
def parts(app):
    """An application that says who reads: "open" anyone, "members" the members, "chess" its players and its keeper."""
    app.players, app.held, app.silent = set(), {}, set()

    def said(ask):
        user, key = ask["user"], ask["place"].removeprefix("meetings:")
        read = key == "open" or (user is not None and (key == "members" or user.id in app.players or user.can_in("club:chess", "meetings.manage")))
        return {"read": read, "write": user is not None and user.id not in app.silent, "held": app.held.get(user.id) if user else None,
                "open": key == "open", "kind": key, "label": key}  # fmt: skip

    app.state.nest._lookups["place.access"] = [("club", said)]
    app.state.nest._lookups["meetings.audiences"] = [("club", lambda _key: AUDIENCES)]
    return app


def member(app, name, *roles, language="en"):
    c = TestClient(app, headers={"accept-language": language})
    c.uid = create_user(app.db, f"{name.lower()}@example.org", PASSWORD, roles=roles, name=name).id
    c.get("/healthz")
    c.post("/auth/login", data={"csrf_token": c.cookies["nest_csrf"], "email": f"{name.lower()}@example.org", "password": PASSWORD})
    return c


def send(c, path, data=None, **more):
    c.get("/healthz")
    return c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **(data or {})}, follow_redirects=False, **more)


def in_hours(n):
    return (utcnow() + timedelta(hours=n)).replace(microsecond=0)


def meet(app, audience="members", *, hours=5, title="An evening at the inn", place="/rooms/inn", words="Come with a story.\nBad or good."):
    n = service.make(app.db, audience, {"en": title, "ro": "O seară la han"}, {"en": words}, starts=in_hours(max(hours, 1)), minutes=60, place=place)
    if hours < 1:
        move(app, n, hours)
    return n


def move(app, n, hours):
    """It begins (began) so many hours from now, and lasts one."""
    with app.db.session() as s, s.begin():
        s.execute(update(Meeting).where(Meeting.id == n).values(starts_at=in_hours(hours), ends_at=in_hours(hours + 1)))


def who(app, c):
    user = active_user(app.db, c.uid)
    return app.state.nest.lookup("auth.rights", user) or user


def bell(app, c, language="en", limit=30):
    nest, user = app.state.nest, who(app, c)
    rows = [r for rows in nest.gather("bell.rows", {"user": user, "language": language, "limit": limit, "memo": {}}) for r in rows]
    count = sum(nest.gather("bell.count", {"user": user, "memo": {}}))
    return rows, count


def look(app, c, at=None):
    app.state.nest.gather("bell.seen", {"user": who(app, c), "at": at or utcnow()}, strict=True)


FORM = {"audience": "members", "title_en": "An evening", "title_ro": "O seară", "words_en": "Two lines.", "hour": "20:00", "minutes": "90", "place": "/rooms/inn"}


def day(n=3):
    return (datetime.now(UTC) + timedelta(days=n)).strftime("%Y-%m-%d")


# --- without a word from the application ------------------------------------------------------------------------


def test_members_see_and_administrators_make(app):
    ana, boss, visitor = member(app, "Ana"), member(app, "Boss", "admin"), TestClient(app)
    assert ana.get("/meetings/new").status_code == visitor.get("/meetings/new").status_code == 404
    assert send(ana, "/meetings/new", {**FORM, "day": day()}).status_code == 404
    made = send(boss, "/meetings/new", {**FORM, "day": day()})
    assert made.status_code == 303 and made.headers["location"] == "/meetings/1"
    page = ana.get("/meetings/1").text
    assert "An evening" in page and "Two lines." in page and 'href="/rooms/inn"' in page and "at 20:00" in page and "Change the meeting" not in page
    m = service.get(app.db, 1)
    assert m.starts_at.replace(tzinfo=UTC).astimezone(app.state.nest.timezone).strftime("%Y-%m-%d %H:%M") == f"{day()} 20:00"
    assert (m.ends_at - m.starts_at) == timedelta(minutes=90) and m.by_id == boss.uid
    # a visitor finds nothing, by any road
    assert visitor.get("/meetings/1").status_code == 404 and "An evening" not in visitor.get("/meetings/").text
    assert send(visitor, "/meetings/1/come", {"on": "1"}).status_code == 404
    for path in ("/meetings/1/edit", "/meetings/1/cancel"):
        assert send(ana, path, {**FORM, "day": day()}).status_code == 404
    assert ana.get("/meetings/1/edit").status_code == 404
    assert ana.get("/meetings/99").status_code == ana.get("/meetings/99999999999").status_code == 404


def test_an_audience_nobody_answers_for_is_closed(app):
    """The application names audiences and not who reads them: only the members' are seen, by members."""
    app.state.nest._lookups["meetings.audiences"] = [("club", lambda _key: AUDIENCES)]
    ana, boss, n = member(app, "Ana"), member(app, "Boss", "admin"), meet(app, "chess")
    assert ana.get(f"/meetings/{n}").status_code == boss.get(f"/meetings/{n}").status_code == 404
    assert send(boss, "/meetings/new", {**FORM, "audience": "chess", "day": day()}).status_code == 400

    def broken(_key):
        raise RuntimeError("away")

    app.state.nest._lookups["place.access"] = [("club", broken)]
    assert ana.get(f"/meetings/{meet(app)}").status_code == 404


# --- as the application says --------------------------------------------------------------------------------------


def test_each_sees_and_makes_in_their_part_alone(parts):
    with parts.db.session() as s, s.begin():
        s.add(RolePermission(role="keeper", permission="meetings.manage", granted=True))
    matrix = parts.state.nest.module_state["auth"]["matrix"]
    matrix.load(parts.db)
    ana, ion, kim, boss = member(parts, "Ana"), member(parts, "Ion"), member(parts, "Kim"), member(parts, "Boss", "admin")
    grant(parts.db, kim.uid, "keeper", "club:chess")
    matrix.forget(kim.uid)
    parts.players.add(ana.uid)
    n, common = meet(parts, "chess", title="A game by the river"), meet(parts)
    assert "A game by the river" in ana.get("/meetings/").text and "A game by the river" not in ion.get("/meetings/").text
    for path in (f"/meetings/{n}", f"/meetings/{n}/edit"):
        assert ion.get(path).status_code == 404
    assert send(ion, f"/meetings/{n}/come", {"on": "1"}).status_code == 404 and service.comers(parts.db, [n]) == {}
    # the keeper of a part makes there alone
    form = kim.get("/meetings/new").text
    assert 'name="audience" value="chess"' in form and 'value="members"' not in form
    assert send(kim, "/meetings/new", {**FORM, "day": day()}).status_code == 400
    assert send(kim, "/meetings/new", {**FORM, "audience": "chess", "day": day()}).status_code == 303
    assert kim.get(f"/meetings/{n}/edit").status_code == 200 and kim.get(f"/meetings/{common}/edit").status_code == 404
    assert send(kim, f"/meetings/{common}/cancel").status_code == 404
    assert send(kim, f"/meetings/{n}/edit", {**FORM, "day": day()}).status_code == 400  # nor hands one of theirs to the others
    assert "Chess players" in boss.get("/meetings/new").text
    with parts.db.session() as s:
        rows = [(r.action, r.target, r.scope) for r in s.scalars(select(AuditEntry).where(AuditEntry.action.like("meetings.%"))) if r.outcome == "asked"]
    assert ("meetings.make", "meetings.item", "club:chess") in rows


def test_what_a_visitor_is_told(parts):
    ana, visitor, n = member(parts, "Ana"), TestClient(parts), meet(parts, "open")
    send(ana, f"/meetings/{n}/come", {"on": "1"})
    for page in (visitor.get("/meetings/").text, visitor.get(f"/meetings/{n}").text):
        assert "An evening at the inn" in page and ", at " in page
        assert "Ana" not in page and "Come with a story" not in page and "/rooms/inn" not in page and "<button name=\"on\"" not in page
    said = send(visitor, f"/meetings/{n}/come", {"on": "1"})
    assert said.status_code == 401 and service.comers(parts.db, [n]) == {n: [ana.uid]}


def test_coming_and_not_coming(parts):
    ana, ion, others = member(parts, "Ana"), member(parts, "Ion", language="ro"), [member(parts, x) for x in ("Dan", "Eva", "Gil", "Hana")]
    n = meet(parts)
    assert "I am coming too" in ana.get(f"/meetings/{n}").text
    back = send(ana, f"/meetings/{n}/come", {"on": "1", "next": "/somewhere"})
    assert back.status_code == 303 and back.headers["location"] == f"/somewhere#meet-{n}"
    assert send(ana, f"/meetings/{n}/come", {"on": "1", "next": "//evil.example"}).headers["location"] == f"/meetings/{n}#meet-{n}"
    assert service.comers(parts.db, [n]) == {n: [ana.uid]}
    page = ana.get(f"/meetings/{n}").text
    assert "You are coming too" in page and "Coming:" not in page
    assert "Va veni: Ana" in ion.get(f"/meetings/{n}").text
    for c in others[:3]:
        send(c, f"/meetings/{n}/come", {"on": "1"})
    assert "Vor veni: Ana, Dan, Eva, Gil<" in ion.get(f"/meetings/{n}").text  # never "and 1 more"
    send(others[3], f"/meetings/{n}/come", {"on": "1"})
    assert "Vor veni: Ana, Dan, Eva și încă 2<" in ion.get(f"/meetings/{n}").text
    # a script is told, and shown, the same
    said = send(ion, f"/meetings/{n}/come", {"on": "1"}, headers={"accept": "application/json"}).json()
    assert said["coming"] is True and said["n"] == 5 and "Vii și tu" in said["html"] and "<html" not in said["html"]
    said = send(ion, f"/meetings/{n}/come", {"on": "0"}, headers={"accept": "application/json"}).json()
    assert said["coming"] is False and "Vin și eu" in said["html"] and ion.uid not in service.comers(parts.db, [n])[n]
    # one kept from writing, or who may only read, does not come, and may still take it back
    parts.held[ana.uid] = utcnow() + timedelta(hours=2)
    assert send(ana, f"/meetings/{n}/come", {"on": "0"}).status_code == 303 and ana.uid not in service.comers(parts.db, [n])[n]
    assert send(ana, f"/meetings/{n}/come", {"on": "1"}, headers={"accept": "application/json"}).status_code == 409
    assert ana.uid not in service.comers(parts.db, [n])[n] and "kept from writing" in ana.get(f"/meetings/{n}").text
    parts.silent.add(ion.uid)
    assert send(ion, f"/meetings/{n}/come", {"on": "1"}).status_code == 403
    assert ana.post(f"/meetings/{n}/come", data={"on": "1"}).status_code == 403  # without the form's token


def test_pressed_many_times_at_once(parts):
    ana, n, out = member(parts, "Ana"), meet(parts), []
    ana.get("/healthz")
    token, cookies = ana.cookies["nest_csrf"], dict(ana.cookies.items())

    def press():
        c = TestClient(parts)
        c.cookies.update(cookies)
        out.append(c.post(f"/meetings/{n}/come", data={"csrf_token": token, "on": "1"}, follow_redirects=False).status_code)

    threads = [threading.Thread(target=press) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert out == [303] * 8 and service.comers(parts.db, [n]) == {n: [ana.uid]}


def test_whom_one_blocked_is_neither_named_nor_counted(parts):
    ana, ion, eva, n = member(parts, "Ana"), member(parts, "Ion"), member(parts, "Eva"), meet(parts)
    for c in (ion, eva):
        send(c, f"/meetings/{n}/come", {"on": "1"})
    parts.state.nest._lookups["people.blocked"] = [("a", lambda uid: {ion.uid} if uid == ana.uid else None), ("b", lambda _uid: [])]
    page = ana.get(f"/meetings/{n}").text
    assert "Coming: Eva<" in page and "Ion" not in page
    assert "Coming: Ion<" in eva.get(f"/meetings/{n}").text and "Coming: Eva<" in ion.get(f"/meetings/{n}").text  # nobody is told
    assert send(ana, f"/meetings/{n}/come", {"on": "1"}, headers={"accept": "application/json"}).json()["n"] == 1


def test_words_are_only_words(parts):
    ana, boss = member(parts, "Ana"), member(parts, "<i>Boss", "admin")
    bad = {**FORM, "title_en": "<b>Bold</b> {title}", "words_en": "<script>x</script>", "day": day()}
    at = send(boss, "/meetings/new", bad).headers["location"]
    send(boss, f"{at}/come", {"on": "1"})
    page = ana.get(at).text + ana.get("/meetings/").text
    assert "<b>Bold" not in page and "&lt;b&gt;Bold" in page and "<script>x" not in page and "<i>Boss" not in page
    for place in ("https://evil.example", "//evil.example", "javascript:alert(1)", "/\\evil.example"):
        assert send(boss, "/meetings/new", {**bad, "place": place}).status_code == 400


# --- made, changed, called off --------------------------------------------------------------------------------------


@pytest.mark.parametrize("wrong", [{"title_en": " "}, {"title_en": "x" * 81}, {"words_en": "a\nb\nc"}, {"day": "2020-01-01"}, {"day": "soon"}, {"hour": "25:00"},
                                   {"day": "9999-12-31"}, {"minutes": "5"}, {"minutes": "99999"}, {"minutes": "x"}, {"audience": "nobody"}])  # fmt: skip
def test_what_the_form_refuses_keeps_what_was_written(app, wrong):
    boss = member(app, "Boss", "admin")
    said = send(boss, "/meetings/new", {**FORM, "day": day(), **wrong})
    assert said.status_code == 400 and 'role="alert"' in said.text and "O seară" in said.text
    with app.db.session() as s:
        assert s.scalar(select(func.count()).select_from(Meeting)) == 0


def test_an_hour_the_clocks_leap_over(app):
    asked = SimpleNamespace(app=app)
    with pytest.raises(service.MeetingError, match="no such hour"):
        web._moment(asked, "2027-03-28", "03:30")
    assert web._moment(asked, "2027-03-28", "04:30") == datetime(2027, 3, 28, 1, 30)
    assert web._moment(asked, "2027-01-20", "20:00") == datetime(2027, 1, 20, 18, 0)


def test_changed_and_called_off(parts):
    ana, boss, n = member(parts, "Ana"), member(parts, "Boss", "admin"), meet(parts)
    send(ana, f"/meetings/{n}/come", {"on": "1"})
    form = boss.get(f"/meetings/{n}/edit").text
    assert 'value="An evening at the inn"' in form and 'value="O seară la han"' in form
    assert send(boss, f"/meetings/{n}/edit", {**FORM, "title_en": "A longer evening", "day": day(4)}).status_code == 303
    assert "A longer evening" in ana.get(f"/meetings/{n}").text and service.comers(parts.db, [n]) == {n: [ana.uid]}
    # for others than before: those who said they come are asked again
    assert send(boss, f"/meetings/{n}/edit", {**FORM, "audience": "open", "day": day(4)}).status_code == 303
    assert service.comers(parts.db, [n]) == {}
    send(ana, f"/meetings/{n}/come", {"on": "1"})
    assert send(boss, f"/meetings/{n}/cancel", {"on": "1"}).status_code == 303
    page = ana.get(f"/meetings/{n}").text
    assert "called off" in page and "<button name=\"on\"" not in page and "Called off" in ana.get("/meetings/").text
    assert send(ana, f"/meetings/{n}/come", {"on": "1"}, headers={"accept": "application/json"}).status_code == 409
    [row], count = bell(parts, ana, "ro")
    assert count == 1 and row["kind"] == "meetings.off" and row["href"] == f"/meetings/{n}" and "".join(p["text"] for p in row["parts"]).startswith("Nu se mai ține: ")
    move(parts, n, -0.5)
    assert [r["kind"] for r in bell(parts, ana)[0]] == ["meetings.off"], "not that it has begun"
    look(parts, ana)
    assert bell(parts, ana)[1] == 0
    with parts.db.session() as s, s.begin():
        s.execute(update(Coming).values(seen_at=in_hours(-1)))
    send(boss, f"/meetings/{n}/cancel", {"on": "0"})
    assert [r["kind"] for r in bell(parts, ana)[0]] == ["meetings.start"]
    assert bell(parts, ana)[1] == 1
    # one that is on is changed without touching its hour; one that is over is not
    m = service.get(parts.db, n)
    local = m.starts_at.replace(tzinfo=UTC).astimezone(parts.state.nest.timezone)
    same = {**FORM, "audience": "open", "day": local.strftime("%Y-%m-%d"), "hour": local.strftime("%H:%M")}
    assert send(boss, f"/meetings/{n}/edit", same).status_code == 303 and service.get(parts.db, n).starts_at == m.starts_at
    move(parts, n, -3)
    assert boss.get(f"/meetings/{n}/edit").status_code == 404 and send(boss, f"/meetings/{n}/cancel").status_code == 404
    over = ana.get(f"/meetings/{n}").text
    assert "is over" in over and "<button name=\"on\"" not in over and "You are coming" not in over
    with parts.db.session() as s:
        did = list(s.scalars(select(AuditEntry.action).where(AuditEntry.action.like("meetings.%"), AuditEntry.outcome == "asked").order_by(AuditEntry.id)))
    assert did == ["meetings.change", "meetings.change", "meetings.cancel", "meetings.restore", "meetings.change"]


# --- for another page -----------------------------------------------------------------------------------------------


def test_the_next_one_for_another_page(parts):
    seen = []

    @parts.get("/probe")
    def probe(request: Request):
        ask = parts.state.nest.lookup("meetings.next", request)
        seen.append(SimpleNamespace(any=next_of(request), chess=next_of(request, audience="chess"), all=coming_up(request), asked=ask))
        html = parts.state.nest.templates.from_string('{% with meeting = meetings.next() %}{% include "meetings/_next.html" %}{% endwith %}')
        return HTMLResponse(html.render(parts.state.nest.template_context(request) | {"request": request}))

    ana, visitor = member(parts, "Ana"), TestClient(parts)
    assert ana.get("/probe").text.strip() == "" and seen[-1].any is None
    later, chess = meet(parts, "open", hours=30, title="Later"), meet(parts, "chess", hours=5, title="Chess")
    off = meet(parts, hours=2, title="Off")
    service.cancel(parts.db, off)
    page = ana.get("/probe").text
    assert "Later" in page and "Chess" not in page and f'action="/meetings/{later}/come"' in page and 'name="next" value="/probe"' in page
    assert seen[-1].any["number"] == later == seen[-1].asked["number"] and seen[-1].chess is None and seen[-1].any["state"] == "ahead"
    parts.players.add(ana.uid)
    assert "Chess" in ana.get("/probe").text and [m["number"] for m in seen[-1].all] == [chess, later]
    move(parts, later, -0.5)
    visitor.get("/probe")
    m = seen[-1].any
    assert m["number"] == later and m["state"] == "on" and (m["coming"], m["lines"], m["place"], m["manage"]) == (None, [], "", False)


# --- the bell -------------------------------------------------------------------------------------------------------------


ROW = {"at", "kind", "parts", "href", "new", "where", "by", "quiet"}


def test_the_bell_tells_those_who_come_when_it_begins(parts):
    ana, ion, n = member(parts, "Ana"), member(parts, "Ion"), meet(parts)
    send(ana, f"/meetings/{n}/come", {"on": "1"})
    assert bell(parts, ana) == ([], 0)
    look(parts, ana, in_hours(100))  # a moment not come yet counts as now
    move(parts, n, -0.1)
    rows, count = bell(parts, ana)
    assert count == 1 and len(rows) == 1 and set(rows[0]) == ROW and bell(parts, ion) == ([], 0)
    assert rows[0] | {"at": 0} == {"at": 0, "kind": "meetings.start", "href": f"/meetings/{n}", "new": True, "where": "", "by": None, "quiet": False,
                                   "parts": [{"text": "It has begun: ", "as": ""}, {"text": "An evening at the inn", "as": "title"}]}  # fmt: skip
    assert "".join(p["text"] for p in bell(parts, ana, "ro")[0][0]["parts"]) == "A început: O seară la han"
    look(parts, ana, in_hours(-1))  # looked at before it began
    assert bell(parts, ana)[1] == 1
    look(parts, ana)
    rows, count = bell(parts, ana)
    assert count == 0 and [r["new"] for r in rows] == [False]
    # who comes in late knows; one put off tells again
    send(ion, f"/meetings/{n}/come", {"on": "1"})
    assert bell(parts, ion)[1] == 0
    move(parts, n, 2)
    assert bell(parts, ana) == ([], 0)
    with parts.db.session() as s, s.begin():
        s.execute(update(Coming).values(seen_at=in_hours(-9)))
    move(parts, n, -0.1)
    assert bell(parts, ana)[1] == 1
    # the newest first, no more than asked for, and all counted
    other = meet(parts, hours=0, title="Another")
    move(parts, other, -0.05), service.come(parts.db, other, ana.uid)
    with parts.db.session() as s, s.begin():
        s.execute(update(Coming).values(seen_at=None))
    rows, count = bell(parts, ana, limit=1)
    assert count == 2 and [r["href"] for r in rows] == [f"/meetings/{other}"]


def test_one_called_off_is_told_to_those_who_come_and_may_still_see_it(parts):
    ana, ion = member(parts, "Ana"), member(parts, "Ion")
    parts.players.update({ana.uid, ion.uid})
    n = meet(parts, "chess", hours=5)
    for c in (ana, ion):
        send(c, f"/meetings/{n}/come", {"on": "1"})
    look(parts, ana)
    service.cancel(parts.db, n)
    parts.players.discard(ion.uid)  # nobody said yet that they read less
    assert bell(parts, ana)[1] == 1 and bell(parts, ion) == ([], 0) and bell(parts, member(parts, "Mia")) == ([], 0)
    look(parts, ana)
    rows, count = bell(parts, ana)
    assert count == 0 and [r["new"] for r in rows] == [False]
    # looked at, then held after all: that it begins is told all the same
    service.cancel(parts.db, n, on=False)
    assert bell(parts, ana) == ([], 0)
    move(parts, n, 0.5), service.tidy(parts.db)
    with parts.db.session() as s, s.begin():
        s.execute(update(Coming).values(seen_at=in_hours(-1)))
    move(parts, n, -0.1)
    assert [(r["kind"], r["new"]) for r in bell(parts, ana)[0]] == [("meetings.start", True)]


def test_the_bell_says_nothing_of_what_one_may_no_longer_see(parts):
    ana = member(parts, "Ana")
    parts.players.add(ana.uid)
    n = meet(parts, "chess")
    service.come(parts.db, n, ana.uid)
    move(parts, n, -0.1)
    assert bell(parts, ana)[1] == 1
    parts.players.clear()
    assert bell(parts, ana) == ([], 0) and service.comers(parts.db, [n]) == {n: [ana.uid]}
    common = meet(parts)
    service.come(parts.db, common, ana.uid)
    parts.state.nest.gather("place.changed", ana.uid, strict=True)  # they could not take it back themselves
    assert service.comers(parts.db, [n, common]) == {common: [ana.uid]}
    parts.state.nest.gather("place.changed", None, strict=True)
    assert service.comers(parts.db, [n, common]) == {common: [ana.uid]}


def test_the_day_after(parts):
    ana, n, old = member(parts, "Ana"), meet(parts), meet(parts, title="Old")
    for number in (n, old):
        service.come(parts.db, number, ana.uid)
    move(parts, old, -24.5)
    assert service.tidy(parts.db) == 0 and bell(parts, ana)[1] == 1  # it ended less than a day ago
    move(parts, old, -25.5)
    assert bell(parts, ana) == ([], 0)
    assert service.tidy(parts.db) == 1 and service.comers(parts.db, [n, old]) == {n: [ana.uid]}
    assert service.get(parts.db, old) is not None and ana.get(f"/meetings/{old}").status_code == 200


# --- an account's end -------------------------------------------------------------------------------------------------------


def test_an_account_gone_copied_and_made_one(parts):
    ana, ion = member(parts, "Ana"), member(parts, "Ion")
    a, b = meet(parts), meet(parts, title="Second")
    for n, uid in ((a, ana.uid), (a, ion.uid), (b, ana.uid)):
        service.come(parts.db, n, uid)
    with parts.db.session() as s, s.begin():
        s.execute(update(Meeting).where(Meeting.id == b).values(by_id=ana.uid))
    copy = dict(parts.state.nest.gather_named("account.export", ana.uid))["meetings"]
    assert [m["title"] for m in copy["comes_to"]] == ["An evening at the inn", "Second"] and [m["number"] for m in copy["made"]] == [b]
    assert "Ion" not in str(copy)
    join_accounts(parts.state.nest, parts.db, ana.uid, ion.uid)
    assert service.comers(parts.db, [a, b]) == {a: [ion.uid], b: [ion.uid]} and service.get(parts.db, b).by_id == ion.uid
    parts.state.nest.gather("account.forget", ion.uid, strict=True)
    parts.state.nest.gather("account.forget", ion.uid, strict=True)
    assert service.comers(parts.db, [a, b]) == {} and service.get(parts.db, b).by_id is None


def test_on_postgres(tmp_path):
    """With a server to try (NEST_TEST_POSTGRES_URL; a database of its own is made there): made, come to, told, tidied, joined."""
    given = os.environ.get("NEST_TEST_POSTGRES_URL", "")
    if not given:
        pytest.skip("no Postgres to try (NEST_TEST_POSTGRES_URL)")
    url, own = make_url(given).set(drivername="postgresql+psycopg"), "nest_meetings_try"
    server = create_engine(url, isolation_level="AUTOCOMMIT")

    def drop():
        with server.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS {own} WITH (FORCE)"))

    drop()
    with server.connect() as conn:
        conn.execute(text(f"CREATE DATABASE {own}"))
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP).replace("db-sqlite", "db-postgres"), encoding="utf-8")
    try:
        app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"),
                                        "NEST_CLUB__DB_POSTGRES__URL": url.set(drivername="postgresql", database=own).render_as_string(hide_password=False)})  # fmt: skip
        db = app.db = app.state.nest.bindings.get("nest.db")
        assert db.dialect() == "postgresql"
        test_pressed_many_times_at_once(app)
        ion, eva, n = member(app, "Ion"), member(app, "Eva"), meet(app)
        for c in (ion, eva):
            assert send(c, f"/meetings/{n}/come", {"on": "1"}).status_code == 303
        assert "Coming: Ion<" in eva.get(f"/meetings/{n}").text
        move(app, n, -0.1)
        assert bell(app, ion)[1] == 1
        look(app, ion)
        assert bell(app, ion)[1] == 0 and len(bell(app, ion)[0]) == 1
        join_accounts(app.state.nest, db, ion.uid, eva.uid)
        assert service.comers(db, [n]) == {n: [eva.uid]}
        move(app, n, -26)
        assert service.tidy(db) == 1
        app.state.nest.gather("account.forget", eva.uid, strict=True)
        db.engine().dispose()
    finally:
        drop()
        server.dispose()


def test_the_tables_are_made_and_taken_back(app):
    """The migration says what the models say, and leaves nothing behind."""

    def there():
        with app.db.engine().connect() as c:
            names = {"include_name": lambda n, k, _p: k != "table" or (n.startswith("meetings_") and "alembic" not in n)}
            return compare_metadata(MigrationContext.configure(c, opts=names), Base.metadata)

    assert there() == []
    entry = next(m for m in migrate.discover(app.state.nest.plan) if m.name == "meetings")
    migrate.downgrade(app.db, entry, "base")
    assert {d[0] for d in there()} == {"add_table", "add_index"}


def test_every_text_has_its_romanian():
    home = Path(service.__file__).parent
    source = "".join(f.read_text(encoding="utf-8") for f in [*home.glob("*.py"), *home.glob("templates/*.html"), home / "module.yml"])
    ro = json.loads((home / "locales/ro.json").read_text(encoding="utf-8"))
    said = set(re.findall(r'(?:_|MeetingError|ngettext)\("([^"]+)"', source))
    assert not said - set(ro), said - set(ro)
    unused = {k for k in ro if not k.startswith("@") and k not in source}
    assert not unused, unused
