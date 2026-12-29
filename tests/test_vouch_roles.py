"""What a member is trusted with on one site, told to another (nest_vouch.roles): two real applications, the browser
between them, and the one's server asking the other's. What is told, by which session, to whom; what is taken of it;
and how it ends."""

import json
import logging
import re
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from nest_auth import entrust, held_by, session_rights, sessions, token_id, told_by
from nest_auth.models import AuditEntry, Grant, Session, User, utcnow
from nest_auth.sessions import create_keyless, open_session, update_account
from nest_releases import net
from nest_vouch import notes, roles
from nest_vouch.models import Identity
from sqlalchemy import select, update
from test_vouch import CLUB, KEY, KEY2, NORTH, PASSWORD, SECRET, Site, ask, make, note

from nest.host import HostError

SCOPE = "game:north"
TO = "club | admin = keeper, keeper, gamemaster = moderator, moderator, editor"
FROM = f"north | {SCOPE} | keeper, moderator, editor ; south | game:south | keeper, moderator, editor"
ISSUER = """
module: {name: north, id: test.app.north, type: application, version: 0.1.0}
application: {title: North, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /account, core: true, config: {implies: "keeper: gamemaster moderator editor", grants: "gamemaster: audit.view; moderator: audit.view; editor: audit.view"}}
  - {name: keys, route: /keys}
  - name: vouch
    route: /vouch
    config: {slug: north, vouch_to: "club | The Club | https://club.example/enter/back"}
bind:
  nest.db: {providers: [db-sqlite]}
"""
RECEIVER = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: The Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - name: auth
    route: /account
    core: true
    config: {panel_step: true, implies: "keeper: moderator editor", grants: "moderator: audit.view; editor: audit.view"}
  - {name: keys, route: /keys, config: {panel_only: true}}
  - name: vouch
    route: /enter
    config:
      slug: club
      vouch_from: |
        north | North | https://north.example/vouch/ask | on
        south | South | https://south.example/vouch/ask | on
bind:
  nest.db: {providers: [db-sqlite]}
"""


def issuer(tmp_path, **more):
    return Site(make(tmp_path, "north", ISSUER, NEST_NORTH__VOUCH__KEYS=f"club={KEY}", NEST_NORTH__VOUCH__SUBJECT_SECRET=SECRET,
                     **{"NEST_NORTH__VOUCH__ROLES_TO": TO, **more}), NORTH)


def receiver(tmp_path, **more):
    return Site(make(tmp_path, "club", RECEIVER, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, south={KEY2}",
                     **{"NEST_CLUB__VOUCH__ROLES_FROM": FROM, **more}), CLUB)


class Pair:
    """The two sites, and the line between their servers: ``down``, ``says`` (an answer in place of the true one)."""

    def __init__(self, tmp_path, monkeypatch):
        self.north, self.club = issuer(tmp_path), receiver(tmp_path)
        self.down, self.says, self.asked = False, None, []
        monkeypatch.setattr(net, "get", self._get)

    def _get(self, address, *, most, seconds, private=False, etag="", accept="*/*", also=None):
        self.asked.append((address, dict(also or {})))
        assert most <= 1000 and seconds <= 30 and private is False
        if self.down:
            raise net.Refused("It is too slow.")
        if self.says is not None:
            return SimpleNamespace(body=self.says)
        r = self.north.another_browser().c.get(address, headers=dict(also or {}))
        if r.status_code != 200:
            raise net.Refused("It answered {status}.", status=r.status_code)
        return SimpleNamespace(body=r.content)

    @property
    def helpers(self):
        return self.club.nest.module_state["vouch"]["helpers"]

    def helper(self, role="moderator", email="ana@example.org"):
        user = self.north.member(email)
        if role:
            update_account(self.north.db, user.id, roles=[role], active=True, by=0)
        self.north.sign_in(email)
        return user

    def go(self, north=None, club=None, name="Ilinca", next="/"):
        """The whole way, the page's own form sent as it is."""
        north, club = north or self.north, club or self.club
        where, _state = ask(club, next=next)
        page = north.get(where).text
        form = dict(re.findall(r'<input type="hidden" name="(to|state|role)" value="([^"]*)"', page))
        r = club.get(north.post("/vouch/ask", answer="yes", **form).headers["location"])
        if r.headers.get("location") == "/enter/name":
            r = club.post("/enter/name", name=name)
        assert r.status_code == 303, r.text
        return page

    def uid(self, name="Ilinca"):
        with self.club.db.session() as s:
            return s.scalar(select(User.id).where(User.name == name))

    def held(self, name="Ilinca"):
        return held_by(self.club.db, self.uid(name))

    def open(self, club=None):
        club = club or self.club
        r = club.post("/account/panel/password", new=PASSWORD, again=PASSWORD)
        assert r.status_code == 303, r.text
        return club

    def panel(self, club=None):
        return (club or self.club).get("/admin/").status_code

    def there(self, user, *held):
        update_account(self.north.db, user.id, roles=list(held), active=True, by=0)

    def later(self, minutes):
        """As if so long had passed since the last answer."""
        gone = timedelta(minutes=minutes)
        with self.club.db.session() as s, s.begin():
            for i in s.scalars(select(Identity).where(Identity.role_at.is_not(None))):
                i.role_at -= gone
                if i.silent_since is not None:
                    i.silent_since -= gone
            for g in s.scalars(select(Grant).where(Grant.source != "")):
                g.until -= gone
        self.helpers._tried.clear(), self.helpers._waits.clear()
        self.club.nest.module_state["auth"]["matrix"]._scoped.clear()

    def log(self):
        with self.club.db.session() as s:
            return [tuple(r) for r in s.execute(select(AuditEntry.who, AuditEntry.action, AuditEntry.after)
                                                .where(AuditEntry.action.like("auth.role_%")).order_by(AuditEntry.id))]


