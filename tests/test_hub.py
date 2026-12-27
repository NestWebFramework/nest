"""The hub: rooms over the chat, read by whom they are for; unread marks; live messages that leave
out the blocked and the hidden; who is here; moderation; what is kept and for how long."""

import asyncio
import contextlib
import json
import re
import textwrap
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from nest_auth.models import User
from nest_auth.sessions import create_user
from nest_chat import service as chat
from nest_chat.models import ChatMessage, utcnow
from nest_chat.policy import policy_for
from nest_hub.lines import parts, when
from nest_hub.live import LINGER, Live, Page
from nest_hub.models import HubRead
from nest_hub.rooms import parse
from sqlalchemy import event, func, select

from nest import create_app
from nest.host import HostError

PASSWORD = "correct horse battery"
APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: chat, route: /chat}
  - {name: hub, route: /discutii}
bind:
  nest.db: {providers: [db-sqlite]}
hub:
  spaces:
    - title: {ro: Clubul, en: The club}
      rooms:
        - {slug: news, title: {ro: Noutăți, en: News}, about: Ce e nou., colour: blue, write: staff, read: everyone}
        - {slug: lounge, title: Salon, about: Despre orice.}
    - title: Altele
      rooms:
        - {slug: help, title: Ajutor, colour: green}
