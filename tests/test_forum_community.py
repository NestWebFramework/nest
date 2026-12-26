"""The forum's community side (profiles, thanks, pictures, polls), and what members write never
running as markup anywhere: bodies cleaned, every other word escaped, pictures made anew."""

import io

import pytest
from fastapi.testclient import TestClient
from nest_forum import community, moderation, web
from nest_forum import service as forum
from nest_forum.service import ForumError
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]

EVIL = '<script>alert(1)</script>'


def _db(app):  # noqa: F811
    return app.state.nest.bindings.get("nest.db")


class Shelf:
    """A storage in memory (what nest.storage keeps)."""

    def __init__(self):
        self.kept = {}

    def put(self, key, data, content_type=""):
        self.kept[key] = (data, content_type)

    def delete(self, key):
        self.kept.pop(key, None)


def _picture(fmt="JPEG", exif=True, size=(2400, 1200)):
    from PIL import Image

    img = Image.new("RGB", size, (120, 80, 40))
    out = io.BytesIO()
    kw = {}
    if exif and fmt == "JPEG":
        ex = Image.Exif()
        ex[0x010F] = "SecretCamera"  # Make
        ex[0x8825] = {2: (45.0, 30.0, 0.0)}  # GPS
        kw["exif"] = ex.tobytes()
    img.save(out, fmt, **kw)
    return out.getvalue()


def test_profiles_thanks_and_a_profile_page(app):  # noqa: F811
    db = _db(app)
    with TestClient(app) as guest:
        app.state.nest.settings.set("forum.public_names", "account")
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        ana.post("/forum/settings", data={"part": "profile", "signature": "  din   Brașov  "}, headers=csrf(ana))
        assert community.profile(db, ana.uid).signature == "din Brașov"
        t, p = forum.start_topic(db, b, ana.uid, "Hello", "first")
        page = ion.get(f"/forum/t/{t.id}/{t.slug}").text
        assert "din Brașov" in page and f'href="/forum/u/{ana.uid}"' in page
        ion.post(f"/forum/p/{p.id}/thanks", headers=csrf(ion))
        assert community.thanks_of(db, [p.id], ion.uid) == ({p.id: 1}, {p.id})
        assert ana.post(f"/forum/p/{p.id}/thanks", headers=csrf(ana)).status_code == 400  # not one's own
        prof = guest.get(f"/forum/u/{ana.uid}").text
        assert "Ana" in prof and "din Brașov" in prof and "Hello" in prof
        ion.post(f"/forum/p/{p.id}/thanks", headers=csrf(ion))  # taken back
        assert community.thanks_of(db, [p.id], ion.uid) == ({}, set())
        app.state.nest.settings.set("forum.public_names", "known_as")
        assert guest.get(f"/forum/u/{ana.uid}").status_code == 404  # a game's characters: no account profile


