"""Conversations of two (messages, the setting ``pairs``): one for each two members, a copy each, whom one
lets write, and moderators who see only what one of the two shows them."""

import asyncio
import json
import logging
import re
import textwrap
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace

import pytest
from nest_auth import find_person, remove_account
from nest_auth.models import AuditEntry, AuditWords
from nest_auth.sessions import find_user
from nest_db import migrate
from nest_messages import pairs, send_dispatch, send_letter, service
from nest_messages.live import MOST, Pages
from nest_messages.models import Conversation, Message, Participant, Shown, ShownLine
from sqlalchemy import func, select, text
from test_chat_mute import client, csrf
from test_forum_messages import listen

from nest import create_app

APP = """
module: {name: sat, id: test.app.sat, type: application, version: 0.1.0}
application: {title: Sat, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: htmx, route: /htmx}
  - {name: chat, route: /chat}
  - {name: hub, route: /rooms}
  - {name: forum, route: /forum, config: {public_names: account}}
  - {name: messages, route: /mesaje, config: {PAIRS}}
bind:
  nest.db: {providers: [db-sqlite]}
hub:
  spaces: [{title: All, rooms: [{slug: lounge, title: Lounge}]}]
"""
SECRET = "Taina noastră 7391"


def make(tmp_path, config="pairs: true", **environ):
    root = tmp_path / "sat"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP).replace("PAIRS", config), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"), **environ})


def person(app, name, roles=()):
    email = f"{name.lower()}@example.ro"
    c = client(app, email, roles=roles, name=name)
    c.uid, c.nest = find_user(c.db, email).id, app.state.nest
    c.say = lambda to, body=SECRET, **kw: c.post(f"/mesaje/with/{to.uid}", data={"body": body}, headers=csrf(c), follow_redirects=False, **kw)
    c.do = lambda url, **data: c.post(url, data=data, headers=csrf(c), follow_redirects=False)
    return c


@pytest.fixture
def app(tmp_path):
    return make(tmp_path)


@pytest.fixture
def two(app):
    return SimpleNamespace(app=app, ana=person(app, "Ana"), ion=person(app, "Ion"), eva=person(app, "Eva"))


def answer(app, name, fn):
    app.state.nest._lookups.setdefault(name, []).append(("test", fn))


def count(db, model):
    with db.session() as s:
        return s.scalar(select(func.count()).select_from(model))


def words(page):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


# --- one conversation ------------------------------------------------------------------------


def test_two_members_have_one_conversation_whoever_begins(two):
    ana, ion = two.ana, two.ion
    assert ana.say(ion).headers["location"] == f"/mesaje/with/{ion.uid}#last"
    assert ion.do("/mesaje/new", to="ana", body="Bună!").headers["location"] == f"/mesaje/with/{ana.uid}#last"
    assert count(ana.db, Conversation) == 1 and count(ana.db, Message) == 2
    for c, other in ((ana, ion), (ion, ana)):
        page = c.get(f"/mesaje/with/{other.uid}")
        assert SECRET in page.text and "Bună!" in page.text and "Only the two of you" in page.text
        assert page.headers["cache-control"] == "private, no-store"
        assert c.get("/mesaje/").text.count("talk-row") == 1
    # no name is kept with them: a page asks who they are now
    with ana.db.session() as s:
        assert set(s.scalars(select(Message.sender_name))) == {""} and set(s.scalars(select(Participant.name))) == {""}


def test_two_who_begin_at_once_have_one_conversation(two):
    db, ana, ion = two.ana.db, two.ana.uid, two.ion.uid
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: pairs.write(db, *((ana, ion) if n % 2 else (ion, ana)), f"m{n}"), range(16)))
    assert count(db, Conversation) == 1 and count(db, Participant) == 2 and count(db, Message) == 16


