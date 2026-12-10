"""The editor: what a member writes kept within a short allow-list; a body shown as HTML when it
was written in the editor, as paragraphs when plain."""

from nest_editor import clean, is_html, plain, rich_text


def test_only_the_allowed_marks_are_kept():
    dirty = ('<p onclick="x()">Bun <b>găsit</b> <script>alert(1)</script><a href="javascript:x()">rău</a>'
             '<a href="https://voievodate.ro">bun</a></p><div>rând</div><img src=x onerror=y><p> </p>')
    got = clean(dirty)
    assert "<script" not in got and "onclick" not in got and "javascript:" not in got and "<img" not in got
    assert "<b>găsit</b>" in got and 'href="https://voievodate.ro"' in got and 'rel="nofollow noopener"' in got
    assert "<p>rând</p>" in got and "<p> </p>" not in got
    assert clean("") == "" and clean(None) == ""


def test_a_body_is_shown_by_how_it_was_written():
    assert is_html("<p>x</p>") and not is_html("x < y")
    assert str(rich_text("Rândul unu\nși doi\n\nAl doilea <b>")) == "<p>Rândul unu<br>și doi</p><p>Al doilea &lt;b&gt;</p>"
    assert str(rich_text("<p>Bun <em>găsit</em></p><script>x</script>")) == "<p>Bun <em>găsit</em></p>"
    assert plain("<p>Unu</p><p>doi <b>trei</b></p>") == "Unu\ndoi trei"
