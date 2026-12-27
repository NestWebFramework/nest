"""A room in a real browser: what is said, answered, signed, corrected and deleted, with every answer of the site late or out of its order,
and a phone's first tap on Send. Whatever came first, the page ends as one loaded anew. Needs Playwright and its browsers, else left out:

    uv run --with playwright pytest tests/test_hub_browser.py"""

import contextlib
import random
import re
import socket
import threading
import time

import pytest
from nest_chat import service as chat
from nest_chat.models import ChatMessage, ChatSign, utcnow
from nest_hub.live import Live
from sqlalchemy import delete
from test_hub import client, csrf, say
from test_hub_answers import ON, act, answer, lines, older, site

sync_api = pytest.importorskip("playwright.sync_api")
uvicorn = pytest.importorskip("uvicorn")
ROOM = "/discutii/lounge"
BOX, SEND = ".hub-say textarea", ".hub-say button:not([type=button])"
MANY = ON.replace("replies: true", "replies: true, per_minute: 5000, signs_per_minute: 5000")

# the messages of a page, told the same however they came there (a line's key is as it was last told: a quote may have changed since)
SHOWN = """() => {
  const say = (x) => x.nodeType === 3 ? x.data.replace(/\\s+/g, " ").trim() : x.nodeType !== 1 || x.matches(".hub-acts, .hub-new, [type=hidden]") ? "" :
    `<${x.localName} ${[...x.attributes].map((a) => a.name === "class" ? "class=" + [...x.classList].filter((c) => c !== "hub-open" && c !== "hub-found").sort().join(".") : `${a.name}=${a.value}`)
      .filter((a) => a !== "class=" && !a.startsWith("data-key=") && !a.startsWith("style=")).sort().join(" ")}>${[...x.childNodes].map(say).filter(Boolean).join("|")}`;
  return [...document.querySelectorAll(".hub-lines > li")].map(say).filter(Boolean);
}"""


@contextlib.contextmanager
def running(app):
    """The site on this machine, and its address."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = server.force_exit = True
    thread.join(10)


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    app = site(tmp_path_factory.mktemp("hub"), MANY)
    who = {n: client(app, f"{n}@example.ro", name=n.capitalize()) for n in ("ana", "ion", "mia")}
    with running(app) as at:
        yield at, who, app


@pytest.fixture(scope="module", params=["chromium", "phone", "firefox"])
def browser(request):
    with sync_api.sync_playwright() as p:
        try:
            b = (p.firefox if request.param == "firefox" else p.chromium).launch()
        except sync_api.Error:
            pytest.skip(f"no {request.param} here")
        b.phone = request.param == "phone"
        b.like = p.devices["Pixel 5"] if b.phone else {"viewport": {"width": 1000, "height": 700}}
        yield b
        b.close()


class Tab:
    """Ana's page, whose answers may be brought late: the site has done what was asked, the page does not know it yet."""

    def __init__(self, browser, served):
        self.at, self.who, self.app = served
        self.context = browser.new_context(**browser.like, locale="ro-RO")
        self.context.set_default_timeout(5000)
        self.context.add_cookies([{"name": k, "value": v, "url": self.at} for k, v in self.who["ana"].cookies.items()])
        self.page, self.phone, self.held, self.wrong, self.late = self.context.new_page(), browser.phone, [], [], lambda _r: 0
        self.page.on("pageerror", lambda e: self.wrong.append(str(e)))
        self.page.route("**/discutii/**", self._ask)

    def _ask(self, route):
        after = self.late(route.request)
        if not after:
            return route.fallback()
        got = route.fetch(max_redirects=0)
        self.held.append((time.monotonic() + after, route, got))

    def wait(self, seconds):
        """The page's own time: what is held is brought when it is due."""
        end = time.monotonic() + seconds
        while time.monotonic() < end or self.held:
            self.page.wait_for_timeout(20)
            for one in [x for x in self.held if x[0] <= time.monotonic()]:
                self.held.remove(one)
                with contextlib.suppress(sync_api.Error):  # the page asked anew and wants this one no more
                    one[1].fulfill(response=one[2])

    def go(self):
        self.page.goto(self.at + ROOM)
        self.wait(0.5)

    def write(self, text):
        self.page.click(BOX)
        self.page.keyboard.type(text)
        self.page.click(SEND)

    def row(self, id_):
        """The row of what may be done, opened as one does there."""
        body = self.page.locator(f"#m-{id_} .hub-body")
        body.scroll_into_view_if_needed()
        if not self.phone:
            body.hover(position={"x": 4, "y": 6})  # (the row of the one under it stands at the right)
        elif not self.page.locator(f"#m-{id_}.hub-open").count():
            other = self.page.locator(".hub-open .hub-body")
            if other.count():  # its row is over the message before it: another tap closes it
                other.tap(position={"x": 4, "y": 6})
            body.tap(position={"x": 4, "y": 6})
        return self.page.locator(f"#m-{id_} .hub-acts")

    def press(self, what):
        (what.tap if self.phone else what.click)()

    def shown(self, text):
        return self.page.locator(".hub-line:not(.hub-sending) .hub-body", has_text=re.compile(f"^{re.escape(text)}$")).count()

    def as_anew(self):
        """Whether the page is as one loaded now."""
        other = self.context.new_page()
        for _ in range(2):  # (the second time nothing is new)
            other.goto(self.at + ROOM)
        other.wait_for_timeout(200)
        want, got = other.evaluate(SHOWN), self.page.evaluate(SHOWN)
        other.close()
        assert len(got) == len(want) and not [(a, b) for a, b in zip(got, want, strict=True) if a != b]
        assert not self.wrong