def test_what_is_new_is_counted_until_it_is_read(two):
    ana, ion = two.ana, two.ion
    ana.say(ion, "unu")
    ana.say(ion, "doi")
    assert ion.get("/mesaje/unread").json() == {"unread": 2} and ana.get("/mesaje/unread").json() == {"unread": 0}
    listed = ion.get("/mesaje/").text
    assert "talk-row unread" in listed and '<span class="badge new">2' in listed
    assert ion.get("/mesaje/unread").json() == {"unread": 2}  # the list reads nothing
    ion.say(ana, "un răspuns nevăzut încă")  # nor does writing
    assert ion.get("/mesaje/unread").json() == {"unread": 2}
    page = ion.get(f"/mesaje/with/{ana.uid}").text
    assert page.index("talk-new") < page.index("unu") and ion.get("/mesaje/unread").json() == {"unread": 0}
    assert "talk-new" not in ion.get(f"/mesaje/with/{ana.uid}").text
    # for the script: the lines alone, read only when the page says so
    last = max(int(x) for x in re.findall(r'data-id="(\d+)"', page))
    ana.say(ion, "trei")
    got = ion.get(f"/mesaje/with/{ana.uid}/lines?after={last}").text
    assert "trei" in got and "doi" not in got and "<html" not in got
    assert ion.get("/mesaje/unread").json() == {"unread": 1}
    assert ion.do(f"/mesaje/with/{ana.uid}/read", upto=2**31 - 1).json() == {"unread": 0}


def test_what_is_written_is_shown_as_text(two):
    two.ana.say(two.ion, "<script>alert(1)</script>\x00\r\n[x](javascript:alert(1)) https://exemplu.ro/<b>")
    for url in (f"/mesaje/with/{two.ana.uid}", f"/mesaje/with/{two.ana.uid}/lines", "/mesaje/", f"/mesaje/with/{two.ana.uid}/report/1"):
        page = two.ion.get(url).text
        assert "<script>alert" not in page and "&lt;script&gt;" in page and 'href="javascript' not in page, url


def test_older_messages_by_pages(two):
    for n in range(pairs.PAGE + 5):
        pairs.write(two.ana.db, two.ana.uid, two.ion.uid, f"rând{n:03}")
    page = two.ion.get(f"/mesaje/with/{two.ana.uid}").text
    assert "rând004" not in page and "rând054" in page
    older = two.ion.get(re.search(r'href="(/mesaje/with/\d+\?before=\d+)"', page)[1]).text
    assert "rând004" in older and "rând005" not in older and "talk-say" not in older


# --- for nobody else ----------------------------------------------------------------------------


def test_nobody_else_finds_any_of_it(two):
    ana, ion, eva, app = two.ana, two.ion, two.eva, two.app
    mod, chief = person(app, "Mod", ("moderator",)), person(app, "Sefu", ("admin",))
    ana.say(ion)
    guest = client(app)
    for c in (eva, mod, chief, guest):
        for url in ("/mesaje/", "/mesaje/1", f"/mesaje/with/{ana.uid}", f"/mesaje/with/{ion.uid}", f"/mesaje/with/{ion.uid}/lines", "/admin/messages/",
                    "/admin/", "/admin/auth/audit", "/forum/search?q=Taina", "/rooms/", "/mesaje/with/2/report/1"):  # fmt: skip
            assert SECRET not in c.get(url).text, url
    # by its number it is not there, as one that never was
    for c in (eva, mod, chief):
        assert c.get("/mesaje/1").status_code == c.get("/mesaje/99").status_code == 404
        assert c.do("/mesaje/1/delete", sure="1").status_code == 404
        assert c.get(f"/mesaje/with/{ion.uid}/report/1").status_code == 404 and c.do(f"/mesaje/with/{ion.uid}/report/1").status_code == 404
        c.do(f"/mesaje/with/{ion.uid}/delete", sure="1", upto="9")
        assert c.get(f"/_nest/events?topic=messages.user.{ana.uid}").status_code == 403
    for gone in (999, ana.uid, 0, 2**31):  # nobody, oneself, no number a row has
        assert ana.get(f"/mesaje/with/{gone}").status_code == 404, gone
        assert ana.do(f"/mesaje/with/{gone}", body="x").status_code == 404
    assert guest.get(f"/mesaje/with/{ana.uid}", follow_redirects=False).status_code == 303
    assert guest.post(f"/mesaje/with/{ana.uid}", data={"body": "x"}, headers=csrf(guest)).status_code == 401
    assert SECRET in ion.get(f"/mesaje/with/{ana.uid}").text  # untouched
    # without the form's token nothing is written
    assert ana.post(f"/mesaje/with/{ion.uid}", data={"body": "x"}).status_code == 403


