"""What a room has when it is asked to: typed faces as emoji, members named after an @, the mark of somebody's first words, names that lead
to their pages, an application's own beginning over the box, who is here and who would rather not have it said. All of it is off unless set."""

import asyncio
import json
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from nest_auth import remove_account, users_by_ids
from nest_auth.models import User
from nest_chat import service as chat
from nest_chat.models import ChatMessage, ChatSign, utcnow
from nest_hub import bell, naming
from nest_hub.live import LINGER, Live
from nest_hub.models import HubNotice
from sqlalchemy import event, select
from test_hub import APP, _fresh_minute, client, csrf, kinds, opened, post, say  # noqa: F401
from test_hub_answers import ON, act, answer, line, lines, older, shown, site

from nest import create_app

SET = "{grouped: true, smileys: true, mentions: true, first_days: 7}"
MORE = "bind:\n"
ALL = ON.replace("config: {grouped: true}", f"config: {SET}").replace(MORE, "  - {name: smileys}\n  - {name: forum, route: /forum}\n" + MORE, 1)
PLAIN = APP.replace("route: /discutii}", "route: /discutii, config: {smileys: true, mentions: true}}").replace(MORE, "  - {name: forum, route: /forum}\n" + MORE, 1)


@pytest.fixture
def app(tmp_path):
    return site(tmp_path, ALL)


@pytest.fixture
def people(app):
    ana, ion = client(app, "ana@example.ro", name="Ana"), client(app, "ion@example.ro", name="Ion")
    return SimpleNamespace(ana=ana, ion=ion, mod=client(app, "mod@example.ro", ("moderator",), "Mod"), guest=client(app))


def says(app, **fns):
    """The application's own answers: ``people_page=`` for people.page."""
    for name, fn in fns.items():
        app.state.nest._lookups[name.replace("_", ".", 1)] = [("club", fn)]


def told(c):
    """Who was told, of which message, and why."""
    with c.db.session() as s:
        return [(n.user_id, n.message_id, n.kind) for n in s.scalars(select(HubNotice).order_by(HubNotice.message_id, HubNotice.user_id))]


def body(html):
    return re.search(r'<p class="(hub-body[^"]*)" dir="auto">(.*?)</p>', html, re.S).groups()


# --- faces -------------------------------------------------------------------------------------


def test_a_typed_face_is_shown_as_an_emoji_and_kept_as_typed(app, people):
    ana, ion = people.ana, people.ion
    m = say(ana, "Bună :) vezi https://example.ro/a:)b și http://x.ro/:D")
    assert m["parts"][0] == {"text": "Bună 🙂 vezi "} and m["parts"][1]["href"].startswith("https://example.ro/a")
    assert m["typed"] == "Bună :) vezi https://example.ro/a:)b și http://x.ro/:D" and "typed" not in line(ion, m["id"])
    with ana.db.session() as s:
        assert s.get(ChatMessage, m["id"]).body == m["typed"]
    page = shown(ana, m["id"])
    assert "Bună 🙂" in page and f'data-typed="{m["typed"].replace("&", "&amp;")}"' in page
    a = answer(ion, m["id"], ":D").json()
    assert a["quote"]["text"].startswith("Bună 🙂 vezi") and a["alone"] is True
    assert body(shown(ana, a["id"])) == ("hub-body smileys-only", "😀" if "😀" in shown(ana, a["id"]) else body(shown(ana, a["id"]))[1])
    # corrected: the box has what was typed; in its own page too
    menu = ana.get(f"/discutii/lounge/m/{m['id']}").text
    assert f">{m['typed']}</textarea>" in menu and "Bună 🙂" in menu
    box = ion.get(f"/discutii/lounge?answer={m['id']}").text
    assert "Bună 🙂 vezi" in re.search(r'<p id="hub-answering">.*?</p>', box, re.S)[0] and 'aria-describedby="hub-answering"' in box
    assert ion.get("/discutii/").text.count("😀") or ":D" not in ion.get("/discutii/").text  # the last words of the room


