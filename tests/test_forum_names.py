"""@name (the setting ``mentions``): the names marked in the posts and told, and found for another module (people.named)."""

import random
import re
import time

from fastapi.testclient import TestClient
from markupsafe import Markup
from nest_auth.models import User
from nest_forum import naming, notify
from nest_forum import service as forum
from sqlalchemy import event
from test_forum_answers import HX, _blocks, _db, _kinds, _open, _post, _three, _topic
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]


def _member(app, name, active=True):  # noqa: F811
    """An account alone, with the name as it is given (older sites kept them as typed)."""
    with _db(app).session() as s, s.begin():
        u = User(email=f"m{random.random()}@example.org", name=name, active=active)
        s.add(u)
        s.flush()
        return u.id


def _found(app, *texts, **more):  # noqa: F811
    return app.state.nest.lookup("people.named", {"texts": list(texts), **more})


def _said(app, text, **more):  # noqa: F811
    return [(text[x["start"]:x["end"]], x["id"]) for x in _found(app, text, **more)[0]]


# --- whose a name is --------------------------------------------------------------------------------


def test_a_name_typed_whole_is_found_the_longest_first(app):  # noqa: F811
    ana, maria, stefan = _member(app, "Ana"), _member(app, "Ana Maria"), _member(app, "Ștefan")
    long, old = _member(app, "Ion Vodă cel Cumplit"), _member(app, "Şerban")  # (kept with a cedilla)
    neil, junior = _member(app, "O'Neil"), _member(app, "Vlad Jr.")
    assert _said(app, "Bună @Ana Maria, și @Ana: hai!") == [("@Ana Maria", maria), ("@Ana", ana)]
    assert _said(app, "@ștefan @ŞTEFAN. (@Ștefan)") == [("@ștefan", stefan), ("@ŞTEFAN", stefan), ("@Ștefan", stefan)]
    assert _said(app, "știe @ion vodă cel cumplit tot") == [("@ion vodă cel cumplit", long)]
    assert _said(app, "@Șerban, @O'Neil și @Vlad Jr. vin") == [("@Șerban", old), ("@O'Neil", neil), ("@Vlad Jr.", junior)]
    for none in ("@Anamaria", "@Ana-Lucia", "@Ana_", "x@Ana", "@@Ana", "ana@ana.ro", "@ Ana", "@", "Ana", "@Ana.ro"):
        assert _said(app, none) == [], none
    assert _said(app, "@Ana\nMaria") == [("@Ana", ana)], "a name stands on one line"


def test_one_no_longer_active_or_of_two_is_nobody(app):  # noqa: F811
    _member(app, "Radu"), _member(app, "radu"), _member(app, "Gone", active=False)
    assert _said(app, "@Radu @Gone @Nobody") == []


def test_five_in_one_text_and_one_named_again_is_marked_again(app):  # noqa: F811
    ids = [_member(app, f"Om{n}") for n in range(7)]
    text = " ".join(f"@Om{n}" for n in range(7)) + " @Om0"
    assert _said(app, text) == [(f"@Om{n}", ids[n]) for n in range(5)] + [("@Om0", ids[0])]
    assert [who for _t, who in _said(app, text, most=2)] == [ids[0], ids[1], ids[0]]
    assert _found(app, "@Om1", "", "@Om2 @x")[1:] == [[], [{"start": 0, "end": 4, "id": ids[2]}]]
    assert _found(app) == []


def test_the_application_s_own_names(app):  # noqa: F811
    ana = _member(app, "Ana")
    asked = []
    app.state.nest._lookups.setdefault("people.find", []).append(("test", lambda who: asked.append(who) or {"Boierul Radu": 77}.get(who)))  # noqa: SLF001
    assert _said(app, "@Boierul Radu, @Ana") == [("@Boierul Radu", 77), ("@Ana", ana)]
    asked.clear()
    assert _said(app, "@Boierul Radu, @Ana", accounts=False) == [("@Boierul Radu", 77)], "an account's name is not found where it must not be told"
    asked.clear()
    _found(app, *(" ".join(f"@{a}{b} c d e f" for b in range(12)) for a in "abcdefghijklmnop"))
    assert len(asked) <= naming.ASKED


