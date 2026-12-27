"""A room with all it may have (tests/test_hub_inside.py), in a real browser: typed faces, names after an @, a member's card, a beginning put in
the box, what was written and not sent; the row of what may be done where there is little room. As tests/test_hub_browser.py, whose page it uses."""

import pytest
from fastapi import Request
from fastapi.responses import HTMLResponse
from nest_chat import service as chat
from test_hub import client, say
from test_hub_answers import act, answer, line, lines
from test_hub_browser import BOX, ROOM, SEND, browser, running, tab  # noqa: F401
from test_hub_inside import ALL

from nest import create_app

EVERY = ALL.replace("replies: true", "replies: true, per_minute: 5000, signs_per_minute: 5000, history: 20")
CARD = '<section aria-label="Ion"><h2>Ion</h2><p>Aici din decembrie</p><p><a href="/oameni/1/">Vezi pagina</a></p></section>'


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    root = tmp_path_factory.mktemp("hub") / "club"
    (root / "templates" / "hub").mkdir(parents=True)
    (root / "templates" / "hub" / "_beginning.html").write_text('<p>Un început: <a href="?say=Bun%C4%83%20tuturor">Bună tuturor</a> <a href="?say=Am%20o%20%C3%AEntrebare">Am o întrebare</a></p>', encoding="utf-8")
    (root / "module.yml").write_text(EVERY, encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(root.parent / "ws")})

    @app.get("/oameni/{who}/")
    def person(request: Request, who: int):
        if request.headers.get("x-nest-embed") != "card":
            return HTMLResponse("<h1>pagina</h1>")
        return HTMLResponse(CARD if who != gone else "", 200 if who != gone else 404)

    app.router.routes.insert(0, app.router.routes.pop())
    who = {n: client(app, f"{n}@example.ro", name=n.capitalize()) for n in ("ana", "ion", "mia")}
    gone = who["mia"].uid
    app.state.nest._lookups["people.page"] = [("club", lambda uid: f"/oameni/{uid}/")]
    with running(app) as at:
        yield at, who, app


def value(tab):  # noqa: F811
    return tab.page.input_value(BOX)


# --- what is shown is what the site gives ----------------------------------------------------


def test_faces_names_and_first_words_come_live_as_the_page_has_them(tab):  # noqa: F811
    ana, ion = tab.who["ana"], tab.who["ion"]
    tab.go()
    m = say(ion, "Bună :) @Ana, vezi https://x.ro/@Ion și @Mia")
    say(ion, ":D")
    tab.write("Salut :P @Ion")
    tab.wait(0.5)
    mine = lines(ana)[-1]
    act(ana, mine["id"], do="edit", body="Salut :P @Mia")
    answer(ion, mine["id"], "👍")
    tab.wait(0.5)
    assert tab.page.locator(f"#m-{m['id']} .hub-named-me").inner_text() == "@Ana"
    assert tab.page.locator(f"#m-{m['id']} .hub-first").is_visible()
    assert tab.page.locator(".hub-body.smileys-only").count() == 2
    assert "🙂" in tab.page.inner_text(f"#m-{m['id']} .hub-body")
    tab.as_anew()
    # a correction begins from what was typed
    tab.press(tab.row(mine["id"]).locator('[data-do="edit"]'))
    assert value(tab) == "Salut :P @Mia"


def test_ones_own_is_shown_with_its_emoji_while_it_is_on_its_way(tab):  # noqa: F811
    tab.go()
    tab.late = lambda r: 0.8 if r.method == "POST" and r.url.endswith(ROOM) else 0
    tab.write(":)")
    faint = tab.page.locator(".hub-sending .hub-body")
    assert faint.inner_text() == "🙂" and "smileys-only" in faint.get_attribute("class")
    tab.wait(1)
    assert tab.shown("🙂") == 1


# --- the box ------------------------------------------------------------------------------------


