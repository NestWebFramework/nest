"""Finding one's way in the forum: what is new to a member (and marking it read), a post's own
address, the latest activity, the search (through nest.search, or in the posts themselves),
quoting, and an assembly's board that never leads out to the public forum."""

from datetime import timedelta

from fastapi.testclient import TestClient
from nest_forum import finding, reading
from nest_forum import service as forum
from nest_forum.models import Topic, utcnow
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]


def _db(app):  # noqa: F811
    return app.state.nest.bindings.get("nest.db")


def _age(db, topic_id, minutes):
    """A topic's posts as if written some minutes ago (the marks are by time)."""
    from nest_forum.models import Post  # noqa: PLC0415

    with db.session() as s, s.begin():
        t = s.get(Topic, topic_id)
        t.created_at -= timedelta(minutes=minutes)
        t.last_post_at -= timedelta(minutes=minutes)
        for p in s.query(Post).filter(Post.topic_id == topic_id):
            p.created_at -= timedelta(minutes=minutes)


def test_new_topics_are_marked_until_read(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        old, _ = forum.start_topic(db, b, ana.uid, "Before", "written before Ion came")
        _age(db, old.id, 60)
        assert ion.get("/forum/").status_code == 200  # his first visit: nothing is new to him
        t, _ = forum.start_topic(db, b, ana.uid, "Hello", "first")

        page = ion.get(f"/forum/{b.slug}/").text
        assert page.count("?unread=1") == 1  # Hello only, not Before
        assert 'class="badge new"' in ion.get("/forum/").text  # the board, on the index
        assert ">1</span>" in ion.get("/forum/recent?show=new").text  # the bar's count

        r = ion.get(f"/forum/t/{t.id}/{t.slug}?unread=1", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("/forum/p/" + str(t.id))
        ion.get(f"/forum/t/{t.id}/{t.slug}")  # read
        assert 'class="badge new"' not in ion.get(f"/forum/{b.slug}/").text

        p = forum.reply(db, t.id, ana.uid, "a reply")
        assert reading.first_unread(db, ion.uid, forum.topic(db, t.id)) == p.id
        assert reading.unread(db, ion.uid, [forum.topic(db, t.id)]) == {t.id}
        ion.post("/forum/read", headers=csrf(ion))  # everything read
        assert reading.new_topics(db, ion.uid) == []
        assert 'class="badge new"' not in ion.get(f"/forum/{b.slug}/").text

        forum.reply(db, t.id, ana.uid, "another")
        ion.post(f"/forum/{b.slug}/read", headers=csrf(ion))  # the board read
        assert reading.new_topics(db, ion.uid) == []
        assert reading.new_topics(db, ana.uid) == []  # one's own: the replies she sent were read


def test_a_post_has_its_own_address_on_its_page(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        app.state.nest.settings.set("forum.posts_per_page", 2)
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        t, first = forum.start_topic(db, b, ana.uid, "Long", "one")
        forum.reply(db, t.id, ana.uid, "two")
        third = forum.reply(db, t.id, ana.uid, "three")
        r = guest.get(f"/forum/p/{third.id}", follow_redirects=False)
        assert r.headers["location"].endswith(f"?page=2#post-{third.id}")
        r = guest.get(f"/forum/p/{first.id}", follow_redirects=False)
        assert r.headers["location"].endswith(f"/{t.slug}#post-{first.id}")
        page = guest.get(f"/forum/t/{t.id}/{t.slug}?page=2").text
        assert "#3</a>" in page and f'href="/forum/p/{third.id}"' in page  # numbered, linked
        forum.hide_post(db, third.id)
        assert guest.get(f"/forum/p/{third.id}").status_code == 404
        assert guest.get("/forum/p/9999").status_code == 404


def test_the_latest_activity(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        lone, _ = forum.start_topic(db, b, ana.uid, "Nobody answered", "?")
        talk, _ = forum.start_topic(db, b, ana.uid, "A talk", "hi")
        forum.reply(db, talk.id, ion.uid, "hello")
        assembly = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "Sfatul obștii"})
        forum.start_topic(db, forum.board(db, assembly["slug"]), ana.uid, "Secret", "only ours")

        latest = guest.get("/forum/recent").text
        assert "Nobody answered" in latest and "A talk" in latest and "Secret" not in latest
        unanswered = guest.get("/forum/recent?show=unanswered").text
        assert "Nobody answered" in unanswered and "A talk" not in unanswered
        mine = ion.get("/forum/recent?show=mine").text
        assert "A talk" in mine and "Nobody answered" not in mine
        assert "Where I wrote" not in guest.get("/forum/recent").text  # a guest: only the open lists
        assert lone.id


def test_search_without_an_index_finds_every_word(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        forum.start_topic(db, b, ana.uid, "Fierăria", "Unde găsesc fierul pentru plug?")
        forum.start_topic(db, b, ana.uid, "Moara", "Grâul la moară")
        assembly = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "Sfatul obștii"})
        forum.start_topic(db, forum.board(db, assembly["slug"]), ana.uid, "Plug", "plug ascuns")
        page = guest.get("/forum/search?q=plug fierul").text
        assert "Fierăria" in page and "Moara" not in page and "ascuns" not in page
        assert "Nothing found" in guest.get("/forum/search?q=nimic").text


def test_search_through_the_index_folds_diacritics_and_follows_changes(app, tmp_path):  # noqa: F811
    from nest_search_sqlite import SqliteSearch  # noqa: PLC0415

    db = _db(app)
    index = SqliteSearch(":memory:")
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        t, p = forum.start_topic(db, b, ana.uid, "Fierăria", "<p>Unde găsesc <b>fierul</b>?</p>")
        assembly = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "Sfatul obștii"})
        forum.start_topic(db, forum.board(db, assembly["slug"]), ana.uid, "Fier", "fier ascuns")
        found, total = finding.search(index, db, "/forum", "gasesc fier")  # the first search fills it
        assert total == 1 and found[0].post_id == p.id and "<mark>" in str(found[0].snippet)
        assert "<b>" not in str(found[0].snippet)  # its words, not its marks
        hidden = finding.search(index, db, "/forum", "ascuns", scope=SCOPE)[1]
        assert hidden == 1 and finding.search(index, db, "/forum", "ascuns")[1] == 0  # each its own scope

        forum.hide_post(db, p.id)
        finding.index_posts(index, db, "/forum", [p.id])
        assert finding.search(index, db, "/forum", "fierul")[1] == 0
        forum.hide_post(db, p.id, False)
        finding.index_posts(index, db, "/forum", [p.id])
        assert finding.search(index, db, "/forum", "fierul")[1] == 1
        gone = finding.posts_in(db, topic_id=t.id)
        forum.delete_topic(db, t.id)
        finding.forget_posts(index, gone)
        assert finding.search(index, db, "/forum", "fierul")[1] == 0