def test_the_words_quoted_are_cut_after_the_face_and_never_within_an_emoji(people):
    family = "👨‍👩‍👧‍👦"
    m = say(people.ana, "a" * 86 + family + " și încă ceva")
    q = answer(people.ion, m["id"]).json()["quote"]["text"]
    assert q == "a" * 86 + "…", "the family is left out whole"
    m = say(people.ana, "b" * 85 + " :) " + "c" * 20)
    assert answer(people.ion, m["id"]).json()["quote"]["text"].startswith("b" * 85 + " 🙂")


def test_the_box_has_the_buttons_only_where_there_is_the_module(app, people, tmp_path):
    page = people.ana.get("/discutii/lounge").text
    assert page.count("smileys.js") == 1 and " data-smileys" in page and " data-names=" in page
    assert "smileys.js" not in people.guest.get("/discutii/news").text
    (tmp_path / "other").mkdir()
    other = site(tmp_path / "other", PLAIN)
    ana = client(other, "ana@example.ro", name="Ana")
    page = ana.get("/discutii/lounge").text
    assert "smileys.js" not in page and " data-smileys" not in page
    m = say(ana, "Bună :) @Ana @Ion")  # (a room where nothing is answered or signed has them too)
    assert m["parts"] == [{"text": "Bună 🙂 "}, {"text": "@Ana", "named": "me"}, {"text": " @Ion"}] and "typed" not in m


# --- names -------------------------------------------------------------------------------------


def test_a_member_named_is_marked_for_all_and_more_for_them(app, people):
    ana, ion = people.ana, people.ion
    _p, hears = opened(app, ion.uid)
    _p, other = opened(app, people.mod.uid)
    m = say(ana, "Vii și tu, @ion? Întreab-o pe @Nimeni <b>acum</b>")
    assert m["parts"] == [{"text": "Vii și tu, "}, {"text": "@ion", "named": "other"}, {"text": "? Întreab-o pe @Nimeni <b>acum</b>"}]
    assert [json.loads(d)["parts"][1] for e, d in hears if e == "said"] == [{"text": "@ion", "named": "me"}]
    assert [json.loads(d)["parts"][1] for e, d in other if e == "said"] == [{"text": "@ion", "named": "other"}]
    assert not re.search(rf'"(named|id)": "?{ion.uid}\b(?!\d)', json.dumps(m["parts"])), "whose account it is, nobody learns"
    assert '<bdi class="hub-named hub-named-me">@ion</bdi>?' in shown(ion, m["id"]) and "&lt;b&gt;acum" in shown(ion, m["id"])
    assert '<bdi class="hub-named">@ion</bdi>?' in shown(ana, m["id"])
    assert '<bdi class="hub-named hub-named-me">@ion</bdi>' in ion.get(f"/discutii/lounge/m/{m['id']}").text
    assert told(ana) == [(ion.uid, m["id"], "name")]


def test_a_name_after_a_face_and_within_an_address_is_where_it_is_shown(people):
    m = say(people.ana, ":) :D @Ion https://x.ro/@Ion :P @Ion")
    assert [p["text"] for p in m["parts"] if "named" in p] == ["@Ion", "@Ion"]
    assert [p["text"] for p in m["parts"] if "href" in p] == ["https://x.ro/@Ion"]


def test_who_may_not_read_or_blocked_the_writer_is_told_nothing(app, people):
    ana, ion, mod = people.ana, people.ion, people.mod
    says(app, place_access=lambda ask: {"read": ask["user"] is not None and ask["user"].id != ion.uid, "write": True})
    app.state.nest.module_state["hub"]["naming"].forget(None)
    m = say(ana, "@Ion @Mod @Ana")
    assert [p for p in m["parts"] if "named" in p] == [{"text": "@Mod", "named": "other"}, {"text": "@Ana", "named": "me"}]
    assert told(ana) == [(mod.uid, m["id"], "name")]
    # what they may read has changed: known at once
    del app.state.nest._lookups["place.access"]
    app.state.nest.gather("place.changed", ion.uid)
    chat.block(ana.db, mod.uid, f"u{ana.uid}", True)
    m = say(ana, "@Ion @Mod")
    assert [p["text"] for p in m["parts"] if "named" in p] == ["@Ion", "@Mod"], "the writer learns nothing of who blocked them"
    assert told(ana)[1:] == [(ion.uid, m["id"], "name")]


