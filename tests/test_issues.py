"""Issues: a member's report with its page's context, answered by the admins or the keeper;
the server's and the pages' errors caught and grouped; robots and floods turned away."""

import json
import logging
import re
import textwrap
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user
from nest_issues import service, tokens

from nest import create_app
from nest.bind import env_name

PASSWORD = "correct horse battery"
APP = """
module: {name: site, id: test.app.site, type: application, version: 0.3.1}
application: {title: Satul, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - name: issues
    route: /probleme
    config: {min_seconds: 0, per_hour: 3, categories: "trade = Trade; home = Houses; other = Something else"}
  - {name: rating, route: /nota, config: {min_votes: 1, per_minute: 50}}
  - name: comments
    route: /comentarii
    config: {min_seconds: 0, per_hour: 10}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    token, kept = tokens.make()
    env = {
        "NEST_APP_WORKSPACE": str(tmp_path / "ws"),
        env_name("site", "issues", "keeper_token_hash"): kept,
    }
    app = create_app(root, environ=env)
    with TestClient(app) as c:
        c.nest, c.db, c.token = app.state.nest, app.state.nest.bindings.get("nest.db"), token
        create_user(c.db, "ana@example.ro", PASSWORD, name="Ana")
        create_user(c.db, "ion@example.ro", PASSWORD, name="Ion")
        create_user(c.db, "root@example.ro", PASSWORD, roles=("admin",))
        yield c


def login(c, email):
    c.get("/cont/login")
    c.post(
        "/cont/login",
        data={"csrf_token": c.cookies["nest_csrf"], "email": email, "password": PASSWORD},
    )


def fields(page: str) -> dict[str, str]:
    return dict(re.findall(r'name="(csrf_token|stamp|context|page)" value="([^"]*)"', page))


def report(c, ctx=None, **values):
    page = c.get("/probleme/nou" + (f"?ctx={quote(json.dumps(ctx))}" if ctx else "")).text
    found = {
        k: v.replace("&#34;", '"').replace("&quot;", '"').replace("&#39;", "'")
        for k, v in fields(page).items()
    }
    data = {**found, "kind": "bug", "body": "Am apăsat pe Târg și pagina a rămas goală.", **values}
    return c.post("/probleme/nou", data=data, follow_redirects=False)


def test_a_member_reports_with_the_context_and_sees_the_answer(site):
    assert site.get("/probleme/nou", follow_redirects=False).status_code == 303  # signed in only
    login(site, "ana@example.ro")
    ctx = {
        "version": "0.94.3",
        "page": "/joc",
        "scene": "targ",
        "character": "Ana a lui Petru",
        "errors": ["TypeError: x"],
    }
    page = site.get(f"/probleme/nou?ctx={quote(json.dumps(ctx))}").text
    assert "Semnalează o problemă" in page and "version, pagina, scene, character, ultimele erori" in page
    r = report(site, ctx)
    assert r.status_code == 303 and "?trimis=1" in r.headers["location"]
    (row,) = service.listing(site.db)
    assert (
        row.version == "0.3.1"  # the server's, over what the page said
        and row.page == "/joc"
        and row.user_name == "Ana a lui Petru"
        and row.kind == "bug"
    )
    assert json.loads(row.context)["scene"] == "targ" and re.fullmatch(r"[0-9a-f]{64}", row.address)  # (its keyed hash alone)
    assert "Mulțumim" in site.get(r.headers["location"]).text
    told = [
        x
        for a in site.nest.gather("agent.attention")
        for x in (a or [])
        if x["key"] == "issues.new"
    ]
    assert told and told[0]["count"] == 1  # the keeper hears of it
    # the admin answers: the writer sees it, an internal note they never do
    service.add_note(site.db, row.id, "Mulțumim, am găsit cauza.", staff=True, name="Echipa")
    service.add_note(site.db, row.id, "Târgul cade la piețele goale.", staff=True, internal=True)
    assert service.unread(site.db, row.user_id) == 1 and site.get("/probleme/v1/unread").json() == {
        "unread": 1
    }
    page = site.get(f"/probleme/{row.id}").text
    assert "am găsit cauza" in page and "piețele goale" not in page and "Văzută" in page
    assert service.unread(site.db, row.user_id) == 0  # seen
    service.change(site.db, row.id, status="fixed", fixed_in="0.94.4")
    assert (
        service.unread(site.db, row.user_id) == 1
        and "Rezolvată (0.94.4)" in site.get("/probleme/").text
    )
    site.post(
        f"/probleme/{row.id}",
        data={"csrf_token": site.cookies["nest_csrf"], "body": "Acum merge, mulțumesc!"},
    )
    assert any(not n.staff and "merge" in n.body for n in service.notes(site.db, row.id))


def test_one_member_never_sees_another_s_report(site):
    login(site, "ana@example.ro")
    report(site)
    (row,) = service.listing(site.db)
    site.post("/cont/logout", data={"csrf_token": site.cookies["nest_csrf"]})
    site.cookies.clear()
    login(site, "ion@example.ro")
    assert site.get(f"/probleme/{row.id}").status_code == 404
    assert "Târg" not in site.get("/probleme/").text


def test_robots_and_floods_are_turned_away(site):
    login(site, "ana@example.ro")
    assert (
        report(site, website="http://spam.example").status_code == 303
    )  # the honeypot: quietly dropped
    assert service.listing(site.db, "all") == []
    assert report(site, body="nu merge").status_code == 400  # too short
    links = " ".join(f"http://x{i}.example" for i in range(7))
    assert "Prea multe linkuri" in report(site, body=f"Uitați {links} aici.").text
    assert report(site).status_code == 303
    assert (
        report(site).status_code == 303 and len(service.listing(site.db, "all")) == 1
    )  # sent twice: kept once
    report(site, body="A doua problemă, cu totul alta decât prima.")
    report(site, body="A treia problemă, iar alta, ca să ajungem la limită.")
    assert (
        "Prea multe semnalări"
        in report(site, body="A patra problemă, una de prea mult într-o oră.").text
    )
    huge = {"version": "1", "big": "x" * 900, **{f"k{i}": "y" * 900 for i in range(20)}}
    assert (
        len(json.dumps(service.context_of(huge, 8000))) <= 8000
        and service.context_of(huge, 8000)["version"] == "1"
    )
    assert service.context_of("not json", 100) == {} and service.context_of("[1, 2]", 100) == {}
    assert (
        service.page_path("//evil.example/") == "" and service.page_path("/joc?x=1") == "/joc?x=1"
    )


def test_the_servers_and_the_pages_errors_are_caught_and_grouped(site):
    catcher = site.nest.module_state["issues"]["catcher"]
    log = logging.getLogger("nest.test")
    for _ in range(3):
        try:
            {}["missing"]
        except KeyError:
            log.exception("the market failed")
    log.error("no exception: not an error group")
    catcher.flush()
    (group,) = service.errors(site.db)
    assert group.source == "server" and group.kind == "KeyError" and group.count == 3
    assert group.location.endswith(
        "test_issues.py:test_the_servers_and_the_pages_errors_are_caught_and_grouped"
    )
    assert json.loads(group.versions) == ["0.3.1"] and len(json.loads(group.samples)) == 3
    # a page's script error, with its CSRF header
    site.get("/probleme/v1/unread")
    sent = {
        "kind": "TypeError",
        "message": "x is undefined",
        "stack": "at render (http://testserver/play.3fa9c1d2.js:120:7)",
        "page": "/joc",
        "version": "0.94.3",
        "context": {"scene": "targ"},
    }
    headers = {"X-CSRF-Token": site.cookies["nest_csrf"]}
    assert site.post("/probleme/v1/errors", json=sent, headers=headers).status_code == 204
    assert (
        site.post("/probleme/v1/errors", json=sent).status_code == 403
    )  # not from the site's page
    client = [e for e in service.errors(site.db) if e.source == "client"]
    assert len(client) == 1 and client[0].location == "at render (/play.js"
    for _ in range(12):
        last = site.post("/probleme/v1/errors", json=sent, headers=headers)
    assert last.status_code == 429  # at most 10 a minute from one address
    # marked fixed, seen again in a later version: open again
    service.change_error(site.db, group.id, status="fixed", fixed_in="0.3.1")
    service.record_error(
        site.db,
        source="server",
        kind="KeyError",
        message="'missing'",
        location=group.location,
        version="0.3.2",
    )
    assert service.error(site.db, group.id).status == "open"


def test_the_keeper_reads_and_answers_with_its_token_only(site):
    login(site, "ana@example.ro")
    report(site, {"version": "0.94.3", "character": "Ana"})
    (row,) = service.listing(site.db)
    keeper = {"Authorization": f"Bearer {site.token}"}
    assert (
        site.get("/probleme/_keeper/v1/issues").status_code == 401
    )  # a member's cookie is not enough
    assert (
        site.get(
            "/probleme/_keeper/v1/issues", headers={"Authorization": "Bearer ni_wrong"}
        ).status_code
        == 401
    )
    found = site.get("/probleme/_keeper/v1/issues", headers=keeper).json()["issues"]
    assert [i["id"] for i in found] == [row.id] and found[0]["context"]["character"] == "Ana"
    later = site.get(
        f"/probleme/_keeper/v1/issues?since={found[0]['updated']}", headers=keeper
    ).json()["issues"]
    assert later == []  # nothing changed since
    done = site.post(
        f"/probleme/_keeper/v1/issues/{row.id}",
        headers=keeper,
        json={
            "answer": "Rezolvat în versiunea următoare.",
            "name": "Cancelaria",
            "status": "fixed",
            "fixed_in": "0.94.4",
            "github": "https://github.com/x/y/issues/7",
        },
    )
    shown = done.json()
    assert done.status_code == 200 and shown["status"] == "fixed" and shown["github"].endswith("/7")
    assert (
        shown["notes"][0]["body"].startswith("Rezolvat")
        and service.unread(site.db, row.user_id) == 1
    )
    assert (
        site.post(
            "/probleme/_keeper/v1/issues/999", headers=keeper, json={"status": "seen"}
        ).status_code
        == 404
    )
    errors = site.get("/probleme/_keeper/v1/errors", headers=keeper).json()["errors"]
    assert errors == []


def test_the_admin_panel_shows_reports_and_errors(site):
    login(site, "ana@example.ro")
    report(site, {"version": "0.94.3", "scene": "targ"})
    (row,) = service.listing(site.db)
    site.cookies.clear()
    login(site, "root@example.ro")
    page = site.get("/admin/issues/").text
    assert "Am apăsat pe Târg" in page
    one = site.get(f"/admin/issues/{row.id}").text
    assert "&#34;scene&#34;: &#34;targ&#34;" in one or '"scene": "targ"' in one
    assert service.one(site.db, row.id).status == "seen"  # opened: seen
    states = one[one.index('name="status"'):].split("</select>")[0]
    assert 'value="wontfix"' in states and ">wontfix<" not in states  # the states in words, not their codes
    csrf = site.cookies["nest_csrf"]
    site.post(
        f"/admin/issues/{row.id}", data={"csrf_token": csrf, "do": "answer", "body": "Ne uităm."}
    )
    site.post(
        f"/admin/issues/{row.id}", data={"csrf_token": csrf, "do": "change", "status": "wontfix"}
    )
    assert (
        service.one(site.db, row.id).status == "wontfix" and service.notes(site.db, row.id)[0].staff
    )
    assert site.get("/admin/issues/errors").status_code == 200


def test_the_board_publishes_votes_and_replies_and_suggests_before_writing(site):
    from nest_issues import board
    from nest_rating import service as rating

    login(site, "ana@example.ro")
    report(site, body="Târgul rămâne gol după ce îl deschid de trei ori.")
    r = report(site, kind="idea", body="O moară de apă pe râul satului, pentru grâu.")
    assert r.status_code == 303
    problem, idea = sorted(service.listing(site.db, "all"), key=lambda x: x.id)
    with pytest.raises(service.IssueError):
        board.publish(site.db, problem.id, "")  # a problem needs the admins' title
    board.publish(site.db, problem.id, "Târgul nu se deschide", "The market does not open")
    board.publish(site.db, idea.id, "")  # a proposal: its own words
    assert board.one(site.db, idea.id).public_title.startswith("O moară de apă")
    known = site.get("/probleme/cunoscute").text
    assert (
        "Târgul nu se deschide" in known and "rămâne gol" not in known
    )  # the writer's words stay private
    assert "moară" in site.get("/probleme/propuneri").text
    together = site.get("/probleme/cunoscute").text
    assert "moară" in together and "Târgul nu se deschide" in together  # one board: problems and proposals
    page = site.get(f"/probleme/p/{idea.id}").text
    assert "pentru grâu" in page  # a proposal shows its text
    assert (
        'name="subject" value="issues.issue:' in page and "comentarii" in page
    )  # votes and replies: Nest's modules
    # Ion votes for the mill: the rating module counts it, the board sorts by it, his reports list it
    site.post("/cont/logout", data={"csrf_token": site.cookies["nest_csrf"]})
    site.cookies.clear()
    login(site, "ion@example.ro")
    subject = board.subject(idea.id)
    site.post(
        "/nota/vot",
        data={
            "subject": subject,
            "kind": "updown",
            "value": "1",
            "back": "/",
            "sig": rating.sign(site.nest.secret, subject, "updown"),
            "csrf_token": site.cookies["nest_csrf"],
        },
    )
    assert site.nest.lookup("rating.summaries", [subject])[subject]["up"] == 1
    assert "moară" in site.get("/probleme/").text.split("Ce ai votat", 1)[1]
    # writing something like a published one: shown first, sent only when asked again
    page = site.get("/probleme/nou").text
    found = {
        k: v.replace("&#34;", '"')
        for k, v in re.findall(r'name="(csrf_token|stamp|context|page)" value="([^"]*)"', page)
    }
    r = site.post(
        "/probleme/nou",
        data={**found, "kind": "bug", "body": "Târgul nu se deschide deloc la mine."},
        follow_redirects=False,
    )
    assert r.status_code == 200 and "Târgul nu se deschide" in r.text and 'name="anyway"' in r.text
    r = site.post(
        "/probleme/nou",
        data={
            **found,
            "kind": "bug",
            "anyway": "1",
            "body": "Târgul nu se deschide deloc la mine.",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    # the keeper: published, votes, answering everyone
    keeper = {"Authorization": f"Bearer {site.token}"}
    votes = site.get("/probleme/_keeper/v1/votes", headers=keeper).json()["votes"]
    assert votes[str(idea.id)]["up"] == 1
    done = site.post(
        f"/probleme/_keeper/v1/issues/{problem.id}",
        headers=keeper,
        json={"answer_all": "Știm, îl reparăm.", "status": "planned"},
    ).json()
    assert (
        done["public"] and done["status"] == "planned" and any(n["public"] for n in done["notes"])
    )
    assert (
        "îl reparăm" in site.get(f"/probleme/p/{problem.id}").text
        and "Se repară" in site.get(f"/probleme/p/{problem.id}").text
    )
    off = site.post(
        f"/probleme/_keeper/v1/issues/{problem.id}", headers=keeper, json={"publish": False}
    ).json()
    assert not off["public"] and site.get(f"/probleme/p/{problem.id}").status_code == 404


def test_the_board_shows_its_items_by_category_and_no_tabs_inside_another_page(site):
    from nest_issues import board

    login(site, "ana@example.ro")
    report(site, body="Târgul rămâne gol după ce îl deschid de trei ori.")
    report(site, body="Casa nu se încălzește deloc iarna, nici cu foc.")
    report(site, body="Ușa de la han nu se deschide deloc niciodată.")
    a, b, c = sorted(service.listing(site.db, "all"), key=lambda x: x.id)
    assert 'name="category"' in site.get("/probleme/nou").text  # the writer may choose one
    common = {"kind": "bug", "context": {}, "page": "", "user_id": 99, "user_name": "X", "address": "y",
              "allowed_kinds": ["bug", "idea"], "max_length": 4000, "max_links": 5, "per_hour": 9,
              "allowed_categories": ["trade", "home", "other"]}
    chosen = service.add(site.db, body="Fântâna din sat nu dă apă de două zile.", category="home", **common)
    stray = service.add(site.db, body="Altceva care nu e în nicio cămară.", category="nonsense", **common)
    assert service.one(site.db, chosen).category == "home" and service.one(site.db, stray).category == ""
    board.publish(site.db, a.id, "Târgul nu se deschide", category="trade")
    board.publish(site.db, b.id, "Casa nu ține cald", category="home")
    board.publish(site.db, c.id, "Ușa hanului", category="")  # none: under Other, last
    page = site.get("/probleme/cunoscute").text
    assert page.index("Trade") < page.index("Târgul nu se deschide") < page.index("Houses") < page.index("Casa nu ține cald")
    assert page.index("Casa nu ține cald") < page.index("Ușa hanului")
    assert 'class="row issues-tabs"' in page  # its own tabs on its own page
    inside = site.get("/probleme/cunoscute", headers={"X-Nest-Embed": "content"}).text
    assert 'class="row issues-tabs"' not in inside and "Târgul nu se deschide" in inside  # a game's book has its own
    keeper = {"Authorization": f"Bearer {site.token}"}
    assert site.get("/probleme/_keeper/v1/categories", headers=keeper).json()["categories"][0] == ["trade", "Trade"]
