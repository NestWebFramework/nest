"""Rooms made, renamed, moved, closed and opened again while the site runs (nest_hub.keeping): who reads and writes them by
every road, what is never closed, addresses never given twice, the open pages and the other workers told; and a site that
never does any of it, as before."""

import asyncio
import logging
import re
import textwrap
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from nest_auth.export import copy_of
from nest_auth.models import User
from nest_chat import service as chat
from nest_chat.models import ChatMessage, utcnow
from nest_db import migrate
from nest_hub import RoomError, keeping
from nest_hub.catalogue import Catalogue
from nest_hub.live import Page
from nest_hub.models import HubRead, HubRoom
from nest_hub.rooms import parse
from nest_hub.web import day_said
from sqlalchemy import event, func, inspect, select
from test_hub import APP, client, csrf, kinds, opened, post, say, unread

from nest import create_app
from nest.host import HostError

KEYED = textwrap.dedent(APP).replace("    - title: {ro: Clubul", "    - key: club\n      apart: true\n      title: {ro: Clubul").replace(
    "    - title: Altele\n", "    - key: rest\n      apart: true\n      title: Altele\n").replace(
    "colour: blue, write: staff, read: everyone}", "colour: blue, write: staff, read: everyone, keep: true}") + (
    "        - {slug: office, title: Cancelaria, read: staff, keep: true}\n")  # fmt: skip


def site(tmp_path, text=KEYED, name="club"):
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    (root / "module.yml").write_text(textwrap.dedent(text), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / f"ws-{name}")})


@pytest.fixture(autouse=True)
def _fresh_minute():
    chat._sent.clear()
    yield
    chat._sent.clear()


@pytest.fixture
def app(tmp_path):
    return site(tmp_path)


@pytest.fixture
def nest(app):
    return app.state.nest


@pytest.fixture
def people(app):
    app.state.nest.module_state["hub"]["live"].app = app
    return SimpleNamespace(
        ana=client(app, "ana@example.ro", name="Ana"), ion=client(app, "ion@example.ro", name="Ion"),
        mod=client(app, "mod@example.ro", ("moderator",), "Mod"), guest=client(app),
    )  # fmt: skip


def slugs(nest, key="club"):
    return [r.slug for r in next(s for s in keeping.spaces(nest) if s.key == key).rooms]


def listed(c, path=""):
    return re.findall(r'data-room="([^"]+)"', c.get(f"/discutii/{path}").text)


def refused(code, fn, *args, **more):
    with pytest.raises(RoomError) as e:
        fn(*args, **more)
    assert e.value.code == code
    return e.value


def closed_since(nest, slug, days):
    """As if the room had been closed so many days ago."""
    with nest.bindings.get("nest.db").session() as s, s.begin():
        s.get(HubRoom, slug).closed_at = utcnow() - timedelta(days=days)
    nest.module_state["hub"]["catalogue"].look()


# --- a site that makes none --------------------------------------------------------------------------


def test_a_site_that_changes_nothing_has_its_rooms_as_written_and_asks_the_table_seldom(app, nest, people):
    hub, asked = nest.module_state["hub"], []
    assert [r.slug for s in hub["spaces"] for r in s.rooms] == list(hub["rooms"]) == ["news", "lounge", "help", "office"]
    assert hub["spaces"][0].rooms == hub["catalogue"].written[0].rooms
    event.listen(people.ana.db.engine(), "before_cursor_execute", lambda _c, _u, sql, *_a: asked.append(sql) if "hub_room" in sql else None)
    for _ in range(5):
        say(people.ana, "Bună")
        assert people.ion.get("/discutii/lounge").status_code == 200
    assert asked == []  # it is known: a page or a message asks nothing more
    with people.ana.db.session() as s:
        assert s.scalar(select(func.count()).select_from(HubRoom)) == 0


def test_the_tables_of_a_site_that_runs_already_are_brought_up_with_what_is_in_them(app, nest, people):
    db = people.ana.db
    m = next(x for x in migrate.discover(nest.plan) if x.name == "hub")
    said = say(people.ana, "de dinainte")
    people.ion.get("/discutii/lounge")
    migrate.downgrade(db, m, "hub_0001")
    assert "hub_room" not in inspect(db.engine()).get_table_names() and migrate.pending(db, m)
    migrate.upgrade(db, m)
    assert not migrate.pending(db, m)
    with db.session() as s:
        assert s.get(HubRead, (people.ion.uid, "lounge")).last_read == said["id"]
    room = keeping.make(nest, "club", "Grădina")
    assert room.slug in listed(people.ana) and "de dinainte" in people.ion.get("/discutii/lounge").text