"""
SCRIPT = {"Accept": "application/json"}


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


@pytest.fixture(autouse=True)
def _fresh_minute():
    chat._sent.clear()  # who spoke in the last minute: one count for the whole process
    yield
    chat._sent.clear()


def client(app, email=None, roles=(), name=""):
    c = TestClient(app, headers={"Accept-Language": "ro"})
    c.db, c.uid = app.state.nest.bindings.get("nest.db"), None
    c.get("/healthz")
    if email:
        with contextlib.suppress(Exception):
            create_user(c.db, email, PASSWORD, roles=roles, name=name)
        c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": email, "password": PASSWORD})
        with c.db.session() as s:
            c.uid = s.scalar(select(User.id).where(User.email == email))
    return c


@pytest.fixture
def people(app):
    return SimpleNamespace(
        ana=client(app, "ana@example.ro", name="Ana"),
        ion=client(app, "ion@example.ro", name="Ion"),
        mod=client(app, "mod@example.ro", ("moderator",), "Mod"),
        guest=client(app),
    )


def csrf(c):
    c.get("/healthz")
    return {"X-CSRF-Token": c.cookies["nest_csrf"]}


def post(c, path, **data):
    return c.post(f"/discutii/{path}", data=data, headers=csrf(c), follow_redirects=False)


def say(c, body, room="lounge"):
    r = c.post(f"/discutii/{room}", data={"body": body}, headers=csrf(c) | SCRIPT)
    return r.json() if r.status_code == 200 else r


class Now:
    """In place of an event loop: what is sent arrives at once."""

    def call_soon_threadsafe(self, fn, *args):
        fn(*args)


def opened(app, uid, room="lounge", rooms=("news", "lounge", "help"), blocked=(), live=None):
    """An open page, and what it hears."""
    heard = []
    page = Page(uid, room, frozenset(rooms), lambda e, d: heard.append((e, d)) or True, set(blocked), Now())
    (live or app.state.nest.module_state["hub"]["live"]).pages.add(page)
    return page, heard


def kinds(heard):
    return [e for e, _data in heard]


# --- who reads and writes what ---------------------------------------------------------------


def test_a_visitor_reads_the_public_rooms_alone(app, people):
    guest = people.guest
    assert say(people.mod, "Am deschis.", "news")["name"] == "Mod"
    say(people.ana, "Doar între noi")
    front = guest.get("/discutii/")
    assert front.status_code == 200 and "Noutăți" in front.text and "Am deschis." in front.text
    assert "Salon" not in front.text and "Doar între noi" not in front.text
    assert "Sunt aici" not in front.text  # nor who is here
    room = guest.get("/discutii/news")
    assert "Am deschis." in room.text and "<textarea" not in room.text and "/m/" not in room.text
    assert "Aici scrie numai echipa." in room.text and "ca să scrii și tu" not in room.text  # signing in would not do
    r = guest.get("/discutii/lounge", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/cont/login?next=/discutii/lounge"
    assert guest.get("/discutii/lounge/lines").status_code == 404
    assert guest.get("/discutii/news/lines").json()["lines"][0]["parts"] == [{"text": "Am deschis."}]
    assert guest.get("/discutii/none").status_code == 404
    for path in ("news", "lounge", "news/read", "news/m/1"):
        assert post(guest, path, body="x", upto="1", do="report").status_code == 401
    # nor may they follow a members' room live
    assert guest.get("/_nest/events?topic=hub.live.lounge").status_code == 403
    assert guest.get("/_nest/events?topic=hub.live.none").status_code == 403


def test_a_member_writes_where_everyone_may_and_the_team_everywhere(app, people):
    ana, mod = people.ana, people.mod
    assert say(ana, "x", "news").status_code == 403
    assert "Aici scrie numai echipa." in ana.get("/discutii/news").text
    r = post(ana, "lounge", body="Bună <b>seara</b>")
    assert r.status_code == 303 and r.headers["location"] == "/discutii/lounge#last"
    page = ana.get("/discutii/lounge").text
    assert "Bună &lt;b&gt;seara&lt;/b&gt;" in page and "Scrie în Salon…" in page
    assert ana.post("/discutii/lounge", data={"body": "x"}).status_code == 403  # no CSRF token
    said = say(mod, "Bun venit")
    assert said["staff"] and said["mine"] and "speaker" not in said
    assert not ana.get("/discutii/lounge/lines").json()["lines"][0]["staff"]
    # what cannot be sent is said on the page, the text kept
    r = post(ana, "lounge", body="y" * 501)
    assert r.status_code == 400 and "Cel mult 500 de caractere." in r.text and "y" * 501 in r.text
    assert say(ana, "  ").status_code == 400
    # English, by the room's own words
    assert "The club" in ana.get("/discutii/", headers={"Accept-Language": "en"}).text


def test_the_chat_s_own_page_keeps_to_the_hub_s_rules(app, people):
    ana, guest = people.ana, people.guest
    m = say(ana, "vechi")
    with ana.db.session() as s, s.begin():
        s.get(ChatMessage, m["id"]).created_at = utcnow() - timedelta(days=30)
    _page, heard = opened(app, people.ion.uid)
    r = ana.post("/chat/hub.lounge", json={"body": "de acolo"}, headers=csrf(ana))
    assert r.status_code == 200 and kinds(heard) == ["said"]  # heard in the hub too
    assert ana.post("/chat/hub.news", json={"body": "x"}, headers=csrf(ana)).status_code == 403
    assert guest.get("/chat/hub.lounge/messages", follow_redirects=False).status_code in (303, 401)
    assert len(ana.get("/discutii/lounge/lines").json()["lines"]) == 2  # not cut at the chat's 7 days


# --- live ------------------------------------------------------------------------------------


def test_a_message_reaches_each_page_as_its_reader_may_see_it(app, people):
    ana, ion = people.ana, people.ion
    _p, there = opened(app, ion.uid)
    _p, elsewhere = opened(app, ion.uid, room="help")
    _p, listing = opened(app, ion.uid, room="")
    _p, own = opened(app, ana.uid)
    _p, own_list = opened(app, ana.uid, room="")
    _p, guest = opened(app, None, room="news", rooms=("news",))
    blocker, silent = opened(app, people.mod.uid, blocked=(f"u{ana.uid}",))
    say(ana, "<i>Bună</i>")
    assert kinds(there) == ["said"] and elsewhere == listing == [("new", "lounge")]
    line = json.loads(there[0][1])
    assert line["parts"] == [{"text": "<i>Bună</i>"}] and "mine" not in line and "speaker" not in line
    assert json.loads(own[0][1])["mine"] and own_list == [] and guest == []
    assert silent == []


def test_a_block_holds_at_once_in_every_page_and_may_be_taken_back(app, people):
    ana, ion = people.ana, people.ion
    m = say(ana, "Salut")
    _p, heard = opened(app, ion.uid)
    _p, others = opened(app, people.mod.uid)
    assert "Ana" in ion.get(f"/discutii/lounge/m/{m['id']}").text
    assert post(ion, f"lounge/m/{m['id']}", do="block").status_code == 200
    assert kinds(heard) == ["again", "here"] and others == []
    assert ion.get("/discutii/lounge/lines").json()["lines"] == []
    heard.clear()
    say(ana, "Mă auzi?")
    assert heard == [] and kinds(others) == ["said"]
    assert "Mă auzi" not in ion.get("/discutii/").text
    page = ion.get("/discutii/blocked").text
    assert "Ana" in page
    assert post(ion, "blocked", who="x").status_code == 400
    assert post(ion, "blocked", who=ana.uid).status_code == 303
    say(ana, "Acum?")
    assert "said" in kinds(heard) and len(ion.get("/discutii/lounge/lines").json()["lines"]) == 3
    # through the chat's own address as well
    heard.clear()
    ion.post("/chat/block", json={"speaker": f"u{ana.uid}"}, headers=csrf(ion))
    say(ana, "Dar acum?")
    assert "said" not in kinds(heard)


def test_a_hidden_message_goes_from_the_open_pages(app, people):
    ana, ion, mod = people.ana, people.ion, people.mod
    one, two = say(ana, "Urât"), say(ana, "Și mai urât")
    _p, heard = opened(app, ion.uid)
    assert post(ion, f"lounge/m/{one['id']}", do="hide").status_code == 403  # not a moderator
    assert post(mod, f"lounge/m/{one['id']}", do="hide").status_code == 200
    assert heard == [("gone", f"[{one['id']}]")]
    assert ion.get(f"/discutii/lounge/m/{one['id']}").status_code == 404
    # a reported one, judged in the admin panel
    assert "Moderatorii se vor uita" in post(ion, f"lounge/m/{two['id']}", do="report", why="jignește").text
    assert mod.post(f"/admin/chat/{two['id']}", data={"do": "hide"}, headers=csrf(mod)).status_code == 200
    assert heard[-1] == ("gone", f"[{two['id']}]")
    assert ion.get("/discutii/lounge/lines").json()["lines"] == []


def test_a_message_s_menu_belongs_to_its_room(app, people):
    ana, ion, mod = people.ana, people.ion, people.mod
    m = say(ana, "Salut")
    talk = chat.say(ana.db, f"site.talk.u{ana.uid}.u{mod.uid}", f"u{ana.uid}", "Ana", "secret", user_id=ana.uid)
    assert mod.get(f"/discutii/help/m/{m['id']}").status_code == 404
    assert mod.get(f"/discutii/lounge/m/{talk['id']}").status_code == 404
    assert post(mod, f"lounge/m/{talk['id']}", do="hide").status_code == 404
    assert post(ana, f"lounge/m/{m['id']}", do="block").status_code == 400  # one's own
    assert post(ion, f"lounge/m/{m['id']}", do="dance").status_code == 400
    assert 'value="hide"' not in ion.get(f"/discutii/lounge/m/{m['id']}").text


def test_a_muted_member_is_told_until_when(app, people):
    ana, mod = people.ana, people.mod
    m = say(ana, "Bună")
    assert post(mod, f"lounge/m/{m['id']}", do="mute", hours="5").status_code == 400  # not a choice
    assert post(people.ion, f"lounge/m/{m['id']}", do="mute", hours="24").status_code == 403
    assert post(mod, f"lounge/m/{m['id']}", do="mute", hours="24").status_code == 200
    r = say(ana, "Iar eu")
    told = re.search(r"Un moderator te-a oprit din scris până la (\d\d\.\d\d\.\d{4} \d\d:\d\d)\.", r.json()["error"])
    assert r.status_code == 400 and told
    page = ana.get("/discutii/lounge").text
    assert told.group() in page and "<textarea" not in page
    # an administrator is not muted by a moderator, who is told so
    boss = client(app, "boss@example.ro", ("admin",), "Sef")
    n = say(boss, "Eu conduc")
    r = post(mod, f"lounge/m/{n['id']}", do="mute", hours="1")
    assert r.status_code == 403 and "numai un administrator" in r.text


# --- unread ----------------------------------------------------------------------------------


def unread(c, room):
    page = c.get("/discutii/").text
    found = re.search(rf'data-room="{room}".*?<span class="hub-count"[^>]*?( hidden)?>([^<]*)</span>', page, re.S)
    return "" if found.group(1) else found.group(2)


def test_unread_is_counted_from_the_last_read_and_the_line_shows_where(app, people):
    ana, ion = people.ana, people.ion
    say(ana, "Unu")
    assert unread(ion, "lounge") == ""  # a first visit does not begin with all that was said before
    assert "hub-new" not in ion.get("/discutii/lounge").text.split("<template")[0]
    say(ana, "Un ajutor", "help")
    assert unread(ion, "help") == "1" and unread(ana, "help") == ""
    two = say(ana, "Doi")
    say(ana, "Trei")
    assert unread(ion, "lounge") == "2"
    page = ion.get("/discutii/lounge").text
    assert re.search(rf'class="hub-new".*?id="m-{two["id"]}"', page, re.S)
    assert "hub-new" not in ion.get("/discutii/lounge").text.split("<template")[0]
    with ana.db.session() as s, s.begin():
        for n in range(120):
            s.add(ChatMessage(room="hub.lounge", speaker=f"u{ana.uid}", name="Ana", user_id=ana.uid, body=str(n)))
    assert unread(ion, "lounge") == "99+"


def test_marks_are_written_together_and_only_when_they_move(app, people):
    ana, ion, marks = people.ana, people.ion, app.state.nest.module_state["hub"]["marks"]
    m = say(ana, "Unu")
    ion.get("/discutii/lounge")
    wrote = []
    event.listen(
        ana.db.engine(), "before_cursor_execute",
        lambda _c, _u, sql, *_a: wrote.append(sql) if "hub_read" in sql and not sql.startswith("SELECT") else None,
    )  # fmt: skip
    ion.get("/discutii/lounge")
    marks.flush()
    assert wrote == []  # nothing new was read
    for n in range(1, 40):
        assert post(ion, "lounge/read", upto=m["id"] + n).status_code == 200
        assert post(ana, "lounge/read", upto=m["id"] + n).status_code == 200
    assert wrote == [] and marks.of(ion.uid)["lounge"] == m["id"] + 39
    marks.flush()
    assert len(wrote) == 2  # one for each reader
    marks.note(ion.uid, "lounge", 1)
    marks.flush()  # a mark never goes back
    assert marks.of(ion.uid)["lounge"] == m["id"] + 39 and len(wrote) == 2
    for bad in ("", "0", "-1", "x", "9" * 40, "4294967296", "²"):
        assert post(ion, "lounge/read", upto=bad).status_code == 400


# --- who is here -----------------------------------------------------------------------------


def test_who_is_here_is_in_memory_and_passes(app, people, monkeypatch):
    ana, ion, live = people.ana, people.ion, app.state.nest.module_state["hub"]["live"]
    ana.get("/discutii/")
    page = ion.get("/discutii/lounge").text
    assert "Sunt aici" in page and [p["name"] for p in live.people()["people"]] == ["Ana", "Ion"]
    assert [p["name"] for p in live.people({f"u{ana.uid}"})["people"]] == ["Ion"]
    open_page, heard = opened(app, ion.uid)
    now = time.monotonic()
    monkeypatch.setattr("nest_hub.live.time.monotonic", lambda: now + LINGER + 1)
    live.refresh()  # Ion has a page open, Ana has none
    assert list(live.here().values()) == ["Ion"]
    assert [p["name"] for p in json.loads(heard[-1][1])["people"]] == ["Ion"]
    live.close(ion.uid)
    assert live.here() == {} and open_page not in live.pages and heard[-1] == ("closed", "")


class Bus:
    """Two workers' nest.pubsub, in memory."""

    def __init__(self):
        self.ears = []

    async def publish(self, channel, message):
        for q in self.ears:
            q.put_nowait(message)

    async def messages(self, channel):
        q = asyncio.Queue()
        self.ears.append(q)
        while True:
            yield await q.get()


