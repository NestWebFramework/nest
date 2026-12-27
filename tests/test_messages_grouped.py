"""Conversations of two with the settings ``grouped`` (one head for what one writes in a row, a line over each day) and
``smileys`` (typed faces shown as emoji); without them the pages are as they were."""

import re
from datetime import datetime, timedelta
from html import unescape
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from nest_auth import remove_account
from nest_messages import grouping, pairs
from nest_messages.models import Message, utcnow
from test_chat_mute import csrf
from test_messages_pairs import make, person, words

RO = {"accept-language": "ro"}
FAMILY = "👨\u200d👩\u200d👧"
ZONE = ZoneInfo("Europe/Bucharest")


def say(text, **values):
    return text.format(**values) if values else text


def lines(*said):
    """(sender, "day hour" in UTC)…"""
    return [SimpleNamespace(id=n, sender_id=who, created_at=datetime.fromisoformat(f"2026-12-{at}")) for n, (who, at) in enumerate(said, 1)]


def shape(page):
    """What a page shows, in its order: the days' names, "new", and each message's number with the head it shows or not."""
    out = []
    for tag, more in re.findall(r"<li( class=\"talk-[^>]*)>(?:<span>([^<]*)</span></li>)?", page):
        classes = re.search(r'class="([^"]*)"', tag)[1].split()
        if "talk-line" in classes:
            number = int(re.search(r'data-id="(\d+)"', tag)[1])
            out.append((number, "talk-follows" in classes, "talk-followed" in classes))
        else:
            out.append(unescape(more))
    return out


class Two:
    def __init__(self, tmp_path, config, **environ):
        self.app = make(tmp_path, config, NEST_TIMEZONE="Europe/Bucharest", **environ)
        self.ana, self.ion = person(self.app, "Ana"), person(self.app, "Ion")
        self.db = self.ana.db

    def told(self, a, b, body, at=None, to=0):
        m = pairs.write(self.db, a.uid, b.uid, body, to)
        if at is not None:
            with self.db.session() as s, s.begin():
                s.get(Message, m.id).created_at = at
        return m.id

    def page(self, a, b, more="", **headers):
        return a.get(f"/mesaje/with/{b.uid}{more}", headers=headers).text


@pytest.fixture
def two(tmp_path):
    return Two(tmp_path, "pairs: true, replies: true, grouped: true, smileys: true")


# --- where a line stands ----------------------------------------------------------------------------


def test_under_one_head_within_five_minutes_with_nothing_between():
    now = datetime(2026, 12, 24, 12)
    said = lines((1, "24 10:00"), (1, "24 10:05"), (1, "24 10:09"), (1, "24 10:14:01"), (2, "24 10:14:30"), (1, "24 10:15"), (1, "24 10:15:10"))
    p = grouping.places(said, zone=ZONE, now=now, say=say)
    assert [p[m.id].follows for m in said] == [False, True, True, False, False, False, True]
    assert [p[m.id].followed for m in said] == [True, True, False, False, False, True, False]
    assert [p[m.id].begins for m in said] == ["Today"] + [""] * 6
    # "new messages" stands between, so what is under it has its head
    p = grouping.places(said, zone=ZONE, now=now, say=say, new=2)
    assert not p[1].followed and not p[2].follows and p[3].follows
    assert grouping.places([], zone=ZONE, now=now, say=say) == {}


def test_a_day_is_the_sites_and_the_year_said_only_when_it_is_another():
    # 22:30 at Greenwich is past midnight in Bucharest: another day, and no head is shared over it
    said = lines((1, "22 09:00"), (1, "23 21:58"), (1, "23 22:01"), (1, "24 22:30"))
    p = grouping.places(said, zone=ZONE, now=datetime(2026, 12, 24, 23), say=say)
    assert [p[m.id].begins for m in said] == ["Tuesday, 22 December", "Wednesday, 23 December", "Yesterday", "Today"]
    assert [p[m.id].day for m in said] == ["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25"] and not p[3].follows
    assert p[4].date == "Friday, 25 December"
    p = grouping.places(said, zone=ZONE, now=datetime(2027, 1, 3, 9), say=say)
    assert p[1].begins == "Tuesday, 22 December 2026"


