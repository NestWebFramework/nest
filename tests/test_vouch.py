"""Signing in to one site with another's word (the vouch module): two real applications, one asked
and one that asks, and a browser going between them; each refusal; the links of an account."""

import base64
import json
import logging
import re
import textwrap
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from nest_auth import sessions
from nest_auth.models import Session, User
from nest_auth.sessions import create_user, update_account
from nest_vouch import notes, service, sites
from nest_vouch.models import Identity, Used, utcnow
from sqlalchemy import func, select, update

from nest import create_app
from nest.host import HostError

KEY, KEY2, SECRET = "k" * 40, "q" * 40, "s" * 40
PASSWORD = "a-long-passphrase-9"
NORTH, CLUB = "https://north.example", "https://club.example"

ISSUER = """
module: {{name: {name}, id: test.app.{name}, type: application, version: 0.1.0}}
application: {{title: {title}, port: 8000, theme: base, languages: [en, ro]}}
modules:
  - {{name: auth, route: /account, core: true}}
  - name: vouch
    route: /vouch
    config: {{slug: {name}, vouch_to: "club | The Club | https://club.example/enter/back"}}
bind:
  nest.db: {{providers: [db-sqlite]}}
"""
RECEIVER = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: The Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - name: auth
    route: /account
    core: true
    config: {reserved_names: "admin, moderator"}
  - {name: keys, route: /keys}
  - name: vouch
    route: /enter
    config:
      slug: club
      vouch_from: |
        north | North | https://north.example/vouch/ask | on | the first one
        south | South | https://south.example/vouch/ask
        west | West | https://west.example/vouch/ask | off | later
bind:
  nest.db: {providers: [db-sqlite]}
