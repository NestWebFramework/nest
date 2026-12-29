"""How much waits for a member on one site, told to the other: only after their yes, a number alone, to that site's
server and to nobody else."""

import re
from types import SimpleNamespace

import pytest
from nest_auth.models import User
from nest_auth.sessions import update_account
from nest_releases import net
from nest_vouch import notes, waits
from sqlalchemy import select
from test_vouch import CLUB, KEY, KEY2, NORTH, SECRET, Site, ask, make

from nest.host import HostError

ISSUER = """
module: {name: north, id: test.app.north, type: application, version: 0.1.0}
application: {title: North, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: auth, route: /account, core: true}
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
  - {name: auth, route: /account, core: true}
  - name: vouch
    route: /enter
    config:
      slug: club
      vouch_from: |
        north | North | https://north.example/vouch/ask
        south | South | https://south.example/vouch/ask
bind:
  nest.db: {providers: [db-sqlite]}
"""


class Pair:
    def __init__(self, tmp_path, monkeypatch, *, told="north", asked="club"):
        self.north = Site(make(tmp_path, "north", ISSUER, NEST_NORTH__VOUCH__KEYS=f"club={KEY}", NEST_NORTH__VOUCH__SUBJECT_SECRET=SECRET,
                               NEST_NORTH__VOUCH__WAITS_FROM=asked), NORTH)
        self.club = Site(make(tmp_path, "club", RECEIVER, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, south={KEY2}",
                              NEST_CLUB__VOUCH__WAITS_TO=told), CLUB)
        self.has, self.down, self.says, self.asked = {}, False, None, []
        self.club.nest._lookups["vouch.waits"] = [("test", lambda uid: self.has.get(uid, 0))]  # the application's own count
        monkeypatch.setattr(net, "get", self._get)

    def _get(self, address, *, most, seconds, private=False, etag="", accept="*/*", also=None):
        self.asked.append(address)
        assert seconds <= 5 and private is False and notes.MEMBER not in (also or {})
        if self.down:
            raise net.Refused("It is too slow.")
        if self.says is not None:
            return SimpleNamespace(body=self.says)
        r = self.club.another_browser().c.get(address, headers=dict(also or {}))
        if r.status_code != 200:
            raise net.Refused("It answered {status}.", status=r.status_code)
        return SimpleNamespace(body=r.content)

    def come(self, email="ana@example.org", name="Ilinca"):
        """A member of north with an account at the club: both browsers, and the account's number there."""
        north, club = self.north.another_browser(), self.club.another_browser()
        self.north.member(email), north.sign_in(email)
        where, _ = ask(club)
        form = dict(re.findall(r'<input type="hidden" name="(to|state)" value="([^"]*)"', north.get(where).text))
        club.get(north.post("/vouch/ask", answer="yes", **form).headers["location"])
        assert club.post("/enter/name", name=name).status_code == 303
        return north, club, self.uid(name)

    def uid(self, name):
        with self.club.db.session() as s:
            return s.scalar(select(User.id).where(User.name == name))

    def later(self):
        self.north.nest.module_state["vouch"]["waiting_there"]._due = 0.0

    def n(self, north):
        self.later()
        r = north.get("/vouch/waiting")
        assert r.status_code == 200 and r.headers["cache-control"].startswith("no-store")
        return r.json()["n"]


@pytest.fixture
def pair(tmp_path, monkeypatch):
    return Pair(tmp_path, monkeypatch)


def test_nothing_is_told_before_the_yes_nor_after_a_no(pair):
    north, club, uid = pair.come()
    pair.has[uid] = 3
    assert pair.n(north) == 0
    assert club.post("/enter/waits", site="north", answer="yes", next="/enter/linked").headers["location"] == "/enter/linked"
    assert pair.n(north) == 3
    club.post("/enter/waits", site="north", answer="no")
    assert pair.n(north) == 0


def test_each_gets_their_own_number(pair):
    ana, ana_club, a = pair.come()
    ion, ion_club, i = pair.come("ion@example.org", "Ion")
    for c in (ana_club, ion_club):
        c.post("/enter/waits", site="north", answer="yes")
    pair.has = {a: 2, i: 500}
    assert (pair.n(ana), pair.n(ion)) == (2, waits.TOP)
    pair.has = {i: -1}
    assert (pair.n(ana), pair.n(ion)) == (0, 0)


