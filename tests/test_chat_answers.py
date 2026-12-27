"""The chat's answers, signs, corrections and deletions: each rule, for the reader and for the writer; what a report keeps;
an account's end. All of it off unless the settings say so. With NEST_TEST_POSTGRES_URL set, on PostgreSQL too (in a
database of its own, made there)."""

import contextlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from nest_auth import join_accounts
from nest_auth.models import AuditWords
from nest_auth.sessions import create_keyless, create_user
from nest_chat import acts, service, view
from nest_chat.models import Base, ChatMessage, ChatReport, ChatSign, utcnow
from nest_chat.service import ChatError, Limits
from nest_db import migrate
from sqlalchemy import create_engine, event, func, select, text, update
from sqlalchemy.engine import make_url
from test_forum_messages import listen

from nest import create_app

POSTGRES = os.environ.get("NEST_TEST_POSTGRES_URL", "")
PASSWORD = "correct horse battery"
ON = "{replies: true, signs: like thanks laugh bravo wonder, first_signs: like thanks bravo, edit_minutes: 15, delete_own: true, per_minute: 500, signs_per_minute: 500}"
APP = """
module: {name: sat, id: test.app.sat, type: application, version: 0.1.0}
application: {title: Sat, port: 8000, theme: base, languages: [ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: chat, route: /taifas, config: CONFIG}
bind:
  nest.db: {providers: [DB]}
"""
ROOM = "site.room.sat"
SIGNS = ("like", "thanks", "laugh", "bravo", "wonder")
ALL = Limits(per_minute=500, replies=True, signs=SIGNS, first_signs=("like", "thanks", "bravo"), signs_per_minute=500, edit_minutes=15, delete_own=True)
FIRST = Limits(per_minute=500, signs=SIGNS)  # (no sign kept back from a first message)


@pytest.fixture(autouse=True)
def _fresh_minute():
    service._sent.clear()
    yield
    service._sent.clear()


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(not POSTGRES, reason="no Postgres to try"))])
def make(request, tmp_path):
    """make(config) → an application on this database."""
    made = []

    def begin(config=ON):
        root, env = tmp_path / "sat", {"NEST_APP_WORKSPACE": str(tmp_path / "ws")}
        root.mkdir()
        if request.param == "postgres":
            url = make_url(POSTGRES).set(drivername="postgresql+psycopg")
            server = create_engine(url, isolation_level="AUTOCOMMIT")
            with server.connect() as conn:
                conn.execute(text("DROP DATABASE IF EXISTS nest_chat_try WITH (FORCE)"))
                conn.execute(text("CREATE DATABASE nest_chat_try"))
            env["NEST_SAT__DB_POSTGRES__URL"] = url.set(database="nest_chat_try").render_as_string(hide_password=False)
        (root / "module.yml").write_text(APP.replace("CONFIG", config).replace("DB", "db-sqlite" if request.param == "sqlite" else "db-postgres"), encoding="utf-8")
        app = create_app(root, environ=env)
        if request.param == "postgres":
            made.append((app, server))
        return app

    yield begin
    for app, server in made:
        app.state.nest.bindings.get("nest.db").dispose()
        with server.connect() as conn:
            conn.execute(text("DROP DATABASE IF EXISTS nest_chat_try WITH (FORCE)"))
        server.dispose()


@pytest.fixture
def db(make):
    app = make()
    found = app.state.nest.bindings.get("nest.db")
    found.nest = app.state.nest
    return found


def client(app, name=None, roles=()):
    c = TestClient(app, headers={"Accept-Language": "ro"})
    c.__enter__()
    c.db, c.uid = app.state.nest.bindings.get("nest.db"), None
    c.get("/healthz")
    if name:
        email = f"{name.lower()}@example.ro"
        with contextlib.suppress(Exception):
            create_user(c.db, email, PASSWORD, roles=roles, name=name)
        c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": email, "password": PASSWORD})
        c.uid = int(c.get(f"/taifas/{ROOM}/messages").json()["me"]["speaker"][1:])
    return c


def send(c, address, form=False, **what):
    c.get("/healthz")
    token = {"X-CSRF-Token": c.cookies["nest_csrf"]}
    return c.post(f"/taifas/{address}", headers=token, follow_redirects=False, **({"data": what} if form else {"json": what}))


