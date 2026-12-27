"""The list of rooms with their last words: who may see which, the quiet ones folded, who is here, what the open pages are told; the
line pinned at the head of a room; the first messages nobody answered. All of it off unless set, but for the pinned line."""

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from nest_chat import service as chat
from nest_chat.models import ChatMessage, utcnow
from nest_hub import first_words, keeping, listing
from nest_hub.catalogue import Catalogue
from nest_hub.live import Live, Page
from sqlalchemy import event
from test_hub import Now, _fresh_minute, client, csrf, post, say  # noqa: F401
from test_hub_answers import ON, act, answer, site

LIST = ON.replace("config: {grouped: true}", "config: {grouped: true, last_words: true, quiet_days: 7}")
SPACES = LIST.replace("""    - title: {ro: Clubul, en: The club}
""", """    - title: {ro: Clubul, en: The club}
      key: club
""")  # fmt: skip


@pytest.fixture
def app(tmp_path):
    return site(tmp_path, SPACES)


@pytest.fixture
def people(app):
    ana, ion = client(app, "ana@example.ro", name="Ana"), client(app, "ion@example.ro", name="Ion")
    return SimpleNamespace(ana=ana, ion=ion, mod=client(app, "mod@example.ro", ("moderator",), "Mod"), guest=client(app))


def row(page, room):
    """What the list says of a room: its last words, when, how many new, folded or not. None: it is not there."""
    m = re.search(rf'<li data-n="\d+" data-space="\d+"><a class="([^"]*)"[^>]*data-room="{room}".*?</li>', page, re.S)
    if not m:
        return None
    said = re.search(r'<span class="hub-last">(.*?)</span>\s*<span class="hub-count"[^>]*?( hidden)?>(\d+\+?)', m[0], re.S)
    text = " ".join(re.sub(r"<[^>]+>", "", said[1]).split())
    quiet = page.find('class="hub-quiet"')
    return SimpleNamespace(text=text, when=re.search(r'hub-when"[^>]*>([^<]*)<', m[0])[1], new=0 if said[2] else int(said[3].rstrip("+")), quiet=0 < quiet < m.start())


def back(c, id_, **ago):
    with c.db.session() as s, s.begin():
        s.get(ChatMessage, id_).created_at -= timedelta(**ago)


def page(c, room=""):
    return c.get(f"/discutii/{room}").text


# --- the list -----------------------------------------------------------------------------------


def test_the_last_words_of_each_room_for_who_reads(people):
    page(people.ana), page(people.mod)  # at a first visit all that was said counts as read
    say(people.ana, "Întâi")
    m = say(people.ion, "Merg  la\ntârg <b>azi</b> :)")
    said = row(page(people.ana), "lounge")
    assert said.text == "Ion: Merg la târg &lt;b&gt;azi&lt;/b&gt; :)" and said.when == "acum" and said.new == 1 and not said.quiet
    assert row(page(people.ana), "help").text == "Încă nicio vorbă"
    back(people.ana, m["id"], minutes=5)
    assert row(page(people.ana, "help"), "lounge").when == "acum 5 min"
    # of one blocked, hidden or deleted: the one before, or nothing
    post(people.mod, f"lounge/m/{m['id']}", do="block")
    assert row(page(people.mod), "lounge").text == "Ana: Întâi"
    act(people.ion, m["id"], do="delete")
    first = row(page(people.ion), "lounge")
    assert first.text == "Ana: Întâi"
    with people.ana.db.session() as s, s.begin():
        for x in s.query(ChatMessage):
            x.hidden = True
    assert row(page(people.ion), "lounge").text == "Încă nicio vorbă"


def test_a_visitor_and_a_member_see_their_own_rooms_alone(tmp_path):
    app = site(tmp_path, SPACES.replace("title: Ajutor, colour: green}", "title: Ajutor, read: staff}"))
    ana, mod, guest = client(app, "ana@example.ro", name="Ana"), client(app, "mod@example.ro", ("moderator",), "Mod"), client(app)
    say(mod, "Ale echipei", "help"), say(mod, "Pentru toți", "news"), say(mod, "Pentru membri", "lounge")
    assert row(page(ana), "help") is None and "Ale echipei" not in page(ana) and row(page(ana), "lounge").text == "Mod: Pentru membri"
    assert row(page(guest), "news").text == "Mod: Pentru toți" and "Pentru membri" not in page(guest) and "aici acum" in page(guest)
    assert re.search(r'class="hub-alive" hidden', page(guest))
    # the script's own question, for the list alone
    r = ana.get("/discutii/?list=lounge")
    assert r.status_code == 200 and r.text.lstrip().startswith("<nav") and 'aria-current="page"' in r.text and "<html" not in r.text
    assert ana.get("/discutii/?list=help").status_code == 404 == ana.get("/discutii/?list=never").status_code
    assert ana.get("/discutii/?list=-").text.count("aria-current") == 0