@pytest.mark.parametrize("leave", ['[data-do="answer"]', ".hub-close"])
def test_after_a_message_s_menu_the_keyboard_writes_in_the_box(tab, leave):  # noqa: F811
    one = say(tab.who["ion"], "vii?")["id"]
    tab.go()
    tab.page.click(BOX)
    tab.page.keyboard.type("ab")
    tab.press(tab.page.locator(f"#m-{one} .hub-who .hub-more"))
    tab.page.wait_for_selector(".hub-dialog[open]")
    tab.page.wait_for_timeout(300)
    tab.press(tab.page.locator(f".hub-dialog {leave}"))
    tab.page.wait_for_timeout(300)
    tab.page.keyboard.type("cd")
    assert value(tab) == "abcd"
    if leave == ".hub-close":
        return
    assert tab.page.locator(".hub-answering").is_visible()
    assert tab.page.get_attribute(BOX, "aria-describedby") == "hub-answering"
    tab.press(tab.page.locator(".hub-answering-off"))
    tab.page.keyboard.type("e")
    assert value(tab) == "abcde" and tab.page.get_attribute(BOX, "aria-describedby") is None


def test_what_is_typed_on_while_a_correction_goes_stays(tab):  # noqa: F811
    ana = tab.who["ana"]
    one = say(ana, "unu")["id"]
    tab.go()
    tab.press(tab.row(one).locator('[data-do="edit"]'))
    tab.late = lambda r: 0.8 if r.method == "POST" and "/m/" in r.url else 0
    tab.page.keyboard.type(" doi")
    tab.page.click(SEND)
    tab.page.wait_for_timeout(100)
    assert tab.page.locator(f"#m-{one}.hub-mending").count() == 1
    tab.page.keyboard.type(" trei")
    tab.wait(1)
    assert value(tab) == "unu doi trei" and line(ana, one)["typed" if "typed" in line(ana, one) else "parts"] in ("unu doi", [{"text": "unu doi"}])
    tab.late = lambda _r: 0
    tab.page.click(SEND)
    tab.wait(0.5)
    assert value(tab) == "" and tab.shown("unu doi trei") == 1 and not tab.page.locator(".hub-mending").count()


def test_what_was_not_sent_is_there_when_the_page_is_again(tab):  # noqa: F811
    one = say(tab.who["ion"], "vii?")["id"]
    tab.go()
    tab.press(tab.row(one).locator('[data-do="answer"]'))
    tab.page.keyboard.type("Vin, dar")
    tab.page.goto(tab.at + "/discutii/help")
    assert value(tab) == ""
    tab.go()
    assert value(tab) == "Vin, dar" and tab.page.locator(".hub-answering").is_visible()
    tab.page.click(SEND)
    tab.wait(0.5)
    assert lines(tab.who["ana"])[-1]["quote"]["id"] == one
    tab.go()
    assert value(tab) == ""


def test_signed_out_meanwhile_the_words_wait_for_who_wrote_them(tab):  # noqa: F811
    tab.go()
    had = tab.context.cookies()
    tab.context.clear_cookies()
    tab.page.click(BOX)
    tab.page.keyboard.type("nu te pierde")
    with tab.page.expect_navigation():
        tab.page.click(SEND)
    tab.page.wait_for_timeout(300)
    assert not tab.page.locator(BOX).count() and not lines(tab.who["ana"])
    tab.context.clear_cookies()
    tab.context.add_cookies(had)
    tab.go()
    assert value(tab) == "nu te pierde"


def test_a_name_is_offered_after_an_at(tab):  # noqa: F811
    say(tab.who["ion"], "aici"), say(tab.who["mia"], "și eu")
    tab.go()
    tab.page.click(BOX)
    offered = tab.page.locator(".hub-names li")
    tab.page.keyboard.type("scrie-mi la a@i")
    assert not offered.count()
    tab.page.keyboard.type("on.ro, @")
    assert offered.all_inner_texts() == ["Mia", "Ion"] and "Ana" not in offered.all_inner_texts()
    box, over = tab.page.locator(".hub-say").bounding_box(), tab.page.locator(".hub-names").bounding_box()
    assert over["y"] >= 0 and over["y"] + over["height"] <= box["y"] + 12
    tab.page.keyboard.press("ArrowDown")
    chosen = tab.page.locator(f"#{tab.page.get_attribute(BOX, 'aria-activedescendant')}")
    assert chosen.inner_text() == "Ion" and chosen.get_attribute("aria-selected") == "true"
    tab.page.keyboard.press("Escape")
    assert not offered.count() and value(tab).endswith("@")
    tab.page.keyboard.type("IO")
    tab.press(offered.first)
    assert value(tab) == "scrie-mi la a@ion.ro, @Ion " and not offered.count()
    tab.page.keyboard.type("și @mi")
    tab.page.keyboard.press("Enter")
    assert value(tab).endswith("@Ion și @Mia ") and len(lines(tab.who["ana"])) == 2, "chosen, not sent"
    tab.page.keyboard.type("@mia")
    assert not offered.count(), "typed whole"
    tab.page.click(SEND)
    tab.wait(0.5)
    assert tab.page.locator(".hub-named").all_inner_texts() == ["@Ion", "@Mia", "@mia"] and not tab.wrong


