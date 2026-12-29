"""The forum's boards in groups the application writes; topics with supporters; a line of notice;
statuses kept while one turns the pages; the marks an application puts beside members' names."""

import re
import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_auth.models import AuditEntry as Row
from nest_db import migrate
from nest_forum import community, moderation
from nest_forum import service as forum
from nest_forum.models import Thanks
from sqlalchemy import event, func, select, text
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, signed_in

from nest import create_app
from nest.host import HostError

APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /auth}
  - {name: htmx, route: /htmx}
  - {name: forum, route: /forum, config: {topics_per_page: 2}}
bind:
  nest.db: {providers: [db-sqlite]}
"""
GROUPS = """
forum:
  groups:
    - {key: chess, title: {ro: Șah, en: Chess}, colour: blue}
    - {key: empty, title: Nothing here}
    - {key: go, title: Go, colour: green}
"""


def made(tmp_path, more=GROUPS):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP) + textwrap.dedent(more), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


@pytest.fixture
def app(tmp_path):
    app = made(tmp_path)
    app.db = app.state.nest.bindings.get("nest.db")
    with TestClient(app):
        yield app


def go(c, path, **data):
    return c.post(path, data=data, headers=csrf(c), follow_redirects=False)


def test_the_index_shows_the_boards_by_group(app):
    db = app.db
    a = forum.ensure_board(db, "Openings", group="chess")
    inner = forum.ensure_board(db, "Gambits", parent=a)
    b = forum.ensure_board(db, "Joseki", group="go")
    forum.ensure_board(db, "About the site")
    forum.ensure_board(db, "Lost", group="gone")  # a group the application no longer has
    hidden = forum.ensure_board(db, "Secret", scope=SCOPE, group="go")
    ana = signed_in(app, "ana@example.org", name="Ana")
    page = ana.get("/forum/", headers={"Accept-Language": "en"}).text
    at = [page.index(x) for x in ("About the site", "Lost", ">Chess<", "Openings", ">Go<", "Joseki")]
    assert at[:2] == sorted(at[:2]) and at[1:] == sorted(at[1:])
    assert "Nothing here" not in page and "Secret" not in page and "forum-c-blue" in page
    assert ">Șah<" in ana.get("/forum/", headers={"Accept-Language": "ro"}).text
    assert [r.board.slug for r in forum.boards(db, group="chess")] == [a.slug]
    assert [r.board.slug for r in forum.boards(db, group="go")] == [b.slug]
    # the board, a board in it, their forms and topics say where they are
    t, _p = forum.start_topic(db, inner, ana.uid, "Queen's", "x")
    forum.start_topic(db, b, ana.uid, "Corner", "x")
    forum.start_topic(db, hidden, ana.uid, "Whispers", "x")
    for path in (f"/forum/{a.slug}/", f"/forum/{inner.slug}/", f"/forum/{inner.slug}/new", f"/forum/t/{t.id}/{t.slug}"):
        assert 'href="/forum/#group-chess"' in ana.get(path).text, path
    assert [x.title for x, _b in forum.latest_topics(db, group="chess")] == ["Queen's"]
    assert [x.title for x, _b in forum.latest_topics(db, group="go")] == ["Corner"]
    assert forum.latest_topics(db, group="nobody") == [] and len(forum.latest_topics(db)) == 2


def test_without_groups_the_index_is_one_list(tmp_path):
    app = made(tmp_path, "")
    with TestClient(app) as c:
        forum.ensure_board(app.state.nest.bindings.get("nest.db"), "General", group="chess")
        page = c.get("/forum/").text
        assert "General" in page and "forum-group" not in page


@pytest.mark.parametrize(("raw", "said"), [
    ("{groups: {a: b}}", "write the boards' groups"),
    ("{groups: [], boards: []}", "write the boards' groups"),
    ("{groups: [{key: A b, title: T}]}", "cannot be a group's key"),
    ("{groups: [{key: a, title: T}, {key: a, title: U}]}", "cannot be a group's key"),
    ("{groups: [{key: a}]}", "needs a title"),
    ("{groups: [{key: a, title: T, colour: 'x\"y'}]}", "colour is a name"),
    ("{groups: [{key: a, title: T, color: red}]}", "a group is written as"),
    ("{groups: [{key: a, title: T, url: 'https://elsewhere.example/'}]}", "url is a page of this site"),
    ("{groups: [{key: a, title: T, url: //elsewhere.example}]}", "url is a page of this site"),
])  # fmt: skip
def test_groups_written_wrong_stop_the_start(tmp_path, raw, said):
    with pytest.raises(HostError, match=said):
        made(tmp_path, f"forum: {raw}\n")


def test_a_group_with_a_page_of_its_own_is_the_way_back(tmp_path):
    app = made(tmp_path, GROUPS.replace("colour: blue", "colour: blue, url: /chess/forum/"))
    with TestClient(app):
        db = app.state.nest.bindings.get("nest.db")
        a, b = forum.ensure_board(db, "Openings", group="chess"), forum.ensure_board(db, "Joseki", group="go")
        inner = forum.ensure_board(db, "Gambits", parent=a)
        ana = signed_in(app, "ana@example.org", name="Ana")
        topics = [forum.start_topic(db, x, ana.uid, "Queen's", "x")[0] for x in (inner, b)]
        trail = lambda path: re.search(r'<p class="muted forum-trail">.*?</p>', ana.get(path).text, re.S)[0]  # noqa: E731
        for path in (f"/forum/{a.slug}/", f"/forum/{inner.slug}/", f"/forum/{inner.slug}/new", f"/forum/t/{topics[0].id}/{topics[0].slug}"):
            assert 'href="/chess/forum/"' in trail(path) and 'href="/forum/"' not in trail(path), path
        for path in (f"/forum/{b.slug}/", f"/forum/{b.slug}/new", f"/forum/t/{topics[1].id}/{topics[1].slug}"):
            assert 'href="/forum/"' in trail(path) and 'href="/forum/#group-go"' in trail(path), path


def test_a_board_the_application_needs_is_not_put_away(app):
    db = app.db
    kept, other = forum.ensure_board(db, "Openings", group="chess"), forum.ensure_board(db, "Joseki", group="go")
    root = signed_in(app, "root@example.org", roles=["admin"])
    assert 'name="group"' in root.get(f"/admin/forum/boards/{kept.slug}").text
    app.state.nest.module_state["forum"]["host"].answer("forum.kept", lambda slug: slug == kept.slug)
    page = root.get(f"/admin/forum/boards/{kept.slug}").text
    assert 'name="group"' not in page and "/delete" not in page and "/archive" not in page
    listed = root.get("/admin/forum/").text
    assert f"/boards/{kept.slug}/delete" not in listed and f"/boards/{other.slug}/delete" in listed
    assert root.get(f"/admin/forum/boards/{kept.slug}/delete").status_code == 409
    for deed in ("delete", "archive"):
        assert go(root, f"/admin/forum/boards/{kept.slug}/{deed}").status_code == 409
    assert go(root, f"/admin/forum/boards/{kept.slug}", title="Openings, again", group="go").status_code == 303
    now = forum.board(db, kept.slug)
    assert (now.title, now.group_key, now.archived) == ("Openings, again", "chess", False)
    assert go(root, f"/admin/forum/boards/{other.slug}/archive").status_code == 303
    assert forum.board(db, other.slug).archived and go(root, f"/admin/forum/boards/{other.slug}/delete").status_code == 303


def test_a_member_supports_a_topic_once_and_the_board_is_ordered_by_it(app):
    db = app.db
    b = forum.ensure_board(db, "Ideas", support=True, statuses="seen,fixed")
    ana, ion, dan = (signed_in(app, f"{n}@example.org", name=n.title()) for n in ("ana", "ion", "dan"))
    old, first = forum.start_topic(db, b, ana.uid, "Old idea", "x")
    forum.start_topic(db, b, ana.uid, "Middle idea", "x")
    forum.start_topic(db, b, ana.uid, "New idea", "x")
    reply = forum.reply(db, old.id, ion.uid, "a reply")
    community.thank(db, reply.id, dan.uid)  # thanks to a reply are no support
    with db.session() as s, s.begin():
        s.get(type(old), old.id).last_post_at = old.created_at.replace(year=2020)
    at = f"/forum/t/{old.id}/support"
    for _ in range(2):  # pressed twice: still one
        assert go(ion, at, on="1").status_code == 303
    assert go(dan, at, on="1").status_code == 303
    assert community.supporters(db, [old.id], ion.uid) == ({old.id: 2}, {old.id})
    assert go(ana, at, on="1").status_code == 400  # never one's own
    assert ion.post(at, data={"on": "1"}).status_code == 403  # no token
    page = ion.get(f"/forum/t/{old.id}/{old.slug}").text
    assert 'aria-pressed="true">I support it · 2<' in page
    assert f'id="thanks-{first.id}"' not in page and f'id="thanks-{reply.id}"' in page  # not asked for twice
    assert "Supporters: 2" in ana.get(f"/forum/t/{old.id}/{old.slug}").text
    assert "Supporters: 2" in TestClient(app).get(f"/forum/t/{old.id}/{old.slug}").text
    assert "Old idea" not in ion.get(f"/forum/{b.slug}/").text  # on the second page
    most = ion.get(f"/forum/{b.slug}/?sort=support").text
    assert most.index("Old idea") < most.index("New idea") and "?sort=support&amp;page=2" in most
    go(dan, at, on="0")
    go(dan, at, on="0")
    assert community.supporters(db, [old.id])[0] == {old.id: 1}
    forum.moderate_topic(db, old.id, "lock")
    assert go(dan, at, on="1").status_code == 400 == go(dan, f"/forum/p/{first.id}/thanks").status_code
    assert community.supporters(db, [old.id])[0] == {old.id: 1}
    forum.moderate_topic(db, old.id, "hide")
    assert go(dan, at, on="1").status_code == 404


def test_only_where_the_board_asks_and_only_who_may_write_there(app):
    db = app.db
    ana, ion = signed_in(app, "ana@example.org", name="Ana"), signed_in(app, "ion@example.org", name="Ion")
    plain = forum.ensure_board(db, "Plain")
    t, p = forum.start_topic(db, plain, ana.uid, "A topic", "x")
    assert go(ion, f"/forum/t/{t.id}/support", on="1").status_code == 404
    page = ion.get(f"/forum/t/{t.id}/{t.slug}").text
    assert "I support it" not in page and f'id="thanks-{p.id}"' in page
    assert "sort=support" not in ion.get(f"/forum/{plain.slug}/").text
    private = forum.ensure_board(db, "Private", scope=SCOPE, support=True)
    u, _p = forum.start_topic(db, private, ana.uid, "Hidden", "x")
    assert go(ion, f"/forum/t/{u.id}/support", on="1").status_code == 404
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Thanks)) == 0


def test_a_topic_merged_brings_its_supporters(app):
    db = app.db
    b = forum.ensure_board(db, "Ideas", support=True)
    ana, ion, dan = (signed_in(app, f"{n}@example.org", name=n.title()).uid for n in ("ana", "ion", "dan"))
    a, _p = forum.start_topic(db, b, ana, "Idea", "x")
    same, _p = forum.start_topic(db, b, ion, "The same", "x")
    community.support(db, a.id, dan)
    community.support(db, same.id, dan)
    community.support(db, same.id, ana)
    moderation.merge(db, a.id, same.id)  # the older into the newer: its opening stays its author's
    assert community.supporters(db, [same.id])[0] == {same.id: 2}  # dan once, ana; never ion


def test_a_topic_whose_opening_was_erased_has_no_supporters(app):
    db = app.db
    b = forum.ensure_board(db, "Ideas", support=True)
    ana, ion, dan = (signed_in(app, f"{n}@example.org", name=n.title()) for n in ("ana", "ion", "dan"))
    t, _p = forum.start_topic(db, b, ana.uid, "Idea", "x")
    r = forum.reply(db, t.id, ion.uid, "yes")
    community.thank(db, r.id, dan.uid)
    forum.erase(db, ana.uid, "gone")
    assert community.supporters(db, [t.id]) == ({}, set())
    assert "I support it" not in dan.get(f"/forum/t/{t.id}/gone").text
    assert go(dan, f"/forum/t/{t.id}/support", on="1").status_code == 400


def test_the_team_sets_it_all_in_the_panel(app):
    db = app.db
    b = forum.ensure_board(db, "Problems")
    mod, ana = signed_in(app, "mod@example.org", ("moderator",), "Mod"), signed_in(app, "ana@example.org", name="Ana")
    here = f"/admin/forum/boards/{b.slug}"
    assert "Chess" in mod.get(here).text
    form = {"title": "Problems", "statuses": "seen, fixed", "notice": " What is\n<b>wrong</b>? ", "support": "1", "group": "chess"}
    assert go(mod, here, **form).status_code == 303
    b = forum.board(db, b.slug)
    assert (b.group_key, b.notice, b.support, b.statuses) == ("chess", "What is <b>wrong</b>?", True, "seen,fixed")
    page = ana.get(f"/forum/{b.slug}/new").text
    assert page.index("What is &lt;b&gt;wrong&lt;/b&gt;?") < page.index('id="title"')
    assert "What is" in go(ana, f"/forum/{b.slug}/new", title="", body="x").text  # and when it is asked again
    go(mod, here, **{**form, "group": "nonsense"})
    assert forum.board(db, b.slug).group_key == "chess"
    go(mod, here, **{**form, "group": "-", "support": ""})
    again = forum.board(db, b.slug)
    assert (again.group_key, again.support) == ("", False)
    with db.session() as s:
        assert len(list(s.scalars(select(Row).where(Row.action == "forum.board_save")))) >= 2
    forum.ensure_board(db, "Problems")  # what it is not given stays
    assert forum.board(db, b.slug).notice == "What is <b>wrong</b>?"


def test_a_status_stays_chosen_from_page_to_page(app):
    db = app.db
    b = forum.ensure_board(db, "Problems", statuses="seen,fixed")
    ana, mod = signed_in(app, "ana@example.org", name="Ana"), signed_in(app, "mod@example.org", ("moderator",), "Mod")
    for n in range(3):
        t, _p = forum.start_topic(db, b, ana.uid, f"Problem {n}", "x")
        assert go(mod, f"/forum/t/{t.id}/status", status="seen").status_code == 303
    assert go(ana, f"/forum/t/{t.id}/status", status="fixed").status_code == 403
    page = ana.get(f"/forum/{b.slug}/?status=seen").text
    assert 'href="?status=seen&amp;page=2"' in page
    assert "Problem 0" in ana.get(f"/forum/{b.slug}/?status=seen&page=2").text
    assert 'forum-status">seen<' in ana.get("/forum/recent").text


def test_marks_beside_names_are_asked_for_once_a_page(app):
    db, asked = app.db, []
    b, private = forum.ensure_board(db, "General"), forum.ensure_board(db, "Private", scope=SCOPE)
    ana, ion = signed_in(app, "ana@example.org", name="Ana"), signed_in(app, "ion@example.org", name="Ion")
    mod = signed_in(app, "mod@example.org", ("moderator",), "Mod")

    def marks(ids):
        asked.append(ids)
        return {ana.uid: [{"text": {"en": "Plays <go>", "ro": "Joacă go"}, "colour": "green"}]}

    app.state.nest._lookups.setdefault("people.marks", []).append(("test", marks))  # noqa: SLF001
    t, _p = forum.start_topic(db, b, ana.uid, "Hello", "x")
    for who in (ion, ana, ion):
        forum.reply(db, t.id, who.uid, "y")
    page = ion.get(f"/forum/t/{t.id}/{t.slug}", headers={"Accept-Language": "en"}).text
    assert asked == [sorted([ana.uid, ion.uid])]
    assert page.count('aria-label="Plays &lt;go&gt;"') == 2 and "forum-mark forum-c-green" in page
    asked.clear()
    u, _p = forum.start_topic(db, private, ana.uid, "Hidden", "x")
    assert "forum-mark" not in mod.get(f"/forum/t/{u.id}/{u.slug}").text and asked == []


def test_a_board_s_supporters_are_counted_in_few_questions(app):
    db = app.db
    b = forum.ensure_board(db, "Ideas", support=True)
    ana = signed_in(app, "ana@example.org", name="Ana")
    ids = [forum.start_topic(db, b, ana.uid, f"Idea {n}", "x")[0].id for n in range(12)]
    said = []
    event.listen(db.engine(), "before_cursor_execute", lambda *a: said.append(a[2]))
    community.supporters(db, ids, ana.uid)
    assert len([q for q in said if q.lstrip().upper().startswith("SELECT")]) <= 3


def test_the_new_columns_come_and_go_and_the_boards_stay_with_their_topics(app):
    db = app.db
    nest = app.state.nest
    mine = next(m for m in migrate.discover(nest.plan) if m.name == "forum")
    b = forum.ensure_board(db, "Ideas", statuses="seen", support=True, notice="n", group="chess")
    ana = signed_in(app, "ana@example.org", name="Ana")
    forum.start_topic(db, b, ana.uid, "Longer games", "x")

    def kept(conn):  # SQLite makes the table anew: what hangs from it must not go with the old one
        return [conn.execute(text(f"SELECT count(*) FROM forum_{t}")).scalar() for t in ("topic", "post")]

    migrate.downgrade(db, mine, "forum_0009")
    with db.engine().connect() as conn:
        assert "group_key" not in conn.execute(text("SELECT * FROM forum_board")).keys()  # noqa: SIM118
        assert conn.execute(text("SELECT title, statuses FROM forum_board")).all() == [("Ideas", "seen")]
        assert kept(conn) == [1, 1]
    migrate.upgrade(db, mine)
    with db.engine().connect() as conn:
        assert kept(conn) == [1, 1]
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1  # on again
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    b = forum.board(db, "ideas")
    assert (b.title, b.group_key, b.notice, b.support) == ("Ideas", "", "", False)


def test_the_latest_topics_and_those_found_carry_their_group_s_colour(app):
    db = app.db
    ana = signed_in(app, "ana@example.org", name="Ana")
    outer = forum.ensure_board(db, "Openings", group="chess")
    for b in (forum.ensure_board(db, "Gambits", parent=outer), forum.ensure_board(db, "Plain")):
        ana.post(f"/forum/{b.slug}/new", data={"title": f"Of {b.title}", "body": "gambit"}, headers=csrf(ana))
    colour = app.state.nest.module_state["forum"]["groups"]["chess"].colour
    for page in ("/forum/recent", "/forum/search?q=gambit"):
        text = ana.get(page).text
        assert text.count(f"forum-c-{colour}") == 1 and "Of Plain" in text, page  # (a board in a board has the outer one's)