def test_the_live_channel_says_that_there_is_something_and_not_what(two):
    hears = {c.uid: listen(two.app, f"messages.user.{c.uid}") for c in (two.ana, two.ion, two.eva)}
    told = []
    answer(two.app, "messages.delivered", told.append)
    two.ana.say(two.ion)
    got = {uid: h() for uid, h in hears.items()}
    assert [(e, json.loads(d)["with"]) for e, d in got[two.ion.uid]] == [("talk", two.ana.uid)]
    assert [(e, json.loads(d)["with"]) for e, d in got[two.ana.uid]] == [("talk", two.ion.uid)] and got[two.eva.uid] == []
    assert SECRET not in str(got) and SECRET not in str(told) and told[0]["recipients"] == [two.ion.uid]


def test_a_failure_puts_no_word_in_the_log(two, caplog, monkeypatch):
    with two.ana.db.session() as s, s.begin():
        s.execute(text("CREATE TRIGGER no BEFORE INSERT ON messages_message BEGIN SELECT RAISE(ABORT, 'full'); END"))
    with caplog.at_level(logging.DEBUG), pytest.raises(Exception) as e:  # noqa: B017, PT011 - whatever the driver calls it
        pairs.write(two.ana.db, two.ana.uid, two.ion.uid, SECRET)
    assert "messages_message" in str(e.value) and SECRET not in str(e.value) and SECRET not in caplog.text


def test_a_page_hears_nothing_after_its_sign_in_ended(two, monkeypatch):
    from nest_messages import live

    ended, pages, signed = [], Pages(two.ana.db), [SimpleNamespace(id="s1")]
    monkeypatch.setattr(live, "current_user", lambda _r: SimpleNamespace(id=two.ana.uid))
    monkeypatch.setattr(live, "session_token", lambda _r: "t")
    monkeypatch.setattr(live, "token_id", lambda _t: "s1")
    monkeypatch.setattr(live, "sessions_of", lambda _db, _uid: signed)

    async def run():
        def send(n):
            f = lambda _e, _d: True  # noqa: E731
            f.close = lambda: ended.append(n)
            return f

        for n in range(MOST + 1):
            pages.connect(None, "", send(n))
        await asyncio.sleep(0)
        assert ended == [0]  # one too many: the oldest is live no more
        pages.look()
        await asyncio.sleep(0)
        assert ended == [0]
        signed.clear()
        pages.look()
        await asyncio.sleep(0)
        assert sorted(ended) == list(range(MOST + 1))

    asyncio.run(run())


# --- whom one lets write ----------------------------------------------------------------------------


def refused(c, to):
    r = c.say(to)
    assert r.status_code == 400
    shown = c.get(f"/mesaje/with/{to.uid}").text
    said = re.search(r'talk-refused">([^<]*)', shown)[1]
    assert "talk-say" not in shown and said in words(r.text)
    return said


def test_blocked_and_nobody_and_a_stranger_read_the_same(two):
    ana, ion, eva = two.ana, two.ion, two.eva
    friends = set()
    answer(two.app, "messages.circle", lambda q: frozenset((q["user"], q["other"])) in friends)
    ion.do("/mesaje/block", user=ana.uid)
    blocked = refused(ana, ion)
    # the one who blocked may take it off right there, where the words would be written
    end = ion.get(f"/mesaje/with/{ana.uid}").text.split('talk-refused"')[1]
    assert 'name="on" value="0"' in end and 'name="on"' not in ana.get(f"/mesaje/with/{ion.uid}").text.split('talk-refused"')[1]
    ion.do("/mesaje/block", user=ana.uid, on="0")
    assert ana.say(ion).status_code == 303
    eva.do("/mesaje/settings", who="nobody")
    nobody = refused(ana, eva)
    eva.do("/mesaje/settings", who="circle")
    stranger = refused(ana, eva)
    with eva.db.session() as s, s.begin():
        s.execute(text("UPDATE auth_user SET active = 0 WHERE id = :i"), {"i": ion.uid})
    barred = refused(ana, ion)
    assert {x.replace("Ion", "X").replace("Eva", "X") for x in (blocked, nobody, stranger, barred)} == {"X does not take messages from you now."}
    friends.add(frozenset((ana.uid, eva.uid)))
    assert ana.say(eva).status_code == 303


