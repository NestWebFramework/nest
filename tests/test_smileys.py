"""Typed faces as emoji (nest.text) and the module that turns them as one writes: the cases of smileys_cases.json, which
the script is run through too (here where there is a node, in browsers by test_smileys_browser.py)."""

import json
import re
import shutil
import subprocess
import time
from html import unescape
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from markupsafe import Markup
from nest_smileys import MARKS, ROWS

from nest import create_app, render
from nest.text import SMILEYS, clip, only_emoji, render_plain, smileys, smileys_html

HERE = Path(__file__).parent
CASES = json.loads((HERE / "smileys_cases.json").read_text(encoding="utf-8"))
MODULE = HERE.parent / "modules/smileys/src/nest_smileys"
FAMILY, HEART, FLAG = "👨\u200d👩\u200d👧", "❤\ufe0f", "🇷🇴"


@pytest.mark.parametrize(("typed", "shown"), CASES["smileys"])
def test_typed_faces(typed, shown):
    assert smileys(typed) == shown
    assert smileys(shown) == shown  # once is enough


@pytest.mark.parametrize(("text", "is_it"), CASES["only_emoji"])
def test_only_emoji(text, is_it):
    assert only_emoji(text) is is_it


def test_the_cases_have_every_face():
    assert set(SMILEYS) <= {typed for typed, _shown in CASES["smileys"]}
    assert all(only_emoji(x) and len(x.encode("utf-16-le")) <= 2 * len(typed) for typed, x in SMILEYS.items())  # never longer


@pytest.mark.skipif(not shutil.which("node"), reason="no node here")
def test_the_script_agrees():
    run = """
      const { readFileSync } = require("fs"), nothing = () => {};
      globalThis.window = globalThis;
      globalThis.HTMLElement = class {};
      globalThis.addEventListener = nothing;
      globalThis.document = { readyState: "loading", addEventListener: nothing };
      (0, eval)(readFileSync(process.argv[1], "utf8"));
      const c = JSON.parse(readFileSync(process.argv[2], "utf8")), { smileys, onlyEmoji } = nestSmileys, at = Date.now();
      for (const x of [":(", "(", ":( ", ":((", "XD ", "www."]) { smileys(x.repeat(50000)); onlyEmoji(x.repeat(50000)); }
      console.log(JSON.stringify({ smileys: c.smileys.map(([x]) => smileys(x)), only: c.only_emoji.map(([x]) => onlyEmoji(x)), ms: Date.now() - at }));
    """
    out = subprocess.run(["node", "-e", run, MODULE / "static/smileys.js", HERE / "smileys_cases.json"], capture_output=True, text=True, check=True)
    got = json.loads(out.stdout)
    assert got["smileys"] == [shown for _typed, shown in CASES["smileys"]]
    assert got["only"] == [is_it for _text, is_it in CASES["only_emoji"]]
    assert got["ms"] < 5000


def test_plain_text_shown():
    typed = "Yes :) <script>x</script> <3\nhttps://a.example/:) and:)\n\n(see https://a.example/b:)"
    assert render_plain(typed, faces=True) == (
        f"<p>Yes 🙂 &lt;script&gt;x&lt;/script&gt; {HEART}<br>"
        '<a href="https://a.example/" rel="nofollow ugc noopener">https://a.example/</a>:) and🙂</p>'
        '<p>(see <a href="https://a.example/b" rel="nofollow ugc noopener">https://a.example/b</a>:)</p>'
    )
    assert "🙂" not in render_plain(typed) and "&lt;3" in render_plain(typed)  # off: as it was
    links = re.compile(r'href="[^"]*"')
    for typed, shown in CASES["smileys"]:
        on = render_plain(typed, faces=True)
        assert on == render_plain(shown) and links.findall(on) == links.findall(render_plain(typed))


@pytest.mark.parametrize(
    ("kept", "shown"),
    [
        ("<p>yes:) &lt;3</p>", f"<p>yes🙂 {HEART}</p>"),
        ("<p>:'( :&#39;( :&#x27;(</p>", "<p>😢 😢 😢</p>"),
        ("<p>a&nbsp;:)&nbsp;b &amp; c</p>", "<p>a&nbsp;🙂&nbsp;b &amp; c</p>"),
        ('<p><a href="/x:)" rel="nofollow">see :)</a> :)</p>', '<p><a href="/x:)" rel="nofollow">see :)</a> 🙂</p>'),
        ('<a href="/?a=>:) " title="<3">x</a> :)', '<a href="/?a=>:) " title="<3">x</a> 🙂'),
        ("<pre>:) <b>:)</b></pre><code>:)</code> :)", "<pre>:) <b>:)</b></pre><code>:)</code> 🙂"),
        ("<p>(see <b>here</b>:)</p><p>:)</p>", "<p>(see <b>here</b>:)</p><p>🙂</p>"),  # brackets across a mark, not across lines
        ("<p>(see<br>here:)</p><ul><li>:D</li><li>x<i>XD</i></li></ul>", "<p>(see<br>here🙂</p><ul><li>😄</li><li>x<i>XD</i></li></ul>"),
        ("<p>x<b>X</b>D :<i>)</i></p>", "<p>x<b>X</b>D :<i>)</i></p>"),
        ("&lt;script&gt; &lt;3 &lt;b&gt;:)&lt;/b&gt;", f"&lt;script&gt; {HEART} &lt;b&gt;:)&lt;/b&gt;"),
        ("&amp;lt;3 &amp;lt; 3 &lt3;", "&amp;lt;3 &amp;lt; 3 &lt3;"),  # the text "&lt;3" is no heart
        ("<p>nothing</p>", "<p>nothing</p>"),
        ("", ""),
        (":) < :)", "🙂 < :)"),  # not cleaned: left alone from there on
        (":D &NotEqualTilde;) &nvlt;) &#1;) &so;)", "😄 &NotEqualTilde;) &nvlt;) &#1;) &so;)"),  # an entity's own ";" is no eye
        (":D &#" + "1" * 5000 + ";) &" + "x" * 50 + ";)", "😄 &#" + "1" * 5000 + ";) &" + "x" * 50 + ";)"),
    ],
)
def test_html_in_its_text_alone(kept, shown):
    assert smileys_html(kept) == shown
    tags = re.compile(r"<[^>]*>")
    assert tags.findall(smileys_html(kept)) == tags.findall(kept)
    assert type(smileys_html(kept)) is str and type(smileys_html(Markup(kept))) is Markup


