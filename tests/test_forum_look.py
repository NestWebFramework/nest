"""The classes an application draws the posts by (with ``answers``; the README of the forum lists them)."""

import re
from pathlib import Path

import nest_forum
from fastapi.testclient import TestClient
from nest_forum import service as forum
from test_forum_answers import HX, _db, _open, _post, _three, _topic
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app  # noqa: F401 - the fixture

__all__ = ["app"]

INK = {"ana": "#5b3f9b", "ion": "#12704a"}


def _icons(app, colours):  # noqa: F811
    app.state.nest._lookups.setdefault("people.icons", []).append(("test", lambda ids: {i: {"box": "0 0 8 8", "colour": colours[i], "path": "M0 0h1"} for i in ids if i in colours}))  # noqa: SLF001


def _tone(piece):
    return re.search(r"forum-tone-\d", piece)[0]


def _head(post_html):
    return post_html.split(">")[0]


def test_whose_a_post_a_quote_and_the_strip_are(app):  # noqa: F811
    with TestClient(app) as guest:
        ana, ion, vlad = _three(app)
        _open(app)
        _icons(app, {ana.uid: INK["ana"], ion.uid: INK["ion"]})
        t, p, at = _topic(app, ana)
        got = ion.post(f"/forum/t/{t.id}/reply", data={"body": "Da", "quote": str(p.id), "here": "1"}, headers={**csrf(ion), **HX}).text
        q = forum.newest_post(_db(app), t.id)
        vlad.post(f"/forum/t/{t.id}/reply", data={"body": "Bine"}, headers=csrf(vlad))
        first, second = (_head(_post(ana.get(at).text, x.id)) for x in (p, q))
        assert f'data-ink="{INK["ana"]}"' in first and " forum-p-first" in first and " forum-p-mine" in first
        assert f'data-ink="{INK["ion"]}"' in second and "forum-p-first" not in second and "forum-p-mine" not in second
        quote = re.search(r"<blockquote[^>]*>", _post(ana.get(at).text, q.id))[0]
        assert quote == f'<blockquote class="forum-q {_tone(first)}" data-ink="{INK["ana"]}">' == re.search(r"<blockquote[^>]*>", got)[0]
        last = _head(_post(ana.get(at).text, forum.newest_post(_db(app), t.id).id))
        assert _tone(last) and "data-ink" not in last, "one without an icon has the number alone"
        asked = vlad.get(f"{at}?answer={q.id}").text
        assert f'<div class="forum-answering {_tone(second)}" data-ink="{INK["ion"]}">' in asked
        assert "forum-p-asked" in _head(_post(asked, q.id)) and asked.count(" forum-p-asked") == 1
        assert '<div class="forum-answering" hidden>' in vlad.get(at).text
        assert guest.get(at).text.count('<span class="forum-opened">opened the topic</span>') == 1
        assert _head(ana.get(f"/forum/p/{q.id}/shown").text) == f'<li id="post-{q.id}"' + second, "one that comes live as one on the page"


def test_a_board_of_characters_does_not_tell_the_account_by_its_colour(app):  # noqa: F811
    import zlib

    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app)
        _icons(app, {ana.uid: INK["ana"]})
        app.members["read"] |= {ana.uid, ion.uid}
        t, p = forum.start_topic(_db(app), forum.ensure_board(_db(app), "Sfat", scope=SCOPE), ana.uid, "T", "x")
        post = _post(ion.get(f"/forum/t/{t.id}/{t.slug}").text, p.id)
        assert "data-ink" not in post and _tone(post) == f"forum-tone-{zlib.crc32(b'Ana') % 8}"


def test_with_answers_off_none_of_it(app):  # noqa: F811
    with TestClient(app):
        ana, _ion, _vlad = _three(app)
        _open(app, answers=False)
        _icons(app, {ana.uid: INK["ana"]})
        page = ana.get(_topic(app, ana)[2]).text
        assert not re.search(r"forum-tone|data-ink|forum-opened|forum-p-|forum-place", page)


def test_every_class_of_the_readme_is_in_the_module():
    root = Path(nest_forum.__file__).parent
    table = (root.parent.parent / "README.md").read_text(encoding="utf-8").split("**The classes of a post**")[1].split("**Whom one blocked.**")[0]
    said = "".join(p.read_text(encoding="utf-8") for p in [*root.glob("*.py"), *root.glob("templates/*.html"), *root.glob("static/*")])
    classes = {c for row in table.splitlines() if row.startswith("| `") for c in re.findall(r"`((?:forum|post|smileys)-[a-z-]+[a-z])`", row.split("|")[1])}
    assert len(classes) > 30 and not [c for c in classes if c not in said]
