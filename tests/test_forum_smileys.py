"""Typed faces as emoji in the forum (the setting ``smileys``): in the posts, the quotes, the lists and the boxes; what is kept is as it was typed."""

import re

from fastapi.testclient import TestClient
from markupsafe import Markup
from nest_forum import finding, quoting
from nest_forum import service as forum
from test_forum_answers import HX, _db, _open, _post, _three, _topic
from test_forum_messages import csrf
from test_forum_scopes import app  # noqa: F401 - the fixture

__all__ = ["app"]


def _body(html):
    return html.split('<div class="post-body">')[1].split("</div>\n")[0]


def _with_button(app):  # noqa: F811
    """What the module smileys gives the pages, as far as the forum's templates ask."""
    nest = app.state.nest
    nest._context.append(lambda _request: {"smileys_on": True, "smileys_rows": lambda: "[]"})  # noqa: SLF001
    from jinja2 import ChoiceLoader, DictLoader

    nest.templates.loader = ChoiceLoader([DictLoader({"smileys/script.html": "<script data-smileys-script></script>"}), nest.templates.loader])


def test_the_text_is_looked_at_before_it_is_cut():
    href = "https://example.org/a:)b"
    said = f"> Ana :) (/forum/p/7):\n> gata :)\n\nda :) (vezi aici:)\n{href} :D"
    shown = quoting.render(said, quoting.Quoted("/forum", {7: "Ana :)"}), faces=True)
    assert ">Ana :)</a>" in shown and "gata 🙂</p></blockquote>" in shown, "a name over a quote is a name"
    assert "da 🙂 (vezi aici:)" in shown and f'href="{href}"' in shown and "😄" in shown
    assert quoting.render(said, quoting.Quoted("/forum", {7: "Ana :)"})) == quoting.render(said, quoting.Quoted("/forum", {7: "Ana :)"}), faces=False)
    assert quoting.own("<b>:)", faces=True) == Markup("<p>&lt;b&gt;:)</p>")


def test_nothing_but_emoji_stands_larger():
    for text, large in ((":)", True), ("👍 :D <3", True), ("🙂🙂🙂🙂", False), ("da :)", False), ("> Ana (/forum/p/7):\n> x\n\n:)", True), ("> Ana (/forum/p/7):\n> :)", False), ("> Ana (/forum/p/7):\n> x\n\n:)\nda", False)):
        assert ('<div class="smileys-only">' in quoting.render(text, faces=True)) is large, text
        assert "smileys-only" not in quoting.render(text)
    assert quoting.rich(Markup("<p>:)</p>")) == '<div class="smileys-only"><p>🙂</p></div>'
    assert quoting.rich(Markup('<p>da :) <a href="/:)">:)</a></p>')) == '<p>da 🙂 <a href="/:)">:)</a></p>'
    assert "smileys-only" not in quoting.rich(Markup('<p>:)<img src="/x.png" alt=""></p>'))


def test_off_a_face_stays_as_typed_and_on_what_was_written_before_too(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app, answers=False)
        t, p, at = _topic(app, ana, "Bun :)")
        off = ion.get(at).text
        assert _body(off) == "<p>Bun :)</p>" and "data-smileys" not in off and "smileys" not in off
        app.state.nest.settings.set("forum.smileys", True)
        assert _body(ion.get(at).text) == "<p>Bun 🙂</p>"
        assert forum.post(_db(app), p.id).body == "Bun :)" and "Bun :)" in ana.get(f"/forum/p/{p.id}/edit").text
        assert ion.get(f"/forum/api/t/{t.id}").json()["posts"][0]["html"] == "<p>Bun 🙂</p>"


def test_titles_stay_and_the_search_shows_emoji_whole(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app, smileys=True)
        db = _db(app)
        forum.start_topic(db, forum.ensure_board(db, "General"), ana.uid, "Titlu :)", "Lemne :) de foc")
        page = ion.get("/forum/search?q=lemne").text
        assert "Lemne 🙂 de foc" in page and "Titlu :)" in page
        assert finding._cut("a" * 218 + "👨\u200d👩\u200d👧", faces=True) == "a" * 218 + "…"  # noqa: SLF001 - no emoji cut in pieces
        found, _n = finding.search(None, db, "/forum", "lemne")
        assert found[0].snippet == "Lemne :) de foc"


def test_words_chosen_as_they_were_shown_are_the_post_s_own(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app, smileys=True)
        t, p, at = _topic(app, ana, "Bun :) și gata. Altceva")
        assert "Bun 🙂 și gata. Altceva" in ion.get(f"{at}?answer={p.id}").text.split("forum-answering-words")[1][:200]
        got = ion.post(f"/forum/t/{t.id}/reply", data={"body": "x <3", "quote": str(p.id), "quoted": "Bun 🙂 și", "here": "1"}, headers={**csrf(ion), **HX}).text
        assert 'forum-q-words">Bun 🙂 și</p>' in got and "x ❤" in got
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "y", "quote": str(p.id), "quoted": "ce n-a spus 🙂"}, headers=csrf(ion))
        assert "ce n-a spus" not in _post(ion.get(at).text, forum.newest_post(_db(app), t.id).id)


def test_the_boxes_have_the_button_once_on_a_page(app):  # noqa: F811
    with TestClient(app) as guest:
        ana, ion, _vlad = _three(app)
        _open(app)
        _with_button(app)
        t, p, at = _topic(app, ana)
        pages = (at, "/forum/general/new", f"/forum/p/{p.id}/edit")
        assert all("data-smileys" not in ana.get(x).text for x in pages), "off"
        app.state.nest.settings.set("forum.smileys", True)
        for x in pages:
            page = ana.get(x).text
            assert page.count("data-smileys-script") == 1 and len(re.findall(r"<textarea[^>]* data-smileys>|<textarea[^>]* data-smileys ", page)) == 1, x
        assert "data-smileys" not in guest.get(at).text, "who may not write needs none"
        for piece in (ana.get(f"/forum/p/{p.id}/edit", headers=HX).text, ion.post(f"/forum/t/{t.id}/reply", data={"body": "da"}, headers={**csrf(ion), **HX}).text):
            assert " data-smileys" in piece and "data-smileys-script" not in piece, "a piece of a page has the box, the page the script"


def test_the_editor_s_posts_too(app):  # noqa: F811
    import pytest

    pytest.importorskip("nest_editor")
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app, smileys=True, mentions=True)
        body = '<p>Bun :) <strong>@Ana</strong> <a href="https://example.org/:)">@Ion :)</a><script>x</script></p><blockquote><p>@Vlad :)</p></blockquote>'
        t, p, at = _topic(app, ana, body)
        shown = _post(ion.get(at).text, p.id)
        assert 'Bun 🙂 <strong><bdi class="forum-named">@Ana</bdi></strong>' in shown and ">@Ion :)</a>" in shown
        assert "<blockquote><p>@Vlad 🙂</p></blockquote>" in shown and "<script>" not in shown.split("post-body")[1]
        assert forum.post(_db(app), p.id).body == body
