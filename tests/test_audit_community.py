"""What the team does to the members' writing and to the site's pages, in the audit log: a row before each act,
the account it concerns, a reason where the site asks one, a refusal said, the words of what was hidden or
deleted only beside the row (they go with the account), and everything told in words."""

import json
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nest_auth.models import AuditEntry, AuditWords
from nest_auth.sessions import create_user, remove_account
from nest_chat import service as chat
from nest_comments import service as comments
from nest_contact import service as contact
from nest_content import service as content
from nest_content.models import Entry
from nest_forum import moderation
from nest_forum import service as forum
from nest_issues import service as issues
from nest_issues import tokens
from nest_messages import send_dispatch
from nest_messages import service as messages
from nest_messages.models import Message
from nest_rating import service as rating
from sqlalchemy import select

from nest import create_app
from nest.bind import env_name

MODULES = Path(__file__).parents[1] / "modules"
PASSWORD = "correct horse battery"
APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base, languages: [%s]}
modules:
  - {name: content, route: /}
  - {name: admin, route: /admin}
  - {name: auth, route: /cont, config: {audit_reasons: %s}}
  - {name: media, route: /media}
  - {name: seo, route: /seo}
  - {name: chat, route: /chat}
  - {name: messages, route: /letters}
  - {name: comments, route: /comments}
  - {name: forum, route: /forum}
  - {name: issues, route: /issues}
  - {name: contact, route: /contact}
  - {name: rating, route: /rating}
bind:
  nest.db: {providers: [db-sqlite]}
  nest.search: {providers: [search-sqlite]}
  nest.storage: {providers: [storage-local]}