def test_quoting_is_offered_where_one_may_reply(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        t, _ = forum.start_topic(db, b, ana.uid, "Hello", "first")
        page = ana.get(f"/forum/t/{t.id}/{t.slug}").text
        assert 'class="forum-act forum-quote"' in page and 'id="reply-body"' in page
        assert 'data-wrote="wrote"' in page
        assert 'id="reply-body"' not in guest.get(f"/forum/t/{t.id}/{t.slug}").text  # the script shows none


def test_an_assembly_never_leads_out_to_the_public_forum(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        assembly = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "Sfatul obștii"})
        member = signed_in(app, "ana@example.org", name="Ana")
        app.members["read"] |= {member.uid}
        app.members["post"] |= {member.uid}
        b = forum.board(db, assembly["slug"])
        t, _ = forum.start_topic(db, b, member.uid, "Vatra", "first")
        for url in (assembly["url"], f"/forum/t/{t.id}/{t.slug}", f"/forum/{b.slug}/new"):
            page = member.get(url).text
            assert 'href="/forum/"' not in page and "forum-bar" not in page, url


def test_a_member_gone_takes_what_they_read(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        t, p = forum.start_topic(db, b, ana.uid, "Hello", "first")
        reading.see(db, ana.uid, t.id, utcnow())
        app.state.nest.gather("account.forget", ana.uid)
        from nest_forum.models import Mark, Read  # noqa: PLC0415

        with db.session() as s:
            assert s.query(Read).count() == 0 and s.query(Mark).count() == 0
        assert p.id


def test_a_member_who_may_only_read_is_told_so(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        assembly = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "Sfatul obștii"})
        reader = signed_in(app, "ana@example.org", name="Ana")
        app.members["read"] |= {reader.uid}
        b = forum.board(db, assembly["slug"])
        t, _ = forum.start_topic(db, b, reader.uid, "Vatra", "first")
        for url in (assembly["url"], f"/forum/t/{t.id}/{t.slug}"):
            assert "forum-readonly" in reader.get(url).text, url
        app.members["post"] |= {reader.uid}
        assert "forum-readonly" not in reader.get(assembly["url"]).text