def test_a_poll_with_a_topic(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "Propuneri")
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        r = ana.post(f"/forum/{b.slug}/new", data={"title": "Mori", "body": "x", "poll_question": "Unde?",
                                                   "poll_options": "Doar una"}, headers=csrf(ana))
        assert r.status_code == 400  # two choices at least
        ana.post(f"/forum/{b.slug}/new", data={"title": "Mori", "body": "x", "poll_question": "Unde?",
                                               "poll_options": "La râu\nPe deal\n\n"}, headers=csrf(ana))
        (t,), _ = forum.topics(db, b.id, page=1, per_page=5)
        poll = community.poll(db, t.id, ion.uid)
        assert poll["question"] == "Unde?" and [o["text"] for o in poll["options"]] == ["La râu", "Pe deal"]
        first, second = poll["options"][0]["id"], poll["options"][1]["id"]
        ion.post(f"/forum/t/{t.id}/vote", data={"option": first}, headers=csrf(ion))
        ion.post(f"/forum/t/{t.id}/vote", data={"option": second}, headers=csrf(ion))  # changed, not twice
        poll = community.poll(db, t.id, ion.uid)
        assert poll["total"] == 1 and poll["mine"] == second
        assert ion.post(f"/forum/t/{t.id}/poll", data={"closed": "1"}, headers=csrf(ion)).status_code == 403
        ana.post(f"/forum/t/{t.id}/poll", data={"closed": "1"}, headers=csrf(ana))
        assert ion.post(f"/forum/t/{t.id}/vote", data={"option": first}, headers=csrf(ion)).status_code == 400
        page = ion.get(f"/forum/t/{t.id}/{t.slug}").text
        assert "Unde?" in page and "1 vote ·" in page and "1 votes" not in page
        # edited by its author: the question and a choice reworded, a choice added; the vote stays on its choice
        assert ion.get(f"/forum/t/{t.id}/poll/edit").status_code == 403  # not his
        assert "Edit the poll" in ana.get(f"/forum/t/{t.id}/{t.slug}").text or "Schimbă sondajul" in ana.get(f"/forum/t/{t.id}/{t.slug}").text
        assert ana.get(f"/forum/t/{t.id}/poll/edit").status_code == 200
        done = ana.post(f"/forum/t/{t.id}/poll/edit", data={"question": "Unde ne vedem?", f"option_{first}": "La râul mare",
                        f"option_{second}": "Pe deal", "new_option": ["În sat", ""]}, headers=csrf(ana), follow_redirects=False)
        assert done.status_code == 303, done.text
        poll = community.poll(db, t.id, ion.uid)
        assert poll["question"] == "Unde ne vedem?" and [o["text"] for o in poll["options"]] == ["La râul mare", "Pe deal", "În sat"]
        assert poll["mine"] == second and poll["total"] == 1  # (no vote moved or lost)
        kept = ana.post(f"/forum/t/{t.id}/poll/edit", data={"question": "Unde ne vedem?", "remove": str(second)}, headers=csrf(ana))
        assert kept.status_code == 400 and len(community.poll(db, t.id, None)["options"]) == 3  # a chosen one stays
        third = community.poll(db, t.id, None)["options"][2]["id"]
        ana.post(f"/forum/t/{t.id}/poll/edit", data={"question": "Unde ne vedem?", "remove": str(third)}, headers=csrf(ana))
        assert [o["text"] for o in community.poll(db, t.id, None)["options"]] == ["La râul mare", "Pe deal"]  # no one chose it: gone
        assert ion.post(f"/forum/t/{t.id}/poll/edit", data={"question": "x"}, headers=csrf(ion)).status_code == 403