def test_two_workers_tell_each_other():
    async def go():
        bus = Bus()
        one, two = Live(bus, "c"), Live(bus, "c")
        ears = []
        for live in (one, two):
            live.loop = asyncio.get_running_loop()
            ears.append(asyncio.create_task(live.listen()))
        await asyncio.sleep(0)
        _p, near = opened(None, 1, live=one)
        _p, far = opened(None, 2, live=two)
        _p, refused = opened(None, 3, blocked=("u1",), live=two)
        one.seen(1, "Ana")
        one.tell({"kind": "said", "room": "lounge", "speaker": "u1", "line": {"id": 5}})
        await bus.publish("c", "not json")  # does not stop them
        one.tell({"kind": "block", "user_id": 2, "speaker": "u1", "on": True})
        one.tell({"kind": "said", "room": "lounge", "speaker": "u1", "line": {"id": 6}})
        await asyncio.sleep(0.05)
        assert two.here() == {1: "Ana"}
        assert [json.loads(d)["id"] for e, d in near if e == "said"] == [5, 6]  # each once
        assert [json.loads(d)["id"] for e, d in far if e == "said"] == [5]
        assert refused == []
        for t in ears:
            t.cancel()

    asyncio.run(go())


def test_a_real_connection_joins_and_leaves(app, people):
    live, topic = app.state.nest.module_state["hub"]["live"], app.state.nest.broker.find("hub.live.lounge")
    with people.ana.db.session() as s:
        ana = s.get(User, people.ana.uid)
    request = SimpleNamespace(app=app, cookies=people.ana.cookies, state=SimpleNamespace(user=ana))

    async def go():
        heard = []
        page = await topic.connect(request, "hub.live.lounge", lambda e, d: heard.append(e))
        await asyncio.sleep(0)
        assert page in live.pages and heard == ["here", "ready"] and page.rooms == {"news", "lounge", "help"}
        topic.disconnect(page)
        assert page not in live.pages

    asyncio.run(go())


