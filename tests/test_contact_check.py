"""The contact form's check (nothing outside the site): the browser's work, the question for those without scripts, the
messages looked at first, the mails of a day."""

import hashlib
import re
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nest_contact import check, forward, service, signs
from nest_contact.models import MailPlace, Message, Spent, utcnow
from test_contact import signed_in

from nest import create_app, mail

BITS = 8
ANSWERS = {"What colour is snow?": "White", "How many legs has a dog?": " FOUR ", "What does a cow give?": "Milk"}
APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: The clubs, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont, config: {grants: "moderator: contact.manage"}}
  - name: contact
    route: /contact
    config:
      check: true
      check_bits: 8
      check_questions: "What colour is snow? = white | alb; How many legs has a dog? = 4 | four; What does a cow give? = milk"
      min_seconds: 0
      per_hour: 3
      member_name: true
      topics: "site = The site; chess = Chess club; data = My data"
      topic_scopes: "chess = club:chess"
      private_topics: data
      forward_to: all@example.org
bind:
  nest.db: {providers: [db-sqlite]}
"""
WORDS = "I found a mistake on the page about the old mill: it was built in 1783."


class Form:
    """One visitor, from one address."""

    def __init__(self, app, address="203.0.113.7", c=None):
        self.c = c or TestClient(app, client=(address, 50000), follow_redirects=False)
        self.db = app.state.nest.bindings.get("nest.db")

    def page(self, at="/contact/"):
        self.shown = self.c.get(at).text
        return self

    def hidden(self, name):
        return re.search(rf'name="{name}" value="([^"]*)"', self.shown)[1]

    def question(self):
        return re.search(r"writes: <strong>([^<]*)", self.shown)[1]

    def send(self, body=WORDS, *, work=None, at="/contact/", again=False, **values):
        if not again:
            self.page(at)
        stamp = values.pop("stamp", None) or self.hidden("stamp")
        data = {"csrf_token": self.hidden("csrf_token"), "topic": "site", "stamp": stamp, "body": body, "work": done(stamp) if work is None else work}
        r = self.c.post(at, data={**data, **values}, follow_redirects=False)
        self.shown = r.text
        return r

    def answer(self, body=WORDS, answer=None, **values):
        """Without scripts: the question of the page answered."""
        self.page()
        return self.send(body, work="", answer=ANSWERS[self.question()] if answer is None else answer, again=True, **values)


def done(stamp, bits=BITS):
    """What the browser's worker does."""
    n = 0
    while int(hashlib.sha256(f"{stamp}:{n}".encode()).hexdigest()[:8], 16) >> (32 - bits):
        n += 1
    return str(n)


def start(root: Path, text=APP, **environ):
    root.mkdir(exist_ok=True)
    (root / "module.yml").write_text(textwrap.dedent(text), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(root / "ws"), "NEST_SMTP_URL": "smtp://mail.example.org",
                                     "NEST_MAIL_FROM": "Site <site@example.org>", **environ})  # fmt: skip


@pytest.fixture
def mailed(monkeypatch):
    sent = []
    monkeypatch.setattr(mail, "send", lambda to, subject, text, reply_to=None, *, environ=None: sent.append(text) or True)
    return sent


@pytest.fixture
def app(tmp_path, mailed):
    app = start(tmp_path / "site")
    with TestClient(app):
        yield app


def kept(app, status=""):
    return service.listing(app.state.nest.bindings.get("nest.db"), status)


# --- the work ------------------------------------------------------------------------------------


def test_a_message_with_its_work_done_comes_through(app, mailed):
    one = Form(app)
    assert one.send().headers["location"].endswith("/contact/?trimis=1")
    (m,) = kept(app)
    assert (m.status, m.why, m.mail) == ("new", "", "sent") and len(mailed) == 1
    assert re.fullmatch("[0-9a-f]{64}", m.near) and m.near != m.address  # no plain address