def test_what_was_found_is_not_asked_again_until_a_text_is_written(app):  # noqa: F811
    ids = [_member(app, f"Om{n}") for n in range(20)]
    texts, said = [f"@Om{n} și @Nimeni" for n in range(20)], []
    event.listen(_db(app).engine(), "before_cursor_execute", lambda *a: said.append(a[2]))
    assert [x[0]["id"] for x in _found(app, *texts)] == ids and said
    said.clear()
    assert [x[0]["id"] for x in _found(app, *texts)] == ids and _found(app, "fără nume", "a@b.ro") == [[], []]
    assert said == []
    late = _member(app, "Nimeni")
    assert _said(app, "@Nimeni") == [] and _said(app, "@Nimeni", fresh=True) == _said(app, "@Nimeni") == [("@Nimeni", late)]


def test_a_page_of_many_names_has_a_limit(app):  # noqa: F811
    said = []
    event.listen(_db(app).engine(), "before_cursor_execute", lambda *a: said.append(a[2]))
    _found(app, *(" ".join(f"@{a}{b} c d e f g h" for b in range(12)) for a in "abcdefghijklmnopșțăîâ"))
    assert len(said) <= 2 * naming.ASKED


def test_hostile_texts_take_no_time_and_give_no_html(app):  # noqa: F811
    evil = _member(app, '<img src=x onerror=alert(1)> "O" & co')
    rtl = _member(app, "\u202eevil")
    texts = ["@" * 50_000, "@a" * 25_000, "@a " * 20_000, "@" + "a'" * 25_000, "@" + "a" * 50_000, "@a" + "-" * 50_000, "@" + "e\u0301" * 20_000, "@a.b-c " * 8_000, "@ș " * 9_000]
    began = time.perf_counter()
    assert _found(app, *texts) == [[] for _ in texts]
    assert time.perf_counter() - began < 3
    named = naming.Named({naming.key('<img src=x onerror=alert(1)> "O" & co'): evil, naming.key("\u202eevil"): rtl}, me=evil)
    text = 'hei @<img src=x onerror=alert(1)> "O" & co, @\u202eevil'  # (an @ before a sign is none)
    assert named.marked(Markup("<p>{}</p>").format(text)) == Markup("<p>{}</p>").format(text)
    odd = _member(app, "x<b>&amp;x")
    shown = naming.Named({naming.key("x<b>&amp;x"): odd}).marked(Markup("<p>{}</p>").format("@x<b>&amp;x! <i>"))
    assert shown == Markup('<p><bdi class="forum-named">@x&lt;b&gt;&amp;amp;x</bdi>! &lt;i&gt;</p>')


def test_what_is_not_a_name_stays_byte_for_byte():
    named, r = naming.Named({"ana": 1, "ana maria": 2}, me=2), random.Random(7)
    bits = ["@Ana", "@Ana Maria", "@", " ", "<p>", "</p>", "<br>", "<a href=\"/x?a=1&amp;b='2'\">", "</a>", "&amp;", "&nbsp;", "&#39;", "<code>", "</code>", "ș", "<blockquote>", "</blockquote>", "x", ".", "<", "🙂"]
    for _ in range(3000):
        html = "".join(r.choice(bits) for _ in range(r.randint(1, 14)))
        out = str(named.marked(Markup(html)))
        bare = re.sub(r'<bdi class="forum-named(?: forum-named-me)?">|</bdi>', "", out)
        same = [(a, b) for a, b in zip(naming.pieces(html), naming.pieces(bare), strict=True)]
        assert all(a[0] == b[0] or a[1] == b[1] for a, b in same), html
        assert out.count("<bdi") == out.count("</bdi>")
    assert named.marked(Markup("<p>@Ana Maria <a>@Ana</a> <code>@Ana</code></p><blockquote>@Ana</blockquote>")) == (
        '<p><bdi class="forum-named forum-named-me">@Ana Maria</bdi> <a>@Ana</a> <code>@Ana</code></p><blockquote>@Ana</blockquote>')