@pytest.mark.parametrize("space, said", [
    ({"key": "Bad Key", "title": "S", "rooms": []}, "key"),
    ({"title": "S", "rooms": [{"slug": "a", "title": "x", "keep": "yes"}]}, "keep"),
])  # fmt: skip
def test_a_key_or_a_keep_written_wrong_stops_the_start(space, said):
    with pytest.raises(HostError, match=said):
        parse([("club", {"spaces": [space]})])
    with pytest.raises(HostError, match="key"):
        parse([("club", {"spaces": [{"key": "a", "title": "S", "rooms": []}, {"key": "a", "title": "T", "rooms": []}]})])


# --- made -------------------------------------------------------------------------------------------


def test_a_room_made_is_as_any_other_for_whoever_reads_its_space(nest, people):
    ana, ion, guest = people.ana, people.ion, people.guest
    ana.get("/discutii/"), ion.get("/discutii/")
    room = keeping.make(nest, "club", {"ro": " Grădina  mare ", "en": "The garden"}, {"ro": "Cum fac…? <b>"})
    assert (room.slug, room.key, room.audience, room.made, room.colour) == ("gradina-mare", "hub.gradina-mare", "space", True, "blue")
    assert room.title == {"ro": "Grădina mare", "en": "The garden"} and slugs(nest) == ["news", "lounge", "gradina-mare"]
    page = ana.get("/discutii/gradina-mare").text
    assert "Grădina mare" in page and "Cum fac…? &lt;b&gt;" in page and "Scrie în Grădina mare…" in page
    assert "The garden" in ana.get("/discutii/gradina-mare", headers={"Accept-Language": "en"}).text
    m = say(ana, "Au înflorit merii", "gradina-mare")
    assert unread(ion, "gradina-mare") == "1"  # new from its first message, for one who had been here before
    assert ion.get("/chat/hub.gradina-mare/messages").json()["messages"][0]["id"] == m["id"]
    assert post(ion, f"gradina-mare/m/{m['id']}", do="report", why="nu").status_code == 200
    assert "merii" in people.mod.get("/discutii/reports").text
    # a visitor is asked to sign in, as for the members' other rooms, and sees nothing of it
    assert "gradina-mare" not in guest.get("/discutii/").text
    assert guest.get("/discutii/gradina-mare", follow_redirects=False).status_code == 303
    assert guest.get("/discutii/gradina-mare/lines").status_code == 404


def test_a_team_s_room_made_is_nowhere_for_the_others(app, nest, people):
    ana, mod = people.ana, people.mod
    room = keeping.make(nest, "club", "Sfatul", audience="team")
    assert room.audience == "team" and slugs(nest) == ["news", "lounge", "sfatul"]
    later = keeping.make(nest, "club", "Poarta")  # one for all stands before the team's
    assert slugs(nest) == ["news", "lounge", "poarta", "sfatul"] and later.audience == "space"
    said = say(mod, "Între noi", "sfatul")
    assert "sfatul" in listed(mod) and "sfatul" not in listed(ana)
    for c in (ana, people.guest):
        front = c.get("/discutii/").text
        assert "Sfatul" not in front and "Între noi" not in front
        for path in ("sfatul", "sfatul/lines", "sfatul?before=9"):
            a, b = (c.get("/discutii/" + p, follow_redirects=False) for p in (path, path.replace("sfatul", "nowhere")))
            assert (a.status_code, a.headers["content-type"]) == (b.status_code, b.headers["content-type"]) and a.status_code == 404
        user = SimpleNamespace(id=c.uid, can=lambda _r: False) if c.uid else None
        ask = SimpleNamespace(app=app, state=SimpleNamespace(user=user), cookies=c.cookies, headers={})
        assert not nest.broker.find("hub.live.sfatul").authorize(ask, "hub.live.sfatul")
    for path, data in (("sfatul", {"body": "x"}), ("sfatul/read", {"upto": 1}), (f"sfatul/m/{said['id']}", {"do": "report"})):
        assert post(ana, path, **data).status_code == 404
    for path in ("/chat/hub.sfatul", "/chat/hub.sfatul/messages"):
        assert ana.get(path).status_code == 404
    assert ana.post("/chat/hub.sfatul", json={"body": "x"}, headers=csrf(ana)).status_code == 404


