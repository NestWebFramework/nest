"""A post answered on the spot (the setting ``answers``): the words quoted kept in the answer and shown as a quote, as each reader
may see them; whom one blocked; a post that comes live asked for by each page; one named by an edit told."""

import re

from fastapi.testclient import TestClient
from nest_forum import moderation, notify, quoting, talk
from nest_forum import service as forum
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]

HX = {"HX-Request": "true"}


def _db(app):  # noqa: F811
    return app.state.nest.bindings.get("nest.db")


def _open(app, **settings):  # noqa: F811
    for key, value in {"public_names": "account", "answers": True, "posts_per_minute": 100, **settings}.items():
        app.state.nest.settings.set(f"forum.{key}", value)


def _blocks(app, who):  # noqa: F811
    """people.blocked as another module answers it: {who: whom they blocked}."""
    app.state.nest._lookups.setdefault("people.blocked", []).append(("test", lambda uid: who.get(uid, [])))  # noqa: SLF001


def _heard(app):  # noqa: F811
    out, live = [], app.state.nest.module_state["forum"]["realtime"]
    live_publish = live.publish
    live.publish = lambda topic, event, data: (out.append((topic, event, data)), live_publish(topic, event, data))
    return out


def _kinds(db, uid):
    return [n.kind for n, _p, _t in notify.notices(db, uid)]


def _three(app):  # noqa: F811
    return [signed_in(app, f"{n.lower()}@example.org", name=n) for n in ("Ana", "Ion", "Vlad")]


def _topic(app, by, body="We learnt it the hard way.\n\nWood is gathered in summer."):  # noqa: F811
    db = _db(app)
    t, p = forum.start_topic(db, forum.ensure_board(db, "General"), by.uid, "The first winter", body)
    return t, p, f"/forum/t/{t.id}/{t.slug}"


def _post(html, post_id):
    """One post's own piece of a page."""
    return html.split(f'<li id="post-{post_id}"')[1].split("\n</li>")[0]


# --- the text itself -----------------------------------------------------------------------------


def test_only_the_quote_s_own_form_is_understood():
    kept = "> Ana Pop (/forum/p/12):\n> one\n> two\n\nmy words"
    assert [(p.id, p.text.strip()) for p in quoting.parts(kept)] == [(12, "one\ntwo"), (0, "my words")]
    assert quoting.own_words(kept) == "my words" and quoting.ids_in([kept, "see /forum/p/9"]) == {12}
    html = str(quoting.render(kept, base="/forum"))
    assert html == '<blockquote class="forum-q"><p class="forum-q-who"><a href="/forum/p/12">Ana Pop</a></p><p class="forum-q-words">one<br>two</p></blockquote><p>my words</p>'
    for plain in ("> Ana wrote:\n> one\n\nyes", "> one\ntwo", "**b** [x](/forum/p/3)", "Ana (/forum/p/12):\nx", "> (/forum/p/12):\n> x", "> A (/p/123456789012):\n> x"):
        assert "blockquote" not in str(quoting.render(plain, base="/forum")), plain


def test_nothing_in_a_quote_is_markup():
    evil = '> <img src=x onerror=alert(1)> (/forum/p/12):\n> <script>alert(1)</script>\n\n<b>hi</b>'
    for shown in (quoting.render(evil, base="/forum"), quoting.render(evil, quoting.Quoted("/forum", {12: "<i>Ana</i>"}))):
        assert not re.search(r"<(img|script|b|i)\b", str(shown)), shown
    # the address in the text is never the link's: that is made of the number
    away = str(quoting.render("> Ana (javascript:alert(1)//x/p/12):\n> x\n\ny", base="/forum")) + str(quoting.render("> Ana (https://evil.example/p/12):\n> x\n\ny", base="/forum"))
    assert "href=\"javascript" not in away and 'href="https://evil.example/p/12"' not in away.split("</blockquote>")[-2]


# --- answered ------------------------------------------------------------------------------------


