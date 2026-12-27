"""Words put in another's mouth, and what a reader must not learn from a quote, the bell, a sign or a name."""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from nest_forum import finding, joining, moderation, notify, quoting, signs
from nest_forum import service as forum
from nest_forum.models import Notice, Thanks, utcnow
from sqlalchemy import select, update
from test_forum_answers import HX, _blocks, _db, _open, _post, _three, _topic
from test_forum_bell import _count, _rows, _text
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture
from test_forum_signs import FIVE, _put, _second
from test_forum_signs import _rows as _signed

__all__ = ["app"]


def _say(app, c, t, body, **more):  # noqa: F811
    """A reply; its number."""
    assert c.post(f"/forum/t/{t.id}/reply", data={"body": body, **more}, headers=csrf(c)).status_code == 200
    return forum.newest_post(_db(app), t.id).id


def _words(c, at, post_id):
    """The words shown as quoted in a post."""
    return re.findall(r'class="forum-q-words">(.*?)</p>', _post(c.get(at).text, post_id), re.S)


# --- quotes ----------------------------------------------------------------------------------------


def test_a_quote_typed_by_hand_of_what_was_never_said_is_plain_text(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app)
        t, p, at = _topic(app, ana)
        made_up = f"> Ana (/forum/p/{p.id}):\n> I take the wood at night.\n\nDid you hear?"
        q = _say(app, ion, t, made_up)
        assert _words(vlad, at, q) == []
        shown = _post(vlad.get(at).text, q)
        assert f"&gt; Ana (/forum/p/{p.id}):<br>&gt; I take the wood at night." in shown and "<blockquote" not in shown.split("post-body")[1]
        assert "forum-q" not in ion.get(f"/forum/api/t/{t.id}").json()["posts"][1]["html"]
        # nor by an edit, nor by pieces of what they did say
        ion.post(f"/forum/p/{q}/edit", data={"body": f"> Ana (/forum/p/{p.id}):\n> We learnt it in summer.\n\nx"}, headers=csrf(ion))
        assert _words(vlad, at, q) == []
        # what is really theirs is a quote, also typed by hand, or cut shorter
        ion.post(f"/forum/p/{q}/edit", data={"body": f"> Ana (/forum/p/{p.id}):\n> Wood is gathered\n\nx"}, headers=csrf(ion))
        assert _words(vlad, at, q) == ["Wood is gathered"]
        moderation.report(_db(app), q, vlad.uid, "")
        forum.edit(_db(app), q, made_up, ion.uid)
        page = signed_in(app, "mod@example.org", roles=("moderator",), name="Mod").get("/forum/reports").text
        assert "I take the wood" in page and "forum-q" not in page, "nor is a moderator led by it"


def test_a_line_that_looks_like_a_quote_stays_its_writer_s_when_quoted(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app)
        t, p, at = _topic(app, ana)
        trap = _say(app, ion, t, f"Look:\nAna (/forum/p/{p.id}):\nI burn the mills.")
        q = _say(app, vlad, t, "What do you mean?", quote=str(trap))
        assert _words(ana, at, q) == [f"Look:<br> Ana (/forum/p/{p.id}):<br>I burn the mills."]
        assert _post(ana.get(at).text, q).count("<blockquote") == 1 and ">Ion</a>" in _post(ana.get(at).text, q).split("<blockquote")[1]


@pytest.mark.parametrize("body", ["one\n\n\ntwo  \n> three\nda :) <3 (vezi:)", "> x\n\n> y", "cuvânt " * 90, "a" * 700, "🙂", "x…", "1\r\n2\r\n\r\n3"])
def test_what_the_server_quotes_is_always_a_quote(app, body):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app, smileys=True)
        t, p, at = _topic(app, ana, body)
        q = _say(app, ion, t, "da", quote=str(p.id))
        assert len(_words(ion, at, q)) == 1, _post(ion.get(at).text, q)


def test_words_corrected_since_stay_quoted_and_older_ones_are_not_told_by_a_guess(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app)
        t, p, at = _topic(app, ana, "My street is Oak 7.")
        early = _say(app, ion, t, "I see", quote=str(p.id))
        for body in ("I took the street out.", "Nothing here."):
            ana.post(f"/forum/p/{p.id}/edit", data={"body": body}, headers=csrf(ana))
        assert _words(vlad, at, early) == ["My street is Oak 7."], "it was so when it was answered"
        late = _say(app, vlad, t, f"> Ana (/forum/p/{p.id}):\n> took the street out\n\nwas it so?")
        assert _words(ion, at, late) == [], "whether a post once said something is not told to who guesses"


# --- places left, people blocked, accounts joined ------------------------------------------------------


def test_signs_on_a_board_one_left_are_not_told(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app, signs=FIVE)
        db = _db(app)
        app.members["read"] |= {ana.uid, ion.uid}
        _t, p = forum.start_topic(db, forum.ensure_board(db, "Sfat", scope=SCOPE), ana.uid, "T", "x")
        signs.put(db, p.id, ion.uid, "like", FIVE.split())
        with db.session() as s, s.begin():
            s.execute(update(Thanks).values(at=utcnow() - timedelta(days=1)))
        assert [r["kind"] for r in _rows(app, ana)] == ["forum.signs"]
        app.members["read"].clear()
        assert _rows(app, ana) == [], "nothing else was told from there, and the line would lead nowhere"