@pytest.fixture
def tab(browser, served):
    chat._sent.clear()
    with served[1]["ana"].db.session() as s, s.begin():
        s.execute(delete(ChatSign))
        s.execute(delete(ChatMessage))
    t = Tab(browser, served)
    yield t
    t.context.close()


def asks(method, end="", seconds=1.0, times=1):
    """Which answers come late: the first ones of a kind."""
    left = [times]

    def late(request):
        path = request.url.split("?")[0]
        if request.method != method or not path.endswith(end) or path.endswith("/read") or left[0] <= 0:
            return 0
        left[0] -= 1
        return seconds

    return late


# --- the first message, whatever comes late ---------------------------------------------------------


@pytest.mark.parametrize("before", [0, 2])
@pytest.mark.parametrize("late", [("GET", "/lines", 0.9), ("POST", "/lounge", 0.9)])
def test_the_first_message_is_there_once_whatever_comes_late(tab, before, late):
    for i in range(before):
        say(tab.who["ion"], f"dinainte {i}")
    tab.late = asks(late[0], late[1], late[2])
    tab.page.goto(tab.at + ROOM)
    tab.page.wait_for_timeout(150)
    tab.write("prima")
    tab.page.wait_for_timeout(150)
    assert tab.page.locator(".hub-line .hub-body", has_text="prima").count() == 1  # at once, faint at most
    tab.wait(1.2)
    assert tab.shown("prima") == 1
    tab.write("a doua")
    tab.wait(0.6)
    assert tab.shown("a doua") == 1 and not tab.page.locator(".hub-sending").count()
    tab.as_anew()


def test_after_long_away_nothing_is_left_out_in_between(tab):
    """More was said while the connection was dead than a page holds, and one writes before the page has asked for it."""
    say(tab.who["ion"], "dinainte")
    tab.go()
    with tab.who["ion"].db.session() as s, s.begin():
        s.add_all(ChatMessage(room="hub.lounge", speaker="u0", name="Altul", body=f"lipsă {i}", created_at=utcnow()) for i in range(60))
    tab.write("prima")
    tab.wait(0.4)
    assert tab.shown("prima") == 1
    tab.page.evaluate("dispatchEvent(new Event('online'))")
    tab.wait(0.6)
    ids = [int(x) for x in tab.page.eval_on_selector_all(".hub-line[data-id]", "e => e.map((x) => x.dataset.id)")]
    assert ids == list(range(ids[0], ids[-1] + 1)) and tab.page.locator(".hub-older").is_visible()
    tab.as_anew()
    tab.page.click(".hub-older")
    tab.wait(0.5)
    assert tab.shown("dinainte") == 1 and not tab.wrong


