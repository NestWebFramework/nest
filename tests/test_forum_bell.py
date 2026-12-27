"""What the forum tells the site's bell (bell.rows, bell.count, bell.seen; the shapes are in the README of meetings)."""

import shutil
from datetime import timedelta

import pytest
import test_forum_scopes
from fastapi.testclient import TestClient
from nest_auth import active_user, with_permissions
from nest_forum import community, notify, signs
from nest_forum import service as forum
from nest_forum.models import Notice, Thanks, utcnow
from sqlalchemy import event, select, update
from test_forum_answers import _blocks, _db, _open, _three, _topic
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]

KEYS = {"at", "kind", "parts", "href", "new", "where", "by", "quiet"}


@pytest.fixture
def romanian(tmp_path, monkeypatch):
    """The same application, in two languages."""
    root = shutil.copytree(test_forum_scopes.HELLO, tmp_path / "hello")
    said = (root / "module.yml").read_text(encoding="utf-8")
    (root / "module.yml").write_text(said.replace("  theme: base\n", "  theme: base\n  languages: [en, ro]\n", 1), encoding="utf-8")
    monkeypatch.setattr(test_forum_scopes, "HELLO", root)


def _user(app, c):  # noqa: F811
    return with_permissions(app, active_user(_db(app), c.uid))


def _rows(app, c, language="en", limit=30):  # noqa: F811
    (rows,) = app.state.nest.gather("bell.rows", {"user": _user(app, c), "language": language, "limit": limit, "memo": {}})
    assert all(set(r) == KEYS and all(set(x) == {"text", "as"} for x in r["parts"]) for r in rows)
    assert [r["at"] for r in rows] == sorted((r["at"] for r in rows), reverse=True)
    return rows


def _count(app, c):  # noqa: F811
    (n,) = app.state.nest.gather("bell.count", {"user": _user(app, c), "memo": {}})
    return n


def _see(app, c, at=None):  # noqa: F811
    assert app.state.nest.gather("bell.seen", {"user": _user(app, c), "at": at or utcnow()}) == []


def _text(row):
    return "".join(x["text"] for x in row["parts"])


def _reply(c, t, body, **more):
    return c.post(f"/forum/t/{t.id}/reply", data={"body": body, **more}, headers=csrf(c))


def test_a_row_for_each_thing_told_in_the_reader_s_language(romanian, app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, smileys=True)
        db = _db(app)
        notify.follow_topic(db, ana.uid, _topic(app, ana)[0].id)
        t = forum.topics(db, forum.ensure_board(db, "General").id, page=1, per_page=5)[0][0]
        opening = forum.posts(db, t.id, page=1, per_page=1)[0][0]
        _reply(ion, t, "Așa e")
        _reply(vlad, t, "Și eu zic :) la fel", quote=str(opening.id))
        _reply(ion, t, "Întreab-o pe @Ana <b>")
        rows = _rows(app, ana)
        assert [r["kind"] for r in rows] == ["forum.mention", "forum.quote", "forum.reply"]
        assert [_text(r) for r in rows] == ["Ion named you: “Întreab-o pe @Ana <b>”", "Vlad quoted you: “Și eu zic 🙂 la fel”", "Ion replied in The first winter"]
        assert rows[0]["parts"][0] == {"text": "Ion", "as": "who"} and {"text": "The first winter", "as": "title"} in rows[2]["parts"]
        assert [r["by"] for r in rows] == [ion.uid, vlad.uid, ion.uid] and all(r["where"] == "General" and r["new"] and not r["quiet"] for r in rows)
        assert ana.get(rows[0]["href"], follow_redirects=False).status_code == 303
        assert [_text(r) for r in _rows(app, ana, "ro")] == ["Ion te-a numit: „Întreab-o pe @Ana <b>”", "Vlad te-a citat: „Și eu zic 🙂 la fel”", "Ion a răspuns în The first winter"]
        assert _count(app, ana) == 3 and [r["kind"] for r in _rows(app, ana, limit=1)] == ["forum.mention"]
        notify.step_told(db, t.id, "forum:Closed", may_read=lambda _uid: True)
        (step, *_others) = _rows(app, ana)
        assert (step["kind"], _text(step), step["by"]) == ("forum.step", "The first winter: Closed", None)