def test_one_written_to_may_answer_whatever_was_chosen(two):
    ana, ion = two.ana, two.ion
    ana.do("/mesaje/settings", who="nobody")
    refused(ion, ana)
    assert ana.say(ion).status_code == 303
    assert ion.say(ana, "răspuns").status_code == 303
    # until the one who wrote deletes their copy: they are not in talk any more
    ana.do(f"/mesaje/with/{ion.uid}/delete", sure="1")
    refused(ion, ana)
    # a block holds in talk too, both ways, and the one who blocked is told what to do
    ana.do("/mesaje/settings", who="anyone")
    assert ion.say(ana).status_code == 303
    assert ana.do("/mesaje/block", user=ion.uid, back="talk").headers["location"] == f"/mesaje/with/{ion.uid}"
    refused(ion, ana)
    assert "You blocked Ion" in refused(ana, ion)
    assert "Ion" in ana.get("/mesaje/settings").text


def test_the_choices_offered(two, tmp_path):
    page = two.ana.get("/mesaje/settings").text
    assert 'value="circle"' not in page and re.search(r'value="anyone" checked', page)  # nobody says who has what in common
    assert two.ana.do("/mesaje/settings", who="everybody").status_code == 400
    answer(two.app, "messages.circle", lambda _q: True)
    assert 'value="circle"' in two.ana.get("/mesaje/settings").text


def test_the_default_is_the_sites_and_closed_when_nobody_answers(tmp_path):
    app = make(tmp_path, "pairs: true, who_default: circle, new_per_day: 1, per_hour: 3")
    ana, ion, eva = (person(app, n) for n in ("Ana", "Ion", "Eva"))
    refused(ana, ion)
    answer(app, "messages.circle", lambda _q: True)
    assert ana.say(ion).status_code == 303 and ana.say(ion).status_code == 303
    assert "many conversations today" in words(ana.say(eva).text)
    assert ion.say(ana).status_code == 303 and ana.say(ion).status_code == 303  # an answer begins nothing
    assert "many messages this hour" in words(ana.say(ion).text)


def test_one_who_may_not_begin_still_answers(two):
    ana, ion, eva = two.ana, two.ion, two.eva
    answer(two.app, "messages.may_start", lambda uid: {"en": "Not until Monday.", "ro": "Abia de luni."} if uid == ana.uid else None)
    assert refused(ana, ion) == "Not until Monday."
    ion.do("/mesaje/block", user=ana.uid)
    assert refused(ana, ion) == "Not until Monday."  # nothing told of the other
    assert eva.say(ana).status_code == 303 and ana.say(eva).status_code == 303
    assert ana.do("/mesaje/new", to="Ion", body="x").status_code == 400


def test_a_member_is_found_by_name_never_by_address(two):
    for to, said in (("ion@example.ro", "Nobody here is called"), ("Nimeni", "Nobody here is called"), ("  ", "Say whom"), ("ANA", "other than yourself")):
        r = two.ana.do("/mesaje/new", to=to, body="x")
        assert r.status_code == 400 and said in words(r.text), to
    r = two.ana.do("/mesaje/new", to="  ion ", body="")
    assert r.status_code == 400 and "Write something first" in r.text
    stefan = person(two.app, "Ștefan")
    assert find_person(two.app.state.nest, stefan.db, "ştefan", email=False).id == stefan.uid  # the other ș, whatever the case
    assert find_person(two.app.state.nest, stefan.db, "ștefan@example.ro", email=False) is None