"""


class Person:
    def __init__(self, app, db, name, roles=()):
        self.c = TestClient(app, follow_redirects=False, headers={"accept": "text/html"})
        self.id = create_user(db, f"{name}@example.org", PASSWORD, name=name.title(), roles=roles).id
        self.get = self.c.get
        assert self.send("/cont/login", email=f"{name}@example.org", password=PASSWORD).status_code == 303

    def send(self, path, json=None, **data):
        self.c.get("/healthz")
        token = self.c.cookies["nest_csrf"]
        if json is not None:
            return self.c.post(path, json=json, headers={"X-CSRF-Token": token, "accept": "application/json"})
        return self.c.post(path, data={"csrf_token": token, **data})


@pytest.fixture
def make(tmp_path):
    opened = []

    def build(reasons=True, language="en"):
        root = tmp_path / "site"
        root.mkdir()
        (root / "module.yml").write_text(textwrap.dedent(APP % (language, str(reasons).lower())), encoding="utf-8")
        token, kept = tokens.make()
        app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"),
                                        env_name("site", "issues", "keeper_token_hash"): kept})  # fmt: skip
        main = TestClient(app)
        main.__enter__()
        opened.append(main)
        site = type("Site", (), {})()
        site.app, site.nest, site.token, site.main = app, app.state.nest, token, main
        site.db = db = app.state.nest.bindings.get("nest.db")
        site.ana, site.ion = Person(app, db, "ana"), Person(app, db, "ion")
        site.mod = Person(app, db, "mod", ("moderator",))
        site.root = Person(app, db, "root", ("admin",))
        opened[-1].site = site
        return site

    yield build
    for c in opened:  # whatever a test did, each act of these modules has its words
        named = {code for _module, acts in c.site.nest.gather_named("audit.acts") for code in acts}
        assert {r.action for r in rows(c.site)} <= named | {"auth.accounts"}
        c.__exit__(None, None, None)


def rows(site):
    with site.db.session() as s:
        return list(s.scalars(select(AuditEntry).order_by(AuditEntry.id)))


def last(site):
    """(action, target, account, judged, reason, outcome) of the newest row ("asked": the row before an act; it
    was done, when no other follows)."""
    r = rows(site)[-1]
    return r.action, r.target, r.account, r.judged, r.reason, r.outcome


def words(site, row=None):
    with site.db.session() as s:
        w = s.get(AuditWords, (row or rows(site)[-1]).id)
        return (w.before, w.after, w.account) if w is not None else None


# --- the chat ---------------------------------------------------------------------------------------------


def _chat(site):
    m = chat.say(site.db, "site.room", f"u{site.ana.id}", "Ana", "a rude word", user_id=site.ana.id)
    chat.report(site.db, m["id"], site.ion.id, "rude")
    return m["id"]


def test_a_chat_message_hidden_and_a_writer_stopped(make, monkeypatch):
    site = make()
    m = _chat(site)
    asked = site.mod.send(f"/admin/chat/{m}", do="hide")
    assert asked.status_code == 400 and 'name="why"' in asked.text and not rows(site)
    assert 'name="judged" required' in site.mod.get("/admin/chat/").text
    assert site.mod.send(f"/admin/chat/{m}", do="hide", judged="insult").status_code == 303
    assert last(site) == ("chat.hide", f"chat.message:{m}", site.ana.id, "insult", "", "asked")
    assert words(site) == ("a rude word", "", site.ana.id) and "rude" not in rows(site)[-1].before
    assert site.mod.send(f"/admin/chat/{m}", do="keep", judged="nothing").status_code == 303
    assert last(site)[0] == "chat.keep" and words(site) is None
    assert site.mod.send("/admin/chat/999", do="hide", judged="insult").status_code == 404
    # stopped from writing: from the panel, and from a message's menu (JSON)
    assert site.mod.send(f"/admin/chat/mute/{m}", hours="24", why="three times today").status_code == 303
    assert last(site) == ("chat.mute", f"account:{site.ana.id}", site.ana.id, "", "three times today", "asked")
    n = len(rows(site))
    r = site.mod.send(f"/chat/mute/{m}", json={"hours": 24})
    assert r.status_code == 400 and "Say why." in r.text and len(rows(site)) == n
    assert site.mod.send(f"/chat/mute/{m}", json={"hours": 24, "reason": "and again"}).status_code == 200
    assert last(site)[4] == "and again"
    assert site.mod.send(f"/chat/unmute/{site.ana.id}", json={"reason": "a mistake"}).status_code == 200
    assert last(site)[:2] == ("chat.unmute", f"account:{site.ana.id}")


def test_the_short_list_of_reasons_is_in_the_reader_s_language(make):
    """The list is auth's, the forms are the modules': its words are found from any of them."""
    site = make(language="ro")
    _chat(site)
    page = site.mod.get("/admin/chat/").text
    listed = page[page.index('name="judged"'):].split("</select>")[0]
    assert "Jignire" in listed and "Nimic rău" in listed
    assert not [w for w in ("Insult<", "Threat", "Advert", "Nothing wrong") if w in listed]


def test_a_message_nobody_reported_is_not_opened_by_its_number(make):
    site = make()
    private = chat.say(site.db, "talk:1-2", f"u{site.ana.id}", "Ana", "for your eyes only", user_id=site.ana.id)["id"]
    r = site.mod.send(f"/admin/chat/{private}", do="hide", judged="insult")
    assert r.status_code == 404 and "for your eyes" not in r.text and not rows(site)
    assert chat.reported(site.db, private) is None
    with site.db.session() as s:
        assert not s.get(chat.ChatMessage, private).hidden


def test_nothing_is_hidden_when_the_row_cannot_be_written(make, monkeypatch):
    from nest_auth import audit  # noqa: PLC0415

    site = make(reasons=False)
    m = _chat(site)

    def broken(*_a, **_k):
        raise RuntimeError("no room left")

    monkeypatch.setattr(audit, "_keep", broken)
    assert site.mod.send(f"/admin/chat/{m}", do="hide").status_code in (303, 503)
    assert not chat.reported(site.db, m).hidden


def test_a_site_that_asks_no_reasons_records_without_one(make):
    site = make(reasons=False)
    m = _chat(site)
    assert site.mod.send(f"/admin/chat/{m}", do="hide").status_code == 303
    assert last(site) == ("chat.hide", f"chat.message:{m}", site.ana.id, "", "", "asked")
    assert site.mod.send(f"/chat/mute/{m}", json={"hours": 24}).status_code == 200


# --- letters, comments ------------------------------------------------------------------------------------------


def test_a_reported_letter_hidden_or_kept(make):
    site = make()
    site.ana.send("/letters/new", to="ion@example.org", subject="Hello", body="a rude letter")
    d = send_dispatch(site.nest, "official", site.ana.id, [site.ion.id], "Taxes", "They go up.", seal="Office",
                      sender_name="Ana", reply_to=site.ana.id)  # fmt: skip
    with site.db.session() as s:
        m = s.scalars(select(Message.id)).one()
    assert site.mod.send(f"/admin/messages/{m}", do="hide", judged="insult").status_code == 404 and not rows(site)
    messages.report(site.db, m, site.ion.id, "rude")
    messages.report_dispatch(site.db, d.id, site.ion.id, "untrue")
    assert site.mod.get("/admin/messages/").text.count('name="judged" required') == 2
    assert site.mod.send(f"/admin/messages/{m}", do="hide", judged="insult").status_code == 303
    assert last(site)[:4] == ("messages.hide", f"messages.message:{m}", site.ana.id, "insult")
    assert words(site) == ("a rude letter", "", site.ana.id)
    # none of the list: in one's own words, asked for on the panel's page
    other = site.mod.send(f"/admin/messages/d/{d.id}", do="hide", judged="other")
    assert other.status_code == 400 and 'name="judged" value="other"' in other.text
    assert site.mod.send(f"/admin/messages/d/{d.id}", do="hide", judged="other", why="not theirs to say").status_code == 303
    assert last(site)[:5] == ("messages.hide", f"messages.dispatch:{d.id}", site.ana.id, "", "not theirs to say")
    assert words(site)[0] == "Taxes\n\nThey go up."


def test_a_comment_published_marked_as_an_advert_or_deleted(make):
    site = make()

    def comment(body, user=None):
        from nest_comments.models import Comment  # noqa: PLC0415

        with site.db.session() as s, s.begin():
            c = Comment(subject="content.entry:1", user_id=user, author_name="Ana", body=body, status="pending")
            s.add(c)
            s.flush()
            return c.id

    c, guest = comment("buy now", site.ana.id), comment("a guest's words")
    page = site.mod.get("/admin/comments/").text
    assert "hx-post" not in page and 'name="judged"' in page  # (the reason is asked on a page: no fragment)
    assert site.mod.send(f"/admin/comments/{c}/status", status="approved").status_code == 303
    assert last(site) == ("comments.approved", f"comments.comment:{c}", site.ana.id, "", "", "asked") and words(site) is None
    assert site.mod.send(f"/admin/comments/{c}/status", status="spam").status_code == 303
    assert last(site)[3] == "advert" and words(site) == ("buy now", "", site.ana.id)
    assert site.mod.send(f"/admin/comments/{c}/status", status="deleted").status_code == 400
    assert site.mod.send(f"/admin/comments/{guest}/status", status="deleted", judged="insult").status_code == 303
    assert rows(site)[-1].words_print and words(site) is None  # no account whose going would erase them
    n = len(rows(site))
    assert site.mod.send(f"/admin/comments/{c}/status", status="gone").status_code == 400
    assert [r.outcome for r in rows(site)[n:]] == ["asked", "refused"]
    assert comments.comment(site.db, c).status == "spam"


# --- the forum, on its own pages ------------------------------------------------------------------------------------


def test_the_forum_asks_for_the_reason_on_a_page_of_its_own(make):
    site = make()
    b = forum.ensure_board(site.db, "General")
    t, p = forum.start_topic(site.db, b, site.ana.id, "Good day", "something rude")
    asked = site.mod.send(f"/forum/p/{p.id}/hide", hidden="1", back="reports")
    assert asked.status_code == 400 and not rows(site) and not forum.post(site.db, p.id).hidden
    assert 'name="judged"' in asked.text and 'name="back" value="reports"' in asked.text and f'action="/forum/p/{p.id}/hide"' in asked.text
    assert 'role="alert"' not in asked.text
    again = site.mod.send(f"/forum/p/{p.id}/hide", hidden="1", why="as ana@example.org said")
    assert again.status_code == 400 and "No email in the reason" in again.text and not rows(site)
    assert "Say why." in site.mod.send(f"/forum/p/{p.id}/hide", hidden="1", why="").text
    assert site.mod.send(f"/forum/p/{p.id}/hide", hidden="1", judged="insult").status_code == 303
    assert last(site) == ("forum.post_hide", f"forum.post:{p.id}", site.ana.id, "insult", "", "asked")
    assert words(site) == ("something rude", "", site.ana.id)
    assert site.mod.send(f"/forum/p/{p.id}/hide", hidden="0", why="read again").status_code == 303
    assert last(site)[0] == "forum.post_show" and words(site) is None
    # its reports: hidden or kept from one form
    moderation.report(site.db, p.id, site.ion.id, "rude")
    queue = site.mod.get("/forum/reports").text
    assert 'name="judged" required' in queue and f'formaction="/forum/reports/{p.id}/keep"' in queue
    assert site.mod.send(f"/forum/reports/{p.id}/keep", hidden="1", judged="nothing").status_code == 303
    assert last(site)[:4] == ("forum.post_keep", f"forum.post:{p.id}", site.ana.id, "nothing")
    assert not moderation.open_reports(site.db) and not forum.post(site.db, p.id).hidden
    # the topic: pinned with no reason, hidden with one, its title and first words kept beside
    assert site.mod.send(f"/forum/t/{t.id}/moderate", action="pin").status_code == 303
    assert last(site)[0] == "forum.topic_pin"
    assert site.mod.send(f"/forum/t/{t.id}/moderate", action="hide").status_code == 400
    assert site.mod.send(f"/forum/t/{t.id}/moderate", action="hide", why="not here").status_code == 303
    assert last(site)[0] == "forum.topic_hide" and words(site)[0] == "Good day\n\nsomething rude"
    n = len(rows(site))
    assert site.mod.send(f"/forum/t/{t.id}/moderate", action="burn").status_code == 400 and len(rows(site)) == n


def test_another_s_post_and_poll_edited_and_a_member_stopped(make):
    site = make()
    b = forum.ensure_board(site.db, "General")
    t, p = forum.start_topic(site.db, b, site.ana.id, "Good day", "first words")
    form = site.mod.get(f"/forum/p/{p.id}/edit").text
    assert 'name="why" required' in form and "hx-post" not in form
    assert 'name="why"' not in site.ana.get(f"/forum/p/{p.id}/edit").text
    assert site.ana.send(f"/forum/p/{p.id}/edit", body="first words, mine").status_code == 303 and not rows(site)
    assert site.mod.send(f"/forum/p/{p.id}/edit", body="other words", why="a phone number in it").status_code == 303
    assert last(site)[:3] == ("forum.post_edit", f"forum.post:{p.id}", site.ana.id)
    assert words(site) == ("first words, mine", "other words", site.ana.id)
    assert site.mod.send(f"/forum/p/{p.id}/edit", body="", why="empty").status_code == 400
    assert last(site)[-1] == "refused" and forum.post(site.db, p.id).body == "other words"
    # stopped: the reason told to them is the log's
    assert site.mod.send(f"/forum/u/{site.ana.id}/mute", hours="24", post=str(p.id)).status_code == 400
    assert site.mod.send(f"/forum/u/{site.ana.id}/mute", hours="24", post=str(p.id), reason="calm down").status_code == 303
    assert last(site)[:5] == ("forum.member_mute", f"account:{site.ana.id}", site.ana.id, "", "calm down")
    assert moderation.mutes(site.db)[0].reason == "calm down"
    assert site.mod.send(f"/forum/u/{site.ana.id}/unmute", why="enough").status_code == 303
    assert last(site)[0] == "forum.member_unmute"
    # moderators' own writing asks no reason, and is recorded
    _t, own = forum.start_topic(site.db, b, site.mod.id, "Mine", "mine")
    assert site.mod.send(f"/forum/p/{own.id}/hide", hidden="1").status_code == 303
    assert last(site)[:3] == ("forum.post_hide", f"forum.post:{own.id}", site.mod.id)


def test_the_boards_and_what_is_deleted_with_them(make):
    site = make()
    assert site.root.send("/admin/forum/boards", title="General").status_code == 303
    b = forum.board(site.db, "general")
    assert last(site)[:2] == ("forum.board_add", f"forum.board:{b.id}")
    assert site.root.send("/admin/forum/boards/general", title="All", description="", position="4", statuses="").status_code == 303
    assert (rows(site)[-1].before, rows(site)[-1].after) == ("title: General\nposition: 0", "title: All\nposition: 4")
    assert site.root.send("/admin/forum/boards/general/moderators", who="ion").status_code == 400
    assert site.root.send("/admin/forum/boards/general/moderators", who="ion@example.org", why="knows them all").status_code == 303
    assert last(site)[:3] == ("forum.moderator_add", f"forum.board:{b.id}", site.ion.id) and rows(site)[-1].level == "danger"
    t, _p = forum.start_topic(site.db, b, site.ana.id, "Good day", "first words")
    forum.reply(site.db, t.id, site.ion.id, "an answer")
    assert "ui.why" not in (page := site.root.get(f"/admin/forum/topics/{t.id}/delete").text) and 'name="why"' in page
    assert site.root.send(f"/admin/forum/topics/{t.id}/delete", why="asked by its writer").status_code == 303
    assert last(site)[:3] == ("forum.topic_delete", f"forum.topic:{t.id}", site.ana.id)
    assert words(site)[0] == "Good day\n\nfirst words" and forum.topic(site.db, t.id) is None
    forum.start_topic(site.db, b, site.ana.id, "Another", "x")
    assert site.root.send("/admin/forum/boards/general/delete", why="empty now").status_code == 303
    page = site.root.get("/admin/auth/audit").text
    assert "Board deleted" in page and "All: 1 boards, 1 topics, 1 posts" in page and "Name of the board: General" in page


# --- reports, contact, votes ---------------------------------------------------------------------------------------------


def _report(site, kind="bug"):
    return issues.add(site.db, kind=kind, body="It does not open at all.", context={}, page="/", user_id=site.ana.id,
                      user_name="Ana", address="", allowed_kinds=["bug", "idea"], max_length=4000, max_links=5, per_hour=50)  # fmt: skip


def test_a_report_answered_changed_published_and_deleted(make):
    site = make()
    n = _report(site, "idea")
    at = f"/admin/issues/{n}"
    assert site.root.send(at, do="answer", body="Thank you, we look at it.").status_code == 303
    assert last(site) == ("issues.reply", f"issues.issue:{n}", site.ana.id, "", "", "asked")
    assert site.root.send(at, do="note", body="seen twice").status_code == 303 and last(site)[0] == "issues.note"
    assert site.root.send(at, do="answer", body="").status_code == 400 and last(site)[-1] == "refused"
    assert site.root.send(at, do="change", status="fixed", fixed_in="1.2", github="").status_code == 303
    r = rows(site)[-1]
    assert r.action == "issues.state" and "status: fixed" in r.after and "fixed_in: 1.2" in r.after
    asked = site.root.send(at, do="publish", public_title="A door", public_title_en="", category="")
    assert asked.status_code == 400 and 'name="public_title" value="A door"' in asked.text  # its writer's text, to all
    assert site.root.send(at, do="publish", public_title="A door", why="many ask it").status_code == 303
    assert site.root.send(at, do="publish", public_title="A gate").status_code == 303  # published already: its title
    assert (rows(site)[-1].before, rows(site)[-1].after) == ("A door", "A gate")
    assert site.root.send(at, do="answer_all", body="It is done.").status_code == 303 and last(site)[0] == "issues.answer_all"
    assert site.root.send(at, do="unpublish", why="done").status_code == 303
    assert site.root.send(at, do="delete").status_code == 400 and issues.one(site.db, n) is not None
    assert site.root.send(at, do="delete", why="twice the same").status_code == 303
    assert last(site)[:3] == ("issues.delete", f"issues.issue:{n}", site.ana.id)
    assert words(site) == ("It does not open at all.", "", site.ana.id) and issues.one(site.db, n) is None
    assert site.root.send(at, do="delete", why="x").status_code == 404


def test_the_keeper_s_answers_are_in_it_and_an_error_s_state(make):
    site = make()
    n = _report(site)
    key = {"authorization": f"Bearer {site.token}"}
    sent = {"answer": "Thank you, it is fixed.", "name": "Someone", "status": "fixed", "fixed_in": "1.3"}
    r = site.main.post(f"/issues/_keeper/v1/issues/{n}", json=sent, headers=key)
    assert r.status_code == 200 and [(x.action, x.who, x.user_id) for x in rows(site)] == [
        ("issues.reply", "keeper", None), ("issues.state", "keeper", None)]  # fmt: skip
    assert site.main.post("/issues/_keeper/v1/issues/99", json=sent, headers=key).status_code == 404 and len(rows(site)) == 2
    issues.record_error(site.db, source="server", kind="ValueError", message="no", location="a.py", version="1", sample={})
    assert site.root.send("/admin/issues/errors/1", status="ignored", fixed_in="").status_code == 303
    assert (last(site)[:2], rows(site)[-1].before, rows(site)[-1].after) == (("issues.error", "issues.error:1"), "status: open", "status: ignored")


def test_nothing_a_visitor_wrote_is_kept_of_a_contact_message(make):
    from nest_contact.models import Message as Contact  # noqa: PLC0415

    site = make()
    with site.db.session() as s, s.begin():
        m = Contact(name="Maria", email="maria@example.org", topic="", body="my secret question")
        s.add(m)
        s.flush()
        n = m.id
    assert site.root.send(f"/admin/contact/{n}/status", status="archived").status_code == 303
    assert (last(site)[:3], rows(site)[-1].after) == (("contact.status", f"contact.message:{n}", None), "archived")
    assert site.root.send(f"/admin/contact/{n}/status", status="delete").status_code == 400 and contact.one(site.db, n) is not None
    assert site.root.send(f"/admin/contact/{n}/status", status="delete", why="answered").status_code == 303
    assert contact.one(site.db, n) is None and words(site) is None
    kept = json.dumps([[str(v) for v in vars(r).values()] for r in rows(site)])
    assert "Maria" not in kept and "secret" not in kept and "maria@" not in kept


def test_votes_closed_deleted_and_a_visitor_s_forgotten(make):
    site = make()
    rating.vote(site.db, "content.entry:7", "stars", 5, "u:1", "mark-of-a-visitor")
    assert site.root.send("/admin/rating/inchide", subject="content.entry:7", closed="1").status_code == 400
    assert site.root.send("/admin/rating/inchide", subject="content.entry:7", closed="1", why="the contest is over").status_code == 303
    assert last(site)[:2] == ("rating.close", "content.entry:7")
    assert site.root.send("/admin/rating/uita", print="mark-of-a-visitor", why="a script").status_code == 303
    assert (last(site)[:2], rows(site)[-1].before) == (("rating.forget", "rating:visitor"), "1")
    assert site.root.send("/admin/rating/sterge", subject="content.entry:7", why="begins again").status_code == 303
    assert last(site)[0] == "rating.reset" and rows(site)[-1].level == "danger"
    assert site.root.send("/admin/rating/sterge", subject="nothing", why="x").status_code == 400
    assert "mark-of" not in json.dumps([[str(v) for v in vars(r).values()] for r in rows(site)])


# --- the site's own pages: no reason ----------------------------------------------------------------------------------------


def test_pages_and_menus_are_recorded_with_no_reason(make):
    site = make()
    page = {"title": "About us", "slug": "", "status": "published", "body": "<p>Hello</p>", "excerpt": ""}
    assert site.root.send("/admin/content/page/new", **page).status_code == 303
    with site.db.session() as s:
        e = s.scalars(select(Entry)).one()
    assert last(site)[:2] == ("content.entry_new", f"content.entry:{e.id}")
    assert site.root.send(f"/admin/content/page/{e.id}", **{**page, "slug": e.slug, "title": "Who we are", "body": "<p>Hallo</p>"}).status_code == 303
    r = rows(site)[-1]
    assert r.action == "content.entry_save" and r.before.startswith("title: About us\nbody: ") and "Hallo" not in r.after
    assert site.root.send(f"/admin/content/page/{e.id}", **{**page, "title": ""}).status_code == 400
    assert last(site)[0] == "content.entry_save" and last(site)[-1] == "refused"
    assert site.root.send(f"/admin/content/post/{e.id}/delete").status_code == 404  # of another type: nothing done
    assert content.entry(site.db, e.id).status == "published"
    assert site.root.send(f"/admin/content/page/{e.id}/delete").status_code == 303
    assert site.root.send(f"/admin/content/page/{e.id}/untrash").status_code == 303
    assert (rows(site)[-1].before, rows(site)[-1].after) == ("trash", "published")
    assert site.root.send(f"/admin/content/page/{e.id}/delete").status_code == 303
    assert site.root.send("/admin/content/page/trash/empty").status_code == 303
    assert last(site)[:2] == ("content.entry_delete", f"content.entry:{e.id}") and rows(site)[-1].before == "Who we are"
    assert site.root.send("/admin/content/taxonomies/category/new", name="News").status_code == 303
    assert last(site)[0] == "content.term_new" and last(site)[1].startswith("content.term:")
    assert site.root.send("/admin/content/menus", title="Main").status_code == 303
    menu = last(site)[1].split(":")[1]
    assert site.root.send(f"/admin/content/menus/{menu}/items", kind="custom", title="Forum", url="/forum/").status_code == 303
    assert last(site)[0] == "content.item_new" and rows(site)[-1].after == "Forum"
    assert site.root.send("/admin/seo/batch/undo").status_code == 303 and last(site)[-1] == "refused"
    said = site.root.get("/admin/auth/audit").text
    for told in ("Page or article changed", "Title: Who we are", "Link added to a menu", "There is no batch to undo.", "Category or tag added"):
        assert told in said, told


# --- as it is read --------------------------------------------------------------------------------------------------------------


def test_it_is_all_told_in_words_and_the_words_go_with_the_account(make):
    site = make(language="ro")
    m = _chat(site)
    b = forum.ensure_board(site.db, "General")
    t, p = forum.start_topic(site.db, b, site.ana.id, "Bună ziua", "cuvinte grele")
    n = _report(site)
    site.mod.send(f"/admin/chat/{m}", do="hide", judged="insult")
    site.mod.send(f"/forum/p/{p.id}/hide", hidden="1", judged="threat")
    site.mod.send(f"/forum/t/{t.id}/moderate", action="pin")
    site.root.send(f"/admin/issues/{n}", do="change", status="wontfix")
    page = site.root.get("/admin/auth/audit").text
    for told in ("Mesaj de taifas ascuns", f"Mesajul de taifas {m}", "a rude word → ascuns", "Mesaj de pe forum ascuns", "cuvinte grele",
                 "Subiect fixat sus", "Bună ziua", "Semnalare: stare schimbată", "Stare: Nu se va schimba", f"Semnalarea {n}"):  # fmt: skip
        assert told in page, told
    assert "<code>" not in page and f'href="/forum/p/{p.id}"' in page and f'href="/admin/issues/{n}"' in page
    asked = site.mod.send(f"/forum/p/{p.id}/hide", hidden="0").text
    assert "Se face după ce spui de ce." in asked and "sau cu vorbele tale" in asked and "Go on" not in asked
    remove_account(site.db, site.ana.id)
    page = site.root.get("/admin/auth/audit").text
    assert "cuvinte grele" not in page and "a rude word" not in page and "Mesaj de pe forum ascuns" in page


def test_every_act_has_its_words_in_both_languages_and_no_permission_s_name(make):
    site = make()
    given = dict(site.nest.gather_named("audit.acts"))
    assert {"chat", "messages", "comments", "forum", "issues", "contact", "rating", "content", "seo"} <= set(given)
    for module, acts in given.items():
        folder = MODULES / module / "src" / f"nest_{module}"
        ro = json.loads((folder / "locales/ro.json").read_text(encoding="utf-8"))
        for code, said in acts.items():
            text = said if isinstance(said, str) else said[0]
            assert text in ro or f"{module}::{text}" in ro, (code, text)
            # a permission is told in words by the same lookup: an act of its name would speak for it
            assert code not in site.nest.permissions or module in ("auth", "admin", "keys"), code


def test_nobody_judges_their_own_case_where_the_application_says_so(make):
    """act(judges=True) asks auth.may_not_judge: the act is not done and the log says why; hiding one's own post is free."""
    site = make(reasons=False)
    mod, m = site.mod, _chat(site)
    asked = []

    def rule(key):
        asked.append((key[1].id, key[2]))
        return "Not your own case." if key[2] in (mod.id, site.ion.id) else None

    site.nest._lookups["auth.may_not_judge"] = [("test", rule)]
    r = mod.send(f"/chat/unmute/{mod.id}", json={})
    assert r.status_code == 403 and "Not your own case." in r.text
    assert last(site)[:3] == ("chat.unmute", f"account:{mod.id}", mod.id) and last(site)[5] == "refused"
    assert mod.send(f"/chat/unmute/{site.ana.id}", json={}).status_code == 200
    assert asked == [(mod.id, mod.id), (mod.id, site.ana.id)]
    own = chat.say(site.db, "site.room", f"u{site.ion.id}", "Ion", "worse words", user_id=site.ion.id)["id"]
    chat.report(site.db, own, site.ana.id, "rude")
    mod.send(f"/admin/chat/{own}", do="keep", judged="nothing")
    assert chat.reported(site.db, own) is not None and last(site)[5] == "refused"  # still waits for another of the team
    mod.send(f"/admin/chat/{m}", do="hide", judged="insult")
    assert last(site)[0] == "chat.hide" and last(site)[5] == "asked"

    def broken(_key):
        raise RuntimeError("no answer")

    site.nest._lookups["auth.may_not_judge"] = [("test", broken)]  # not known whether they may: not done
    with pytest.raises(RuntimeError):
        mod.send(f"/chat/unmute/{site.ana.id}", json={})
    assert last(site)[5] == "failed"


def test_a_report_about_what_one_wrote_is_judged_by_another_of_the_team(make):
    """Reported through issues.add with its author (a porch's writing): that one neither answers, closes nor deletes it;
    whom a report is about is never taken from the page's form."""
    site = make(reasons=False)
    site.nest._lookups["auth.may_not_judge"] = [("test", lambda key: "Not your own case." if key[2] == key[1].id else None)]
    n = site.nest.lookup("issues.add", {"kind": "abuse", "body": "Ugly words on my porch.", "page": "/", "user_id": site.ana.id,
                                        "user_name": "Ana", "address": "a", "context": {"author_account": site.root.id}})
    at = f"/admin/issues/{n}"
    for sent in ({"do": "answer", "body": "It is nothing."}, {"do": "change", "status": "wontfix"}, {"do": "delete"}):
        site.root.send(at, **sent)
        assert last(site)[5] == "refused" and last(site)[2] == site.ana.id, sent
    assert issues.one(site.db, n).status in ("new", "seen")
    site.nest._lookups["auth.may_not_judge"] = [("test", lambda key: None)]
    assert site.root.send(at, do="change", status="wontfix").status_code == 303 and issues.one(site.db, n).status == "wontfix"
