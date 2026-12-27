"""The smileys module's script in a browser, under a strict page policy: the same cases as nest.text, what is typed, taken back
and sent, the button and its panel. Needs Playwright and its browsers, else it is left out; it needs nothing of Nest installed:

    uv run --no-project --with playwright --with pytest python -m pytest --noconftest tests/test_smileys_browser.py
"""

import ast
import json
from html import escape
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

HERE = Path(__file__).parent
MODULE = HERE.parent / "modules/smileys/src/nest_smileys"
CASES = json.loads((HERE / "smileys_cases.json").read_text(encoding="utf-8"))
SITE = "http://smileys.test"
POLICY = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'"
HEART = "❤\ufe0f"


def rows():
    tree = ast.parse((MODULE / "__init__.py").read_text(encoding="utf-8"))
    said = next(x.value for x in tree.body if isinstance(x, ast.AnnAssign) and x.target.id == "ROWS")
    return escape(json.dumps(ast.literal_eval(said), ensure_ascii=False))


PAGE = """<!doctype html><html lang="en" class="site"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<link rel="stylesheet" href="/smileys.css"><link rel="stylesheet" href="/page.css">
<script src="/page.js" defer></script><script src="/smileys.js" defer data-label="Emoji" data-rows="{rows}"></script></head><body>
<main><p>words</p></main><form id="say"><textarea id="box" name="body" data-smileys rows="1">{text}</textarea><button id="send">Send</button></form>
<form id="other"><textarea id="short" data-smileys maxlength="5"></textarea><textarea id="plain"></textarea></form>
<dialog><form method="dialog"><textarea id="inner" data-smileys></textarea></form></dialog></body></html>"""
CSS = """body { margin: 0; font: 16px sans-serif; } main { height: 420px; } form { display: flex; gap: 6px; padding: 8px; transform: translateZ(0); overflow: hidden; }
textarea { flex: 1; min-width: 0; font: inherit; height: 44px; } dialog { width: 200px; }"""
PAINT = """.site.site.site body :is(button, .button):not(.secondary, .danger) { min-height: 60px; padding: 0 20px; border: 3px solid; background: rgb(120, 0, 0); }"""
SCRIPT = """window.sent = []; window.inputs = 0; window.moved = [];
const say = document.getElementById("say"), first = say.querySelector("button");
window.firstIs = first.id;
say.addEventListener("submit", (e) => { e.preventDefault(); sent.push(say.elements.body.value); say.elements.body.value = ""; });
say.elements.body.addEventListener("input", () => { inputs++; });
for (const what of ["pointerdown", "pointerup"]) document.addEventListener(what, () => {
  const r = document.getElementById("send").getBoundingClientRect(); moved.push([r.left, r.top, scrollX, scrollY].join());
});"""


@pytest.fixture(scope="module", params=["chromium", "firefox"])
def browser(request):
    with sync_api.sync_playwright() as p:
        try:
            b = getattr(p, request.param).launch()
        except sync_api.Error:
            pytest.skip(f"no {request.param} here")
        yield b
        b.close()


@pytest.fixture
def opened(browser):
    contexts, troubles, asked = [], [], []

    def go(text="", **more):
        files = {
            "/": ("text/html", PAGE.format(rows=rows(), text=text)), "/page.css": ("text/css", CSS), "/site.css": ("text/css", PAINT), "/page.js": ("text/javascript", SCRIPT),
            "/smileys.js": ("text/javascript", (MODULE / "static/smileys.js").read_text(encoding="utf-8")),
            "/smileys.css": ("text/css", (MODULE / "static/smileys.css").read_text(encoding="utf-8")),
        }  # fmt: skip

        def serve(route):
            path = route.request.url.removeprefix(SITE)
            asked.append(path)
            if path not in files:
                return route.fulfill(status=404)
            kind, body = files[path]
            route.fulfill(body=body, headers={"content-type": f"{kind}; charset=utf-8", "content-security-policy": POLICY})

        context = browser.new_context(**{"viewport": {"width": 800, "height": 600}, **more})
        contexts.append(context)
        page = context.new_page()
        page.route("**/*", serve)
        page.on("pageerror", lambda e: troubles.append(str(e)))
        page.on("console", lambda m: troubles.append(m.text) if m.type == "error" and "favicon" not in str(m.location) else None)
        page.goto(f"{SITE}/")
        return page

    yield go
    assert troubles == []
    assert set(asked) - {"/favicon.ico"} <= {"/", "/page.css", "/site.css", "/page.js", "/smileys.js", "/smileys.css"}  # nothing else was asked for
    for c in contexts:
        c.close()


def value(page, box="#box"):
    return page.eval_on_selector(box, "b => b.value")


def caret(page, box="#box"):
    return page.eval_on_selector(box, "b => [b.selectionStart, b.selectionEnd]")


def focus(page):
    return page.evaluate("document.activeElement.id || document.activeElement.getAttribute('aria-label')")


def test_the_same_cases(opened):
    page = opened()
    got = page.evaluate("c => [c.smileys.map(([x]) => nestSmileys.smileys(x)), c.only_emoji.map(([x]) => nestSmileys.onlyEmoji(x))]", CASES)
    assert got == [[shown for _typed, shown in CASES["smileys"]], [is_it for _text, is_it in CASES["only_emoji"]]]