def test_the_application_says_who_reads_a_room_made_too(nest, people):
    ana, ion, asked = people.ana, people.ion, []

    def access(ask):
        of = nest.lookup("hub.place", ask["place"])
        asked.append((ask["place"], of["space"], of["audience"]))
        reads = of["space"] == "rest" or (ask["user"] is not None and ask["user"].id == ana.uid and of["audience"] == "space")
        return {"read": reads, "write": True, "label": "Ai clubului"}

    nest._lookups["place.access"] = [("club", access)]
    keeping.make(nest, "club", "Grădina")
    keeping.make(nest, "club", "Sfatul", audience="team")
    assert "gradina" in listed(ana) and "sfatul" not in listed(ana) and "gradina" not in listed(ion)
    assert ("hub:gradina", "club", "space") in asked and ("hub:sfatul", "club", "team") in asked
    assert say(ion, "x", "gradina").status_code == 404 == ion.get("/chat/hub.gradina/messages").status_code
    assert say(ana, "x", "gradina")["mine"] and say(ana, "x", "sfatul").status_code == 404
    # closed: nobody writes, whatever the application says
    keeping.close(nest, "gradina")
    assert say(ana, "y", "gradina").status_code == 403 == ana.post("/chat/hub.gradina", json={"body": "y"}, headers=csrf(ana)).status_code
    assert nest.lookup("hub.place", "gradina") == {"space": "club", "audience": "space", "made": True, "closed": True, "gone": False}
    assert nest.lookup("hub.place", "office") == {"space": "rest", "audience": "team", "made": False, "closed": False, "gone": False}
    assert nest.lookup("hub.place", "hub:nowhere") is None


def test_an_address_is_never_given_twice(nest, people):
    make = keeping.make
    assert make(nest, "club", "Blocked").slug == "blocked-2" and make(nest, "club", "Reports!").slug == "reports-2"
    assert make(nest, "club", "Help").slug == "help-2"  # a room of the other space is so called
    assert make(nest, "club", "Грузия").slug == "club"  # no Latin letter in it: by its space
    one = make(nest, "club", "Iarna")
    say(people.ana, "Ninge", "iarna")
    keeping.close(nest, one.slug)
    closed_since(nest, one.slug, 91)
    assert one.slug not in slugs(nest) and make(nest, "club", "Iarna").slug == "iarna-2"
    assert people.ana.get("/discutii/iarna").status_code == 404 and "Ninge" not in people.ana.get("/discutii/iarna-2").text
    # one taken out of the module.yml since: its messages, or what was read of it, are still there
    chat.say(people.ana.db, "hub.vechea", "u1", "Ana", "de demult")
    nest.module_state["hub"]["marks"].write({(people.ana.uid, "citita"): 5})
    assert make(nest, "rest", "Vechea").slug == "vechea-2" and make(nest, "rest", "Citita").slug == "citita-2"


def test_an_address_may_begin_with_what_the_application_says(nest):
    """So that a number after it tells only of a room of the same part, never of one hidden in another."""
    make = keeping.make
    assert make(nest, "club", "Sfatul mic", audience="team", under="club").slug == "club-sfatul-mic"
    assert make(nest, "rest", "Sfatul mic", under="rest").slug == "rest-sfatul-mic"
    assert make(nest, "rest", "Грузия", under="rest").slug == "rest" and len(make(nest, "rest", "a" * 40, under="r" * 60).slug) <= 50


def test_a_name_is_one_line_with_nothing_hidden_in_it(nest):
    tidy = keeping.make(nest, "club", "Sfat\u202eul\u200b \n\t bun\x07", "Vești\u2066 și… ş\u00a0²")
    assert tidy.title == {"ro": "Sfatul bun"} and tidy.about == {"ro": "Vești și… ș ²"}
    piled = keeping.make(nest, "club", "a" + "\u0301" * 30)
    assert len(piled.title["ro"]) <= 3
    for bad in ("", "  ", "\u200b\u2800", "!?", None, {"en": "Only English"}, {"ro": "Bun", "en": "?!"}):
        refused("title", keeping.make, nest, "club", bad)
    e = refused("title_long", keeping.make, nest, "club", "x" * 41)
    assert e.params == {"n": 40} and "40" in str(e)
    refused("about_long", keeping.make, nest, "club", "Bun", {"en": "y" * 101})
    refused("audience", keeping.make, nest, "club", "Bun", audience="everyone")
    for space in ("", "none"):
        refused("no_space", keeping.make, nest, space, "Bun")
    assert keeping.make(nest, "club", {"ro": "Bun", "xx": "z" * 999}).title == {"ro": "Bun"}  # a language the site has not
    with pytest.raises(ValueError):
        keeping.make(nest, "club", "Altul", colour='x" onclick')