def test_what_was_asked_before_a_change_does_not_bring_back_what_it_changed(tab):
    """A page woken asks what it missed; its answer is from before a correction, a sign and a deletion, and comes after them."""
    ana, ion, mia = (tab.who[n] for n in ("ana", "ion", "mia"))
    say(mia, "salut")  # (somebody's first takes fewer signs)
    one, two, three = (say(mia, t)["id"] for t in ("unu", "doi", "trei"))
    four = answer(ion, one, "patru").json()["id"]
    tab.go()
    tab.late = asks("GET", "/lines", 1.2)
    tab.page.evaluate("dispatchEvent(new Event('online'))")
    tab.page.wait_for_timeout(300)
    act(mia, one, do="edit", body="unu corectat")
    act(ion, two, do="sign", sign="bravo", on="1")
    act(mia, three, do="delete")
    tab.page.wait_for_timeout(300)
    for _ in ("before that answer", "after it"):
        assert tab.shown("unu corectat") == 1 and not tab.shown("trei")
        assert tab.page.locator(f"#m-{two} .hub-sign").count() == 1
        assert "unu corectat" in tab.page.inner_text(f"#m-{four} .hub-quote")
        tab.wait(1.3)
    act(mia, one, do="delete")
    tab.wait(0.3)
    assert tab.page.locator(f"#m-{four} .hub-quote-gone").count() == 1
    assert ana.uid
    tab.as_anew()


def test_ones_own_act_answered_late_does_not_undo_what_came_after_it(tab):
    ion = tab.who["ion"]
    say(ion, "salut")
    one = say(ion, "unu")["id"]
    tab.go()
    tab.late = asks("POST", f"/m/{one}", 1.0)
    tab.press(tab.row(one).locator('[data-sign="like"]'))
    tab.page.wait_for_timeout(300)
    act(tab.who["mia"], one, do="sign", sign="like", on="1")
    act(ion, one, do="edit", body="unu, dar altfel")
    tab.wait(1.3)
    assert tab.shown("unu, dar altfel") == 1
    assert tab.page.inner_text(f"#m-{one} .hub-sign-n") == "2" and tab.page.locator(f"#m-{one} .hub-sign-mine").count() == 1
    # deleted while the sign was on its way
    tab.late = asks("POST", f"/m/{one}", 1.0)
    tab.press(tab.page.locator(f"#m-{one} .hub-sign-mine"))
    tab.page.wait_for_timeout(200)
    act(ion, one, do="delete")
    tab.wait(1.2)
    assert not tab.page.locator(f"#m-{one}").count()
    tab.as_anew()