def test_the_daily_mail_says_nothing_of_a_board_one_left(app, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from nest_forum import jobs

    from nest import mail

    sent = []
    monkeypatch.setattr(mail, "send", lambda to, _subject, text: sent.append((to, text)) or True)
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app)
        db = _db(app)
        app.members["read"] |= {ana.uid, ion.uid}
        app.members["post"] |= {ion.uid}
        t, _p = forum.start_topic(db, forum.ensure_board(db, "Sfat", scope=SCOPE), ion.uid, "The secret well", "x")
        notify.follow_topic(db, ana.uid, t.id)
        notify.save_prefs(db, ana.uid, auto_follow=True, email_daily=True)
        _say(app, ion, t, "news")
        app.members["read"].clear()
        jobs.daily(SimpleNamespace(host=app.state.nest.module_state["forum"]["host"]))
        assert sent == []
        app.members["read"] |= {ana.uid}
        jobs.daily(SimpleNamespace(host=app.state.nest.module_state["forum"]["host"]))
        assert len(sent) == 1 and "The secret well" in sent[0][1]


def test_the_notices_of_a_board_of_characters_name_the_characters(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app)
        app.state.nest._lookups.setdefault("people.label", []).append(("test", lambda _uid: "Voinea"))  # noqa: SLF001
        db = _db(app)
        app.members["read"] |= {ana.uid, ion.uid}
        app.members["post"] |= {ion.uid}
        t, _p = forum.start_topic(db, forum.ensure_board(db, "Sfat", scope=SCOPE), ana.uid, "T", "x")
        notify.follow_topic(db, ana.uid, t.id)
        _say(app, ion, t, "news")
        page = ana.get("/forum/notices").text
        assert "<strong>Voinea</strong>" in page and "Ion" not in page
        assert _text(_rows(app, ana)[0]).startswith("Voinea ")


def test_two_accounts_made_one_are_told_once_of_a_post(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app)
        db = _db(app)
        t, _p, _at = _topic(app, vlad)
        for c in (ana, ion):
            notify.follow_topic(db, c.uid, t.id)
        _say(app, vlad, t, "What do you say, @Ion?")
        with db.session() as s, s.begin():
            joining.join({"s": s, "old": ion.uid, "new": ana.uid}, db)
        assert [r["kind"] for r in _rows(app, ana)] == ["forum.mention"] and _count(app, ana) == 1
        with db.session() as s:
            assert len(s.scalars(select(Notice).where(Notice.user_id == ana.uid)).all()) == 1


def test_neither_side_of_a_block_learns_of_it_from_an_answer(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, mentions=True)
        t, p, at = _topic(app, ana)
        _blocks(app, {ana.uid: [ion.uid]})
        q = _say(app, ion, t, "@Ana, is it so?", quote=str(p.id))
        assert (_count(app, ana), _rows(app, ana)) == (0, [])
        for c in (ion, vlad):  # marked and quoted as any other
            shown = _post(c.get(at).text, q)
            assert '<bdi class="forum-named">@Ana</bdi>' in shown and "forum-q-words" in shown
        r = _say(app, vlad, t, "I think so", quote=str(q))
        assert "is it so" not in _post(ana.get(at).text, r) and "A post from someone you blocked" in _post(ana.get(at).text, r)
        assert ana.get(f"{at}?answer={q}").text.count("is it so") == 1, "folded in its own place, and not over the box"


# --- signs -----------------------------------------------------------------------------------------


def test_one_kept_from_writing_may_take_their_sign_back_and_put_none(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app, signs=FIVE)
        ana, ion, _vlad = _three(app)
        _t, p, at = _second(app, ana)
        _put(ion, p.id, "like")
        moderation.mute(db, ion.uid, 1, None)
        shown = _post(ion.get(at).text, p.id)
        assert shown.count('name="sign"') == 1 and 'value="like" aria-pressed="true"' in shown, "theirs alone is a button"
        assert _put(ion, p.id, "bravo").status_code == 400 and _signed(db, p.id) == {ion.uid: "like"}
        assert "forum-sign-error" not in _put(ion, p.id, "like", **HX).text and _signed(db, p.id) == {}
        assert _put(ion, p.id, "like").status_code == 400 and _signed(db, p.id) == {}
        assert 'name="sign"' not in _post(ion.get(at).text, p.id)


def test_two_presses_at_once(app):  # noqa: F811
    """What another request does between the reading of a sign and its writing."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    db = _db(app)
    with TestClient(app):
        _open(app, signs=FIVE)
        ana, ion, _vlad = _three(app)
        _t, p, _at = _second(app, ana)
        for had, now in (("like", "bravo"), ("like", "like"), (None, "like")):
            with db.session() as s, s.begin():
                s.execute(Thanks.__table__.delete())
                if had:
                    s.add(Thanks(post_id=p.id, user_id=ion.uid, sign=had, at=utcnow()))
            once = []

            def between(session, _context, _instances, once=once, had=had):
                if not once:
                    once.append(1)
                    table = Thanks.__table__
                    session.connection().execute(table.delete() if had else table.insert().values(post_id=p.id, user_id=ion.uid, sign="wonder"))

            event.listen(Session, "before_flush", between)
            try:
                signs.put(db, p.id, ion.uid, now, FIVE.split())
            finally:
                event.remove(Session, "before_flush", between)
            assert once and _signed(db, p.id) in ({ion.uid: now}, {}), (had, now)


# --- excerpts --------------------------------------------------------------------------------------


def test_the_frame_round_the_post_one_was_led_to_is_the_answers_alone():
    from pathlib import Path

    import nest_forum

    css = (Path(nest_forum.__file__).parent / "static/forum.css").read_text(encoding="utf-8")
    assert ".post:target" not in css and ".forum-p:target" in css


def test_what_one_quotes_is_not_found_as_theirs(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app)
        t, p, _at = _topic(app, ana)
        _say(app, ion, t, "my own", quote=str(p.id))
        newest = forum.newest_post(_db(app), t.id)
        assert finding._cut(quoting.own_words(newest.body)) == "my own"  # noqa: SLF001
