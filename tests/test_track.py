"""The track module: a thing's steps and how they are drawn, one support a member, tags, duplicates whose supporters count once,
links, and what goes with a thing or a member; and the forum's boards other modules own (nest_forum.talk)."""

import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_forum import notify, talk
from nest_forum import service as forum
from nest_forum.models import Notice
from nest_track import service as track
from nest_track.models import Support
from sqlalchemy import func, select
from test_forum_messages import csrf
from test_forum_scopes import signed_in

from nest import create_app

APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: things, route: /things}
  - {name: track}
  - {name: auth, route: /auth}
  - {name: htmx, route: /htmx}
  - {name: forum, route: /forum, config: {posts_per_page: 2, posts_per_minute: 99}}
bind:
  nest.db: {providers: [db-sqlite]}
"""
THINGS = '''
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from nest_forum import talk

router = APIRouter()

@router.get("/{n}")
def page(request: Request, n: int):
    t = talk.show(request, n)
    if t is None:
        raise HTTPException(404)
    return HTMLResponse(f"<h1>{t.topic.title}</h1><div id=o>{t.opening}</div><p>{t.n} replies</p>{t.html}")

def setup(host):
    host.answer("forum.home", lambda ask: f"/things/{ask['topic'] or ''}" if ask["owner"] == "things" else None)
    host.mount(router)
'''


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "club"
    (root / "modules" / "things" / "things_code").mkdir(parents=True)
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    (root / "modules" / "things" / "module.yml").write_text(
        "module: {name: things, id: test.things, type: module, version: 0.1.0}\nmain: things_code\ndeps: {forum: '>=0.1', track: '>=0.1'}\n", encoding="utf-8")
    (root / "modules" / "things" / "things_code" / "__init__.py").write_text(THINGS, encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    app.db = app.state.nest.bindings.get("nest.db")
    with TestClient(app):
        yield app


def go(c, path, **data):
    return c.post(path, data=data, headers=csrf(c), follow_redirects=False)


WAY = ("proposed", "seen", "accepted", "released")


def states(db, item, **more):
    return [(x["key"], x["state"]) for x in track.life(WAY, track.history(db, "idea", item), **more)]


def test_the_steps_are_dated_and_drawn(app):
    db = app.db
    assert [s for _k, s in states(db, 1)] == ["todo"] * 4
    assert track.move(db, "idea", 1, "proposed") and track.move(db, "idea", 1, "accepted", by=7, note=" Next \n time ")
    assert track.move(db, "idea", 1, "accepted", by=7) is None  # there already
    assert states(db, 1) == [("proposed", "done"), ("seen", "done"), ("accepted", "now"), ("released", "todo")]
    life = track.life(WAY, track.history(db, "idea", 1))
    assert life[1]["at"] is None and life[2]["note"] == "Next\ntime" and life[2]["at"] is not None  # one passed over has no day
    track.move(db, "idea", 1, "not_now", note="Too dear")
    assert states(db, 1)[2:] == [("accepted", "done"), ("released", "todo"), ("not_now", "aside")]
    track.move(db, "idea", 1, "seen")  # taken up again, further back
    assert states(db, 1) == [("proposed", "done"), ("seen", "now"), ("accepted", "todo"), ("released", "todo")]
    track.move(db, "idea", 1, "released", version="1.2.0")
    assert states(db, 1)[-1] == ("released", "done")
    assert track.move(db, "idea", 1, "released", version="1.2.1")  # another release
    assert track.history(db, "problem", 1) == []  # another kind's number


def test_one_support_a_member_and_duplicates_counted_once(app):
    db = app.db
    for item, who in ((1, 5), (1, 5), (1, 6), (2, 6), (2, 7), (3, 8), (1, 9)):
        track.support(db, "idea", item, who)
    assert track.supporters(db, "idea", [1, 2, 3, 4], 6) == ({1: 3, 2: 2, 3: 1}, {1, 2})
    assert track.join(db, "idea", 3, 2) == 2 and track.join(db, "idea", 2, 1) == 1  # and what was joined to it goes along
    assert track.joined(db, "idea", [1, 2, 3]) == {2: 1, 3: 1} and track.duplicates(db, "idea", 1) == [2, 3]
    assert track.supporters(db, "idea", [1], 7) == ({1: 5}, {1})
    track.support(db, "idea", 1, 7)  # they do already, by the duplicate
    track.support(db, "idea", 3, 10)  # (of a duplicate: of the one it was joined to)
    assert track.supporters(db, "idea", [1])[0] == {1: 6}
    track.support(db, "idea", 1, 6, on=False)  # taken back, wherever it was given
    assert track.supporters(db, "idea", [1], 6) == ({1: 5}, set())
    with pytest.raises(track.TrackError):
        track.join(db, "idea", 1, 3)  # 3 is itself 1
    track.part(db, "idea", 2)
    assert track.supporters(db, "idea", [1, 2])[0] == {1: 4, 2: 1}
    track.forget_member(db, 5)
    track.drop(db, "idea", 1)
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Support)) == 2
    assert track.joined(db, "idea", [3]) == {}


def test_tags_and_links(app):
    db = app.db
    a, b, c, d = track.save_tags(db, "idea", "club:go", [(None, {"en": " War ", "ro": "Război"}), (None, {"en": "Trade"}), (None, {"en": "x" * 99}), (None, {"en": "Roads"})])
    assert track.title(a, "ro") == "Război" and track.title(b, "ro") == "Trade" and len(track.title(c, "en")) == track.TITLE_MOST
    track.tag(db, "idea", "club:go", 1, [d.id, a.id, 999])
    assert [t.id for t in track.tags_of(db, "idea", [1])[1]] == [a.id, d.id]
    with pytest.raises(track.TrackError):
        track.tag(db, "idea", "club:go", 1, [a.id, b.id, c.id, d.id])
    track.tag(db, "idea", "club:chess", 1, [a.id])  # none of another part's
    assert track.tags_of(db, "idea", [1]) == {}
    track.tag(db, "idea", "club:go", 1, [a.id])
    assert [t.id for t in track.save_tags(db, "idea", "club:go", [(b.id, {"en": "Trade"}), (a.id, {"en": " "})])] == [b.id]
    assert track.tags_of(db, "idea", [1]) == {}
    track.link(db, "idea", 5, [2, 9, 5])
    assert track.linked(db, "idea", 5) == [2, 9] and track.linked(db, "idea", 9) == [5]
    track.link(db, "idea", 9, [])
    assert track.linked(db, "idea", 5) == [2]


def test_the_tables_are_as_the_migrations_make_them(app):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from nest_forum.models import Base as Forum
    from nest_track.models import Base as Track

    for base, prefix in ((Track, "track_"), (Forum, "forum_")):
        with app.db.engine().connect() as c:
            ctx = MigrationContext.configure(c, opts={"include_object": lambda o, name, kind, *_, p=prefix: kind != "table" or name.startswith(p)})
            assert [d for d in compare_metadata(ctx, base.metadata) if "add_" in str(d[0]) or "remove_col" in str(d[0])] == []


def test_a_modules_board_is_talked_on_its_own_pages(app):
    db, nest = app.db, app.state.nest
    b = talk.board(db, "things", "Things", owner="things")
    ana, ion = (signed_in(app, f"{n}@example.org", name=n) for n in ("Ana", "Ion"))
    t = talk.open_one(nest, b, "A mill", "By the river.", author_id=ana.uid)
    assert "things" not in ana.get("/forum/").text  # not among the forum's boards
    assert ion.get("/forum/things/", follow_redirects=False).headers["location"] == "/things/"
    assert ion.get("/forum/things/new").status_code == 404 and go(ion, "/forum/things/new", title="x", body="y").status_code == 404
    assert ion.get(f"/forum/t/{t.id}", follow_redirects=False).headers["location"] == f"/things/{t.id}"
    for n in range(3):
        assert go(ion, f"/forum/t/{t.id}/reply", body=f"word {n}").status_code == 303
    page = ion.get(f"/things/{t.id}").text
    assert "3 replies" in page and "By the river." in page and "word 0" in page and "word 2" not in page and 'id="reply"' in page
    assert page.count("By the river.") == 1  # the opening is no reply
    with db.session() as s:
        last = s.scalar(select(func.max(forum.Post.id)))
    assert ana.get(f"/forum/p/{last}", follow_redirects=False).headers["location"] == f"/things/{t.id}?page=2#post-{last}"
    assert "word 2" in ana.get(f"/forum/t/{t.id}?last=1").text
    # a step: its author and followers are told, not who made it
    notify.follow_topic(db, ion.uid, t.id)
    talk.told_of_step(nest, t.id, "things:Accepted", ion.uid)
    with db.session() as s:
        assert s.scalars(select(Notice.user_id).where(Notice.kind == "step")).all() == [ana.uid]
    told = ana.get("/forum/notices").text
    assert "Accepted" in told and "A mill" in told
    # withdrawn: nowhere
    talk.hide(nest, t.id)
    assert ion.get(f"/things/{t.id}").status_code == 404 and ion.get(f"/forum/t/{t.id}").status_code == 404
    assert "A mill" not in ion.get("/forum/recent").text


def test_a_board_there_already_is_taken_over_with_its_topics(app):
    db = app.db
    b = forum.ensure_board(db, "Ideas", slug="ideas", support=True)
    t, p = forum.start_topic(db, b, 5, "Old", "words")
    forum.reply(db, t.id, 6, "yes")
    b = talk.board(db, "ideas", "Another title", owner="things")
    assert (b.title, b.owner, b.support) == ("Ideas", "things", True)
    assert [x.id for x in talk.topics_of(db, b.id)] == [t.id]
    assert forum.post(db, p.id).part == talk.OPENING and talk.replies(db, [t.id]) == {t.id: 1}
