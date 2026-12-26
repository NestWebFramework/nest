"""Who may see a report: its writer's choice, the admins' answer, taken back; and what another site is told:
nothing that says who wrote it."""

import json
import re
import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user
from nest_issues import board, service, shown, tokens
from nest_issues.models import Issue
from nest_vouch import notes

from nest import create_app
from nest.bind import env_name

PASSWORD, KEY = "correct horse battery", "k" * 40
APP = """
module: {name: site, id: test.app.site, type: application, version: 1.4.0}
application: {title: The Game, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - name: vouch
    route: /vouch
    config: {slug: north, vouch_to: "club | The Club | https://club.example/enter/back; other | Other | https://other.example/back"}
  - name: issues
    route: /probleme
    config: {min_seconds: 0, per_hour: 50, writer_choice: true, feed_to: club, categories: "trade = Trade; home = Houses",
             kinds: "bug = Something does not work; idea = A proposal (an idea, a wish); abuse = A writing that breaks the rules"}
bind:
  nest.db: {providers: [db-sqlite]}
"""
FEED = "/probleme/_feed/v1"
NOBODY = ("ANA-ACCOUNT", "CHARACTER-SECRET", "PLACE-SECRET", "ERROR-SECRET", "PAGE-SECRET", "PRIVATE-ANSWER", "INTERNAL-NOTE", "ADDED-SECRET",
          "ana@example.ro", "STAFF-NAME", "GITHUB-SECRET", "shot-key", "BUG-PRIVATE", "IDEA-PRIVATE", "ABUSE-SECRET", "OLD-IDEA")  # fmt: skip


def make(tmp_path, app=APP, **env):
    root = tmp_path / "site"
    root.mkdir(exist_ok=True)
    (root / "module.yml").write_text(textwrap.dedent(app), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"),
                                     env_name("site", "vouch", "keys"): f"club={KEY},other={'q' * 40}", **env})  # fmt: skip


@pytest.fixture
def site(tmp_path):
    token, kept = tokens.make()
    app = make(tmp_path, **{env_name("site", "issues", "keeper_token_hash"): kept})
    with TestClient(app) as c:
        c.app_, c.nest, c.db, c.token = app, app.state.nest, app.state.nest.bindings.get("nest.db"), token
        c.ana = create_user(c.db, "ana@example.ro", PASSWORD, name="ANA-ACCOUNT").id
        create_user(c.db, "ion@example.ro", PASSWORD, name="Ion")
        create_user(c.db, "root@example.ro", PASSWORD, name="STAFF-NAME", roles=("admin",))
        yield c


def as_(c, who):
    c.cookies.clear()
    c.get("/cont/login")
    c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": f"{who}@example.ro", "password": PASSWORD})
    return c


def post(c, url, **data):
    return c.post(url, data={"csrf_token": c.cookies["nest_csrf"], **data}, follow_redirects=False)


def send(c, *, body="Vânzătorii ajung târziu la tarabe.", ctx=None, **data):
    page = c.get("/probleme/nou").text
    stamp = re.search(r'name="stamp" value="([^"]*)"', page)[1]
    r = post(c, "/probleme/nou", stamp=stamp, body=body, context=json.dumps(ctx or {}), anyway="1", **{"kind": "bug", **data})
    return int(re.search(r"/(\d+)\?trimis", r.headers["location"])[1]) if r.status_code == 303 else r


def ask(c, path=FEED, key=KEY, by="club", to="north", signed=None, now=None):
    return c.get(path, headers={notes.HEADER: notes.call(key, by=by, to=to, path=signed or path, now=now)})


def told(c):
    r = ask(c)
    assert r.status_code == 200, r.text
    return r.json()["issues"]


def test_the_writer_chooses_and_an_admin_reads_it_before_it_is_shown(site):
    as_(site, "ana")
    page = site.get("/probleme/nou").text
    assert "Cine o poate vedea?" in page and re.search(r'value="team" checked', page)  # the team alone, beforehand
    assert re.search(r'value="abuse" data-private', page) and 'value="bug" data-private' not in page
    assert send(site, who="all", title="").status_code == 400 and send(site, who="all", title="vezi http://x.ro").status_code == 400
    n = send(site, who="all", title="Vânzătorii vin târziu", category="trade")
    alone = send(site, body="Aceasta este numai pentru voi.", who="team")
    assert (service.one(site.db, n).share, service.one(site.db, alone).share) == (True, False)
    assert told(site) == [] and board.listing(site.db) == []  # nothing is shown by itself
    as_(site, "root")
    page = site.get("/admin/issues/?status=show").text
    assert "Vânzătorii vin târziu" in page and "numai pentru voi" not in page
    assert "Ce vor vedea membrii" in site.get(f"/admin/issues/{n}").text and "Ce vor vedea" not in site.get(f"/admin/issues/{alone}").text
    assert post(site, f"/admin/issues/{alone}", do="show", public_title="Cu sila").status_code == 400  # the writer said no
    assert post(site, f"/admin/issues/{n}", do="show", public_title="Vânzătorii ajung târziu", category="trade").status_code == 303
    (x,) = told(site)
    assert (x["title"], x["text"], x["category"], x["found_in"]) == (
        {"ro": "Vânzătorii ajung târziu"}, "Vânzătorii ajung târziu la tarabe.", "trade", "1.4.0")
    as_(site, "ion")
    assert "ajung târziu la tarabe" in site.get(f"/probleme/p/{n}").text
    # taken back by its writer: nowhere, and the admins cannot show it over their word
    assert post(site, f"/probleme/{n}/who", who="team").status_code == 404  # another's
    as_(site, "ana")
    assert "Fă-o din nou privată" in site.get(f"/probleme/{n}").text
    assert post(site, f"/probleme/{n}/who", who="team").status_code == 303
    assert told(site) == [] and site.get(f"/probleme/p/{n}").status_code == 404
    with pytest.raises(service.IssueError):
        board.publish(site.db, n, "x", words=True)
    # what was private may be let out by its writer alone, and waits again
    assert post(site, f"/probleme/{alone}/who", who="all", title="Pe scurt spus").status_code == 303
    assert [r.id for r in shown.waiting(site.db)] == [alone] and told(site) == []


