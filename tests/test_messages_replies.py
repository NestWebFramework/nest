"""Answers in conversations of two (messages, the settings ``pairs`` and ``replies``): what is shown of the message
answered comes from the reader's own copy, as it is at each showing; and one message deleted from one's own copy."""

import json
import re

import pytest
from nest_auth import remove_account
from nest_db import migrate
from nest_messages import pairs
from nest_messages.models import Conversation, Message, Participant
from sqlalchemy import select, text
from test_chat_mute import csrf
from test_forum_messages import listen
from test_messages_joining import copy, site  # noqa: F401 - a fixture
from test_messages_pairs import count, make, person, words

GONE = "This message is not here any more"


class Two:
    def __init__(self, app):
        self.app, self.ana, self.ion, self.eva = app, person(app, "Ana"), person(app, "Ion"), person(app, "Eva")
        self.db = self.ana.db

    def say(self, a, b, body, to="", **headers):
        return a.post(f"/mesaje/with/{b.uid}", data={"body": body, "reply_to": str(to)}, headers=csrf(a) | headers, follow_redirects=False)

    def told(self, a, b, body, to=""):
        """Written; its number."""
        return self.say(a, b, body, to, accept="application/json").json()["id"]

    def drop(self, a, b, number, **headers):
        return a.post(f"/mesaje/with/{b.uid}/delete/{number}", headers=csrf(a) | headers, follow_redirects=False)

    def page(self, a, b, more=""):
        return a.get(f"/mesaje/with/{b.uid}{more}").text

    def hide(self, number, hidden=True):
        with self.db.session() as s, s.begin():
            s.get(Message, number).hidden = hidden


@pytest.fixture
def two(tmp_path):
    return Two(make(tmp_path, "pairs: true, replies: true"))


def quotes(page):
    """The quoted lines of a page: (the number each leads to, its words); (0, …) one that leads nowhere."""
    found = re.findall(r'<(a|p) class="talk-quote[^"]*"([^>]*)>(.*?)</\1>', page, re.S)
    return [(int((re.search(r'data-of="(\d+)"', attrs) or [0, 0])[1]), words(body).strip()) for _tag, attrs, body in found]


def strip(page):
    """What stands above the writing box: (the number, the words), or None."""
    m = re.search(r'<div class="talk-answering([^"]*)"( hidden)?>.*?name="reply_to" value="(\d*)".*?talk-answering-words" dir="auto">([^<]*)', page, re.S)
    return None if m is None or m[2] else (int(m[3]), m[4], "mine" in m[1])


# --- answering -------------------------------------------------------------------------------------


def test_an_answer_shows_what_it_answers_to_both(two):
    ana, ion = two.ana, two.ion
    asked = two.told(ana, ion, "Câți cai\n\ntrec <b>pe</b> acolo?")
    # without scripts: the link beside the message, its words above the box, the form
    link = re.search(r'class="talk-answer"[^>]*href="([^"]+)"', two.page(ion, ana))[1].replace("&amp;", "&")
    assert link == f"/mesaje/with/{ana.uid}?answer={asked}#talk-say"
    page = ion.get(link).text
    assert strip(page) == (asked, "Câți cai trec &lt;b&gt;pe&lt;/b&gt; acolo?", False) and 'id="talk-say"' in page
    r = two.say(ion, ana, "Vreo zece.", asked)
    assert r.status_code == 303 and r.headers["location"] == f"/mesaje/with/{ana.uid}#last"
    assert strip(two.page(ion, ana)) is None
    for a, b, name in ((ana, ion, "You"), (ion, ana, "Ana")):
        page = two.page(a, b)
        assert quotes(page) == [(asked, f"{name} Câți cai trec &lt;b&gt;pe&lt;/b&gt; acolo?")] and f'href="#m-{asked}"' in page
    # one's own may be answered too, and an answer; nothing nests
    more = two.told(ion, ana, "Mai mulți la târg.", asked + 1)
    assert strip(two.page(ion, ana, f"?answer={more}")) == (more, "Mai mulți la târg.", True)
    assert quotes(two.page(ana, ion))[1] == (asked + 1, "Ion Vreo zece.")
    # for the script the same line, leading to the page the first is on, wherever that is
    got = ana.get(f"/mesaje/with/{ion.uid}/lines?after={asked}").text
    assert quotes(got)[0][0] == asked and f'href="/mesaje/with/{ion.uid}?around={asked}#m-{asked}"' in got


