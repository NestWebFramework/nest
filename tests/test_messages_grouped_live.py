"""Conversations of two with ``grouped`` and ``smileys`` in a browser, when things come in a bad order: a slow answer, two open
pages, a finger on Send, somebody at the keyboard, words that would be more than words.

Needs a browser, as test_messages_replies_page.py does: without Playwright and its Chromium these are skipped."""

from nest_messages import pairs, pairs_web
from test_messages_grouped_page import said, shown, site  # noqa: F401 - a fixture
from test_messages_replies_page import GONE, MOVES, PHONE, chromium, tap, writing  # noqa: F401 - a fixture


def dropped(site, a, b, number):  # noqa: F811
    """Deleted on another page of theirs."""
    pairs.drop(site.db, pairs.between(site.db, a.uid, b.uid), a.uid, number)
    pairs_web.tell(site.app.state.nest, a.uid, b.uid, gone=number)


def test_what_was_deleted_while_an_answer_was_on_its_way_does_not_come_with_it(site, chromium):  # noqa: F811
    ana, ion = site.ana, site.ion
    said(site, ana, ion, "prima")
    page = site.open(chromium, ion, ana)
    held = []

    def slow(route):  # the server has answered, the network keeps it
        held.append((route, route.fetch()))

    page.route("**/lines?*", slow)
    gone = said(site, ana, ion, "ștearsă pe telefon")
    answer = said(site, ana, ion, "la cea ștearsă", to=gone)
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    dropped(site, ion, ana, gone)
    page.wait_for_timeout(500)
    for route, response in held:
        route.fulfill(response=response)
    page.unroute("**/lines?*")
    page.wait_for_selector(f"#m-{answer}")
    page.wait_for_timeout(300)
    assert page.locator(f"#m-{gone}").count() == 0
    assert page.locator(f"#m-{answer} .talk-quote").inner_text() == GONE
    # deleted by both, its number may be another's: that one is shown
    for a, b in ((ana, ion), (ion, ana)):
        dropped(site, a, b, answer)
    page.wait_for_selector(f"#m-{answer}", state="detached")
    again = said(site, ana, ion, "cu același număr")
    page.wait_for_selector(f"#m-{again} .talk-body:has-text('cu același număr')")
    page.wait_for_timeout(200)
    assert again == answer and page.locator(f"#m-{again}").count() == 1 and page.wrong == []


def test_the_keyboard_goes_on_from_the_next_message_past_a_days_line(site, chromium):  # noqa: F811
    ana, ion = site.ana, site.ion
    first, second = said(site, ana, ion, "ieri", 1440), said(site, ana, ion, "azi")
    page = site.open(chromium, ion, ana)
    for what in (".talk-more > summary", ".sure > summary", ".talk-drop button"):
        page.focus(f"#m-{first} {what}")
        page.keyboard.press("Enter")
    page.wait_for_selector(f"#m-{first}", state="detached")
    assert page.evaluate("document.activeElement.closest('[data-id]')?.id") == f"m-{second}"
    assert shown(page)[0] == "Today" and page.wrong == []


def test_new_messages_is_not_said_over_none(site, chromium):  # noqa: F811
    ana, ion = site.ana, site.ion
    first = said(site, ana, ion, "citit")
    pairs.read(site.db, pairs.between(site.db, ion.uid, ana.uid), ion.uid, first)
    second = said(site, ana, ion, "nou")
    page = site.open(chromium, ion, ana)
    assert shown(page) == ["Today", (first, False, False), "new messages", (second, False, False)]
    dropped(site, ion, ana, second)
    page.wait_for_selector(f"#m-{second}", state="detached")
    assert shown(page) == ["Today", (first, False, False)] and page.wrong == []


def test_a_first_tap_on_send_whatever_goes_meanwhile(site, chromium):  # noqa: F811
    ana, ion = site.ana, site.ion
    ids = [said(site, *((ana, ion) if n % 5 < 3 else (ion, ana)), f"rând {n}\n\n" * (1 if n < 29 else 4), 40 - n) for n in range(30)]
    page = site.open(chromium, ion, ana, **PHONE)
    page.evaluate(MOVES)
    page.evaluate("window.left = 0; document.querySelector('.talk-say textarea').addEventListener('blur', () => { left++; })")
    page.locator(".talk-say textarea").tap()
    page.set_viewport_size({"width": 390, "height": 640})
    page.wait_for_timeout(200)
    page.keyboard.type("Da")
    tap(page, ".smileys-button")
    tap(page, "#smileys-panel .smileys-row:first-child button:first-child")
    assert page.input_value(".talk-say textarea") == "Da🙂" and writing(page)
    tap(page, ".smileys-button")
    # the finger on a message's menu, and one under it goes on another page: the page waits for the finger
    page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    tap(page, f"#m-{ids[-2]} .talk-more > summary", 700, lambda: dropped(site, ion, ana, ids[-1]))
    assert page.locator(f"#m-{ids[-2]} .talk-more[open]").count() == 1
    page.wait_for_selector(f"#m-{ids[-1]}", state="detached")
    tap(page, ".talk-more[open] > summary")
    tap(page, ".smileys-button")  # (the panel open, as one sends)
    tap(page, ".talk-say button:not([type=button])", 300, lambda: said(site, ana, ion, "venit între timp"))
    page.wait_for_selector(".talk-mine .talk-body:has-text('Da🙂')")
    assert page.input_value(".talk-say textarea") == "" and page.evaluate("left") == 0 and page.wrong == []


def test_words_and_names_stay_words(site, chromium):  # noqa: F811
    ana, ion = site.ana, site.ion
    bad = "<img src=x onerror=window.bad=1> :) \"'><script>bad=1</script> <3 https://exemplu.ro/\"onmouseover=\"bad=1 :)"
    first = said(site, ana, ion, bad)
    page = site.open(chromium, ion, ana)
    second = said(site, ana, ion, bad, to=first)
    page.wait_for_selector(f"#m-{second}")
    page.click(".talk-latest .talk-tools > .talk-answer")
    for words in (page.locator(".talk-answering-words"), page.locator(f"#m-{second} .talk-quote span")):
        assert words.text_content().startswith("<img src=x onerror=window.bad=1> 🙂 \"'><script>bad=1</script> ❤\ufe0f https")
    assert page.evaluate("window.bad") is None and page.locator(".talk-lines :is(img, script)").count() == 0 and page.wrong == []