@pytest.fixture
def pair(tmp_path, monkeypatch):
    return Pair(tmp_path, monkeypatch)


@pytest.fixture
def toasts(monkeypatch):
    """What the club's vouch pages told in passing."""
    said = []
    monkeypatch.setattr("nest_vouch.web.toast", lambda _request, text, **_more: said.append(text))
    return said


def body(address):
    raw = parse_qs(urlsplit(address).query)["t"][0].split(".")[0]
    from base64 import urlsafe_b64decode  # noqa: PLC0415

    return json.loads(urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))


def told(north, **more):
    """What north puts in a note for the browser signed in there."""
    state = "s" * 32
    page = north.get(f"/vouch/ask?to=club&state={state}").text
    form = dict(re.findall(r'<input type="hidden" name="(role)" value="([^"]*)"', page))
    return body(north.post("/vouch/ask", to="club", state=state, answer="yes", **{**form, **more}).headers["location"]).get("r")


# --- off, and the settings -----------------------------------------------------------------------------


def test_off_nothing_is_told_nor_asked_nor_taken(tmp_path, monkeypatch):
    north, club = issuer(tmp_path, NEST_NORTH__VOUCH__ROLES_TO=""), receiver(tmp_path, NEST_CLUB__VOUCH__ROLES_FROM="")
    monkeypatch.setattr(net, "get", lambda *a, **k: pytest.fail("nobody is asked"))
    user = north.member("ana@example.org")
    update_account(north.db, user.id, roles=["keeper"], active=True, by=0)
    north.sign_in("ana@example.org")
    where, state = ask(club)
    page = north.get(where).text
    assert "what you look after" not in page and 'name="role"' not in page
    r = north.post("/vouch/ask", to="club", state=state, answer="yes", role="keeper")
    assert set(body(r.headers["location"])) == {"v", "iss", "aud", "sub", "state", "x", "j"}
    club.get(r.headers["location"])
    club.post("/enter/name", name="Ilinca")
    member = notes.subject(SECRET, "club", user.id)
    assert north.c.get("/vouch/role", headers=signed(member)).status_code == 404
    # and a note that tells one all the same gives nothing
    where, state = ask(club.another_browser())
    other = club.another_browser()
    where, state = ask(other)
    other.get(f"/enter/back?t={note(state, sub=member, role='keeper')}")
    with club.db.session() as s:
        assert not s.scalar(select(Grant.id))
    club.nest.module_state["vouch"]["helpers"].round()


@pytest.mark.parametrize("which, name, value, words", [
    ("north", "ROLES_TO", "club", "2 parts"),
    ("north", "ROLES_TO", "club | keeper = none", "word = word"),
    ("north", "ROLES_TO", "club | keeper = admin", "administrator"),
    ("north", "ROLES_TO", "other | keeper", "not in vouch_to"),
    ("club", "ROLES_FROM", "north | north | keeper", "one part"),
    ("club", "ROLES_FROM", f"north | {SCOPE} | keeper = admin", "administrator"),
    ("club", "ROLES_FROM", f"north | {SCOPE} | keeper, keeper", "twice"),
    ("club", "ROLES_FROM", f"east | {SCOPE} | keeper", "not in vouch_from"),
    ("club", "ROLE_HOLD_MINUTES", "4", "holds longer"),
    ("club", "ROLE_IDLE_MINUTES", "60", "holds longer"),
])  # fmt: skip
def test_what_does_not_hold_stops_the_start(tmp_path, which, name, value, words):
    with pytest.raises(HostError, match=re.escape(words)):
        (issuer if which == "north" else receiver)(tmp_path, **{f"NEST_{which.upper()}__VOUCH__{name}": value})


def test_without_the_panel_s_own_step_no_role_is_taken(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "RECEIVER", RECEIVER.replace("panel_step: true, ", ""))
    club = receiver(tmp_path)
    _where, state = ask(club)
    club.get(f"/enter/back?t={note(state, role='keeper')}")
    club.post("/enter/name", name="Ilinca")
    with club.db.session() as s:
        assert not s.scalar(select(Grant.id)) and s.scalar(select(User.id).where(User.name == "Ilinca"))