def test_rooms_silent_for_a_week_are_folded_and_come_out_by_themselves(people):
    a, b = say(people.ion, "Demult"), say(people.ion, "Tot demult", "help")
    page(people.ana, "lounge"), page(people.ana, "help")  # read
    assert not row(page(people.ana), "lounge").quiet and not row(page(people.ana), "help").quiet
    back(people.ana, a["id"], days=8)
    out = page(people.ana)
    assert row(out, "lounge").quiet and not row(out, "help").quiet and row(out, "news").quiet  # nothing was ever said there
    assert "Mai liniștite (<span>2</span>)" in out
    assert not row(page(people.ana, "lounge"), "lounge").quiet  # nor the one they are in
    n = say(people.ion, "Iar aici")
    back(people.ana, n["id"], days=8)
    assert row(page(people.ana), "lounge").new == 1 and not row(page(people.ana), "lounge").quiet  # something new, however old
    page(people.ana, "lounge")
    assert row(page(people.ana), "lounge").quiet
    back(people.ana, b["id"], days=9)
    out = page(people.ana)
    assert not any(row(out, r).quiet for r in ("news", "lounge", "help")) and 'class="hub-quiet" hidden' in out  # all are: none is


def test_a_room_just_made_is_not_quiet_and_one_closed_is(app, people):
    nest = app.state.nest
    say(people.ana, "Aici", "help")
    keeping.make(nest, "club", {"ro": "Grădina"})
    assert not row(page(people.ana), "gradina").quiet
    say(people.ana, "Flori", "gradina")
    keeping.close(nest, "gradina")
    out = row(page(people.ana), "gradina")
    assert out.quiet and out.text == "Ana: Flori"


def test_the_words_of_a_time(app):
    zone, nest = ZoneInfo("Europe/Bucharest"), app.state.nest
    _ = nest.catalogs.translator("ro").scoped("hub")[0]
    now = datetime(2027, 1, 20, 18, 0)  # 20:00 there, a Wednesday
    said = {
        timedelta(seconds=30): "acum", timedelta(minutes=5): "acum 5 min", timedelta(minutes=59, seconds=59): "acum 59 min",
        timedelta(hours=1): "19:00", timedelta(hours=20): "00:00", timedelta(hours=20, minutes=1): "ieri", timedelta(days=2): "luni",
        timedelta(days=6): "joi", timedelta(days=7): "13 ian.", timedelta(days=30): "21 dec. 2026", timedelta(seconds=-5): "acum",
    }  # fmt: skip
    assert {k: listing.ago(now - k, now, zone, _) for k in said} == said
    assert listing.ago(datetime(2027, 1, 19, 21, 50), datetime(2027, 1, 19, 22, 10), zone, _) == "acum 20 min"  # over midnight
    assert [listing.short(_(m)) for m in ("May", "September")] == ["mai", "sep."]
    en = nest.catalogs.translator("en").scoped("hub")[0]
    assert listing.ago(now - timedelta(days=7), now, zone, en) == "13 Jan."


def test_off_the_list_is_as_it_was(tmp_path):
    app = site(tmp_path)
    ana = client(app, "ana@example.ro", name="Ana")
    say(ana, "Bună")
    out = page(ana)
    assert "hub-lasts" not in out and "rooms.js" not in out and "hub-quiet" not in out and "hub-latest" in out and "aici acum" not in out
    assert ana.get("/discutii/?list=-").text.lstrip().startswith("<!")
    live = app.state.nest.module_state["hub"]["live"]
    assert "here" not in live.people() and not live.parted()


# --- who is here --------------------------------------------------------------------------------