def arrived(heard, n):
    """What reached an open page, once there are so many (told from another thread)."""
    got, until = heard(), time.monotonic() + 5
    while len(got) < n and time.monotonic() < until:
        time.sleep(0.02)
        got += heard()
    return got


def say(db, who, body, reply_to=None, room=ROOM, limits=ALL):
    return service.say(db, room, f"u{who}", f"Om{who}", body, user_id=who, reply_to=reply_to, limits=limits)["id"]


def sign(db, who, m, given="like", limits=ALL, **more):
    return acts.sign(db, m, who, f"u{who}", f"Om{who}", given, limits=limits, **more)


def seen(db, m, by, limits=ALL, **more):
    return next(iter(view.lines(db, [m], user_id=by, limits=limits, **more)), None)


def refused(code, call, *a, **k):
    with pytest.raises(ChatError) as e:
        call(*a, **k)
    assert e.value.code == code


def change(db, table, number, **values):
    with db.session() as s, s.begin():
        s.execute(update(table).where(table.id == number).values(**values))


def every(db, column):
    with db.session() as s:
        return list(s.scalars(select(column)))


# --- off: as before ---------------------------------------------------------------------------------------


def test_with_the_settings_off_all_is_as_it_was(make):
    app = make("{}")
    ana, ion = client(app, "Ana"), client(app, "Ion")
    heard = listen(app, f"chat.room.{ROOM}")
    said = send(ana, ROOM, body="Bună", reply_to=1).json()
    assert list(said) == ["id", "room", "speaker", "name", "body", "at"]
    got = ion.get(f"/taifas/{ROOM}/messages?around={said['id']}").json()
    assert list(got) == ["room", "title", "me", "write", "messages", "blocked"] and got["messages"] == [said]
    page = ion.get(f"/taifas/{ROOM}?reply={said['id']}").text
    assert f'<li id="chat-{said["id"]}"><b>Ana</b>' in page and "/m/" not in page and "reply" not in page
    assert ion.get(f"/taifas/{ROOM}/m/{said['id']}").status_code == 404
    for do in ({"do": "sign", "sign": "like"}, {"do": "edit", "body": "x"}, {"do": "delete"}):
        assert send(ana, f"{ROOM}/m/{said['id']}", **do).status_code == 404
    assert [e[0] for e in arrived(heard, 1)] == ["chat"]
    assert every(ana.db, ChatMessage.first) == [False]


# --- answers ----------------------------------------------------------------------------------------------


def test_an_answer_shows_the_original_as_it_is_now(db):
    one = say(db, 1, "Cine vine   la\nhram? " + "x" * 200)
    two = say(db, 2, "Eu", reply_to=one)
    three = say(db, 3, "Și eu", reply_to=two)  # an answer to an answer points at that one
    q = seen(db, two, 1)["quote"]
    assert q["state"] == "there" and q["id"] == one and q["name"] == "Om1" and q["mine"] and not q["edited"]
    assert q["text"].startswith("Cine vine la hram? xxx") and q["text"].endswith("…") and len(q["text"]) == 90
    assert seen(db, three, 1)["quote"]["id"] == two and seen(db, one, 2)["quote"] is None
    acts.edit(db, one, 1, "Cine vine mâine?", limits=ALL)
    now = seen(db, two, 2)["quote"]
    assert (now["text"], now["edited"], now["mine"]) == ("Cine vine mâine?", True, False) and now["v"] > q["v"]
    assert "account" not in json.dumps(seen(db, two, 2)) and "given" not in seen(db, two, 2)


def test_only_what_is_there_for_the_writer_may_be_answered(db):
    here, elsewhere, hidden, gone, blocked = (say(db, 1, x, room=r) for x, r in (("a", ROOM), ("b", "site.room.alta"), ("c", ROOM), ("d", ROOM), ("e", ROOM)))
    change(db, ChatMessage, hidden, hidden=True)
    acts.delete_own(db, gone, 1)
    change(db, ChatMessage, blocked, speaker="u9", user_id=9)
    service.block(db, 2, "u9")
    for m in (elsewhere, hidden, gone, blocked, 99999, 2**40, 0, -1):
        refused("no_original", say, db, 2, "răspund", reply_to=m)
    assert say(db, 2, "răspund", reply_to=here)
    assert say(db, 9, "eu pot", reply_to=here)