def test_the_names_go_with_the_words_they_were_offered_for(tab):  # noqa: F811
    one = say(tab.who["ion"], "aici")["id"]
    tab.go()
    offered = tab.page.locator(".hub-names li")
    tab.write("cine e @i")  # sent with the first press, names or not
    assert not offered.count() and value(tab) == ""
    tab.wait(0.5)
    tab.page.keyboard.press("Tab" if tab.phone else "Enter")
    assert value(tab) == "" and lines(tab.who["ana"])[-1]["parts"][0]["text"] == "cine e @i", "no name comes in the empty box"
    mine = lines(tab.who["ana"])[-1]["id"]
    for _ in range(3):
        say(tab.who["ion"], "așa")  # (the names are over the last ones)
    tab.wait(0.3)
    # the box gets other words: a correction, and what it held before it
    tab.page.click(BOX)
    tab.page.keyboard.type("@i")
    assert offered.count() == 1
    tab.press(tab.row(mine).locator('[data-do="edit"]'))
    assert not offered.count() and value(tab) == "cine e @i"
    tab.page.keyboard.type("o")
    assert offered.count() == 1
    tab.press(tab.page.locator(".hub-answering-off"))
    assert not offered.count() and value(tab) == "@i"
    tab.page.keyboard.type("o")
    tab.press(tab.row(one).locator('[data-do="answer"]'))
    assert value(tab) == "@io" and tab.page.locator(".hub-answering").is_visible()
    tab.press(offered.first) if offered.count() else tab.page.keyboard.type("n ")
    tab.page.click(SEND)
    tab.wait(0.5)
    last = lines(tab.who["ana"])[-1]
    assert last["quote"]["id"] == one and [p["text"] for p in last["parts"] if p.get("named")] and not tab.wrong


def test_a_name_is_chosen_while_a_phone_s_keyboard_composes(tab):  # noqa: F811
    if tab.page.context.browser.browser_type.name != "chromium":
        pytest.skip("the composition is Chromium's to make")
    say(tab.who["ion"], "aici")
    tab.go()
    tab.page.click(BOX)
    keys = tab.context.new_cdp_session(tab.page)
    tab.page.keyboard.type("Salut ")
    for text in ("@", "@i", "@io"):  # as Android's keyboards write: every word is one composition
        keys.send("Input.imeSetComposition", {"text": text, "selectionStart": len(text), "selectionEnd": len(text)})
    assert value(tab) == "Salut @io"
    tab.press(tab.page.locator(".hub-names li").first)
    assert value(tab) == "Salut @Ion " and not tab.page.locator(".hub-names li").count()
    keys.send("Input.imeSetComposition", {"text": "vii", "selectionStart": 3, "selectionEnd": 3})
    tab.page.click(SEND)  # the word is not ended yet
    tab.wait(0.5)
    assert "".join(p["text"] for p in lines(tab.who["ana"])[-1]["parts"]) == "Salut @Ion vii" and value(tab) == "" and not tab.wrong


def test_the_words_of_an_address_do_not_take_the_place_of_what_was_not_sent(tab):  # noqa: F811
    tab.go()
    tab.page.click(BOX)
    tab.page.keyboard.type("o ciornă lungă")
    tab.page.goto(tab.at + "/discutii/help")
    tab.page.goto(tab.at + ROOM + "?say=Bun%C4%83%20tuturor")
    assert value(tab) == "o ciornă lungă Bună tuturor" and tab.page.url.endswith(ROOM)
    tab.page.reload()
    assert value(tab) == "o ciornă lungă Bună tuturor", "once"
    tab.page.click(SEND)
    tab.wait(0.5)
    tab.page.reload()
    assert value(tab) == "" and tab.shown("o ciornă lungă Bună tuturor") == 1
    tab.page.goto(tab.at + ROOM + "?say=Bun%C4%83")
    assert value(tab) == "Bună"