@pytest.mark.parametrize("seed", range(6))
def test_in_any_order_the_page_ends_as_one_loaded_anew(tab, seed):
    """Two others and Ana do what comes to them, every answer to her page late by some part of a second."""
    luck = random.Random(seed)
    ana, ion, mia = (tab.who[n] for n in ("ana", "ion", "mia"))
    for i in range(4):
        say(luck.choice((ion, mia)), f"dinainte {i}")
    tab.go()
    tab.late = lambda r: 0 if r.url.endswith("/read") else luck.choice((0, 0, 0.1, 0.3, 0.7))
    for step in range(14):
        ids = [m["id"] for m in lines(ion)]
        other, target = luck.choice((ion, mia)), luck.choice(ids) if ids else 0
        seen = [int(x) for x in tab.page.eval_on_selector_all(".hub-line[data-id]:not(.hub-mine)", "e => e.map((x) => x.dataset.id)")]
        what = luck.choice(["say", "answer", "edit", "sign", "sign", "delete", "write", "reply", "press", "woken"])
        if what == "say":
            say(other, f"spus {step}")
        elif what == "answer":
            answer(other, target, f"răspuns {step}")
        elif what == "edit":
            for c in (ion, mia):
                act(c, target, do="edit", body=f"corectat {step}")
        elif what == "sign":
            act(other, target, do="sign", sign=luck.choice(("like", "thanks")))
        elif what == "delete":
            for c in (ion, mia):
                act(c, target, do="delete")
        elif what == "woken":
            tab.page.evaluate("dispatchEvent(new Event('online'))")
        elif what == "write" or not seen:
            tab.write(f"scris {step}")
        else:
            try:  # (it may go from under the hand)
                tab.press(tab.row(luck.choice(seen)).locator('[data-sign="like"]' if what == "press" else '[data-do="answer"]'))
                if what == "reply":
                    tab.write(f"scris {step}")
            except sync_api.Error:
                assert [m["id"] for m in lines(ion)] != ids or tab.held
        tab.wait(luck.choice((0, 0, 0.2)) if not tab.held else 0.05)
    tab.wait(1.0)
    tab.page.mouse.move(1, 1)
    tab.wait(0.4)
    assert ana.uid
    tab.as_anew()


# --- the row, the strip, the box -----------------------------------------------------------------------


def test_an_answer_a_correction_and_what_happens_when_the_message_goes(tab):
    ion, ana = tab.who["ion"], tab.who["ana"]
    say(ion, "salut")
    one = say(ion, "vii mâine?")["id"]
    tab.go()
    tab.press(tab.row(one).locator('[data-do="answer"]'))
    strip = tab.page.locator(".hub-answering")
    assert strip.is_visible() and "vii mâine?" in strip.inner_text()
    assert tab.page.evaluate("document.activeElement.name") == "body"
    tab.page.keyboard.type("vin")
    act(ion, one, do="delete")
    tab.wait(0.4)
    assert not strip.is_visible() and tab.page.input_value(BOX) == "vin" and tab.page.locator(".hub-error").is_visible()
    tab.press(tab.page.locator(SEND))
    tab.wait(0.6)
    assert lines(ana)[-1]["quote"] is None and tab.shown("vin") == 1
    # one's own, corrected in the same box: what was being written comes back after
    mine = lines(ana)[-1]["id"]
    tab.page.fill(BOX, "altceva început")
    tab.press(tab.row(mine).locator('[data-do="edit"]'))
    assert tab.page.input_value(BOX) == "vin"
    tab.page.fill(BOX, "vin sigur")
    tab.press(tab.page.locator(SEND))
    tab.wait(0.6)
    assert tab.shown("vin sigur") == 1 and tab.page.input_value(BOX) == "altceva început" and not strip.is_visible()
    tab.press(tab.row(mine).locator('[data-do="edit"]'))
    tab.page.keyboard.press("Escape")
    assert tab.page.input_value(BOX) == "altceva început" and lines(ana)[-1]["parts"] == [{"text": "vin sigur"}]
    tab.as_anew()


def test_what_is_refused_stays_in_the_box_with_what_it_answers(tab):
    one = say(tab.who["ion"], "vii?")["id"]
    tab.go()
    tab.press(tab.row(one).locator('[data-do="answer"]'))
    tab.page.evaluate("document.querySelector('.hub-say textarea').maxLength = 5000")
    tab.page.fill(BOX, "x" * 700)
    tab.press(tab.page.locator(SEND))
    tab.wait(0.6)
    assert tab.page.input_value(BOX) == "x" * 700 and tab.page.locator(".hub-error").is_visible() and tab.page.locator(".hub-answering").is_visible()
    tab.page.fill(BOX, "vin")
    tab.press(tab.page.locator(SEND))
    tab.wait(0.6)
    assert lines(tab.who["ana"])[-1]["quote"]["id"] == one
    tab.as_anew()


