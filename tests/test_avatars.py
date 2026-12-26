"""Members' icons: given by themselves, kept, never the same or alike for two; another at one's own wish or the team's;
shown beside the names in rooms, forum and live messages, and nowhere by an account's number."""

import json
import re
import secrets
import textwrap
import threading
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from nest_auth import icons_beside, remove_account
from nest_auth.audit import entries
from nest_auth.models import User
from nest_auth.sessions import create_user
from nest_avatars import draw, service
from nest_avatars.models import Motif
from nest_forum import service as forum
from nest_forum.web import icons_for
from nest_hub.live import Page
from sqlalchemy import event, func, select, update

from nest import create_app

PASSWORD = "correct horse battery"
APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: avatars, route: /icon}
  - {name: notifications}
  - {name: chat, route: /chat}
  - {name: hub, route: /rooms}
  - {name: forum, route: /forum, config: {public_names: account}}
bind:
  nest.db: {providers: [db-sqlite]}
hub:
  spaces:
    - title: The club
      rooms:
        - {slug: news, title: News, write: everyone, read: everyone}
        - {slug: lounge, title: Lounge}
"""


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


@pytest.fixture
def db(app):
    c = TestClient(app)
    c.get("/healthz")
    return app.state.nest.bindings.get("nest.db")


def member(db, name, roles=()):
    return create_user(db, f"{name.lower()}@example.ro", PASSWORD, roles=roles, name=name).id


def signed_in(app, name):
    c = TestClient(app, headers={"Accept-Language": "en"}, follow_redirects=False)
    c.get("/healthz")
    r = c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": f"{name.lower()}@example.ro", "password": PASSWORD})
    assert r.status_code == 303
    return c


def post(c, path, **data):
    c.get("/healthz")
    return c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **data})


def told(c, r):
    """What the page after this answer says at its top."""
    return c.get(r.headers["location"]).text


def rows(db):
    with db.session() as s:
        return {r.motif: (r.colour, r.user_id) for r in s.scalars(select(Motif))}


class Asked:
    """The statements that name the motifs, while it is open."""

    def __init__(self, db):
        with db.session() as s:
            self.engine = s.get_bind()
        self.said = []

    def _hear(self, _conn, _cursor, statement, *_more):
        if "avatars_" in statement:
            self.said.append(statement)

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._hear)
        return self.said

    def __exit__(self, *_):
        event.remove(self.engine, "before_cursor_execute", self._hear)


# --- the motif ---------------------------------------------------------------------------------


def sewn_cells(motif):
    """The stitches its path draws, each once."""
    out, x, y = [], 0, 0
    for op, args in re.findall(r"([Mmh])([-\d ]+)", draw.path(motif)):
        n = [int(a) for a in args.split()]
        if op == "h":
            out += [(x + i, y) for i in range(n[0])]
            x += n[0]
        else:
            x, y = (n[0], n[1]) if op == "M" else (x + n[0], y + n[1])
    assert len(out) == len(set(out))
    return set(out)


def test_a_motif_is_drawn_whole_and_the_same_in_its_eight_directions():
    for _ in range(50):
        motif = draw.new()
        cells = sewn_cells(motif)
        assert len(cells) == draw.sewn(motif) and len(cells) in draw.FULL
        assert cells == {(10 - x, y) for x, y in cells} == {(y, x) for x, y in cells}
        assert all(0 <= x < 11 and 0 <= y < 11 for x, y in cells)
        assert len(draw.path(motif)) < 420  # small in the page


def test_alike_is_fewer_than_sixteen_stitches_apart():
    motif = draw.new()
    near, cells = set(draw.alike(motif)), sewn_cells(motif)
    assert motif in near and len(near) == 572
    assert all(len(cells ^ sewn_cells(m)) < draw.APART for m in near)
    for _ in range(300):
        other = motif ^ secrets.randbelow(1 << 21)
        assert (other in near) is (len(cells ^ sewn_cells(other)) < draw.APART)


def test_white_is_read_on_every_colour():
    for colour in draw.COLOURS:
        parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        assert 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05) >= 4.5, colour


# --- who is given which ------------------------------------------------------------------------


def test_given_when_first_needed_and_kept(app, db):
    ana, ion = member(db, "Ana"), member(db, "Ion")
    assert rows(db) == {}
    nest = app.state.nest
    first = icons_beside(nest, [ana, ion, 999])
    assert set(first) == {ana, ion} and first[ana] != first[ion]  # (999: no such account)
    with Asked(db) as said:
        assert icons_beside(nest, [ion, ana, ana]) == first
    assert len(said) == 1
    with db.session() as s, s.begin():
        s.execute(update(User).where(User.id == ana).values(name="Altfel"))
    assert icons_beside(nest, [ana])[ana] == first[ana]


def test_never_the_same_nor_alike_in_one_colour(db, monkeypatch):
    ana, ion, dan = (member(db, n) for n in ("Ana", "Ion", "Dan"))
    motif = draw.new()
    close = next(m for m in draw.alike(motif) if m != motif)
    drawn = iter([motif, motif, close, close])
    monkeypatch.setattr(draw, "new", lambda: next(drawn))
    monkeypatch.setattr(service, "UNLIKE", 0)
    colours = iter([3])
    chosen = []

    def choice(free):
        chosen.append(free)
        return next(colours, free[0])

    monkeypatch.setattr(service.secrets, "choice", choice)
    service.icons(db, [ana])
    service.icons(db, [ion])  # the same motif is refused whatever its colour; one like it, only in that colour
    assert rows(db) == {motif: (3, ana), close: (0, ion)}
    assert chosen == [list(range(12)), [c for c in range(12) if c != 3]]
    monkeypatch.setattr(draw, "new", lambda: close)
    assert service.icons(db, [dan]) == {}  # none to be found: they keep the letter, and nothing breaks


def test_told_apart_without_seeing_colours_while_there_is_room(db, monkeypatch):
    """The first draws must be unlike all the others, not only those of the same colour."""
    ids = [member(db, f"C{i}") for i in range(3)]
    motif = draw.new()
    close = next(m for m in draw.alike(motif) if m != motif)
    far = next(m for m in iter(draw.new, None) if m not in draw.alike(motif))
    drawn = iter([motif, close, close, far])
    monkeypatch.setattr(draw, "new", lambda: next(drawn, close))
    service.icons(db, ids[:1])
    service.icons(db, ids[1:2])
    assert set(rows(db)) == {motif, far}
    service.icons(db, ids[2:])  # no room: in another colour, sooner than none
    had = rows(db)
    assert close in had and had[close][0] != had[motif][0]


def test_the_database_refuses_a_motif_to_a_second_member(db):
    from sqlalchemy.exc import IntegrityError

    with db.session() as s, s.begin():
        s.add(Motif(motif=5, colour=1, user_id=1))
    with pytest.raises(IntegrityError), db.session() as s, s.begin():
        s.add(Motif(motif=5, colour=2, user_id=2))


def test_many_at_the_same_moment(db):
    ids = [member(db, f"M{i}") for i in range(12)]
    got, gate = [], threading.Barrier(6)

    def page(n):
        gate.wait()
        got.append(service.icons(db, ids[n:] + ids[:n]))

    threads = [threading.Thread(target=page, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 6 and all(g == got[0] for g in got) and len(got[0]) == 12
    assert len(rows(db)) == 12


def test_tens_of_thousands_fit_and_one_more_is_as_quick(db):
    """As many as 25,000, by the same rule: none is far to seek, the colours are even, and with all of them in the
    database the next one costs a few questions of it, not a reading of them all."""
    taken, tries, most = {}, 0, 25_000
    while len(taken) < most:
        tries += 1
        motif = draw.new()
        near = {taken[m] for m in draw.alike(motif) if m in taken}
        if motif not in taken and len(near) < 12:
            taken[motif] = secrets.choice([c for c in range(12) if c not in near])
    assert tries < 1.2 * most
    count = [list(taken.values()).count(c) for c in range(12)]
    assert max(count) < 1.15 * min(count)
    with db.session() as s, s.begin():
        s.execute(Motif.__table__.insert(), [{"motif": m, "colour": c, "user_id": 10_000 + i, "changes": 0} for i, (m, c) in enumerate(taken.items())])
    ana = member(db, "Ana")
    with Asked(db) as said:
        icon = service.icons(db, [ana])[ana]
    assert icon and len(said) < 12 + service.UNLIKE


# --- another -----------------------------------------------------------------------------------


def test_another_at_ones_own_wish_a_few_a_day(app, db):
    ana = member(db, "Ana")
    c = signed_in(app, "Ana")
    page = c.get("/icon/")
    assert "Another icon</button>" in page.text and page.text.count("<svg") >= 1 and page.headers["cache-control"] == "no-store"
    seen = [icons_beside(app.state.nest, [ana])[ana]]
    for _ in range(3):
        r = post(c, "/icon/another", next="/forum/")
        assert (r.status_code, r.headers["location"]) == (303, "/forum/")
        seen.append(icons_beside(app.state.nest, [ana])[ana])
    assert "You have another icon." in told(c, r)
    assert len({i["path"] for i in seen}) == 4
    r = post(c, "/icon/another", next="https://elsewhere.example/")
    assert r.headers["location"] == "/icon/"
    page = told(c, r)
    assert "enough for today" in page and "Another icon</button>" not in page
    assert icons_beside(app.state.nest, [ana])[ana] == seen[-1]
    held = [m for m, (_c, uid) in rows(db).items() if uid is None]
    assert len(held) == 3
    with db.session() as s, s.begin():  # a day later
        s.execute(update(Motif).where(Motif.user_id == ana).values(changed_on=service.today() - timedelta(days=1)))
    assert service.left(db, ana, 3) == 3


def test_presses_at_the_same_moment_are_counted_one_by_one(db):
    ana = member(db, "Ana")
    said, gate = [], threading.Barrier(6)

    def press():
        gate.wait()
        try:
            service.another(db, ana, 10, 3)
            said.append("given")
        except service.Refused as e:
            said.append(e.why)

    threads = [threading.Thread(target=press) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(said) == ["given"] * 3 + ["often"] * 3


def test_what_was_given_up_is_held_then_let_go(db, monkeypatch):
    ana, ion = member(db, "Ana"), member(db, "Ion")
    service.icons(db, [ana])
    old = next(iter(rows(db)))
    service.another(db, ana, 10)
    real = draw.new
    drawn = iter([old])
    monkeypatch.setattr(draw, "new", lambda: next(drawn, None) or real())
    service.icons(db, [ion])
    assert rows(db)[old][1] is None  # held: not given, though it was drawn
    service.tidy(db, 10)
    assert old in rows(db)
    with db.session() as s, s.begin():
        s.execute(update(Motif).where(Motif.motif == old).values(until=service.today() - timedelta(days=1)))
    service.tidy(db, 10)
    assert old not in rows(db)


def test_nothing_changes_when_there_is_none_to_give(db, monkeypatch):
    ana = member(db, "Ana")
    before = service.icons(db, [ana])
    motif = next(iter(rows(db)))
    monkeypatch.setattr(draw, "new", lambda: motif)
    with pytest.raises(service.Refused):
        service.another(db, ana, 10, 3)
    assert service.icons(db, [ana]) == before and service.left(db, ana, 3) == 3


def test_when_icons_run_out_the_one_held_longest_is_given(db, monkeypatch):
    ana, ion, dan = (member(db, n) for n in ("Ana", "Ion", "Dan"))
    for days in (9, 5, 7):  # Ana's first three, given up; the second would be let go first
        service.another(db, ana, days)
    service.another(db, ana, 8)
    with db.session() as s:
        order = list(s.scalars(select(Motif.motif).where(Motif.user_id.is_(None)).order_by(Motif.until)))
    used = next(m for m, (_c, uid) in rows(db).items() if uid == ana)
    monkeypatch.setattr(draw, "new", lambda: used)  # nothing else can be found
    assert service.icons(db, [ion])[ion]["path"] == draw.path(order[0])
    service.another(db, dan, 8, 3)
    kept = rows(db)
    assert kept[order[0]][1] == ion and kept[order[1]][1] == dan and service.left(db, dan, 3) == 2
    service.another(db, ion, 0)  # never the one just given up, though it is held the shortest
    assert rows(db)[order[0]][1] is None and rows(db)[order[2]][1] == ion
    with db.session() as s:
        assert s.scalar(select(Motif.until).where(Motif.motif == order[2])) is None


def test_kept_from_writing_the_icon_stays(app, db):
    ana = member(db, "Ana")
    app.state.nest._lookups["avatars.stays"] = [("club", lambda uid: uid == ana or None)]
    c = signed_in(app, "Ana")
    before = icons_beside(app.state.nest, [ana])
    assert "while you are kept from writing" in told(c, post(c, "/icon/another"))
    assert "Another icon</button>" not in c.get("/icon/").text
    assert icons_beside(app.state.nest, [ana]) == before


def test_a_visitor_has_none_and_no_address_answers_for_a_number(app, db):
    ana = member(db, "Ana")
    guest = TestClient(app, follow_redirects=False)
    assert guest.get("/icon/", headers={"accept": "text/html"}).status_code in (303, 401)
    assert post(guest, "/icon/another").status_code in (303, 401)
    for path in (f"/icon/{ana}", f"/icon/{ana}.svg", f"/icon/another/{ana}", f"/icon/another?account={ana}"):
        assert guest.get(path).status_code in (404, 405)
    c = signed_in(app, "Ana")
    c.headers.pop("x-csrf-token", None)
    assert c.post("/icon/another").status_code == 403


def test_a_page_drawn_as_the_account_goes_leaves_no_link_to_it(app, db, monkeypatch):
    import nest_avatars

    monkeypatch.setattr(nest_avatars, "AGAIN", 1)
    ana, ion = member(db, "Ana"), member(db, "Ion")
    with TestClient(app):  # (its background work runs)
        service.icons(db, [ion])
        app.state.nest.gather("account.forget", ana)
        service.another(db, ana, 10, 3)  # pressed just then
        remove_account(db, ana)
        until = time.monotonic() + 10
        while time.monotonic() < until and any(uid == ana for _c, uid in rows(db).values()):
            time.sleep(0.05)
        assert [uid for _c, uid in rows(db).values() if uid] == [ion]


def test_the_account_goes_and_its_icon_with_it(app, db):
    ana = member(db, "Ana")
    service.icons(db, [ana])
    nest = app.state.nest
    assert {"icon": service.icons(db, [ana])[ana]} in nest.gather("account.export", ana)
    nest.gather("account.forget", ana)
    service.icons(db, [ana])  # a page drawn just then, before the account itself is gone
    remove_account(db, ana)
    assert service.icons(db, [ana])  # (still that stray one)
    service.tidy(db, 10)
    assert icons_beside(nest, [ana]) == {}
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Motif)) == 2  # held, and nobody's
        assert not s.scalar(select(func.count()).select_from(Motif).where(Motif.user_id.is_not(None)))


# --- the team ----------------------------------------------------------------------------------


def test_the_team_gives_another_and_the_log_keeps_it(app, db):
    ana, _mod, boss = member(db, "Ana"), member(db, "Mod", ("moderator",)), member(db, "Boss", ("admin",))
    before = service.icons(db, [ana, boss])
    assert signed_in(app, "Ana").get("/admin/avatars/").status_code in (303, 403, 404)
    assert post(signed_in(app, "Ana"), "/admin/avatars/", account=ana).status_code in (303, 403, 404)
    mod = signed_in(app, "Mod")
    assert "No member has this name" in mod.get("/admin/avatars/?who=Nimeni").text
    page = mod.get("/admin/avatars/?who=Ana").text
    assert before[ana]["path"] in page and f'name="account" value="{ana}"' in page
    assert post(mod, "/admin/avatars/", account=ana).status_code == 303
    assert post(mod, "/admin/avatars/", account=boss).status_code == 403  # a role the moderator does not have
    assert post(mod, "/admin/avatars/", account=999).status_code == 404
    after = service.icons(db, [ana, boss])
    assert after[ana] != before[ana] and after[boss] == before[boss]
    assert service.left(db, ana, 3) == 3  # not one of theirs
    kept = [e for e in entries(db) if e.action == "avatars.change"]
    assert [(e.target, e.outcome) for e in kept] == [(f"account:{ana}", "asked")]


# --- where it is seen --------------------------------------------------------------------------


def test_in_the_rooms_beside_each_name_asked_once(app, db):
    ids = [member(db, n) for n in ("Ana", "Ion", "Dan")]
    people = [signed_in(app, n) for n in ("Ana", "Ion", "Dan")]
    for c in people:
        c.get("/healthz")
        said = c.post("/rooms/news", data={"body": "Bună!"}, headers={"X-CSRF-Token": c.cookies["nest_csrf"], "Accept": "application/json"}).json()
        c.get("/rooms/news")
    icons = service.icons(db, ids)
    assert said["icon"] == icons[ids[2]]
    live, heard = app.state.nest.module_state["hub"]["live"], []
    assert [p["icon"] for p in live.people()["people"]] == [icons[ids[0]], icons[ids[2]], icons[ids[1]]]  # by name
    loop = type("Now", (), {"call_soon_threadsafe": staticmethod(lambda fn, *args: fn(*args))})()
    page = Page(None, "news", frozenset({"news"}), lambda e, d: heard.append((e, d)), set(), loop)
    live.pages.add(page)
    post(people[1], "/rooms/news", body="Bine!")
    live.pages.discard(page)
    assert [json.loads(d)["icon"] for e, d in heard if e == "said"] == [icons[ids[1]]]  # live, in a public room
    ids.append(ids[1])
    with Asked(db) as asked:
        page = people[0].get("/rooms/news").text
    assert len(asked) == 1
    assert all(page.count(i["path"]) >= 2 for i in icons.values())  # by their words, and among those here
    lines = page.partition('class="hub-lines"')[2].partition("</ol>")[0]
    assert "hub-tone" not in lines
    guest = TestClient(app).get("/rooms/news").text  # a public room: the icon beside the name
    assert icons[ids[0]]["path"] in guest
    lines = people[0].get("/rooms/news/lines", headers={"Accept": "application/json"}).json()["lines"]
    assert [m["icon"] for m in lines] == [icons[i] for i in ids]
    assert not any("id" in m["icon"] or "user" in str(m["icon"]) for m in lines)


def test_in_the_forum_but_not_where_one_plays_a_part(app, db):
    ana = member(db, "Ana")
    icon = service.icons(db, [ana])[ana]["path"]
    b = forum.ensure_board(db, "Public", slug="public")
    t, _p = forum.start_topic(db, b, ana, "Un subiect", "Ceva.")
    address = f"/forum/t/{t.id}/{t.slug}"
    assert icon in TestClient(app).get(address).text
    c = signed_in(app, "Ana")
    with Asked(db) as asked:
        assert icon in c.get(address).text
    assert len(asked) == 1
    assert icon in c.get(f"/forum/u/{ana}").text
    class Scoped:
        scope = "guild:1"

    request = type("R", (), {"app": app, "state": type("S", (), {"user": None})()})()
    assert icons_for(request, Scoped, [ana]) == {}


def test_only_an_icon_reaches_the_page(app):
    class Nest:
        said = None

        def answered(self, _name):
            return True

        def lookup(self, _name, _ids):
            return {1: self.said}

    good, nest = {"box": "0 0 9 9", "colour": "#112233", "path": "M0 0h3"}, Nest()
    nest.said = good | {"more": "x"}
    assert icons_beside(nest, [1]) == {1: good}
    for bad in ({"path": '"/><script>'}, {"colour": "url(x)"}, {"box": "0 0 9"}, {"path": ""}):
        nest.said = good | bad
        assert icons_beside(nest, [1]) == {}
    nest.said = "x"
    assert icons_beside(nest, [1]) == {}


def test_two_accounts_made_one_keep_the_icon_of_the_one_that_stays(db):
    a, b, c = (create_user(db, f"{n}@join.example", PASSWORD, name=f"Join {n}").id for n in "abc")
    had = service.icons(db, [a, b])
    with db.session() as s, s.begin():
        service.join(s, a, b, 180)  # both have one: the kept one's stays, the other's is held for nobody
    assert service.icons(db, [b])[b] == had[b]
    with db.session() as s, s.begin():
        assert s.scalar(select(func.count()).select_from(Motif).where(Motif.user_id == a)) == 0
        assert s.scalar(select(func.count()).select_from(Motif).where(Motif.user_id.is_(None), Motif.until.is_not(None))) >= 1
        service.join(s, b, c, 180)  # the one that stays has none: it goes on with the other's
    assert service.icons(db, [c])[c] == had[b]
