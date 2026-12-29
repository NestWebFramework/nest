"""Words marked bold, slanted, struck in what somebody typed (nest.text.marked): what is a mark and what is not, and that no HTML comes in with them."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from nest.text import marked, render_plain, unmarked

HERE = Path(__file__).parent
CASES = json.loads(Path(__file__).with_name("marks_cases.json").read_text())


@pytest.mark.parametrize(("typed", "said"), CASES, ids=range(len(CASES)))
def test_the_cases_the_script_reads_too(typed, said):
    assert [[typed[a:b], style] for a, b, style in marked(typed)] == said
    assert unmarked(typed) == "".join(words for words, _style in said)


def test_as_html_they_are_escaped_like_any_other_words():
    assert render_plain("*da* & _nu_", marks=True) == "<p><strong>da</strong> &amp; <em>nu</em></p>"
    assert render_plain("*_~x~_*", marks=True) == "<p><strong><em><s>x</s></em></strong></p>"
    hostile = '*<img src=x onerror=alert(1)>* _<script>_ ~"><svg onload=x>~ *https://a.ro/"onmouseover=x*'
    html = render_plain(hostile, marks=True)
    for tag in ("<img", "<script", "<svg", '"onmouseover'):
        assert tag not in html
    assert '<strong><a href="https://a.ro/x" rel="nofollow ugc noopener">https://a.ro/x</a></strong>' in render_plain("*https://a.ro/x*", marks=True)


def test_without_the_setting_nothing_changes():
    assert render_plain("*da*") == "<p>*da*</p>"


@pytest.mark.parametrize("text", ["*a " * 10_000, "*_~" * 10_000, "a* " * 10_000, "*a*" * 10_000, "_*a " * 10_000], ids=range(5))
def test_a_long_text_made_of_marks_is_read_at_once(text):
    at = time.monotonic()
    marked(text)
    render_plain(text, marks=True)
    assert time.monotonic() - at < 3


@pytest.mark.skipif(not shutil.which("node"), reason="no node here")
def test_the_browser_reads_them_the_same():
    run = """
      const { readFileSync } = require("fs"), nothing = () => {};
      globalThis.window = globalThis;
      globalThis.HTMLElement = class {};
      globalThis.addEventListener = nothing;
      globalThis.document = { readyState: "loading", addEventListener: nothing };
      (0, eval)(readFileSync(process.argv[1], "utf8"));
      const cases = JSON.parse(readFileSync(process.argv[2], "utf8")), at = Date.now();
      for (const x of ["*a ", "*_~", "a* ", "*a*", "_*a "]) nestSmileys.marked(x.repeat(10000));
      console.log(JSON.stringify({ said: cases.map(([x]) => nestSmileys.marked(x).map(([a, b, style]) => [x.slice(a, b), style])), ms: Date.now() - at }));
    """
    script = HERE.parent / "modules/smileys/src/nest_smileys/static/smileys.js"
    out = json.loads(subprocess.run(["node", "-e", run, script, HERE / "marks_cases.json"], capture_output=True, text=True, check=True).stdout)
    assert out["said"] == [said for _typed, said in CASES]
    assert out["ms"] < 5000
