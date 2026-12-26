"""Ideas and design documents: who sees them by every road, their steps, support, reviews, duplicates; an uploaded file that can do
nothing as the site; the releases that bring them; a board taken over; ideas sent from another site."""

import re
import textwrap
import threading
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from nest_auth.models import AuditEntry
from nest_auth.permissions import grant
from nest_auth.sessions import create_user
from nest_forum import community, moderation
from nest_forum import service as forum
from nest_forum.models import Post, Topic
from nest_proposals import erase, files, of_release, service
from nest_proposals.models import Proposal
from nest_track import service as track
from sqlalchemy import func, select, update

from nest import create_app

PASSWORD = "correct horse battery"
APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /auth}
  - {name: htmx, route: /htmx}
  - {name: seo}
  - {name: forum, route: /forum, config: {public_names: account}}
  - {name: track}
  - {name: proposals, route: /games, config: {under: ideas, document_kb: 16}}
bind:
  nest.db: {providers: [db-sqlite]}
proposals:
  shelves:
    - {key: chess, title: {en: Chess, ro: Șah}, board: chess-ideas, scope: "club:chess", product: Chess, news: /chess/news/}
    - {key: cards, title: Cards, board: card-ideas}
"""
PAGE = "<!doctype html><title>x</title><p>The railway</p><script>document.cookie</script>"
AT = "/games/chess/ideas/"


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    app.players, app.releases, nest = None, [], app.state.nest

    def said(ask):  # members read; "card-ideas": the players alone
        user = ask["user"]
        judge = user is not None and user.can("forum.moderate")
        read = judge or (user is not None and (ask["place"] == "forum:chess-ideas" or user.id in (app.players or ())))
        return {"read": read, "write": user is not None, "judge": judge, "kind": "members", "label": "Members", "open": False, "scope": "", "note": ""}

    nest._lookups["place.access"] = [("club", said)]
    nest._lookups["releases.of"] = [("club", lambda _lang: SimpleNamespace(all=lambda name="": app.releases if name == "Chess" else []))]
    return app


def member(app, name, *roles, scoped=""):
    c = TestClient(app)
    db = app.state.nest.bindings.get("nest.db")
    c.uid = create_user(db, f"{name.lower()}@example.org", PASSWORD, roles=roles, name=name).id
    if scoped:
        grant(db, c.uid, scoped, "club:chess")
    c.get("/healthz")
    c.post("/auth/login", data={"csrf_token": c.cookies["nest_csrf"], "email": f"{name.lower()}@example.org", "password": PASSWORD})
    return c


def send(c, path, data=None, **more):
    c.get("/healthz")
    return c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **(data or {})}, follow_redirects=False, **more)


def propose(c, title, body="We could try it.", at=AT, **more):
    r = send(c, at + "new", {"title": title, "body": body, "anyway": "1", **more})
    assert r.status_code == 303, r.text
    return int(re.search(r"/(\d+)/$", r.headers["location"]).group(1))


def document(c, title="The railway comes", *, at=AT, publish=True, html=PAGE, **more):
    r = send(c, at + "document", {"title": title, "then": "look", "question": "By the day or by the piece?", "reviews": "1", **more},
             files={"file": ("plan.html", html.encode(), "text/html")})
    assert r.status_code == 303, r.text
    n = int(re.search(r"/(\d+)/$", r.headers["location"]).group(1))
    if publish:
        assert send(c, f"{at}{n}/publish").status_code == 303
    return n


def served(html):
    """A file as its frame gets it: our few lines first (files.py)."""
    start = "<!doctype html>" if html.startswith("<!doctype html>") else ""
    return start + files.QUIET + html[len(start):]


def at_once(c, path, n=8, **data):
    """The same form sent by one member ``n`` times at the same moment."""
    c.get("/healthz")
    token, cookies, out = c.cookies["nest_csrf"], dict(c.cookies.items()), []

    def one(k):
        browser = TestClient(c.app)
        browser.cookies.update(cookies)
        given = {key: value.replace("#", str(k)) for key, value in data.items()}
        out.append(browser.post(path, data={"csrf_token": token, **given}, follow_redirects=False).status_code)

    threads = [threading.Thread(target=one, args=(k,)) for k in range(n)]
    [t.start() for t in threads], [t.join() for t in threads]
    return sorted(out)


def db_of(app):
    return app.state.nest.bindings.get("nest.db")


def test_an_idea_from_proposed_to_released_and_who_does_what(app):
    ana, ion, boss = member(app, "Ana"), member(app, "Ion"), member(app, "Boss", "admin")
    n = propose(ana, "A mill by the river", "We could grind <b>there</b>.")
    page = ion.get(f"{AT}{n}/").text
    assert "A mill by the river" in page and "&lt;b&gt;there" in page and "Idea from Ana" in page and "Move it to" not in page
    # one support a member, never one's own
    send(ion, f"{AT}{n}/support", {"on": "1"})
    send(ion, f"{AT}{n}/support", {"on": "1"})
    send(ana, f"{AT}{n}/support", {"on": "1"})
    assert track.supporters(db_of(app), "proposals", [n]) == ({n: 1}, set())
    # only who looks after them moves them; the reason of "not now" is asked for
    assert send(ion, f"{AT}{n}/step", {"step": "seen"}).status_code == 404
    assert send(boss, f"{AT}{n}/step", {"step": "not_now"}).status_code == 400
    assert send(boss, f"{AT}{n}/step", {"step": "not_now", "note": "After the winter."}).status_code == 303
    assert "After the winter." in ion.get(f"{AT}{n}/").text
    assert send(boss, f"{AT}{n}/step", {"step": "released", "version": "1.2"}).status_code == 303  # taken up again
    assert "Released in 1.2" in ion.get(AT).text and "Released in 1.2" not in ion.get(AT + "?step=discussed").text
    assert "Chess 1.2" in ion.get(f"{AT}{n}/").text
    assert "A mill" in ion.get(AT + "board").text
    # its author was told, and the notice leads to its page
    assert "A mill by the river" in ana.get("/forum/notices").text
    with db_of(app).session() as s:
        acts = list(s.execute(select(AuditEntry.action, AuditEntry.target, AuditEntry.scope).where(AuditEntry.action.like("proposals.%"))))
        topic = s.scalar(select(Proposal.topic_id).where(Proposal.id == n))
    assert ("proposals.step", f"proposals.item:{n}", "club:chess") in acts
    log = boss.get("/admin/auth/audit").text
    assert "Proposal moved to a step" in log and "A mill by the river" in log
    # the forum: its topic is read on the proposal's page; its board begins no topics
    assert ion.get(f"/forum/t/{topic}", follow_redirects=False).headers["location"].endswith(f"{AT}{n}/") or ion.get(f"/forum/t/{topic}").url.path == f"{AT}{n}/"
    assert ion.get("/forum/chess-ideas/new").status_code == 404


def test_what_one_may_not_see_is_nowhere(app):
    ana, boss, mod, guest = member(app, "Ana"), member(app, "Boss", "admin"), member(app, "Mod", "moderator"), TestClient(app)
    app.players = [boss.uid]
    n = propose(boss, "Trumps for cards", at="/games/cards/ideas/")
    draft = document(boss, "Secret plan", publish=False)
    for path in ("/games/cards/ideas/", "/games/cards/ideas/board", "/games/cards/ideas/new", f"/games/cards/ideas/{n}/", f"{AT}{n}/", "/games/none/ideas/",
                 f"{AT}{draft}/", f"{AT}{draft}/file/1", f"{AT}{draft}/read", f"{AT}999/", f"{AT}99999999999999/", f"{AT}document", f"{AT}tags"):
        assert ana.get(path).status_code == 404, path
    for path in (AT, f"{AT}board", f"{AT}{draft}/", "/games/cards/ideas/"):
        assert guest.get(path).status_code == 404, path
    for act in ("support", "review", "step", "sort", "join", "poll", "publish", "delete", "document"):
        assert send(ana, f"{AT}{draft}/{act}", {"on": "1", "stars": "5", "body": "x", "step": "seen"}).status_code == 404, act
        assert send(ana, f"/games/cards/ideas/{n}/{act}", {"on": "1", "stars": "5", "body": "x"}).status_code == 404, act
    assert "Secret plan" not in ana.get(AT).text and "Secret plan" in boss.get(AT).text
    assert "Secret plan" in mod.get(AT).text and mod.get(f"{AT}{draft}/").status_code == 200  # a moderator reads drafts, and moves nothing
    assert "Publish it" not in mod.get(f"{AT}{draft}/").text and send(mod, f"{AT}{draft}/publish").status_code == 404
    assert "Secret" not in guest.get("/sitemap.xml").text
    # hidden by a moderator: gone for the others, from the lists too
    seen = propose(ana, "A rude idea")
    with db_of(app).session() as s:
        topic = s.scalar(select(Proposal.topic_id).where(Proposal.id == seen))
    forum.moderate_topic(db_of(app), topic, "hide")
    assert boss.get(f"{AT}{seen}/").status_code == 200
    ion = member(app, "Ion")
    assert ion.get(f"{AT}{seen}/").status_code == 404 and "A rude idea" not in ion.get(AT).text
    assert send(ion, f"{AT}{seen}/support", {"on": "1"}).status_code == 404
    assert "A rude idea" not in ion.get(AT + "alike?title=A+rude+idea").text


def test_a_role_held_for_one_shelf(app):
    rights = app.state.nest.permissions
    rights["proposals.manage"] = {**rights["proposals.manage"], "roles": ["editor"]}
    keeper, boss = member(app, "Vlad", scoped="editor"), member(app, "Boss", "admin")
    app.players = [keeper.uid, boss.uid]
    assert document(keeper, "Openings")
    assert keeper.get("/games/cards/ideas/").status_code == 200 and keeper.get("/games/cards/ideas/document").status_code == 404
    n = propose(boss, "Trumps for cards", at="/games/cards/ideas/")
    assert send(keeper, f"/games/cards/ideas/{n}/step", {"step": "seen"}).status_code == 404
    assert send(keeper, f"{AT}{n}/step", {"step": "seen"}).status_code == 404  # nor by the other shelf's address


def test_an_uploaded_file_can_do_nothing_as_the_site(app):
    ana, boss, guest = member(app, "Ana"), member(app, "Boss", "admin"), TestClient(app)
    n = document(boss)
    page = ana.get(f"{AT}{n}/")
    assert "The railway</p>" not in page.text and "document.cookie" not in page.text  # never in the page
    assert re.search(r'<iframe [^>]*sandbox="allow-scripts"', page.text) and "allow-same-origin" not in page.text
    alone = """<meta http-equiv="Content-Security-Policy" content="frame-src 'self'">"""  # so the frame is led nowhere else
    assert alone in page.text.split("</head>")[0] and alone in ana.get(f"{AT}{n}/read").text.split("</head>")[0]
    r = ana.get(f"{AT}{n}/file/1", headers={"sec-fetch-dest": "iframe"})
    assert r.text == served(PAGE) and r.headers["content-type"] == "text/html; charset=utf-8"
    rules = dict(x.strip().partition(" ")[::2] for x in r.headers["content-security-policy"].split(";"))
    assert rules["sandbox"] == "allow-scripts" and rules["default-src"] == "'none'" and rules["connect-src"] == "'none'"
    assert rules["form-action"] == "'none'" and rules["base-uri"] == "'none'" and rules["frame-ancestors"] == "'self'"
    assert "http" not in files.POLICY and "*" not in files.POLICY and "allow-same-origin" not in files.POLICY
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "SAMEORIGIN"
    assert r.headers["cache-control"] == "private, no-store" and r.headers["referrer-policy"] == "no-referrer"
    assert "set-cookie" not in r.headers and "access-control-allow-origin" not in r.headers
    for dest in ("document", "object", "embed", "script", "empty"):  # opened by itself, or asked for by a script: its page
        away = ana.get(f"{AT}{n}/file/1", headers={"sec-fetch-dest": dest}, follow_redirects=False)
        assert away.status_code == 303 and "railway" not in away.text and away.headers["location"] == f"{AT}{n}/"
    assert guest.get(f"{AT}{n}/file/1").status_code == 404 and ana.get(f"{AT}{n}/file/2").status_code == 404
    assert "proposal-whole" in ana.get(f"{AT}{n}/read").text
    # only the team puts one in; not too large, only text
    assert send(ana, AT + "document", {"title": "Mine"}, files={"file": ("a.html", PAGE.encode())}).status_code == 404
    for bad in (b"x" * (17 * 1024), b"\xff\xfe<p>", b"no tags here", b"<p>\0</p>"):
        assert send(boss, AT + "document", {"title": "Too bad"}, files={"file": ("a.html", bad)}).status_code == 400
    # a text is shown as text
    t = send(boss, AT + "document", {"title": "In words", "text": "<script>alert(1)</script> and more", "then": "look"}).headers["location"]
    assert "&lt;script&gt;alert(1)" in boss.get(t).text and boss.get(f"{t}file/1").status_code == 404


def test_versions_and_reviews(app):
    ana, ion, boss = member(app, "Ana"), member(app, "Ion"), member(app, "Boss", "admin")
    n = document(boss)
    assert send(ana, f"{AT}{n}/review", {"stars": "6", "body": "Good"}).status_code == 400
    assert send(ana, f"{AT}{n}/review", {"stars": "5", "body": " "}).status_code == 400
    assert send(ana, f"{AT}{n}/review", {"stars": "5", "body": "By the piece."}).status_code == 303
    r = send(boss, f"{AT}{n}/document", {"title": "The railway comes", "reviews": "1"}, files={"file": ("b.html", b"<p>Second</p>")})
    assert r.status_code == 303 and ana.get(f"{AT}{n}/file/2").text == served("<p>Second</p>") and ana.get(f"{AT}{n}/file/1").text == served(PAGE)
    assert send(ion, f"{AT}{n}/review", {"stars": "2", "body": "Too long."}).status_code == 303
    page = ion.get(f"{AT}{n}/").text
    assert "about version 1" in page and "about version 2" in page and "from 2 reviews" in page and "3.5" in page
    assert "By the piece." in page and "file/2" in page and "file/1" in ion.get(f"{AT}{n}/?v=1").text
    send(ana, f"{AT}{n}/review", {"stars": "1", "body": "I changed my mind."})  # one each
    rows, stars = service.reviews(db_of(app), n)
    assert len(rows) == 2 and stars[1] == 1 and stars[5] == 0
    # one a moderator hid is not counted, and is not written over
    forum.hide_post(db_of(app), next(r for r in rows if r.user_id == ana.uid).post_id)
    assert service.reviews(db_of(app), n)[1][1] == 0 and "I changed my mind" not in ion.get(f"{AT}{n}/").text
    assert send(ana, f"{AT}{n}/review", {"stars": "5", "body": "Again."}).status_code == 400
    # an idea has none
    assert send(ion, f"{AT}{propose(ana, 'A windmill')}/review", {"stars": "5", "body": "x"}).status_code == 404


def test_an_icon_beside_a_members_own_name_and_none_beside_what_was_sent(app):
    asked = []

    def icons(ids):
        asked.append(set(ids))
        return {i: {"box": "0 0 9 9", "colour": "#112233", "path": f"M{i} {i}h1"} for i in ids}

    app.state.nest._lookups["people.icons"] = [("test", icons)]
    ana, ion, eva, boss = member(app, "Ana"), member(app, "Ion"), member(app, "Eva"), member(app, "Boss", "admin")

    def has(page, who):
        return f'd="M{who.uid} {who.uid}h1"' in page

    n = propose(ana, "A mill by the river")
    topic = service.get(db_of(app), n).topic_id
    assert send(ion, f"/forum/t/{topic}/reply", {"body": "Good."}).status_code == 303
    asked.clear()
    page = eva.get(f"{AT}{n}/").text
    assert has(page.split("Idea from Ana")[0], ana) and has(page, ion) and not has(page, boss)
    assert len(asked) == 1  # for all the members of the page at once
    n = document(boss, who="all")
    assert send(ana, f"{AT}{n}/review", {"stars": "5", "body": "By the piece."}).status_code == 303
    asked.clear()
    page = eva.get(f"{AT}{n}/").text
    assert has(page, ana) and len(asked) == 1
    assert "member-icon" not in TestClient(app).get(f"{AT}{n}/").text  # those without an account read the document alone
    # sent from another site: nobody here wrote it, nor what its team answered
    sent = app.state.nest.lookup("proposals.take", {"key": "a:1", "place": "chess", "title": "From the game", "text": "Sent",
                                                    "answers": [{"day": "2026-12-20", "text": "Thank you."}]})  # fmt: skip
    page = eva.get(f"{AT}{sent}/").text
    assert "Thank you." in page and "Sent from another site" in page and "member-icon" not in page


def test_a_document_for_anyone_shows_nothing_members_wrote(app):
    ana, boss, guest = member(app, "Ana"), member(app, "Boss", "admin"), TestClient(app)
    n = document(boss, who="all")
    send(ana, f"{AT}{n}/review", {"stars": "5", "body": "Words of a member."})
    send(ana, f"{AT}{n}/support", {"on": "1"})
    propose(ana, "Only for members")
    page = guest.get(f"{AT}{n}/")
    assert page.status_code == 200 and "Words of a member" not in page.text and "Ana" not in page.text and "Reviews</h2>" not in page.text
    assert guest.get(f"{AT}{n}/file/1").text == served(PAGE)
    shelf = guest.get(AT).text
    assert "The railway comes" in shelf and "Only for members" not in shelf and "Propose something" not in shelf
    assert f"{AT}{n}/" in guest.get("/sitemap.xml").text and "Only for members" not in guest.get("/sitemap.xml").text
    assert send(guest, f"{AT}{n}/support", {"on": "1"}).status_code in (303, 401)
    assert track.supporters(db_of(app), "proposals", [n])[0] == {n: 1}
    send(boss, f"{AT}{n}/document", {"title": "The railway comes"})  # for members again
    assert guest.get(f"{AT}{n}/").status_code == 404 and guest.get(AT).status_code == 404


def test_duplicates_tags_links_and_what_is_alike(app):
    ana, ion, dan, boss = member(app, "Ana"), member(app, "Ion"), member(app, "Dan"), member(app, "Boss", "admin")
    send(boss, AT + "tags", {"row": ["new1", "new2"], "new1-en": "War", "new1-ro": "Război", "new2-en": "Trade"})
    war = track.tags(db_of(app), "proposals", "chess")[0].id
    one = propose(ana, "Letters left with the innkeeper", tags=[str(war)])
    r = send(ion, AT + "new", {"title": "Leaving letters at the innkeeper", "body": "I would like it."})
    assert r.status_code == 409 and "Letters left with the innkeeper" in r.text and "Send it all the same" in r.text
    assert "Letters left" in ion.get(AT + "alike?title=letters+innkeeper").text and "Letters" not in ion.get(AT + "alike?title=cannons").text
    two = propose(ion, "Leaving letters at the innkeeper")
    for c in (dan, boss):
        send(c, f"{AT}{one}/support", {"on": "1"})
        send(c, f"{AT}{two}/support", {"on": "1"})
    assert send(boss, f"{AT}{two}/join", {"into": f"http://testserver{AT}{one}/"}).status_code == 303
    assert track.supporters(db_of(app), "proposals", [one])[0] == {one: 2}  # each once
    page = dan.get(f"{AT}{two}/").text
    assert "The same as another" in page and f"{AT}{one}/" in page and "Leaving letters" not in dan.get(AT).text
    send(dan, f"{AT}{two}/support", {"on": "0"})
    assert track.supporters(db_of(app), "proposals", [one])[0] == {one: 2}
    assert send(boss, f"{AT}{one}/join", {"into": str(one)}).status_code == 400 and send(boss, f"{AT}{one}/join", {"into": "77"}).status_code == 400
    send(boss, f"{AT}{two}/join", {"into": ""})
    assert "Leaving letters" in dan.get(AT).text
    assert "War" in dan.get(f"{AT}?tag={war}").text and "Leaving letters" not in dan.get(f"{AT}?tag={war}").text
    send(boss, f"{AT}{two}/sort", {"tags": [str(war)], "links": f"{one}, 999"})
    assert "Leaving letters" in dan.get(f"{AT}{one}/").text  # both ways
    send(boss, f"{AT}{one}/poll", {"poll_question": "Paper or wax?", "poll_choices": "Paper\nWax"})
    assert "Paper or wax?" in dan.get(f"{AT}{one}/").text and "Close the poll" not in ana.get(f"{AT}{one}/").text
    with db_of(app).session() as s:
        topic = s.scalar(select(Proposal.topic_id).where(Proposal.id == one))
    assert send(ana, f"/forum/t/{topic}/poll", {"closed": "1"}).status_code == 403  # the team asked: its author does not close it
    assert "Close the poll" in boss.get(f"{AT}{one}/").text
    assert send(boss, f"{AT}{one}/poll", {"poll_question": "Again?", "poll_choices": "a\nb"}).status_code == 400


def test_limits_and_mutes(app):
    ana, ion = member(app, "Ana"), member(app, "Ion")
    n = propose(ana, "The first thing")
    for i in range(4):
        propose(ana, f"Another thing {i}")
    r = send(ana, AT + "new", {"title": "One too many", "body": "x", "anyway": "1"})
    assert r.status_code == 400 and "in a day" in r.text
    assert send(ion, AT + "new", {"title": "abc", "body": "x"}).status_code == 400
    assert send(ion, AT + "new", {"title": "A fair title", "body": " "}).status_code == 400
    moderation.mute(db_of(app), ion.uid, 24, 1)
    send(ion, f"{AT}{n}/support", {"on": "1"})
    assert track.supporters(db_of(app), "proposals", [n])[0] == {}
    assert send(ion, AT + "new", {"title": "A fair title", "body": "x", "anyway": "1"}).status_code == 400
    c = member(app, "Eva")
    assert c.post(f"{AT}{n}/support", data={"on": "1"}, follow_redirects=False).status_code == 403  # no token


def test_a_release_marks_what_it_brings(app):
    ana, boss = member(app, "Ana"), member(app, "Boss", "admin")
    one, two, draft = propose(ana, "A mill by the river"), propose(ana, "Longer evenings"), document(boss, publish=False)
    send(boss, f"{AT}{two}/join", {"into": str(one)})
    app.releases = [SimpleNamespace(version="1.3", date=date(2026, 12, 24), name="Chess", anchor="chess-1.3", proposals=(two, draft, 999))]
    settle = app.state.nest.module_state["proposals"]["settle"]
    assert settle() == 1 and settle() == 0
    page = ana.get(f"{AT}{one}/").text
    assert "Chess 1.3" in page and 'href="/chess/news/#chess-1.3"' in page and "24.12.2026" in page
    send(boss, f"{AT}{one}/step", {"step": "started", "note": "Not all of it was there."})
    assert settle() == 0 and service.get(db_of(app), one).step == "started"  # the team's word stands
    send(boss, f"{AT}{one}/step", {"step": "released", "version": "1.3"})
    request = SimpleNamespace(app=app, state=SimpleNamespace(user=None), scope={}, query_params={}, headers={}, cookies={})
    assert of_release(request, "none", "1.3") == []


def test_a_board_there_already_is_taken_over(app):
    ana = member(app, "Ana")
    ion, db = member(app, "Ion"), db_of(app)
    b = forum.ensure_board(db, "Old ideas", slug="chess-ideas")
    t, p = forum.start_topic(db, b, ana.uid, "An old wish", "From before.")
    community.thank(db, p.id, ion.uid)
    with db.session() as s, s.begin():
        s.execute(update(Topic).where(Topic.id == t.id).values(created_at=t.created_at - timedelta(days=9)))
    adopt = app.state.nest.module_state["proposals"]["adopt"]
    assert adopt() == 1 and adopt() == 0
    listed = ion.get(AT).text
    assert "An old wish" in listed
    n = service.by_topic(db, t.id).id
    assert track.supporters(db, "proposals", [n], ion.uid) == ({n: 1}, {n})
    assert ion.get(f"/forum/t/{t.id}/{t.slug}").url.path == f"{AT}{n}/" and "From before." in ion.get(f"{AT}{n}/").text
    assert ion.get("/forum/chess-ideas/").url.path == AT


def test_ideas_sent_from_another_site(app):
    ion, boss, nest = member(app, "Ion"), member(app, "Boss", "admin"), app.state.nest
    told = {"key": "issues:alfa:31", "place": "chess", "title": {"en": "A clock", "ro": "Un ceas"}, "text": "<img src=x onerror=1> please", "day": "2026-12-20", "step": "seen"}
    n = nest.lookup("proposals.take", told)
    assert n and nest.lookup("proposals.take", told) == n and nest.lookup("proposals.take", {**told, "place": "none", "key": "k"}) is None
    page = ion.get(f"{AT}{n}/").text
    assert "A clock" in page and "&lt;img src=x" in page and "<img src=x" not in page and "Sent from another site" in page
    nest.lookup("proposals.take", {**told, "step": "progress", "since": "2026-12-21"})
    assert "21.12.2026" in ion.get(f"{AT}{n}/").text
    assert service.get(db_of(app), n).step == "started"
    send(boss, f"{AT}{n}/step", {"step": "accepted"})
    nest.lookup("proposals.take", {**told, "step": "seen"})
    assert service.get(db_of(app), n).step == "accepted"  # the team here moved it
    assert nest.lookup("proposals.withdraw", {"prefix": "issues:alfa:", "keep": ["issues:alfa:31"]}) == 0
    assert nest.lookup("proposals.withdraw", {"prefix": "issues:alfa:", "keep": []}) == 1
    assert ion.get(f"{AT}{n}/").status_code == 404 == boss.get(f"{AT}{n}/").status_code and "A clock" not in ion.get(AT).text
    assert nest.lookup("proposals.take", told) == n and ion.get(f"{AT}{n}/").status_code == 200


def test_one_sent_is_the_same_as_another_answered_there_and_brought_by_a_release(app):
    ion, nest, db = member(app, "Ion"), app.state.nest, db_of(app)

    def told(key, title, **more):
        return {"key": f"issues:{key}", "place": "chess", "title": title, "text": "x", "day": "2026-12-20", "step": "seen", **more}

    second = told("alfa:2", "Clocks", same_as="issues:alfa:1", step="not_now", reason="SAID WHY")
    n = nest.lookup("proposals.take", second)
    assert track.joined(db, "proposals", [n]) == {}  # the other has not come yet
    one = nest.lookup("proposals.take", told("alfa:1", "A clock", answers=[{"day": "2026-12-21", "text": "<b>Soon</b>"}, {"day": "x", "text": "no"}, 3]))
    assert nest.lookup("proposals.take", second) == n and track.joined(db, "proposals", [n]) == {n: one}
    page = ion.get(f"{AT}{one}/").text
    assert "The Chess team" in page and "&lt;b&gt;Soon&lt;/b&gt;" in page and "Clocks" not in ion.get(AT).text
    # a release brings it: what is told of it afterwards does not take it back, as long as that release says so
    app.releases = [SimpleNamespace(version="1.3", date=date(2026, 12, 24), name="Chess", anchor="chess-1.3", proposals=(one,))]
    assert app.state.nest.module_state["proposals"]["settle"]() == 1
    nest.lookup("proposals.take", told("alfa:1", "A clock", step="progress"))
    assert service.get(db, one).step == "released"
    app.releases = []
    nest.lookup("proposals.take", told("alfa:1", "The clock", step="progress"))
    assert service.get(db, one).step == "started"
    # taken back: its words go, and what was joined to it stands alone, written under again
    assert nest.lookup("proposals.withdraw", {"prefix": "issues:", "keep_under": ["issues:alfa:"]}) == 0
    assert nest.lookup("proposals.withdraw", {"prefix": "issues:", "keep": ["issues:alfa:2"]}) == 1
    assert "Clocks" in ion.get(AT).text and not forum.topic(db, service.get(db, n).topic_id).locked
    assert nest.lookup("proposals.withdraw", {"prefix": "issues:"}) == 1
    assert all(not s.note for s in track.history(db, "proposals", n)) and service.get(db, one).answers == "[]"


def test_a_file_calls_nobody_by_webrtc_which_no_policy_stops(app):
    for html in ("<!doctype html><p>a", "\n<!-- plan --><!-- two -->\n<!DOCTYPE HTML PUBLIC 'x'>\n<html lang=en><p>a", "<p>a", "<!-- open", "<script>1</script>"):
        body = files.answer(html).body.decode()
        assert body.replace(files.QUIET, "") == html and body.count(files.QUIET) == 1
        before = body.split(files.QUIET)[0].lower()  # nothing of the file runs before it, and the page is drawn as a page of today
        assert "<script" not in before and ("<!doctype" in before) == ("<!doctype" in html.lower())
    assert "RTCPeerConnection" in files.QUIET and "srcdoc" not in files.QUIET
    hidden = files.answer("<!doctype html><div><template ShadowRootMode=closed><iframe srcdoc=x></iframe></template></div>").body.decode()
    assert "shadowrootmode" not in hidden.lower()


def test_versions_from_before_it_was_opened_are_not_for_anyone(app):
    ana, boss, guest = member(app, "Ana"), member(app, "Boss", "admin"), TestClient(app)
    n = document(boss, html="<p>Only for members</p>")
    r = send(boss, f"{AT}{n}/document", {"title": "The railway comes", "who": "all"}, files={"file": ("b.html", b"<p>For all</p>")})  # both at once
    assert r.status_code == 303 and "For all" in guest.get(f"{AT}{n}/file/2").text
    page = guest.get(f"{AT}{n}/?v=1").text
    assert guest.get(f"{AT}{n}/file/1").status_code == 404 and "file/2" in page and "file/1" not in page and "ersion 1" not in page
    assert "file/2" in guest.get(f"{AT}{n}/read?v=1").text and "Only for members" in ana.get(f"{AT}{n}/file/1").text
    send(boss, f"{AT}{n}/document", {"title": "The railway comes", "who": "all"}, files={"file": ("c.html", b"<p>Third</p>")})
    assert guest.get(f"{AT}{n}/file/2").status_code == guest.get(f"{AT}{n}/file/3").status_code == 200  # what was open stays so
    # nor how many of the members' were joined to it
    send(boss, f"{AT}{propose(ana, 'A railway')}/join", {"into": str(n)})
    assert "joined here" in ana.get(f"{AT}{n}/").text and "joined here" not in guest.get(f"{AT}{n}/").text


def test_pressed_many_times_at_once(app):
    ana, boss, db = member(app, "Ana"), member(app, "Boss", "admin"), db_of(app)
    n = document(boss)
    assert at_once(ana, f"{AT}{n}/review", stars="4", body="Words #") == [303] * 8
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Post).where(Post.part == "review")) == 1
    at_once(ana, f"{AT}{n}/support", on="1")
    assert track.supporters(db, "proposals", [n])[0] == {n: 1}
    codes = at_once(ana, AT + "new", 9, title="A mill #", body="x", anyway="1")
    with db.session() as s:  # five a day, however quickly
        assert codes.count(303) <= 5 and s.scalar(select(func.count()).select_from(Proposal).where(Proposal.author_id == ana.uid)) <= 5


def test_one_a_moderator_hid_is_not_let_out_by_sending_it_again(app, monkeypatch):
    ion, boss, nest, db = member(app, "Ion"), member(app, "Boss", "admin"), app.state.nest, db_of(app)
    told = {"key": "issues:alfa:7", "place": "chess", "title": "Bad words", "text": "x", "day": "2026-12-20", "step": "seen"}
    n = nest.lookup("proposals.take", told)
    topic = service.get(db, n).topic_id
    send(boss, f"/forum/t/{topic}/moderate", {"action": "hide", "why": "x"})
    nest.lookup("proposals.withdraw", {"prefix": "issues:"})
    assert nest.lookup("proposals.take", told) == n and ion.get(f"{AT}{n}/").status_code == 404 and "Bad words" not in ion.get(AT).text
    send(boss, f"/forum/t/{topic}/moderate", {"action": "show", "why": "x"})
    nest.lookup("proposals.withdraw", {"prefix": "issues:"})
    assert nest.lookup("proposals.take", told) == n and ion.get(f"{AT}{n}/").status_code == 200
    # a withdrawal cut short is done again, to its end: no word of it stays
    monkeypatch.setattr(service.talk, "retitle", lambda *_a, **_k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        service.withdraw(nest.module_state["proposals"]["host"], {"prefix": "issues:"})
    monkeypatch.undo()
    assert ion.get(f"{AT}{n}/").status_code == 404
    assert service.withdraw(nest.module_state["proposals"]["host"], {"prefix": "issues:"}) == 1 and forum.topic(db, topic).title == "-"
    # one that could not be kept leaves no topic behind, which would be an idea nobody can take back
    monkeypatch.setattr(service, "add_idea", lambda *_a, **_k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        service.take(nest.module_state["proposals"]["host"], {**told, "key": "issues:alfa:8", "title": "Lost words"})
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Topic).where(Topic.title == "Lost words")) == 0


def test_a_member_gone(app):
    ana, ion, boss = member(app, "Ana"), member(app, "Ion"), member(app, "Boss", "admin")
    alone, talked, doc = propose(ana, "Nobody answered"), propose(ana, "Somebody answered"), document(boss)
    with db_of(app).session() as s:
        topic = s.scalar(select(Proposal.topic_id).where(Proposal.id == talked))
    forum.reply(db_of(app), topic, ion.uid, "Good.")
    send(ana, f"{AT}{doc}/review", {"stars": "5", "body": "Fine."})
    request = SimpleNamespace(app=app, state=SimpleNamespace(user=None, locale="en"), headers={}, cookies={}, query_params={}, scope={}, url=SimpleNamespace(path="/"))
    from nest_forum import erase as erase_posts

    erase_posts(request, ana.uid)
    erase(request, ana.uid)
    assert service.get(db_of(app), alone) is None and service.reviews(db_of(app), doc)[0] == []
    left = service.get(db_of(app), talked)
    assert left.author_id == 0 and "Somebody" not in left.title and ion.get(f"{AT}{talked}/").status_code == 200
    send(ion, f"{AT}{doc}/support", {"on": "1"})
    app.state.nest.gather("account.forget", ion.uid)
    assert track.supporters(db_of(app), "proposals", [doc])[0] == {}


def test_the_tables_are_those_of_the_migration(app):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from nest_proposals.models import Base

    with TestClient(app), db_of(app).engine().connect() as c:
        found = compare_metadata(MigrationContext.configure(c, opts={"include_name": lambda n, k, _p: k != "table" or (n.startswith("proposals_") and "alembic" not in n)}), Base.metadata)
    assert found == []


def test_a_shelf_written_wrong_stops_the_start(tmp_path):
    from nest_proposals.shelves import parse

    from nest.host import HostError

    for wrong in ([], {"shelves": [{"key": "A b", "title": "x", "board": "b"}]}, {"shelves": [{"key": "a", "title": "x"}]}, {"shelves": [{"key": "a", "title": "x", "board": "b", "no": 1}]}):
        with pytest.raises(HostError):
            parse([("app", wrong)])