# --- in the forum -------------------------------------------------------------------------------------


def test_off_nothing_is_marked_and_whoever_is_named_is_told_as_before(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, answers=False)
        t, _p, at = _topic(app, ana, "x")
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "Salut @Vlad!"}, headers=csrf(ion))
        assert "Salut @Vlad!" in vlad.get(at).text and "forum-named" not in vlad.get(at).text
        assert _kinds(_db(app), vlad.uid) == ["mention"]


def test_a_name_is_marked_for_all_and_a_little_more_for_whose_it_is(app):  # noqa: F811
    with TestClient(app) as guest:
        ana, ion, vlad = _three(app)
        _open(app, mentions=True)
        t, _p, at = _topic(app, ana, "x")
        body = "Salut @vlad, vezi https://example.org/@Ion și @Nimeni <b>@Ana</b>"
        got = ion.post(f"/forum/t/{t.id}/reply", data={"body": body, "here": "1"}, headers={**csrf(ion), **HX}).text
        assert '<bdi class="forum-named">@vlad</bdi>' in got
        p = forum.newest_post(_db(app), t.id)
        for who, me in ((guest, ""), (ana, "@Ana"), (vlad, "@vlad")):
            post = _post(who.get(at).text, p.id)
            assert re.findall(r'forum-named-me">([^<]+)<', post) == ([me] if me else [])
            assert re.findall(r'<bdi class="forum-named[^"]*">([^<]+)</bdi>', post) == ["@vlad", "@Ana"]
            assert "&lt;b&gt;<bdi" in post and "@Nimeni" in post and 'href="https://example.org/@Ion"' in post
        assert _kinds(_db(app), vlad.uid) == ["mention"] and _kinds(_db(app), ion.uid) == []
        assert 'forum-named-me">@vlad' in vlad.get(f"/forum/api/t/{t.id}").json()["posts"][-1]["html"]
        assert 'forum-named-me">@vlad' in vlad.get(f"/forum/p/{p.id}/shown").text


def test_the_event_for_everyone_marks_nobody_as_the_reader(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app, mentions=True, answers=False)
        t, _p, at = _topic(app, ana, "x")
        out, live = [], app.state.nest.module_state["forum"]["realtime"]
        live.publish = lambda _topic, _event, data: out.append(data)
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "eu sunt @Ion"}, headers=csrf(ion))
        assert '<bdi class="forum-named">@Ion</bdi>' in out[0] and "forum-named-me" not in out[0]
        assert 'forum-named-me">@Ion' in ion.get(at).text


def test_one_who_may_not_read_the_board_is_neither_marked_nor_told(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, mentions=True)
        app.members["read"] |= {ana.uid, ion.uid}
        app.members["post"] |= {ana.uid, ion.uid}
        b = forum.ensure_board(_db(app), "Sfat", scope=SCOPE)
        t, _p = forum.start_topic(_db(app), b, ana.uid, "Taină", "x")
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "@Vlad și @Ana"}, headers=csrf(ion))
        post = _post(ana.get(f"/forum/t/{t.id}/{t.slug}").text, forum.newest_post(_db(app), t.id).id)
        assert "<p>@Vlad și <bdi" in post
        assert _kinds(_db(app), vlad.uid) == [] and _kinds(_db(app), ana.uid) == ["mention"]


