"""The signs under a forum post (the setting ``signs``): one a member, never under one's own; numbers for whoever reads, names for
the accounts among them, both without those the reader blocked; the older thanks a number for good; support apart."""

import pytest
from fastapi.testclient import TestClient
from nest_forum import community, leaving, moderation, signs
from nest_forum import service as forum
from nest_forum.models import UNNAMED, Post, Thanks
from nest_forum.service import ForumError
from test_forum_answers import HX, _blocks, _db, _open, _post, _three, _topic
from test_forum_messages import csrf
from test_forum_scopes import app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]

FIVE = "like thanks laugh bravo wonder"


def _put(c, post_id, sign, **more):
    return c.post(f"/forum/p/{post_id}/sign", data={"sign": sign}, headers={**csrf(c), **more}, follow_redirects=False)


def _rows(db, post_id):
    with db.session() as s:
        return {t.user_id: t.sign for t in s.query(Thanks).filter(Thanks.post_id == post_id)}


def _second(app, ana):  # noqa: F811
    """A topic, and a post of its writer that is not their first."""
    t, _p, at = _topic(app, ana)
    return t, forum.reply(_db(app), t.id, ana.uid, "and another thing"), at


def test_the_setting_names_those_there_are():
    assert signs.offered("") == () and signs.offered(None) == ()
    assert signs.offered("like, thanks  LAUGH dislike like") == ("like", "thanks", "laugh")
    assert set(signs.NAMES) == set(FIVE.split())


@pytest.mark.parametrize("answers", [False, True])
def test_one_sign_a_member_changed_and_taken_back(app, answers):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        _open(app, signs=FIVE, answers=answers)
        ana, ion, vlad = _three(app)
        _t, p, at = _second(app, ana)
        assert _put(ion, p.id, "laugh").headers["location"] == f"/forum/p/{p.id}"  # (without a script: back to the post)
        assert _rows(db, p.id) == {ion.uid: "laugh"}
        r = _put(ion, p.id, "wonder", **HX)
        assert _rows(db, p.id) == {ion.uid: "wonder"} and f'id="signs-{p.id}"' in r.text and "<html" not in r.text
        assert 'value="wonder" aria-pressed="true"' in r.text and 'value="laugh" aria-pressed="false"' in r.text
        _put(vlad, p.id, "wonder")
        mine = _post(ion.get(at).text, p.id)
        assert 'class="forum-sign on"' in mine and '<span class="forum-sign-n">2</span>' in mine and "forum-thanks" not in mine
        # a visitor: the number, nothing to press, no way to the names
        theirs = _post(guest.get(at).text, p.id)
        assert '<span class="forum-sign-n">2</span>' in theirs and 'name="sign"' not in theirs and "/signs" not in theirs
        _put(ion, p.id, "wonder")  # the same again takes it back
        assert _rows(db, p.id) == {vlad.uid: "wonder"}
        own = _post(ana.get(at).text, p.id)
        assert '<span class="forum-sign-n">1</span>' in own and 'name="sign"' not in own  # one's own: seen, not pressed