def test_who_is_in_the_room_by_name_and_all_the_others_by_number():
    live, heard = Live(), {}
    live.parted = lambda: True

    def come(uid, name, room, rooms, blocked=()):
        heard[uid] = []
        live.join(Page(uid, room, frozenset(rooms), lambda e, d: heard[uid].append((e, d)) or True, set(blocked), Now()), name)

    def told(uid):
        found = json.loads([d for e, d in heard[uid] if e == "here"][-1])
        return found["here"], [p["name"] for p in found["people"]]

    all_, some = ("lounge", "help", "team"), ("lounge", "help")
    come(1, "Ana", "lounge", some)
    assert told(1) == (0, ["Ana"])  # alone: nobody is told "1"
    come(2, "Ion", "lounge", some)
    come(3, "Mod", "team", all_)
    come(4, "Voica", "help", some, blocked={"u1"})
    come(5, "Dan", "", some)
    live.refresh()
    assert told(1) == (4, ["Ana", "Ion"])  # nothing of one in a room they are not to know of
    assert told(3) == (5, ["Mod"]) and told(4) == (3, ["Voica"]) and told(5) == (4, [])
    heard[1].clear()
    live.refresh()
    assert heard[1] == []  # as it was: nobody is told again


# --- live ---------------------------------------------------------------------------------------


def opened(app, uid, room, rooms, blocked=()):
    heard = []
    app.state.nest.module_state["hub"]["live"].pages.add(Page(uid, room, frozenset(rooms), lambda e, d: heard.append((e, d)) or True, set(blocked), Now()))
    return heard


def words(heard):
    return [json.loads(d) for e, d in heard if e == "word"]


def test_every_page_that_may_is_told_the_last_words_and_none_else(app, people):
    both = ("news", "lounge", "help")
    away, there, team, blocker, lone = (
        opened(app, people.ana.uid, "help", both), opened(app, people.ana.uid, "lounge", both), opened(app, people.mod.uid, "", ("news",)),
        opened(app, people.mod.uid, "help", both, {f"u{people.ion.uid}"}), opened(app, None, "news", ("news",)),
    )  # fmt: skip
    m = say(people.ion, "Vine cineva?")
    want = {"room": "lounge", "id": m["id"], "name": "Ion", "text": "Vine cineva?", "at": m["at"]}
    assert words(away) == words(there) == [want] and words(team) == words(blocker) == words(lone) == []
    assert ("new", "lounge") in away and ("new", "lounge") not in there
    act(people.ion, m["id"], do="edit", body="Vine cineva joi?")
    assert words(away)[-1] == want | {"text": "Vine cineva joi?", "again": True}
    n = len(words(away))
    act(people.ana, m["id"], do="sign", sign="like", on="1")
    assert len(words(away)) == n  # a reaction changes no words
    act(people.ion, m["id"], do="delete")
    assert words(away)[-1] == {"room": "lounge", "gone": [m["id"]]} and words(team) == words(lone) == []


def test_as_many_questions_for_thirty_rooms_as_for_three(tmp_path):
    def asked(n, name):
        rooms = "".join(f"        - {{slug: r{i}, title: Camera {i}}}\n" for i in range(n))
        root = tmp_path / name
        root.mkdir()
        app = site(root, SPACES.replace("    - title: Altele\n", f"{rooms}    - title: Altele\n"))
        ana, ion = client(app, "ana@example.ro", name="Ana"), client(app, "ion@example.ro", name="Ion")
        with ana.db.session() as s, s.begin():
            s.add_all(ChatMessage(room=f"hub.r{i}", speaker=f"u{ion.uid}", user_id=ion.uid, name="Ion", body=f"{i} {k}") for i in range(n) for k in range(n))
        page(ana), page(ana)
        count = []

        def heard(*_a):
            count.append(1)

        event.listen(ana.db.engine(), "before_cursor_execute", heard)
        out = {}
        for path in ("", "?list=-", "r1"):
            count.clear()
            assert f"{n - 1} {n - 1}" in page(ana, path) or path == "r1"
            out[path] = len(count)
        event.remove(ana.db.engine(), "before_cursor_execute", heard)
        return out

    few, many = asked(3, "few"), asked(30, "many")
    assert few == many, (few, many)