"""


def make(tmp_path, name, manifest, **environ):
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    (root / "module.yml").write_text(textwrap.dedent(manifest), encoding="utf-8")
    return create_app(root, environ={
        "NEST_APP_WORKSPACE": str(tmp_path / f"{name}-ws"), "NEST_ENV": "production", "NEST_MIGRATE": "auto", "NEST_SECRET_KEY": name * 10 + "x" * 32,
        **environ})


class Site:
    """An application and one browser on it."""

    def __init__(self, app, address):
        self.app, self.address, self.nest = app, address, app.state.nest
        self.db = self.nest.bindings.get("nest.db")
        self.c = TestClient(app, base_url=address, follow_redirects=False)

    def another_browser(self):
        return Site(self.app, self.address)

    def get(self, url):
        return self.c.get(url)

    def post(self, path, **data):
        self.c.get("/healthz")
        return self.c.post(path, data={"csrf_token": self.c.cookies["nest_csrf"], **data})

    def member(self, email):
        return create_user(self.db, email, PASSWORD, name=email.split("@")[0])

    def sign_in(self, email):
        assert self.post("/account/login", email=email, password=PASSWORD).status_code == 303
        return self


@pytest.fixture
def two(tmp_path):
    north = Site(make(tmp_path, "north", ISSUER.format(name="north", title="North"), NEST_NORTH__VOUCH__KEYS=f"club={KEY}",
                      NEST_NORTH__VOUCH__SUBJECT_SECRET=SECRET), NORTH)
    club = Site(make(tmp_path, "club", RECEIVER, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, south={KEY2}, west={KEY}"), CLUB)
    north.member("ana@example.org")
    return north, club


def ask(club, issuer="north", next="/"):
    """Begun at the club: the address the browser is sent to, and its state."""
    r = club.get(f"/enter/start/{issuer}?next={next}")
    assert r.status_code == 303
    return r.headers["location"], parse_qs(urlsplit(r.headers["location"]).query)["state"][0]


def vouched(north, club, next="/"):
    """The whole way to the note: the address north sends the browser back to."""
    where, state = ask(club, next=next)
    assert north.get(where).status_code == 200
    return north.post("/vouch/ask", to="club", state=state, answer="yes").headers["location"]


def come_in(north, club, name="Ilinca", next="/"):
    r = club.get(vouched(north, club, next))
    if r.headers.get("location") == "/enter/name":
        r = club.post("/enter/name", name=name)
    assert r.status_code == 303
    return r


def who(club):
    """The account this browser is signed in to at the club, by its own page (else None)."""
    r = club.get("/account/account")
    return re.search(r'name="name"[^>]*value="([^"]*)"', r.text).group(1) if r.status_code == 200 else None


def count(site, model):
    with site.db.session() as s:
        return s.scalar(select(func.count()).select_from(model))


def note(state, key=KEY, **more):
    return notes.make(key, **{"iss": "north", "aud": "club", "sub": "a" * 43, "state": state, **more})


def refused(r, status=403):
    assert r.status_code == status
    assert "nest_session" not in r.headers.get("set-cookie", "")
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    return r.text


# --- the way there and back ---------------------------------------------------------------------


def test_a_member_comes_in_chooses_a_name_and_comes_back(two):
    north, club = two
    page = club.get("/enter/?next=/account/account").text
    assert 'href="/enter/start/north?next=/account/account"' in page and "the first one" in page
    assert "start/west" not in page and "later" in page  # not open yet: shown, with no way in

    begun = club.get("/enter/start/north?next=/account/account")
    assert begun.headers["cache-control"] == "no-store" and begun.headers["referrer-policy"] == "no-referrer"
    cookie = begun.headers["set-cookie"]
    assert all(w in cookie for w in ("HttpOnly", "Secure", "SameSite=lax"))
    where = begun.headers["location"]
    assert where.startswith("https://north.example/vouch/ask?to=club&state=")

    # not signed in at north: its own sign-in, then back to the question
    login = north.get(where)
    assert login.status_code == 303 and login.headers["location"].startswith("/account/login?next=/vouch/ask")
    back_to = parse_qs(urlsplit(login.headers["location"]).query)["next"][0]
    asked = north.post("/account/login", email="ana@example.org", password=PASSWORD, next=back_to)
    question = north.get(asked.headers["location"])
    assert question.status_code == 200 and "Go to The Club?" in question.text and "your email address" in question.text
    with north.db.session() as s, s.begin():  # a member who has no email is not told of one
        s.execute(update(User).where(User.email == "ana@example.org").values(email=None))
    sessions._forget()
    assert "your email address" not in north.get(asked.headers["location"]).text
    with north.db.session() as s, s.begin():
        s.execute(update(User).values(email="ana@example.org"))
    sessions._forget()
    assert question.headers["cache-control"] == "no-store" and question.headers["referrer-policy"] == "no-referrer"
    # the form's answer may lead to that one site, by the page's policy too
    assert "form-action 'self' https://club.example;" in question.headers["content-security-policy"]

    state = parse_qs(urlsplit(where).query)["state"][0]
    yes = north.post("/vouch/ask", to="club", state=state, answer="yes")
    assert yes.status_code == 303 and yes.headers["location"].startswith("https://club.example/enter/back?t=")
    assert yes.headers["cache-control"] == "no-store" and yes.headers["referrer-policy"] == "no-referrer"
    # nothing of the member is told but the number
    token = parse_qs(urlsplit(yes.headers["location"]).query)["t"][0]
    raw = token.split(".")[0]
    body = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    assert set(body) == {"v", "iss", "aud", "sub", "state", "x", "j"} and body["sub"] == notes.subject(SECRET, "club", 1)

    landed = club.get(yes.headers["location"])
    assert landed.headers["location"] == "/enter/name" and who(club) is None  # no name yet: not signed in
    assert "What shall we call you?" in club.get("/enter/name").text
    assert "kept for those" in refused(club.post("/enter/name", name="Moderator"), 400)
    assert "has 3 to 40 characters" in refused(club.post("/enter/name", name="x"), 400)
    named = club.post("/enter/name", name="Ilinca")
    assert named.status_code == 303 and named.headers["location"] == "/account/account" and who(club) == "Ilinca"
    with club.db.session() as s:
        u = s.scalar(select(User).where(User.name == "Ilinca"))
        assert (u.email, u.password_hash, u.roles) == (None, None, "")

    # another browser of theirs: the same account, no question of a name
    second = club.another_browser()
    assert come_in(north, second, next="/account/account").headers["location"] == "/account/account"
    assert who(second) == "Ilinca" and count(club, User) == 1


def test_a_name_is_nobody_elses(two):
    north, club = two
    come_in(north.sign_in("ana@example.org"), club)
    north.member("dan@example.org")
    other, there = club.another_browser(), north.another_browser().sign_in("dan@example.org")
    other.get(vouched(there, other))
    assert "already has this name" in refused(other.post("/enter/name", name="ilinca"), 400)
    assert other.post("/enter/name", name="Dan").status_code == 303 and who(other) == "Dan"


def test_of_two_taking_a_name_at_once_one_has_it(two, monkeypatch):
    north, club = two
    club.member("ilinca@example.org")
    club.get(vouched(north.sign_in("ana@example.org"), club))
    monkeypatch.setattr("nest_vouch.web.name_problem", lambda *a, **k: "")  # asked before the other's was written
    assert "already has this name" in refused(club.post("/enter/name", name="Ilinca"), 400)
    assert who(club) is None
    assert club.post("/enter/name", name="Ilinca Pop").status_code == 303 and who(club) == "Ilinca Pop"


def test_the_step_of_the_name_opens_the_account_once(two):
    north, club = two
    club.get(vouched(north.sign_in("ana@example.org"), club))
    copied = dict(club.c.cookies)
    assert club.post("/enter/name", name="Ilinca").status_code == 303
    other = club.another_browser()
    for name, value in copied.items():
        other.c.cookies.set(name, value)
    r = other.post("/enter/name", name="Alta")
    assert r.headers["location"] == "/enter/" and who(other) is None and who(club) == "Ilinca"


def test_the_pages_in_romanian(two):
    north, club = two
    north.sign_in("ana@example.org")
    where, _ = ask(club)
    page = north.c.get(where, headers={"accept-language": "ro"}).text
    assert "Mergi la The Club?" in page and "The Club nu află" in page and "Rămân aici" in page


def test_signed_out_before_the_yes_one_signs_in_again(two, tmp_path):
    north, club = two
    where, state = ask(club)
    r = north.post("/vouch/ask", to="club", state=state, answer="yes")
    assert r.status_code == 303 and r.headers["location"] == urlsplit(where)._replace(scheme="", netloc="").geturl()
    own = Site(make(tmp_path, "north", ISSUER.format(name="north", title="North"), NEST_NORTH__VOUCH__KEYS=f"club={KEY}",
                    NEST_NORTH__VOUCH__SUBJECT_SECRET=SECRET, NEST_NORTH__VOUCH__SIGN_IN="/door"), NORTH)
    assert own.get(where).headers["location"] == f"/door?next=/vouch/ask%3Fto%3Dclub%26state%3D{state}"


def test_one_who_says_no_stays(two):
    north, club = two
    north.sign_in("ana@example.org")
    _, state = ask(club)
    for said in ("no", "", "maybe"):
        r = north.post("/vouch/ask", to="club", state=state, answer=said)
        assert r.status_code == 303 and r.headers["location"] == "/"


def test_the_way_is_found_again_when_signing_in_led_elsewhere(two):
    from nest_vouch import waiting

    north, club = two
    where, state = ask(club)
    north.get(where)
    seen = []

    @north.app.get("/landing")
    def landing(request: Request):
        seen.append(waiting(request))
        return {}

    north.get("/landing")
    north.sign_in("ana@example.org").get("/landing")
    assert seen[0] is None and seen[1] == {"title": "The Club", "url": f"/vouch/ask?to=club&state={state}"}
    north.post("/vouch/ask", to="club", state=state, answer="no")
    north.get("/landing")
    assert seen[2] is None


# --- what is refused ------------------------------------------------------------------------------


def test_the_number_is_the_same_at_one_site_and_another_elsewhere():
    assert notes.subject(SECRET, "club", 7) == notes.subject(SECRET, "club", 7)
    others = {notes.subject(SECRET, "club", 8), notes.subject(SECRET, "guild", 7), notes.subject("z" * 40, "club", 7)}
    assert len(others) == 3 and notes.subject(SECRET, "club", 7) not in others


def test_a_note_is_read_only_as_it_was_signed():
    state = "s" * 32
    t = notes.make(KEY, iss="north", aud="club", sub="a" * 43, state=state, now=1000)
    ok = {"iss": "north", "aud": "club"}
    assert notes.read(KEY, t, **ok, now=1059)["state"] == state
    assert notes.read(KEY, t, **ok, now=1061) is None  # ended
    assert notes.read(KEY, t, **ok, now=900) is None  # ends too far away
    assert notes.read(KEY2, t, **ok, now=1000) is None
    assert notes.read("", t, **ok, now=1000) is None
    assert notes.read(KEY, t, iss="south", aud="club", now=1000) is None
    assert notes.read(KEY, t, iss="north", aud="guild", now=1000) is None
    raw, sig = t.split(".")
    for bad in ("", ".", raw, f"{raw}.", f"{raw}.é", f"{raw}x.{sig}", f"{t}.{sig}", "a" * 5000):
        assert notes.read(KEY, bad, **ok, now=1000) is None


@pytest.mark.parametrize("how", ["wrong key", "ended", "another audience", "another issuer", "another state", "no note", "junk"])
def test_a_note_that_is_not_for_this_sign_in_is_refused(two, how):
    _, club = two
    _, state = ask(club)
    t = {
        "wrong key": lambda: note(state, key=KEY2),
        "ended": lambda: note(state, now=1),
        "another audience": lambda: note(state, aud="guild"),
        "another issuer": lambda: note(state, iss="south"),
        "another state": lambda: note("z" * 32),
        "no note": lambda: "",
        "junk": lambda: "%C3%A9.%C3%A9",
    }[how]()
    assert "has ended, or was begun in another browser" in refused(club.get(f"/enter/back?t={t}"))
    # (one of the site's own, come to a browser it is not for, is good for nobody any more)
    assert count(club, User) == 0 and count(club, Used) == (how == "another state")
    # the sign-in this browser began still stands
    assert club.get(f"/enter/back?t={note(state)}").headers["location"] == "/enter/name"


def test_the_key_is_that_of_the_site_gone_to(two):
    """South's own key does not make a note of north's, nor one asked of south pass for north's."""
    _, club = two
    _, state = ask(club, "south")
    refused(club.get(f"/enter/back?t={note(state)}"))
    refused(club.get(f"/enter/back?t={note(state, key=KEY2)}"))
    assert club.get(f"/enter/back?t={note(state, key=KEY2, iss='south')}").status_code == 303