def test_the_menu_over_the_room_does_what_its_page_does(tab):
    ion, ana = tab.who["ion"], tab.who["ana"]
    say(ion, "salut")
    one, mine = say(ion, "unu")["id"], say(ana, "al meu")["id"]
    act(tab.who["mia"], one, do="sign", sign="bravo", on="1")
    tab.go()
    menu = tab.page.locator(".hub-dialog")
    tab.press(tab.row(one).locator(".hub-more"))
    menu.locator('.hub-sign[value="thanks"]').click()
    tab.wait(0.5)
    assert not menu.is_visible() and tab.page.locator(f"#m-{one} .hub-sign-mine[value=thanks]").count() == 1
    tab.press(tab.page.locator(f"#m-{one} .hub-signers"))
    tab.wait(0.4)
    assert "Mia" in menu.inner_text() and "Ana" in menu.inner_text()
    menu.locator(".hub-close").click()
    tab.press(tab.row(one).locator(".hub-more"))
    menu.locator('[data-do="answer"]').click()
    assert not menu.is_visible() and "unu" in tab.page.inner_text(".hub-answering")
    tab.press(tab.row(mine).locator(".hub-more"))
    menu.locator("summary").last.click()
    menu.locator('button[value="delete"]').click()
    tab.wait(0.5)
    assert not tab.page.locator(f"#m-{mine}").count() and [m["id"] for m in lines(ion)][-1] == one
    tab.as_anew()


def test_a_message_missed_while_away_and_the_one_a_quote_leads_to(tab):
    ion = tab.who["ion"]
    first = say(ion, "întâia")["id"]
    for i in range(30):
        say(ion, f"rândul {i}")
    got = answer(ion, first, "despre prima").json()["id"]
    older(ion, first, 3 * 24 * 60)
    tab.go()  # (at what is new; the second time there is nothing new, and it opens at the end)
    tab.go()
    assert tab.page.evaluate("(() => { const s = document.querySelector('.hub-scroll'); return s.scrollHeight - s.scrollTop - s.clientHeight })()") < 5
    tab.press(tab.page.locator(f"#m-{got} .hub-quote"))
    tab.wait(0.3)
    assert tab.page.evaluate(f"(() => {{ const r = document.getElementById('m-{first}').getBoundingClientRect(); return r.top > 0 && r.bottom < innerHeight }})()")
    # one who reads further up is not moved by what comes, changes or goes below, nor by the row
    top = tab.page.locator(f"#m-{first}").bounding_box()["y"]
    say(ion, "nou")
    act(ion, got, do="edit", body="despre altceva")
    tab.wait(0.4)
    assert abs(tab.page.locator(f"#m-{first}").bounding_box()["y"] - top) < 2 and tab.page.locator(".hub-down").is_visible()


def test_the_row_by_the_keyboard(tab):
    if tab.phone:
        pytest.skip("a phone has none")
    one = say(tab.who["ion"], "unu")["id"]
    tab.go()
    tab.page.focus(BOX)
    for _ in range(12):
        tab.page.keyboard.press("Shift+Tab")
        if tab.page.evaluate("!!document.activeElement.closest('.hub-line')"):
            break
    assert tab.page.locator(f"#m-{one} .hub-acts").count() == 1
    tab.page.focus(f"#m-{one} .hub-who .hub-more")
    tab.page.keyboard.press("Tab")
    assert tab.page.evaluate("document.activeElement.dataset.sign") == "like"
    tab.page.keyboard.press("Enter")
    tab.wait(0.4)
    assert tab.page.locator(f"#m-{one} .hub-sign-mine").count() == 1
    assert tab.page.evaluate("!!document.activeElement.closest('.hub-line')")  # the focus stays where one was
    tab.page.keyboard.press("Escape")
    assert not tab.page.locator(".hub-acts").count()


