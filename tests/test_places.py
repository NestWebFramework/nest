"""One question for who may read, write and judge in a place (place.access): the hub and the forum
ask it for every road to a room or a board; what one may not read is not there at all."""

import asyncio
import contextlib
import textwrap
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from nest_auth import Place, place_access, place_wider
from nest_auth.models import AuditEntry, User
from nest_auth.permissions import grant
from nest_auth.sessions import create_user
from nest_chat import service as chat
from nest_forum import community, moderation, notify
from nest_forum import service as forum
from nest_forum.finding import search
from nest_forum.models import Board, Poll, utcnow
from nest_hub.live import Page
from sqlalchemy import select

from nest import create_app

PASSWORD = "correct horse battery"
APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /auth}
  - {name: htmx, route: /htmx}
  - {name: chat, route: /chat}
  - {name: hub, route: /rooms}
  - {name: forum, route: /forum, config: {public_names: account}}
bind:
  nest.db: {providers: [db-sqlite]}
hub:
  spaces:
    - title: All
      rooms: [{slug: news, title: News, write: staff}, {slug: lounge, title: Lounge}, {slug: chess, title: Chess room}, {slug: lost, title: Lost}]
"""
# who reads each place; chess: those in CHESS
LEVELS = {"hub:news": "open", "hub:lounge": "members", "hub:chess": "chess",
          "forum:history": "open", "forum:tavern": "members", "forum:chess-problems": "chess"}
WIDE = {"open": 0, "members": 1, "chess": 2}


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    app.players, nest = set(), app.state.nest

    def said(ask):
        user, level = ask["user"], LEVELS.get(ask["place"])
        if level is None:
            return None
        scope = "club:chess" if level == "chess" else ""
        judge = user is not None and user.can_in(scope, "chat.moderate")
        read = judge or level == "open" or (user is not None and (level == "members" or user.id in app.players))
        return {"read": read, "write": user is not None and (ask["place"] != "hub:news" or judge), "judge": judge,
                "kind": level, "label": {"en": f"Read by {level}", "ro": "x"}, "open": level == "open", "scope": scope,
                "note": "Anyone may read it." if level == "open" else ""}

    nest._lookups["place.access"] = [("club", said)]
    nest._lookups["place.wider"] = [("club", lambda q: WIDE[LEVELS[q["to"]]] < WIDE[LEVELS[q["from"]]])]
    app.db = nest.bindings.get("nest.db")
    chat._sent.clear()
    with TestClient(app):
        app.boards = {s: forum.ensure_board(app.db, s.title(), slug=s) for s in ("history", "tavern", "chess-problems", "unsaid")}
        yield app


def client(app, email=None, roles=(), name=""):
    c = TestClient(app, headers={"Accept-Language": "en"})
    c.get("/healthz")
    c.uid = None
    if email:
        with contextlib.suppress(Exception):
            create_user(app.db, email, PASSWORD, roles=roles, name=name)
        c.post("/auth/login", data={"csrf_token": c.cookies["nest_csrf"], "email": email, "password": PASSWORD})
        with app.db.session() as s:
            c.uid = s.scalar(select(User.id).where(User.email == email))
    return c


@pytest.fixture
def people(app):
    p = SimpleNamespace(ana=client(app, "ana@example.ro", name="Ana"), ion=client(app, "ion@example.ro", name="Ion"),
                        boss=client(app, "boss@example.ro", ("moderator",), "Boss"),
                        keeper=client(app, "keeper@example.ro", name="Keeper"), guest=client(app))
    grant(app.db, p.keeper.uid, "moderator", "club:chess")
    app.state.nest.module_state["auth"]["matrix"].forget(p.keeper.uid)  # (else read again within the minute)
    app.players.add(p.ana.uid)
    return p


def post(c, path, **data):
    return c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **data}, follow_redirects=False)


# --- the question itself ---------------------------------------------------------------------


def nest_of(fn=None, wider=None):
    said = {"place.access": fn, "place.wider": wider}
    return SimpleNamespace(answered=lambda n: said[n] is not None, lookup=lambda n, key: said[n](key))


def test_a_place_nobody_answers_for_is_closed_and_no_answers_leave_the_modules_rules():
    user = SimpleNamespace(id=7)
    assert place_access(nest_of(), user, "hub:x") is None
    assert place_access(nest_of(lambda _a: None), user, "hub:x") == Place()
    assert place_access(nest_of(lambda _a: 1 / 0), user, "hub:x") == Place()
    # one that may not read learns nothing else either, and a visitor neither writes nor judges
    assert place_access(nest_of(lambda _a: {"write": True, "judge": True, "label": "Team"}), user, "hub:x") == Place()
    seen = place_access(nest_of(lambda _a: {"read": True, "write": True, "judge": True}), None, "hub:x")
    assert seen == Place(read=True)
    # asked once a request, for each member
    asked, memo = [], {}
    nest = nest_of(lambda a: asked.append(a["user"]) or {"read": True})
    for who in (user, user, None):
        place_access(nest, who, "hub:x", memo)
    assert asked == [user, None]


def test_what_is_written_never_moves_where_more_may_read_it():
    assert place_wider(nest_of(), "a", "b") is False
    assert place_wider(nest_of(lambda _a: {}), "a", "a") is False
    assert place_wider(nest_of(lambda _a: {}, lambda _q: 1 / 0), "a", "b") is True
    assert place_wider(nest_of(lambda _a: {}, lambda _q: False), "a", "b") is False


# --- the rooms -------------------------------------------------------------------------------


def test_a_room_one_may_not_read_is_not_there(app, people):
    post(people.ana, "/rooms/chess", body="the secret opening")
    for c in (people.guest, people.ion):
        for path in ("/rooms/chess", "/rooms/chess/lines", "/rooms/chess/m/1", "/rooms/lost"):
            r = c.get(path, follow_redirects=False)
            assert r.status_code == 404 or (c is people.guest and "/m/" in path), path
            assert "Chess" not in r.text
        page = c.get("/rooms/").text
        assert "Chess room" not in page and "secret" not in page
    assert people.guest.get("/rooms/lounge", follow_redirects=False).status_code == 404
    assert post(people.ion, "/rooms/chess", body="x").status_code == 404
    assert people.ion.get("/chat/hub.chess/messages").status_code == 404
    assert "the secret opening" in people.ana.get("/rooms/chess").text
    # a visitor reads the open room, with who reads it and no list of who is here
    news = people.guest.get("/rooms/news").text
    assert "Read by open" in news and "hub-here" not in news
    # and one who writes there is told that anyone may read it
    assert "Anyone may read it." in people.boss.get("/rooms/news").text


def test_a_part_of_the_site_has_its_own_keepers(app, people):
    post(people.ana, "/rooms/chess", body="rude")
    post(people.ana, "/rooms/lounge", body="rude too")
    with app.db.session():
        ids = {r: chat.history(app.db, f"hub.{r}")[0]["id"] for r in ("chess", "lounge")}
    post(people.ion, f"/rooms/lounge/m/{ids['lounge']}", do="report", why="bad words")
    post(people.keeper, f"/rooms/chess/m/{ids['chess']}", do="report", why="worse words")
    assert people.ana.get("/rooms/reports").status_code == 404
    seen, all_ = people.keeper.get("/rooms/reports").text, people.boss.get("/rooms/reports").text
    assert "worse words" in seen and "bad words" not in seen
    assert "worse words" in all_ and "bad words" in all_
    assert post(people.keeper, "/rooms/reports", hide=ids["lounge"]).status_code == 404
    assert post(people.keeper, f"/rooms/lounge/m/{ids['lounge']}", do="hide").status_code == 403
    # a mute given in one part holds there alone
    r = post(people.keeper, f"/rooms/chess/m/{ids['chess']}", do="mute", hours=24, why="calm down")
    assert r.status_code == 200 and "can no longer write" in r.text
    assert "A moderator has kept you" in people.ana.get("/rooms/chess").text
    assert post(people.ana, "/rooms/chess", body="again").status_code == 400
    assert people.ana.post("/chat/hub.chess", json={"body": "x"}, headers={"X-CSRF-Token": people.ana.cookies["nest_csrf"]}).status_code == 403
    assert post(people.ana, "/rooms/lounge", body="elsewhere").status_code == 303
    assert "calm down" in people.keeper.get("/rooms/reports").text
    with app.db.session() as s:
        assert s.scalar(select(AuditEntry.scope).where(AuditEntry.action == "chat.mute")) == "club:chess"
    assert post(people.keeper, "/rooms/reports", who=people.ana.uid, scope="").status_code == 403
    assert post(people.keeper, "/rooms/reports", who=people.ana.uid, scope="club:chess").status_code == 303
    assert post(people.ana, "/rooms/chess", body="again").status_code == 303
    assert post(people.keeper, "/rooms/reports", hide=ids["chess"]).status_code == 303
    assert "rude" not in people.ana.get("/rooms/chess").text


def test_what_one_may_no_longer_read_closes_at_once(app, people):
    live, told = app.state.nest.module_state["hub"]["live"], []
    live.app = app
    page = Page(people.ana.uid, "chess", frozenset({"news", "lounge", "chess"}), lambda *x: told.append(x), loop=SimpleNamespace(
        call_soon_threadsafe=lambda fn, *a: fn(*a)))
    live.pages.add(page)
    app.state.nest.gather("place.changed", people.ion.uid)
    assert page in live.pages
    app.players.clear()
    app.state.nest.gather("place.changed", people.ana.uid)
    assert page not in live.pages and told[-1] == ("closed", "")


# --- the boards ------------------------------------------------------------------------------


def topic(c, board, title, body="words", **more):
    r = post(c, f"/forum/{board}/new", title=title, body=body, **more)
    assert r.status_code == 303, r.text
    return int(r.headers["location"].split("/t/")[1].split("/")[0])


def test_a_board_one_may_not_read_is_nowhere(app, people):
    hidden = topic(people.ana, "chess-problems", "Gambit zugzwang", "a secret zugzwang")
    topic(people.ana, "tavern", "Tavern talk", "zugzwang among members")
    topic(people.ana, "history", "Old times", "zugzwang for everyone")
    notify.follow_topic(app.db, people.ion.uid, hidden)
    notify.follow_board(app.db, people.ion.uid, app.boards["chess-problems"].id)
    forum.ensure_board(app.db, "Endings", slug="endings", parent=app.boards["chess-problems"])
    roads = ["/forum/", "/forum/recent", "/forum/recent?show=unanswered", "/forum/search?q=zugzwang"]
    for c, more in ((people.guest, []), (people.ion, ["/forum/recent?show=new", "/forum/notices", "/forum/settings", f"/forum/u/{people.ana.uid}"])):
        for path in roads + more:
            page = c.get(path)
            assert page.status_code == 200, path
            assert "Gambit" not in page.text and "Chess-Problems" not in page.text and "secret" not in page.text, path
        for path in ("/forum/chess-problems/", "/forum/endings/", f"/forum/t/{hidden}", f"/forum/p/{hidden}", "/forum/api/b/chess-problems",
                     f"/forum/api/t/{hidden}", "/forum/unsaid/", f"/_nest/events?topic=forum.topic.{hidden}"):
            r = c.get(path, follow_redirects=False)
            assert r.status_code in (403, 404) and "Gambit" not in r.text, path
    assert "Tavern talk" not in people.guest.get("/forum/recent").text
    # the search counts what one may read, no more
    assert "Old times" in people.guest.get("/forum/search?q=zugzwang").text
    def count(without):
        return search(None, app.db, "/forum", "zugzwang", without=without)[1]

    assert count(()) == 3 and count({app.boards["chess-problems"].id, app.boards["tavern"].id}) == 1
    for path in ("follow", "read"):
        assert post(people.ion, f"/forum/chess-problems/{path}").status_code == 404
    for path in ("reply", "follow", "vote", "support"):
        assert post(people.ion, f"/forum/t/{hidden}/{path}", body="x", option=1).status_code == 404
    assert "Gambit" in people.ana.get("/forum/recent").text
    # nobody is told of a reply they may not read
    post(people.ana, f"/forum/t/{hidden}/reply", body="@Ion look, https://x.ro")
    assert notify.unread_count(app.db, people.ion.uid) == 0
    # one who could read and no longer may: their notices of it are not there either
    app.players.add(people.ion.uid)
    post(people.ana, f"/forum/t/{hidden}/reply", body="@Ion and now")
    assert notify.unread_count(app.db, people.ion.uid) == 1 and "Gambit" in people.ion.get("/forum/notices").text
    app.players.discard(people.ion.uid)
    assert "Gambit" not in people.ion.get("/forum/notices").text and 'badge new">1' not in people.ion.get("/forum/").text


def test_a_visitor_sees_the_names_and_nothing_else_of_the_members(app, people):
    t = topic(people.ana, "history", "Old times")
    app.state.nest._lookups["people.marks"] = [("club", lambda ids: {i: [{"text": "plays chess", "colour": "blue"}] for i in ids})]
    page, member = people.guest.get(f"/forum/t/{t}").text, people.ion.get(f"/forum/t/{t}").text
    assert "Ana" in page and f"/forum/u/{people.ana.uid}" not in page and "plays chess" not in page
    assert f"/forum/u/{people.ana.uid}" in member and "plays chess" in member
    assert people.guest.get(f"/forum/u/{people.ana.uid}").status_code == 404
    assert "Read by open" in page and "Anyone may read it." in people.ana.get("/forum/history/new").text


def test_a_board_s_own_keepers_and_their_mutes(app, people):
    ours, theirs = topic(people.ana, "chess-problems", "Ours"), topic(people.ana, "tavern", "Theirs")
    posts = {t: forum.posts(app.db, t, page=1, per_page=9)[0][0].id for t in (ours, theirs)}
    for t in (ours, theirs):
        post(people.boss, f"/forum/p/{posts[t]}/report", reason=f"about {t}")
    seen = people.keeper.get("/forum/reports").text
    assert "Ours" in seen and "Theirs" not in seen
    assert people.ion.get("/forum/reports").status_code == 403
    assert post(people.keeper, f"/forum/p/{posts[theirs]}/hide", hidden=1, why="x").status_code == 403
    assert post(people.keeper, f"/forum/t/{theirs}/moderate", action="lock").status_code == 403
    assert people.keeper.get(f"/forum/p/{posts[theirs]}/edit").status_code == 404
    r = post(people.keeper, f"/forum/u/{people.ana.uid}/mute", post=posts[ours], hours=24, why="calm")
    assert r.status_code == 303
    assert post(people.ana, f"/forum/t/{ours}/reply", body="again").status_code == 400
    assert post(people.ana, f"/forum/t/{theirs}/reply", body="elsewhere").status_code == 303
    assert moderation.mutes(app.db) == [] and [m.scope for m in moderation.mutes(app.db, None)] == ["club:chess"]
    assert post(people.keeper, f"/forum/u/{people.ana.uid}/unmute", scope="", why="x").status_code == 403
    assert post(people.keeper, f"/forum/u/{people.ana.uid}/unmute", scope="club:chess", why="x").status_code == 303
    assert post(people.ana, f"/forum/t/{ours}/reply", body="again").status_code == 303
    assert post(people.keeper, f"/forum/t/{ours}/moderate", action="lock").status_code == 303


def test_no_topic_moves_where_more_people_read_it(app, people):
    t, open_ = topic(people.ana, "chess-problems", "Ours"), topic(people.ana, "history", "Old")
    page = people.boss.get(f"/forum/t/{t}").text
    assert 'value="tavern"' not in page and 'value="history"' not in page
    assert post(people.boss, f"/forum/t/{t}/move", to="tavern").status_code == 400
    assert post(people.boss, f"/forum/t/{t}/merge", into=open_, why="x").status_code == 400
    assert forum.topic(app.db, t).board_id == app.boards["chess-problems"].id
    assert post(people.boss, f"/forum/t/{open_}/move", to="tavern").status_code == 303


def test_a_topic_s_open_page_is_closed_when_it_may_be_read_no_more(app, people):
    t = topic(people.ana, "chess-problems", "Ours")
    family = app.state.nest.broker.topics["forum.topic.*"]
    closed = []
    send = lambda *_a: True  # noqa: E731
    send.close = lambda: closed.append(1)

    async def join():
        return family.connect(SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id=people.ana.uid)), cookies={}, app=None), f"forum.topic.{t}", send)

    f = asyncio.run(join())
    f.loop = SimpleNamespace(call_soon_threadsafe=lambda fn: fn())
    app.state.nest.gather("place.changed", people.ana.uid)
    assert not closed
    app.players.clear()
    app.state.nest.gather("place.changed", None)
    assert closed == [1]


def test_a_visitor_s_open_page_closes_when_its_topic_goes_where_they_may_not_read(app, people):
    t = topic(people.ana, "history", "Old")
    family, closed = app.state.nest.broker.topics["forum.topic.*"], []
    send = lambda *_a: True  # noqa: E731
    send.close = lambda: closed.append(1)

    async def join():
        return family.connect(SimpleNamespace(state=SimpleNamespace(user=None)), f"forum.topic.{t}", send)

    f = asyncio.run(join())
    f.loop = SimpleNamespace(call_soon_threadsafe=lambda fn: fn())
    app.state.nest.gather("place.changed", None)
    assert not closed
    assert post(people.boss, f"/forum/t/{t}/move", to="tavern").status_code == 303
    assert closed == [1]


def test_what_one_may_not_read_answers_every_act_as_a_missing_one(app, people):
    t = topic(people.ana, "chess-problems", "Ours", poll_question="Which?", poll_options="a\nb")
    p = forum.posts(app.db, t, page=1, per_page=9)[0][0].id
    acts = {"moderate": {"action": "lock"}, "status": {"status": "x"}, "move": {"to": "tavern"}, "merge": {"into": "1"}, "poll": {},
            "poll/edit": {"question": "x"}, "vote": {"option": "1"}, "support": {}, "follow": {}, "reply": {"body": "x"}}
    for act, data in acts.items():
        assert post(people.ion, f"/forum/t/{t}/{act}", **data).status_code == 404, act
    for act in (f"p/{p}/hide", f"p/{p}/report", f"p/{p}/thanks", f"p/{p}/edit", f"reports/{p}/keep"):
        assert post(people.ion, f"/forum/{act}", body="x").status_code == 404, act
    for page in (f"t/{t}/poll/edit", f"p/{p}/history", f"p/{p}/edit", f"p/{p}"):
        assert people.ion.get(f"/forum/{page}").status_code == 404, page
    # nor does a keeper of another part learn of it, by moving there or merging into it
    own = topic(people.boss, "tavern", "Mine")
    grant(app.db, people.ion.uid, "moderator", "club:none")
    assert post(people.ion, f"/forum/t/{own}/merge", into=t, why="x").status_code == 403
    # its author, no longer of the club, does not change the poll either, nor see it
    app.players.clear()
    assert people.ana.get(f"/forum/t/{t}/poll/edit").status_code == 404
    assert post(people.ana, f"/forum/t/{t}/poll/edit", question="Changed?").status_code == 404
    assert community.poll(app.db, t, None)["question"] == "Which?"


def test_a_number_no_row_has_is_not_found(app, people):
    big, t = "9" * 30, topic(people.ana, "tavern", "Which?", poll_question="Which?", poll_options="a\nb")
    for page in (f"t/{big}", f"p/{big}", f"u/{big}", f"api/t/{big}"):
        assert people.ana.get(f"/forum/{page}").status_code == 404, page
    for page in (f"tavern/?page={big}", f"recent?page={big}", f"search?q=words&page={big}", f"api/b/tavern?page={big}", f"t/{t}?page={big}"):
        assert people.ana.get(f"/forum/{page}").status_code == 200, page
    assert post(people.ion, f"/forum/t/{t}/vote", option=big).status_code == 400
    assert post(people.boss, f"/forum/u/{people.ion.uid}/mute", post="x", hours=24, why="x").status_code == 303


# --- polls -----------------------------------------------------------------------------------


def test_one_kept_from_writing_neither_supports_nor_changes_a_poll(app, people):
    with app.db.session() as s, s.begin():
        s.get(Board, app.boards["tavern"].id).support = True
    t = topic(people.ana, "tavern", "Which?", poll_question="Which?", poll_options="a\nb")
    p = forum.posts(app.db, t, page=1, per_page=9)[0][0].id
    for c in (people.ana, people.ion):
        moderation.mute(app.db, c.uid, 1, None)
    assert post(people.ion, f"/forum/t/{t}/support", on=1).status_code == 400
    assert post(people.ion, f"/forum/p/{p}/thanks").status_code == 400  # the same vote, by its other door
    r = people.ion.post(f"/forum/api/p/{p}/thanks", json={}, headers={"X-CSRF-Token": people.ion.cookies["nest_csrf"]})
    assert r.status_code == 400 and community.supporters(app.db, [t])[0] == {}
    assert post(people.ana, f"/forum/t/{t}/poll/edit", question="A bad word").status_code == 400
    assert post(people.ana, f"/forum/t/{t}/poll", closed=1).status_code == 400
    assert (community.poll(app.db, t, None)["question"], community.polls_of(app.db, [t])) == ("Which?", {t: True})
    moderation.unmute(app.db, people.ion.uid)
    assert post(people.ion, f"/forum/p/{p}/thanks").status_code == 303 and community.supporters(app.db, [t])[0] == {t: 1}


def test_a_poll_of_its_own_with_a_last_day(app, people):
    assert "/forum/tavern/new?poll=1" in people.ana.get("/forum/tavern/").text
    assert 'name="poll" value="1"' in people.ana.get("/forum/tavern/new?poll=1").text
    options = "Red\nBlue"
    for bad in ("x", "2020-01-01", (date.today() + timedelta(days=800)).isoformat()):
        r = post(people.ana, "/forum/tavern/new", poll=1, poll_question="Which colour?", poll_options=options, poll_ends=bad)
        assert r.status_code == 400 and "Which colour?" in r.text and "Red" in r.text
    assert post(people.ana, "/forum/tavern/new", poll=1, poll_question="", poll_options=options).status_code == 400
    r = post(people.ana, "/forum/tavern/new", poll=1, poll_question="Which colour?", poll_options=options,
             poll_ends=(date.today() + timedelta(days=2)).isoformat())
    t = int(r.headers["location"].split("/t/")[1].split("/")[0])
    assert forum.topic(app.db, t).title == "Which colour?"
    tavern = [app.boards["tavern"].id]
    [found] = community.open_polls(app.db, tavern, 5, people.ion.uid)
    assert (found["topic"].id, found["mine"], found["board"].slug) == (t, None, "tavern")
    assert community.open_polls(app.db, [app.boards["history"].id]) == [] == community.open_polls(app.db, [])
    red, blue = (o["id"] for o in found["options"])
    # voted on another page of the site: back to it, and never to another site
    assert post(people.ion, f"/forum/t/{t}/vote", option=red, back="/").headers["location"] == "/"
    assert post(people.ion, f"/forum/t/{t}/vote", option=blue, back="//evil.ro").headers["location"].startswith("/forum/t/")
    now = community.poll(app.db, t, people.ion.uid)
    assert (now["total"], now["mine"], now["closed"]) == (1, blue, False)
    assert "Poll" in people.ana.get("/forum/recent").text and "your choice" in people.ion.get(f"/forum/t/{t}").text
    # a muted member does not vote
    moderation.mute(app.db, people.ana.uid, 1, None)
    assert post(people.ana, f"/forum/t/{t}/vote", option=red).status_code == 400
    # its last day passed: over, said plainly, no vote taken; opened again, it has no last day
    with app.db.session() as s, s.begin():
        s.get(Poll, t).ends_at = utcnow() - timedelta(minutes=1)
    assert community.open_polls(app.db, tavern) == [] and community.polls_of(app.db, [t]) == {t: False}
    assert post(people.ion, f"/forum/t/{t}/vote", option=red).status_code == 400
    page = people.ion.get(f"/forum/t/{t}").text
    assert "The poll has ended" in page and 'type="radio"' not in page
    community.close_poll(app.db, t, False)
    assert community.poll(app.db, t, None)["ends_at"] is None and community.polls_of(app.db, [t]) == {t: True}


def test_a_vote_pressed_twice_at_once_is_one(app, people):
    t = topic(people.ana, "tavern", "Which?", poll_question="Which?", poll_options="a\nb")
    ids = [o["id"] for o in community.poll(app.db, t, None)["options"]]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: community.vote(app.db, t, people.ion.uid, ids[n % 2]), range(16)))
    assert community.poll(app.db, t, None)["total"] == 1
