"""The hub over a chat where a message may be answered, signed, corrected and deleted: the room, a message's page and its forms without
scripts, what the script asks for, what each open page is told live; messages in groups, by days. All of it is off unless set."""

import json
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from nest_chat import service as chat
from nest_chat.models import ChatMessage, ChatSign, utcnow
from nest_hub.lines import date, places
from nest_hub.live import Live
from sqlalchemy import event, select
from test_hub import APP, SCRIPT, _fresh_minute, client, csrf, kinds, opened, post, say  # noqa: F401

from nest import create_app

CHAT = "{replies: true, signs: like thanks bravo, first_signs: like thanks, edit_minutes: 15, delete_own: true}"
ON = APP.replace("route: /chat}", f"route: /chat, config: {CHAT}}}").replace("route: /discutii}", "route: /discutii, config: {grouped: true}}")


def site(tmp_path, text=ON):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(text, encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


@pytest.fixture
def app(tmp_path):
    return site(tmp_path)


@pytest.fixture
def people(app):
    ana, ion = client(app, "ana@example.ro", name="Ana"), client(app, "ion@example.ro", name="Ion")
    return SimpleNamespace(ana=ana, ion=ion, mod=client(app, "mod@example.ro", ("moderator",), "Mod"), guest=client(app))


def lines(c, room="lounge", more=""):
    return c.get(f"/discutii/{room}/lines{more}").json()["lines"]


def line(c, id_, room="lounge"):
    return next((m for m in lines(c, room) if m["id"] == id_), None)


def act(c, id_, room="lounge", **data):
    return c.post(f"/discutii/{room}/m/{id_}", data=data, headers=csrf(c) | SCRIPT)


def answer(c, to, body="Da", room="lounge"):
    return c.post(f"/discutii/{room}", data={"body": body, "reply_to": to}, headers=csrf(c) | SCRIPT)


def shown(c, id_, room="lounge"):
    """What the page has of one message."""
    page = c.get(f"/discutii/{room}").text
    found = re.search(rf'<li class="[^"]*" id="m-{id_}".*?</li>', page, re.S)
    return found[0] if found else ""


def older(c, id_, minutes):
    with c.db.session() as s, s.begin():
        m = s.get(ChatMessage, id_)
        m.created_at -= timedelta(minutes=minutes)


# --- answers -----------------------------------------------------------------------------------


def test_an_answer_has_the_words_it_answers_as_they_are_now(people):
    first = say(people.ana, "Mergem <b>mâine</b> la târg?")
    got = answer(people.ion, first["id"], "Merg").json()
    assert got["quote"] == {"id": first["id"], "state": "there", "v": 0, "name": "Ana", "text": "Mergem <b>mâine</b> la târg?", "edited": False, "mine": False, "ink": got["quote"]["ink"]}
    page = shown(people.ana, got["id"])
    assert f'href="/discutii/lounge?around={first["id"]}#m-{first["id"]}"' in page and "hub-quote-mine" in page
    assert "Mergem &lt;b&gt;mâine&lt;/b&gt; la târg?" in page and "<b>mâine" not in page
    act(people.ana, first["id"], do="edit", body="Mergem joi?")
    assert line(people.ion, got["id"])["quote"]["text"] == "Mergem joi?" and line(people.ion, got["id"])["quote"]["edited"]
    # its writer blocked by the one who reads; deleted by its writer
    post(people.mod, f"lounge/m/{first['id']}", do="block")
    assert line(people.mod, got["id"])["quote"] == {"id": first["id"], "state": "blocked"}
    assert "hub-quote-blocked" in shown(people.mod, got["id"]) and "Mergem" not in shown(people.mod, got["id"])
    act(people.ana, first["id"], do="delete")
    assert line(people.ion, got["id"])["quote"] == {"id": first["id"], "state": "gone"}
    assert "Mergem joi?" not in people.ion.get("/discutii/lounge").text


def test_an_answer_without_scripts_and_what_is_refused(people):
    first = say(people.ana, "Cine vine?")
    page = people.ion.get(f"/discutii/lounge?answer={first['id']}").text
    assert f'name="reply_to" value="{first["id"]}"' in page and re.search(r'<div class="hub-answering"[^>]*?(?<!hidden)>', page) and "Cine vine?" in page
    sent = post(people.ion, "lounge", body="Eu", reply_to=first["id"])
    assert sent.status_code == 303
    assert lines(people.ana)[-1]["quote"]["id"] == first["id"]
    act(people.ana, first["id"], do="delete")
    for data in ({"reply_to": first["id"]}, {"reply_to": "9999"}):
        r = people.ion.post("/discutii/lounge", data={"body": "Încă una", **data}, headers=csrf(people.ion) | SCRIPT)
        assert r.status_code == 400 and r.json()["code"] == "no_original" and r.json()["error"]
        page = post(people.ion, "lounge", body="Încă una", **data)  # the words stay in the box, the message is answered no more
        assert page.status_code == 400 and ">Încă una</textarea>" in page.text and 'name="reply_to" value=""' in page.text
    # an answer to a message of another room is an answer to nothing
    there = say(people.ana, "Altundeva", "help")
    assert answer(people.ion, there["id"]).json()["code"] == "no_original"


def test_the_room_around_a_message(people):
    ids = [say(people.ana if i % 2 else people.ion, f"numărul {i}")["id"] for i in range(3)]
    chat._sent.clear()
    with people.ana.db.session() as s, s.begin():
        s.add_all(ChatMessage(room="hub.lounge", speaker="u1", name="Ana", body=f"plin {i}", created_at=utcnow()) for i in range(120))
    r = people.ana.get(f"/discutii/lounge?around={ids[1]}")
    assert r.status_code == 200 and "numărul 0" in r.text and "numărul 1" in r.text and "plin 119" not in r.text and "data-older" in r.text
    assert f'id="m-{ids[1]}"' not in people.ana.get("/discutii/lounge").text
    act(people.ion, ids[1], do="hide")  # not theirs to hide
    assert people.ana.get(f"/discutii/lounge?around={ids[1]}").status_code == 200
    act(people.mod, ids[1], do="hide")
    gone = people.ana.get(f"/discutii/lounge?around={ids[1]}")
    assert gone.status_code == 404 and "plin 119" in gone.text  # the room, with a word of it


# --- signs -------------------------------------------------------------------------------------


def test_signs_are_put_changed_and_taken_and_who_put_them_is_told_to_members(people):
    say(people.ana, "Bună")
    m = say(people.ana, "Am terminat casa")
    got = act(people.ion, m["id"], do="sign", sign="like", on="1").json()
    assert got["done"] == "sign" and got["line"]["signs"] == [{"sign": "like", "n": 1, "mine": True}]
    assert act(people.ion, m["id"], do="sign", sign="like", on="1").json()["line"]["signs"][0]["n"] == 1  # said twice, done once
    assert act(people.ion, m["id"], do="sign", sign="bravo", on="1").json()["line"]["signs"] == [{"sign": "bravo", "n": 1, "mine": True}]
    act(people.mod, m["id"], do="sign", sign="bravo", on="1")
    page = shown(people.ion, m["id"])
    assert 'class="hub-sign hub-sign-mine"' in page and 'aria-pressed="true"' in page and f'/m/{m["id"]}/signs"' in page and "#hub-sign-bravo" in page
    who = people.ana.get(f"/discutii/lounge/m/{m['id']}/signs", headers=SCRIPT).json()
    assert {(w["name"], w["sign"]) for w in who["who"]} == {("Ion", "bravo"), ("Mod", "bravo")}
    assert "Ion" in people.ana.get(f"/discutii/lounge/m/{m['id']}/signs").text
    # pressed without scripts: a second press takes it back
    r = post(people.ion, f"lounge/m/{m['id']}", do="sign", sign="bravo")
    assert r.status_code == 303 and r.headers["location"] == f"/discutii/lounge?around={m['id']}#m-{m['id']}"
    assert line(people.ion, m["id"])["signs"] == [{"sign": "bravo", "n": 1, "mine": False}]
    # what is not among the signs, one's own message, somebody's first one (which has signs of its own)
    first = say(people.ion, "Salut")
    assert line(people.ana, first["id"])["may"]["signs"] == ["like", "thanks"]
    assert act(people.ana, first["id"], do="sign", sign="bravo").json()["code"] == "no_sign"
    assert act(people.ion, m["id"], do="sign", sign="wonder").status_code == 400
    assert act(people.ana, m["id"], do="sign", sign="like").status_code == 400


def test_a_visitor_sees_numbers_and_can_do_nothing(app, people):
    m = say(people.mod, "Am deschis.", "news")
    chief = client(app, "chief@example.ro", ("moderator",), "Chief")
    act(chief, m["id"], "news", do="sign", sign="like", on="1")
    page = people.guest.get("/discutii/news").text
    assert '<span class="hub-sign" role="img"' in page
    assert "/m/" not in page and "hub-signers" not in page and "<button class=\"hub-sign" not in page and "hub-acts" not in page and "hub-reply" not in page
    assert line(people.guest, m["id"], "news")["may"] == {"reply": False, "signs": [], "edit_until": "", "delete": False}
    for path in (f"news/m/{m['id']}", f"news/m/{m['id']}/signs"):
        assert people.guest.get(f"/discutii/{path}", follow_redirects=False).status_code in (303, 404)
        assert people.guest.get(f"/discutii/{path}", headers=SCRIPT, follow_redirects=False).status_code in (303, 404)
    assert post(people.guest, f"news/m/{m['id']}", do="sign", sign="like").status_code == 401
    # where only the team writes, a member reads
    may = line(people.ana, m["id"], "news")["may"]
    assert not may["signs"] and not may["reply"]
    assert act(people.ana, m["id"], "news", do="sign", sign="like", on="1").status_code == 403
    assert answer(people.ana, m["id"], room="news").status_code == 403


def test_every_act_asks_for_the_token_and_for_who_may_read_the_room(people):
    m = say(people.ana, "x")
    for do in ("sign", "edit", "delete", "report", "block"):
        r = people.ion.post(f"/discutii/lounge/m/{m['id']}", data={"do": do, "sign": "like", "body": "y"}, follow_redirects=False)
        assert r.status_code == 403, do
        assert people.ion.post(f"/discutii/help/m/{m['id']}", data={"do": do, "sign": "like"}, headers=csrf(people.ion) | SCRIPT).status_code == 404
        assert people.ion.post(f"/discutii/none/m/{m['id']}", data={"do": do}, headers=csrf(people.ion) | SCRIPT).status_code == 404
    assert line(people.ana, m["id"])["signs"] == []


# --- one's own: corrected, deleted ---------------------------------------------------------------


def test_one_corrects_and_deletes_only_ones_own_and_for_a_while(people):
    m = say(people.ana, "gresit")
    page = people.ana.get(f"/discutii/lounge/m/{m['id']}").text
    assert ">gresit</textarea>" in page and 'value="edit"' in page and 'value="delete"' in page and 'value="report"' not in page
    theirs = people.ion.get(f"/discutii/lounge/m/{m['id']}").text
    assert 'value="edit"' not in theirs and 'value="delete"' not in theirs and 'value="report"' in theirs
    assert act(people.ion, m["id"], do="edit", body="al meu").status_code == 404
    assert act(people.ion, m["id"], do="delete").status_code == 404
    r = post(people.ana, f"lounge/m/{m['id']}", do="edit", body="corect")
    assert r.status_code == 303 and "corect" in shown(people.ion, m["id"]) and "corectat" in shown(people.ion, m["id"])
    # empty: said on the message's own page, with what was written
    r = post(people.ana, f"lounge/m/{m['id']}", do="edit", body="x" * 600)
    assert r.status_code == 400 and "x" * 600 in r.text and "<details" in r.text and " open>" in r.text
    older(people.ana, m["id"], 16)
    assert line(people.ana, m["id"])["may"] == {"reply": True, "signs": [], "edit_until": "", "delete": True}
    late = act(people.ana, m["id"], do="edit", body="prea târziu")
    assert late.status_code == 400 and late.json()["code"]
    assert act(people.ana, m["id"], do="delete").json() == {"id": m["id"], "done": "delete", "line": None}
    assert line(people.ion, m["id"]) is None
    assert people.ana.get(f"/discutii/lounge/m/{m['id']}").status_code == 404
    m = say(people.ana, "încă una")
    assert post(people.ana, f"lounge/m/{m['id']}", do="delete").headers["location"] == "/discutii/lounge#last"


def test_who_was_kept_from_writing_neither_answers_nor_corrects(people):
    mine = say(people.ana, "bună")
    other = say(people.ion, "salut")
    post(people.mod, f"lounge/m/{mine['id']}", do="mute", hours="24")
    may = {m["id"]: m["may"] for m in lines(people.ana)}
    assert not may[mine["id"]]["reply"] and not may[mine["id"]]["edit_until"] and not may[other["id"]]["reply"]
    page = people.ana.get("/discutii/lounge").text
    assert act(people.ana, other["id"], do="sign", sign="like").status_code == 400
    assert "<textarea" not in page and "hub-answering" not in page and 'class="hub-reply"' not in page.split("<template")[0]
    assert act(people.ana, mine["id"], do="edit", body="z").status_code == 400
    assert answer(people.ana, other["id"]).status_code == 400
    assert act(people.ana, mine["id"], do="delete").status_code == 200  # one's own may always be deleted


def test_a_report_keeps_the_words_it_was_made_about(people):
    m = say(people.ana, "vorbă urâtă")
    r = post(people.ion, f"lounge/m/{m['id']}", do="report", why="uite")
    assert r.status_code == 303 and r.headers["location"].endswith("?done=report")
    assert "Mulțumim" in people.ion.get(r.headers["location"]).text
    act(people.ana, m["id"], do="edit", body="vorbă bună")
    page = people.mod.get("/discutii/reports").text
    assert "vorbă urâtă" in page and "vorbă bună" in page and "uite" in page
    act(people.ana, m["id"], do="delete")
    assert "vorbă urâtă" in people.mod.get("/discutii/reports").text
    assert line(people.mod, m["id"]) is None


def test_blocking_from_a_message_says_so_and_takes_what_they_wrote(people):
    m = say(people.ana, "ceva")
    r = post(people.ion, f"lounge/m/{m['id']}", do="block")
    assert r.status_code == 303
    done = people.ion.get(r.headers["location"])
    assert done.status_code == 200 and "Ana" in done.text and "ceva" not in done.text
    assert people.ion.get(f"/discutii/lounge/m/{m['id']}").status_code == 404
    assert line(people.ion, m["id"]) is None


# --- live --------------------------------------------------------------------------------------


def test_each_open_page_is_told_the_line_as_its_reader_sees_it(app, people):
    first = say(people.ana, "Cine vine?")
    act(people.mod, first["id"], do="sign", sign="like", on="1")
    pages = {n: opened(app, getattr(people, n).uid, **more)[1] for n, more in (("ana", {}), ("ion", {"blocked": {f"u{people.mod.uid}"}}), ("mod", {"blocked": {f"u{people.ana.uid}"}}))}
    guest = opened(app, None, "news", ("news",))[1]
    _page, away = opened(app, people.ion.uid, "help")
    got = answer(people.ion, first["id"], "Eu").json()
    told = {n: [json.loads(d) for e, d in heard if e == "said"][-1] for n, heard in pages.items()}
    assert told["ion"]["mine"] and not told["ana"]["mine"] and told["ana"]["quote"]["mine"]
    assert told["mod"]["quote"] == {"id": first["id"], "state": "blocked"}
    assert kinds(away) == [] and guest == []  # (one's own does not count as new)
    act(people.mod, got["id"], do="sign", sign="thanks", on="1")
    told = {n: [json.loads(d) for e, d in heard if e == "changed"][-1] for n, heard in pages.items()}
    assert told["ana"]["signs"] == [{"sign": "thanks", "n": 1, "mine": False}] and told["mod"]["signs"][0]["mine"]
    assert told["ion"]["signs"] == []  # put by one they blocked
    act(people.ana, first["id"], do="edit", body="Cine mai vine?")
    assert first["id"] not in [json.loads(d)["id"] for e, d in pages["mod"] if e == "changed"]  # they blocked its writer
    assert [json.loads(d)["parts"] for e, d in pages["ion"] if e == "changed"][-1] == [{"text": "Cine mai vine?"}]
    assert kinds(away) == []  # a change is no new message
    act(people.ana, first["id"], do="delete")
    assert pages["ana"][-1] == ("gone", json.dumps([first["id"]]))


def test_what_is_told_live_is_what_the_page_is_given_when_it_asks(app, people):
    first = say(people.ana, "Una")
    got = answer(people.ion, first["id"], "Două").json()
    act(people.mod, got["id"], do="sign", sign="like", on="1")
    for c in (people.ana, people.ion, people.mod):
        page, heard = opened(app, c.uid)
        page.write = True
        act(people.ion, got["id"], do="edit", body="Două " + str(c.uid))
        told = next(json.loads(d) for e, d in reversed(heard) if e == "changed")
        asked = line(c, got["id"])
        assert told["key"] == asked["key"] and told["v"] == asked["v"] and told["quote"] == asked["quote"], c.uid
        assert f'data-v="{asked["v"]}" data-key="{asked["key"]}"' in shown(c, got["id"])
        page.shut = True
        app.state.nest.module_state["hub"]["live"].pages.discard(page)


def test_the_other_workers_tell_their_own_readers(app, people):
    """What goes between workers is the facts of a line, for each to be told by whom reads there."""
    m = say(people.ana, "Una")
    live, sent = app.state.nest.module_state["hub"]["live"], []
    here = live._heard
    live._heard = lambda what: (sent.append(json.loads(json.dumps(what))), here(what))
    act(people.ion, m["id"], do="sign", sign="like", on="1")
    live._heard = here
    there = Live()
    there.limits = live.limits
    _p, ion = opened(app, people.ion.uid, live=there)
    _p, mod = opened(app, people.mod.uid, blocked={f"u{people.ion.uid}"}, live=there)
    for what in sent:
        there._heard(what)
    assert json.loads(ion[-1][1])["signs"] == [{"sign": "like", "n": 1, "mine": True}]
    assert json.loads(mod[-1][1])["signs"] == []


def test_a_message_is_newer_with_each_change(people):
    m = say(people.ana, "a")
    v = [line(people.ana, m["id"])["v"]]
    for c, data in ((people.ion, {"do": "sign", "sign": "like", "on": "1"}), (people.ana, {"do": "edit", "body": "b"}), (people.ion, {"do": "sign", "sign": "like", "on": "0"})):
        got = act(c, m["id"], **data).json()["line"]
        assert got["v"] > v[-1]
        v.append(got["v"])


# --- days and groups ------------------------------------------------------------------------------


def test_messages_are_grouped_by_who_when_and_day(people):
    a = [say(people.ana, t)["id"] for t in "abc"]
    b = say(people.ion, "d")["id"]
    older(people.ana, a[0], 24 * 60)
    page = people.ana.get("/discutii/lounge").text.split("<template")[0]
    assert page.count('class="hub-day"') == 2 and "Azi" in page and "Ieri" in page
    head = {i: re.search(rf'<li class="([^"]*)" id="m-{i}"', page)[1].split() for i in (*a, b)}
    assert "hub-follows" not in head[a[0]] and "hub-follows" not in head[a[1]] and "hub-followed" in head[a[1]]
    assert "hub-follows" in head[a[2]] and "hub-follows" not in head[b]
    assert "Ana" in shown(people.ion, a[2])  # its head is in the page all the same


def test_a_day_is_said_by_its_name():
    say_ = lambda text, **k: text.format(**k)  # noqa: E731
    assert date("2026-12-27", "2026-12-27", say_) == "Today" and date("2026-12-26", "2026-12-27", say_) == "Yesterday"
    assert "24" in date("2026-12-24", "2026-12-27", say_) and "2026" not in date("2026-12-24", "2026-12-27", say_)
    assert "2025" in date("2025-12-24", "2026-12-27", say_)


def test_a_line_after_what_is_new_has_its_own_head():
    said = [{"id": i, "name": "Ana", "tone": 1, "day": "2026-12-27", "at": f"2026-12-27T10:0{i}:00Z"} for i in range(1, 4)]
    got = places(said, zone=__import__("zoneinfo").ZoneInfo("UTC"), new=3, _=lambda text, **k: text.format(**k))
    assert [bool(m.get("follows")) for m in got] == [False, True, False]


# --- off, and what it costs ---------------------------------------------------------------------------


def test_with_nothing_set_the_room_and_what_is_told_are_as_they_were(tmp_path):
    app = site(tmp_path, APP)
    ana, ion = client(app, "ana@example.ro", name="Ana"), client(app, "ion@example.ro", name="Ion")
    _page, heard = opened(app, ion.uid)
    m = say(ana, "Bună")
    assert set(m) == {"id", "name", "letter", "tone", "icon", "staff", "marks", "at", "time", "parts", "cards", "mine"} - ({"icon"} if "icon" not in m else set())
    assert set(json.loads(heard[-1][1])) == set(m) - {"mine"} and [set(x) for x in lines(ion)] == [set(m)]
    page = ion.get("/discutii/lounge").text
    for new in ("data-v=", "data-key=", "hub-answering", "hub-acts", "hub-signs", "hub-day", "data-days", "data-now", "reply_to", "hub-reply", "hub-sheet"):
        assert new not in page, new
    for do in ("sign", "edit", "delete"):
        assert act(ana, m["id"], do=do, body="x", sign="like").status_code == 400
    assert ion.get(f"/discutii/lounge/m/{m['id']}/signs").status_code == 404
    assert "hub-doings" not in ion.get(f"/discutii/lounge/m/{m['id']}").text
    assert [x["parts"][0]["text"] for x in lines(ion)] == ["Bună"]


def test_a_room_costs_the_same_few_queries_however_many_were_answered_and_signed(people):
    asked = []
    event.listen(people.ana.db.engine(), "before_cursor_execute", lambda c, cur, q, *a: asked.append(q))
    first = say(people.ana, "Una")
    answer(people.ion, first["id"])
    people.mod.get("/discutii/lounge")
    asked.clear()
    people.mod.get("/discutii/lounge")
    few = len(asked)
    with people.ana.db.session() as s, s.begin():
        for i in range(40):
            m = ChatMessage(room="hub.lounge", speaker=f"u{people.ana.uid}", name="Ana", body=f"r {i}", created_at=utcnow(), user_id=people.ana.uid, reply_to=first["id"])
            s.add(m)
            s.flush()
            s.add_all(ChatSign(message_id=m.id, speaker=f"u{c.uid}", user_id=c.uid, name="x", sign="like") for c in (people.ion, people.mod))
    people.mod.get("/discutii/lounge")
    asked.clear()
    people.mod.get("/discutii/lounge")
    assert len(asked) <= few + 1
    assert len(lines(people.mod)) == 42 and people.mod.db.session().scalar(select(ChatSign.message_id).limit(1))