def test_an_original_gone_or_of_somebody_blocked_says_nothing_of_itself(db):
    ones = [say(db, 1, f"vorba {i}") for i in range(4)]
    answers = [say(db, 2, "da", reply_to=m) for m in ones]
    acts.delete_own(db, ones[0], 1)
    change(db, ChatMessage, ones[1], hidden=True)
    change(db, ChatMessage, ones[2], created_at=utcnow() - timedelta(days=100))
    assert service.tidy(db, "site.", 90) == 1
    for m, answer in zip(ones[:3], answers[:3], strict=True):  # which of the three it was is not said
        assert seen(db, answer, 3)["quote"] == {"id": m, "state": "gone"}
    service.block(db, 3, "u1")
    assert seen(db, answers[3], 3)["quote"] == {"id": ones[3], "state": "blocked"}
    assert seen(db, answers[3], 2)["quote"]["text"] == "vorba 3"
    assert "vorba" not in json.dumps(view.lines(db, service.history(db, ROOM, user_id=3), user_id=3, limits=ALL))


def test_a_page_of_answers_and_signs_is_a_few_queries_however_long(db):
    first = say(db, 1, "întrebare")
    for i in range(40):
        sign(db, 50 + i % 7, say(db, 2 + i % 5, f"r{i}", reply_to=first), "thanks", limits=FIRST)
    counts = []
    for limit in (3, 40):
        said, asked = service.history(db, ROOM, limit=limit, user_id=1), []
        count = lambda *_a, asked=asked: asked.append(1)  # noqa: E731
        event.listen(db.engine(), "before_cursor_execute", count)
        assert len(view.lines(db, said, user_id=1, limits=ALL)) == limit
        event.remove(db.engine(), "before_cursor_execute", count)
        counts.append(len(asked))
    assert counts[0] == counts[1] <= 4


def test_the_room_opens_around_a_message(db):
    ms = [say(db, 1 + i % 2, str(i)) for i in range(20)]
    got = view.around(db, ROOM, ms[10], limit=6, user_id=1)
    assert [m["body"] for m in got["messages"]] == [str(i) for i in range(7, 14)] and got["older"] and got["newer"]
    end = view.around(db, ROOM, ms[19], limit=6, user_id=1)
    assert end["messages"][-1]["id"] == ms[19] and not end["newer"]
    service.block(db, 1, "u2")
    assert view.around(db, ROOM, ms[11], user_id=1) is None and view.around(db, "site.room.alta", ms[10], user_id=1) is None
    assert view.around(db, ROOM, 2**50, user_id=1) is None


# --- signs ------------------------------------------------------------------------------------------------


def test_one_sign_for_each_member_another_replaces_it_the_same_takes_it_back(db):
    say(db, 1, "prima")
    m = say(db, 1, "a doua")
    assert sign(db, 2, m)["sign"] == "like" and sign(db, 3, m)["changed"]
    assert seen(db, m, 2)["signs"] == [{"sign": "like", "n": 2, "mine": True}]
    v = seen(db, m, 2)["v"]
    assert sign(db, 2, m, "laugh")["v"] == v + 1
    assert seen(db, m, 2)["signs"] == [{"sign": "like", "n": 1, "mine": False}, {"sign": "laugh", "n": 1, "mine": True}]
    assert sign(db, 2, m, "laugh")["sign"] == "" and seen(db, m, None)["signs"] == [{"sign": "like", "n": 1, "mine": False}]
    # sent twice by a script: once is enough
    assert sign(db, 2, m, "bravo", on=True)["changed"] and not sign(db, 2, m, "bravo", on=True)["changed"]
    assert not sign(db, 2, m, "like", on=False)["changed"] and seen(db, m, 2)["signs"][-1] == {"sign": "bravo", "n": 1, "mine": True}
    v = seen(db, m, 2)["v"]
    assert sign(db, 2, m, "bravo", on=False)["changed"] and not sign(db, 2, m, "bravo", on=False)["changed"]
    assert seen(db, m, 2)["v"] == v + 1


def test_signs_put_at_the_same_moment_are_each_counted_once(db):
    m = say(db, 1, "a"), say(db, 1, "b")
    with ThreadPoolExecutor(8) as pool:
        done = [pool.submit(sign, db, 2 + i % 6, m[1], SIGNS[i % 5], on=True) for i in range(48)]
        assert all(f.result() for f in done)
    line = seen(db, m[1], None)
    assert sum(x["n"] for x in line["signs"]) == 6 and line["v"] == sum(f.result()["changed"] for f in done)


