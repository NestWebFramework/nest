"""The forum's moderation: reports and their queue, timed mutes, a board's own moderators,
announcements only moderators start, statuses, topics moved and merged, edits kept."""

from fastapi.testclient import TestClient
from nest_forum import moderation
from nest_forum import service as forum
from test_forum_messages import csrf
from test_forum_scopes import app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]


def _db(app):  # noqa: F811
    return app.state.nest.bindings.get("nest.db")


def test_a_post_reported_waits_for_the_moderators_who_hide_or_keep_it(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        mod = signed_in(app, "mod@example.org", roles=("moderator",), name="Mod")
        t, p = forum.start_topic(db, b, ana.uid, "Hello", "something rude")
        page = ion.get(f"/forum/t/{t.id}/{t.slug}").text
        assert "/report" in page
        assert f'action="/forum/p/{p.id}/report"' not in ana.get(f"/forum/t/{t.id}/{t.slug}").text  # not one's own
        ion.post(f"/forum/p/{p.id}/report", data={"reason": "rude"}, headers=csrf(ion))
        ion.post(f"/forum/p/{p.id}/report", data={"reason": "again"}, headers=csrf(ion))  # once per member
        assert not moderation.report(db, p.id, ana.uid)  # never one's own
        rows = moderation.open_reports(db)
        assert len(rows) == 1 and rows[0]["count"] == 1 and rows[0]["reasons"] == ["rude"]
        assert ion.get("/forum/reports").status_code == 403
        queue = mod.get("/forum/reports").text
        assert "something rude" in queue and "rude" in queue
        assert '<span class="badge">1</span>' in mod.get("/forum/").text  # the bar's count
        mod.post(f"/forum/p/{p.id}/hide", data={"hidden": "1", "back": "reports"}, headers=csrf(mod))
        assert moderation.open_reports(db) == [] and forum.post(db, p.id).hidden
        p2 = forum.reply(db, t.id, ana.uid, "fine words")
        ion.post(f"/forum/p/{p2.id}/report", data={}, headers=csrf(ion))
        mod.post(f"/forum/reports/{p2.id}/keep", headers=csrf(mod))
        assert moderation.open_reports(db) == [] and not forum.post(db, p2.id).hidden


def test_a_member_kept_from_writing_for_a_while(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        mod = signed_in(app, "mod@example.org", roles=("moderator",), name="Mod")
        t, p = forum.start_topic(db, b, ana.uid, "Hello", "first")
        assert mod.post(f"/forum/u/{ana.uid}/mute", data={"hours": "5", "post": p.id}, headers=csrf(mod)).status_code == 400  # not a choice
        mod.post(f"/forum/u/{ana.uid}/mute", data={"hours": "24", "post": p.id, "reason": "calm down"}, headers=csrf(mod))
        assert moderation.muted_until(db, ana.uid) is not None
        r = ana.post(f"/forum/t/{t.id}/reply", data={"body": "more"}, headers=csrf(ana))
        assert r.status_code == 400 and "kept you from writing" in r.text
        r = ana.post(f"/forum/{b.slug}/new", data={"title": "Again", "body": "x"}, headers=csrf(ana))
        assert r.status_code == 400
        assert ana.post(f"/forum/u/{mod.uid}/mute", data={"hours": "24", "post": p.id}, headers=csrf(ana)).status_code == 403
        mod.post(f"/forum/u/{ana.uid}/unmute", headers=csrf(mod))
        assert ana.post(f"/forum/t/{t.id}/reply", data={"body": "more"}, headers=csrf(ana)).status_code in (200, 303)


def test_a_board_s_own_moderator_moderates_it_and_no_other(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        mine = forum.ensure_board(db, "Propuneri")
        inner = forum.ensure_board(db, "Mici", slug="mici", parent=mine)
        other = forum.ensure_board(db, "Taverna")
        ana = signed_in(app, "ana@example.org", name="Ana")
        vlad = signed_in(app, "vlad@example.org", name="Vlad")
        moderation.add_moderator(db, mine.id, vlad.uid)
        t, _ = forum.start_topic(db, inner, ana.uid, "Idea", "x")
        u, _ = forum.start_topic(db, other, ana.uid, "Chat", "y")
        assert vlad.post(f"/forum/t/{t.id}/moderate", data={"action": "pin"}, headers=csrf(vlad)).status_code in (200, 303)
        assert forum.topic(db, t.id).pinned  # in a board within his
        assert vlad.post(f"/forum/t/{u.id}/moderate", data={"action": "pin"}, headers=csrf(vlad)).status_code == 403
        assert ana.post(f"/forum/t/{t.id}/moderate", data={"action": "lock"}, headers=csrf(ana)).status_code == 403
        p = forum.reply(db, u.id, ana.uid, "rude")
        moderation.report(db, p.id, vlad.uid)
        assert "rude" not in vlad.get("/forum/reports").text  # another board's report: not his


def test_announcements_statuses_moving_and_merging(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        news = forum.ensure_board(db, "Anunțuri")
        ideas = forum.ensure_board(db, "Propuneri")
        forum.update_board(db, news.id, title="Anunțuri", description="", staff_topics=True)
        forum.update_board(db, ideas.id, title="Propuneri", description="", statuses="Primită, În lucru, Făcută")
        ana = signed_in(app, "ana@example.org", name="Ana")
        mod = signed_in(app, "mod@example.org", roles=("moderator",), name="Mod")
        assert "/new" not in ana.get(f"/forum/{news.slug}/").text.split("forum-trail")[1].split("</h1>")[1][:400]
        assert ana.post(f"/forum/{news.slug}/new", data={"title": "Mine", "body": "x"}, headers=csrf(ana)).status_code == 403
        assert mod.post(f"/forum/{news.slug}/new", data={"title": "Lumea nouă", "body": "x"}, headers=csrf(mod)).status_code in (200, 303)
        t, _ = forum.start_topic(db, ideas, ana.uid, "Mori de vânt", "x")
        mod.post(f"/forum/t/{t.id}/status", data={"status": "În lucru"}, headers=csrf(mod))
        assert forum.topic(db, t.id).status == "În lucru"
        assert mod.post(f"/forum/t/{t.id}/status", data={"status": "Altceva"}, headers=csrf(mod)).status_code == 400
        board = ana.get(f"/forum/{ideas.slug}/?status=Făcută").text
        assert "Mori de vânt" not in board and "Mori de vânt" in ana.get(f"/forum/{ideas.slug}/?status=În lucru").text
        u, _ = forum.start_topic(db, ideas, ana.uid, "Mori de apă", "y")
        mod.post(f"/forum/t/{u.id}/move", data={"to": news.slug}, headers=csrf(mod))
        moved = forum.topic(db, u.id)
        assert moved.board_id == news.id and moved.status is None
        mod.post(f"/forum/t/{u.id}/merge", data={"into": f"/forum/t/{t.id}/x"}, headers=csrf(mod))
        assert forum.topic(db, u.id) is None
        merged = forum.topic(db, t.id)
        assert merged.posts == 2 and len(forum.posts(db, t.id, page=1, per_page=10)[0]) == 2


def test_an_edit_keeps_the_body_before_for_the_moderators(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        mod = signed_in(app, "mod@example.org", roles=("moderator",), name="Mod")
        t, p = forum.start_topic(db, b, ana.uid, "Hello", "the first words")
        ana.post(f"/forum/p/{p.id}/edit", data={"body": "the second words"}, headers=csrf(ana))
        assert [e.body for e in moderation.history(db, p.id)] == ["the first words"]
        page = mod.get(f"/forum/p/{p.id}/history").text
        assert "the first words" in page and "the second words" in page
        assert ana.get(f"/forum/p/{p.id}/history").status_code == 403
        assert f"/p/{p.id}/history" in mod.get(f"/forum/t/{t.id}/{t.slug}").text


def test_nobody_mutes_an_account_with_a_role_they_do_not_hold(app):  # noqa: F811
    """Neither the forum's moderators an administrator, nor a board's own (a member without a role)
    a moderator; a mute put on such an account is not theirs to lift either."""
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        boss = signed_in(app, "boss@example.org", roles=("admin",), name="Boss")
        mod = signed_in(app, "mod@example.org", roles=("moderator",), name="Mod")
        vlad = signed_in(app, "vlad@example.org", name="Vlad")
        ana = signed_in(app, "ana@example.org", name="Ana")
        moderation.add_moderator(db, b.id, vlad.uid)
        t, _p = forum.start_topic(db, b, ana.uid, "Hello", "first")
        for who, whose in ((mod, boss), (vlad, boss), (vlad, mod)):
            p = forum.reply(db, t.id, whose.uid, "a word")
            r = who.post(f"/forum/u/{whose.uid}/mute", data={"hours": "24", "post": p.id}, headers=csrf(who))
            assert r.status_code == 403 and "a role you do not have" in r.text
            assert moderation.muted_until(db, whose.uid) is None
        moderation.mute(db, boss.uid, 24, None)
        assert mod.post(f"/forum/u/{boss.uid}/unmute", headers=csrf(mod)).status_code == 403
        assert moderation.muted_until(db, boss.uid) is not None
        p = forum.reply(db, t.id, ana.uid, "more")  # a member's: a board's own moderator still may
        vlad.post(f"/forum/u/{ana.uid}/mute", data={"hours": "24", "post": p.id}, headers=csrf(vlad))
        assert moderation.muted_until(db, ana.uid) is not None
