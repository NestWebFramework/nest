"""Answering in a conversation of two as one does it, in a browser: on a phone with its keyboard up nothing takes the focus
from the writing box or moves under the finger, and what comes, goes or fails meanwhile leaves the page right.

Needs a browser, which the module itself does not: without Playwright and its Chromium these are skipped.

    uv run --with playwright pytest tests/test_messages_replies_page.py"""

import os
import socket
import threading
import time
from pathlib import Path

import pytest
from nest_messages import pairs, pairs_web
from test_messages_pairs import make, person

sync_api = pytest.importorskip("playwright.sync_api")

PHONE = {"viewport": {"width": 390, "height": 760}, "has_touch": True, "is_mobile": True, "device_scale_factor": 2}
GONE = "This message is not here any more"
# as a site's own look may do: a menu comes back at the bottom as soon as nobody writes, and the page moves
MOVES = """
document.documentElement.style.setProperty("--bottom", "0px");
const bar = document.createElement("div"); bar.id = "bar"; bar.style.cssText = "position:fixed;inset:auto 0 0;height:90px;z-index:9;background:#ccc";
const look = () => { const w = document.activeElement?.matches("textarea"); bar.hidden = w; document.documentElement.style.setProperty("--bottom", w ? "0px" : "90px"); };
document.body.append(bar); addEventListener("focusin", look); addEventListener("focusout", () => setTimeout(look, 0)); look();
"""