# --- one's own copy ------------------------------------------------------------------------------------


def test_each_deletes_their_own_copy_and_the_last_one_ends_it(two):
    ana, ion = two.ana, two.ion
    ana.say(ion, "vechi")
    ion.say(ana, "și mai vechi")
    assert ana.do(f"/mesaje/with/{ion.uid}/delete").status_code == 400  # not sure
    ana.do(f"/mesaje/with/{ion.uid}/delete", sure="1", upto="1")  # what the page had not shown yet stays
    page = ana.get(f"/mesaje/with/{ion.uid}").text
    assert "și mai vechi" in page and ">vechi<" not in page.replace("<p>", ">").replace("</p>", "<")
    ana.do(f"/mesaje/with/{ion.uid}/delete", sure="1")
    assert "talk-row" not in ana.get("/mesaje/").text and "vechi" not in ana.get(f"/mesaje/with/{ion.uid}").text
    assert "și mai vechi" in ion.get(f"/mesaje/with/{ana.uid}").text and count(ana.db, Message) == 2
    ion.say(ana, "nou")  # it comes back with what is new alone
    page = ana.get(f"/mesaje/with/{ion.uid}").text
    assert "nou" in page and "vechi" not in page
    assert ana.get(f"/mesaje/with/{ion.uid}?before=3").text.count("talk-line\"") == 0
    ion.do(f"/mesaje/with/{ana.uid}/delete", sure="1")
    assert count(ana.db, Message) == 1  # those in nobody's copy are gone
    ana.do(f"/mesaje/with/{ion.uid}/delete", sure="1")
    assert count(ana.db, Message) == count(ana.db, Conversation) == count(ana.db, Participant) == 0


def test_an_account_gone_leaves_the_others_copy_without_its_name(two):
    ana, ion, eva, db = two.ana, two.ion, two.eva, two.ana.db
    ana.say(ion, "de la Ana")
    ion.say(ana, "de la Ion")
    ana.say(eva, "pentru Eva")
    eva.do(f"/mesaje/with/{ana.uid}/delete", sure="1")
    ion.do("/mesaje/block", user=ana.uid)
    ana.do("/mesaje/settings", who="nobody")
    two.app.state.nest.gather("account.forget", ana.uid)
    remove_account(db, ana.uid)
    assert count(db, Conversation) == 1  # Eva's copy was deleted: nothing of it is left
    listed = ion.get("/mesaje/").text
    assert "deleted account" in listed and "Ana" not in words(listed)
    page = ion.get(re.search(r'talk-row[^"]*" href="([^"#]+)', listed)[1])
    assert "de la Ana" in page.text and "de la Ion" in page.text and ">Ana<" not in page.text and "talk-say" not in page.text
    assert ion.get(f"/mesaje/with/{ana.uid}").status_code == 404
    with db.session() as s:
        for t, col in (("message", "sender_id"), ("participant", "user_id"), ("block", "blocked_id"), ("choice", "user_id")):
            assert s.scalar(text(f"SELECT count(*) FROM messages_{t} WHERE {col} = :i"), {"i": ana.uid}) == 0, t
    number = re.search(r"/mesaje/(\d+)#last", listed)[1]
    assert eva.get(f"/mesaje/{number}").status_code == 404
    ion.do(f"/mesaje/{number}/delete", sure="1")
    assert count(db, Message) == 0