def test_a_note_is_good_once(two):
    north, club = two
    back = vouched(north.sign_in("ana@example.org"), club)
    kept = dict(club.c.cookies)
    assert club.get(back).headers["location"] == "/enter/name"
    refused(club.get(back))  # the state is gone with the first use
    club.c.cookies.clear()
    club.c.cookies.update(kept)  # ... and kept by hand, the note is still used
    assert "already used" in refused(club.get(back))


def test_a_note_works_only_in_the_browser_that_asked(two):
    north, club = two
    back = vouched(north.sign_in("ana@example.org"), club)
    refused(club.another_browser().get(back))  # no state at all
    victim = club.another_browser()
    ask(victim)  # a state of its own
    refused(victim.get(back))
    changed = club.another_browser()
    changed.c.cookies.set("nest_vouch", club.c.cookies["nest_vouch"][:-2] + "zz")  # not as it was signed
    refused(changed.get(back))
    assert count(club, User) == 0


def test_the_return_address_is_never_the_requests(two):
    north, club = two
    north.sign_in("ana@example.org")
    where, state = ask(club)
    evil = "https://evil.example/enter/back"
    page = north.get(f"{where}&return_url={evil}&next={evil}")
    assert "evil" not in page.text.split("<main")[1].split("</main>")[0]  # (the language switch comes back here)
    assert "evil" not in page.headers["content-security-policy"]
    r = north.post("/vouch/ask", to="club", state=state, answer="yes", return_url=evil, next=evil)
    assert r.headers["location"].startswith("https://club.example/enter/back?t=")
    assert north.get(f"/vouch/ask?to=evil&state={state}").status_code == 404
    assert north.post("/vouch/ask", to="evil", state=state, answer="yes").status_code == 404
    assert north.get("/vouch/ask?to=club&state=short").status_code == 404
    assert north.get("/vouch/ask?to=club&state=%22%3E%3Cb%3E0123456789").status_code == 404


def test_where_one_goes_then_is_on_this_site(two):
    north, club = two
    north.sign_in("ana@example.org")
    for bad in ("https://evil.example/", "//evil.example", "/\\evil.example"):
        browser = club.another_browser()
        assert come_in(north, browser, next=bad).headers["location"] == "/"
    # the name's page, signed in: the same
    assert browser.post("/enter/name", name="Ilinca", next="//evil.example").headers["location"] == "/"


def test_a_yes_needs_the_forms_token(two):
    north, club = two
    north.sign_in("ana@example.org")
    _, state = ask(club)
    assert north.c.post("/vouch/ask", data={"to": "club", "state": state, "answer": "yes"}).status_code == 403
    # a page that gives no referrer sends its form from "null"
    r = north.c.post("/vouch/ask", headers={"origin": "null"}, data={
        "to": "club", "state": state, "answer": "yes", "csrf_token": north.c.cookies["nest_csrf"]})
    assert r.status_code == 303


def test_a_barred_member_is_not_vouched_for(two):
    north, club = two
    north.sign_in("ana@example.org")
    where, state = ask(club)
    north.nest._lookups.setdefault("vouch.refused", []).append(("game", lambda uid: True if uid == 1 else None))
    assert "closed or suspended" in refused(north.post("/vouch/ask", to="club", state=state, answer="yes"))
    north.nest._lookups["vouch.refused"].clear()
    with north.db.session() as s, s.begin():  # suspended this moment: the session is still remembered
        s.execute(update(User).values(active=False))
    assert "closed or suspended" in refused(north.get(where))
    assert "closed or suspended" in refused(north.post("/vouch/ask", to="club", state=state, answer="yes"))


def test_a_closed_account_stays_closed(two):
    north, club = two
    come_in(north.sign_in("ana@example.org"), club)
    update_account(club.db, 1, roles=None, active=False, by=0)
    browser = club.another_browser()
    assert "This account is closed" in refused(browser.get(vouched(north, browser)))
    assert count(club, User) == 1


def test_an_account_given_the_sites_care_comes_in_otherwise(two):
    north, club = two
    come_in(north.sign_in("ana@example.org"), club)
    update_account(club.db, 1, roles=["admin"], active=True, by=0)
    browser = club.another_browser()
    assert "looks after the site" in refused(browser.get(vouched(north, browser)))


# --- an account's links ----------------------------------------------------------------------------