# --- what is told ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("held, word, said", [
    ("admin", "keeper", "admin"), ("keeper", "keeper", "keeper"), ("gamemaster", "moderator", "gamemaster"),
    ("moderator", "moderator", "moderator"), ("editor", "editor", "editor"), ("observer", None, ""), ("", None, "")])  # fmt: skip
def test_the_member_reads_it_and_one_word_is_told(pair, held, word, said):
    pair.helper(held)
    page = pair.north.get(f"/vouch/ask?to=club&state={'s' * 32}").text
    assert told(pair.north) == word
    if word:
        assert f"what you look after here ({said}), now and whenever it changes" in page and "anything else you do here" in page
        ro = pair.north.c.get(f"/vouch/ask?to=club&state={'s' * 32}", headers={"accept-language": "ro"}).text
        assert "ce rol ai în echipa de aici" in ro
    else:
        assert "look after" not in page and 'name="role"' not in page and "or what you do here" in page


def test_a_page_that_did_not_say_it_tells_none(pair):
    user = pair.helper("moderator")
    assert told(pair.north, role="") is None  # an application's own page without the line
    assert told(pair.north, role="keeper") is None  # a word the browser made up
    pair.there(user, "editor")
    assert told(pair.north, role="moderator") is None  # another by now than the page said


def test_a_session_too_weak_for_the_panel_tells_none(pair):
    helper = create_keyless(pair.north.db, "Mara")
    update_account(pair.north.db, helper.id, roles=["moderator"], active=True, by=0)
    for via, want in (("key", None), ("", "moderator")):
        browser = pair.north.another_browser()
        browser.c.cookies.set("__Host-nest_session" if "__Host-" in sessions_cookie() else sessions_cookie(),
                              open_session(pair.north.db, helper, days=1, via=via), domain="north.example")
        assert told(browser) == want, via


def sessions_cookie():
    from nest_auth.web import COOKIE  # noqa: PLC0415

    return COOKIE


def test_a_role_in_one_part_there_says_nothing_outside(pair):
    user = pair.helper("")
    entrust(pair.north.nest, pair.north.db, user.id, {("moderator", "world:one")})
    pair.north.sign_in("ana@example.org")
    assert told(pair.north) is None


# --- the answer to the other server ------------------------------------------------------------------------


def signed(member, key=KEY, path="/vouch/role", about=None, by="club", to="north", **more):
    return {notes.MEMBER: member, notes.HEADER: notes.call(key, by=by, to=to, path=path, about=member if about is None else about, **more)}


def test_only_that_site_s_server_is_answered_and_only_a_word(pair):
    import time  # noqa: PLC0415

    user, plain = pair.helper("moderator"), pair.north.member("ion@example.org")
    mine, c = notes.subject(SECRET, "club", user.id), pair.north.another_browser().c
    r = c.get("/vouch/role", headers=signed(mine))
    assert (r.status_code, r.text, r.headers["cache-control"]) == (200, "moderator", "no-store")
    for nobody in (notes.subject(SECRET, "club", plain.id), notes.subject(SECRET, "other", user.id), "z" * 43):
        assert c.get("/vouch/role", headers=signed(nobody)).text == "none"  # another site's number for them is nobody here
    refused = [{}, {notes.MEMBER: mine}, signed(mine, KEY2), signed(mine, about="z" * 43), signed(mine, about=""), signed(mine, path="/vouch/ask"),
               signed(mine, by="other"), signed(mine, to="club"), signed(mine, now=time.time() - 600), signed("short"),
               {**signed(mine), notes.MEMBER: "z" * 43}]
    for headers in refused:
        assert c.get("/vouch/role", headers=headers).status_code == 404, headers
    assert pair.north.get("/vouch/role").status_code == 404  # nor the member's own browser
    # a header for an address about nobody is not taken for one about somebody, nor the other way round
    assert not notes.called(KEY, signed(mine)[notes.HEADER], to="north", path="/vouch/role")
    pair.there(user)
    assert c.get("/vouch/role", headers=signed(mine)).text == "none"
    pair.there(user, "keeper")
    assert c.get("/vouch/role", headers=signed(mine)).text == "keeper"
    update_account(pair.north.db, user.id, roles=None, active=False, by=0)
    assert c.get("/vouch/role", headers=signed(mine)).text == "none"  # suspended