def test_a_beginning_is_put_in_the_box_and_goes_when_one_sends(tab):  # noqa: F811
    tab.go()
    begins = tab.page.locator(".hub-beginning a")
    tab.press(begins.nth(0))
    assert value(tab) == "Bună tuturor" and tab.page.url.endswith(ROOM)
    tab.press(begins.nth(1))
    assert value(tab) == "Am o întrebare", "the other in its place"
    tab.page.keyboard.type(" mică")
    tab.press(begins.nth(0))
    assert value(tab) == "Am o întrebare mică Bună tuturor", "what one typed is not lost"
    assert not lines(tab.who["ana"])
    tab.page.click(SEND)
    tab.wait(0.5)
    assert len(lines(tab.who["ana"])) == 1 and not tab.page.locator(".hub-beginning").count()


# --- a member's card ----------------------------------------------------------------------------


def test_a_name_opens_the_member_s_card_over_the_room(tab):  # noqa: F811
    one, two = say(tab.who["ion"], "aici")["id"], say(tab.who["mia"], "și eu")["id"]
    tab.go()
    tab.press(tab.page.locator(f"#m-{one} a.hub-name"))
    tab.page.wait_for_selector(".hub-dialog[open]")
    assert "Aici din decembrie" in tab.page.inner_text(".hub-dialog") and tab.page.url.endswith(ROOM)
    r = tab.page.locator(".hub-dialog").bounding_box()
    size = tab.page.viewport_size
    assert r["x"] >= 0 and r["x"] + r["width"] <= size["width"] and (not tab.phone or abs(r["y"] + r["height"] - size["height"]) < 2)
    tab.press(tab.page.locator(".hub-dialog .hub-close"))
    assert not tab.page.locator(".hub-dialog[open]").count()
    # one whose card is not to be had: their page says why
    tab.press(tab.page.locator(f"#m-{two} a.hub-name"))
    tab.page.wait_for_url("**/oameni/*/")


# --- the row of what may be done ----------------------------------------------------------------


def test_the_row_stays_in_what_is_seen(tab):  # noqa: F811
    ion = tab.who["ion"]
    short, tall = say(ion, "scurt")["id"], say(ion, "\n".join("rând" for _ in range(60)))["id"]
    tab.go()
    inside = """() => { const a = document.querySelector(".hub-acts").getBoundingClientRect(), s = document.querySelector(".hub-scroll").getBoundingClientRect();
      return a.top >= s.top - 1 && a.bottom <= s.bottom + 1; }"""
    scroll = tab.page.locator(".hub-scroll")
    scroll.evaluate("(x) => { x.scrollTop = 0; }")
    tab.page.wait_for_timeout(100)
    tab.row(short)
    assert tab.page.evaluate(inside)
    scroll.evaluate("(x) => { x.scrollTop = 500; }")
    tab.page.wait_for_timeout(100)
    if tab.phone:
        r = scroll.bounding_box()
        tab.page.touchscreen.tap(90, r["y"] + 40)
    else:
        r = scroll.bounding_box()
        tab.page.mouse.move(r["x"] + 90, r["y"] + 40)
    assert tab.page.locator(f"#m-{tall} .hub-acts").count() == 1 and tab.page.evaluate(inside)


def test_the_row_is_one_stop_with_arrows_within(tab):  # noqa: F811
    if tab.phone:
        pytest.skip("a phone has none")
    one = say(tab.who["ion"], "unu")["id"]
    tab.go()
    tab.page.focus(f"#m-{one} .hub-who .hub-more")
    tab.page.keyboard.press("Tab")
    on = lambda: tab.page.evaluate("document.activeElement.dataset.sign || document.activeElement.dataset.do || document.activeElement.className")  # noqa: E731
    assert on() == "like"
    seen = []
    for key in ("ArrowRight", "End", "ArrowRight", "ArrowLeft", "Home"):
        tab.page.keyboard.press(key)
        seen.append(on())
    assert seen == ["thanks", "hub-act hub-more", "like", "hub-act hub-more", "like"]
    tab.page.keyboard.press("Tab")
    assert not tab.page.evaluate("!!document.activeElement.closest('.hub-acts')"), "one stop for the Tab"