def test_a_site_is_linked_to_the_account_signed_in_after_asking(two):
    north, club = two
    club.member("ilie@example.org")
    club.sign_in("ilie@example.org")
    north.sign_in("ana@example.org")
    r = club.get(vouched(north, club, next="/enter/linked"))
    assert r.headers["location"] == "/enter/link" and count(club, Identity) == 0
    assert "signed in as ilie" in club.get("/enter/link").text
    # the question is that account's alone
    other = club.another_browser()
    club.member("vera@example.org")
    other.sign_in("vera@example.org")
    other.c.cookies.set("nest_vouch", club.c.cookies["nest_vouch"])
    refused(other.post("/enter/link", answer="yes"), 400)
    assert club.post("/enter/link", answer="yes").headers["location"] == "/enter/linked"
    page = club.get("/enter/linked").text
    assert "North" in page and "start/north" not in page and "start/south" in page  # the others may be linked too
    # now it opens that account, from anywhere; and once linked, nothing is asked again
    fresh = club.another_browser()
    assert come_in(north, fresh).headers["location"] == "/" and who(fresh) == "ilie"
    assert club.get(vouched(north, club)).headers["location"] == "/"


def test_no_leaves_the_account_as_it_was(two):
    north, club = two
    club.member("ilie@example.org")
    club.sign_in("ilie@example.org").get(vouched(north.sign_in("ana@example.org"), club))
    assert club.post("/enter/link", answer="no").status_code == 303
    assert count(club, Identity) == 0


def test_an_identity_linked_elsewhere_is_refused(two):
    north, club = two
    come_in(north.sign_in("ana@example.org"), club)
    club.member("ilie@example.org")
    other = club.another_browser().sign_in("ilie@example.org")
    assert "already linked to another account" in refused(other.get(vouched(north, other)), 409)
    # linked by another between the question and the yes
    north.member("dan@example.org")
    dan = north.another_browser().sign_in("dan@example.org")
    other.get(vouched(dan, other))
    service.link(club.db, "north", notes.subject(SECRET, "club", 2), 1)
    assert "already linked to another account" in refused(other.post("/enter/link", answer="yes"), 409)
    assert who(other) == "ilie"


def test_no_site_is_linked_to_an_account_with_rights(two):
    north, club = two
    create_user(club.db, "boss@example.org", PASSWORD, name="Boss", roles=("admin",))
    club.sign_in("boss@example.org")
    assert "looks after the site" in refused(club.get(vouched(north.sign_in("ana@example.org"), club)))