def test_two_rooms_of_a_space_are_not_called_the_same(nest):
    refused("same", keeping.make, nest, "club", "salon")
    refused("same", keeping.make, nest, "club", {"ro": "Vești", "en": "NEWS"})
    keeping.make(nest, "club", "Știri")
    refused("same", keeping.make, nest, "club", "stiri")
    assert keeping.make(nest, "rest", "Salon").slug == "salon"  # another space may
    refused("same", keeping.change, nest, "stiri", title="Salon")
    assert keeping.change(nest, "stiri", title="ȘTIRI").title == {"ro": "ȘTIRI"}  # its own


def test_a_space_holds_so_many(nest, monkeypatch):
    monkeypatch.setitem(nest.module_state["hub"], "rooms_most", 3)
    keeping.make(nest, "club", "Trei")
    assert refused("full", keeping.make, nest, "club", "Patru").params == {"n": 3}
    keeping.close(nest, "trei")
    refused("full", keeping.make, nest, "club", "Patru")  # one that may be opened again has its place
    closed_since(nest, "trei", 91)
    assert keeping.make(nest, "club", "Patru").slug == "patru"


def test_the_reasons_are_said_in_both_languages(app, nest):
    ro, en = (nest.catalogs.translator(x).scoped("hub")[0] for x in ("ro", "en"))
    for code, key in RoomError.KEYS.items():
        params = {"n": 40} if "{n}" in key else {}
        assert en(key, **params) == str(RoomError(code, **params)) and ro(key, **params) != en(key, **params), code


# --- changed, moved ---------------------------------------------------------------------------------


def test_a_changed_room_keeps_its_address_and_follows_the_file_in_the_rest(tmp_path, nest, people):
    room = keeping.change(nest, "lounge", title={"ro": "Marele salon", "en": "The great lounge"})
    assert room.slug == "lounge" and room.about == "Despre orice." and not room.made
    page = people.ana.get("/discutii/lounge").text
    assert "Marele salon" in page and "Despre orice." in page
    assert slugs(nest) == ["news", "lounge"]
    # the module.yml says something else of it at the next start: what was not changed here shows
    again = site(tmp_path, KEYED.replace("Despre orice.", "Despre toate.").replace("title: Salon", "title: Salonaș")).state.nest
    now = again.module_state["hub"]["rooms"]["lounge"]
    assert now.title["ro"] == "Marele salon" and now.about == "Despre toate."
    # given as it is written there, it follows it again; and a description may be taken away
    keeping.change(again, "lounge", title=keeping.texts(again, "Salonaș"), about="")
    now = again.module_state["hub"]["rooms"]["lounge"]
    assert now.title == "Salonaș" and now.about == {}
    assert keeping.texts(again, {"ro": "a", "en": "b"}) == {"ro": "a", "en": "b"} and keeping.texts(again, "") == {}
    refused("no_room", keeping.change, again, "nowhere", title="Bun")
    refused("title", keeping.change, again, "lounge", title=" ")


def test_rooms_are_moved_among_those_with_the_same_readers(tmp_path, nest, people):
    keeping.make(nest, "club", "Unu"), keeping.make(nest, "club", "Sfatul", audience="team")
    assert keeping.move(nest, "unu", "up") and slugs(nest) == ["news", "unu", "lounge", "sfatul"]
    assert not keeping.move(nest, "news", "up") and not keeping.move(nest, "lounge", "down") and not keeping.move(nest, "sfatul", "up")
    assert listed(people.mod)[:4] == ["news", "unu", "lounge", "sfatul"]
    may = keeping.may(nest, "unu")
    assert (may.up, may.down, may.close, may.reopen, may.why) == (True, True, True, False, None)
    assert not keeping.may(nest, "news").up and not keeping.may(nest, "sfatul").down
    # over a closed one, which stands last and is not moved
    keeping.close(nest, "unu")
    assert slugs(nest) == ["news", "lounge", "sfatul", "unu"]
    refused("closed", keeping.move, nest, "unu", "up")
    assert keeping.move(nest, "lounge", "up") and slugs(nest)[:2] == ["lounge", "news"]
    keeping.reopen(nest, "unu")
    assert slugs(nest) == ["lounge", "unu", "news", "sfatul"]
    with pytest.raises(ValueError):
        keeping.move(nest, "unu", "left")
    # a room written in the module.yml later stands after the one it is written after
    more = KEYED.replace("        - {slug: lounge,", "        - {slug: later, title: Mai nou}\n        - {slug: lounge,")
    assert slugs(site(tmp_path, more).state.nest) == ["lounge", "unu", "news", "later", "sfatul"]