def test_the_last_ones_and_the_unread_of_many_rooms_as_asked_one_by_one(people):
    db = people.ana.db
    for i in range(6):
        say(people.ana if i % 2 else people.ion, f"n{i}", ("lounge", "help")[i % 3 == 0])
    chat.block(db, people.mod.uid, f"u{people.ana.uid}", True)
    rooms = ["hub.lounge", "hub.help", "hub.news", "hub.never"]
    for who in (None, people.mod.uid, people.ion.uid):
        assert chat.lasts(db, rooms, user_id=who) == {r: h[0] for r in rooms if (h := chat.history(db, r, limit=1, user_id=who))}
    assert chat.unread(db, dict.fromkeys(rooms, 0), user_id=people.mod.uid) == {"hub.lounge": 2, "hub.help": 1, "hub.news": 0, "hub.never": 0}
    assert chat.unread(db, {"hub.lounge": 0}, user_id=people.mod.uid, most=1) == {"hub.lounge": 1} and chat.unread(db, {}, user_id=1) == {} == chat.lasts(db, [])


# --- the pinned line ----------------------------------------------------------------------------


def test_a_line_at_the_head_of_the_room(app, people):
    nest = app.state.nest
    keeping.pin(nest, "lounge", {"ro": "Seară la foc: <i>joi</i>, ora 20", "en": "An evening: Thursday"}, "/discutii/help", utcnow() + timedelta(hours=1))
    out = page(people.ana, "lounge")
    assert '<a class="hub-pinned" href="/discutii/help">' in out and "<b>Seară la foc:</b> &lt;i&gt;joi&lt;/i&gt;, ora 20" in out
    assert out.index("hub-pinned") < out.index("hub-scroll") and "hub-pinned" not in page(people.ana, "help")
    assert "<b>An evening:</b> Thursday" in people.ana.get("/discutii/lounge", headers={"Accept-Language": "en"}).text
    room = next(r for s in keeping.spaces(nest) for r in s.rooms if r.slug == "lounge")
    assert keeping.pinned(nest, room).to == "/discutii/help"
    keeping.pin(nest, "lounge", "Doar atât")
    assert '<p class="hub-pinned">' in page(people.ana, "lounge") and "Doar atât" in page(people.ana, "lounge")
    keeping.unpin(nest, "lounge")
    assert "hub-pinned" not in page(people.ana, "lounge")
    keeping.unpin(nest, "lounge")  # none there: nothing to do


def test_a_line_goes_by_itself(app, people, monkeypatch):
    nest = app.state.nest
    keeping.pin(nest, "lounge", "Joi", until=utcnow() + timedelta(minutes=10))
    assert "hub-pinned" in page(people.ana, "lounge")
    from nest_hub import web

    monkeypatch.setattr(web, "utcnow", lambda: utcnow() + timedelta(minutes=11))
    assert "hub-pinned" not in page(people.ana, "lounge")


@pytest.mark.parametrize("to", ["https://altundeva.ro/", "//altundeva.ro", "javascript:alert(1)", "discutii", "/\\altundeva.ro", "/a\nb", "/" + "a" * 300])
def test_a_line_leads_nowhere_but_here(app, people, to):
    with pytest.raises(keeping.RoomError) as e:
        keeping.pin(app.state.nest, "lounge", "Aici", to)
    assert e.value.code == "pinned_to" and "hub-pinned" not in page(people.ana, "lounge")


def test_what_else_a_line_may_not_be(app):
    nest = app.state.nest
    for code, line, more in (("pinned", {"en": "Only"}, {}), ("pinned", "  ", {}), ("pinned_long", "a" * 121, {}), ("pinned_until", "Joi", {"until": utcnow()})):
        with pytest.raises(keeping.RoomError) as e:
            keeping.pin(nest, "lounge", line, **more)
        assert e.value.code == code
    with pytest.raises(keeping.RoomError, match="no longer here"):
        keeping.pin(nest, "never", "Joi")
    assert keeping.pin(nest, "lounge", "a" * 120).pinned.words == {"ro": "a" * 120}