def test_where_no_sign_may_be_put(db):
    first, m, hidden, gone = (say(db, 1, x) for x in "abcd")
    change(db, ChatMessage, hidden, hidden=True)
    acts.delete_own(db, gone, 1)
    refused("own", sign, db, 1, m)
    refused("no_sign", sign, db, 2, m, "dislike")
    refused("no_sign", sign, db, 2, m, "like", limits=Limits())
    assert [sign(db, 2, x) for x in (hidden, gone, 99999, 2**40)] == [None] * 4 and sign(db, 2, m, room="site.room.alta") is None
    # under somebody's first message, only the kind ones
    refused("no_sign", sign, db, 2, first, "laugh")
    assert sign(db, 2, first, "bravo")["changed"] and seen(db, first, 2)["may"]["signs"] == ["like", "thanks", "bravo"]
    assert seen(db, m, 2)["may"]["signs"] == list(SIGNS) and seen(db, m, 1)["may"]["signs"] == []
    assert every(db, ChatSign.sign) == ["bravo"]


def test_signs_have_a_limit_of_their_own(db):
    m, few = say(db, 1, "a"), Limits(signs=SIGNS, signs_per_minute=3, per_minute=1)
    for _ in range(3):
        sign(db, 2, m, limits=few)
    refused("too_often", sign, db, 2, m, limits=few)
    say(db, 2, "și tot pot scrie", limits=few)


def test_whom_the_reader_blocked_is_neither_counted_nor_named_and_nobody_is_told(db):
    m = say(db, 1, "a")
    service.block(db, 1, "u2")
    assert sign(db, 2, m)["changed"] and sign(db, 3, m)["changed"]  # as any other
    assert seen(db, m, 1)["signs"] == [{"sign": "like", "n": 1, "mine": False}]
    assert [x["speaker"] for x in view.signers(db, m, user_id=1, signs=SIGNS)] == ["u3"]
    assert seen(db, m, 2)["signs"] == [{"sign": "like", "n": 2, "mine": True}]
    assert [x["name"] for x in view.signers(db, m, user_id=2, signs=SIGNS)] == ["Om2", "Om3"]
    service.block(db, 1, "game.c7")
    assert service.accounts_blocked(db, 1) == {2} and service.accounts_blocked(db, 2) == set()


# --- one's own corrected, one's own deleted ---------------------------------------------------------------


def test_one_s_own_is_corrected_for_a_quarter_of_an_hour_and_the_first_wording_kept(db):
    m = say(db, 1, "gresit")
    assert seen(db, m, 1)["may"]["edit_until"] and not seen(db, m, 2)["may"]["edit_until"] and not seen(db, m, 1, write=False)["may"]["edit_until"]
    assert not acts.edit(db, m, 1, " gresit ", limits=ALL)["changed"] and seen(db, m, 1)["edited_at"] == ""
    assert acts.edit(db, m, 1, "greșit", limits=ALL)["changed"] and acts.edit(db, m, 1, "corect", limits=ALL)["v"] == 2
    line = seen(db, m, 2)
    assert line["body"] == "corect" and line["edited_at"] and "gresit" not in json.dumps(line)
    assert every(db, ChatMessage.first_body) == ["gresit"]
    assert acts.edit(db, m, 2, "al altuia", limits=ALL) is None and acts.edit(db, m, 1, "x", limits=Limits()) is None
    assert acts.edit(db, m, 1, "x", limits=ALL, room="site.room.alta") is None
    refused("empty", acts.edit, db, m, 1, "  ", limits=ALL)
    refused("too_long", acts.edit, db, m, 1, "x" * 501, limits=ALL)
    late = utcnow() + timedelta(minutes=16)
    refused("too_late", acts.edit, db, m, 1, "târziu", limits=ALL, now=late)
    assert view.seen_by(view.facts(db, [m])[0], user_id=1, blocked=(), limits=ALL, now=late)["may"]["edit_until"] == ""
    change(db, ChatMessage, m, hidden=True)
    assert acts.edit(db, m, 1, "ascuns", limits=ALL) is None