def follow(app, c, heard):
    with c.db.session() as s:
        user = s.get(User, c.uid)
    request = SimpleNamespace(app=app, cookies=dict(c.cookies), state=SimpleNamespace(user=user))
    topic = app.state.nest.broker.find("hub.live.lounge")
    return topic.connect(request, "hub.live.lounge", lambda e, d: heard.append(e))


def test_a_page_whose_sign_in_has_ended_hears_nothing_more(app, people, monkeypatch):
    monkeypatch.setattr("nest_hub.EVERY", 0.01)
    live = app.state.nest.module_state["hub"]["live"]
    ion_too = client(app, "ion@example.ro")  # another browser of his

    async def go():
        out, stays = [], []
        page, other = await follow(app, people.ion, out), await follow(app, ion_too, stays)
        await asyncio.to_thread(people.ion.post, "/cont/logout", headers=csrf(people.ion))
        often = asyncio.create_task(next(b for b in app.state.nest._background if b.__name__ == "_often")())
        for _ in range(300):
            if page not in live.pages:
                break
            await asyncio.sleep(0.01)
        often.cancel()
        await asyncio.sleep(0)
        assert page not in live.pages and out[-1] == "closed"
        assert other in live.pages and "closed" not in stays
        live.pages.discard(other)

    asyncio.run(go())


