"""What members are told: topics and boards followed, notices of replies, new topics, quotes and
mentions (never to oneself, never from a board one may not read), read on the page, a member's
choices, their device's address and the daily mail."""

from fastapi.testclient import TestClient
from nest_forum import notify
from nest_forum import service as forum
from test_forum_messages import csrf
from test_forum_scopes import SCOPE, app, signed_in  # noqa: F401 - the fixture

__all__ = ["app"]


def _db(app):  # noqa: F811
    return app.state.nest.bindings.get("nest.db")


def _kinds(db, uid):
    return [n.kind for n, _p, _t in notify.notices(db, uid)]


def test_replies_quotes_and_mentions_tell_those_concerned_once(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        app.state.nest.settings.set("forum.public_names", "account")
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana Pop")
        ion = signed_in(app, "ion@example.org", name="Ion")
        vlad = signed_in(app, "vlad@example.org", name="Vlad")
        ana.post(f"/forum/{b.slug}/new", data={"title": "Hello", "body": "first"}, headers=csrf(ana))
        (t,), _ = forum.topics(db, b.id, page=1, per_page=5)
        assert notify.follows_topic(db, ana.uid, t.id)  # one follows what one starts
        first = forum.posts(db, t.id, page=1, per_page=5)[0][0]
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "a reply"}, headers=csrf(ion))
        assert _kinds(db, ana.uid) == ["reply"] and _kinds(db, ion.uid) == []  # never oneself
        body = f'<blockquote><p><a href="/forum/p/{first.id}">Ana Pop</a> wrote:</p><p>first</p></blockquote><p>yes, @Ana Pop and @Vlad!</p>'
        vlad.post(f"/forum/t/{t.id}/reply", data={"body": body}, headers=csrf(vlad))
        assert _kinds(db, ana.uid)[0] == "mention"  # named and quoted and following: told once, the strongest
        assert len(_kinds(db, ana.uid)) == 2
        assert _kinds(db, ion.uid) == ["reply"]  # he follows it now (he wrote in it)
        assert _kinds(db, vlad.uid) == []
        bar = ana.get("/forum/").text
        assert 'href="/forum/notices"' in bar and '<span class="badge new">2</span>' in bar
        page = ana.get("/forum/notices").text
        assert "Vlad" in page and "Hello" in page
        ana.get(f"/forum/t/{t.id}/{t.slug}")  # the posts seen: their notices read
        assert notify.unread_count(db, ana.uid) == 0


def test_a_board_followed_tells_of_new_topics_and_a_scope_keeps_its_own(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        b = forum.ensure_board(db, "Propuneri")
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        ion.post(f"/forum/{b.slug}/follow", data={"on": "1"}, headers=csrf(ion))
        ana.post(f"/forum/{b.slug}/new", data={"title": "Idea", "body": "x"}, headers=csrf(ana))
        assert _kinds(db, ion.uid) == ["topic"]
        ion.post(f"/forum/{b.slug}/follow", data={"on": "0"}, headers=csrf(ion))
        assert not notify.follows_board(db, ion.uid, b.id)
        # an assembly's board: one not of it is never told, even named
        made = app.state.nest.lookup("forum.board", {"scope": SCOPE, "title": "Sfatul obștii"})
        app.members["read"] |= {ana.uid}
        app.members["post"] |= {ana.uid}
        ana.post(f"/forum/{made['slug']}/new", data={"title": "Vatra", "body": "@Ion come"}, headers=csrf(ana))
        assert _kinds(db, ion.uid) == ["topic"]  # (only the one before)


def test_a_member_s_choices_and_the_daily_mail(app, monkeypatch):  # noqa: F811
    db = _db(app)
    sent = []
    with TestClient(app):
        b = forum.ensure_board(db, "General")
        ana = signed_in(app, "ana@example.org", name="Ana")
        ion = signed_in(app, "ion@example.org", name="Ion")
        ana.post("/forum/settings", data={"email_daily": "1"}, headers=csrf(ana))  # auto_follow off
        p = notify.prefs(db, ana.uid)
        assert p.email_daily and not p.auto_follow
        ana.post(f"/forum/{b.slug}/new", data={"title": "Hello", "body": "first"}, headers=csrf(ana))
        (t,), _ = forum.topics(db, b.id, page=1, per_page=5)
        assert not notify.follows_topic(db, ana.uid, t.id)
        ana.post(f"/forum/t/{t.id}/follow", data={"on": "1"}, headers=csrf(ana))
        ion.post(f"/forum/t/{t.id}/reply", data={"body": "hi"}, headers=csrf(ion))
        assert "Hello" in ana.get("/forum/settings").text  # what she follows
        from nest_forum import jobs

        from nest import mail

        monkeypatch.setattr(mail, "send", lambda to, subject, text, *a, **k: sent.append((to, subject, text)) or True)

        notify.daily(db, emails=lambda ids: {ana.uid: "ana@example.org"} if ana.uid in ids else {},
                     send=lambda to, s, x: sent.append((to, s, x)) or True,
                     words=lambda uid, rows: ("subject", "\n".join(t.title for _n, _p, t in rows)))
        assert sent == [("ana@example.org", "subject", "Hello")]
        notify.daily(db, emails=lambda ids: {ana.uid: "ana@example.org"}, send=lambda *a: sent.append(a) or True,
                     words=lambda uid, rows: ("s", "x"))
        assert len(sent) == 1  # mailed once
        assert jobs.daily  # (the job the scheduler runs, at 08:00)


def test_a_device_given_for_notices(app):  # noqa: F811
    db = _db(app)
    with TestClient(app):
        ana = signed_in(app, "ana@example.org", name="Ana")
        h = {**csrf(ana), "Content-Type": "application/json"}
        ana.post("/forum/push", content='{"endpoint": "https://push.example.org/abc"}', headers=h)
        assert notify.endpoints(db, ana.uid) == ["https://push.example.org/abc"] and notify.prefs(db, ana.uid).push
        ana.post("/forum/push", content='{"endpoint": "http://not-https"}', headers=h)
        assert notify.endpoints(db, ana.uid) == ["https://push.example.org/abc"]
        ana.post("/forum/push", content='{"endpoint": "https://push.example.org/abc", "off": true}', headers=h)
        assert notify.endpoints(db, ana.uid) == [] and not notify.prefs(db, ana.uid).push