def test_a_room_of_the_file_called_as_one_made_does_not_take_what_was_said_in_it(tmp_path, nest, people, caplog):
    keeping.make(nest, "club", "Sfatul", audience="team")
    say(people.mod, "Între noi", "sfatul")
    with caplog.at_level(logging.ERROR, "nest.hub"):
        app = site(tmp_path, KEYED.replace("{slug: lounge,", "{slug: sfatul, title: Pentru toți, read: everyone}\n        - {slug: lounge,"))
        assert client(app).get("/discutii/sfatul").status_code == 404
    assert "sfatul" in caplog.text


# --- closed -----------------------------------------------------------------------------------------


def test_a_day_is_said_with_its_month_in_words(app, nest, monkeypatch):
    ro, en = (SimpleNamespace(app=app, state=SimpleNamespace(translator=nest.catalogs.translator(x))) for x in ("ro", "en"))
    monkeypatch.setattr("nest_hub.web.utcnow", lambda: datetime(2026, 12, 31, 22, 30))  # 2027 already, where the site is
    monkeypatch.setitem(nest.module_state["hub"], "limits", lambda: chat.Limits(timezone="Europe/Bucharest"))
    assert (day_said(ro, datetime(2027, 3, 25, 22, 30)), day_said(en, datetime(2027, 3, 25, 22, 30))) == ("26 martie", "26 March")
    assert (day_said(ro, datetime(2026, 5, 1, 12)), day_said(en, datetime(2028, 5, 1, 12))) == ("1 mai 2026", "1 May 2028")


def test_in_a_closed_room_nobody_writes_by_any_road(app, nest, people):
    ana, ion, mod = people.ana, people.ion, people.mod
    keeping.make(nest, "club", "Iarna")
    m = say(ana, "A nins", "iarna")
    keeping.close(nest, "iarna")
    page = ion.get("/discutii/iarna").text
    day = day_said(SimpleNamespace(app=app, state=SimpleNamespace(translator=nest.catalogs.translator("ro"))), utcnow() + timedelta(days=90))
    said = f"Camera e închisă. Rămâne în listă până pe {day}, iar fiecare mesaj se șterge la 90 de zile după ce a fost scris."
    assert "A nins" in page and said in page and "<textarea" not in page and "iarna" in listed(ion)
    row = re.search(r'(?s)<a [^>]*data-room="iarna".*?</a>', page)[0]
    assert '<small class="hub-closed">închisă</small>' in row and page.count("hub-closed") == 1  # said in the list too, not by a paler colour alone
    assert [(x["slug"], x["closed"]) for x in nest.lookup("hub.latest", SimpleNamespace(app=app, cookies={}, state=SimpleNamespace(
        user=SimpleNamespace(id=ion.uid, can=lambda _r: False), translator=nest.catalogs.translator("ro"))))] == [("iarna", True)]  # fmt: skip
    r = say(ion, "Și la noi", "iarna")
    assert r.status_code == 403 and r.json()["error"] == said
    r = post(ion, "iarna", body="Și la noi")
    assert r.status_code == 403 and said in r.text
    assert say(mod, "Nici eu", "iarna").status_code == 403
    assert ion.post("/chat/hub.iarna", json={"body": "x"}, headers=csrf(ion)).status_code == 403
    assert len(ion.get("/discutii/iarna/lines").json()["lines"]) == 1
    # what was said may still be reported and hidden, and read marks move
    assert post(ion, "iarna/read", upto=m["id"]).status_code == 200
    assert post(ion, f"iarna/m/{m['id']}", do="report").status_code == 200
    assert post(mod, f"iarna/m/{m['id']}", do="hide").status_code == 200
    assert ion.get("/discutii/iarna/lines").json()["lines"] == []
    refused("closed", keeping.close, nest, "iarna")
    keeping.reopen(nest, "iarna")
    refused("open", keeping.reopen, nest, "iarna")
    assert say(ion, "Iar e deschis", "iarna")["mine"]