def test_a_member_s_live_pages_are_so_many(app, people, monkeypatch):
    monkeypatch.setattr("nest_hub.live.PAGES", 2)
    live = app.state.nest.module_state["hub"]["live"]

    async def go():
        pages = [await follow(app, people.ana, []) for _ in range(3)]
        assert pages[2] is None and all(p in live.pages for p in pages[:2])
        for p in pages[:2]:
            live.pages.discard(p)

    asyncio.run(go())


# --- what is kept ----------------------------------------------------------------------------


def test_the_rooms_keep_ninety_days_and_an_account_takes_its_words_with_it(app, people):
    ana, ion = people.ana, people.ion
    old, kept = say(ana, "vechi"), say(ion, "al lui Ion")
    say(ana, "nou", "help")
    talk = chat.say(ana.db, f"site.talk.u{ana.uid}.u{ion.uid}", f"u{ana.uid}", "Ana", "între noi", user_id=ana.uid)
    with ana.db.session() as s, s.begin():
        for i in (old["id"], talk["id"]):
            s.get(ChatMessage, i).created_at = utcnow() - timedelta(days=91)
    assert chat.tidy(ana.db, "hub.", 90) == 1
    ion.get("/discutii/lounge"), ana.get("/discutii/lounge")
    mine = say(ana, "de șters")
    _p, heard = opened(app, ion.uid)
    app.state.nest.gather("account.forget", ana.uid)
    assert ("gone", f"[{mine['id']}]") in heard
    with ana.db.session() as s:
        left = set(s.scalars(select(ChatMessage.id)))
        last = s.get(ChatMessage, mine["id"])  # the last number given stays, with nothing in it: none is given again
        assert (last.body, last.name, last.speaker, last.user_id) == ("", "", "", None) and last.gone_at
        assert left == {kept["id"], talk["id"], mine["id"]}  # the talk between two is not the hub's
        assert s.scalar(select(func.count()).select_from(HubRead).where(HubRead.user_id == ana.uid)) == 0