def test_a_line_read_before_a_correction_is_shown_with_the_words_its_version_has(db):
    m = say(db, 1, "vechi")
    said = service.history(db, ROOM)
    acts.edit(db, m, 1, "nou", limits=ALL)
    (line,) = view.lines(db, [{**said[0], "name": "Alt nume", "icon": "i"}], user_id=2, limits=ALL)
    assert (line["body"], line["v"], line["name"], line["icon"]) == ("nou", 1, "Alt nume", "i")


def test_one_s_own_deleted_leaves_its_number_and_nothing_else(db):
    a, m = say(db, 1, "rămâne"), say(db, 1, "secret")
    acts.edit(db, m, 1, "secret mare", limits=ALL)
    sign(db, 2, m)
    assert acts.delete_own(db, m, 2) is None and acts.delete_own(db, m, 1, room="site.room.alta") is None
    service.mute(db, 1, 1)  # one kept from writing may still take back what they said
    assert acts.delete_own(db, m, 1) == {"id": m, "room": ROOM} and acts.delete_own(db, m, 1) is None
    service.unmute(db, 1)
    with db.session() as s:
        row = s.get(ChatMessage, m)
        assert (row.body, row.first_body) == ("", None) and row.gone_at and not s.scalar(select(func.count()).select_from(ChatSign))
    assert say(db, 1, "alta") > m  # its number is nobody else's
    assert m not in [x["id"] for x in service.history(db, ROOM)] and service.message(db, ROOM, m) is None and view.facts(db, [m]) == []
    assert service.unread(db, {ROOM: a}, user_id=2) == {ROOM: 1}
    assert not service.report(db, m, 2) and [x.id for x in service.around(db, service.message(db, ROOM, a))[1]] == [m + 1]
    change(db, ChatMessage, m, created_at=utcnow() - timedelta(days=100))
    assert service.tidy(db, "site.", 90) == 1  # it goes with the room's days


def test_a_muted_member_answers_signs_and_corrects_nothing(db):
    say(db, 1, "prima")
    m, mine = say(db, 1, "a"), say(db, 2, "b")
    sign(db, 2, m)
    service.mute(db, 2, 1)
    refused("muted", say, db, 2, "răspuns", reply_to=m)
    refused("muted", sign, db, 2, m, "bravo")
    refused("muted", acts.edit, db, mine, 2, "c", limits=ALL)
    assert sign(db, 2, m)["sign"] == ""  # what they gave they may take back


# --- reports ----------------------------------------------------------------------------------------------


def test_a_report_keeps_the_words_it_was_made_about(db):
    m = say(db, 1, "urât")
    assert service.report(db, m, 2, "vezi")
    acts.edit(db, m, 1, "frumos", limits=ALL)
    service.report(db, m, 3)
    (r,) = service.reports(db)
    assert (r["message"]["body"], r["words"], r["first_words"], r["gone"], r["count"]) == ("frumos", ["urât"], "urât", False, 2)
    assert acts.delete_own(db, m, 1)  # not refused, and nothing said
    (r,) = service.reports(db)
    assert (r["message"]["body"], r["words"], r["first_words"], r["gone"]) == ("frumos", ["urât"], "urât", True)
    assert service.waiting(db) == 1 and service.waiting_about(db, 1)
    found = service.reported(db, m)
    assert found.body == "frumos" and service.reported_words(db, found) == "urât\n\nfrumos"
    assert every(db, ChatMessage.body) == [""]  # said to who judges, never written back
    service.judge(db, m, hide=True)
    assert every(db, ChatReport.body) == every(db, ChatReport.first_body) == [None, None] and service.waiting(db) == 0
    assert service.reports(db, resolved=True)[0]["message"]["body"] == ""


def test_the_copy_goes_after_thirty_days_and_a_deleted_message_s_report_with_it(db):
    stays, gone = say(db, 1, "rămas"), say(db, 1, "șters")
    for m in (stays, gone):
        service.report(db, m, 2)
    acts.delete_own(db, gone, 1)
    service.no_longer_kept(db, now=utcnow() + timedelta(days=29))
    assert sorted(every(db, ChatReport.body)) == ["rămas", "șters"]
    service.no_longer_kept(db, now=utcnow() + timedelta(days=31))
    assert every(db, ChatReport.message_id) == [stays] and every(db, ChatReport.body) == [None]
    assert service.reports(db)[0]["message"]["body"] == "rămas"


# --- an account's end -------------------------------------------------------------------------------------