def test_a_room_closed_long_enough_is_gone(app, nest, people, monkeypatch):
    ana = people.ana
    keeping.make(nest, "club", "Iarna")
    say(ana, "A nins", "iarna")
    keeping.close(nest, "iarna")
    closed_since(nest, "iarna", 89)
    assert ana.get("/discutii/iarna").status_code == 200 and "iarna" in slugs(nest)
    monkeypatch.setitem(nest.module_state["hub"], "keep_days", 30)  # the setting in force counts
    assert ana.get("/discutii/iarna").status_code == 404 and "iarna" not in listed(ana) and "A nins" not in ana.get("/discutii/").text
    monkeypatch.undo()
    closed_since(nest, "iarna", 90)
    for path in ("iarna", "iarna/lines", "iarna/m/1"):
        assert ana.get(f"/discutii/{path}").status_code == 404
    assert say(ana, "x", "iarna").status_code == 404 == ana.get("/chat/hub.iarna/messages").status_code
    user = SimpleNamespace(id=ana.uid, can=lambda _r: True)
    ask = SimpleNamespace(app=app, state=SimpleNamespace(user=user), cookies={}, headers={})
    assert not nest.broker.find("hub.live.iarna").authorize(ask, "hub.live.iarna")
    assert "iarna" not in nest.module_state["hub"]["rooms"]
    for act in (keeping.reopen, keeping.close, keeping.may):
        refused("no_room", act, nest, "iarna")
    refused("no_room", keeping.change, nest, "iarna", title="Vara")
    assert nest.lookup("hub.place", "iarna")["gone"]


def test_what_is_never_closed(nest):
    refused("keep", keeping.close, nest, "news")
    refused("last", keeping.close, nest, "help")  # the team's room beside it is no room for the others
    refused("last", keeping.close, nest, "lounge")  # nor is one where only the team writes a room to talk in
    assert keeping.may(nest, "lounge").why.code == "last"
    assert keeping.may(nest, "help").why.code == "last" and keeping.may(nest, "office").why.code == "keep"
    keeping.make(nest, "rest", "Alta")
    keeping.close(nest, "help")  # one of the module.yml may be closed too
    assert "help" in slugs(nest, "rest") and nest.module_state["hub"]["rooms"]["help"].closed_at
    refused("last", keeping.close, nest, "alta")
    keeping.make(nest, "rest", "Sfatul", audience="team")
    refused("last", keeping.close, nest, "alta")
    keeping.close(nest, "sfatul")
    keeping.reopen(nest, "help"), keeping.close(nest, "alta")


def test_of_the_last_two_closed_at_once_one_stays(nest):
    keeping.make(nest, "rest", "Alta")
    ready = threading.Barrier(2)

    def close(slug):
        ready.wait()
        try:
            return keeping.close(nest, slug).slug
        except RoomError as e:
            return e.code

    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(close, ("help", "alta")))
    assert sorted(x == "last" for x in got) == [False, True]


def test_rooms_made_at_once_have_each_its_address(nest):
    ready = threading.Barrier(4)

    def make(space):
        ready.wait()
        try:
            return keeping.make(nest, space, "Piața").slug
        except RoomError as e:
            return e.code

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(make, ("club", "rest", "club", "rest"))) == ["piata", "piata-2", "same", "same"]


# --- told ------------------------------------------------------------------------------------------


def test_the_open_pages_gain_a_room_made_and_lose_one_closed(app, nest, people):
    ana, ion, guest, live = people.ana, people.ion, people.guest, nest.module_state["hub"]["live"]
    there = frozenset(nest.module_state["hub"]["rooms"])
    page, heard = opened(app, ion.uid)
    public, seen = opened(app, None, "news", ("news",))
    page.known = public.known = there
    keeping.make(nest, "club", "Grădina")
    keeping.make(nest, "club", "Sfatul", audience="team")
    assert heard == seen == [] and "gradina" in page.rooms and "sfatul" not in page.rooms and public.rooms == {"news"}
    say(ana, "Bună", "gradina"), say(people.mod, "Între noi", "sfatul")
    assert heard == [("new", "gradina")] and seen == []
    inside, told = opened(app, ion.uid, "gradina", page.rooms)
    inside.known = page.known
    heard.clear()
    keeping.change(nest, "gradina", title="Livada")
    assert told == []
    keeping.close(nest, "gradina")
    assert kinds(told) == ["closed"] and inside not in live.pages  # loaded again, it says so
    assert heard == [] and page in live.pages
    shut, told = opened(app, ion.uid, "gradina", page.rooms)
    shut.known, shut.shut = page.known, True
    closed_since(nest, "gradina", 91)
    live.rooms()
    assert kinds(told) == ["closed"] and heard == [] and "gradina" not in page.rooms
    # a visitor's page of a public room goes the same way
    keeping.make(nest, "club", "Poarta")
    assert public in live.pages
    assert guest.get("/discutii/news").status_code == 200