def test_html_says_what_plain_text_says():
    escaped = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;"})
    for typed, shown in CASES["smileys"]:
        assert unescape(smileys_html(typed.translate(escaped))) == shown


@pytest.mark.parametrize(
    ("text", "most", "kept"),
    [
        ("abc", 3, "abc"),
        ("abcd", 3, "abc"),
        ("abc", 0, ""),
        ("abc", -1, ""),
        (f"a{FAMILY}b", 3, "a"),
        (f"a{FAMILY}b", 5, "a"),
        (f"a{FAMILY}b", 6, f"a{FAMILY}"),
        (f"a{HEART}", 2, "a"),
        ("a👍🏽", 2, "a"),
        (f"{FLAG}{FLAG}{FLAG}", 3, FLAG),
        (f"{FLAG}{FLAG}{FLAG}", 4, FLAG * 2),
        (f"a{FLAG}", 2, "a"),
        ("1\ufe0f\u20e3", 2, ""),
        ("as\u0326i", 2, "a"),
    ],
)
def test_a_text_cut_between_emoji(text, most, kept):
    assert clip(text, most) == kept


@pytest.mark.parametrize("bit", [":(", "((((", ":( ", ":)", "<\"", "<p>", "&lt;3 ", "<a ", "&", "👨\u200d", "🇷", "\u0326", "www.", "🙂 ", "XD "])
def test_nobody_makes_it_slow(bit):
    for size in (500, 100_000):
        quick(bit * (size // len(bit)))
    assert len(clip(bit * 5000, 2000)) > 1900


@pytest.mark.parametrize("start", [":) <", ":) </", ":) <p ", ":) &", ":) &#", ":) &#x", ":) :", ":) <a\"", "www.", ":-"])
@pytest.mark.parametrize("bit", ["a", "1", "(", ")", "'"])
def test_nor_with_one_long_word(start, bit):
    quick(start + bit * 100_000)
    quick(start + bit * 100_000 + ";) :)")


def quick(text):
    at = time.perf_counter()
    smileys(text), smileys_html(text), only_emoji(text), clip(text, len(text) // 2), render_plain(text, faces=True)
    assert time.perf_counter() - at < 3


APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: smileys}
"""


def test_the_page_carries_the_names_in_its_language(tmp_path):
    root = tmp_path / "site"
    (root / "templates").mkdir(parents=True)
    (root / "module.yml").write_text(APP, encoding="utf-8")
    (root / "templates" / "x.html").write_text(
        '{% if smileys_on is defined %}{% include "smileys/script.html" %}{% endif %}', encoding="utf-8"
    )
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})

    @app.get("/x")
    def x(request: Request):
        return render(request, "x.html")

    with TestClient(app) as c:
        said = {}
        for language in ("ro", "en"):
            page = c.get("/x", headers={"accept-language": language})
            assert page.status_code == 200
            said[language] = json.loads(unescape(re.search(r'data-rows="([^"]*)"', page.text)[1]))
        src = re.search(r'src="([^"]*smileys\.js[^"]*)"', page.text)[1]
        assert c.get(unescape(src)).status_code == 200
        assert "smileys-panel" in c.get("/assets/_bundle/site.css").text
    assert said["en"] == [[title, [list(x) for x in row]] for title, row in ROWS]
    assert said["ro"][0][0] == "Fețe" and [x for _t, row in said["ro"] for x, _n in row] == [x for _t, row in ROWS for x, _n in row]


def test_every_emoji_of_the_button():
    rows = [x for _title, row in ROWS for x in row]
    words = json.loads((MODULE / "locales/ro.json").read_text(encoding="utf-8"))
    assert 36 <= len(rows) <= 44 and len({x for x, _n in rows}) == len({n for _x, n in rows}) == len(rows)
    assert all(only_emoji(x) for x, _n in rows)
    said = {f"smileys::{x}" for x in ("Emoji", *(t for t, _r in ROWS), *(n for _x, n in rows), "How the words look", *(n for _s, n, _l, _k in MARKS))}
    assert said == {k for k in words if not k.startswith("@")}
    assert not re.search("[şţŞŢ]", json.dumps(words, ensure_ascii=False))
    # the default look (an emoji, not a sign in black): said in the text itself where the character needs it
    assert all(ord(x[0]) > 0xFFFF or x[0] in "☕⭐" or x.endswith("\ufe0f") for x, _n in rows)


def test_the_script_asks_nothing_and_keeps_nothing():
    script = (MODULE / "static/smileys.js").read_text(encoding="utf-8")
    assert not re.search(r"fetch\(|XMLHttp|sendBeacon|EventSource|WebSocket|Storage|cookie|innerHTML|eval\(|import\(", script)
    assert "style=" not in (MODULE / "templates/script.html").read_text(encoding="utf-8")