@pytest.fixture
def stepped(tmp_path):
    """The club asks a step of its own for its panel."""
    manifest = RECEIVER.replace('{reserved_names: "admin, moderator"}', '{reserved_names: "admin, moderator", panel_step: true}').replace(
        "  - {name: keys, route: /keys}", "  - {name: admin, route: /admin}\n  - {name: htmx, route: /htmx}\n  - {name: keys, route: /keys}")
    north = Site(make(tmp_path, "north", ISSUER.format(name="north", title="North"), NEST_NORTH__VOUCH__KEYS=f"club={KEY}",
                      NEST_NORTH__VOUCH__SUBJECT_SECRET=SECRET), NORTH)
    club = Site(make(tmp_path, "club", manifest, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, south={KEY2}"), CLUB)
    north.member("ana@example.org")
    create_user(club.db, "boss@example.org", PASSWORD, name="Boss", roles=("admin",))
    return north.sign_in("ana@example.org"), club


def test_where_the_panel_asks_its_own_step_the_administrator_links_a_site_and_comes_in_by_it(stepped):
    north, club = stepped
    boss = club.another_browser().sign_in("boss@example.org")
    assert "/enter/start/north" in boss.get("/enter/linked").text
    assert boss.get(vouched(north, boss)).headers["location"] == "/enter/link"
    assert boss.post("/enter/link", answer="yes").status_code == 303 and count(club, User) == 1
    # from another browser, by the other site alone: the same account, and none of its rights
    there = club.another_browser()
    assert there.get(vouched(north, there)).headers["location"] == "/" and who(there) == "Boss"
    r = there.get("/admin/")
    assert r.status_code == 303 and r.headers["location"].startswith("/account/panel?next=")
    r = there.post("/admin/settings/auth")
    assert r.status_code == 303 and r.headers["location"].startswith("/account/panel?")
    # such a session gives itself no other way in, nor another site
    assert there.post("/account/panel/password", new="another horse battery", again="another horse battery").status_code == 403
    assert there.post("/keys/acces/inregistrare/optiuni").status_code == 403
    page = there.get("/enter/linked").text
    assert "/enter/start/south" not in page and "open the panel on this device first" in page and "/account/panel?next=/enter/linked" in page
    refused(there.get(vouched_by_south(there)))
    assert count(club, Identity) == 1
    # with its own password the panel opens, and there it may
    assert there.post("/account/panel", password=PASSWORD).status_code == 303
    assert there.get("/admin/").status_code == 200 and "/enter/start/south" in there.get("/enter/linked").text


def vouched_by_south(browser):
    _to, state = ask(browser, "south")
    return f"/enter/back?t={notes.make(KEY2, iss='south', aud='club', sub='s' * 43, state=state)}"


def test_the_panels_hours_ended_between_the_question_and_the_yes(stepped):
    north, club = stepped
    boss = club.another_browser().sign_in("boss@example.org")
    boss.get(vouched(north, boss))
    with club.db.session() as s, s.begin():
        s.execute(update(Session).values(opened_at=utcnow() - timedelta(hours=13)))
    assert "Open the panel on this device first" in refused(boss.post("/enter/link", answer="yes"))
    assert count(club, Identity) == 0


def test_a_staff_account_never_comes_in_by_another_site(stepped):
    north, club = stepped
    boss = club.another_browser().sign_in("boss@example.org")
    boss.get(vouched(north, boss))
    boss.post("/enter/link", answer="yes")
    with club.db.session() as s, s.begin():
        s.execute(update(User).values(staff=True))
    there = club.another_browser()
    assert "looks after the site" in refused(there.get(vouched(north, there)))


def test_the_last_way_in_is_not_unlinked(two):
    north, club = two
    come_in(north.sign_in("ana@example.org"), club)
    mine = service.identities(club.db, 1)[0].id
    r = club.post("/enter/unlink", identity=mine)
    assert r.status_code == 409 and "only way into your account" in r.text and count(club, Identity) == 1
    service.link(club.db, "west", "w" * 43, 1)  # a site not open is no way in
    assert club.post("/enter/unlink", identity=mine).status_code == 409
    service.link(club.db, "south", "b" * 43, 1)
    # another's is not one's own to take off
    club.member("ilie@example.org")
    other = club.another_browser().sign_in("ilie@example.org")
    assert other.post("/enter/unlink", identity=mine).status_code == 303 and count(club, Identity) == 3
    assert club.post("/enter/unlink", identity=mine).status_code == 303
    assert {i.iss for i in service.identities(club.db, 1)} == {"west", "south"}
    last = next(i.id for i in service.identities(club.db, 1) if i.iss == "south")
    assert club.post("/enter/unlink", identity=last).status_code == 409


def test_an_account_the_application_holds_keeps_its_sites(two):
    north, club = two
    come_in(north.sign_in("ana@example.org"), club)
    service.link(club.db, "south", "b" * 43, 1)
    held = {1}
    club.nest._lookups.setdefault("vouch.stays", []).append(("app", lambda uid: uid in held or None))
    mine = service.identities(club.db, 1)[0].id
    r = club.post("/enter/unlink", identity=mine)
    assert r.status_code == 409 and "decision about it still holds" in r.text and count(club, Identity) == 2
    held.clear()
    assert club.post("/enter/unlink", identity=mine).status_code == 303 and count(club, Identity) == 1


def test_a_home_s_ipv6_addresses_are_one():
    from types import SimpleNamespace  # noqa: PLC0415

    from nest_vouch.web import _client  # noqa: PLC0415

    def of(host):
        return _client(SimpleNamespace(client=SimpleNamespace(host=host)))

    assert of("2001:db8:1:2::1") == of("2001:db8:1:2:ffff::9") != of("2001:db8:1:3::1")
    assert of("192.0.2.1") != of("192.0.2.2") and of("testclient") == "testclient"


def test_with_a_password_every_site_may_be_unlinked(two):
    north, club = two
    club.member("ilie@example.org")
    club.sign_in("ilie@example.org").get(vouched(north.sign_in("ana@example.org"), club))
    club.post("/enter/link", answer="yes")
    assert club.post("/enter/unlink", identity=service.identities(club.db, 1)[0].id).status_code == 303
    assert count(club, Identity) == 0


def test_an_account_gone_takes_its_identities(two):
    from nest_auth import remove_account

    north, club = two
    come_in(north.sign_in("ana@example.org"), club)
    assert club.nest.gather_named("account.export", 1)[-1][1]["identities"][0]["site"] == "north"
    club.nest.gather("account.forget", 1)
    assert count(club, Identity) == 0
    remove_account(club.db, 1)
    browser = club.another_browser()
    come_in(north, browser, name="Anew")
    new = service.identities(club.db, 2)
    assert len(new) == 1
    remove_account(club.db, 2)  # removed by something that told nobody
    assert service.account_of(club.db, "north", new[0].sub) is None and count(club, Identity) == 0


def test_two_browsers_at_once_make_one_account(two):
    _, club = two
    uid = service.new_account(club.db, "north", "a" * 43)
    assert service.new_account(club.db, "north", "a" * 43) == uid and count(club, User) == 1


def test_the_keys_module_does_not_take_such_an_account_for_a_lost_one(two):
    from nest_keys import service as keys

    north, club = two
    come_in(north.sign_in("ana@example.org"), club)
    kept, later = set().union(*club.nest.gather("keys.kept")), utcnow() + timedelta(days=30)
    assert kept == {1}
    assert keys.cleanup(club.db, None, kept=kept, now=later) == (0, 0)
    assert keys.cleanup(club.db, None, now=later) == (1, 0)


# --- limits, logs, settings -------------------------------------------------------------------------


def test_too_many_tries_wait(two):
    north, club = two
    for _ in range(12):  # with nothing begun here, nothing was tried
        assert club.get("/enter/back?t=x").status_code == 403
    ask(club)
    for _ in range(10):
        assert club.get("/enter/back?t=x").status_code == 403
    r = club.get("/enter/back?t=x")
    assert r.status_code == 429 and r.headers["retry-after"] == "900" and "Wait 15 minutes" in r.text
    north.sign_in("ana@example.org")
    said = [north.post("/vouch/ask", to="club", state="s" * 32, answer="yes").status_code for _ in range(21)]
    assert said == [303] * 20 + [429]


def test_new_accounts_a_day_are_limited(tmp_path, two):
    _, club = two
    limited = Site(make(tmp_path, "club", RECEIVER, NEST_CLUB__VOUCH__KEYS=f"north={KEY}",
                        NEST_CLUB__VOUCH__NEW_ACCOUNTS_PER_DAY="1"), CLUB)
    codes = []
    for who_ in "ab":
        browser = limited.another_browser()
        _, state = ask(browser)
        codes.append(browser.get(f"/enter/back?t={note(state, sub=who_ * 43)}").status_code)
    assert codes == [303, 429] and count(limited, User) == 1


def test_no_note_is_in_a_log(two, caplog):
    north, club = two
    with caplog.at_level(logging.DEBUG), caplog.at_level(logging.DEBUG, logger="uvicorn.access"):  # (a server another test started left it higher)
        back = vouched(north.sign_in("ana@example.org"), club)
        line = logging.getLogger("uvicorn.access")
        for path in (back.removeprefix(CLUB), "/ro" + back.removeprefix(CLUB), "/vouch/ask?to=club&state=abc", "/other?t=1"):
            line.info('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "GET", path, "1.1", 303)
        club.get(back)
    token = back.split("?t=")[1]
    ours = [r.getMessage() for r in caplog.records if r.name.startswith(("nest", "uvicorn"))]
    assert not any(token in m or token.split(".")[1] in m or KEY in m for m in ours)
    lines = [m for m in ours if m.startswith("1.2.3.4")]
    assert '"GET /enter/back?... HTTP/1.1" 303' in lines[0] and "/ro/enter/back?... " in lines[1]
    assert "/vouch/ask?... " in lines[2] and "/other?t=1 " in lines[3]


def test_a_site_without_a_key_or_a_secret_is_off(tmp_path):
    north = Site(make(tmp_path, "north", ISSUER.format(name="north", title="North"), NEST_NORTH__VOUCH__KEYS=f"club={KEY}"), NORTH)
    assert north.get(f"/vouch/ask?to=club&state={'s' * 32}").status_code == 404  # nothing to number its members with
    assert north.get("/vouch/").status_code == 404  # it takes nobody's word
    north.member("ana@example.org")
    north.sign_in("ana@example.org")
    for path in ("back", "name", "link", "linked"):  # nor has it the pages of one that does
        assert north.get(f"/vouch/{path}").status_code == 404, path
    assert north.post("/vouch/unlink", identity=1).status_code == 404
    club = Site(make(tmp_path, "club", RECEIVER, NEST_CLUB__VOUCH__KEYS=f"west={KEY}"), CLUB)
    assert [s["open"] for s in club.nest.lookup("vouch.sites", None)] == [False, False, False]
    for slug in ("north", "west", "nowhere"):
        assert club.get(f"/enter/start/{slug}").status_code == 404


@pytest.mark.parametrize(("env", "says"), [
    ({"VOUCH_TO": "club | The Club | http://club.example/back"}, "https"),
    ({"VOUCH_TO": "club | The Club | https://club.example/back?x=1"}, "https"),
    ({"VOUCH_TO": "club | The Club | https://club.example;script-src *"}, "vouch_to"),
    ({"VOUCH_TO": "Club! | The Club | https://club.example/back"}, "short name"),
    ({"SLUG": ""}, "slug"),
    ({"KEYS": "club=tooshort"}, "fewer than 32"),
    ({"SUBJECT_SECRET": "tooshort"}, "subject_secret"),
])
def test_settings_that_do_not_hold_stop_the_start(tmp_path, env, says):
    with pytest.raises(HostError, match=says) as e:
        make(tmp_path, "north", ISSUER.format(name="north", title="North"), **{f"NEST_NORTH__VOUCH__{k}": v for k, v in env.items()})
    assert "tooshort" not in str(e.value)


def test_the_lists_are_read_as_written():
    of, wrong = sites.parse("a | A | https://a.example/x | on | a | note; b | B | http://localhost:8000/y | off", f"a={KEY}",
                            asked=True, https=False)
    assert not wrong and of["a"].note == "a | note" and of["a"].usable and not of["b"].open
    assert of["a"].origin == "https://a.example" and KEY not in repr(of["a"])


def test_the_tables_are_as_the_models_say(two):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from nest_vouch.models import Base

    engine = two[1].db.engine()
    with engine.connect() as conn:
        ours = MigrationContext.configure(conn, opts={
            "include_object": lambda o, name, kind, *_: kind != "table" or name in Base.metadata.tables})
        assert compare_metadata(ours, Base.metadata) == []


# --- "I already have a name here" ---------------------------------------------------------------------


NEW, OLD = "n" * 43, "o" * 43  # a member as south and as north number them


def arrive(club, issuer, sub, how=""):
    """Back at the club from a site that vouched: the answer. ``how``: "?have=1" from the name's page."""
    r = club.get(f"/enter/start/{issuer}{how}")
    assert r.status_code == 303 and "state=" in r.headers["location"], r.headers["location"]
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    return club.get(f"/enter/back?t={note(state, iss=issuer, sub=sub, key={'north': KEY, 'south': KEY2, 'west': KEY}[issuer])}")


@pytest.fixture
def named(two):
    """The club, where a member of north is Ilinca (account 1), and a browser of hers signed out."""
    club = two[1]
    arrive(club, "north", OLD)
    assert club.post("/enter/name", name="Ilinca").status_code == 303
    return club.another_browser()


def carry(browser, cookies):
    """Cookies kept by hand, put in a browser as the site itself would."""
    for name, value in cookies.items():
        browser.c.cookies.set(name, value, domain="club.example", path="/")


def asked(club, new=NEW, next="/account/account"):
    """New from south, on to north by the offer: at the question."""
    _, state = ask(club, "south", next)
    assert club.get(f"/enter/back?t={note(state, iss='south', sub=new, key=KEY2)}").headers["location"] == "/enter/name"
    r = arrive(club, "north", OLD, "?have=1")
    assert r.status_code == 303 and r.headers["location"] == "/enter/have"
    return club


def owner(club, iss="south", sub=NEW):
    return service.account_of(club.db, iss, sub)


def still_naming(club, name="Ileana"):
    """Nothing was linked, nobody signed in, and the step of the name is as it was."""
    assert who(club) is None and owner(club) not in (None, 1)
    assert "What shall we call you?" in club.get("/enter/name").text
    assert club.post("/enter/name", name=name).status_code == 303 and who(club) == name
    assert owner(club) != 1


def test_two_sites_one_name(named):
    club = named
    assert arrive(club, "south", NEW).headers["location"] == "/enter/name" and count(club, User) == 2
    page = club.get("/enter/name").text
    assert "I already have a name here" in page and 'href="/enter/start/north?have=1"' in page
    assert "start/south" not in page and "start/west" not in page  # not the one come from, nor one that is off
    club = asked(club.another_browser())
    assert who(club) is None and owner(club) != 1  # nothing by itself
    question = club.get("/enter/have")
    assert "Link South to the name Ilinca?" in question.text and "With your account on North you are Ilinca here" in question.text
    assert question.headers["cache-control"] == "no-store" and question.headers["referrer-policy"] == "no-referrer"
    assert NEW not in question.text and OLD not in question.text
    yes = club.post("/enter/have", answer="yes")
    assert yes.status_code == 303 and yes.headers["location"] == "/account/account" and yes.headers["cache-control"] == "no-store"
    assert who(club) == "Ilinca" and count(club, User) == 1  # none without a name is left
    assert {i.iss for i in service.identities(club.db, 1)} == {"north", "south"}
    assert not {"nest_vouch", "nest_vouch_name"} & set(club.c.cookies)
    fresh = club.another_browser()
    assert arrive(fresh, "south", NEW).headers["location"] == "/" and who(fresh) == "Ilinca"


def test_the_question_in_romanian(named):
    page = asked(named).c.get("/enter/have", headers={"accept-language": "ro"}).text
    assert "Legăm South de numele Ilinca?" in page and "Da, leagă" in page
    page = named.c.get("/enter/name", headers={"accept-language": "ro"}).text
    assert "Am deja un nume aici" in page


@pytest.mark.parametrize("answer", ["no", "", "maybe"])
def test_a_no_links_nothing(named, answer):
    club = asked(named)
    kept = dict(club.c.cookies)
    r = club.post("/enter/have", answer=answer)
    assert r.status_code == 303 and r.headers["location"] == "/enter/name"
    carry(club, kept)  # the question kept by hand: it was answered
    assert "already used" in refused(club.post("/enter/have", answer="yes"))
    still_naming(club)


def test_one_unknown_at_the_other_site_too_is_asked_for_a_name(named):
    club = named
    arrive(club, "south", NEW)
    r = arrive(club, "north", "u" * 43, "?have=1")
    assert r.headers["location"] == "/enter/name?known=no"
    assert "has no name here yet, so nothing was linked" in club.get("/enter/name?known=no").text
    assert owner(club, "north", "u" * 43) is None and count(club, User) == 2  # no account for a mere try
    # one that stopped at the name too has none to give
    arrive(club.another_browser(), "north", "v" * 43)
    assert arrive(club, "north", "v" * 43, "?have=1").headers["location"] == "/enter/name?known=no"
    still_naming(club)


def test_back_and_yes_again_at_the_other_site_the_name_still_waits(named):
    club = named
    arrive(club, "south", NEW)
    state = parse_qs(urlsplit(club.get("/enter/start/north?have=1").headers["location"]).query)["state"][0]
    first = f"/enter/back?t={note(state, sub=OLD)}"
    assert club.get(first).headers["location"] == "/enter/have"
    for again in (first, f"/enter/back?t={note(state, sub=OLD)}"):  # refused, with the way to the name and not to the start
        assert 'href="/enter/name"' in refused(club.get(again))
    assert 'href="/enter/"' in refused(club.another_browser().get(first))
    still_naming(club)


def test_a_yes_to_the_name_needs_the_forms_token(named):
    club = asked(named)
    assert club.c.post("/enter/have", data={"answer": "yes"}).status_code == 403
    assert club.get("/enter/have?answer=yes").status_code == 200  # (read, it does nothing)
    still_naming(club)


def test_a_quarter_of_an_hour_later_nothing_is_linked(named, monkeypatch):
    import time

    from nest_vouch import web

    late, now = named, time.time
    clock = type("Clock", (), {"time": staticmethod(lambda: now() + ahead)})
    ahead = 0
    monkeypatch.setattr(web, "time", clock)
    arrive(late, "south", NEW)
    ahead = 10 * 60
    assert arrive(late, "north", OLD, "?have=1").headers["location"] == "/enter/have"
    begun = late.get("/enter/start/north?have=1").headers["location"]
    ahead = 16 * 60  # the question would hold; the step of the name, begun before it, does not
    assert late.get("/enter/have").headers["location"] == "/enter/name"
    back_ = late.get(f"/enter/back?t={note(parse_qs(urlsplit(begun).query)['state'][0], sub=OLD)}")
    assert "has ended" in refused(back_)
    refused(late.post("/enter/have", answer="yes"), 400)
    assert late.get("/enter/name").headers["location"] == "/enter/"
    assert late.get("/enter/start/north?have=1").headers["location"] == "/enter/name"  # nor is anything begun
    assert who(late) is None and owner(late) == 2


def test_the_question_is_this_browsers(named):
    club = asked(named)
    other = club.another_browser()
    refused(other.post("/enter/have", answer="yes"), 400)
    carry(other, {"nest_vouch": club.c.cookies["nest_vouch"]})  # without the step of the name
    refused(other.post("/enter/have", answer="yes"), 400)
    arrive(other, "south", "m" * 43)  # ... or with another's
    carry(other, {"nest_vouch": club.c.cookies["nest_vouch"]})
    refused(other.post("/enter/have", answer="yes"), 400)
    assert owner(club) == 2 and owner(club, sub="m" * 43) == 3 and who(other) is None


def test_the_yes_is_good_once(named):
    club = asked(named)
    kept = dict(club.c.cookies)
    assert club.post("/enter/have", answer="yes").status_code == 303
    other = club.another_browser()
    carry(other, {n: v for n, v in kept.items() if n.startswith("nest_vouch")})
    refused(other.post("/enter/have", answer="yes"), 400)
    assert other.post("/enter/name", name="Alta").headers["location"] == "/enter/"
    assert who(other) is None and count(club, User) == 1


def test_named_in_another_tab_the_question_is_over(named):
    club = asked(named)
    other = club.another_browser()
    carry(other, dict(club.c.cookies))
    assert other.post("/enter/name", name="Ileana").status_code == 303 and who(other) == "Ileana"
    refused(club.post("/enter/have", answer="yes"), 400)
    assert owner(club) == 2 and count(club, User) == 2 and who(club) is None


def test_named_in_the_same_moment_it_is_not_moved(named, monkeypatch):
    club = asked(named)
    real = service.take

    def meanwhile(db, iss, sub, holder, user_id):
        with db.session() as s, s.begin():
            s.execute(update(User).where(User.id == holder).values(name="Ileana"))
        return real(db, iss, sub, holder, user_id)

    monkeypatch.setattr(service, "take", meanwhile)
    refused(club.post("/enter/have", answer="yes"), 409)
    assert owner(club) == 2 and count(club, User) == 2


@pytest.mark.parametrize("gone", [True, False])  # the account made for them: gone, or about to be
def test_linked_in_the_same_moment_the_name_is_not_given(named, monkeypatch, gone):
    club = asked(named)
    from nest_auth import remove_account
    from nest_vouch import web

    def meanwhile(*a, **k):
        assert service.take(club.db, "south", NEW, 2, 1)
        if gone:
            remove_account(club.db, 2)
        return ""

    monkeypatch.setattr(web, "name_problem", meanwhile)
    assert club.post("/enter/name", name="Ileana").headers["location"] == "/enter/"
    assert who(club) is None and owner(club) == 1


def test_a_closed_account_gains_nothing_by_a_new_site(named):
    club = named
    update_account(club.db, 1, roles=None, active=False, by=0)
    arrive(club, "south", NEW)
    page = refused(arrive(club, "north", OLD, "?have=1"))
    assert "This account is closed" in page and 'href="/enter/name"' in page
    update_account(club.db, 1, roles=None, active=True, by=0)
    asked(club)
    update_account(club.db, 1, roles=None, active=False, by=0)  # closed between the question and the yes
    refused(club.post("/enter/have", answer="yes"), 400)
    still_naming(club)


def test_an_account_with_rights_is_linked_to_no_new_site(named):
    club = named
    create_user(club.db, "boss@example.org", PASSWORD, name="Boss", roles=("admin",))  # (one administrator stays)
    update_account(club.db, 1, roles=["admin"], active=True, by=0)
    arrive(club, "south", NEW)
    assert "looks after the site" in refused(arrive(club, "north", OLD, "?have=1"))
    update_account(club.db, 1, roles=[], active=True, by=0)
    asked(club)
    update_account(club.db, 1, roles=["admin"], active=True, by=0)
    assert "looks after the site" in refused(club.post("/enter/have", answer="yes"))
    assert who(club) is None and owner(club) == 3
    assert club.post("/enter/name", name="Ileana").status_code == 303 and who(club) == "Ileana"


def test_a_role_that_gives_rights_is_enough(named):
    club = asked(named)
    club.nest._lookups["auth.entrusted"].insert(0, ("app", lambda uid: {uid} if uid == 1 else None))
    assert "looks after the site" in refused(club.post("/enter/have", answer="yes"))
    assert owner(club) == 2


def test_what_the_application_holds_is_not_moved(named):
    club = asked(named)
    club.nest._lookups.setdefault("vouch.stays", []).append(("app", lambda uid: uid == 2 or None))
    refused(club.post("/enter/have", answer="yes"), 409)
    assert owner(club) == 2 and count(club, User) == 2


def test_the_other_sites_member_unlinked_meanwhile(named):
    club = asked(named)
    with club.db.session() as s, s.begin():
        s.execute(update(Identity).where(Identity.sub == OLD).values(sub="z" * 43))
    refused(club.post("/enter/have", answer="yes"), 400)
    still_naming(club)


def test_signed_in_as_another_meanwhile(named):
    club = asked(named)
    club.member("ilie@example.org")
    club.sign_in("ilie@example.org")
    refused(club.post("/enter/have", answer="yes"), 400)
    assert who(club) == "ilie" and owner(club) == 2
    # and one signed in is offered nothing on the page of the name
    assert "I already have a name" not in club.get("/enter/name").text


def test_signed_in_as_the_same_one_meanwhile(named):
    club = named
    arrive(club, "south", NEW)
    assert arrive(club, "north", OLD).headers["location"] == "/" and who(club) == "Ilinca"  # the ordinary way, in this tab
    assert "nest_vouch_name" not in club.c.cookies  # that step is over with the sign-in
    # the site left at the name's page is linked by the ordinary way: its account was never come in to
    assert arrive(club, "south", NEW).headers["location"] == "/enter/link"
    assert club.post("/enter/link", answer="yes").status_code == 303
    assert owner(club) == 1 and count(club, User) == 1


def test_no_offer_without_another_open_site(tmp_path, two):
    club = Site(make(tmp_path, "club", RECEIVER, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, west={KEY}"), CLUB)
    arrive(club, "north", OLD)
    page = club.get("/enter/name").text
    assert "What shall we call you?" in page and "I already have a name" not in page and "have=1" not in page
    # nor by hand: to the site one came from, or to one that is off or unknown
    assert club.get("/enter/start/north?have=1").headers["location"] == "/enter/name"
    assert club.get("/enter/start/west?have=1").status_code == 404
    assert club.get("/enter/start/nowhere?have=1").status_code == 404


def test_an_account_come_in_to_is_not_given_away(named):
    """Nameless, but used (a key's, say): it has more than the link."""
    club = named
    arrive(club, "south", NEW)
    with club.db.session() as s, s.begin():
        s.execute(update(User).where(User.id == 2).values(last_login_at=utcnow()))
    assert "I already have a name" not in club.get("/enter/name").text
    assert not service.take(club.db, "south", NEW, 2, 1) and owner(club) == 2


def test_two_of_one_title_are_told_apart(tmp_path, two):
    club = Site(make(tmp_path, "club", RECEIVER, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, south={KEY2}",
                     NEST_CLUB__VOUCH__VOUCH_FROM="north | Game | https://north.example/vouch/ask | on | first world; "
                                                  "south | Game | https://south.example/vouch/ask | on | second world"), CLUB)
    arrive(club, "north", OLD)
    club.post("/enter/name", name="Ilinca")
    page = asked(club.another_browser()).get("/enter/have").text
    assert "Link Game (second world) to the name Ilinca?" in page and "account on Game (first world)" in page


def test_nothing_of_the_question_is_in_a_log(named, caplog):
    with caplog.at_level(logging.DEBUG):
        club = asked(named)
        waiting_ = club.c.cookies["nest_vouch"], club.c.cookies["nest_vouch_name"]
        club.post("/enter/have", answer="yes")
    ours = [r.getMessage() for r in caplog.records if r.name.startswith(("nest", "uvicorn"))]
    assert any("linked to its account on south" in m for m in ours)
    assert not any(w in m for m in ours for w in (*waiting_, NEW, OLD))


def test_one_server_asks_the_other_for_something():
    """The header one site's server signs for an address of the other's: that address, that site, now."""
    said = notes.call(KEY, by="club", to="north", path="/told?after=1", now=1000)
    assert notes.called_by(said) == "club" and KEY not in said
    assert notes.called(KEY, said, to="north", path="/told?after=1", now=1000 + notes.LASTS)
    for wrong in (dict(to="south"), dict(path="/told?after=2"), dict(now=1000 + notes.LASTS + notes.CLOCKS + 1), dict(now=800)):
        assert not notes.called(KEY, said, **{"to": "north", "path": "/told?after=1", "now": 1000, **wrong}), wrong
    assert not notes.called(KEY2, said, to="north", path="/told?after=1", now=1000)
    assert not notes.called("", said, to="north", path="/told?after=1", now=1000)
    for bad in ("", "club", "a.b.c.d", "é.1.2.3", said + ".x", "x" * 300, said.replace("club", "clab")):
        assert not notes.called(KEY, bad, to="north", path="/told?after=1", now=1000), bad
    # a note about a member is no such header, nor the other way round
    note = notes.make(KEY, iss="north", aud="club", sub="s" * 43, state="t" * 20, now=1000)
    assert not notes.called(KEY, note, to="north", path="/told?after=1", now=1000)
    assert notes.read(KEY, said, iss="north", aud="club", now=1000) is None


def test_whom_it_asks_and_who_asks_it(tmp_path):
    root = tmp_path / "club"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(RECEIVER), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"), "NEST_CLUB__VOUCH__KEYS": f"north={KEY}, west={KEY2}"})
    ask = lambda site, path="/told": app.state.nest.lookup("vouch.call", {"site": site, "path": path})  # noqa: E731
    found = ask("north", "/told?after=1")
    assert (found["url"], found["title"]) == ("https://north.example/told?after=1", "North")
    assert notes.called(KEY, found["headers"][notes.HEADER], to="north", path="/told?after=1")
    for off in ("south", "west", "nowhere"):  # no key, off, unknown
        assert ask(off) is None
    assert ask("north", "//evil.example/") is None and ask("north", "told") is None