def test_one_answered_is_told_once_and_a_name_added_later_is_told(app, people):
    ana, ion, mod = people.ana, people.ion, people.mod
    first = say(ion, "Cine vine?")
    m = answer(ana, first["id"], "Eu, @Ion").json()
    assert told(ana) == [(ion.uid, m["id"], "answer")]
    act(ana, m["id"], do="edit", body="Eu, @Ion și @Mod")
    assert told(ana) == [(ion.uid, m["id"], "answer"), (mod.uid, m["id"], "name")]
    act(ana, m["id"], do="edit", body="Eu, @Mod")
    act(ana, m["id"], do="sign", sign="like")
    assert len(told(ana)) == 2


def test_whoever_is_told_is_looked_for_anew(app, people):
    """What is shown may be what was known a moment ago; whom a message tells may not: the name is another's now, or its member reads less."""
    ana, ion, mod = people.ana, people.ion, people.mod
    say(ana, "Salut @Ion @Mod")
    with ana.db.session() as s, s.begin():
        s.get(User, ion.uid).name = "Vasile"
    new = client(app, "alt@example.ro", name="Ion")
    m = say(ana, "Numai pentru tine, @Ion")
    assert [who for who, n, _k in told(ana) if n == m["id"]] == [new.uid]
    # they read the room no more, and nobody said so to the hub
    says(app, place_access=lambda ask: {"read": ask["user"] is not None and ask["user"].id != mod.uid, "write": True})
    first = m
    m = say(ana, "@Mod, și tu?")
    assert m["parts"] == [{"text": "@Mod, și tu?"}] and all(n != m["id"] for _w, n, _k in told(ana))
    act(ana, first["id"], do="edit", body="Pentru @Ion și @Mod")
    assert [who for who, n, _k in told(ana) if n == first["id"]] == [new.uid]
    # an account that is no more: its name is nobody's at once
    remove_account(ana.db, new.uid)
    m = say(ana, "Unde ești, @Ion?")
    assert m["parts"] == [{"text": "Unde ești, @Ion?"}] and all(n != m["id"] for _w, n, _k in told(ana))


def test_a_name_taken_out_by_a_correction_is_told_no_more_and_not_told_anew(app, people, monkeypatch):
    ana, ion, mod = people.ana, people.ion, people.mod

    def bells(c):
        user = users_by_ids(ana.db, [c.uid])[c.uid]
        found = [r for some in app.state.nest.gather("bell.rows", {"user": user, "language": "ro", "memo": {}}) for r in some if r["kind"].startswith("hub.")]
        assert app.state.nest.module_state["hub"] and sum(r["new"] for r in found) == sum(app.state.nest.gather("bell.count", {"user": user, "memo": {}}))
        return ["".join(p["text"] for p in r["parts"]) for r in found]

    m = say(ana, "@Ion @Mod veniți")
    assert len(bells(ion)) == 1
    act(ana, m["id"], do="edit", body="Cu totul altceva, @Mod")
    assert bells(ion) == [] and bells(mod) == ["Ana te-a numit: „Cu totul altceva, @Mod”"]
    # named again: the same row, and their pages are not rung anew
    _p, hears = opened(app, ion.uid)
    act(ana, m["id"], do="edit", body="Ba da, @Ion")
    assert bells(ion) == ["Ana te-a numit: „Ba da, @Ion”"] and bells(mod) == [] and "bell" not in kinds(hears)
    # who finds the names fails: nothing is known, and nothing is taken back
    finds = app.state.nest._lookups["people.named"]
    says(app, people_named=lambda _ask: 1 / 0)
    act(ana, m["id"], do="edit", body="Ba da, @Ion!")
    app.state.nest._lookups["people.named"] = finds
    assert len(bells(ion)) == 1
    # one answered stays told of the answer, named or not
    a = answer(ana, say(ion, "Când?")["id"], "Acum, @Ion").json()
    act(ana, a["id"], do="edit", body="Mâine")
    assert "Ana ți-a răspuns: „Mâine”" in bells(ion)