def test_no_work_false_work_and_the_work_of_another_form_do_not(app, mailed):
    one, other = Form(app), Form(app).page()
    theirs = other.hidden("stamp")
    one.page()
    mine = one.hidden("stamp")
    false = next(str(n) for n in range(100) if not check.worked(mine, str(n), BITS))
    for work in ("", false, "-1", "٣", "9" * 40, "x"):
        r = one.send(work=work, stamp=mine)
        assert r.status_code == 400 and "Please answer the question" in r.text and WORDS in r.text, work
        assert one.hidden("stamp") == mine and "data-ask" in r.text  # the same form, its question asked from now on
    borrowed = next(w for w in (done(theirs + "x" * i) for i in range(9)) if not check.worked(mine, w, BITS))
    assert one.send(work=borrowed, stamp=mine).status_code == 400
    forged = mine.replace(mine.split(".")[1], "0" * 12)
    r = one.send(stamp=forged, work=done(forged))
    assert r.status_code == 400 and one.hidden("stamp") != forged  # not the server's
    assert kept(app) == [] and mailed == []
    assert one.send(stamp=mine, work=done(mine)).status_code == 303  # none of it spoiled the form


def test_a_form_is_good_for_one_message(app):
    one = Form(app).page()
    stamp = one.hidden("stamp")
    assert one.send(stamp=stamp).status_code == 303
    assert one.send(stamp=stamp).status_code == 303 and len(kept(app)) == 1  # pressed twice: the same message, thanked for
    r = one.send("Something else, by the form already used.", stamp=stamp)
    assert r.status_code == 400 and "already sent once" in r.text and "by the form already used" in r.text
    assert one.send("Something else, by the form already used.", again=True).status_code == 303  # the new one is good at once
    assert len(kept(app)) == 2


def test_a_form_refused_for_its_words_keeps_them_and_the_work_done(app):
    one = Form(app).page()
    stamp, work = one.hidden("stamp"), done(one.hidden("stamp"))
    r = one.send("short", stamp=stamp, work=work, email="ana@example.ro", name="Ana")
    assert r.status_code == 400 and ">short</textarea>" in r.text and "ana@example.ro" in r.text and "data-ask" not in r.text
    assert (one.hidden("stamp"), one.hidden("work")) == (stamp, work)
    r = one.send("See " + " ".join(f"https://x{i}.example" for i in range(4)), again=True, work=work)
    assert "Too many links" in r.text and one.hidden("work") == work
    assert one.send(again=True, work=work).status_code == 303
    one.page()
    assert one.hidden("work") == ""


def test_a_form_open_for_more_than_a_day_is_shown_again_with_what_was_typed(tmp_path, mailed):
    app = start(tmp_path / "site", APP.replace("min_seconds: 0", "min_seconds: 30"))
    with TestClient(app):
        one = Form(app)
        old = service.stamp(app.state.nest.secret, time.time() - service.DAY - 5)
        r = one.send(stamp=old)
        assert r.status_code == 400 and "open for more than a day" in r.text and WORDS in r.text and one.hidden("stamp") != old
        assert one.send(again=True).status_code == 303  # its writer has waited already


def test_two_sent_with_one_form_at_the_same_moment(app):
    stamp = Form(app).page().hidden("stamp")
    work, senders = done(stamp), [Form(app, f"198.51.{i}.1").page() for i in range(4)]
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda i: senders[i].send(f"Words number {['one', 'two', 'three', 'four'][i]}, all others.", stamp=stamp, work=work,
                                                        again=True).status_code, range(4)))  # fmt: skip
    assert sorted(codes) == [303, 400, 400, 400] and len(kept(app)) == 1


def test_a_second_process_that_was_first_wins(app, monkeypatch):
    """Two workers that both saw the form unused: the database lets one in, and the other then sees it."""
    one = Form(app).page()
    stamp, real, tries = one.hidden("stamp"), check.Admission.again, []
    assert one.send(stamp=stamp).status_code == 303

    def too_early(self, s, values):  # as if the first were not there yet
        tries.append(values["body"])
        return None if len(tries) % 2 else real(self, s, values)

    monkeypatch.setattr(check.Admission, "again", too_early)
    r = one.send("Other words by the same form.", stamp=stamp)
    assert r.status_code == 400 and "already sent once" in r.text and len(tries) == 2
    assert Form(app, "198.51.100.1").send(stamp=stamp).status_code == 303 and len(tries) == 4  # the same words: thanked for
    assert len(kept(app)) == 1