def test_it_goes_with_the_link_and_with_the_account(pair):
    north, club, uid = pair.come()
    pair.has[uid] = 1
    club.post("/enter/waits", site="north", answer="yes")
    assert pair.n(north) == 1
    update_account(pair.club.db, uid, roles=[], active=False, by=0)
    assert pair.n(north) == 0


def test_the_list_names_only_those_with_something_waiting(pair):
    _, club, uid = pair.come()
    club.post("/enter/waits", site="north", answer="yes")
    got = lambda: pair.club.another_browser().c.get(  # noqa: E731
        "/enter/waits", headers={notes.HEADER: notes.call(KEY, by="north", to="club", path="/enter/waits")})
    assert got().text == ""
    pair.has[uid] = 4
    r = got()
    assert re.fullmatch(r"[\w-]{43} 4\n", r.text) and r.headers["cache-control"].startswith("no-store") and "Ilinca" not in r.text


@pytest.mark.parametrize("headers", [
    {}, {notes.HEADER: "x"},
    {notes.HEADER: notes.call(KEY2, by="north", to="club", path="/enter/waits")},
    {notes.HEADER: notes.call(KEY, by="north", to="south", path="/enter/waits")},
    {notes.HEADER: notes.call(KEY, by="north", to="club", path="/enter/role")},
    {notes.HEADER: notes.call(KEY2, by="south", to="club", path="/enter/waits")},  # a site that is not told
])  # fmt: skip
def test_nobody_else_is_told(pair, headers):
    assert pair.club.another_browser().c.get("/enter/waits", headers=headers).status_code == 404


def test_the_form_is_for_a_member_and_a_site_that_is_told(pair):
    assert pair.club.another_browser().post("/enter/waits", site="north", answer="yes").status_code in (303, 401)
    _, club, _ = pair.come()
    for wrong in ({"site": "south", "answer": "yes"}, {"site": "north", "answer": "maybe"}, {}):
        assert club.post("/enter/waits", **wrong).status_code == 404
    assert club.c.post("/enter/waits", data={"site": "north", "answer": "yes"}).status_code == 403  # another site's form
    assert club.post("/enter/waits", site="north", answer="yes", next="https://evil.example/").headers["location"] == "/"


def test_it_is_asked_once_in_a_while_and_left_alone_when_silent(pair):
    north, club, uid = pair.come()
    pair.has[uid] = 2
    club.post("/enter/waits", site="north", answer="yes")
    pair.asked.clear()
    pair.later()
    assert [north.get("/vouch/waiting").json()["n"] for _ in range(5)] == [2] * 5 and len(pair.asked) == 1
    pair.down = True
    assert pair.n(north) == 0
    pair.down = False
    assert north.get("/vouch/waiting").json()["n"] == 0 and len(pair.asked) == 2
    assert pair.n(north) == 2


@pytest.mark.parametrize("rubbish", [b"<html>", b"\xff\xfe", b"a" * 43 + b" 1000\n", b"a" * 43 + b" -1\n", b"short\n"])
def test_an_answer_that_is_none_is_nothing(pair, rubbish):
    north, _, _ = pair.come()
    pair.says = rubbish
    assert pair.n(north) == 0


def test_off_nobody_is_asked_and_nothing_is_there(tmp_path, monkeypatch):
    pair = Pair(tmp_path, monkeypatch, told="", asked="")
    monkeypatch.setattr(net, "get", lambda *a, **k: pytest.fail("nobody is asked"))
    north, club, _ = pair.come()
    assert north.get("/vouch/waiting").status_code == 404
    assert club.post("/enter/waits", site="north", answer="yes").status_code == 404
    assert pair.north.another_browser().get("/vouch/waiting").status_code == 404


@pytest.mark.parametrize(("which", "value", "words"), [("told", "east", "waits_to"), ("asked", "east", "waits_from")])
def test_a_site_not_known_stops_the_start(tmp_path, monkeypatch, which, value, words):
    with pytest.raises(HostError, match=words):
        Pair(tmp_path, monkeypatch, **{which: value})


def test_one_signed_in_goes_straight_to_the_page(pair):
    _, club, _ = pair.come()
    assert club.get("/enter/start/north?here=1&next=/account/").headers["location"] == "/account/"
    assert club.get("/enter/start/north?here=1&next=https://evil.example/").headers["location"] == "/"
    assert pair.club.another_browser().get("/enter/start/north?here=1&next=/account/").headers["location"].startswith("https://north.example/")