def test_all_one_wrote_deleted_and_the_answers_to_it_answer_nothing(db):
    m = say(db, 1, "a")
    answer = say(db, 2, "b", reply_to=m)
    assert service.erase(db, 1, "site.") == {ROOM: [m]}
    line = seen(db, answer, 3)
    assert line["quote"] is None and line["v"] == 1 and "reply_to" not in line


def test_an_account_forgotten_takes_its_signs_and_the_pages_hear(db):
    a, b = say(db, 1, "a"), say(db, 2, "b")
    sign(db, 3, a), sign(db, 3, b), sign(db, 2, a)
    heard = []
    db.nest._lookups.setdefault("chat.changed", []).append(("test", heard.append))
    db.nest.gather("account.forget", 3, strict=True)
    assert heard == [{"room": ROOM, "ids": [a, b], "what": "signs"}]
    assert every(db, ChatSign.user_id) == [2] and seen(db, a, 1)["v"] == 3 and seen(db, b, 1)["signs"] == []


def test_two_accounts_made_one_have_one_sign_under_a_message_and_none_under_their_own(db):
    new, old, ion = (create_keyless(db, n).id for n in ("Vulturul", "Corbul", "Ion"))
    m, his, first = say(db, ion, "a"), say(db, old, "a lui"), say(db, new, "a mea")
    only = say(db, ion, "b")
    sign(db, old, m, "bravo"), sign(db, new, m, "like"), sign(db, new, his, "thanks"), sign(db, old, only, "wonder")
    heard = []
    db.nest._lookups.setdefault("chat.changed", []).append(("test", heard.append))
    join_accounts(db.nest, db, old, new)
    with db.session() as s:
        left = {(x.message_id, x.user_id, x.speaker, x.name, x.sign) for x in s.scalars(select(ChatSign))}
        assert left == {(m, new, f"u{new}", f"Om{new}", "like"), (only, new, f"u{new}", "Vulturul", "wonder")}
        assert set(s.scalars(select(ChatMessage.id).where(ChatMessage.first.is_(True)))) == {m, his} and first
    assert [sorted(h["ids"]) for h in heard] == [[m, only]] and seen(db, m, ion)["signs"] == [{"sign": "like", "n": 1, "mine": False}]


def test_the_copy_of_one_s_data_has_the_corrections_and_the_signs(db):
    m, gone, other = say(db, 1, "întâi"), say(db, 1, "x"), say(db, 2, "a lui")
    acts.edit(db, m, 1, "apoi", limits=ALL), acts.delete_own(db, gone, 1), sign(db, 1, other)
    got = service.export(db, 1)
    assert got["messages"][0]["text"] == "apoi" and got["messages"][0]["first_text"] == "întâi" and got["messages"][0]["corrected"]
    assert got["messages"][1]["text"] == "" and got["messages"][1]["deleted"]
    assert [(x["message"], x["sign"]) for x in got["signs"]] == [(other, "like")]
    assert "corrected" not in service.export(db, 2)["messages"][0]


# --- over HTTP --------------------------------------------------------------------------------------------


@pytest.fixture
def people(make):
    app = make()
    made = SimpleNamespace(app=app, ana=client(app, "Ana"), ion=client(app, "Ion"), mod=client(app, "Mod", ("moderator",)), guest=client(app))
    yield made
    for c in (made.ana, made.ion, made.mod, made.guest):
        c.__exit__(None, None, None)


