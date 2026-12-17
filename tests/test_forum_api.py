"""The forum as data (an application drawing it its own way: a game's assemblies in its book):
a board's topics, a topic's posts (bodies cleaned), a reply and a new topic with the pages' checks."""

from fastapi.testclient import TestClient
from nest_forum import moderation
from nest_forum import service as forum
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]


def test_an_assembly_as_data_with_its_members_only(app):  # noqa: F811
    db = app.state.nest.bindings.get("nest.db")
    with TestClient(app) as guest:
        made = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "Sfatul obștii"})
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        app.members["read"] |= {ana.uid, ion.uid}
        app.members["post"] |= {ana.uid}
        h = {**csrf(ana), "Content-Type": "application/json"}
        assert guest.get(f"/forum/api/b/{made['slug']}").status_code == 404
        r = ana.post(f"/forum/api/b/{made['slug']}/new", content='{"title": "Vatra", "body": "<p>hi<script>x()</script></p>"}', headers=h)
        tid = r.json()["topic"]
        board = ion.get(f"/forum/api/b/{made['slug']}").json()
        assert board["topics"][0]["title"] == "Vatra" and board["may_read_only"] and not board["may_start"]
        topic = ion.get(f"/forum/api/t/{tid}").json()
        assert topic["posts"][0]["html"] == "<p>hi</p>" and not topic["may_post"]  # cleaned; he only reads
        hi = {**csrf(ion), "Content-Type": "application/json"}
        assert ion.post(f"/forum/api/t/{tid}/reply", content='{"body": "eu"}', headers=hi).status_code == 404
        r = ana.post(f"/forum/api/t/{tid}/reply", content='{"body": "a doua"}', headers=h)
        assert r.json()["post"] and len(ion.get(f"/forum/api/t/{tid}").json()["posts"]) == 2
        p = forum.posts(db, tid, page=1, per_page=5)[0][1]
        t = ion.post(f"/forum/api/p/{p.id}/thanks", headers=hi).json()
        assert t == {"thanked": True, "thanks": 1}
        moderation.mute(db, ana.uid, 1, None)
        r = ana.post(f"/forum/api/t/{tid}/reply", content='{"body": "iar"}', headers=h)
        assert r.status_code == 400 and "error" in r.json()