def test_used_forms_are_forgotten_once_they_would_have_ended(app):
    one = Form(app)
    one.send()
    with one.db.session() as s:
        (row,) = s.query(Spent).all()
    assert len(row.key) == 64 and timedelta(hours=23) < row.until - utcnow() < timedelta(hours=25)
    assert check.forget_spent(one.db) == 0
    assert check.forget_spent(one.db, utcnow() + timedelta(days=2)) == 1


def test_the_same_message_from_another_network_is_the_same(app, mailed):
    """A phone that lost its network after the first try sends again, from another address."""
    one = Form(app).page()
    stamp, words = one.hidden("stamp"), WORDS + " I can send a photo of the date above its door."
    assert one.send(words, stamp=stamp).status_code == 303
    assert Form(app, "198.51.100.9").send(words, stamp=stamp).status_code == 303
    Form(app, "198.51.100.10").send(words + "!", email="ana@example.ro")
    before = len(kept(app))
    Form(app, "192.0.2.77").send(words + "!", email="ana@example.ro")  # a new form, the same writer
    assert len(kept(app)) == before == 2 and len(mailed) == 1


def test_what_tells_something_new_is_another_message(app):
    """The same words with an email added, signed, or on another subject: the team that reads it would never know."""
    one, words = Form(app, "203.0.113.50"), "What do you keep about me, please, and since when?"
    for said in ({}, {}, {"topic": "data"}, {"topic": "data"}, {"topic": "data", "email": "ana@example.ro"}):
        assert one.send(words, **said).status_code == 303
    assert [(m.topic, m.email) for m in reversed(kept(app))] == [("site", ""), ("data", ""), ("data", "ana@example.ro")]
    # nor does somebody else who wrote first, with one's email
    Form(app, "198.51.100.1").send("Please delete my account.", email="ion@example.ro")
    Form(app, "192.0.2.1").send("Please delete my account.", email="ion@example.ro", topic="data")
    assert [m.topic for m in kept(app)][:2] == ["data", "site"]
    # by a form already used too: another subject is another message
    late = Form(app, "192.0.2.9").page()
    stamp = late.hidden("stamp")
    assert late.send("One more question, about the club.", stamp=stamp).status_code == 303
    assert "already sent once" in late.send("One more question, about the club.", stamp=stamp, topic="chess").text
    assert late.send("One more question, about the club.", topic="chess", again=True).status_code == 303 and kept(app)[0].topic == "chess"


def test_an_ipv6_home_is_one_visitor(app, tmp_path, mailed):
    codes = [Form(app, f"2001:db8:5:1::{i}").send(f"A letter, the {n} of them.").status_code for i, n in enumerate(("one", "two", "three", "four"), 1)]
    assert codes == [303, 303, 303, 400] and Form(app, "2001:db8:5:2::1").send("A letter from the next house.").status_code == 303
    assert service.household("203.0.113.9") == service.household("::ffff:203.0.113.9") != service.household("203.0.113.10")
    # so too where nobody asked for the check
    other = start(tmp_path / "other", re.sub(r"      check.*\n", "", APP))
    with TestClient(other):
        assert {Form(other, f"2001:db8:5:1::{i}").send(f"A letter, number {i}.", work="").status_code for i in range(5)} == {303, 400}