def test_all_of_it_by_plain_forms(people):
    ana, ion = people.ana, people.ion
    assert send(ana, ROOM, form=True, body="Cine <b>vine</b>?").status_code == 303
    m = ion.get(f"/taifas/{ROOM}/messages").json()["messages"][0]["id"]
    here = f"{ROOM}/m/{m}"
    page = ion.get(f"/taifas/{ROOM}").text
    assert f"/taifas/{here}" in page and f"?reply={m}#chat-body" in page and "<b>vine" not in page
    strip = ion.get(f"/taifas/{ROOM}?reply={m}").text
    assert "Răspuns pentru" in strip and f'name="reply_to" value="{m}"' in strip and "Renunță" in strip
    assert "reply_to" not in ion.get(f"/taifas/{ROOM}?reply=999").text
    assert send(ion, ROOM, form=True, body="Eu", reply_to=str(m)).status_code == 303
    assert "Cine &lt;b&gt;vine&lt;/b&gt;?</span>" in ana.get(f"/taifas/{ROOM}").text
    r = send(ion, here, form=True, do="sign", sign="thanks")
    assert r.status_code == 303 and r.headers["location"] == f"/taifas/{ROOM}#chat-{m}"
    own = ana.get(f"/taifas/{here}").text
    assert "Cine a reacționat" in own and "Ion" in own and "Corectează" in own and 'value="delete"' in own and 'value="report"' not in own
    assert send(ana, here, form=True, do="edit", body="Cine vine?").status_code == 303
    assert "corectat" in ion.get(f"/taifas/{ROOM}").text
    kept = send(ana, here, form=True, do="edit", body="y" * 501)
    assert kept.status_code == 400 and "y" * 501 in kept.text and "Cel mult 500" in kept.text  # what was typed stays
    assert "?done=report" in send(ion, here, form=True, do="report", reason="urât").headers["location"]
    assert send(ana, here, form=True, do="delete").status_code == 303
    assert "Mesajul nu mai e aici" in ion.get(f"/taifas/{ROOM}").text
    lost = send(ion, ROOM, form=True, body="un răspuns lung", reply_to=str(m))
    assert lost.status_code == 400 and "nu mai e aici" in lost.text and 'value="un răspuns lung"' in lost.text
    # and the moderators have what was reported, until they judge it
    queue = people.mod.get("/admin/chat/").text
    assert "Cine vine?" in queue and "șters de autor" in queue and "Cum a fost scris întâi" in queue
    form = {"do": "hide", "csrf_token": people.mod.cookies["nest_csrf"]}
    assert people.mod.post(f"/admin/chat/{m}", data=form, follow_redirects=False).status_code == 303
    assert any("Cine vine?" in str(w) for w in every(ana.db, AuditWords.before))
    assert every(ana.db, ChatReport.body) == [None]


def test_all_of_it_by_a_script_and_what_is_told_live_has_no_words(people):
    ana, ion = people.ana, people.ion
    m = send(ana, ROOM, body="Ascultă").json()["id"]
    here, heard, told = f"{ROOM}/m/{m}", listen(people.app, f"chat.room.{ROOM}"), []
    for name in ("changed", "gone"):
        people.app.state.nest._lookups.setdefault(f"chat.{name}", []).append(("test", told.append))
    answer = send(ion, ROOM, body="Aud", reply_to=m).json()
    assert answer["reply_to"] == m
    line = send(ion, here, do="sign", sign="like", on=True).json()["line"]
    assert line["signs"] == [{"sign": "like", "n": 1, "mine": True}] and line["may"]["signs"] == ["like", "thanks", "bravo"]
    send(ion, here, do="sign", sign="like", on=True)  # again: nothing changed, nobody is told
    assert send(ion, here, do="sign", sign="laugh").status_code == 400 and send(ana, here, do="sign", sign="like").status_code == 400
    assert send(ana, here, do="edit", body="Ascultați").json()["line"]["edited_at"]
    got = ion.get(f"/taifas/{ROOM}/messages").json()
    assert got["signs"] == list(SIGNS) and got["messages"][1]["quote"]["text"] == "Ascultați"
    assert ion.get(f"/taifas/{ROOM}/messages?around={m}").json()["newer"] is False
    assert ion.get(f"/taifas/{here}/signs").json()["who"] == [{"sign": "like", "speaker": f"u{ion.uid}", "name": "Ion"}]
    assert send(ana, here, do="delete").json() == {"id": m, "done": "delete", "line": None}
    assert told == [{"room": ROOM, "ids": [m], "what": "signs"}, {"room": ROOM, "ids": [m], "what": "edit"}, {"room": ROOM, "ids": [m]}]
    events = arrived(heard, 4)
    assert [e[0] for e in events] == ["chat", "changed", "changed", "gone"] and "Ascult" not in str(events)
    send(ion, f"{ROOM}/m/{answer['id']}", do="edit", body="x" * 600)
    assert send(ana, f"{ROOM}/m/{answer['id']}", do="block").json()["line"] is None