def test_the_days_and_the_hours_of_a_page(two):
    ana, ion, now = two.ana, two.ion, utcnow()
    noon = now.replace(hour=10, minute=0, second=0, microsecond=0)
    old = two.told(ana, ion, "de anul trecut", datetime(2025, 12, 24, 15, 30))
    a, b = two.told(ana, ion, "ieri", noon - timedelta(days=1)), two.told(ana, ion, "tot ieri", noon - timedelta(days=1, minutes=-3))
    today = two.told(ion, ana, "azi")
    page = two.page(ana, ion, **RO)
    assert shape(page) == ["miercuri, 24 decembrie 2025", (old, False, False), "Ieri", (a, False, True), (b, True, False), "Azi", "mesaje noi", (today, False, False)]
    # hours alone beside the messages, in the site's zone; each line has its whole head
    hours = re.findall(r"<time [^>]*>([^<]*)</time>", page)
    assert hours[0] == "17:30" and all(re.fullmatch(r"\d\d:\d\d", h) for h in hours) and len(hours) == 4
    assert page.count('<b dir="auto">Tu</b> <time') == 3
    english = two.page(ana, ion)
    assert [x for x in shape(english) if isinstance(x, str)] == ["Wednesday, 24 December 2025", "Yesterday", "Today"]
    # older ones, and the lines for the script, which puts the days in by itself
    assert shape(two.page(ana, ion, f"?before={b}", **RO)) == ["miercuri, 24 decembrie 2025", (old, False, False), "Ieri", (a, False, False)]
    got = two.page(ana, ion, f"/lines?after={old}", **RO)
    assert "talk-day" not in got and re.findall(r'data-date="([^"]*)"', got)[0] == grouping.date(noon - timedelta(days=1), ZONE, now, ro(two))
    assert 'data-zone="Europe/Bucharest"' in page and 'data-today="Azi" data-yesterday="Ieri"' in page


def ro(two):
    return two.app.state.nest.catalogs.translator("ro").scoped("messages")[0]


def test_one_gone_from_the_middle_does_not_take_the_head(two):
    ana, ion = two.ana, two.ion
    first, second, third = (two.told(ana, ion, x) for x in ("unu", "doi", "trei"))
    assert shape(two.page(ana, ion))[1:] == [(first, False, True), (second, True, True), (third, True, False)]
    ana.post(f"/mesaje/with/{ion.uid}/delete/{first}", headers=csrf(ana))
    assert shape(two.page(ana, ion)) == ["Today", (second, False, True), (third, True, False)]