def test_half_a_letter_of_a_program_is_no_error(app):
    one = Form(app).page()
    stamp = one.hidden("stamp")
    parts = {"csrf_token": one.hidden("csrf_token"), "topic": "site", "stamp": stamp, "work": done(stamp), "body": "A text of a program: +2AA-."}
    text = "".join(f'--x\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in parts.items()) + "--x--\r\n"
    r = one.c.post("/contact/", content=text.encode(), headers={"content-type": "multipart/form-data; boundary=x; charset=utf-7"})
    # starlette before 1.11 read the form in its charset (half a letter, kept as "?"); since then it is left as it was sent
    assert r.status_code == 303 and kept(app)[0].body in ("A text of a program: ?.", "A text of a program: +2AA-.")


def test_a_link_is_counted_once(app):
    three = " and ".join(f"https://www.x{i}.example/a" for i in range(3))
    assert Form(app).send(f"See {three}").status_code == 303
    assert "Too many links" in Form(app).send(f"See {three} and www.x4.example").text


def test_an_email_is_one_address(app):
    for wrong in ("a,victim@example.ro", "a;b@example.ro", "<a@example.ro", "a:;@example.ro", 'a"@example.ro', "a@example.ro>"):
        assert "does not look right" in Form(app).send(email=wrong).text, wrong
    assert Form(app).send(email="ana.o'neil+club?bcc=x@example.ro").status_code == 303
    site = TestClient(app)
    site.db = Form(app).db
    page = signed_in(site, "root@example.ro", ["admin"]).get(f"/admin/contact/{kept(app)[0].id}").text
    assert "mailto:ana.o%27neil%2Bclub%3Fbcc%3Dx@example.ro?subject=" in page


# --- the question -----------------------------------------------------------------------------------


def test_without_scripts_the_question_lets_one_in(app):
    one = Form(app).page()
    assert one.question() == Form.question(one) and '<script src="/assets/contact/check.js' in one.shown
    assert one.answer().status_code == 303 and kept(app)[0].status == "new"
    r = one.answer("The second message, about the bridge.", answer="  ")
    assert r.status_code == 400 and "Please answer" in r.text and "about the bridge" in r.text


def test_a_wrong_answer_brings_another_question_and_keeps_what_was_typed(app):
    one = Form(app)
    for _ in range(5):
        one.page()
        before, stamp = one.question(), one.hidden("stamp")
        r = one.send(work="", answer="purple", again=True, email="ana@example.ro", topic="chess")
        assert r.status_code == 400 and "not the answer" in r.text and WORDS in r.text and "ana@example.ro" in r.text and "purple" not in r.text
        assert '<option value="chess" selected>' in r.text and one.question() != before and one.hidden("stamp") != stamp
    assert one.send(work="", answer=ANSWERS[one.question()], again=True).status_code == 303
    # the answer of another question than the stamp's
    one.page()
    another = next(a for q, a in ANSWERS.items() if q != one.question())
    assert one.send("Another message, for another day.", work="", answer=another, again=True).status_code == 400


def test_wrong_answers_are_counted_by_neighbourhood(app):
    for i in range(check.TRIES):
        assert "not the answer" in Form(app, f"203.0.113.{i}").answer(answer="purple").text
    late = Form(app, "203.0.113.200")
    r = late.answer()
    assert r.status_code == 400 and "Too many wrong answers" in r.text and WORDS in r.text
    assert late.send().status_code == 303  # the work is not the question's
    assert Form(app, "198.51.100.1").answer("Another message, from far away.").status_code == 303


def test_answers_are_compared_plainly():
    ((q, answers),) = check.questions("Cine a fost? = Ștefan cel Mare | stephen the great;  Nobody knows = ; = x")
    assert q == "Cine a fost?"
    assert all(check.plain(said) in answers for said in ("ŞTEFAN CEL MARE", "stefan  cel-mare", "Stephen the Great."))
    assert check.plain(" !") not in answers
    assert [p["q"] for _, p in check.problems({"check_questions": "a = b; Nobody knows = ; c = !!"})] == ["Nobody knows", "c"]


def test_a_form_shown_anew_asks_the_same_question_of_who_answered_it(app):
    """Open for more than a day, or sent once already: the answer typed stays good, so Send is enough, as the page says."""
    secret, among = app.state.nest.secret, check.questions(APP.split('check_questions: "')[1].split('"')[0])
    for i in range(6):
        one, words = Form(app, f"10.{i}.0.1"), f"The letter of the visitor {'abcdef'[i]}, without scripts."
        old = service.stamp(secret, time.time() - service.DAY - 5)
        answer = ANSWERS[check.asked(secret, old, among)[0]]
        r = one.send(words, stamp=old, work="", answer=answer)
        assert "open for more than a day" in r.text and ANSWERS[one.question()] == answer and f'value="{answer}"' in r.text
        assert one.send(words, work="", answer=answer, again=True).status_code == 303
    used = Form(app).page()
    stamp, answer = used.hidden("stamp"), ANSWERS[used.question()]
    assert used.send("The first letter.", stamp=stamp, work="", answer=answer).status_code == 303
    assert "already sent once" in used.send("The second letter.", stamp=stamp, work="", answer=answer).text and ANSWERS[used.question()] == answer
    assert used.send("The second letter.", work="", answer=answer, again=True).status_code == 303


def test_a_long_answer_costs_nothing(app):
    long = "\N{ARABIC LIGATURE SALLALLAHOU ALAYHE WASALLAM}" * 100_000  # each stands for eighteen letters
    began = time.perf_counter()
    assert check.plain(long) == check.plain(long[: check.ANSWER_MOST])
    signs.words(long)
    assert time.perf_counter() - began < 0.1 and len("".join(signs.words(long))) <= 2 * signs.READ


def test_where_no_question_is_set_the_form_says_it_needs_scripts_and_loses_nothing(tmp_path, mailed):
    app = start(tmp_path / "site", re.sub(r"      check_questions:.*\n", "", APP))
    with TestClient(app):
        one = Form(app).page()
        assert "needs JavaScript" in one.shown and 'name="answer"' not in one.shown
        r = one.send(work="", again=True)
        assert r.status_code == 400 and "needs JavaScript to send" in r.text and WORDS in r.text
        assert one.send(again=True).status_code == 303


def test_signing_in_is_no_pass(app):
    db = app.state.nest.bindings.get("nest.db")
    site = TestClient(app)
    site.db = db
    ana = Form(app, c=signed_in(site, "ana@example.ro", name="Ana B."))
    r = ana.send(work="", sign="1")
    assert r.status_code == 400 and ana.question() in ANSWERS and 'name="sign" value="1" checked' in r.text
    assert ana.send(sign="1", again=True).status_code == 303 and kept(app)[0].name == "Ana B."


# --- off by default ------------------------------------------------------------------------------------


def test_a_site_that_did_not_ask_for_it_is_as_it_was(tmp_path, mailed):
    app = start(tmp_path / "site", re.sub(r"      check.*\n", "", APP))
    with TestClient(app):
        one = Form(app).page()
        for word in ("check.js", 'name="work"', 'name="answer"', "contact-ask", "JavaScript"):
            assert word not in one.shown, word
        old = one.hidden("stamp").split(".")[0]
        before = service._signed(app.state.nest.secret, old)  # a form open while the site was brought up to date
        assert one.send(work="", stamp=before).status_code == 303 and one.send("The second one, by the same form.", work="", stamp=before).status_code == 303
        assert Form(app, "198.51.100.1").send("Совсем другое письмо, целиком на другом алфавите.", work="").status_code == 303
        assert {m.status for m in kept(app)} == {"new"} and {m.near for m in kept(app)} == {""} and len(mailed) == 3
        site = TestClient(app)
        site.db = one.db
        assert "To check" not in signed_in(site, "root@example.ro", ["admin"]).get("/admin/contact/").text


# --- to check ----------------------------------------------------------------------------------------------

LONG = "Good evening, we offer the best prices for every garden tool you may ever need, write to us today and ask for {} our list."


def test_people_who_write_as_people_do_are_never_looked_at_first(app):
    said = [
        "Buna ziua, nu pot intra in cont de ieri seara, imi puteti spune ce sa fac?",
        "buna ziua nu pot intra in cont de ieri seara",
        "Bună ziua, nu pot intra în cont.",
        "Bună ziua, nu pot intra în cont.",
        "Hello! I cannot sign in since yesterday, what should I do? Thank you.",
        "Vezi https://example.com/poza-mea și https://example.org/alta, acolo e greșeala.",
        "MERGE GREU DE PE TELEFON!!! 😀😀",
        "12345 67890 !!!!",
        "Jocul are o greșeală la piața din sat: prețul grâului se vede de două ori, iar când apăs pe el nu se întâmplă nimic.",
        "Am și eu o întrebare despre piața din sat: de ce se vede prețul grâului de două ori și de ce nu pot cumpăra?",
    ]
    for i, words in enumerate(said):
        assert Form(app, f"10.{i}.0.1").send(words).status_code == 303, words
    here = Form(app, "10.99.0.1")
    assert here.answer("Without scripts: the page http://testserver/contact/ has no title, and www.testserver neither.").status_code == 303
    assert [(m.body, m.why) for m in kept(app) if m.why] == [] and len(kept(app)) == 11


@pytest.mark.parametrize(("sign", "sent"), [
    ("same", lambda app: Form(app, "198.51.100.1").send(LONG.format("today"))),
    ("links", lambda app: Form(app).answer("Look at https://garden.example/tools for our offer.")),
    ("links", lambda app: Form(app).answer("Look at http://testserver@garden.example/tools for our offer.")),
    ("alphabet", lambda app: Form(app).send("Предлагаем лучшие цены на инструменты: https://garden.example")),
])  # fmt: skip
def test_what_is_unusual_waits_with_why(app, mailed, sign, sent):
    assert Form(app, "192.0.2.1").send(LONG.format("now")).status_code == 303
    mailed.clear()
    assert sent(app).status_code == 303  # its writer is told nothing of it
    (m,) = kept(app, "check")
    assert m.why == sign and m.mail == "" and mailed == []


def test_one_writer_from_another_network_is_no_sign(app):
    """A word corrected and sent again, from the phone's other network; the same email from everywhere is one."""
    for i, more in enumerate(("today", "now", "soon")):
        assert Form(app, f"10.{i}.0.1").send(LONG.format(more), email="ana@example.ro").status_code == 303
        assert [m.why for m in kept(app, "check")] == ([] if i < 2 else ["same"])
    Form(app, "10.9.0.1").send(LONG.format("never"), email="dan@example.ro")
    assert [m.why for m in kept(app, "check")] == ["same", "same"]


def test_a_link_to_another_site_is_seen_behind_this_ones_name():
    for link in ("https://club.example:x@evil.example/a", "https://evil.example\\@club.example/", "www.evil.example", "HTTPS://Evil.Example:443"):
        assert signs.elsewhere(f"Look at {link} now", "club.example"), link
    for link in ("https://club.example/a", "https://www.club.example:443/@name", "http://club.example."):
        assert not signs.elsewhere(f"Look at {link} now", "club.example"), link


def test_the_wait_is_said_aloud():
    """A reader aloud says what comes into a place that was already there: not one that was hidden till then."""
    css = (Path(check.__file__).parent / "static" / "contact.css").read_text(encoding="utf-8")
    assert re.search(r"\.contact-wait[^{]*\{[^}]*display: *none", css) is None and ".contact-wait:empty { position: absolute; }" in css


def test_many_at_once_from_neighbours(app):
    said = ["one", "two", "three", "four", "five", "six", "seven", "eight"]
    for i, n in enumerate(said):
        assert Form(app, f"203.0.113.{i + 1}").send(f"A letter, the {n} of them.").status_code == 303
    assert [(m.body, m.why) for m in reversed(kept(app, "check"))] == [("A letter, the seven of them.", "near"), ("A letter, the eight of them.", "near")]
    assert Form(app, "203.0.114.1").send("A letter from the next street.").status_code == 303 and len(kept(app, "check")) == 2
    with Form(app).db.session() as s, s.begin():
        s.query(Message).update({Message.created_at: utcnow() - timedelta(days=3)})
    service.forget_addresses(Form(app).db)
    assert {(m.address, m.near) for m in kept(app)} == {("", "")}


def test_neighbourhoods_and_alphabets():
    assert service.neighbourhood("203.0.113.9") == service.neighbourhood("::ffff:203.0.113.200") == "203.0.113.0/24"
    assert service.neighbourhood("2001:db8:1:2::3") == service.neighbourhood("2001:db8:1:ffff::") != service.neighbourhood("2001:db8:2::")
    assert service.neighbourhood("testclient") == "testclient" and service.neighbourhood("") == ""
    russian, greek = "Добрый день, как войти?", "Καλημέρα σας"
    assert signs.foreign(russian, ["ro", "en"]) and not signs.foreign(russian, ["ro", "ru"]) and not signs.foreign(russian + " login", ["en"])
    assert signs.foreign(greek, ["ro"]) and not signs.foreign(greek, ["el"]) and not signs.foreign("こんにちは", ["ja"])
    assert signs.foreign("Hello there", ["el"]) and not signs.foreign("Здраво, svete", ["sr"]) and not signs.foreign("Bună ziua", ["pt-BR"])
    assert signs.alike(signs.words(LONG.format("today")), signs.words(LONG.format("now").upper()))
    assert not signs.alike(signs.words(LONG), signs.words(WORDS))


def test_what_is_all_right_becomes_new_and_is_mailed_once(app, mailed):
    Form(app).send("Предлагаем лучшие цены на инструменты для сада.")
    Form(app).send("Совсем другое письмо, тоже на другом алфавите.")
    site = TestClient(app)
    site.db = Form(app).db
    root = signed_in(site, "root@example.ro", ["admin"])
    page = root.get("/admin/contact/?status=check").text
    assert "To check (2)" in page and "alphabet the site&#39;s languages do not use" in page and 'aria-current="page"' in page
    second, first = kept(app, "check")
    page = root.get(f"/admin/contact/{first.id}").text
    assert "It is all right" in page and "Archive</button>" not in page and "What is unusual" in page
    assert service.one(site.db, first.id).status == "check" and mailed == []  # opening it decides nothing

    def says(status, m):
        return root.post(f"/admin/contact/{m.id}/status", data={"csrf_token": root.cookies["nest_csrf"], "status": status}, follow_redirects=False)

    assert says("new", first).headers["location"].endswith("/admin/contact/?status=check")
    assert says("new", first).status_code == 303 and says("archived", first).status_code == 303 and says("new", first).status_code == 303
    assert len(mailed) == 1 and "Предлагаем" in mailed[0]
    says("check", first)  # nobody puts one there by hand
    assert service.one(site.db, first.id).status == "new"
    says("delete", second)
    assert kept(app, "check") == [] and len(kept(app)) == 1 and len(mailed) == 1
    from nest_auth.audit import entries  # noqa: PLC0415

    assert [(e.before, e.after) for e in entries(site.db, action="contact.")][-1] == ("check", "new")


def test_what_waits_is_read_by_those_who_read_its_subject(app):
    for i, topic in enumerate(("site", "chess", "data")):
        Form(app, f"10.{i}.0.1").send(f"Письмо номер {['один', 'два', 'три'][i]}, целиком на другом алфавите.", topic=topic)
    site = TestClient(app)
    site.db = Form(app).db
    ids = {m.topic: m.id for m in kept(app, "check")}
    assert set(ids) == {"site", "chess", "data"}
    chess = signed_in(site, "chess@example.ro", ["moderator"], "club:chess")
    keeper = signed_in(site, "keeper@example.ro", ["moderator"])
    owner = signed_in(site, "owner@example.ro", ["admin"])
    for who, reads in ((chess, {"chess"}), (keeper, {"site", "chess"}), (owner, set(ids))):
        page = who.get("/admin/contact/?status=check").text
        assert f"To check ({len(reads)})" in page
        for topic, n in ids.items():
            assert (f"/contact/{n}\"" in page) is (topic in reads), topic
            assert who.get(f"/admin/contact/{n}").status_code == (200 if topic in reads else 404)
    said = {"csrf_token": chess.cookies["nest_csrf"], "status": "new"}
    assert chess.post(f"/admin/contact/{ids['data']}/status", data=said).status_code == 404
    assert signed_in(site, "nobody@example.ro").get("/admin/contact/?status=check").status_code == 403
    told = {x["key"]: x["count"] for a in app.state.nest.gather("agent.attention") for x in (a or [])}
    assert (told["contact.new"], told["contact.check"]) == (0, 3)


# --- the mails of a day ----------------------------------------------------------------------------------------


def test_no_more_than_the_days_mails_whatever_comes_at_once(tmp_path, mailed):
    app = start(tmp_path / "site", APP.replace("per_hour: 3", "per_hour: 3\n      mail_most_a_day: 5"))
    with TestClient(app):
        db = app.state.nest.bindings.get("nest.db")
        said = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
        senders = [Form(app, f"10.{i}.0.1").page() for i in range(12)]
        with ThreadPoolExecutor(6) as pool:
            codes = list(pool.map(lambda i: senders[i].send(f"A letter, the {said[i]} of them.", again=True).status_code, range(12)))
        assert codes == [303] * 12 and len(kept(app)) == 12 and len(mailed) == 5
        assert sum("this is the last" in text and "At most 5" in text for text in mailed) == 1
        assert [m.mail for m in kept(app)].count("over") == 7 == service.unmailed(db)
        site = TestClient(app)
        site.db = db
        root = signed_in(site, "root@example.ro", ["admin"])
        assert "7 new messages were not mailed" in root.get("/admin/contact/").text
        over = next(m for m in kept(app) if m.mail == "over")
        assert "The message is only here" in root.get(f"/admin/contact/{over.id}").text and service.unmailed(db) == 6
        # one that waited and is all right is under the same limit
        Form(app, "10.50.0.1").send("Предлагаем лучшие цены на инструменты для сада.")
        (m,) = kept(app, "check")
        root.post(f"/admin/contact/{m.id}/status", data={"csrf_token": root.cookies["nest_csrf"], "status": "new"})
        assert len(mailed) == 5 and service.one(db, m.id).mail == "over"
        with db.session() as s, s.begin():  # a day later, for two of them
            s.query(MailPlace).filter(MailPlace.place <= 2).update({MailPlace.at: utcnow() - timedelta(hours=25)})
        for i in range(3):
            Form(app, f"10.6{i}.0.1").send(f"A letter of the next day, the {said[i]}.")
        assert len(mailed) == 7


def test_a_mail_the_server_refused_is_said_in_the_panel(app, mailed, monkeypatch):
    monkeypatch.setattr(mail, "send", lambda *a, **k: False)
    assert Form(app).send().status_code == 303
    (m,) = kept(app)
    site = TestClient(app)
    site.db = Form(app).db
    root = signed_in(site, "root@example.ro", ["admin"])
    assert m.mail == "failed" and "Not mailed" in root.get("/admin/contact/").text
    assert "the mail server did not take it" in root.get(f"/admin/contact/{m.id}").text


def test_a_place_another_worker_took_is_not_taken_twice(app, monkeypatch):
    db = Form(app).db
    with db.session() as s, s.begin():
        s.add_all([Message(id=i, body="x" * 10) for i in (1, 2)])
        s.add(MailPlace(place=1, at=utcnow() - timedelta(days=3)))
    real, tries = forward._take, []

    def lost_once(*said):
        tries.append(said)
        if len(tries) == 1:
            raise forward._Lost
        return real(*said)

    monkeypatch.setattr(forward, "_take", lost_once)
    assert forward.take(db, 1, 1) == (True, True) and len(tries) == 2
    assert forward.take(db, 1, 1) == (False, False)  # mailed once
    assert forward.take(db, 2, 1) == (False, False) and service.one(db, 2).mail == "over"


def test_the_browsers_sha_256_is_the_servers():
    """The worker's own SHA-256, run by node where there is one: its number is work done, for a stamp of any length."""
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    if not (node := shutil.which("node")):
        pytest.skip("no node here")
    worker = Path(check.__file__).parent / "static" / "check-worker.js"
    stamps = [service.stamp("k"), "x", "y" * 53, "z" * 54, "w" * 60, "v" * 130]
    script = "var out = []; function postMessage(n) { out.push(n); } var onmessage;" + worker.read_text(encoding="utf-8")
    script += f"{stamps!r}.forEach(function (s) {{ onmessage({{data: {{stamp: s, bits: 10}}}}); }}); console.log(out.join(' '));"
    found = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout.split()
    assert [check.worked(s, n, 10) for s, n in zip(stamps, found, strict=True)] == [True] * len(stamps)