def test_who_may_not_read_the_place_finds_nothing_there(people):
    ana, ion, mod, guest = people.ana, people.ion, people.mod, people.guest
    talk = f"site.talk.u{ana.uid}.u{ion.uid}"
    m = send(ana, talk, body="între noi").json()["id"]
    pub = send(ana, ROOM, body="la toți").json()["id"]
    assert ion.get(f"/taifas/{talk}/m/{m}").status_code == 200
    for address in (f"{talk}/m/{m}", f"{talk}/m/{m}/signs", f"{ROOM}/m/{m}", f"{ROOM}/m/{m}/signs", f"{ROOM}/m/99999", f"{ROOM}/m/{2**70}", f"{ROOM}?around={m}"):
        assert mod.get(f"/taifas/{address}").status_code == 404, address
    for do in ({"do": "sign", "sign": "like"}, {"do": "report"}, {"do": "delete"}, {"do": "edit", "body": "x"}):
        assert send(mod, f"{talk}/m/{m}", **do).status_code == send(mod, f"{ROOM}/m/{m}", **do).status_code == 404
    assert send(mod, f"report/{m}", reason="x").status_code == 404 and send(ion, f"report/{m}", reason="x").status_code == 200
    # a visitor: no names, and no such address
    assert guest.get(f"/taifas/{ROOM}/m/{pub}/signs").status_code == 404
    assert guest.get(f"/taifas/{ROOM}/m/{pub}", follow_redirects=False).status_code in (303, 401)
    # another's message is not theirs to change; no act without the token
    assert send(ion, f"{ROOM}/m/{pub}", do="edit", body="x").status_code == 404 and send(ion, f"{ROOM}/m/{pub}", do="delete").status_code == 404
    assert send(ion, f"{ROOM}/m/{pub}", do="orice").status_code == 400 and send(ana, f"{ROOM}/m/{pub}", do="report").status_code == 400
    for do in ("sign", "delete"):
        assert ana.post(f"/taifas/{ROOM}/m/{pub}", data={"do": do, "sign": "like"}, follow_redirects=False).status_code == 403
    assert service.message(ana.db, ROOM, pub).body == "la toți"


# --- the migration ----------------------------------------------------------------------------------------


def test_what_was_there_before_is_kept_and_the_first_messages_marked(db):
    a, b, c = say(db, 1, "prima", limits=Limits()), say(db, 1, "a doua", limits=Limits()), say(db, 2, "a lui", limits=Limits())
    talk = service.say(db, "site.talk.u3.u1", "u3", "Om3", "în doi", user_id=3, members=(("u3", "Om3"), ("u1", "Om1")))["id"]
    d = say(db, 3, "în cameră", limits=Limits())
    nobody = service.say(db, ROOM, "x", "Nimeni", "fără cont")["id"]
    service.report(db, a, 2)
    gone = say(db, 2, "ștearsă")
    acts.delete_own(db, gone, 2)
    entry = next(m for m in migrate.discover(db.nest.plan) if m.name == "chat")
    migrate.downgrade(db, entry, "chat_0003")
    with db.session() as s:
        assert not s.execute(text("SELECT 1 FROM chat_message WHERE id = :i"), {"i": gone}).all()
    migrate.upgrade(db, entry)
    with db.session() as s:
        assert set(s.scalars(select(ChatMessage.id).where(ChatMessage.first.is_(True)))) == {a, c, d}
        assert set(s.scalars(select(ChatMessage.id))) == {a, b, c, d, talk, nobody} and set(s.scalars(select(ChatMessage.version))) == {0}
        assert list(s.scalars(select(ChatReport.body))) == ["prima"]


def test_the_tables_are_as_the_models_say(db):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    with db.engine().connect() as conn:
        ours = MigrationContext.configure(conn, opts={"include_object": lambda _o, name, kind, *_: kind != "table" or name in Base.metadata.tables})
        assert compare_metadata(ours, Base.metadata) == []


def test_no_sentence_is_without_its_romanian():
    from importlib.resources import files

    ro, en = (json.loads((files("nest_chat") / "locales" / f"{x}.json").read_text(encoding="utf-8")) for x in ("ro", "en"))
    used = set(ChatError.KEYS.values())
    for name in ("_line", "lively", "message", "reports"):
        used |= set(re.findall(r'_\("([^"]+)"', (files("nest_chat") / "templates" / f"{name}.html").read_text(encoding="utf-8")))
    assert set(ro) == set(en) and used <= {k.removeprefix("chat::") for k in ro}
    assert "Block" not in ro  # (it is another word in the admin panel: what is the chat's own is said so)