def test_a_new_topic_on_a_board_one_follows(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        b = forum.ensure_board(_db(app), "General")
        notify.follow_board(_db(app), ana.uid, b.id)
        ion.post(f"/forum/{b.slug}/new", data={"title": "Hello", "body": "x"}, headers=csrf(ion))
        (row,) = _rows(app, ana)
        assert (row["kind"], row["parts"][-1]) == ("forum.topic", {"text": "Hello", "as": "title"})
        assert row["by"] is None, "the public boards show other names than the accounts': an icon would tell whose"


def test_what_is_hidden_gone_or_of_one_blocked_is_no_row_and_not_counted(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app)
        db = _db(app)
        t, _p, _at = _topic(app, ana)
        notify.follow_topic(db, ana.uid, t.id)
        for who, body in ((ion, "one"), (vlad, "two"), (ion, "three")):
            _reply(who, t, body)
        posts = [p for p in forum.posts(db, t.id, page=1, per_page=9)[0]][1:]
        assert _count(app, ana) == len(_rows(app, ana)) == 3
        forum.hide_post(db, posts[0].id, True)
        assert _count(app, ana) == len(_rows(app, ana)) == 2
        blocks = {}
        _blocks(app, blocks)
        blocks[ana.uid] = [vlad.uid]
        assert _count(app, ana) == len(_rows(app, ana)) == 1
        page = ana.get("/forum/notices").text
        assert page.count('class="unread"') == 1, "the forum's own page has the same ones"
        assert '<span class="badge new">1</span>' in page or ">1<" in page
        forum.moderate_topic(db, t.id, "hide")
        assert _count(app, ana) == len(_rows(app, ana)) == 0


def test_a_board_one_left_tells_nothing_more_and_shows_no_account(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app)
        db = _db(app)
        app.members["read"] |= {ana.uid, ion.uid}
        app.members["post"] |= {ana.uid, ion.uid}
        t, _p = forum.start_topic(db, forum.ensure_board(db, "Sfat", scope=SCOPE), ana.uid, "Secret", "x")
        notify.follow_topic(db, ana.uid, t.id)
        _reply(ion, t, "știi tu")
        (row,) = _rows(app, ana)
        assert row["by"] is None and _count(app, ana) == 1
        app.members["read"].discard(ana.uid)
        assert _rows(app, ana) == [] and _count(app, ana) == 0
        assert "Secret" not in ana.get("/forum/notices").text


def test_seen_in_the_bell_is_seen_on_the_forum_s_page_and_the_other_way_round(app):  # noqa: F811
    with TestClient(app):
        ana, ion, _vlad = _three(app)
        _open(app)
        db = _db(app)
        t, _p, at = _topic(app, ana)
        notify.follow_topic(db, ana.uid, t.id)
        _reply(ion, t, "one")
        asked = utcnow()
        _reply(ion, t, "two")
        _see(app, ana, asked)
        assert [r["new"] for r in _rows(app, ana)] == [True, False] and _count(app, ana) == 1, "what came after it was asked stays new"
        assert ana.get("/forum/notices").text.count('class="unread"') == 1
        _see(app, ana, utcnow() + timedelta(days=400))
        assert _count(app, ana) == 0 and 'class="unread"' not in ana.get("/forum/notices").text
        _reply(ion, t, "three")
        assert _count(app, ana) == 1, "one in the future counted as now"
        ana.post("/forum/notices", headers=csrf(ana))
        assert _count(app, ana) == 0 and not any(r["new"] for r in _rows(app, ana))
        _reply(ion, t, "four")
        ana.get(at)
        assert _count(app, ana) == 0, "read in the topic is read"


def test_yesterday_s_signs_are_one_quiet_row(romanian, app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, signs="like thanks bravo laugh")
        db = _db(app)
        t, p, _at = _topic(app, ana)
        q = forum.reply(db, t.id, ana.uid, "Alt mesaj")
        known = signs.NAMES
        signs.put(db, p.id, ion.uid, "like", known)
        assert _rows(app, ana) == [], "today's are told tomorrow"
        signs.put(db, p.id, vlad.uid, "bravo", known)
        signs.put(db, q.id, ion.uid, "laugh", known)
        with db.session() as s, s.begin():
            s.execute(update(Thanks).values(at=utcnow() - timedelta(days=1)))
        (row,) = _rows(app, ana)
        assert (row["kind"], _text(row), row["quiet"], row["new"], row["by"], row["where"]) == ("forum.signs", "3 reactions to your posts yesterday", True, False, None, "Forum")
        assert _text(_rows(app, ana, "ro")[0]) == "3 reacții la mesajele tale de ieri" and _count(app, ana) == 0
        assert _rows(app, ion) == []
        _blocks(app, {ana.uid: [ion.uid]})
        assert _text(_rows(app, ana)[0]) == "1 reaction to your posts yesterday"
        forum.hide_post(db, p.id, True)
        assert _rows(app, ana) == []
        forum.hide_post(db, p.id, False)
        app.state.nest.settings.set("forum.signs", "")
        assert _rows(app, ana) == [], "only with the signs on"


def test_when_a_sign_was_put_is_kept_of_the_signs_alone(app):  # noqa: F811
    with TestClient(app):
        ana, ion, vlad = _three(app)
        _open(app, signs="like")
        db = _db(app)
        t, p, _at = _topic(app, ana)
        q = forum.reply(db, t.id, ana.uid, "Alt mesaj")
        signs.put(db, p.id, ion.uid, "like", signs.NAMES)
        community.thank(db, q.id, vlad.uid)
        with db.session() as s:
            at = dict(s.execute(select(Thanks.user_id, Thanks.at)).all())
        assert at[ion.uid] is not None and at[vlad.uid] is None
        (mine,) = [x for x in app.state.nest.gather("account.export", ion.uid) if "supported" in x]
        assert mine["signs"][0]["at"].endswith("Z")


def test_many_notices_are_as_many_questions_as_one(app):  # noqa: F811
    with TestClient(app):
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        _open(app, signs="like")
        db = _db(app)
        boards = [forum.ensure_board(db, f"B{n}") for n in range(3)]
        topics = [forum.start_topic(db, b, ana.uid, f"T{n}", "x")[0] for n, b in enumerate(boards * 5)]
        asked = []
        event.listen(db.engine(), "before_cursor_execute", lambda *a: asked.append(a[2]))
        cost = []
        for upto in (1, 60):
            with db.session() as s, s.begin():
                for n in range(upto):
                    p = forum.reply(db, topics[n % len(topics)].id, ion.uid, f"r{n} @Ana")
                    s.add(Notice(user_id=ana.uid, kind="mention", post_id=p.id, actor_id=ion.uid, created_at=utcnow()))
            user = _user(app, ana)
            asked.clear()
            (rows,) = app.state.nest.gather("bell.rows", {"user": user, "language": "en", "limit": 30, "memo": {}})
            (n,) = app.state.nest.gather("bell.count", {"user": user, "memo": {}})
            cost.append(len(asked))
        assert len(rows) == 30 and n == 61
        assert cost[0] == cost[1] <= 10, asked