def test_grouped_without_answers_and_answers_without_it(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    two = Two(tmp_path / "a", "pairs: true, grouped: true")
    first, second = two.told(two.ana, two.ion, "unu"), two.told(two.ana, two.ion, "doi :)")
    page = two.page(two.ana, two.ion)
    assert shape(page) == ["Today", (first, False, True), (second, True, False)]
    assert not re.search(r"talk-(answer|tools|more|drop)", page) and "doi :)" in page and 'class="talk-report"' in two.page(two.ion, two.ana)
    # what is left when the other is gone has its days too
    remove_account(two.db, two.ion.uid)
    page = two.ana.get("/mesaje/1").text
    assert shape(page) == ["Today", (first, False, True), (second, True, False)] and "data-today" not in page
    two = Two(tmp_path / "b", "pairs: true, replies: true")
    two.told(two.ana, two.ion, "unu :)")
    page = two.page(two.ana, two.ion) + two.ana.get("/mesaje/").text + two.ana.get("/mesaje/new").text
    assert not re.search(r"talk-(grouped|day|follow)|data-(day|date|today|smileys)|smileys|🙂|talk-answer-said", page) and "unu :)" in page


# --- typed faces ----------------------------------------------------------------------------------------


def test_typed_faces_are_shown_as_emoji_and_kept_as_typed(two):
    ana, ion = two.ana, two.ion
    first = two.told(ana, ion, "Bună :) <script>x</script> <3\nhttps://exemplu.ro/a:) (vezi aici:)")
    page = two.page(ion, ana)
    assert "Bună 🙂 &lt;script&gt;x&lt;/script&gt; ❤\ufe0f<br>" in page and 'href="https://exemplu.ro/a"' in page and "(vezi aici:)" in page
    assert "Bună 🙂 &lt;script&gt;" in two.page(ion, ana, "/lines") and "Bună 🙂 &lt;script&gt;" in ion.get(f"/mesaje/with/{ana.uid}/report/{first}").text
    with two.db.session() as s:
        assert s.get(Message, first).body.startswith("Bună :) <script>")
    two.told(ion, ana, "da", to=first)
    page = two.page(ana, ion, f"?answer={first}")
    assert page.count("Bună 🙂 &lt;script&gt;x&lt;/script&gt; ❤\ufe0f https://exemplu.ro/a:) (vezi aici:)") == 2  # over the answer and over the box
    assert ion.get("/mesaje/").text.count("You: da") == 1


def test_emoji_alone_are_larger_in_the_conversation_only(two):
    ana, ion = two.ana, two.ion
    for body in (":) <3", "🙂 da", FAMILY, "🙂🙂🙂🙂"):
        two.told(ana, ion, body)
    found = re.findall(r'class="talk-body([^"]*)"', two.page(ion, ana))
    assert found == [" smileys-only", "", " smileys-only", ""]
    number = two.told(ana, ion, ":)")
    with two.db.session() as s, s.begin():
        s.get(Message, number).hidden = True
    assert re.findall(r'class="talk-body([^"]*)"', two.page(ion, ana))[-1] == "" and "smileys-only" not in ion.get("/mesaje/").text


def test_no_emoji_is_cut_in_two(two):
    ana, ion = two.ana, two.ion
    first = two.told(ana, ion, "a" + FAMILY * 60)
    two.told(ana, ion, "da", to=first)
    said = re.search(r'class="talk-quote.*?<span dir="auto">([^<]*)</span>', two.page(ion, ana), re.S)[1]
    assert said == "a" + FAMILY * 17 + "…" and len(said) <= pairs.WORDS + 1
    last = two.told(ana, ion, "a" + FAMILY * 60)
    said = re.search(r'class="talk-last[^>]*>([^<]*)<', ion.get("/mesaje/").text)[1]
    assert said == "a" + FAMILY * 23 + "…"
    pairs.show(two.db, pairs.between(two.db, ion.uid, ana.uid), ion.uid, last, set(), "a" + FAMILY * 60)
    row, _lines = pairs.shown(two.db, 0)[0]
    assert row.reason == "a" + FAMILY * 59
    assert pairs.first_words("  scurt\n\n text ") == "scurt text" and pairs.first_words(":) " * 90, faces=True) == ("🙂 " * 45).strip() + "…"


def test_the_boxes_have_the_button_where_the_module_is(two, tmp_path, monkeypatch):
    import test_messages_pairs

    first = two.told(two.ana, two.ion, "unu")
    assert "data-smileys" not in two.page(two.ion, two.ana) + two.ion.get("/mesaje/new").text  # (an application without it)
    monkeypatch.setattr(test_messages_pairs, "APP", test_messages_pairs.APP.replace("  - {name: messages", "  - {name: smileys}\n  - {name: messages"))
    for n, (config, there) in enumerate((("smileys: true", 1), ("smileys: true, replies: true", 1), ("replies: true, grouped: true", 0))):
        (tmp_path / str(n)).mkdir()
        two = Two(tmp_path / str(n), f"pairs: true, {config}")
        first = two.told(two.ana, two.ion, "unu")
        for url in (f"/mesaje/with/{two.ana.uid}", f"/mesaje/with/{two.ana.uid}?answer={first}", "/mesaje/new"):
            page = two.ion.get(url).text
            assert page.count("smileys.js") == page.count(" data-smileys") == there, (config, url)
    # a box that is not there asks for nothing more than the page can do
    assert two.ion.get("/mesaje/").text.count("smileys.js") == 0


# --- the words ---------------------------------------------------------------------------------------------


def test_reporting_has_one_word_and_the_letters_keep_theirs(two, tmp_path):
    two.told(two.ana, two.ion, "Vii?")
    page = two.page(two.ion, two.ana, **RO)
    assert "Raportează mesajul" in page and "Ca să raportezi un mesaj" in page
    page += two.ion.get(f"/mesaje/with/{two.ana.uid}/report/1", headers=RO).text
    assert "emnal" not in words(page)
    (tmp_path / "l").mkdir()
    app = make(tmp_path / "l", "per_hour: 60")
    ana, ion = person(app, "Ana"), person(app, "Ion")
    ana.do("/mesaje/new", to="ion@example.ro", subject="Hram", body="Vii? :)")
    page = ion.get("/mesaje/1", headers=RO).text
    assert "Arată moderatorilor" in page and "aportea" not in page and "Vii? :)" in page