# --- a phone ---------------------------------------------------------------------------------------------


def test_the_first_tap_on_send_sends_with_the_keyboard_up(tab):
    """Android's way: the keyboard makes the page shorter, and a button takes the focus from the box as the finger leaves it."""
    if not tab.phone:
        pytest.skip("a computer has a keyboard of its own")
    one = say(tab.who["ion"], "salut")["id"]
    tab.go()
    hand, full = tab.context.new_cdp_session(tab.page), tab.page.viewport_size

    def tap(what):
        r = what.bounding_box()
        at = {"x": r["x"] + r["width"] / 2, "y": r["y"] + r["height"] / 2}
        hand.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [at]})
        tab.page.wait_for_timeout(60)
        hand.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        tab.page.wait_for_timeout(150)

    typing = lambda: tab.page.evaluate("document.activeElement.matches('.hub-say textarea')")  # noqa: E731
    tap(tab.page.locator(BOX))
    tab.page.set_viewport_size({**full, "height": 460})
    tab.page.wait_for_timeout(300)
    tab.page.keyboard.type("prima")
    tap(tab.page.locator(SEND))
    tab.wait(0.5)
    assert tab.shown("prima") == 1 and typing()
    # the row, its arrow and the strip: the keyboard stays up under each
    tap(tab.page.locator(f"#m-{one} .hub-body"))
    assert typing()
    tap(tab.page.locator('.hub-acts [data-do="answer"]'))
    assert typing() and tab.page.locator(".hub-answering").is_visible()
    tab.page.keyboard.type("răspund")
    tap(tab.page.locator(SEND))
    tab.wait(0.5)
    assert lines(tab.who["ana"])[-1]["quote"]["id"] == one and typing()
    assert tab.page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    tab.page.set_viewport_size(full)
    tab.as_anew()


def test_nothing_moves_under_the_finger(tab):
    """What comes while something is pressed waits until it is let go."""
    if not tab.phone:
        pytest.skip("for a finger")
    ion = tab.who["ion"]
    one = say(ion, "unu")["id"]
    tab.go()
    hand = tab.context.new_cdp_session(tab.page)
    r = tab.page.locator(f"#m-{one} .hub-body").bounding_box()
    hand.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": r["x"] + 10, "y": r["y"] + r["height"] / 2}]})
    say(ion, "doi")
    tab.page.wait_for_timeout(400)
    assert not tab.shown("doi")
    hand.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    tab.wait(0.4)
    assert tab.shown("doi") == 1 and tab.page.locator(f"#m-{one} .hub-acts").count() == 1


@pytest.mark.parametrize("width", [320, 390, 1366])
def test_nothing_is_wider_than_the_page(tab, width):
    ion = tab.who["ion"]
    one = say(ion, "o-adresă-foarte-lungă-" * 12)["id"]
    for c in (ion, tab.who["mia"]):
        answer(c, one, "Cuvântfărăsfârșit" * 9)
    act(tab.who["mia"], one, do="sign", sign="like", on="1")
    tab.page.set_viewport_size({"width": width, "height": 700})
    tab.go()
    tab.row(lines(ion)[-1]["id"])
    wide = """() => [document.documentElement.scrollWidth - innerWidth, document.querySelector(".hub-scroll").scrollWidth - document.querySelector(".hub-scroll").clientWidth,
      ...[...document.querySelectorAll(".hub-acts, .hub-acts > :not([hidden])")].map((x) => x.getBoundingClientRect()).map((r) => Math.max(-r.left, r.right - innerWidth))]"""
    assert max(tab.page.evaluate(wide)) <= 0
    tab.press(tab.row(one).locator(".hub-more"))
    tab.wait(0.3)
    assert max(tab.page.evaluate(wide)) <= 0
    assert isinstance(tab.app.state.nest.module_state["hub"]["live"], Live) and csrf(ion)
