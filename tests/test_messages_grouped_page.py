"""Conversations of two with ``grouped`` and ``smileys`` in a browser: whatever comes, goes or is written while the page is
open, it shows what the server would (the heads, the days), and Send sends.

Needs a browser, as test_messages_replies_page.py does: without Playwright and its Chromium these are skipped."""

import random
from datetime import timedelta

import pytest
import test_messages_pairs
import test_messages_replies_page as replies_page
from nest_messages import pairs, pairs_web
from nest_messages.models import Message, utcnow
from test_messages_grouped import FAMILY, shape
from test_messages_pairs import make
from test_messages_replies_page import PHONE, Site, chromium, writing  # noqa: F401 - a fixture

SHOWN = """[...document.querySelectorAll('.talk-lines > li')].map(li => li.dataset.id
  ? [Number(li.dataset.id), li.classList.contains('talk-follows'), li.classList.contains('talk-followed')] : li.textContent)"""


@pytest.fixture
def site(tmp_path, monkeypatch):
    app = test_messages_pairs.APP.replace("  - {name: messages", "  - {name: smileys}\n  - {name: messages")
    monkeypatch.setattr(test_messages_pairs, "APP", app)
    config = "pairs: true, replies: true, grouped: true, smileys: true"
    monkeypatch.setattr(replies_page, "make", lambda path, _config, **e: make(path, config, NEST_TIMEZONE="Europe/Bucharest", **e))
    s = Site(tmp_path)
    yield s
    s.stop()


def said(site, a, b, body, ago=0.0, to=0):
    """Written so many minutes ago, and both told only then."""
    m = pairs.write(site.db, a.uid, b.uid, body, to)
    with site.db.session() as s, s.begin():
        s.get(Message, m.id).created_at = utcnow() - timedelta(minutes=ago)
    for one, other in ((a, b), (b, a)):
        pairs_web.tell(site.app.state.nest, one.uid, other.uid)
    return m.id


def shown(page):
    return [tuple(x) if isinstance(x, list) else x for x in page.evaluate(SHOWN)]


@pytest.mark.parametrize("seed", [1, 2])
def test_whatever_comes_and_goes_the_page_shows_what_the_server_would(site, chromium, seed):  # noqa: F811
    ana, ion, chance = site.ana, site.ion, random.Random(seed)
    day, ago, there = 1440, 3 * 1440.0, []
    for _ in range(6):
        ago -= chance.choice((1, 4, 7, day / 2))
        there.append(said(site, *chance.choice(((ana, ion), (ion, ana))), "rând", ago))
    pairs.read(site.db, pairs.between(site.db, ion.uid, ana.uid), ion.uid, there[-1])
    page = site.open(chromium, ion, ana, viewport={"width": 700, "height": 700})
    for _ in range(14):
        if chance.random() < 0.6 or len(there) < 3:
            ago = max(0.0, ago - chance.choice((0.5, 3, 4.5, 8, day / 3)))
            there.append(said(site, *chance.choice(((ana, ion), (ion, ana))), "nou", ago))
            page.wait_for_selector(f"#m-{there[-1]}", state="attached")
        else:
            gone = there.pop(chance.randrange(len(there)))
            page.click(f"#m-{gone} .talk-more > summary")
            page.click(f"#m-{gone} .sure > summary")
            page.click(f"#m-{gone} .talk-drop button")
            page.wait_for_selector(f"#m-{gone}", state="detached")
        pairs.read(site.db, pairs.between(site.db, ion.uid, ana.uid), ion.uid, there[-1])  # (no "new messages" in the server's)
        assert shown(page) == shape(ion.get(f"/mesaje/with/{ana.uid}").text), there
    assert len([x for x in shown(page) if not isinstance(x, str)]) == len(there) and page.wrong == []


def test_the_days_by_the_sites_clock_whatever_the_devices_says(site, chromium):  # noqa: F811
    ana, ion = site.ana, site.ion
    first = said(site, ana, ion, "ieri", 1440)
    page = site.open(chromium, ion, ana)
    page.context.add_init_script("const now = Date.now; Date.now = () => now() - 3 * 864e5 + (window.later || 0);")  # three days behind
    page.reload()
    page.wait_for_timeout(300)
    second = said(site, ana, ion, "azi")
    page.wait_for_selector(f"#m-{second}")
    days = [x for x in shown(page) if isinstance(x, str)]
    assert days[0] == "Yesterday" and days[-1] == "Today", days
    # past midnight with the page open: looked at again, "Today" is "Yesterday", and the day before has its date
    page.evaluate("window.later = 864e5; document.dispatchEvent(new Event('visibilitychange'))")
    days = [x for x in shown(page) if isinstance(x, str)]
    assert days[-1] == "Yesterday" and days[0] == page.locator(f"#m-{first}").get_attribute("data-date") and page.wrong == []