def test_an_answer_carries_the_words_it_answers_and_their_writer_is_told(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        _open(app)
        ana, ion, vlad = _three(app)
        t, p, at = _topic(app, ana)
        page = ion.get(at).text
        assert f'href="{at}?answer={p.id}#reply"' in page and 'class="forum-answering" hidden' in page
        assert "?answer=" not in guest.get(at).text and "forum-more" not in guest.get(at).text  # a visitor has nothing to press
        # without a script: the link fills the box
        filled = ion.get(f"{at}?answer={p.id}").text
        assert f'name="quote" value="{p.id}"' in filled and '<b class="forum-answering-who" dir="auto">Ana</b>' in filled and '<div class="forum-answering forum-tone-' in filled
        r = ion.post(f"/forum/t/{t.id}/reply", data={"body": "And the hay!", "quote": str(p.id)}, headers=csrf(ion), follow_redirects=False)
        assert r.status_code == 303
        first = forum.newest_post(db, t.id)
        assert first.body == f"> Ana (/forum/p/{p.id}):\n> We learnt it the hard way.\n> Wood is gathered in summer.\n\nAnd the hay!"
        shown = _post(guest.get(at).text, first.id)
        assert f'<p class="forum-q-who"><a href="/forum/p/{p.id}">Ana</a></p><p class="forum-q-words">We learnt it' in shown and '<blockquote class="forum-q forum-tone-' in shown and "&gt;" not in shown
        # a third one, who follows nothing here, is told that he was quoted: and a quote is not quoted again
        vlad.post(f"/forum/t/{t.id}/reply", data={"body": "Hay, yes", "quote": str(first.id)}, headers=csrf(vlad))
        assert forum.newest_post(db, t.id).body == f"> Ion (/forum/p/{first.id}):\n> And the hay!\n\nHay, yes"
        assert _kinds(db, ion.uid) == ["quote"]


def test_the_words_chosen_are_quoted_when_they_are_the_post_s(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app)
        ana, ion, _v = _three(app)
        t, p, _at = _topic(app, ana)
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "How much?", "quote": str(p.id), "quoted": "Wood is  gathered"}, headers=csrf(ion))
        assert forum.newest_post(db, t.id).body.split("\n")[1] == "> Wood is  gathered"
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "Ha", "quote": str(p.id), "quoted": "I am a thief"}, headers=csrf(ion))
        assert "thief" not in forum.newest_post(db, t.id).body  # nobody is made to say what they did not
        long = forum.reply(db, t.id, ana.uid, "word " * 500)
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "Long", "quote": str(long.id)}, headers=csrf(ion))
        assert len(forum.newest_post(db, t.id).body) < 400


def test_what_cannot_be_answered(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app)
        ana, ion, vlad = _three(app)
        _blocks(app, {ion.uid: [vlad.uid]})
        t, p, at = _topic(app, ana)
        hidden, theirs = forum.reply(db, t.id, ana.uid, "bad"), forum.reply(db, t.id, vlad.uid, "mine")
        forum.hide_post(db, hidden.id)
        other, elsewhere = forum.start_topic(db, forum.ensure_board(db, "Other"), ana.uid, "Other", "another topic")
        n = len(forum.posts(db, t.id, page=1, per_page=50)[0])
        for quote, why in ((hidden.id, "no longer exists"), (elsewhere.id, "no longer exists"), (99999, "no longer exists"), (theirs.id, "You blocked")):
            r = ion.post(f"/forum/t/{t.id}/reply", data={"body": "kept words", "quote": str(quote)}, headers={**csrf(ion), **HX})
            assert why in r.text and "kept words" in r.text and 'name="quote" value=""' in r.text  # the words stay in the box
            assert f'name="quote" value="{quote}"' not in ion.get(f"{at}?answer={quote}").text
        r = ion.post(f"/forum/t/{t.id}/reply", data={"body": "  ", "quote": str(p.id)}, headers={**csrf(ion), **HX})
        assert "Write something first" in r.text and f'name="quote" value="{p.id}"' in r.text  # a quote alone is no answer
        moderation.mute(db, ion.uid, 1, None)
        r = ion.post(f"/forum/t/{t.id}/reply", data={"body": "x", "quote": str(p.id)}, headers={**csrf(ion), **HX})
        assert "has kept you from writing" in r.text
        assert len(forum.posts(db, t.id, page=1, per_page=50)[0]) == n