def test_what_was_written_as_the_account_went_does_not_stay(two):
    """Between the account's data and the account itself, or by a page that was already sending; and an account removed
    without the module being told."""
    ana, ion, eva, db = two.ana, two.ion, two.eva, two.ana.db
    ana.say(ion, "de la Ana")
    two.app.state.nest.gather("account.forget", ana.uid)
    pairs.write(db, ion.uid, ana.uid, "prea târziu")
    remove_account(db, ana.uid)
    pairs.write(db, ana.uid, eva.uid, "și mai târziu")
    ion.do("/mesaje/block", user=eva.uid)
    assert pairs.forget_gone(db) == 1 and pairs.forget_gone(db) == 0
    with db.session() as s:
        for t, col in (("message", "sender_id"), ("participant", "user_id"), ("conversation", "starter_id")):
            assert s.scalar(text(f"SELECT count(*) FROM messages_{t} WHERE {col} = :i"), {"i": ana.uid}) == 0, t
    assert pairs.blocks(db, ion.uid, eva.uid) == (True, False)  # (theirs, who are here, stays)
    for c, said in ((ion, 2), (eva, 1)):
        listed = c.get("/mesaje/").text
        assert listed.count("deleted account") == said
        for number in re.findall(r"/mesaje/(\d+)#last", listed):
            c.do(f"/mesaje/{number}/delete", sure="1")
    assert count(db, Message) == count(db, Conversation) == count(db, Participant) == 0


# --- shown to the moderators ------------------------------------------------------------------------------


def talk_of_nine(two):
    ids = []
    for n in range(9):
        a, b = (two.ana, two.ion) if n % 2 == 0 else (two.ion, two.ana)
        ids.append(pairs.write(a.db, a.uid, b.uid, f"rostul{n}").id)
    return ids


def test_a_report_shows_what_was_added_to_it_and_nothing_else(two):
    ana, ion, app = two.ana, two.ion, two.app
    mod, ids = person(app, "Mod", ("moderator",)), talk_of_nine(two)
    page = ion.get(f"/mesaje/with/{ana.uid}/report/{ids[6]}").text
    assert all(f"rostul{n}" in page for n in (1, 2, 5, 7, 8)) and "rostul0" not in page and "checked" not in page
    r = ion.do(f"/mesaje/with/{ana.uid}/report/{ids[6]}", reason="jignire", more=[ids[5], ids[0], 999])  # the first is too far away
    assert r.status_code == 200 and "Thank you" in r.text
    ion.do(f"/mesaje/with/{ana.uid}/report/{ids[6]}", more=[ids[7]])  # once: nothing is added after
    seen = mod.get("/admin/messages/").text
    assert re.findall(r"rostul\d", seen) == ["rostul5", "rostul6"] and "jignire" in seen and "Ion" in seen and "Ana" in seen
    assert app.state.nest.module_state["messages"]["reports_days"] == 30
    # what one deleted from one's copy is neither reported nor added
    ion.do(f"/mesaje/with/{ana.uid}/delete", sure="1", upto=ids[3])
    assert ion.get(f"/mesaje/with/{ana.uid}/report/{ids[2]}").status_code == 404
    page = ion.get(f"/mesaje/with/{ana.uid}/report/{ids[4]}").text
    assert "rostul5" in page and "rostul3" not in page
    # not one's own words, nor by a third
    assert ion.get(f"/mesaje/with/{ana.uid}/report/{ids[5]}").status_code == 404
    assert two.eva.do(f"/mesaje/with/{ana.uid}/report/{ids[6]}").status_code == 404
    # hidden from both, and the log has no word of it
    hears = listen(app, f"messages.user.{ion.uid}")
    assert mod.do("/admin/messages/1", do="hide").status_code == 303
    assert json.loads(hears()[0][1]) == {"with": ana.uid, "again": True}
    for c, o in ((ana, ion), (ion, ana)):
        shown = c.get(f"/mesaje/with/{o.uid}").text
        assert "rostul6" not in shown and "Hidden by a moderator" in shown and "rostul5" in shown
    # nor by the way of a report: neither itself, nor beside another
    assert ion.get(f"/mesaje/with/{ana.uid}/report/{ids[6]}").status_code == 404
    assert ion.do(f"/mesaje/with/{ana.uid}/report/{ids[6]}").status_code == 404
    assert "rostul6" not in ion.get(f"/mesaje/with/{ana.uid}/report/{ids[8]}").text
    with ana.db.session() as s:
        row = s.scalar(select(AuditEntry).where(AuditEntry.action == "messages.hide"))
        assert row.account == ana.uid and s.scalar(select(func.count()).select_from(AuditWords)) == 0
        assert "rostul" not in str({c.name: getattr(row, c.name) for c in AuditEntry.__table__.columns})
    assert "rostul" not in person(app, "Sefu", ("admin",)).get("/admin/auth/audit").text
    assert "rostul" not in mod.get("/admin/messages/").text and "rostul6" in mod.get("/admin/messages/?judged=1").text
    assert mod.do("/admin/messages/1", do="keep").status_code == 303 and "rostul6" in ion.get(f"/mesaje/with/{ana.uid}").text