def test_pictures_are_made_anew_without_what_they_carried(app, monkeypatch):  # noqa: F811
    limits = community.Limits()
    data, w, h = community.encode(_picture(), limits.most_px)
    from PIL import Image

    img = Image.open(io.BytesIO(data))
    assert img.format == "WEBP" and max(img.size) == limits.most_px
    assert not img.getexif() and b"SecretCamera" not in data  # no camera, no place
    with pytest.raises(ForumError):
        community.encode(b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', 100)  # no SVG
    with pytest.raises(ForumError):
        community.encode(b"GIF89a" + b"\x00" * 20, 100)  # not a picture at all
    with pytest.raises(ForumError):
        community.encode(b"x" * (limits.most_bytes + 1), 100)
    with pytest.raises(ForumError):
        community.encode(_picture("GIF", exif=False, size=(20, 20)), 100)  # not a kind taken by default
    db = _db(app)
    shelf = Shelf()
    monkeypatch.setattr(web, "storage_of", lambda request: shelf)
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        files = [("images", ("a.jpg", _picture(), "image/jpeg")), ("images", ("b.png", _picture("PNG", exif=False, size=(50, 40)), "image/png"))]
        r = ana.post(f"/forum/{b.slug}/new", data={"title": "Off", "body": "x"}, files=files, headers=csrf(ana))
        assert r.status_code == 400  # pictures off by default: none taken, no topic
        assert forum.topics(db, b.id, page=1, per_page=5)[1] == 0
        app.state.nest.settings.set("forum.pictures", True)
        r = ana.post(f"/forum/{b.slug}/new", data={"title": "Poze", "body": "x"}, files=files, headers=csrf(ana))
        assert r.status_code in (200, 303), r.text[-300:]
        (t,), _ = forum.topics(db, b.id, page=1, per_page=5)
        p = forum.posts(db, t.id, page=1, per_page=5)[0][0]
        kept = community.images_of(db, [p.id])[p.id]
        assert len(kept) == 2 and all(k.key.startswith("forum/posts/") and k.key.endswith(".webp") for k in kept)
        assert all(ct == "image/webp" for _d, ct in shelf.kept.values())
        bad = [("images", ("x.svg", b"<svg onload=alert(1)/>", "image/svg+xml"))]
        r = ana.post(f"/forum/t/{t.id}/reply", data={"body": "more"}, files=bad, headers=csrf(ana))
        assert r.status_code == 400 and forum.topic(db, t.id).posts == 1  # nothing kept of it
        ana.post("/forum/settings", data={"part": "profile", "signature": ""},
                 files=[("avatar", ("me.jpg", _picture(), "image/jpeg"))], headers=csrf(ana))
        assert community.profile(db, ana.uid).avatar.startswith("forum/avatars/")


def test_a_profile_keeps_one_picture_and_takes_so_many_an_hour(app, monkeypatch):  # noqa: F811
    """The picture before goes with its file (unless another profile has the same), as it is changed,
    taken off or its account deleted; the tries of an hour are counted before a picture is read."""
    db = _db(app)
    shelf = Shelf()
    monkeypatch.setattr(web, "storage_of", lambda request: shelf)
    monkeypatch.setattr(app.state.nest.bindings, "by_interface", {**app.state.nest.bindings.by_interface,
                                                                  "nest.storage": [type("One", (), {"impl": shelf})]})
    with TestClient(app):
        app.state.nest.settings.set("forum.avatar_tries", 4)
        ana, ion = signed_in(app, "ana@example.org", name="Ana"), signed_in(app, "ion@example.org", name="Ion")

        def send(who, side=None, data=None):
            files = [("avatar", ("me.png", data or _picture("PNG", exif=False, size=(side, side)), "image/png"))] if side or data else None
            r = who.post("/forum/settings", data={"part": "profile", "signature": "", **({} if files else {"avatar_off": "1"})},
                         files=files, headers=csrf(who), follow_redirects=False)
            assert r.status_code == 303
            return "error=" not in r.headers["location"]

        assert send(ana, 40) and send(ion, 40) and len(shelf.kept) == 1  # the same picture: one file
        shared = community.profile(db, ion.uid).avatar
        assert send(ana, 50) and set(shelf.kept) == {shared, community.profile(db, ana.uid).avatar}
        assert send(ana, 60) and len(shelf.kept) == 2  # the one of 50 is gone, his is not
        assert send(ion) and set(shelf.kept) == {community.profile(db, ana.uid).avatar}  # taken off
        assert not send(ana, data=b"not a picture")  # refused, and counted: the fourth
        monkeypatch.setattr(community, "encode", lambda *a, **k: pytest.fail("read"))
        assert not send(ana, 70) and len(shelf.kept) == 1  # not even read
        app.state.nest.gather("account.forget", ana.uid)
        assert shelf.kept == {} and community.profile(db, ana.uid).avatar == ""


def test_nothing_a_member_writes_runs_as_markup(app):  # noqa: F811
    """Every word a member gives, wherever it shows, is escaped; a post's markup is cleaned."""
    db = _db(app)
    with TestClient(app) as guest:
        app.state.nest.settings.set("forum.public_names", "account")
        b = forum.ensure_board(db, "Propuneri")
        forum.update_board(db, b.id, title="Propuneri", description="", statuses=f"Primită,{EVIL}")
        evil = signed_in(app, "evil@example.org", name="Rău")
        mod = signed_in(app, "mod@example.org", roles=("moderator",), name="Mod")
        evil.post("/forum/settings", data={"part": "profile", "signature": EVIL}, headers=csrf(evil))
        body = ('<p>hi <img src=x onerror=alert(1)> <a href="javascript:alert(1)">x</a> <a href="https://ok.example">ok</a>'
                '<iframe src="https://evil.example"></iframe><style>body{display:none}</style></p>')
        evil.post(f"/forum/{b.slug}/new", data={"title": EVIL, "body": body, "poll_question": EVIL,
                                               "poll_options": f"{EVIL}\nbine"}, headers=csrf(evil))
        (t,), _ = forum.topics(db, b.id, page=1, per_page=5)
        p = forum.posts(db, t.id, page=1, per_page=5)[0][0]
        moderation.set_status(db, t.id, EVIL)
        moderation.report(db, p.id, mod.uid, EVIL)
        evil.post(f"/forum/t/{t.id}/reply", data={"body": f"@{EVIL} {EVIL}"}, headers=csrf(evil))
        pages = [
            guest.get(f"/forum/t/{t.id}/{t.slug}").text,
            guest.get(f"/forum/{b.slug}/").text,
            guest.get("/forum/").text,
            guest.get("/forum/recent").text,
            guest.get(f"/forum/search?q={EVIL}").text,
            guest.get(f"/forum/u/{evil.uid}").text,
            mod.get("/forum/reports").text,
            mod.get("/forum/notices").text,
        ]
        for page in pages:
            assert "<script>alert(1)" not in page
            assert "onerror" not in page and "javascript:alert" not in page
            assert "<iframe" not in page and "<style>body" not in page
        topic = pages[0]
        assert "&lt;script&gt;" in topic and 'href="https://ok.example"' in topic and 'rel="nofollow noopener' in topic


def test_the_pictures_limits(app, monkeypatch):  # noqa: F811
    """Each limit of the settings: per post, a member's whole, the forum's whole, the kinds, the weight."""
    db = _db(app)
    shelf = Shelf()
    monkeypatch.setattr(web, "storage_of", lambda request: shelf)
    with TestClient(app):
        app.state.nest.settings.set("forum.pictures", True)
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        t, _p = forum.start_topic(db, b, ana.uid, "Poze", "x")
        pic = lambda c: ("images", (f"{c}.png", _picture("PNG", exif=False, size=(300 + c, 200)), "image/png"))  # noqa: E731
        r = ana.post(f"/forum/t/{t.id}/reply", data={"body": "3"}, files=[pic(1), pic(2), pic(3)], headers=csrf(ana))
        assert r.status_code == 400  # two a post by default
        app.state.nest.settings.set("forum.picture_types", "png,gif")
        assert community.Limits.of({"picture_types": "png,gif"}).types == ("PNG", "GIF")
        r = ana.post(f"/forum/t/{t.id}/reply", data={"body": "jpeg"}, files=[("images", ("a.jpg", _picture(size=(40, 40)), "image/jpeg"))], headers=csrf(ana))
        assert r.status_code == 400  # not a kind taken now
        r = ana.post(f"/forum/t/{t.id}/reply", data={"body": "ok"}, files=[pic(4)], headers=csrf(ana))
        assert r.status_code in (200, 303)
        kept = community.kept_bytes(db)
        assert kept > 0 and community.kept_bytes(db, ana.uid) == kept
        monkeypatch.setattr(community.Limits, "of", classmethod(lambda cls, st: cls(types=("PNG",), member_bytes=kept + 10)))
        r = ana.post(f"/forum/t/{t.id}/reply", data={"body": "more"}, files=[pic(5)], headers=csrf(ana))
        assert r.status_code == 400 and "pictures" in r.text.lower()  # her share is full
        monkeypatch.setattr(community.Limits, "of", classmethod(lambda cls, st: cls(types=("PNG",), total_bytes=kept + 10)))
        ion = signed_in(app, "ion@example.org", name="Ion")
        r = ion.post(f"/forum/t/{t.id}/reply", data={"body": "mine"}, files=[pic(6)], headers=csrf(ion))
        assert r.status_code == 400  # the forum's whole is full
        monkeypatch.setattr(community.Limits, "of", classmethod(lambda cls, st: cls(types=("PNG",), most_bytes=100)))
        r = ion.post(f"/forum/t/{t.id}/reply", data={"body": "heavy"}, files=[pic(7)], headers=csrf(ion))
        assert r.status_code == 400  # heavier than taken