def test_kept_private_with_a_word_to_its_writer(site):
    n = send(as_(site, "ana"), who="all", title="Se poate trișa la târg")
    as_(site, "root")
    assert post(site, f"/admin/issues/{n}", do="keep", body="").status_code == 400
    assert post(site, f"/admin/issues/{n}", do="keep", body="Arată cum se poate trișa.").status_code == 303
    assert shown.waiting(site.db) == [] and told(site) == []
    as_(site, "ana")
    page = site.get(f"/probleme/{n}").text
    assert "Arată cum se poate trișa." in page and "Echipa o ține privată." in page
    post(site, f"/probleme/{n}/who", who="team")
    assert post(site, f"/probleme/{n}/who", who="all", title="Încă o dată").status_code == 400  # not asked again and again


def test_a_report_about_somebody_is_never_offered_nor_told_by_a_forged_form(site):
    as_(site, "ana")
    n = send(site, kind="abuse", who="all", title="Scrie urât despre mine")
    odd = send(site, body="Un fel care nu există deloc.", kind="abuse ", who="all", title="Un fel ciudat")
    assert [service.one(site.db, i).share for i in (n, odd)] == [False, False]
    assert post(site, f"/probleme/{n}/who", who="all", title="Scrie urât despre mine").status_code == 400
    with site.db.session() as s, s.begin():  # (were it marked all the same)
        s.get(Issue, n).share = True
    as_(site, "root")
    for do in ("show", "publish"):
        assert post(site, f"/admin/issues/{n}", do=do, public_title="Scrie urât").status_code == 400
    with site.db.session() as s, s.begin():
        row = s.get(Issue, n)
        row.public, row.words, row.public_title = True, True, "Scrie urât"
    assert told(site) == []


def test_another_site_is_told_nothing_of_who_wrote_it(site):
    ctx = {"character": "CHARACTER-SECRET", "settlement": "PLACE-SECRET", "errors": ["ERROR-SECRET"], "page": "/joc?x=PAGE-SECRET"}
    as_(site, "ana")
    n = send(site, ctx=ctx, who="all", title="Un titlu bun")
    old = service.add(site.db, kind="idea", body="OLD-IDEA o moară pe râu.", context=ctx, page="/x", user_id=site.ana, user_name="CHARACTER-SECRET",
                      address="a", allowed_kinds=["bug", "idea"], max_length=4000, max_links=5, per_hour=50)  # fmt: skip
    private = send(site, ctx=ctx, body="BUG-PRIVATE nu merge poarta.", title="BUG-PRIVATE")
    idea = send(site, ctx=ctx, kind="idea", body="IDEA-PRIVATE un pod peste râu.", title="IDEA-PRIVATE")
    send(site, ctx=ctx, kind="abuse", body="ABUSE-SECRET a scris urât.", who="all", title="ABUSE-SECRET")
    post(site, f"/probleme/{n}", body="ADDED-SECRET și încă ceva.")
    service.add_note(site.db, n, "PRIVATE-ANSWER", staff=True, name="STAFF-NAME")
    service.add_note(site.db, n, "INTERNAL-NOTE", staff=True, name="STAFF-NAME", internal=True)
    with site.db.session() as s, s.begin():
        s.get(Issue, n).screenshot_key = "shot-key"
    as_(site, "root")
    post(site, f"/admin/issues/{n}", do="show", public_title="Un titlu bun")
    post(site, f"/admin/issues/{n}", do="answer_all", body="Se repară.")
    post(site, f"/admin/issues/{private}", do="publish", public_title="Poarta nu se deschide")  # under the team's title
    post(site, f"/admin/issues/{idea}", do="publish", public_title="Un pod")
    post(site, f"/admin/issues/{old}", do="publish", public_title="")
    post(site, f"/admin/issues/{n}", do="change", status="fixed", fixed_in="1.4.1", github="https://github.com/GITHUB-SECRET")
    r = ask(site)
    for secret in NOBODY:
        assert secret not in r.text, secret
    a, b = r.json()["issues"]  # the ideas: only with their writers' yes
    assert set(a) == {"id", "kind", "title", "category", "status", "found_in", "sent", "steps", "answers", "text", "fixed_in"}
    assert a["answers"][0]["text"] == "Se repară." and set(a["answers"][0]) == {"day", "text"} and a["fixed_in"] == "1.4.1"
    assert b["title"] == {"ro": "Poarta nu se deschide"} and "text" not in b
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", a["sent"]) and all(re.fullmatch(r"\d{4}-\d\d-\d\d", d) for d in a["steps"].values())
    # nor on the site's own board, which keeps what one said for the team alone from the others
    as_(site, "ion")
    assert "IDEA-PRIVATE" not in site.get(f"/probleme/p/{idea}").text and "OLD-IDEA" in site.get(f"/probleme/p/{old}").text
    # its writer's account gone: no longer shown
    site.nest.gather("account.forget", site.ana)
    assert "Un titlu bun" not in ask(site).text