def test_the_latest_line_of_each_room_for_a_home_page(app, people):
    nest = app.state.nest
    say(people.mod, "Noutatea", "news")
    say(people.ana, "lung " * 60)

    def ask(c):
        with c.db.session() as s:
            user = s.get(User, c.uid) if c.uid else None
        request = SimpleNamespace(app=app, state=SimpleNamespace(user=user, translator=nest.catalogs.translator("en")))
        return nest.lookup("hub.latest", request)

    assert [x["title"] for x in ask(people.guest)] == ["News"]
    got = ask(people.ion)
    assert [x["slug"] for x in got] == ["lounge", "news"] and got[0]["href"] == "/discutii/lounge"
    assert len(got[0]["text"]) <= 160 and got[0]["text"].endswith("…")


# --- small parts -----------------------------------------------------------------------------


def test_addresses_in_a_message_and_the_application_s_cards(app, people):
    assert parts("Vezi https://a.ro/x?y=1, apoi (http://b.ro).") == [
        {"text": "Vezi "}, {"text": "https://a.ro/x?y=1", "href": "https://a.ro/x?y=1"},
        {"text": ", apoi ("}, {"text": "http://b.ro", "href": "http://b.ro"}, {"text": ")."},
    ]  # fmt: skip
    for plain in ("javascript:alert(1)", "https://", "http://[x", "data:text/html,x"):
        assert parts(plain) == [{"text": plain}]
    known = {"https://a.ro/x": {"title": "Pagina <X>", "note": "din ghid", "colour": 'bad" onclick'}}
    app.state.nest._lookups["hub.card"] = [("club", lambda said: known.get(said["url"]) if said["room"] == "lounge" else None)]
    m = say(people.ana, 'https://a.ro/x https://c.ro/"><script>')
    assert m["cards"] == [{"href": "https://a.ro/x", "title": "Pagina <X>", "note": "din ghid", "colour": "slate"}]
    page = people.ana.get("/discutii/lounge").text
    assert "Pagina &lt;X&gt;" in page and "<script>" not in page and 'rel="nofollow ugc noopener"' in page


def test_a_time_is_the_hour_today_and_the_day_before():
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("Europe/Bucharest")
    assert re.fullmatch(r"\d\d:\d\d", when(utcnow().isoformat() + "Z", zone))
    assert when("2020-07-01T21:30:00Z", zone) == "02.07.2020 00:30"


@pytest.mark.parametrize(
    "room, said",
    [
        ({"slug": "Bad Slug", "title": "x"}, "slug"),
        ({"slug": "blocked", "title": "x"}, "slug"),
        ({"slug": "a"}, "title"),
        ({"slug": "a", "title": "x", "read": "member"}, "read"),
        ({"slug": "a", "title": "x", "raed": "members"}, "raed"),
        ({"slug": "a", "title": "x", "colour": "red; x"}, "colour"),
    ],
)
def test_a_room_written_wrong_stops_the_start(room, said):
    with pytest.raises(HostError, match=said):
        parse([("club", {"spaces": [{"title": "S", "rooms": [room]}]})])


