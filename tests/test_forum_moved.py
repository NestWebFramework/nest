"""The public boards moving to another site, in steps: new topics first, then everything; a board with a scope stays."""

import re

import pytest
from nest_forum import service as forum
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture

THERE = "https://hub.example/questions"


def step(app, how, to=THERE, title="The Hub"):  # noqa: F811
    app.state.nest.module_state["forum"].update(moved=how, moved_to=to, moved_title=title)


def send(c, path, **data):
    return c.post(path, data=data, headers=csrf(c), follow_redirects=False)


@pytest.fixture
def place(app):  # noqa: F811
    db = app.state.nest.bindings.get("nest.db")
    board = forum.ensure_board(db, "General")
    ana = signed_in(app, "ana@example.org", name="Ana")
    topic, _ = forum.start_topic(db, board, ana.uid, "The mill", "It turns.")
    return ana, "/forum/general/", f"/forum/t/{topic.id}/{topic.slug}"


def test_here_as_ever_until_it_is_said_where(app, place):  # noqa: F811
    ana, board, _ = place
    for how, to in (("no", THERE), ("new", ""), ("all", "javascript:alert(1)")):
        step(app, how, to)
        page = ana.get(board).text
        assert "/forum/general/new" in page and "forum-moved" not in page
        assert ana.get(f"{board}new").status_code == 200


def test_new_topics_are_begun_there_and_the_old_still_answered(app, place):  # noqa: F811
    ana, board, topic = place
    step(app, "new")
    page = ana.get(board).text
    assert "New topic on The Hub" in page and f'href="{THERE}"' in page and "/forum/general/new" not in page
    assert "New topics are begun on The Hub now." in page
    r = ana.get(f"{board}new", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, THERE)
    late = send(ana, f"{board}new", title="A page opened before", body="what I typed")
    assert late.status_code == 400 and "what I typed" in late.text and "The Hub" in late.text
    assert send(ana, f"/forum/t/{re.search(r'/t/(\d+)', topic)[1]}/reply", body="So it does.").status_code == 303
    assert "So it does." in ana.get(topic).text


def test_one_who_looks_after_the_forum_may_still_begin_one(app, place):  # noqa: F811
    step(app, "new")
    boss = signed_in(app, "boss@example.org", roles=["admin"], name="Boss")
    assert boss.get(f"{place[1]}new").status_code == 200
    step(app, "all")
    assert boss.get(f"{place[1]}new", follow_redirects=False).status_code == 303


def test_all_of_it_is_read_and_nobody_writes(app, place):  # noqa: F811
    ana, board, topic = place
    number = re.search(r"/t/(\d+)", topic)[1]
    step(app, "all")
    page = ana.get(topic).text
    assert "The forum has moved to The Hub." in page and "It turns." in page and "<textarea" not in page
    assert send(ana, f"/forum/t/{number}/reply", body="Late").status_code in (403, 404)
    assert ana.get("/forum/search?q=mill").status_code == 200 and "The mill" in ana.get("/forum/recent").text
    step(app, "no")
    assert send(ana, f"/forum/t/{number}/reply", body="Back").status_code == 303


def test_a_board_with_a_scope_is_never_touched(app, place):  # noqa: F811
    ana = place[0]
    app.members["read"].add(ana.uid), app.members["post"].add(ana.uid)
    made = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "The council"})
    step(app, "all")
    page = ana.get(made["url"]).text
    assert "New topic" in page and THERE not in page
    r = send(ana, f"{made['url']}new", title="The well", body="Who mends it?")
    assert r.status_code == 303 and "<textarea" in ana.get(r.headers["location"]).text


def test_the_application_may_say_where(app, place):  # noqa: F811
    app.state.nest._lookups["forum.moved_to"] = [("test", lambda _request: {"title": "There", "url": "https://there.example/x"})]
    step(app, "new", to="", title="")
    assert 'href="https://there.example/x"' in place[0].get(place[1]).text