def test_only_the_whole_sites_moderators_see_reports(two):
    from nest_auth.permissions import grant

    ids, app = talk_of_nine(two), two.app
    part = person(app, "Parte")
    grant(part.db, part.uid, "moderator", "club:chess")
    app.state.nest.module_state["auth"]["matrix"].forget(part.uid)
    two.ion.do(f"/mesaje/with/{two.ana.uid}/report/{ids[6]}")
    assert part.get("/admin/messages/").status_code in (403, 404) and part.do("/admin/messages/1", do="hide").status_code in (403, 404)
    # and none judges what concerns themselves
    bad = person(app, "Rău", ("moderator",))
    m = pairs.write(bad.db, bad.uid, two.ion.uid, "vorbă rea")
    two.ion.do(f"/mesaje/with/{bad.uid}/report/{m.id}")
    seen = bad.get("/admin/messages/").text
    assert "rostul6" in seen and "vorbă rea" not in seen and bad.do("/admin/messages/2", do="keep").status_code == 404
    assert pairs.waiting(bad.db, bad.uid) == 1 and pairs.waiting(bad.db, 0) == 2


def test_by_rank_what_is_about_somebody_above_waits_for_those_above(tmp_path):
    """Where auth's judge_by_rank is on: a moderator is not even shown it, nor their own; the administrators read all, theirs too."""
    app = make(tmp_path, NEST_SAT__AUTH__JUDGE_BY_RANK="true", NEST_SAT__AUTH__IMPLIES="warden: moderator")
    ion, mod, chief, owner = person(app, "Ion"), person(app, "Mod", ("moderator",)), person(app, "Sef", ("warden",)), person(app, "Stăpân", ("admin",))
    for c, body in ((mod, "vorba unu"), (chief, "vorba doi"), (owner, "vorba trei")):
        m = pairs.write(ion.db, c.uid, ion.uid, body)
        assert ion.do(f"/mesaje/with/{c.uid}/report/{m.id}").status_code == 200
    for c, wanted in ((mod, ()), (chief, ("unu",)), (owner, ("unu", "doi", "trei"))):
        page = c.get("/admin/messages/").text
        assert tuple(w for w in ("unu", "doi", "trei") if f"vorba {w}" in page) == wanted, c.uid
        for n, w in enumerate(("unu", "doi", "trei"), 1):
            if w not in wanted:
                assert c.do(f"/admin/messages/{n}", do="keep").status_code == 404
    assert pairs.waiting(ion.db, 0) == 3 and owner.do("/admin/messages/3", do="hide").status_code == 303


def test_what_was_shown_goes_in_time_and_with_the_account(two):
    ids, db = talk_of_nine(two), two.ana.db
    two.ion.do(f"/mesaje/with/{two.ana.uid}/report/{ids[6]}", more=[ids[5]])
    two.ana.do(f"/mesaje/with/{two.ion.uid}/report/{ids[5]}")
    # both copies deleted: what was shown waits for the moderators all the same
    for a, b in ((two.ana, two.ion), (two.ion, two.ana)):
        a.do(f"/mesaje/with/{b.uid}/delete", sure="1")
    assert count(db, Message) == 0 and count(db, Shown) == 2 and pairs.judge(db, 1, hide=True) is None
    assert pairs.drop_judged(db, 30) == 0
    assert pairs.drop_judged(db, 30, service.utcnow() + timedelta(days=31)) == 1 and count(db, ShownLine) == 1
    # the one who showed it goes: the report stays, without them; the one it is about goes: so does it
    pairs.forget(db, two.ana.uid)
    with db.session() as s:
        assert s.scalar(select(Shown.reporter_id)) == 0
    pairs.forget(db, two.ion.uid)
    assert count(db, Shown) == count(db, ShownLine) == 0