def test_an_edited_post_is_the_latest_up_to_the_outermost_board(app):  # noqa: F811
    """An announcement rewritten is news as a reply is: its topic comes first in its board, the
    boards above name it as their latest, and it is new to those who had read it, until they
    read it again. "Latest" leads to the post edited, not to the last reply."""
    db = _db(app)
    with TestClient(app):
        top = forum.ensure_board(db, "Announcements")
        sub = forum.ensure_board(db, "Alfa", slug="alfa", parent=top)
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        old, first = forum.start_topic(db, sub, ana.uid, "Opening hours", "from nine")
        forum.reply(db, old.id, ion.uid, "thank you")
        _age(db, old.id, 5)
        newer, _ = forum.start_topic(db, top, ion.uid, "Another matter", "words")
        for who in (ana, ion):
            who.get(f"/forum/t/{old.id}/{old.slug}")
            who.get(f"/forum/t/{newer.id}/{newer.slug}")
            assert who.get("/forum/").status_code == 200
        (row,) = forum.boards(db)
        assert row.last.id == newer.id

        r = ana.post(f"/forum/p/{first.id}/edit", data={"body": "from ten"}, headers=csrf(ana))
        assert r.status_code == 200
        (row,) = forum.boards(db)  # the index: the outermost board
        assert row.last.id == old.id and row.last.last_author_id == ana.uid
        assert "Opening hours" in ion.get("/forum/").text
        assert forum.boards(db, parent_id=top.id)[0].last.id == old.id
        assert forum.latest_topics(db, 1)[0][0].id == old.id

        assert reading.new_topics(db, ana.uid) == []  # her own edit is read
        assert reading.new_topics(db, ion.uid) == [old.id]
        for link in ("unread", "last"):
            r = ion.get(f"/forum/t/{old.id}/{old.slug}?{link}=1", follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"].endswith(f"/forum/p/{first.id}")
        ion.get(f"/forum/t/{old.id}/{old.slug}")  # read again: no longer new
        assert reading.new_topics(db, ion.uid) == []

        reply = forum.reply(db, old.id, ion.uid, "noted")  # and a reply after it is the latest again
        assert forum.newest_post(db, old.id).id == reply.id
        assert ion.get(f"/forum/t/{old.id}/{old.slug}?last=1", follow_redirects=False).status_code == 200


def test_a_hidden_post_edited_moves_nothing(app):  # noqa: F811
    from nest_forum.models import Post  # noqa: PLC0415

    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        t, p = forum.start_topic(db, b, ana.uid, "Hello", "first")
        with db.session() as s, s.begin():
            s.get(Post, p.id).hidden = True
        before = forum.topic(db, t.id).last_post_at
        forum.edit(db, p.id, "other words")
        assert forum.topic(db, t.id).last_post_at == before


def test_the_edits_made_before_count_too(app):  # noqa: F811
    """The migration of 0.11.0: a topic whose post was edited after its last reply."""
    import importlib.util  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    import nest_forum  # noqa: PLC0415
    from alembic.migration import MigrationContext  # noqa: PLC0415
    from alembic.operations import Operations  # noqa: PLC0415
    from nest_forum.models import Post  # noqa: PLC0415

    path = Path(nest_forum.__file__).parent / "migrations" / "versions" / "0009_forum_edits_latest.py"
    spec = importlib.util.spec_from_file_location("forum_0009", path)
    step = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(step)
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        t, p = forum.start_topic(db, b, ana.uid, "Hello", "first")
        other, _ = forum.start_topic(db, b, ana.uid, "Untouched", "words")
        at = utcnow() + timedelta(minutes=3)
        with db.session() as s, s.begin():
            s.get(Post, p.id).edited_at = at  # as an earlier version left it
        kept = forum.topic(db, other.id).last_post_at
        with db.session() as s, s.begin():
            with Operations.context(MigrationContext.configure(s.connection())):
                step.upgrade()
        assert forum.topic(db, t.id).last_post_at == at
        assert forum.topic(db, other.id).last_post_at == kept


def test_all_a_member_wrote_is_deleted(app):  # noqa: F811
    """Their posts, with the earlier versions; a topic only they wrote in; the title and the name of one
    where others answered, whose answers stay."""
    from types import SimpleNamespace  # noqa: PLC0415

    from nest_forum import community, erase  # noqa: PLC0415
    from nest_forum.models import Poll, PostEdit  # noqa: PLC0415

    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana, ion = signed_in(app, "ana@example.org", name="Ana"), signed_in(app, "ion@example.org", name="Ion")
        alone, _ = forum.start_topic(db, b, ana.uid, "Mine alone", "secret one")
        shared, first = forum.start_topic(db, b, ana.uid, "Secret title", "secret two")
        community.open_poll(db, shared.id, "Secret question?", ["a", "b"])
        kept = forum.reply(db, shared.id, ion.uid, "an answer")
        forum.reply(db, shared.id, ana.uid, "secret three")
        theirs, _ = forum.start_topic(db, b, ion.uid, "Ion's", "his")
        forum.reply(db, theirs.id, ana.uid, "secret four")
        ana.post(f"/forum/p/{first.id}/edit", data={"body": "secret five"}, headers=csrf(ana))

        request = SimpleNamespace(app=app, state=SimpleNamespace(), headers={}, cookies={}, query_params={})
        assert erase(request, ana.uid) == 4
        assert forum.topic(db, alone.id) is None
        t = forum.topic(db, shared.id)
        assert (t.author_id, t.posts, t.last_author_id, t.last_post_at) == (0, 1, ion.uid, kept.created_at)
        assert "secret" not in ion.get(f"/forum/t/{t.id}/{t.slug}").text.lower()
        assert forum.topic(db, theirs.id).posts == 1
        with db.session() as s:
            assert not s.query(PostEdit).count() and not s.query(Poll).count()
        assert erase(request, ana.uid) == 0