def test_a_face_changes_as_the_space_is_typed(opened):
    page = opened()
    page.focus("#box")
    page.keyboard.type("yes :)")
    assert value(page) == "yes :)"
    page.keyboard.type(" ")
    assert value(page) == "yes 🙂 " and caret(page) == [7, 7]
    page.keyboard.type("no:( , (see:) 10:30 8) https://a.example/:) :D! <3")
    page.keyboard.press("Enter")
    page.keyboard.type("XD ")
    assert value(page) == f"yes 🙂 no🙁 , (see:) 10:30 8) https://a.example/:) 😄! {HEART}\n😆 "


def test_in_the_middle_of_a_text(opened):
    page = opened("one\nyes three")
    page.focus("#box")
    page.evaluate("document.getElementById('box').setSelectionRange(7, 7)")
    page.keyboard.type(" :-) two")
    assert value(page) == "one\nyes 🙂 two three" and caret(page) == [14, 14]


def test_backspace_gives_back_what_was_typed(opened):
    page = opened()
    page.focus("#box")
    page.keyboard.type("a :-)! ")
    assert value(page) == "a 🙂! "
    page.keyboard.press("Backspace")
    assert value(page) == "a :-)! " and caret(page) == [7, 7]
    page.keyboard.type("b ")
    assert value(page) == "a :-)! b "
    page.keyboard.type(":) x")
    page.keyboard.press("Backspace")
    page.keyboard.press("Backspace")
    assert value(page) == "a :-)! b 🙂"  # only right after


def test_the_browsers_own_undo(opened):
    page = opened(" there")
    page.focus("#box")
    page.keyboard.press("Home")
    page.keyboard.type("a :) b :D! ")
    page.keyboard.press("Control+z")
    assert value(page) == "a 🙂 b :D!  there" and caret(page) == [11, 11]  # nothing selected that the next letter would erase
    page.keyboard.press("Control+Shift+z")
    assert value(page) == "a 🙂 b 😄!  there" and caret(page) == [11, 11]
    page.keyboard.press("Control+z")
    page.keyboard.type("so")
    assert value(page) == "a 🙂 b :D! so there"
    page.keyboard.press("End")
    page.keyboard.type(" :) ")
    page.keyboard.press("Backspace")
    page.keyboard.press("Control+z")
    assert value(page).endswith("there 🙂") and caret(page) == [len("a 🙂 b :D! so there ") + 3] * 2
    page.evaluate("document.getElementById('box').dispatchEvent(new Event('input', { bubbles: true }))")  # as a page's script says it


def test_nothing_while_a_keyboard_composes(opened):
    page = opened()
    page.focus("#box")
    said = "([type, more, text]) => { const b = document.getElementById('box'); if (text !== null) { b.value = text; b.setSelectionRange(text.length, text.length); } b.dispatchEvent(new (more.composed ? CompositionEvent : InputEvent)(type, { bubbles: true, ...more })); }"
    page.evaluate(said, ["input", {"inputType": "insertCompositionText", "isComposing": True, "data": ":) "}, ":) "])
    assert value(page) == ":) "
    page.evaluate(said, ["compositionend", {"composed": True, "data": ":) "}, None])
    page.wait_for_function("document.getElementById('box').value === '🙂 '")
    page.evaluate(said, ["input", {"inputType": "insertCompositionText", "isComposing": False, "data": " "}, "yes :D "])
    assert value(page) == "yes 😄 "
    page.evaluate(said, ["input", {"inputType": "insertFromPaste", "data": ":) "}, "pasted :) "])
    assert value(page) == "pasted :) "


def test_sent(opened):
    page = opened()
    page.focus("#box")
    page.keyboard.type("yes :) no :(")
    page.click("#send")
    page.focus("#box")
    page.keyboard.type(":) ")
    page.keyboard.press("Backspace")
    page.click("#send")
    assert page.evaluate("sent") == ["yes 🙂 no 🙁", ":) "]


def test_a_box_outside_its_form(opened):
    page = opened("a :)")
    page.evaluate("document.body.insertAdjacentHTML('beforeend', '<textarea id=far form=say data-smileys>b :)</textarea><textarea id=alone data-smileys>c :)</textarea>')")
    page.fill("#short", "d :)")
    page.click("#send")
    assert page.evaluate("sent") == ["a 🙂"] and value(page, "#far") == "b 🙂"
    assert value(page, "#alone") == "c :)" and value(page, "#short") == "d :)"  # not of this form