# --- the ways to it, and the other kind left as it was ----------------------------------------------------


def test_a_name_in_a_room_and_on_the_forum_leads_to_writing(two):
    from nest_forum import service as forum

    ana, ion = two.ana, two.ion
    ana.do("/rooms/lounge", body="Bună seara")
    room = ion.get("/rooms/lounge").text
    menu = re.search(r'<a class="hub-name"[^>]* href="([^"]+)">Ana</a>', room)[1]
    assert f'href="/mesaje/with/{ana.uid}"' in ion.get(menu).text
    assert '<b class="hub-name" dir="auto">Ana</b>' in ana.get("/rooms/lounge").text and "/mesaje/with/" not in ana.get(menu).text
    forum.start_topic(ana.db, forum.ensure_board(ana.db, "Sfat"), ana.uid, "Titlu", "Text")
    assert f'href="/mesaje/with/{ana.uid}"' in ion.get(f"/forum/u/{ana.uid}").text
    assert "/mesaje/with/" not in ana.get(f"/forum/u/{ana.uid}").text + client(two.app).get(f"/forum/u/{ana.uid}").text


def test_a_block_is_told_to_the_application(two):
    told = []
    answer(two.app, "messages.blocked", told.append)
    two.ana.do("/mesaje/block", user=two.ion.uid)
    two.ana.do("/mesaje/block", user=two.ion.uid, on="0")
    assert told == [{"user_id": two.ana.uid, "other_id": two.ion.uid, "on": on} for on in (True, False)]
    assert two.ana.do("/mesaje/block", user="999").status_code == 404 and two.ana.do("/mesaje/block", user="x").status_code == 400


def test_the_applications_own_letters_are_not_for_it(two):
    for send in (lambda n: send_letter(n, 1, [2], "a", "b"), lambda n: send_dispatch(n, "admin", 1, [2], "a", "b")):
        with pytest.raises(RuntimeError, match="pairs"):
            send(two.app.state.nest)


def test_the_new_columns_come_and_go_and_the_letters_stay(tmp_path):
    app = make(tmp_path, "per_hour: 60")
    ana, ion = person(app, "Ana"), person(app, "Ion")
    ana.do("/mesaje/new", to="ion@example.ro", subject="Hram", body="Vii?")
    mine = next(m for m in migrate.discover(app.state.nest.plan) if m.name == "messages")
    migrate.downgrade(ana.db, mine, "messages_0006")
    with ana.db.engine().connect() as conn:
        assert "pair" not in conn.execute(text("SELECT * FROM messages_conversation")).keys()  # noqa: SIM118
        assert conn.execute(text("SELECT count(*) FROM messages_participant")).scalar() == 2
    migrate.upgrade(ana.db, mine)
    assert "Vii?" in ion.get("/mesaje/1").text


def test_without_the_setting_nothing_is_changed(tmp_path):
    app = make(tmp_path, "per_hour: 60")
    ana, ion = person(app, "Ana"), person(app, "Ion")
    assert ana.get(f"/mesaje/with/{ion.uid}").status_code == 404 and ana.get("/mesaje/settings").status_code == 404
    assert not app.state.nest.answered("people.write")
    ana.do("/rooms/lounge", body="Bună seara")
    assert '<b class="hub-name" dir="auto">Ana</b>' in ion.get("/rooms/lounge").text and "/mesaje/" not in ion.get("/rooms/lounge/m/1").text
    r = ana.do("/mesaje/new", to="ion@example.ro", subject="Hram", body="Vii?")
    assert r.headers["location"] == "/mesaje/1" and "Hram" in ion.get("/mesaje/").text
    assert count(ana.db, Message) == 1 and pairs.unread(ana.db, ion.uid) == 0 and pairs.talks(ana.db, ion.uid)[0] == []
    assert not app.state.nest._lookups.get("account.forget") or all(m != "messages" for m, _ in app.state.nest._lookups["account.forget"])