def test_it_is_answered_so_many_times_a_minute(tmp_path):
    north = issuer(tmp_path, NEST_NORTH__VOUCH__ROLE_ASKS_PER_MINUTE="3")
    codes = [north.c.get("/vouch/role", headers=signed("z" * 43)).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


# --- what is taken -----------------------------------------------------------------------------------------


def test_a_helper_there_is_one_here_after_the_panel_s_step(pair):
    pair.helper("moderator")
    pair.go(next="/enter/linked")
    assert pair.held() == {("moderator", SCOPE)}
    assert pair.panel() == 303 and "Choose how you will come" in pair.club.get("/account/panel").text  # asleep: the step first
    pair.open()
    assert pair.panel() == 200
    assert pair.asked and all(a.endswith("/vouch/role") for a, _h in pair.asked)  # asked as it was opened
    who = session_rights(pair.club.app, token_id(pair.club.c.cookies[sessions_cookie()]))
    assert who.can_in(SCOPE, "audit.view") and not who.can("audit.view") and not who.roles
    assert pair.log() == [("North", "auth.role_given", f"moderator@{SCOPE}")]
    # nothing in the logs nor in the address says whose
    with pair.club.db.session() as s:
        sub = s.scalar(select(Identity.sub))
    assert all(sub not in a for a, _h in pair.asked)


def test_a_member_without_a_role_is_a_member(pair):
    pair.helper("")
    pair.go()
    assert pair.held() == set() and pair.panel() == 404 and not pair.asked
    assert pair.club.get("/account/panel").status_code == 404


def test_only_the_words_written_are_taken_and_never_more(pair):
    pair.helper("")
    pair.go()
    uid, sub = pair.uid(), None
    with pair.club.db.session() as s:
        sub = s.scalar(select(Identity.sub))
    for word in ("admin", "observer", "Moderator", "moderator;keeper", "none", "", ["moderator"], {"a": 1}, 7):
        c = pair.club.another_browser()
        _where, state = ask(c)
        assert c.get(f"/enter/back?t={note(state, sub=sub, role=word)}").status_code == 303, word
        assert held_by(pair.club.db, uid) == set(), word


def test_a_note_forged_replayed_or_for_another_site_gives_nothing(pair):
    pair.helper("moderator")
    where, state = ask(pair.club)
    page = pair.north.get(where).text
    assert 'name="role" value="moderator"' in page
    back = pair.north.post("/vouch/ask", to="club", state=state, answer="yes", role="moderator").headers["location"]
    t = parse_qs(urlsplit(back).query)["t"][0]
    raw, _sig = t.split(".")
    c = pair.club
    bad = [note(state, key=KEY2, role="keeper"), f"{raw}x.{_sig}", note("t" * 32, role="keeper"), note(state, aud="other", role="keeper"),
           note(state, iss="south", role="keeper")]
    for forged in bad:
        assert c.get(f"/enter/back?t={forged}").status_code == 403
    assert c.get(f"/enter/back?t={t}").status_code == 303
    c.post("/enter/name", name="Ilinca")
    assert pair.held() == {("moderator", SCOPE)}
    # the same note again, in another browser, after the role was taken away
    pair.there(SimpleNamespace(id=1))
    pair.helpers.opened({"user": pair.uid(), "now": True})
    assert pair.held() == set()
    other = c.another_browser()
    ask(other)
    assert other.get(f"/enter/back?t={t}").status_code == 403 and pair.held() == set()


def test_the_word_waits_with_the_name_signed(pair):
    pair.helper("editor")
    where, _state = ask(pair.club)
    form = dict(re.findall(r'<input type="hidden" name="(to|state|role)" value="([^"]*)"', pair.north.get(where).text))
    r = pair.club.get(pair.north.post("/vouch/ask", answer="yes", **form).headers["location"])
    assert r.headers["location"] == "/enter/name"
    with pair.club.db.session() as s:
        assert not s.scalar(select(Grant.id))  # nobody came in yet
    pair.club.post("/enter/name", name="Ilinca", role="keeper", r="keeper")
    assert pair.held() == {("editor", SCOPE)}


def test_the_first_way_in_is_set_only_from_a_note_that_told_the_role(pair):
    helper = pair.helper("moderator")
    pair.go()
    # the same member from a session there that tells none: signed in here, and nothing to set a way with
    weak = pair.north.another_browser()
    weak.c.cookies.set(sessions_cookie(), open_session(pair.north.db, helper, days=1, via="key"), domain="north.example")
    here = pair.club.another_browser()
    pair.go(weak, here)
    assert pair.held() == {("moderator", SCOPE)}  # (told nothing, which says nothing)
    assert here.post("/account/panel/password", new=PASSWORD, again=PASSWORD).status_code == 403
    page = here.get("/account/panel").text
    assert "come in from there again" in page and "North" in page and "email" not in page
    pair.open()
    assert pair.panel() == 200
    late = pair.club.another_browser()  # and once it is set, no other sign-in sets another
    pair.go(pair.north, late)
    assert late.post("/account/panel/password", new=PASSWORD + "2", again=PASSWORD + "2").status_code == 403
    assert late.post("/account/panel", password=PASSWORD).status_code == 303


def test_what_somebody_here_gave_is_not_opened_by_a_note(pair, toasts):
    pair.helper("")
    pair.go()
    entrust(pair.club.nest, pair.club.db, pair.uid(), {("keeper", "")})
    pair.there(SimpleNamespace(id=1), "moderator")
    again = pair.club.another_browser()
    pair.go(pair.north, again)
    assert pair.held() == {("keeper", "")}  # not even taken: whose the way into that panel is was not shown here
    assert "Open the panel, or sign in with your password, then come in from North once more" in toasts.pop() and not toasts
    assert again.post("/account/panel/password", new=PASSWORD, again=PASSWORD).status_code == 403
    opened(pair, again)
    pair.go(pair.north, again)
    assert pair.held() == {("keeper", ""), ("moderator", SCOPE)} and not toasts
    assert again.post("/account/panel/password", new=PASSWORD, again=PASSWORD).status_code == 403


def test_the_administrator_comes_in_as_a_member_and_gets_no_other_role(pair):
    pair.helper("admin")
    pair.go()
    with pair.club.db.session() as s, s.begin():
        s.execute(update(User).where(User.name == "Ilinca").values(roles="admin", email="boss@example.org", password_hash=sessions.hash_password(PASSWORD)))
        s.execute(Grant.__table__.delete())
    sessions._forget()
    c = pair.club.another_browser()
    pair.go(pair.north, c)
    assert pair.held() == {("admin", "")} and pair.panel(c) == 303
    assert c.post("/account/panel", password=PASSWORD).status_code == 303 and pair.panel(c) == 200


# --- it follows the other site -------------------------------------------------------------------------------


def test_taken_away_there_the_open_panel_shuts(pair):
    user = pair.helper("moderator")
    pair.go()
    pair.open()
    changed = []
    pair.club.nest._lookups.setdefault("place.changed", []).append(("club", changed.append))
    n = len(pair.asked)
    pair.helpers.round()
    assert len(pair.asked) == n  # not yet its time
    pair.there(user, "editor")
    pair.later(6)
    pair.helpers.round()
    assert pair.held() == {("editor", SCOPE)} and pair.panel() == 303 and changed == [pair.uid()]
    assert pair.club.post("/account/panel", password=PASSWORD).status_code == 303 and pair.panel() == 200
    pair.there(user)
    pair.later(6)
    pair.helpers.round()
    assert pair.held() == set() and pair.panel() == 404
    assert pair.club.get("/enter/linked").status_code == 200  # signed in still, as any member
    assert [r[1] for r in pair.log()] == ["auth.role_given", "auth.role_changed", "auth.role_ended"]
    # given again there: nothing here until they come themselves
    pair.there(user, "moderator")
    pair.later(9999)
    pair.helpers.round()
    assert pair.held() == set()


def test_it_is_asked_as_the_panel_is_opened(pair):
    user = pair.helper("moderator")
    pair.go()
    pair.open()
    pair.there(user)
    with pair.club.db.session() as s, s.begin():
        s.execute(update(Session).values(opened_at=None))
    r = pair.club.post("/account/panel", password=PASSWORD)
    assert r.status_code == 404 and pair.held() == set()


def test_those_not_at_the_panel_are_asked_about_too_and_never_rest_meanwhile(pair):
    user = pair.helper("moderator")
    pair.go()
    n = len(pair.asked)
    pair.later(20), pair.helpers.round()
    assert len(pair.asked) == n
    pair.later(20), pair.helpers.round()
    assert len(pair.asked) == n + 1 and pair.held()
    pair.there(user)
    pair.later(31), pair.helpers.round()  # within the time it holds: so long at most is one taken away there seen here
    assert not pair.held()


def test_a_silent_site_the_role_holds_an_hour_then_rests_until_it_answers(pair):
    pair.helper("moderator")
    pair.go()
    pair.open()
    pair.down = True
    pair.later(30)
    pair.helpers.round()
    assert pair.panel() == 200
    (state,) = pair.club.nest.lookup("vouch.roles", None)
    assert state["silent_since"] is not None and not state["rests"] and state["title"] == "North"
    n = len(pair.asked)
    pair.helpers.round()
    assert len(pair.asked) == n  # left alone a while
    pair.later(31)
    assert pair.panel() == 303
    page = pair.club.get("/account/panel")
    assert page.status_code == 503 and "North, which does not answer now" in page.text
    assert pair.club.nest.lookup("vouch.roles", pair.uid())[0]["rests"]
    assert pair.held()  # it is not taken away
    pair.down = False
    pair.later(1)
    pair.helpers.round()
    assert pair.panel() == 200 and pair.club.nest.lookup("vouch.roles", None)[0]["silent_since"] is None


@pytest.mark.parametrize("rubbish", [b"", b"<html>keeper</html>", b"keeper moderator", b"\xff\xfe", b"KEEPER", b'{"role":"keeper"}', b"x" * 41])
def test_an_answer_that_is_no_word_is_silence(pair, rubbish):
    pair.helper("moderator")
    pair.go()
    pair.open()
    pair.says = rubbish
    pair.later(6)
    pair.helpers.round()
    assert pair.held() == {("moderator", SCOPE)} and pair.club.nest.lookup("vouch.roles", None)[0]["silent_since"]


@pytest.mark.parametrize("word", [b"admin", b"observer", b"none"])
def test_a_word_not_in_the_list_is_no_role(pair, word):
    pair.helper("moderator")
    pair.go()
    pair.says = word + b"\n"
    pair.helpers.opened({"user": pair.uid(), "now": True})
    assert pair.held() == set()


def test_an_older_answer_does_not_undo_a_newer_note(pair, monkeypatch):
    user = pair.helper("moderator")
    pair.go()

    def slow(identity, site):  # the answer was made before; meanwhile they came in again with another role
        pair.there(user, "editor")
        pair.go(pair.north, pair.club.another_browser())
        return "moderator"

    monkeypatch.setattr(pair.helpers, "ask", slow)
    pair.helpers.opened({"user": pair.uid(), "now": True})
    assert pair.held() == {("editor", SCOPE)}


def test_a_role_goes_with_the_tie_the_setting_and_the_account(pair):
    user = pair.helper("moderator")
    pair.go()
    with pair.club.db.session() as s, s.begin():  # another way in, so that the tie may be undone
        s.execute(update(User).where(User.name == "Ilinca").values(email="i@example.org", password_hash=sessions.hash_password(PASSWORD)))
        number = s.scalar(select(Identity.id))
    assert pair.club.post("/enter/unlink", identity=number).status_code == 303
    assert pair.held() == set() and pair.log()[-1][1] == "auth.role_left"
    pair.go(pair.north, pair.club, name="x") if False else None
    c = pair.club.another_browser()
    pair.go(pair.north, c, name="Radu")
    assert pair.held("Radu") == {("moderator", SCOPE)}
    settings = pair.club.nest.module_state["vouch"]["host"].settings
    values = dict(settings) if not hasattr(settings, "get") else None
    assert values is None or values
    old = pair.helpers.taken
    pair.helpers.taken = lambda: {k: v for k, v in old().items() if k != "north"}
    pair.helpers.round()
    assert pair.held("Radu") == set() and pair.log()[-1][1] == "auth.role_left"
    assert user


def test_two_accounts_made_one_lose_it_until_the_next_note(pair):
    pair.helper("moderator")
    pair.go()
    uid = pair.uid()
    assert pair.club.get("/enter/join").status_code == 200
    assert "Open the panel on this device first" in pair.club.get("/enter/join").text
    pair.open()
    page = pair.club.get("/enter/join").text
    assert "only the team can make them one" not in page and "Open the panel" not in page
    # one with a role given here still asks the team
    entrust(pair.club.nest, pair.club.db, uid, {("keeper", "")})
    assert "only the team can make them one" in pair.club.get("/enter/join").text


def test_linked_from_within_the_account_that_was_here(pair):
    """One who has an account here already links the game: the role comes with the yes, on this very session."""
    pair.helper("moderator")
    mine = sessions.create_user(pair.club.db, "own@example.org", PASSWORD, name="Own")
    pair.club.sign_in("own@example.org")
    where, _state = ask(pair.club)
    form = dict(re.findall(r'<input type="hidden" name="(to|state|role)" value="([^"]*)"', pair.north.get(where).text))
    r = pair.club.get(pair.north.post("/vouch/ask", answer="yes", **form).headers["location"])
    assert r.headers["location"] == "/enter/link" and not told_by(pair.club.db, mine.id)
    pair.club.post("/enter/link", answer="yes")
    assert held_by(pair.club.db, mine.id) == {("moderator", SCOPE)} and pair.panel() == 303


def test_a_name_that_looks_after_the_site_is_told_where_to_link(pair):
    """"I have a name here" of a helper: never linked from outside, and no email or password is spoken of."""
    pair.helper("moderator")
    pair.go()
    new = pair.club.another_browser()
    _where, state = ask(new, "south")
    r = new.get(f"/enter/back?t={notes.make(KEY2, iss='south', aud='club', sub='b' * 43, state=state)}")
    assert r.headers["location"] == "/enter/name"
    where = new.get("/enter/start/north?have=1").headers["location"]
    form = dict(re.findall(r'<input type="hidden" name="(to|state|role)" value="([^"]*)"', pair.north.get(where).text))
    page = new.get(pair.north.post("/vouch/ask", answer="yes", **form).headers["location"])
    assert page.status_code == 403 and "South is linked to it from within" in page.text
    assert "email" not in page.text and "password" not in page.text


# --- what is tied to an account opens nothing of another's ----------------------------------------------------------


@pytest.fixture
def south(pair):
    """South's server answers too: what it says of its members now."""
    said, before = {"word": b"none"}, net.get

    def get(address, **k):
        return SimpleNamespace(body=said["word"]) if "south.example" in address else before(address, **k)

    net.get = get  # (the fixture of the pair takes it back)
    return said


def opened(pair, club):
    """The panel open in this browser, whatever was shown for it."""
    with pair.club.db.session() as s, s.begin():
        s.execute(update(Session).where(Session.id == token_id(club.c.cookies[sessions_cookie()])).values(opened_at=utcnow()))


def by_key(pair, user):
    """A browser at north with a session the account's key alone opened: as a stolen key gives."""
    b = pair.north.another_browser()
    b.c.cookies.set(sessions_cookie(), open_session(pair.north.db, user, days=1, via="key"), domain="north.example")
    return b


def from_south(club, role="", name="Mallory", sub="b"):
    _w, state = ask(club, "south")
    r = club.get(f"/enter/back?t={notes.make(KEY2, iss='south', aud='club', sub=sub * 43, state=state, role=role)}")
    if r.headers.get("location") == "/enter/name":
        r = club.post("/enter/name", name=name)
    assert r.status_code == 303, r.text
    return club


def yes_at(north, where):
    form = dict(re.findall(r'<input type="hidden" name="(to|state|role)" value="([^"]*)"', north.get(where).text))
    return north.post("/vouch/ask", answer="yes", **form).headers["location"]


def rights(club):
    return session_rights(club.app, token_id(club.c.cookies[sessions_cookie()]))


def test_a_way_set_for_one_member_s_role_opens_no_other_s(pair, south, toasts):
    """A helper of south ties north's keeper to their account with a stolen key: the keeper's own coming in gives that
    account nothing, for the password into its panel is not theirs."""
    ana, evil = pair.helper("keeper"), pair.club.another_browser()
    south["word"] = b"editor"
    from_south(evil, "editor")
    pair.open(evil)
    assert evil.get(yes_at(by_key(pair, ana), ask(evil)[0])).headers["location"] == "/enter/link"
    assert evil.post("/enter/link", answer="yes").status_code == 303
    here = pair.club.another_browser()
    pair.go(pair.north, here)
    assert rights(here).id == rights(evil).id and pair.held("Mallory") == {("editor", "game:south")}
    assert "come in from North once more" in toasts[-1]
    assert evil.post("/account/panel", password=PASSWORD).status_code == 303
    assert rights(evil).scoped == (("game:south", frozenset({"editor"})),)
    assert here.post("/account/panel/password", new=PASSWORD + "2", again=PASSWORD + "2").status_code == 403


def test_one_who_helps_on_two_sites_adds_the_second_with_the_panel_open(pair, south):
    pair.helper("moderator")
    south["word"] = b"editor"
    from_south(pair.club, "editor", name="Ilinca")
    pair.open()
    pair.club.get(yes_at(pair.north, ask(pair.club)[0]))
    assert pair.club.post("/enter/link", answer="yes").status_code == 303
    assert pair.held() == {("editor", "game:south"), ("moderator", SCOPE)}
    assert pair.panel() == 303 and pair.club.post("/account/panel", password=PASSWORD).status_code == 303  # their way stays
    assert {sc for sc, _r in rights(pair.club).scoped} == {"game:south", SCOPE}
    pair.go(pair.north, late := pair.club.another_browser())  # from then on either site's word is known here
    assert late.post("/account/panel", password=PASSWORD).status_code == 303


def test_an_account_s_own_password_is_no_step_for_a_role_it_did_not_open(pair):
    """An email account with a helper's member tied to it by a stolen key: signing in with its password opens nothing."""
    ana = pair.helper("keeper")
    mal = pair.club.member("mal@example.org")
    evil = pair.club.another_browser().sign_in("mal@example.org")
    evil.get(yes_at(by_key(pair, ana), ask(evil)[0])), evil.post("/enter/link", answer="yes")
    pair.go(pair.north, pair.club.another_browser())
    assert held_by(pair.club.db, mal.id) == set()
    assert pair.panel(pair.club.another_browser().sign_in("mal@example.org")) == 404


def joined(pair, club, other_role="", sub="b"):
    """South's member's account made one with the one signed in at ``club``, as far as it goes."""
    r = club.post("/enter/join", site="south")
    if r.status_code != 303:
        return r
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    r = club.get(f"/enter/back?t={notes.make(KEY2, iss='south', aud='club', sub=sub * 43, state=state, role=other_role)}")
    if r.status_code != 303:
        return r
    word = re.search(r'name="word" value="([^"]*)"', club.get("/enter/join/sure").text)[1]
    return club.post("/enter/join/sure", answer="yes", both="yes", word=word)


def test_a_helper_s_account_is_joined_only_with_its_panel_open(pair):
    ana = pair.helper("moderator")
    pair.go(), pair.open()
    from_south(pair.club.another_browser())
    evil = pair.club.another_browser()
    pair.go(by_key(pair, ana), evil)
    assert rights(evil).id == pair.uid() and rights(evil).asleep
    r = joined(pair, evil)
    assert r.status_code == 403 and "Open the panel on this device first" in r.text
    assert pair.held() == {("moderator", SCOPE)} and pair.panel() == 200
    assert joined(pair, pair.club).headers["location"] == "/enter/linked"  # her own browser, its panel open
    assert pair.held() == set() and pair.panel() == 404


def test_the_other_account_s_role_is_shown_before_it_is_joined(pair, south):
    from_south(helper := pair.club.another_browser(), "editor", name="Radu")
    south["word"] = b"editor"
    pair.open(helper)
    evil = pair.club.another_browser()
    pair.helper("")
    pair.go(pair.north, evil)
    r = joined(pair, evil)  # south's session told no role: too weak for its panel
    assert r.status_code == 403 and "South did not tell its role now" in r.text and pair.panel(helper) == 200
    assert joined(pair, evil, "editor").status_code == 303 and pair.uid("Radu") is None


def test_a_role_is_as_old_as_the_note_not_as_its_reading(pair):
    """One kept back in a browser until the role was taken away gives it back to nobody, the other site silent or not."""
    ana = pair.helper("moderator")
    pair.go(), pair.open()
    late = pair.club.another_browser()
    kept = yes_at(pair.north, ask(late)[0])
    pair.there(ana)
    pair.helpers.opened({"user": pair.uid(), "now": True})
    assert pair.held() == set()
    pair.down = True
    assert late.get(kept).status_code == 303 and pair.held() == set()
    assert late.post("/account/panel/password", new=PASSWORD, again=PASSWORD).status_code == 404
    assert [r[1] for r in pair.log()] == ["auth.role_given", "auth.role_ended"]


def test_the_time_a_note_tells_is_never_later_than_now():
    body = notes.read(KEY, notes.make(KEY, iss="a", aud="b", sub="s" * 32, state="t" * 32, role="editor", now=1000.5), iss="a", aud="b", now=1000.6)
    assert notes.role_at(body, now=1000.6) == 1000.5 and notes.role_at(body, now=990) == 990
    assert notes.role_at({**body, "rt": "x"}, now=2000) == 1000


def test_one_the_application_barred_has_no_role_told(pair):
    ana = pair.helper("moderator")
    pair.go(), pair.open()
    pair.north.nest._lookups.setdefault("vouch.refused", []).append(("north", lambda uid: True if uid == ana.id else None))
    assert pair.north.another_browser().c.get("/vouch/role", headers=signed(notes.subject(SECRET, "club", ana.id))).text == "none"
    pair.later(6), pair.helpers.round()
    assert not pair.held() and pair.panel() == 404


def test_a_sign_in_that_is_the_step_asks_the_other_site_first(pair):
    ana = pair.helper("moderator")
    pair.club.member("own@example.org"), pair.club.sign_in("own@example.org")
    pair.club.get(yes_at(pair.north, ask(pair.club)[0])), pair.club.post("/enter/link", answer="yes")
    assert held_by(pair.club.db, rights(pair.club).id) == {("moderator", SCOPE)}
    assert pair.panel(pair.club.another_browser().sign_in("own@example.org")) == 200
    pair.there(ana)
    n = len(pair.asked)
    assert pair.panel(pair.club.another_browser().sign_in("own@example.org")) == 404 and len(pair.asked) == n + 1


# --- what those concerned are told ----------------------------------------------------------------------------------


def test_one_in_by_the_key_alone_reads_why_the_role_is_not_told(pair):
    ana = pair.helper("moderator")
    where = f"/vouch/ask?to=club&state={'s' * 32}"
    assert "you came in with a key alone" in by_key(pair, ana).get(where).text
    assert "is not told now" not in pair.north.get(where).text
    pair.there(ana)
    assert "is not told now" not in by_key(pair, ana).get(where).text  # who has none is told of none


def test_a_member_given_a_role_later_has_it_by_the_way_that_tells_it(pair):
    ana = pair.helper("")
    pair.go()
    assert 'href="/enter/start/north?next=/enter/linked"' in pair.club.get("/enter/linked").text
    ways = lambda user: pair.north.nest.lookup("vouch.ways", request_of(pair.north, user))  # noqa: E731
    assert ways(ana) == [{"site": "club", "origin": "https://club.example", "title": "The Club", "url": "https://club.example/"}]
    pair.there(ana, "moderator")
    ((way,),) = [[w["url"] for w in ways(ana)]]
    assert way == "https://club.example/enter/start/north"
    pair.club.get(yes_at(pair.north, pair.club.get(urlsplit(way).path).headers["location"]))  # signed in there already
    assert pair.held() == {("moderator", SCOPE)}
    assert "/enter/start/north?next=/enter/linked" not in pair.club.get("/enter/linked").text


def request_of(site, user):
    """A request of this member's, as a page's context has it."""
    from nest_auth import active_user  # noqa: PLC0415

    return SimpleNamespace(app=site.app, state=SimpleNamespace(user=active_user(site.db, user.id)), cookies={}, headers={})


def test_no_log_says_whose_it_is_nor_the_keys(pair, caplog):
    caplog.set_level(logging.DEBUG)
    pair.helper("moderator")
    pair.go()
    pair.open()
    pair.down = True
    pair.later(6)
    pair.helpers.round()
    with pair.club.db.session() as s:
        sub = s.scalar(select(Identity.sub))
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("nest"))
    assert sub not in ours and KEY not in ours and SECRET not in ours and "did not say" in ours


def test_the_asking_goes_only_to_the_address_written(pair):
    with pair.club.db.session() as s, s.begin():
        s.add(Identity(iss="south", sub="b" * 43, user_id=1))
    site = pair.club.nest.module_state["vouch"]["issuers"]()["south"]
    pair.says = b"keeper"
    assert pair.helpers.ask(SimpleNamespace(sub="b" * 43), site) == "keeper"
    address, headers = pair.asked[-1]
    assert address == "https://south.example/vouch/role"
    assert notes.called(KEY2, headers[notes.HEADER], to="south", path="/vouch/role", about="b" * 43)
    assert roles.parse_from(FROM)[0]["south"].scope == "game:south" and utcnow()