def test_a_real_connection_knows_what_there_is(app, nest, people):
    keeping.make(nest, "club", "Iarna")
    keeping.close(nest, "iarna")
    with people.ana.db.session() as s:
        ana = s.get(User, people.ana.uid)
    request = SimpleNamespace(app=app, cookies=people.ana.cookies, state=SimpleNamespace(user=ana))

    async def go():
        topic = nest.broker.find("hub.live.iarna")
        page = await topic.connect(request, "hub.live.iarna", lambda e, d: True)
        assert page.shut and page.known == {"news", "lounge", "iarna", "help", "office"} and page.rooms == page.known - {"office"}
        topic.disconnect(page)

    asyncio.run(go())


def test_another_worker_finds_out(tmp_path, app, nest, people, monkeypatch):
    other = create_app(tmp_path / "club", environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws-club")})
    theirs, hub = other.state.nest, other.state.nest.module_state["hub"]
    ana = client(other, "ana@example.ro")
    assert "gradina" not in listed(ana)
    keeping.make(nest, "club", "Grădina")
    # told over nest.pubsub
    hub["live"]._heard({"kind": "rooms", "from": "x"})
    assert "gradina" in listed(ana) and theirs.lookup("hub.place", "gradina")["made"]
    # or by itself, a moment later
    keeping.close(nest, "gradina")
    assert say(ana, "încă", "gradina")["mine"]
    monkeypatch.setattr("nest_hub.EVERY", 0.01)
    _page, heard = opened(other, ana.uid, "gradina", ("gradina",))
    hub["live"].app = other

    async def go():
        often = asyncio.create_task(next(b for b in theirs._background if b.__name__ == "_often")())
        for _ in range(300):
            if "closed" in kinds(heard):
                break
            await asyncio.sleep(0.01)
        often.cancel()

    asyncio.run(go())
    assert "closed" in kinds(heard) and say(ana, "x", "gradina").status_code == 403


def test_an_answer_that_comes_late_does_not_undo_a_newer_one(nest):
    db, late = nest.bindings.get("nest.db"), []

    class Slow:
        """The first look's answer comes after a second look was answered."""

        def session(self):
            s = db.session()
            if not late:
                late.append(True)
                rows = s.scalars(select(HubRoom)).all()
                keeping.make(nest, "club", "Grădina")
                catalogue.look()
                s.scalars = lambda _q: SimpleNamespace(all=lambda: rows)
            return s

    catalogue = Catalogue(Slow(), nest.module_state["hub"]["catalogue"].written, lambda: 90)
    catalogue.look()
    assert "gradina" in catalogue.rooms


def test_a_database_away_leaves_the_rooms_as_they_were_known(nest, caplog):
    catalogue = nest.module_state["hub"]["catalogue"]
    before, db = catalogue.whole, catalogue.db
    catalogue.db = SimpleNamespace(session=lambda: 1 / 0)
    try:
        assert catalogue.look() is before and "lounge" in catalogue.rooms
        with pytest.raises(ZeroDivisionError):  # nothing known yet: no guess of what is closed
            _ = Catalogue(catalogue.db, catalogue.written, lambda: 90).rooms
    finally:
        catalogue.db = db


# --- the names, the last words; what is kept -----------------------------------------------------------


def test_the_last_words_say_which_space_apart_a_room_is_in(tmp_path, app, nest, people):
    keeping.make(nest, "club", "Vorbe"), keeping.make(nest, "rest", {"ro": "Vorbe", "en": "Talk"})
    say(people.ana, "La club", "vorbe"), say(people.ana, "În rest", "vorbe-2")
    page = people.ion.get("/discutii/").text
    assert "<b>Clubul · Vorbe</b>" in page and "<b>Altele · Vorbe</b>" in page
    assert "<title>Altele · Vorbe · Club</title>" in people.ion.get("/discutii/vorbe-2").text
    request = SimpleNamespace(app=app, state=SimpleNamespace(user=None, translator=nest.catalogs.translator("en")))
    say(people.mod, "Veste", "news")
    got = nest.lookup("hub.latest", request)
    assert [(x["title"], x["space"], x["called"]) for x in got] == [("News", "The club", "The club · News")]
    chat.report(people.ana.db, 1, people.ion.uid, "vezi")
    assert "Clubul · Vorbe" in people.mod.get("/discutii/reports").text
    # spaces that are not apart: the room's name alone, as before
    plain = site(tmp_path, APP, "plain")
    ana = client(plain, "ana@example.ro", name="Ana")
    say(ana, "Bună")
    assert "<b>Salon</b>" in ana.get("/discutii/").text


def test_what_is_kept_of_a_room_made_goes_as_of_the_others(app, nest, people):
    ana, ion = people.ana, people.ion
    keeping.make(nest, "club", "Grădina")
    ion.get("/discutii/gradina")
    old, mine = say(ana, "vechi", "gradina"), say(ana, "nou", "gradina")
    with ana.db.session() as s, s.begin():
        s.get(ChatMessage, old["id"]).created_at = utcnow() - timedelta(days=91)
    assert chat.tidy(ana.db, "hub.", 90) == 1
    ana.get("/discutii/gradina"), ion.get("/discutii/gradina")
    parts = dict(nest.gather_named("account.export", ion.uid))
    assert parts["hub"]["read_until_message"]["gradina"] == mine["id"]
    _page, heard = opened(app, ion.uid, "gradina", ("gradina",))
    with ana.db.session() as s, s.begin():  # two accounts made one
        done = nest.module_state["hub"]["marks"].join(s, ion.uid, people.mod.uid)
    done()
    assert nest.module_state["hub"]["marks"].of(people.mod.uid)["gradina"] == mine["id"]
    nest.gather("account.forget", ana.uid)
    assert ("gone", f"[{mine['id']}]") in heard and "gradina" not in nest.module_state["hub"]["marks"].of(ana.uid)
    with ana.db.session() as s:
        assert s.scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.room == "hub.gradina", ChatMessage.body != "")) == 0