def test_the_feed_answers_the_one_site_it_is_for_and_nobody_else(site):
    as_(site, "root")
    assert site.get(FEED).status_code == 404  # not even an administrator
    for wrong in (dict(key="z" * 40), dict(by="other", key="q" * 40), dict(by="nobody"), dict(to="south"), dict(signed="/probleme/"),
                  dict(signed=FEED + "?after=1"), dict(now=1.0)):  # fmt: skip
        assert ask(site, **wrong).status_code == 404, wrong
    missing = site.get("/probleme/_feed/v9")
    for odd in ("?after=abc", "?after=-1", "?after=" + "9" * 40):  # nothing says that the address is there
        assert site.get(FEED + odd).status_code == missing.status_code == 404
        assert ask(site, FEED + odd).status_code == 200
    site.cookies.clear()
    assert ask(site).json() == {"format": 1, "categories": {"trade": {"ro": "Trade", "en": "Trade"}, "home": {"ro": "Houses", "en": "Houses"}},
                                "issues": [], "next": 0}  # fmt: skip
    assert ask(site, FEED + "?after=5").status_code == 200 and ask(site).headers["cache-control"] == "no-store"


def test_pages_of_the_feed(site, monkeypatch):
    monkeypatch.setattr(shown, "PAGE", 2)
    for i in range(5):
        n = service.add(site.db, kind="bug", body=f"Ceva nu merge, a {i}-a oară.", context={}, page="", user_id=site.ana, user_name="", address="",
                        allowed_kinds=["bug"], max_length=4000, max_links=5, per_hour=50)  # fmt: skip
        board.publish(site.db, n, f"Greșeala {i}")
    service.change(site.db, 2, status="duplicate", duplicate_of=1)
    service.change(site.db, 3, status="wontfix", reason="Așa a fost gândit.")
    seen, after = [], 0
    while True:
        got = ask(site, f"{FEED}?after={after}").json()
        seen += got["issues"]
        if not (after := got["next"]):
            break
    assert [x["id"] for x in seen] == [1, 2, 3, 4, 5]
    assert seen[1]["duplicate_of"] == 1 and seen[2]["reason"] == "Așa a fost gândit." and "text" not in seen[0]


def test_nothing_changes_where_it_is_not_turned_on(tmp_path):
    app = make(tmp_path, APP.replace("writer_choice: true, feed_to: club, ", ""))
    with TestClient(app) as c:
        db = app.state.nest.bindings.get("nest.db")
        create_user(db, "ana@example.ro", PASSWORD, name="Ana")
        as_(c, "ana")
        assert "Cine o poate vedea" not in c.get("/probleme/nou").text
        n = send(c, kind="abuse", who="all", title="Un titlu")
        row = service.one(db, n)
        assert (row.share, row.title) == (None, "") and post(c, f"/probleme/{n}/who", who="all", title="Un titlu").status_code == 404
        assert ask(c).status_code == 404
        board.publish(db, n, "Sub titlul echipei")  # as before


def test_the_keeper_answers_a_report_that_may_be_shown(site):
    n = send(as_(site, "ana"), who="all", title="Un titlu bun")
    alone = send(site, body="Numai pentru voi, vă rog.")
    site.cookies.clear()
    key = {"Authorization": f"Bearer {site.token}"}
    at = "/probleme/_keeper/v1/issues/"
    assert site.post(f"{at}{alone}", headers=key, json={"publish": {"title": "x y z", "words": True}}).status_code == 400
    assert "text" not in str(told(site))
    done = site.post(f"{at}{n}", headers=key, json={"publish": {"title": "Un titlu bun", "words": True}, "found_in": "1.3.9"}).json()
    assert done["words"] and done["share"] and told(site)[0]["found_in"] == "1.3.9"