def test_send_is_send_beside_the_emoji_button(site, chromium):  # noqa: F811
    ana, ion = site.ana, site.ion
    first = said(site, ana, ion, "a" + FAMILY * 60)
    said(site, ana, ion, "unu\n\ndoi")
    page = site.open(chromium, ion, ana, **PHONE)
    page.wait_for_selector(".talk-say textarea + .smileys-button")
    # the words above the box as the server gives them: on one line, no emoji cut in two
    page.click(".talk-latest .talk-tools > .talk-answer")
    assert page.locator(".talk-answering-words").text_content() == "unu doi"
    page.click(f"#m-{first} .talk-more > summary")
    page.click(f"#m-{first} .talk-answer-said")
    assert page.locator(".talk-answering-words").text_content() == "a" + FAMILY * 17 + "…"
    assert page.locator(".talk-more[open]").count() == 0 and writing(page)
    page.keyboard.type("Vin :) <3")
    page.click(".smileys-button")
    page.click("#smileys-panel button >> nth=0")
    assert page.input_value(".talk-say textarea") == "Vin 🙂 <3🙂" and writing(page)
    page.keyboard.type(" :)")
    page.click(".talk-say button:not([type=button])")
    page.wait_for_selector(".talk-mine .talk-body")
    page.wait_for_selector(".talk-say button:not([type=button]):enabled")  # it is asked for once more, then Send is there again
    page.wait_for_function("document.activeElement.matches('.talk-say textarea')")
    assert page.input_value(".talk-say textarea") == "" and writing(page)
    m = pairs.messages(site.db, pairs.between(site.db, ion.uid, ana.uid))[0][-1]
    assert (m.body, m.reply_to) == ("Vin 🙂 <3🙂 🙂", first) and page.wrong == []
    page.goto(f"{site.at}/mesaje/new?to=Ana")
    page.fill("#body", "de la început :)")
    page.click("form.stack button[type=submit]")
    page.wait_for_url("**/with/**")
    assert page.locator(".talk-mine .talk-body").last.inner_text() == "de la început 🙂"


def test_nothing_is_wider_than_the_page_and_the_bubbles_join(site, chromium):  # noqa: F811
    ana, ion = site.ana, site.ion
    long = "Vezi https://exemplu.ro/" + "o-adresa-foarte-lunga-" * 6 + "cuvântfărăsfârșit" * 6
    first = said(site, ana, ion, long, 9)
    for a, b in ((ana, ion), (ion, ana)):
        for body, to in (("ok", first), (long, 0), ("ok", 0), (long, first)):
            said(site, a, b, body, 1, to)
    for width, more in ((320, PHONE), (390, PHONE), (1366, {})):
        page = site.open(chromium, ion, ana, **{**more, "viewport": {"width": width, "height": 800}})
        assert page.evaluate("document.documentElement.scrollWidth") <= width, width
        lines = page.locator(".talk-line")
        boxes = [lines.nth(n).bounding_box() for n in range(lines.count())]
        theirs, mine = boxes[:5], boxes[5:]
        assert len({round(b["x"]) for b in theirs}) == 1 and len({round(b["x"] + b["width"]) for b in mine}) == 1, width
        assert mine[2]["x"] > theirs[0]["x"] + 60 and boxes[2]["y"] - boxes[1]["y"] - boxes[1]["height"] < 5
        for n in range(len(boxes)):
            for what in (".talk-more > summary", *([".talk-tools > .talk-answer"] if n == 4 else [])):
                box = lines.nth(n).locator(what).bounding_box()
                assert box["height"] >= 45.5 and box["width"] >= 45.5 and box["x"] >= 0 and box["x"] + box["width"] <= width, (width, n, what, box)
            lines.nth(n).locator(".talk-more > summary").click()
            box = lines.nth(n).locator(".talk-more[open] > div").bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= width + 1 and box["y"] >= page.locator(".talk-head").bounding_box()["y"], (width, n, box)
            page.click(".talk-with h1")  # elsewhere: it closes
        page.context.close()