def test_a_quote_says_what_its_reader_may_see(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        _open(app)
        ana, ion, vlad = _three(app)
        blocked = {}
        _blocks(app, blocked)
        t, p, at = _topic(app, ana, "A secret of mine")
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "Really", "quote": str(p.id)}, headers=csrf(ion))
        q = forum.newest_post(db, t.id)
        blocked[vlad.uid] = [ana.uid]
        piece = _post(vlad.get(at).text, q.id)
        assert "A post from someone you blocked" in piece and "secret" not in piece and "Ana" not in piece and "Really" in piece
        assert "secret" in _post(guest.get(at).text, q.id)  # the others see it as before
        said = vlad.get(f"/forum/api/t/{t.id}").json()["posts"][-1]["html"]
        assert "blocked" in said and "secret" not in said
        forum.hide_post(db, p.id)
        piece = _post(guest.get(at).text, q.id)
        assert "This post is no longer here" in piece and "secret" not in piece and "Ana" not in piece
        # one written by hand of a post elsewhere says nothing of it either
        _o, elsewhere = forum.start_topic(db, forum.ensure_board(db, "Other"), ana.uid, "Other", "x")
        forged = forum.reply(db, t.id, ion.uid, f"> Ana (/forum/p/{elsewhere.id}):\n> I am a thief\n\nsee")
        assert "thief" not in _post(guest.get(at).text, forged.id)


def test_the_quote_of_the_editor_s_posts(app, monkeypatch):  # noqa: F811
    """Where the application has the editor, the quote is the HTML it writes."""
    db = _db(app)
    app.state.nest._lookups.setdefault("editor.clean", []).append(("test", lambda body: body))  # noqa: SLF001
    with TestClient(app):
        _open(app)
        ana, ion, _v = _three(app)
        t, p, _at = _topic(app, ana, "a <b>bold</b> word")
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "<p>yes</p>", "quote": str(p.id)}, headers=csrf(ion))
        body = forum.newest_post(db, t.id).body
        assert body == f'<blockquote><p><a href="/forum/p/{p.id}">Ana</a> wrote:</p><p>a &lt;b&gt;bold&lt;/b&gt; word</p></blockquote><p>yes</p>'


# --- a post that comes live ----------------------------------------------------------------------