def test_only_what_is_in_ones_own_copy_of_this_conversation_is_answered(two):
    ana, ion, eva = two.ana, two.ion, two.eva
    theirs, gone, hidden = two.told(ana, eva, "taina noastră"), two.told(ana, ion, "șters"), two.told(ana, ion, "ascuns")
    kept = two.told(ana, ion, "rămas")
    two.drop(ion, ana, gone)
    two.hide(hidden)
    for number in (theirs, gone, hidden, kept + 50, 2**31 - 1):
        assert strip(two.page(ion, ana, f"?answer={number}")) is None, number
        r = two.say(ion, ana, "cuvintele mele", number)
        assert r.status_code == 400 and "not here any more. Your words are still in the box" in words(r.text) and ">cuvintele mele</textarea>" in r.text
        assert strip(r.text) is None  # pressed again, it goes without it
        r = two.say(ion, ana, "cuvintele mele", number, accept="application/json")
        assert r.status_code == 400 and r.json()["gone"] == number
    assert "taina" not in two.page(ion, ana, f"?around={theirs}") and "șters" not in two.page(ion, ana, f"?around={gone}")
    # begun by an answer to another conversation's: nothing is begun
    assert two.say(ion, eva, "bună", theirs).status_code == 400 and count(two.db, Conversation) == 2
    # what is no number is no answer; what is refused for another reason keeps what it was to answer
    for odd in ("x", "-1", "1e3", "99999999999", " "):
        assert ion.get(f"/mesaje/with/{ana.uid}?answer={odd}&around={odd}").status_code == 200
    r = two.say(ion, ana, "", kept)
    assert r.status_code == 400 and strip(r.text) == (kept, "rămas", False)


def test_a_quoted_line_is_made_at_each_showing_for_its_reader(two):
    ana, ion = two.ana, two.ion
    asked = two.told(ana, ion, "Vii la târg?")
    said = two.told(ion, ana, "Vin.", asked)
    two.told(ana, ion, "Bine.", said)
    # Ana's copy has it no more; Ion's has
    two.drop(ana, ion, asked)
    assert quotes(two.page(ana, ion)) == [(0, GONE), (said, "Ion Vin.")] and "târg" not in two.page(ana, ion)
    assert quotes(two.page(ion, ana))[0] == (asked, "Ana Vii la târg?")
    # nor what one deleted with all that was before it
    ion.do(f"/mesaje/with/{ana.uid}/delete", sure="1", upto=said)
    assert quotes(two.page(ion, ana)) == [(0, GONE)]
    # hidden by a moderator: the same words for both; the answer itself hidden: nothing of what it answers
    asked = two.told(ana, ion, "vorbă urâtă")
    said = two.told(ion, ana, "De ce?", asked)
    two.hide(asked)
    assert "urâtă" not in two.page(ion, ana) + two.page(ana, ion) and quotes(two.page(ana, ion))[-1] == (0, GONE)
    two.hide(asked, False)
    two.hide(said)
    assert "vorbă urâtă" in two.page(ana, ion) and all("urâtă" not in q for _n, q in quotes(two.page(ana, ion)))


def test_long_words_are_cut_and_what_is_not_on_the_page_is_led_to(two):
    ana, ion = two.ana, two.ion
    first = two.told(ana, ion, "început " + "ă" * 200)
    for n in range(pairs.PAGE + 30):
        pairs.write(two.db, ana.uid, ion.uid, f"rând{n:03}")
    two.told(ion, ana, "răspuns", first)
    page = two.page(ion, ana)
    ((number, shown),) = quotes(page)
    assert number == first and shown == "Ana " + ("început " + "ă" * 200)[: pairs.WORDS] + "…"
    url = re.search(r'class="talk-quote[^>]*href="([^"]+)"', page)[1]
    assert url == f"/mesaje/with/{ana.uid}?around={first}#m-{first}"
    around = ion.get(url).text
    assert f'id="m-{first}"' in around and f"rând{pairs.NEAR - 1:03}" in around and f"rând{pairs.NEAR:03}" not in around
    assert "talk-say" not in re.sub(r"#talk-say", "", around) and f'href="/mesaje/with/{ana.uid}?answer={first}#talk-say"' in around
    # one that is near the end is on the latest page
    last = pairs.write(two.db, ana.uid, ion.uid, "ultimul").id
    assert "To the latest" not in two.page(ion, ana, f"?around={last - 3}")