def test_beside_a_room_of_a_space_apart_the_other_spaces_apart_are_not_listed(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    more = "    - {title: Alta, apart: true, rooms: [{slug: alta, title: Alta}]}\n"
    text = APP.replace("title: Altele\n", "title: Altele\n      apart: true\n") + more
    (root / "module.yml").write_text(textwrap.dedent(text), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    ana = client(app, "ana@example.ro", name="Ana")

    def listed(path):
        return re.findall(r'data-room="([^"]+)"', ana.get(f"/discutii/{path}").text)

    assert listed("") == listed("lounge") == ["news", "lounge", "help", "alta"]
    assert listed("help") == ["news", "lounge", "help"] and listed("alta") == ["news", "lounge", "alta"]


def test_the_chat_needs_no_address_of_its_own_and_a_site_says_where_one_signs_in(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    text = APP.replace("{name: chat, route: /chat}", "{name: chat}")
    text = text.replace("route: /discutii}", "route: /discutii, config: {sign_in: /intra}}")
    (root / "module.yml").write_text(textwrap.dedent(text), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app) as c:  # its background work starts and stops
        assert c.get("/chat/hub.news").status_code == 404
        assert c.get("/discutii/lounge", follow_redirects=False).headers["location"] == "/intra?next=/discutii/lounge"
        assert 'href="/intra?next=/discutii/news"' in c.get("/discutii/news").text


def test_what_one_wrote_goes_under_the_name_one_has_now(app, people):
    m = say(people.ana, "Am scris cu numele vechi")
    with people.ana.db.session() as s, s.begin():
        s.get(User, people.ana.uid).name = "Anica"
    assert [x["name"] for x in people.ion.get("/discutii/lounge/lines").json()["lines"]] == ["Anica"]
    for page in ("", "lounge", f"lounge/m/{m['id']}"):
        text = people.ion.get(f"/discutii/{page}").text
        assert "Anica" in text and not re.search(r"\bAna\b", text.partition("<main")[2].partition("hub-here")[0]), page


# --- the team's own room; marks beside names -------------------------------------------------


@pytest.fixture
def staffed(tmp_path):
    root = tmp_path / "echipa"
    root.mkdir()
    text = textwrap.dedent(APP) + "        - {slug: office, title: Cancelaria, about: Doar noi., read: staff}\n"
    (root / "module.yml").write_text(text, encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


def test_the_team_s_room_is_nowhere_for_the_others(staffed):
    app = staffed
    ana, mod, guest = client(app, "ana@example.ro", name="Ana"), client(app, "mod@example.ro", ("moderator",), "Mod"), client(app)
    client(app, "ed@example.ro", ("editor",), "Ed").get("/discutii/office").raise_for_status()
    said = say(mod, "Între noi", "office")
    assert said["name"] == "Mod" and "Între noi" in mod.get("/discutii/office").text
    assert "Cancelaria" in mod.get("/discutii/").text and "Între noi" in mod.get("/discutii/").text
    for c in (ana, guest):
        front = c.get("/discutii/").text
        assert "Cancelaria" not in front and "office" not in front and "Între noi" not in front
        for path in ("{}", "{}/lines", "{}?before=9"):
            a, b = (c.get("/discutii/" + path.format(s), follow_redirects=False) for s in ("office", "nowhere"))
            assert a.status_code == b.status_code == 404
            assert "Cancelaria" not in a.text and a.headers["content-type"] == b.headers["content-type"]
        hear = app.state.nest.broker.find("hub.live.office")
        assert not hear.authorize(SimpleNamespace(app=app, state=SimpleNamespace(user=None), cookies=c.cookies, headers={}), "hub.live.office")
    for path, data in (("office", {"body": "x"}), ("office/read", {"upto": 1}), (f"office/m/{said['id']}", {"do": "report"})):
        assert post(ana, path, **data).status_code == 404 == post(ana, path.replace("office", "nowhere"), **data).status_code
    assert ana.get(f"/discutii/office/m/{said['id']}").status_code == 404
    assert ana.get("/chat/hub.office/messages").status_code == 404 and ana.get("/chat/hub.office").status_code == 404
    _page, heard = opened(app, ana.uid, rooms=("news", "lounge", "help"))
    say(mod, "Încă ceva", "office")
    assert heard == []


def test_a_visitor_is_not_told_of_rooms_that_are_only_the_team_s(tmp_path):
    root = tmp_path / "x"
    root.mkdir()
    head = textwrap.dedent(APP).split("hub:\n")[0]
    (root / "module.yml").write_text(
        head + "hub: {spaces: [{title: T, rooms: [{slug: a, title: A, read: everyone}, {slug: b, title: B, read: staff}]}]}\n", encoding="utf-8")  # fmt: skip
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    assert "hub-enter" not in client(app).get("/discutii/").text


def test_reports_from_the_team_s_room_are_for_those_who_read_it(staffed):
    app = staffed
    mod, boss = client(app, "mod@example.ro", ("moderator",), "Mod"), client(app, "sef@example.ro", ("admin",), "Șef")
    said = say(boss, "Cuvânt greu", "office")
    chat.report(mod.db, said["id"], mod.uid, "vezi")
    assert "Cuvânt greu" in mod.get("/admin/chat/").text
    room = app.state.nest.module_state["hub"]["rooms"]
    kept = room["office"]
    try:  # as for a moderator whose role reads no such room
        policy = policy_for("hub.office")
        judges, type(policy).judges = type(policy).judges, lambda self, request, key: key != "hub.office"
        assert "Cuvânt greu" not in mod.get("/admin/chat/").text
        r = mod.post(f"/admin/chat/{said['id']}", data={"do": "hide"}, headers=csrf(mod), follow_redirects=False)
        assert r.status_code == 404 and chat.message(mod.db, kept.key, said["id"]) is not None
        assert mod.post(f"/chat/mute/{said['id']}", json={"hours": 1}, headers=csrf(mod)).status_code == 404
        assert chat.waiting(mod.db, lambda key: key != "hub.office") == 0 and chat.waiting(mod.db) == 1
    finally:
        type(policy).judges = judges


def test_a_role_taken_away_closes_the_team_s_open_room(staffed, monkeypatch):
    from nest_auth.sessions import users_by_ids

    app = staffed
    mod = client(app, "mod@example.ro", ("moderator",), "Mod")
    hub = app.state.nest.module_state["hub"]
    hub["live"].app = app
    close_gone = next(
        c.cell_contents for fn in app.state.nest._background if fn.__name__ == "_often"
        for c in fn.__closure__ if getattr(c.cell_contents, "__name__", "") == "close_gone")  # fmt: skip
    _page, heard = opened(app, mod.uid, "office", ("news", "lounge", "help", "office"))
    close_gone()
    assert "closed" not in kinds(heard)
    with mod.db.session() as s, s.begin():
        s.get(User, mod.uid).roles = ""
    assert not users_by_ids(mod.db, [mod.uid])[mod.uid].roles
    close_gone()
    assert "closed" in kinds(heard)


def test_marks_beside_names_are_asked_for_once(app, people):
    asked = []

    def marks(ids):
        asked.append(ids)
        return {people.ana.uid: [{"text": {"ro": "Joacă șah", "en": "Plays chess"}, "colour": "blue"}, {"text": "<b>", "colour": "x y"}]}

    app.state.nest._lookups.setdefault("people.marks", []).append(("test", marks))
    for n in range(3):
        say(people.ana, f"Unu {n}")
        say(people.ion, f"Doi {n}")
    asked.clear()
    page = people.ion.get("/discutii/lounge").text
    assert asked == [sorted([people.ana.uid, people.ion.uid])]
    assert page.count('aria-label="Joacă șah"') == 3 and "hub-c-blue" in page
    assert 'aria-label="&lt;b&gt;"' in page and "hub-c-x y" not in page
    _page, heard = opened(app, people.ion.uid)
    assert say(people.ana, "Trei")["marks"][0] == {"text": {"ro": "Joacă șah", "en": "Plays chess"}, "colour": "blue"}
    assert json.loads(heard[-1][1])["marks"][0]["colour"] == "blue"
    app.state.nest._lookups["people.marks"][:] = [("test", lambda ids: 1 / 0)]
    assert people.ion.get("/discutii/lounge").status_code == 200  # an answer that fails takes nothing down