def test_a_post_that_comes_live_is_asked_for_by_each_page(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        _open(app)
        ana, ion, vlad = _three(app)
        _blocks(app, {vlad.uid: [ion.uid]})
        t, _p, at = _topic(app, ana)
        heard = _heard(app)
        r = ion.post(f"/forum/t/{t.id}/reply", data={"body": "Fresh words", "here": "1"}, headers={**csrf(ion), **HX})
        p = forum.newest_post(db, t.id)
        ((topic, event, data),) = heard
        assert (topic, event) == (f"forum.topic.{t.id}", "post") and "Fresh words" not in data and "Ion" not in data
        assert f'id="post-{p.id}"' in data and f'hx-get="/forum/p/{p.id}/shown"' in data
        # the writer has it at once, with its buttons, and the way to it
        assert "Fresh words" in r.text and f'/forum/p/{p.id}/edit' in r.text and f'data-post="{p.id}">See your post' in r.text
        # each reader as themselves
        theirs = ana.get(f"/forum/p/{p.id}/shown").text
        assert f"?answer={p.id}#reply" in theirs and f"/forum/p/{p.id}/report" in theirs and "/edit" not in theirs and "#2</a>" in theirs
        assert 'name="csrf_token"' in theirs
        assert "forum-blocked" in vlad.get(f"/forum/p/{p.id}/shown").text
        seen = guest.get(f"/forum/p/{p.id}/shown")
        assert "Fresh words" in seen.text and "<form" not in seen.text and "?answer=" not in seen.text
        assert seen.headers["cache-control"] == "no-store"
        # on a page that is not the last, only the way to it
        r = ion.post(f"/forum/t/{t.id}/reply", data={"body": "Later words"}, headers={**csrf(ion), **HX})
        assert "Later words" not in r.text and "See your post" in r.text
        forum.hide_post(db, p.id)
        assert ana.get(f"/forum/p/{p.id}/shown").status_code == 404
        assert ana.get("/forum/p/99999/shown").status_code == 404
        # what an edit gives back is the whole post too
        mine = forum.newest_post(db, t.id)
        r = ion.post(f"/forum/p/{mine.id}/edit", data={"body": "Better words"}, headers={**csrf(ion), **HX})
        assert "Better words" in r.text and "corrected" in r.text and f"/forum/p/{mine.id}/edit" in r.text and "#2</a>" in r.text


def test_a_private_board_s_posts_are_nobody_else_s(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        _open(app, signs="like")
        ana, ion, _v = _three(app)
        made = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "The council"})
        app.members["read"] |= {ana.uid}
        t, p = forum.start_topic(db, forum.board(db, made["slug"]), ana.uid, "Closed", "only ours")
        for who in (guest, ion):
            for path in (f"/forum/p/{p.id}/shown", f"/forum/p/{p.id}/signs", f"/forum/t/{t.id}/{t.slug}?answer={p.id}"):
                assert who.get(path).status_code == 404, path
        assert ana.get(f"/forum/p/{p.id}/shown").status_code == 200


def test_the_page_of_the_post_one_answers(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app, posts_per_page=2)
        ana, ion, _v = _three(app)
        t, _p, at = _topic(app, ana)
        ids = [forum.reply(db, t.id, ana.uid, f"number {i}").id for i in range(5)]
        page = ion.get(f"{at}?answer={ids[1]}").text
        assert "number 1" in page and "number 4" not in page and f'name="quote" value="{ids[1]}"' in page


# --- whom one blocked ----------------------------------------------------------------------------


def test_a_blocked_member_s_posts_are_folded_and_give_no_notice(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app)
        ana, ion, vlad = _three(app)
        blocked = {ana.uid: [ion.uid]}
        _blocks(app, blocked)
        t, p, at = _topic(app, ana)
        notify.follow_topic(db, ana.uid, t.id, True)
        for body in ("@Ana look", "again"):
            ion.post(f"/forum/t/{t.id}/reply", data={"body": body, "quote": str(p.id)}, headers=csrf(ion))
        assert _kinds(db, ana.uid) == []  # named, quoted, answered: told of none
        q = forum.newest_post(db, t.id)
        piece = _post(ana.get(at).text, q.id)
        fold, rest = piece.split("</summary>", 1)
        assert "A post from someone you blocked" in fold and "Ion" not in fold and "again" in rest and "?answer=" not in rest
        assert "forum-blocked" not in _post(vlad.get(at).text, q.id) and "forum-blocked" not in _post(ion.get(at).text, q.id)  # told to nobody
        # what they did before one blocked them is not told any more, nor counted
        vlad.post(f"/forum/t/{t.id}/reply", data={"body": "@Ana hello"}, headers=csrf(vlad))
        assert notify.unread_count(db, ana.uid) == 1 and "Vlad" in ana.get("/forum/notices").text
        blocked[ana.uid] = [ion.uid, vlad.uid]
        assert "Vlad" not in ana.get("/forum/notices").text and notify.unread_count(db, ana.uid, blocked=[vlad.uid]) == 0


# --- named by an edit ----------------------------------------------------------------------------