@pytest.fixture(scope="module")
def chromium():
    known = os.environ.get("CHROMIUM") or next(
        iter(sorted(map(str, Path.home().glob(".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))), None
    )
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(executable_path=known)
        except sync_api.Error as e:
            pytest.skip(f"no Chromium here: {e}")
        yield browser
        browser.close()


class Site:
    def __init__(self, tmp_path):
        import uvicorn

        self.app = make(tmp_path, "pairs: true, replies: true", NEST_ENV="development")
        self.ana, self.ion = person(self.app, "Ana"), person(self.app, "Ion")
        self.db = self.ana.db
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.at = f"http://127.0.0.1:{s.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=int(self.at.rsplit(":", 1)[1]), log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            time.sleep(0.05)

    def stop(self):
        self.server.should_exit = self.server.force_exit = True
        self.thread.join(10)

    def says(self, a, b, body, to=0):
        """Written, and both told, as the page does it."""
        m = pairs.write(self.db, a.uid, b.uid, body, to)
        for one, other in ((a, b), (b, a)):
            pairs_web.tell(self.app.state.nest, one.uid, other.uid)
        return m.id

    def open(self, browser, c, other, more="", **kw):
        ctx = browser.new_context(**kw)
        ctx.add_cookies([{"name": k, "value": v, "url": self.at} for k, v in c.cookies.items()])
        page = ctx.new_page()
        page.wrong = []
        page.on("pageerror", lambda e: page.wrong.append(str(e)))
        page.goto(f"{self.at}/mesaje/with/{other.uid}{more}")
        for _ in range(100):  # until the live connection is there and has asked for what came meanwhile
            if page.evaluate("performance.getEntriesByType('resource').some(e => e.name.includes('/lines'))"):
                break
            page.wait_for_timeout(50)
        return page


@pytest.fixture
def site(tmp_path):
    s = Site(tmp_path)
    yield s
    s.stop()


def tap(page, what, hold=80, meanwhile=None):
    """A finger on it: down, a moment, up."""
    page.locator(what).last.scroll_into_view_if_needed()
    page.wait_for_timeout(100)
    box = page.locator(what).last.bounding_box()
    at = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
    assert box["y"] >= 0 and box["y"] + box["height"] <= page.viewport_size["height"] + 1, (what, box)
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [at]})
    if meanwhile:
        meanwhile()
    page.wait_for_timeout(hold)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_timeout(150)


def writing(page):
    return page.evaluate("document.activeElement.matches('.talk-say textarea')")


def test_with_a_phones_keyboard_up_every_first_tap_does_its_work(site, chromium):
    ana, ion = site.ana, site.ion
    ids = [site.says(*((ana, ion) if n % 3 else (ion, ana)), f"rând {n}") for n in range(30)]
    page = site.open(chromium, ion, ana, **PHONE)
    page.evaluate(MOVES)
    page.evaluate("window.left = 0; document.querySelector('.talk-say textarea').addEventListener('blur', () => { left++; })")
    # at rest the last message of the other's says in words that it may be answered
    shown = page.locator(".talk-latest .talk-answer span")
    assert shown.count() == 1 and shown.bounding_box()["width"] > 40 and page.locator(".talk-latest").get_attribute("data-id") == str(ids[29])
    page.locator(".talk-say textarea").tap()
    page.set_viewport_size({"width": 390, "height": 430})  # as Android's keyboard does
    page.wait_for_timeout(200)
    page.keyboard.type("Da")
    tap(page, ".talk-latest .talk-answer")
    assert page.locator(".talk-answering-words").text_content() == "rând 29" and page.locator(".talk-answering").is_visible() and writing(page)
    tap(page, ".talk-answering-off")
    assert not page.locator(".talk-answering").is_visible() and writing(page)
    # a message comes with the finger down: the page waits for it to be lifted
    tap(page, ".talk-latest .talk-answer", 700, lambda: site.says(ana, ion, "venit între timp"))
    assert page.locator(".talk-answering-words").text_content() == "rând 29"
    page.wait_for_selector("text=venit între timp")
    assert page.locator(".talk-latest .talk-body").inner_text() == "venit între timp" and page.locator(".talk-latest").count() == 1
    tap(page, ".talk-latest .talk-more > summary")
    assert page.locator(".talk-more[open]").count() == 1 and writing(page)
    tap(page, ".talk-more[open] .sure > summary")
    assert page.locator(".talk-more[open] .talk-drop").is_visible() and writing(page)
    tap(page, ".talk-answering-words")  # elsewhere: it closes
    assert page.locator(".talk-more[open]").count() == 0
    tap(page, ".talk-say button")
    page.wait_for_selector(".talk-mine .talk-quote:has-text('rând 29')")
    assert page.input_value(".talk-say textarea") == "" and not page.locator(".talk-answering").is_visible() and writing(page)
    assert page.evaluate("left") == 0 and page.wrong == []
    t = pairs.between(site.db, ion.uid, ana.uid)
    m = pairs.messages(site.db, t)[0][-1]
    assert (m.body, m.reply_to) == ("Da", ids[29])
    # and the next goes without it
    page.keyboard.type("Alta")
    tap(page, ".talk-say button")
    page.wait_for_selector(".talk-mine .talk-body:has-text('Alta')")
    assert pairs.messages(site.db, t)[0][-1].reply_to is None


def test_nothing_is_wider_than_the_page_nor_too_small_to_tap(site, chromium):
    ana, ion = site.ana, site.ion
    long = "Vezi https://exemplu.ro/" + "o-adresa-foarte-lunga-" * 8 + "cuvântfărăsfârșit" * 8
    first = site.says(ana, ion, long)
    site.says(ion, ana, "ok", first)
    site.says(ana, ion, long, first)
    for width, height in ((320, 640), (390, 844), (740, 360), (1366, 800)):
        page = site.open(chromium, ion, ana, f"?answer={first}", viewport={"width": width, "height": height})
        assert page.evaluate("document.documentElement.scrollWidth") <= width, width
        for n in range(3):
            for what in (".talk-answer", ".talk-more > summary"):
                box = page.locator(what).nth(n).bounding_box()
                assert box["height"] >= 45.5 and box["width"] >= 45.5 and box["x"] >= 0 and box["x"] + box["width"] <= width, (width, what, box)
            page.locator(".talk-more > summary").nth(n).click()
            box = page.locator(".talk-more[open] > div").bounding_box()
            head = page.locator(".talk-head").bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= width + 1 and box["y"] >= head["y"], (width, n, box)
        strip, send = page.locator(".talk-answering").bounding_box(), page.locator(".talk-say").bounding_box()
        assert strip["width"] <= width and send["y"] + send["height"] <= height + 1
        page.context.close()


def test_what_is_deleted_and_what_quotes_it(site, chromium):
    ana, ion = site.ana, site.ion
    first = site.says(ana, ion, "prima")
    second = site.says(ion, ana, "a doua", first)
    page, other = site.open(chromium, ion, ana), site.open(chromium, ion, ana)
    page.fill(".talk-say textarea", "scris pe jumătate")
    page.click(f"#m-{first} .talk-answer")
    page.click(f"#m-{first} .talk-more > summary")
    page.click(f"#m-{first} .sure > summary")
    page.route("**/delete/*", lambda r: r.abort())
    page.click(f"#m-{first} .talk-drop button")
    page.wait_for_selector(".talk-undone")  # cut: said, and it may be pressed again
    page.unroute("**/delete/*")
    page.click(f"#m-{first} .talk-drop button")
    for p in (page, other):  # one's other pages too, without a word lost
        p.wait_for_selector(f"#m-{first}", state="detached")
        assert p.locator(f"#m-{second} .talk-quote").inner_text() == GONE and p.locator(f"#m-{second} a.talk-quote").count() == 0
    assert page.input_value(".talk-say textarea") == "scris pe jumătate" and not page.locator(".talk-answering").is_visible()
    # answered on one page what was deleted on another that has not heard of it yet: said, the words stay, and the next press sends them
    third = site.says(ana, ion, "a treia")
    page.wait_for_selector(f"#m-{third}")
    page.click(f"#m-{third} .talk-answer")
    pairs.drop(site.db, pairs.between(site.db, ion.uid, ana.uid), ion.uid, third)
    page.click(".talk-say button")
    page.wait_for_selector(".talk-error:has-text('not here any more')")
    assert page.input_value(".talk-say textarea") == "scris pe jumătate" and not page.locator(".talk-answering").is_visible()
    page.click(".talk-say button")
    page.wait_for_selector(".talk-mine .talk-body:has-text('scris pe jumătate')")
    assert page.wrong == other.wrong == []


def test_a_quoted_line_leads_to_its_message(site, chromium):
    ana, ion = site.ana, site.ion
    first = site.says(ana, ion, "cea veche")
    for n in range(pairs.PAGE + pairs.NEAR + 5):
        site.says(ana, ion, f"rând {n}")
    near = site.says(ana, ion, "cea nouă")
    page = site.open(chromium, ion, ana)
    site.says(ion, ana, "la cea nouă", near)
    site.says(ion, ana, "la cea veche", first)
    page.click(".talk-quote:has-text('cea nouă')")
    assert page.url.endswith(f"/with/{ana.uid}#m-{near}")
    page.click(".talk-quote:has-text('cea veche')")
    page.wait_for_url(f"**/with/{ana.uid}?around={first}#m-{first}")
    assert page.locator(f"#m-{first}").is_visible()
    # from a page of older messages one answers on the latest, with its words above the box
    page.click(f"#m-{first} .talk-answer")
    page.wait_for_url(f"**/with/{ana.uid}?answer={first}#talk-say")
    assert page.locator(".talk-answering-words").text_content().strip() == "cea veche"
    page.keyboard.press("Escape") if writing(page) else page.click(".talk-answering-off")
    assert not page.locator(".talk-answering").is_visible() and "answer" not in page.url