def test_the_fields_of_a_page_that_pins(app, people):
    """As an application's own page of rooms uses them: the template, and what was typed."""
    nest = app.state.nest
    request = SimpleNamespace(app=app, base_url="http://testserver/")
    typed = {"pinned_ro": "Joi la 20", "pinned_en": "Thursday", "pinned_to": "http://testserver/discutii/help?a=1", "pinned_until": "2099-07-10T20:30"}
    room = keeping.pin(nest, "lounge", **keeping.pin_typed(request, typed))
    fields = keeping.pin_fields(request, room)
    assert fields["there"] and fields["to"] == "/discutii/help?a=1" and fields["until"] == "2099-07-10T20:30"
    assert [w["value"] for w in fields["words"]] == ["Joi la 20", "Thursday"]
    assert keeping.pin_fields(request, room, {"pinned_ro": "Vineri"})["words"][0]["value"] == "Vineri"  # as it was typed, after a refusal
    with pytest.raises(keeping.RoomError) as e:
        keeping.pin_typed(request, typed | {"pinned_until": "mâine"})
    assert e.value.code == "pinned_until"
    assert keeping.pin_typed(request, typed | {"pinned_to": "http://testserver.altundeva.ro/x"})["to"].startswith("http")


def test_a_pinned_line_is_known_to_another_worker_and_kept_beside_what_else_changed(app):
    nest = app.state.nest
    keeping.pin(nest, "lounge", "Joi", "/discutii/help")
    here = nest.module_state["hub"]["catalogue"]
    other = Catalogue(here.db, here.written, here.keep_days)
    assert other.rooms["lounge"].pinned.words == {"ro": "Joi"} and other.rooms["lounge"].title == here.rooms["lounge"].title
    keeping.change(nest, "lounge", title="Altfel")
    assert other.look().ever["lounge"].pinned.to == "/discutii/help"
    keeping.unpin(nest, "lounge")
    assert other.look().ever["lounge"].pinned is None


# --- first messages without an answer -----------------------------------------------------------


def firsts(app, c):
    from fastapi import Request

    found = []

    @app.get("/primele")
    def _ask(request: Request):
        found.append(first_words(request))
        return {}

    c.get("/primele")
    app.router.routes.pop()
    return found[0]


def test_the_first_messages_nobody_answered(app, people):
    say(people.mod, "Eu sunt de mult aici")
    hello = say(people.ana, "Bună, eu de unde încep?")
    [one] = firsts(app, people.mod)
    assert one["id"] == hello["id"] and one["name"] == "Ana" and one["text"] == "Bună, eu de unde încep?" and one["slug"] == "lounge"
    assert one["href"] == f"/discutii/lounge?around={hello['id']}#m-{hello['id']}" and one["title"] == "Salon" and one["at"] == hello["at"]
    assert firsts(app, people.ana) == [] == firsts(app, people.guest)  # who looks after no room
    say(people.ana, "Alo?")
    assert len(firsts(app, people.mod)) == 1  # one does not answer oneself
    other = say(people.ion, "Și eu sunt nou", "help")
    assert [x["id"] for x in firsts(app, people.mod)] == [hello["id"], other["id"]]
    told = answer(people.ion, 1, "Am văzut")  # that answers somebody else
    assert told.status_code == 200 and [x["id"] for x in firsts(app, people.mod)] == [hello["id"], other["id"]]
    m = say(people.mod, "De la fântână!")
    assert [x["id"] for x in firsts(app, people.mod)] == [other["id"]]
    act(people.mod, m["id"], do="delete")
    assert len(firsts(app, people.mod)) == 2  # the answer is no longer there
    back(people.ana, hello["id"], days=8)
    assert [x["id"] for x in firsts(app, people.mod)] == [other["id"]]


def test_the_script_says_the_time_in_the_same_words(app):
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    code = (Path(listing.__file__).parent / "static" / "rooms.js").read_text()
    code = code[code.index("  const parts =") : code.index("  function tell()")]
    now, zone = datetime(2027, 3, 28, 0, 30), ZoneInfo("Europe/Bucharest")  # the night the clocks go forward
    moments = [now - timedelta(minutes=17 * k * (1 + k // 40)) for k in range(400)]
    for lang in ("ro", "en"):
        _ = app.state.nest.catalogs.translator(lang).scoped("hub")[0]
        asked = [[int(t.replace(tzinfo=UTC).timestamp() * 1000) for t in (m, now)] for m in moments]
        script = f"const words = {json.dumps(listing.spoken(zone, _))}; {code}; console.log(JSON.stringify({json.dumps(asked)}.map(([a, n]) => ago(a, n))))"
        said = json.loads(subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout)
        assert said == [listing.ago(m, now, zone, _) for m in moments]