def test_one_who_blocked_the_writer_is_told_nothing_and_the_writer_sees_no_difference(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, mentions=True)
        _blocks(app, {vlad.uid: [ion.uid]})
        t, _p, at = _topic(app, ana, "x")
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "@Vlad @Ana"}, headers=csrf(ion))
        assert _kinds(_db(app), vlad.uid) == [] and _kinds(_db(app), ana.uid) == ["mention"]
        assert '<bdi class="forum-named">@Vlad</bdi>' in ion.get(at).text


def test_five_are_told_by_a_post_and_ten_by_its_edits(app):  # noqa: F811
    with TestClient(app):
        ana = signed_in(app, "ana@example.org", name="Ana")
        _open(app, mentions=True)
        db, ids = _db(app), [_member(app, f"Om{n:02}") for n in range(20)]
        t, _p, _at = _topic(app, ana, "x")
        ana.post(f"/forum/t/{t.id}/reply", data={"body": " ".join(f"@Om{n:02}" for n in range(9))}, headers=csrf(ana))
        assert [bool(_kinds(db, i)) for i in ids[:9]] == [True] * 5 + [False] * 4
        p = forum.newest_post(db, t.id)
        for n in range(5, 20, 5):
            ana.post(f"/forum/p/{p.id}/edit", data={"body": " ".join(f"@Om{m:02}" for m in range(n, n + 5))}, headers=csrf(ana))
        assert sum(len(_kinds(db, i)) for i in ids) == notify.NAMED_BY_ONE == 10


def test_a_page_of_names_asks_few_questions(app):  # noqa: F811
    with TestClient(app):
        ana = signed_in(app, "ana@example.org", name="Ana")
        _open(app, mentions=True)
        db, _ids = _db(app), [_member(app, f"Om{n}") for n in range(25)]
        t, _p, at = _topic(app, ana, "@Om0")
        said = []
        event.listen(db.engine(), "before_cursor_execute", lambda *a: said.append(a[2]))
        ana.get(at)
        said.clear()
        ana.get(at)
        few = list(said)
        for n in range(24):
            forum.reply(db, t.id, ana.uid, f"@Om{n} @Om{n + 1}")
        ana.get(at)
        said.clear()
        assert ana.get(at).text.count("<bdi") == 49
        assert not any("lower(auth_user.name)" in x for x in said)
        assert sum("auth_user" in x for x in said) == sum("auth_user" in x for x in few), "not one a name"


def test_what_is_quoted_is_not_named_again(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, mentions=True)
        t, p, at = _topic(app, ana, "Întreabă-l pe @Vlad")
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "Da, @Ana", "quote": str(p.id)}, headers=csrf(ion))
        post = _post(vlad.get(at).text, forum.newest_post(_db(app), t.id).id)
        assert re.findall(r"<bdi[^>]*>([^<]+)", post) == ["@Ana"] and "@Vlad" in post, "what is quoted was named where it was said"
        assert _kinds(_db(app), vlad.uid) == []


def test_where_the_application_says_who_reads_a_board(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, mentions=True)
        team = {ana.uid, ion.uid}

        def access(ask):
            reads = ask["place"] != "forum:sfat" or (ask["user"] is not None and ask["user"].id in team)
            return {"read": reads, "write": reads}

        app.state.nest._lookups.setdefault("place.access", []).append(("test", access))  # noqa: SLF001
        for title, marked in (("Sfat", ["@Ana"]), ("General", ["@Vlad", "@Ana"])):
            t, _p = forum.start_topic(_db(app), forum.ensure_board(_db(app), title), ana.uid, "T", "x")
            ion.post(f"/forum/t/{t.id}/reply", data={"body": "@Vlad @Ana"}, headers=csrf(ion))
            post = _post(ion.get(f"/forum/t/{t.id}/{t.slug}").text, forum.newest_post(_db(app), t.id).id)
            assert re.findall(r"<bdi[^>]*>([^<]+)", post) == marked
            assert _kinds(_db(app), vlad.uid) == (["mention"] if "@Vlad" in marked else [])