def test_what_is_refused(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        _open(app, signs="like laugh")
        ana, ion, _v = _three(app)
        t, p, _at = _second(app, ana)
        assert _put(ana, p.id, "like").status_code == 400  # not one's own
        assert _put(ion, p.id, "wonder").status_code == 400  # not offered here
        assert _put(ion, p.id, "old").status_code == 400
        assert ion.post(f"/forum/p/{p.id}/sign", data={"sign": "like"}).status_code == 403  # no token
        guest.get("/healthz")
        assert guest.post(f"/forum/p/{p.id}/sign", data={"sign": "like"}, headers=csrf(guest), follow_redirects=False).status_code != 200
        moderation.mute(db, ion.uid, 1, None)
        assert _put(ion, p.id, "like").status_code == 400
        assert 'name="sign"' not in ion.get(f"/forum/t/{t.id}/{t.slug}").text  # and nothing to press is shown
        moderation.unmute(db, ion.uid)
        forum.hide_post(db, p.id)
        assert _put(ion, p.id, "like").status_code == 404 and ion.get(f"/forum/p/{p.id}/signs").status_code == 404
        assert _rows(db, p.id) == {}


def test_under_a_first_post_only_the_kind_ones(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app, signs=FIVE)
        ana, ion, _v = _three(app)
        _t, p, at = _topic(app, ana)
        page = _post(ion.get(at).text, p.id)
        assert 'value="bravo"' in page and 'value="laugh"' not in page and 'value="wonder"' not in page
        assert _put(ion, p.id, "laugh").status_code == 400 and _put(ion, p.id, "bravo").status_code == 303
        assert _rows(db, p.id) == {ion.uid: "bravo"}


def test_so_many_a_minute(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app, signs=FIVE, signs_per_minute=3)
        ana, ion, _v = _three(app)
        _t, p, _at = _second(app, ana)
        for sign in ("like", "laugh", "like"):
            assert _put(ion, p.id, sign).status_code == 303
        assert _put(ion, p.id, "bravo").status_code == 400 and _rows(db, p.id) == {ion.uid: "like"}
        r = _put(ion, p.id, "bravo", **HX)
        assert r.status_code == 200 and "Slow down a little" in r.text  # said under the post


def test_whose_they_are(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        _open(app, signs=FIVE)
        ana, ion, vlad = _three(app)
        blocked = {}
        _blocks(app, blocked)
        _t, p, at = _second(app, ana)
        community.thank(db, p.id, signed_in(app, "old@example.org", name="Oldone").uid)  # as before there were signs
        _put(ion, p.id, "laugh")
        _put(vlad, p.id, "like")
        assert guest.get(f"/forum/p/{p.id}/signs").status_code == 404
        page = ana.get(f"/forum/p/{p.id}/signs").text
        assert "Ion" in page and "Vlad" in page and page.index("Vlad") < page.index("Ion")  # those of a kind together
        assert "Oldone" not in page and "and 1 from before" in page  # a number for good
        assert "and 1 from before" in _post(guest.get(at).text, p.id)
        assert "<html" not in ana.get(f"/forum/p/{p.id}/signs", headers=HX).text
        # one the reader blocked is neither named nor counted; the others see no difference
        blocked[ana.uid] = [ion.uid]
        assert "Ion" not in ana.get(f"/forum/p/{p.id}/signs").text and "Ion" in vlad.get(f"/forum/p/{p.id}/signs").text
        assert 'title="I laughed"' not in _post(ana.get(at).text, p.id) and 'title="I laughed"' in _post(vlad.get(at).text, p.id)
        # nobody's total is told
        assert "thanked" not in vlad.get(f"/forum/u/{ana.uid}").text
        app.state.nest.settings.set("forum.signs", "")
        assert "thanked 3 times" in vlad.get(f"/forum/u/{ana.uid}").text


def test_support_is_a_number_and_no_sign(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app, signs=FIVE)
        ana, ion, vlad = _three(app)
        b = forum.ensure_board(db, "Ideas")
        forum.start_topic(db, b, ana.uid, "Before", "x")
        t, p = forum.start_topic(db, b, ana.uid, "A mill", "by the river")
        _put(ion, p.id, "wonder")
        b = forum.ensure_board(db, "Ideas", support=True)  # from now on its topics gather supporters
        assert community.supporters(db, [t.id], ion.uid) == ({}, set())  # wondering was no vote
        assert forum.topics(db, b.id, page=1, per_page=5, by_support=True)[0]
        at = f"/forum/t/{t.id}/{t.slug}"
        assert f'id="signs-{p.id}"' not in vlad.get(at).text
        assert _put(vlad, p.id, "like").status_code == 404 and vlad.get(f"/forum/p/{p.id}/signs").status_code == 404
        for who in (ion, vlad):
            who.post(f"/forum/t/{t.id}/support", data={"on": "1"}, headers=csrf(who))
        assert community.supporters(db, [t.id], ion.uid) == ({t.id: 2}, {t.id})
        assert set(_rows(db, p.id).values()) == {UNNAMED}  # and stays without names, whatever the board becomes
        ion.post(f"/forum/t/{t.id}/support", data={"on": "0"}, headers=csrf(ion))
        ion.post(f"/forum/t/{t.id}/support", data={"on": "0"}, headers=csrf(ion))
        assert community.supporters(db, [t.id])[0] == {t.id: 1}
        # another topic's signs are no votes when it is merged here
        other, q = forum.start_topic(db, forum.ensure_board(db, "General"), vlad.uid, "Other", "y")
        signs.put(db, q.id, ion.uid, "like", signs.offered(FIVE))
        moderation.merge(db, other.id, t.id)
        assert community.supporters(db, [t.id])[0] == {t.id: 1}


def test_an_old_page_s_thanks_are_a_sign_now(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app, signs=FIVE)
        ana, ion, _v = _three(app)
        _t, p, _at = _second(app, ana)
        ion.post(f"/forum/p/{p.id}/thanks", headers=csrf(ion))
        assert _rows(db, p.id) == {ion.uid: "thanks"}
        assert ion.post(f"/forum/api/p/{p.id}/thanks", json={}, headers=csrf(ion)).json() == {"thanked": False, "thanks": 0}
        app.state.nest.settings.set("forum.signs", "")  # without signs no name is shown: none is kept for later
        ion.post(f"/forum/p/{p.id}/thanks", headers=csrf(ion))
        assert _rows(db, p.id) == {ion.uid: UNNAMED}


def test_an_account_joined_copied_and_gone(app):  # noqa: F811
    from nest_auth import join_accounts

    db = _db(app)
    with TestClient(app):
        _open(app, signs=FIVE)
        ana, ion, vlad = _three(app)
        t, p, _at = _second(app, ana)
        q = forum.reply(db, t.id, vlad.uid, "a word")
        five = signs.offered(FIVE)
        signs.put(db, p.id, ion.uid, "laugh", five)
        signs.put(db, p.id, vlad.uid, "bravo", five)
        signs.put(db, q.id, ion.uid, "like", five)
        assert [x["sign"] for x in leaving.copy(db, ion.uid)["signs"]] == ["laugh", "like"]
        join_accounts(app.state.nest, db, ion.uid, vlad.uid)
        assert _rows(db, p.id) == {vlad.uid: "bravo"} and _rows(db, q.id) == {}  # one a member; none under one's own
        leaving.gone(db, vlad.uid)
        assert _rows(db, p.id) == {}


def test_two_presses_at_once(app, monkeypatch):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        _open(app)
        ana, ion, _v = _three(app)
        _t, p, _at = _second(app, ana)
        five, real = signs.offered(FIVE), signs._put  # noqa: SLF001
        calls = []

        def late(db_, post_id, user_id, sign, known, again=True):
            if not calls:
                calls.append(1)
                with db.session() as s, s.begin():  # the other press, in between
                    s.add(Thanks(post_id=post_id, user_id=user_id, sign="like"))
                from sqlalchemy.exc import IntegrityError

                raise IntegrityError("", {}, Exception())
            return real(db_, post_id, user_id, sign, known, again)

        monkeypatch.setattr(signs, "_put", late)
        assert signs.put(db, p.id, ion.uid, "like", five) == "like" and _rows(db, p.id) == {ion.uid: "like"}
        with pytest.raises(ForumError):
            signs.put(db, p.id, ana.uid, "like", five)


def test_the_thanks_from_before_have_no_name(tmp_path):
    """The migration: what was thanked until then is marked, on the databases there are."""
    import importlib.util
    from pathlib import Path

    import nest_forum
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = Path(nest_forum.__file__).parent / "migrations/versions/0013_forum_signs.py"
    spec = importlib.util.spec_from_file_location("forum_0013", path)
    step = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(step)
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'x.db'}")
    with engine.begin() as c:
        c.execute(sa.text("CREATE TABLE forum_thanks (post_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY (post_id, user_id))"))
        c.execute(sa.text("INSERT INTO forum_thanks VALUES (1, 2), (1, 3)"))
        with Operations.context(MigrationContext.configure(c)):
            step.upgrade()
            assert [r[0] for r in c.execute(sa.text("SELECT sign FROM forum_thanks"))] == [UNNAMED, UNNAMED]
            c.execute(sa.text("INSERT INTO forum_thanks (post_id, user_id) VALUES (2, 2)"))
            assert c.execute(sa.text("SELECT sign FROM forum_thanks WHERE post_id = 2")).scalar() == "thanks"
            step.downgrade()
            assert c.execute(sa.text("SELECT count(*) FROM forum_thanks")).scalar() == 3
    assert Post.__tablename__ == "forum_post"