def test_a_name_added_by_an_edit_tells_once(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app)
        ana, ion, vlad = _three(app)
        mod = signed_in(app, "mod@example.org", roles=("moderator",), name="Mod")
        t, p, _at = _topic(app, ana)
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "hm"}, headers=csrf(ion))
        q = forum.newest_post(db, t.id)
        for body in ("hm @Vlad", "hm @Vlad and more", "hm", "hm @Vlad"):
            assert ion.post(f"/forum/p/{q.id}/edit", data={"body": body}, headers=csrf(ion), follow_redirects=False).status_code == 303
        assert _kinds(db, vlad.uid) == ["mention"]
        ion.post(f"/forum/p/{q.id}/edit", data={"body": f"hm @Ion\n> Ana (/forum/p/{p.id}):\n> ask @Mod"}, headers=csrf(ion))
        assert _kinds(db, ion.uid) == [] and _kinds(db, mod.uid) == []  # not oneself, nor whom another's words name
        mod.post(f"/forum/p/{q.id}/edit", data={"body": "hm @Ana"}, headers=csrf(mod))
        assert _kinds(db, ana.uid) == []  # it would say that Ion named her
        # told of the post already: one notice, for the stronger reason, new again
        notify.follow_topic(db, ana.uid, t.id, True)
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "well"}, headers=csrf(ion))
        notify.mark_read(db, ana.uid)
        ion.post(f"/forum/p/{forum.newest_post(db, t.id).id}/edit", data={"body": "well @Ana"}, headers=csrf(ion))
        assert _kinds(db, ana.uid) == ["mention"] and notify.unread_count(db, ana.uid) == 1


# --- a topic on another module's page ------------------------------------------------------------


def test_a_topic_on_another_module_s_page_is_answered_there(app):  # noqa: F811
    db = _db(app)
    app.state.nest._lookups.setdefault("forum.home", []).append(("test", lambda ask: "/mine/1" if ask["owner"] == "mine" else None))  # noqa: SLF001
    with TestClient(app):
        _open(app, signs="like thanks")
        ana, ion, _v = _three(app)
        b = talk.board(db, "ideas", "Ideas", owner="mine")
        t = talk.open_one(app.state.nest, b, "A mill", "by the river", author_id=ana.uid)
        (opening,), _n = forum.posts(db, t.id, page=1, per_page=5)
        r = ion.get(f"/forum/t/{t.id}?answer={opening.id}", follow_redirects=False)
        assert r.headers["location"] == f"/mine/1?answer={opening.id}"
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "Good", "quote": str(opening.id)}, headers=csrf(ion))
        assert "by the river" in forum.newest_post(db, t.id).body
        assert ion.post(f"/forum/p/{opening.id}/sign", data={"sign": "like"}, headers=csrf(ion)).status_code == 404  # its own page asks for support


# --- as before -----------------------------------------------------------------------------------


def test_nothing_of_it_unless_asked_for(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app, answers=False)
        ana, ion, vlad = _three(app)
        t, p, at = _topic(app, ana)
        heard = _heard(app)
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "as typed", "quote": str(p.id)}, headers=csrf(ion))
        q = forum.newest_post(db, t.id)
        assert q.body == "as typed" and "as typed" in heard[0][2]
        page = ion.get(f"{at}?answer={p.id}").text
        assert "forum-answer" not in page and "forum-more" not in page and "forum-quote" in page and 'class="forum-thanks"' in page
        assert ion.get(f"/forum/p/{q.id}/shown").status_code == 404 and ion.get(f"/forum/p/{q.id}/signs").status_code == 404
        assert ion.post(f"/forum/p/{p.id}/sign", data={"sign": "like"}, headers=csrf(ion)).status_code == 404
        ion.post(f"/forum/p/{q.id}/edit", data={"body": "> Ana (/forum/p/1):\n> x\n\n@Vlad"}, headers=csrf(ion))
        assert _kinds(db, vlad.uid) == [] and "blockquote" not in ion.get(at).text