def test_one_who_may_not_write_is_shown_no_way_to_answer(two):
    ana, ion = two.ana, two.ion
    asked = two.told(ana, ion, "Vii?")
    ana.do("/mesaje/block", user=ion.uid)
    assert strip(two.page(ion, ana, f"?answer={asked}")) is None and two.say(ion, ana, "da", asked).status_code == 400
    assert "talk-say" not in two.page(ion, ana).replace("#talk-say", "")
    assert two.eva.post(f"/mesaje/with/{ana.uid}", data={"body": "x", "reply_to": str(asked)}).status_code == 403  # no token


# --- one message deleted from one's own copy ----------------------------------------------------------------


def test_one_message_deleted_from_ones_own_copy(two):
    ana, ion, db = two.ana, two.ion, two.db
    ids = [two.told(*pair, f"rostul{n}") for n, pair in enumerate([(ana, ion), (ion, ana), (ana, ion)])]
    hears = {c.uid: listen(two.app, f"messages.user.{c.uid}") for c in (ana, ion)}
    r = two.drop(ana, ion, ids[1])
    assert r.status_code == 303 and r.headers["location"] == f"/mesaje/with/{ion.uid}?around={ids[0]}#m-{ids[0]}"
    assert re.findall(r"rostul\d", two.page(ana, ion)) == ["rostul0", "rostul2"]
    assert re.findall(r"rostul\d", two.page(ion, ana)) == ["rostul0", "rostul1", "rostul2"]
    # one's own pages are told its number, the other's nothing
    assert [json.loads(d) for _e, d in hears[ana.uid]()] == [{"with": ion.uid, "again": False, "gone": ids[1]}] and hears[ion.uid]() == []
    assert two.drop(ana, ion, ids[1]).status_code == 404  # once
    # neither reported, nor added to a report, nor in the copy of one's data
    assert ana.get(f"/mesaje/with/{ion.uid}/report/{ids[1]}").status_code == 404
    assert "rostul1" not in ana.get(f"/mesaje/with/{ion.uid}/report/{ids[0]}").text
    assert "rostul1" not in json.dumps(pairs.export(db, ana.uid))
    # what is in nobody's copy goes from the database, and the conversation with the last of it
    assert two.drop(ion, ana, ids[1], accept="application/json").json() == {"id": ids[1]} and count(db, Message) == 2
    ana.do(f"/mesaje/with/{ion.uid}/delete", sure="1")
    assert "rostul" not in ana.get("/mesaje/").text and count(db, Message) == 2
    assert two.drop(ion, ana, ids[0]).headers["location"] == f"/mesaje/with/{ana.uid}" and count(db, Message) == 1
    assert two.drop(ion, ana, ids[2]).headers["location"] == "/mesaje/"
    assert count(db, Message) == count(db, Conversation) == count(db, Participant) == 0


def test_an_unread_one_deleted_is_not_counted(two):
    ids = [two.told(two.ana, two.ion, f"m{n}") for n in range(3)]
    two.drop(two.ion, two.ana, ids[2])
    assert two.ion.get("/mesaje/unread").json() == {"unread": 2} and "m1" in words(two.ion.get("/mesaje/").text)
    two.page(two.ion, two.ana)
    assert two.ion.get("/mesaje/unread").json() == {"unread": 0}
    two.told(two.ana, two.ion, "nou")
    assert two.ion.get("/mesaje/unread").json() == {"unread": 1}


def test_nobody_deletes_from_a_conversation_not_theirs(two):
    ana, ion, eva = two.ana, two.ion, two.eva
    number = two.told(ana, ion, "Vii?")
    for c, other in ((eva, ana), (eva, ion), (ana, eva)):
        assert two.drop(c, other, number).status_code == 404
    assert eva.do(f"/mesaje/1/delete/{number}").status_code == 404
    for odd in (0, 2**31, number + 9):
        assert two.drop(ana, ion, odd).status_code == 404
    assert ana.post(f"/mesaje/with/{ion.uid}/delete/{number}").status_code == 403  # no token
    assert "Vii?" in two.page(ana, ion) and "Vii?" in two.page(ion, ana)


def test_what_is_left_of_a_conversation_when_one_is_gone(two):
    ana, ion, db = two.ana, two.ion, two.db
    asked = two.told(ana, ion, "de la Ana")
    said = two.told(ion, ana, "de la Ion", asked)
    two.app.state.nest.gather("account.forget", ana.uid)
    remove_account(db, ana.uid)
    page = ion.get("/mesaje/1").text
    assert quotes(page) == [(asked, "deleted account de la Ana")] and "talk-answer" not in page and "talk-tell" not in page
    r = ion.do(f"/mesaje/1/delete/{asked}")
    assert r.headers["location"] == "/mesaje/1" and count(db, Message) == 1 and quotes(ion.get("/mesaje/1").text) == [(0, GONE)]
    assert ion.do(f"/mesaje/1/delete/{said}").headers["location"] == "/mesaje/" and count(db, Conversation) == 0