def test_a_sites_own_buttons_do_not_paint_it(opened):
    page = opened()
    page.add_style_tag(url="/site.css")
    looks = "s => [...document.querySelectorAll(s)].map(x => { const c = getComputedStyle(x), r = x.getBoundingClientRect(); return [c.backgroundColor, c.borderTopWidth, c.paddingLeft, r.height].join(); })"
    page.wait_for_function("getComputedStyle(document.getElementById('send')).backgroundColor === 'rgb(120, 0, 0)'")
    page.click("#box + .smileys-button")
    page.hover("[aria-label='beer']")
    plain = "rgba(0, 0, 0, 0),0px,0px,44"
    said = page.evaluate(looks, "#smileys-panel button")
    hovers = page.evaluate("matchMedia('(hover: hover)').matches")  # then the one under the pointer says so
    assert said.count(plain) == 40 - hovers and "rgb(120, 0, 0)" not in "".join(said)
    button = page.evaluate(looks, "#box + .smileys-button")[0]
    assert button != plain and "rgb(120, 0, 0)" not in button  # open: it says so
    page.keyboard.press("Escape")
    page.hover("main p")
    assert page.evaluate(looks, "#box + .smileys-button") == [plain]


def test_the_button(opened):
    page = opened("abcd")
    assert page.evaluate("firstIs") == "send"  # the page's scripts looked for theirs before
    button = page.locator("#box + .smileys-button")
    assert page.locator(".smileys-button").count() == 3 and page.locator("#plain + .smileys-button").count() == 0
    box = button.bounding_box()
    assert box["width"] >= 44 and box["height"] >= 44 and button.get_attribute("aria-expanded") == "false"
    page.focus("#box")
    page.evaluate("document.getElementById('box').setSelectionRange(1, 3)")
    button.click()
    assert button.get_attribute("aria-expanded") == "true" and focus(page) == "box" and page.locator("#smileys-panel button").count() == 40
    before = page.evaluate("inputs")
    page.click("[aria-label='beer']")
    assert value(page) == "a🍺d" and caret(page) == [3, 3] and focus(page) == "box" and page.evaluate("inputs") > before
    page.click("[aria-label='red heart']")
    page.keyboard.type("!")
    assert value(page) == f"a🍺{HEART}!d"
    page.keyboard.press("Escape")
    assert not page.is_visible("#smileys-panel") and focus(page) == "box" and button.get_attribute("aria-expanded") == "false"
    button.click()
    page.click("main p")
    assert not page.is_visible("#smileys-panel")


def test_with_the_keys_alone(opened):
    page = opened("yes ")
    page.focus("#box + .smileys-button")
    page.keyboard.press("Enter")
    assert focus(page) == "smile"
    page.keyboard.press("ArrowRight")
    assert focus(page) == "laugh"
    page.keyboard.press("ArrowDown")
    down = focus(page)
    page.keyboard.press("ArrowUp")
    assert down not in ("smile", "laugh") and focus(page) == "laugh"
    page.keyboard.press("End")
    assert focus(page) == "rose"
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    assert value(page) == "yes 🌹" and focus(page) == "rose"
    page.keyboard.press("Escape")
    assert focus(page) == "box" and caret(page) == [6, 6] and page.evaluate("sent") == []


def test_no_more_than_the_box_takes(opened):
    page = opened()
    page.focus("#short")
    page.keyboard.type("ab")
    page.click("#short + .smileys-button")
    for _ in range(3):
        page.click("[aria-label='fire']")
    assert value(page, "#short") == "ab🔥"


def test_over_a_dialog(opened):
    page = opened()
    page.evaluate("document.querySelector('dialog').showModal()")
    page.focus("#inner")
    page.click("#inner + .smileys-button")
    page.click("[aria-label='crown']")
    page.keyboard.press("Escape")
    assert value(page, "#inner") == "👑" and page.evaluate("document.querySelector('dialog').open")


def test_boxes_that_come_later(opened):
    page = opened()
    page.evaluate("document.body.append(Object.assign(document.createElement('div'), { id: 'late' }))")
    page.evaluate("late.append(Object.assign(document.createElement('textarea'), { id: 'new' })); late.firstChild.dataset.smileys = ''; nestSmileys.attach(late); nestSmileys.attach(late)")
    assert page.locator("#late .smileys-button").count() == 1
    page.focus("#new")
    page.keyboard.type(":) ")
    assert value(page, "#new") == "🙂 "


@pytest.mark.parametrize(("width", "height"), [(320, 568), (390, 700), (320, 300), (640, 200)])
def test_on_a_phone(opened, browser, width, height):
    more = {"has_touch": True} | ({"is_mobile": True} if browser.browser_type.name == "chromium" else {})
    page = opened(viewport={"width": width, "height": height}, **more)
    page.tap("#box")
    page.keyboard.type("da ")
    page.evaluate("moved.length = 0")
    page.tap("#box + .smileys-button")
    assert focus(page) == "box"
    edges = page.eval_on_selector("#smileys-panel", "p => { const r = p.getBoundingClientRect(); return [r.left, r.top, innerWidth - r.right, innerHeight - r.bottom, p.scrollWidth - p.clientWidth]; }")
    assert min(edges[:4]) >= 0 and edges[4] <= 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.tap("[aria-label='smile']")
    assert value(page) == "da 🙂" and focus(page) == "box"
    if height > 500:
        page.tap("#send")
        assert page.evaluate("sent") == ["da 🙂"] and not page.is_visible("#smileys-panel")
    assert len(set(page.evaluate("moved"))) == 1  # the page stood still under the finger