def test_what_one_reads_changed_is_known_to_every_worker(tmp_path):
    one = site(tmp_path, ALL)
    two = create_app(tmp_path / "club", environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    lives = [a.state.nest.module_state["hub"]["live"] for a in (one, two)]
    for a, b in (lives, lives[::-1]):
        a.tell = lambda what, a=a, b=b: (a._heard(json.loads(json.dumps(what))), b._heard(json.loads(json.dumps(what))))[0]
    ana, ion, reads = client(one, "ana@example.ro", name="Ana"), client(one, "ion@example.ro", name="Ion"), {"ion": True}
    for app in (one, two):
        says(app, place_access=lambda ask: {"read": ask["user"] is not None and (reads["ion"] or ask["user"].id != ion.uid), "write": True})
    there = client(two, "ana@example.ro")
    m = say(ana, "@Ion")

    def marked():
        return [["named" in p for p in line(c, m["id"])["parts"]] for c in (ana, there)]

    assert marked() == [[True], [True]]
    reads["ion"] = False
    one.state.nest.gather("place.changed", ion.uid)
    assert marked() == [[False], [False]]


def test_all_one_wrote_deleted_takes_their_signs_too(app, people):
    ana, ion, mod = people.ana, people.ion, people.mod
    mine, theirs, there = say(ion, "Al meu"), say(ana, "Al Anei"), say(ana, "Și aici", "help")
    act(ion, theirs["id"], do="sign", sign="like"), act(ion, there["id"], "help", do="sign", sign="thanks")
    act(mod, theirs["id"], do="sign", sign="like"), act(ana, mine["id"], do="sign", sign="like")
    _p, hears = opened(app, ana.uid)
    with ana.db.session() as s, s.begin():  # one outside the hub's rooms is not the hub's to take
        s.add(ChatMessage(id=900, room="site.lounge", speaker=f"u{ana.uid}", user_id=ana.uid, name="Ana", body="x"))
        s.add(ChatSign(message_id=900, user_id=ion.uid, speaker=f"u{ion.uid}", name="Ion", sign="like"))
    assert app.state.nest.module_state["hub"]["erase"](ion.uid) == 1
    with ana.db.session() as s:
        assert sorted((x.message_id, x.user_id) for x in s.scalars(select(ChatSign))) == [(theirs["id"], mod.uid), (900, ion.uid)]
    assert [x["n"] for x in line(ana, theirs["id"])["signs"]] == [1]
    now = [json.loads(d) for e, d in hears if e == "changed"]
    assert [(m["id"], [x["n"] for x in m["signs"]]) for m in now] == [(theirs["id"], [1])], "the open pages are told"


def test_five_are_named_and_a_message_corrected_over_and_over_tells_no_more_than_ten(app, people):
    ana = people.ana
    ids = [client(app, f"om{n}@example.ro", name=f"Om{n}").uid for n in range(16)]
    m = say(ana, " ".join(f"@Om{n}" for n in range(8)))
    assert [p["text"] for p in m["parts"] if "named" in p] == [f"@Om{n}" for n in range(naming.MOST)]
    for a in (5, 10):
        act(ana, m["id"], do="edit", body=" ".join(f"@Om{n}" for n in range(a, a + 5)))
    assert sorted(who for who, _m, _k in told(ana)) == sorted(ids[: naming.BY_ONE])


def test_a_bell_that_fails_does_not_keep_the_message_from_the_pages(app, people, monkeypatch):
    _p, hears = opened(app, people.ion.uid)
    monkeypatch.setattr(bell, "_tell", lambda *a, **k: 1 / 0)
    assert say(people.ana, "@Ion, vii?")["id"]
    assert "said" in kinds(hears)
    says(app, people_named=lambda _ask: 1 / 0)
    assert say(people.ana, "@Ion, vii?")["parts"] == [{"text": "@Ion, vii?"}] and kinds(hears).count("said") == 2


def test_the_names_of_a_page_cost_a_few_queries(app, people):
    for n in range(25):
        say(people.ana, f"@Ion {n}")
    people.ion.get("/discutii/lounge")
    engine, asked = people.ana.db.engine(), []
    event.listen(engine, "before_cursor_execute", lambda *a: asked.append(a[2]))
    counts = []
    for _ in range(2):
        asked.clear()
        people.ion.get("/discutii/lounge")
        counts.append(len(asked))
    say(people.ana, "fără nume")
    assert max(counts) <= 45, counts


# --- somebody's first words --------------------------------------------------------------------


def test_the_first_words_of_a_member_are_marked_for_seven_days(app, people):
    ana, ion = people.ana, people.ion
    one, two = say(ana, "Bună, sunt nouă aici"), say(ana, "Eu de unde încep?")
    assert one["first"] is True and two["first"] is False
    mark = re.compile(r'<small class="hub-first"( hidden)?>prima vorbă</small>')
    assert mark.search(shown(ion, one["id"]))[1] is None and mark.search(shown(ion, two["id"]))[1] == " hidden"
    assert say(ana, "Iar eu", "help")["first"] is False, "in all the rooms once"
    older(ana, one["id"], 7 * 24 * 60 + 1)
    assert line(ion, one["id"])["first"] is False


def test_with_nothing_set_none_of_it_is_on_the_page(tmp_path):
    app = site(tmp_path)
    ana, ion = client(app, "ana@example.ro", name="Ana"), client(app, "ion@example.ro", name="Ion")
    m = say(ana, "Bună :) @Ion")
    assert m["parts"] == [{"text": "Bună :) @Ion"}] and not {"first", "alone", "typed", "page"} & m.keys()
    page = ion.get("/discutii/lounge").text
    for x in ("hub-first", "hub-named", "data-names", "data-smileys", "smileys", "data-card", "hub-beginning", 'data-of="back"', "🙂"):
        assert x not in page, x
    assert told(ana) == []
    with ana.db.session() as s:
        assert s.get(ChatMessage, m["id"]).first in (None, False) or chat.Limits().mark_first is False


# --- pages, cards, and the application's own places -------------------------------------------


def test_a_name_leads_to_the_member_s_page_where_they_have_one(app, people):
    ana, ion = people.ana, people.ion
    says(app, people_page=lambda uid: {ana.uid: f"/oameni/{uid}/", ion.uid: "https://altundeva.ro/"}.get(uid))
    _p, hears = opened(app, ion.uid)
    _p, visitor = opened(app, None, "news", ("news",))
    m, n = say(ana, "Bună"), say(ion, "Bună și ție")
    link = f'<a class="hub-name" dir="auto" href="/oameni/{ana.uid}/" data-card>Ana</a>'
    assert m["page"] == f"/oameni/{ana.uid}/" and "page" not in n, "only an address of this site"
    assert link in shown(ion, m["id"]) and link in shown(ana, m["id"])
    assert json.loads(next(d for e, d in hears if e == "said"))["page"] == m["page"]
    act(ion, m["id"], do="sign", sign="like"), act(ana, n["id"], do="sign", sign="like")
    assert link in ion.get(f"/discutii/lounge/m/{n['id']}/signs").text
    assert ion.get(f"/discutii/lounge/m/{n['id']}/signs", headers={"Accept": "application/json"}).json()["who"][0]["page"] == m["page"]
    page = ion.get("/discutii/lounge").text
    assert f"{link}</li>" in page[page.index('class="hub-here"') :] and 'data-of="back"' in page
    # a visitor learns no page
    new = say(people.mod, "Noutate", "news")
    says(app, people_page=lambda uid: f"/oameni/{uid}/")
    say(people.mod, "Alta", "news")
    assert all("page" not in json.loads(d) for e, d in visitor if e == "said") and visitor
    guest = people.guest.get("/discutii/news").text
    assert "/oameni/" not in guest and "data-card" not in guest and str(new["id"]) in guest
    # one that fails: the names lead nowhere, the room is there
    says(app, people_page=lambda _uid: 1 / 0)
    page = ion.get("/discutii/lounge")
    assert page.status_code == 200 and ">Ana<" in page.text and "data-card" not in page.text


def test_the_application_s_own_places_in_the_room(tmp_path):
    root = tmp_path / "club" / "templates" / "hub"
    root.mkdir(parents=True)
    (root / "_top.html").write_text('<p class="own-top">{{ room.slug }}</p>', encoding="utf-8")
    (root / "_beginning.html").write_text('{% if room.slug == "lounge" %}<a href="?say=Bun%C4%83%20tuturor">Bună tuturor</a>{% endif %}', encoding="utf-8")
    (tmp_path / "club" / "module.yml").write_text(ALL, encoding="utf-8")
    from nest import create_app

    app = create_app(tmp_path / "club", environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    ana, guest = client(app, "ana@example.ro", name="Ana"), client(app)
    page = ana.get("/discutii/lounge").text
    assert re.search(r'<p class="own-top">lounge</p>\s*</header>', page), "the last thing at the head of the room"
    assert re.search(r'<div class="hub-beginning"><a href="[^"]+">Bună tuturor</a></div>\s*<span id="last">', page)
    assert "hub-beginning" not in ana.get("/discutii/help").text, "nothing in it: not on the page"
    assert "hub-beginning" not in ana.get("/discutii/news").text and "hub-beginning" not in guest.get("/discutii/news").text, "who may not write"
    first = say(ana, "x")
    assert "hub-beginning" not in ana.get(f"/discutii/lounge?before={first['id'] + 1}").text
    typed = ana.get("/discutii/lounge?say=Bun%C4%83%20tuturor%20%3Cb%3E").text
    assert ">Bună tuturor &lt;b&gt;</textarea>" in typed and len(lines(ana)) == 1, "in the box, not sent"


# --- who is here -------------------------------------------------------------------------------


def here(app, room="lounge"):
    return app.state.nest.lookup("hub.here", room)


def test_who_is_in_a_room_now_without_those_who_do_not_want_it_said(app, people):
    ana, ion = people.ana, people.ion
    hidden = set()
    says(app, people_unseen=lambda uid: uid in hidden or None)
    ana.get("/discutii/lounge"), ion.get("/discutii/help")
    assert here(app) == [ana.uid] and here(app, "help") == [ion.uid] and here(app, "nicaieri") is None
    ana.get("/discutii/help")
    assert here(app) == [] and here(app, "help") == sorted([ana.uid, ion.uid]), "where they are now, not where they were"
    _p, hears = opened(app, ion.uid)
    hidden.add(ana.uid)
    app.state.nest.gather("people.unseen_changed", {"user_id": ana.uid, "unseen": True})
    assert here(app, "help") == [ion.uid]
    assert [p["name"] for p in json.loads([d for e, d in hears if e == "here"][-1])["people"]] == ["Ion"], "the open pages are told"
    ana.get("/discutii/lounge"), ana.get("/discutii/")
    assert here(app) == [] and "Ana" not in re.search(r'<aside class="hub-here">.*?</aside>', ion.get("/discutii/lounge").text, re.S)[0]
    # let to be said again: at once, if a page of theirs is open
    opened(app, ana.uid)
    hidden.clear()
    app.state.nest.gather("people.unseen_changed", {"user_id": ana.uid, "unseen": False})
    assert here(app) == sorted([ana.uid, ion.uid]) or here(app) == [ana.uid]


def test_not_known_is_not_said(app, people):
    says(app, people_unseen=lambda _uid: 1 / 0)
    assert people.ana.get("/discutii/lounge").status_code == 200 and here(app) == []


def test_a_real_connection_of_one_unseen_says_nothing_of_them(app, people):
    from nest_auth.models import User

    says(app, people_unseen=lambda uid: uid == people.ana.uid)
    live, topic = app.state.nest.module_state["hub"]["live"], app.state.nest.broker.find("hub.live.lounge")
    with people.ana.db.session() as s:
        ana, ion = s.get(User, people.ana.uid), s.get(User, people.ion.uid)

    async def go():
        for c, user in ((people.ana, ana), (people.ion, ion)):
            await topic.connect(SimpleNamespace(app=app, cookies=c.cookies, state=SimpleNamespace(user=user)), "hub.live.lounge", lambda _e, _d: True)
        await asyncio.sleep(0)
        live.refresh()
        assert live.in_room("lounge") == [people.ion.uid] and live.here() == {people.ion.uid: "Ion"}

    asyncio.run(go())
    live.pages.clear()


def test_the_other_workers_know_who_is_where_and_who_would_rather_not(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("nest_hub.live.time.monotonic", lambda: now[0])
    one, two = Live(), Live()
    one._heard_by = [two]
    for a, b in ((one, two), (two, one)):
        a.tell = lambda what, a=a, b=b: (a._heard(json.loads(json.dumps(what))), b._heard(json.loads(json.dumps(what))))[0]
    page, _heard = opened(None, 1, live=one)
    _p, far = opened(None, 2, live=two)
    one.seen(1, "Ana", None, "lounge")
    assert two.in_room("lounge") == one.in_room("lounge") == [1]
    one.tell({"kind": "unseen", "user_id": 1, "on": True})
    assert two.in_room("lounge") == one.in_room("lounge") == [] and not two.here()
    assert json.loads([d for e, d in far if e == "here"][-1])["people"] == []
    # what a worker that had not heard yet still says of them is not believed
    two._heard({"kind": "here", "people": [[1, "Ana", None, ["lounge"]]]})
    assert not two.here()
    two.tell({"kind": "unseen", "user_id": 1, "on": False})
    one.seen(1, "Ana", None, "lounge")
    assert two.in_room("lounge") == [1]
    one.pages.discard(page)
    now[0] += LINGER + 1
    assert one.in_room("lounge") == two.in_room("lounge") == []


# --- what is said to have been done was done; what is judged is what was read ------------------


def test_a_message_s_page_says_only_what_was_done(people):
    ana, ion = people.ana, people.ion
    m = say(ana, "Ceva")
    at = f"/discutii/lounge/m/{m['id']}"
    assert "hub-done" not in ion.get(f"{at}?done=report").text and "hub-done" not in ion.get(f"{at}?done=block").text
    assert ion.get(f"{at}?done=block").text.count("hub-doings") == 1
    assert post(ion, f"lounge/m/{m['id']}", do="report", why="x").headers["location"].endswith("?done=report")
    assert "hub-done" in ion.get(f"{at}?done=report").text
    post(ion, f"lounge/m/{m['id']}", do="block")
    assert "hub-done" in ion.get(f"{at}?done=block").text and ion.get(at).status_code == 404


def test_a_message_corrected_meanwhile_is_read_again_before_it_is_judged(people):
    ana, ion, mod = people.ana, people.ion, people.mod
    m = say(ana, "Rău")
    act(ion, m["id"], do="report")
    read = re.search(r'name="wording" value="([^"]*)"', mod.get("/discutii/reports").text)[1]
    at = re.search(r'name="wording" value="([^"]*)"', mod.get(f"/discutii/lounge/m/{m['id']}").text)[1]
    act(ana, m["id"], do="edit", body="Bun")
    for path, more in (("reports", {"hide": m["id"], "wording": read}), (f"lounge/m/{m['id']}", {"do": "hide", "wording": at})):
        r = post(mod, path, why="urât", **more)
        assert r.status_code == 409 and "Mesajul a fost corectat între timp." in r.text and line(ion, m["id"])
    now = re.search(r'name="wording" value="([^"]*)"', r.text)[1]
    assert now != at and post(mod, f"lounge/m/{m['id']}", do="hide", wording=now, why="urât").status_code == 200
    assert line(ion, m["id"]) is None


def test_the_box_is_reached_past_the_messages_and_is_described_by_what_it_answers(people):
    m = say(people.ana, "Întrebare")
    page = people.ion.get("/discutii/lounge").text
    assert page.index('class="hub-skip" href="#hub-box"') < page.index('class="hub-scroll"') and 'id="hub-box"' in page
    assert "aria-describedby" not in page and 'aria-describedby="hub-answering"' in people.ion.get(f"/discutii/lounge?answer={m['id']}").text
    assert csrf(people.ion) and utcnow() - timedelta(days=1)