# --- the data ------------------------------------------------------------------------------------------------


def test_the_copy_of_ones_data_says_what_was_answered(two):
    asked = two.told(two.ana, two.ion, "Vii?")
    two.told(two.ion, two.ana, "Vin.", asked)
    first, second = pairs.export(two.db, two.ion.uid)["conversations"][0]["messages"]
    assert "answers" not in first and second["answers"] == first["at"]
    two.drop(two.ion, two.ana, asked)
    assert pairs.export(two.db, two.ion.uid)["conversations"][0]["messages"][0]["answers"] is None


@pytest.fixture
def joined(site):  # noqa: F811 - the fixture
    return site("pairs: true, replies: true")


def test_two_conversations_made_one_keep_their_answers(joined):
    """On every database there is: an answer still finds what it answers, and what one deleted alone does not come back."""
    s, db = joined, joined.db
    a = pairs.write(db, s.old, s.ion, "a").id
    b = pairs.write(db, s.new, s.ion, "b").id
    c = pairs.write(db, s.ion, s.old, "c", a).id
    d = pairs.write(db, s.ion, s.new, "d", b).id
    with pytest.raises(pairs.Gone):
        pairs.write(db, s.ion, s.new, "x", a)  # in another conversation until now
    assert pairs.drop(db, pairs.between(db, s.ion, s.old), s.ion, a) == 0
    assert pairs.drop(db, pairs.between(db, s.new, s.ion), s.new, d) == b
    assert pairs.drop(db, pairs.between(db, s.new, s.ion), s.new, d) is None
    s.join()
    assert copy(db, s.new, s.ion) == ["a", "b", "c"] and copy(db, s.ion, s.new) == ["b", "c", "d"]
    for who, other, seen in ((s.new, s.ion, {a, b}), (s.ion, s.new, {b})):
        t = pairs.between(db, who, other)
        assert set(pairs.quotes(db, t, [a, b])) == seen
    with db.session() as x:
        assert dict(x.execute(select(Message.id, Message.reply_to)).all()) == {a: None, b: None, c: a, d: b}


def test_the_column_comes_and_goes_and_the_messages_stay(joined):
    s, db = joined, joined.db
    first = pairs.write(db, s.new, s.ion, "Vii?").id
    pairs.write(db, s.ion, s.new, "Vin.", first)
    mine = next(m for m in migrate.discover(s.nest.plan) if m.name == "messages")
    migrate.downgrade(db, mine, "messages_0008")
    with db.engine().connect() as conn:
        assert "reply_to" not in conn.execute(text("SELECT * FROM messages_message")).keys()  # noqa: SIM118
    migrate.upgrade(db, mine)
    assert copy(db, s.new, s.ion) == ["Vii?", "Vin."] and pairs.write(db, s.new, s.ion, "Bine.", first).reply_to == first


# --- off by default --------------------------------------------------------------------------------------------


def test_without_the_setting_nothing_of_it_is_there(tmp_path):
    two = Two(make(tmp_path))
    ana, ion = two.ana, two.ion
    asked = two.told(ana, ion, "Vii?")
    said = two.told(ion, ana, "Vin.", asked)
    with two.db.session() as s:
        assert s.get(Message, said).reply_to is None
    for url in ("", f"?answer={asked}", f"?around={asked}", "/lines"):
        page = two.page(ana, ion, url)
        assert "Vin." in page and not re.search(r"talk-(answer|quote\b|tools|more|drop)|reply_to|data-gone", page), url
    assert 'class="talk-report"' in two.page(ana, ion) and two.drop(ana, ion, asked).status_code == 404
    # turned off after it was in use: the messages stay, the lines above them are not shown
    with two.db.session() as s, s.begin():
        s.get(Message, said).reply_to = asked
    assert quotes(two.page(ana, ion)) == []


def test_it_is_told_in_romanian(two):
    asked = two.told(two.ana, two.ion, "Vii?")
    two.told(two.ion, two.ana, "Vin.", asked)
    two.drop(two.ion, two.ana, asked)
    page = two.ion.get(f"/mesaje/with/{two.ana.uid}?answer={asked + 1}", headers={"accept-language": "ro"}).text
    for said in ("Mesajul nu mai e aici", "Șterge la mine", "Răspuns pentru", "Răspuns la mesajul tău", "Răspunde", "Da, șterge"):
        assert said in page, said