@pytest.mark.parametrize("times", [100, 200])
def test_the_row_with_the_text_twice_as_large(tab, times):  # noqa: F811
    one = say(tab.who["ion"], "unu")["id"]
    say(tab.who["ion"], "doi")
    tab.page.set_viewport_size({"width": 320, "height": 640})
    tab.go()
    tab.page.evaluate(f"() => {{ document.documentElement.style.fontSize = '{times}%'; }}")
    tab.page.wait_for_timeout(100)
    if tab.phone:
        tab.row(one)
    else:  # (where there is no room beside it the row may stand under the pointer)
        r = tab.page.locator(f"#m-{one} .hub-body").bounding_box()
        tab.page.mouse.move(r["x"] + 4, r["y"] + 6)
    all_ = tab.page.evaluate("""() => [...document.querySelectorAll(".hub-acts > :not([hidden])")].map((x) => x.getBoundingClientRect()).map((r) => [r.left, r.right, r.top, r.width])""")
    assert all(left >= 0 and right <= 320 and width > 20 for left, right, _t, width in all_)
    if times == 100:
        assert len({round(top) for _l, _r, top, _w in all_}) == 1, "in one line"
    over = tab.page.evaluate("""() => [...document.querySelectorAll(".hub-acts > .hub-act-word:not([hidden])")].some((x) => x.scrollWidth > x.clientWidth + 1)""")
    assert not over


def test_a_tap_on_the_words_is_not_one_on_the_sign_under_them(tab):  # noqa: F811
    if not tab.phone:
        pytest.skip("for a finger")
    ana, ion = tab.who["ana"], tab.who["ion"]
    one = say(ion, "un mesaj cu un semn sub el")["id"]
    act(tab.who["mia"], one, do="sign", sign="like", on="1")
    tab.go()
    hand, r = tab.context.new_cdp_session(tab.page), tab.page.locator(f"#m-{one} .hub-body").bounding_box()
    at = {"x": r["x"] + 20, "y": r["y"] + r["height"] - 3, "radiusX": 12, "radiusY": 12}
    hand.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [at]})
    hand.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    tab.wait(0.4)
    assert not line(ana, one)["signs"][0]["mine"] and tab.page.locator(f"#m-{one} .hub-acts").count() == 1


def test_a_tap_ends_a_selection(tab):  # noqa: F811
    if not tab.phone:
        pytest.skip("for a finger")
    one = say(tab.who["ion"], "alege din text")["id"]
    tab.go()
    tab.page.evaluate(f"""() => getSelection().selectAllChildren(document.querySelector("#m-{one} .hub-body"))""")
    tab.page.locator(f"#m-{one} .hub-body").tap(position={"x": 5, "y": 5})
    assert tab.page.evaluate("getSelection().isCollapsed") and not tab.page.locator(".hub-acts").count()
    tab.page.locator(f"#m-{one} .hub-body").tap(position={"x": 5, "y": 5})
    assert tab.page.locator(f"#m-{one} .hub-acts").count() == 1


# --- after a sleep -------------------------------------------------------------------------------


def test_the_older_messages_on_the_page_are_as_they_are_now_too(tab):  # noqa: F811
    ion = tab.who["ion"]
    ids = [say(ion, f"mesaj {n}")["id"] for n in range(50)]
    tab.go()
    tab.page.click(".hub-older")
    tab.wait(0.5)
    first = int(tab.page.locator(".hub-line").first.get_attribute("data-id"))
    assert first == ids[10]
    tab.app.state.nest.module_state["hub"]["live"].pages.clear()  # (nothing more is told to it)
    act(ion, ids[12], do="edit", body="altfel")
    act(ion, ids[14], do="delete")
    act(ion, ids[10], do="delete")
    say(ion, "nou")
    tab.page.evaluate("dispatchEvent(new Event('online'))")
    tab.wait(0.8)
    assert tab.shown("altfel") == 1 and tab.shown("nou") == 1 and not tab.page.locator(f"#m-{ids[14]}, #m-{ids[10]}").count()
    assert tab.page.locator(".hub-line").count() == 39 and tab.page.locator(".hub-older").is_visible()
    # with more of them on the page than are asked for, those beyond go, and may be asked for again
    chat._sent.clear()
    for n in range(120):
        say(ion, f"alt {n}")
    tab.go()
    for _ in range(6):
        tab.page.click(".hub-older")
        tab.wait(0.3)
    assert tab.page.locator(".hub-line").count() > 120
    say(ion, "ultimul")
    tab.page.evaluate("dispatchEvent(new Event('online'))")
    for _ in range(50):
        tab.wait(0.1)
        if tab.page.locator(".hub-line").count() <= 105:
            break
    n = tab.page.locator(".hub-line").count()
    assert 90 <= n <= 105 and tab.page.locator(".hub-older").is_visible()
    tab.page.click(".hub-older")
    tab.wait(0.4)
    assert tab.page.locator(".hub-line").count() == n + 20 and not tab.wrong
