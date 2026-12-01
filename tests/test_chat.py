"""The chat, on the hello application: the site's rooms for members, talks between two, live
delivery, history, blocks, reports and their judging, the limits."""

from nest_chat import service
from test_forum_messages import app, client, csrf, listen  # noqa: F401 - the shared fixtures


def test_a_room_for_members_and_a_talk_between_two(app):  # noqa: F811
    with (
        client(app, "ana@example.ro", name="Ana") as ana,
        client(app, "ion@example.ro", name="Ion") as ion,
        client(app) as guest,
    ):
        assert guest.get("/taifas/site.room.sat/messages", follow_redirects=False).status_code in (
            303,
            401,
        )  # members only
        heard = listen(app, "chat.room.site.room.sat")
        m = ana.post(
            "/taifas/site.room.sat", json={"body": "Bună seara!"}, headers=csrf(ana)
        ).json()
        assert m["name"] == "Ana" and m["speaker"].startswith("u")
        assert [e for e in heard() if e[0] == "chat"]  # live, to whoever has the room open
        got = ion.get("/taifas/site.room.sat/messages").json()
        assert [x["body"] for x in got["messages"]] == ["Bună seara!"] and got["write"]
        assert (
            ana.post("/taifas/site.room.sat", json={"body": "  "}, headers=csrf(ana)).status_code
            == 400
        )
        assert (
            ana.post(
                "/taifas/site.room.sat", json={"body": "x" * 501}, headers=csrf(ana)
            ).status_code
            == 400
        )

        # a talk between two: only they enter; it is kept, with what each has not read
        a, i = m["speaker"], ion.get("/taifas/site.room.sat/messages").json()["me"]["speaker"]
        talk = f"site.talk.{a}.{i}"
        assert guest.get(f"/taifas/{talk}/messages", follow_redirects=False).status_code in (
            303,
            401,
        )
        inbox = listen(app, f"chat.inbox.{i}")
        r = ana.post(f"/taifas/{talk}", json={"body": "Vii la hram?"}, headers=csrf(ana))
        assert r.status_code == 200, r.text
        assert [e for e in inbox() if e[0] == "chat"]  # Ion is told
        (t,) = service.talks(ion.db, [i])
        assert t["name"] == "Ana" and t["unread"] == 1 and t["last"]["body"] == "Vii la hram?"
        ion.get(f"/taifas/{talk}/messages")  # read
        assert service.talks(ion.db, [i])[0]["unread"] == 0
        with client(app, "vlad@example.ro", name="Vlad") as vlad:
            assert vlad.get(f"/taifas/{talk}/messages").status_code == 404  # not one of the two

        # Ion blocks Ana: her messages no longer show for him; he reports one; a moderator hides it
        ion.post("/taifas/block", json={"speaker": a}, headers=csrf(ion))
        assert ion.get("/taifas/site.room.sat/messages").json()["messages"] == []
        assert (
            ion.post(
                f"/taifas/report/{m['id']}", json={"reason": "vulgar"}, headers=csrf(ion)
            ).status_code
            == 200
        )
        assert service.waiting(ion.db) == 1
        service.judge(ion.db, m["id"], hide=True)
        assert service.waiting(ion.db) == 0
        ion.post("/taifas/block", json={"speaker": a, "on": False}, headers=csrf(ion))
        assert ion.get("/taifas/site.room.sat/messages").json()["messages"] == []  # hidden for all


def test_a_speaker_says_only_so_much_a_minute():
    from nest_chat.service import ChatError, _limit

    for k in range(3):
        _limit("u-test", 3, now=100 + k)
    try:
        _limit("u-test", 3, now=110)
        raise AssertionError("a fourth in the minute")
    except ChatError:
        pass
    _limit("u-test", 3, now=170)  # a minute on: again