def test_the_copy_of_an_account_names_only_the_rooms_it_reads(nest, people):
    """A room's address is made of its name, which those who may not read it do not learn."""
    db, team = people.ana.db, keeping.make(nest, "club", "Lansare în martie", audience="team").slug
    say(people.mod, "Între noi", team)
    people.ana.get("/discutii/"), people.mod.get("/discutii/")  # a first visit notes how far each room had come
    copy = lambda who: copy_of(nest, db, who.uid)["hub"]["read_until_message"]  # noqa: E731
    assert set(copy(people.ana)) == {"news", "lounge", "help"} and copy(people.mod)[team] > 0 and "office" in copy(people.mod)
    with db.session() as s, s.begin():  # no longer of the team; and one barred has theirs, of the members' rooms
        s.get(User, people.mod.uid).roles, s.get(User, people.ana.uid).active = "", False
    assert set(copy(people.mod)) == set(copy(people.ana)) == {"news", "lounge", "help"}


def test_a_page_stays_by_what_its_reader_reads():
    room = SimpleNamespace(closed_at=None)
    page = Page(1, "a", frozenset("ab"), lambda *_x: True, loop=None, known=frozenset("abc"))
    assert page.stays(frozenset("abd"), dict.fromkeys("abcd", room)) and page.rooms == frozenset("abd")  # one made since
    assert not page.stays(frozenset("abcd"), dict.fromkeys("abcd", room))  # let into one there was
    assert not page.stays(frozenset("ab"), dict.fromkeys("abcd", room))  # taken out of one
    assert page.stays(frozenset("ab"), dict.fromkeys("abc", room))  # gone for everyone
    assert not page.stays(frozenset("b"), dict.fromkeys("bc", room))  # its own
    page.room = ""
    assert page.stays(frozenset("b"), dict.fromkeys("bc", room))


def test_the_site_runs_with_its_background_work(app, nest):
    with TestClient(app) as c:
        keeping.make(nest, "club", "Grădina")
        assert c.get("/discutii/news").status_code == 200
