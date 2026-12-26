"""Two accounts of one person made one (nest_auth.joining, the vouch module's /join): what each module moves,
what is refused, and the ways someone else could try to be let in by it."""

import re
import threading
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from nest_auth import (
    AccountError,
    ActRefused,
    AuditEntry,
    CurrentUser,
    JoinRefused,
    accounts_behind,
    active_user,
    check_stop,
    erase_words,
    join_accounts,
    name_taken,
    record,
    remove_account,
    rename_alone,
    sessions_of,
    unjoined,
)
from nest_auth.models import AuditWords, Grant, HeldName, User, utcnow
from nest_auth.permissions import grant
from nest_auth.sessions import create_keyless, open_session, update_account
from nest_chat import service as chat
from nest_chat.models import ChatBlock, ChatMember, ChatMessage, ChatReport
from nest_comments.models import Comment
from nest_contact import service as letters
from nest_contact.models import Message as Letter
from nest_forum import community, finding, moderation, notify, reading, talk
from nest_forum import service as forum
from nest_forum.models import (
    Notice,
    PollVote,
    Post,
    Prefs,
    Profile,
    PushEndpoint,
    Read,
    Report,
    Thanks,
    Topic,
)
from nest_hub.models import HubRead
from nest_issues.models import Issue, Note
from nest_keys.models import Invite, Passkey
from nest_messages import pairs
from nest_messages.models import Dispatch, Group, Shown
from nest_proposals import service as proposals
from nest_proposals.models import Proposal, Review
from nest_track import service as track
from nest_track.models import Step, Support
from nest_vouch import service
from nest_vouch.models import Identity
from sqlalchemy import func, inspect, select
from test_vouch import CLUB, KEY, KEY2, Site, arrive, carry, count, make, note, refused, who

RECEIVER = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: The Club, port: 8000, theme: base, languages: [en, ro]}
modules:
  - name: auth
    route: /account
    core: true
    config: {unique_names: true, reserved_names: "admin, moderator"}
  - {name: keys, route: /keys}
  - {name: hub, route: /rooms}
  - {name: chat}
  - {name: forum, route: /forum}
  - {name: messages, route: /letters, config: {pairs: true}}
  - {name: comments, route: /comments}
  - {name: issues, route: /issues}
  - {name: track}
  - {name: proposals, route: /ideas}
  - {name: avatars}
  - {name: contact, route: /write, config: {member_name: true}}
  - name: vouch
    route: /enter
    config:
      slug: club
      vouch_from: |
        north | North | https://north.example/vouch/ask | on | the first one
        south | South | https://south.example/vouch/ask
        west | West | https://west.example/vouch/ask | off | later
hub:
  spaces:
    - title: The Club
      rooms: [{slug: lounge, title: Lounge}, {slug: garden, title: Garden}]
proposals:
  shelves: [{key: chess, title: Chess, board: chess-ideas}]
bind:
  nest.db: {providers: [db-sqlite]}
"""
N, S = "n" * 43, "s" * 43  # the two accounts, as north and as south number them


@pytest.fixture
def club(tmp_path):
    return Site(make(tmp_path, "club", RECEIVER, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, south={KEY2}, west={KEY}"), CLUB)


def come(club, issuer, sub, name):
    b = club.another_browser()
    assert arrive(b, issuer, sub).status_code == 303
    assert b.post("/enter/name", name=name).status_code == 303 and who(b) == name
    b.id = service.account_of(club.db, issuer, sub)
    return b


@pytest.fixture
def pair(club):
    """Ilinca (from north) and Ileana (from south): one person, two accounts, each in a browser of its own."""
    return come(club, "north", N, "Ilinca"), come(club, "south", S, "Ileana")


def begin(b, issuer="south", next=""):
    r = b.post("/enter/join", site=issuer, next=next)
    assert r.status_code == 303, r.text
    return parse_qs(urlsplit(r.headers["location"]).query)["state"][0]


def back(b, issuer="south", sub=S, next=""):
    key = {"north": KEY, "south": KEY2}[issuer]
    return b.get(f"/enter/back?t={note(begin(b, issuer, next), iss=issuer, sub=sub, key=key)}")


def question(b, **more):
    r = back(b, **more)
    assert r.status_code == 303 and r.headers["location"] == "/enter/join/sure", r.text
    return re.search(r'name="word" value="([^"]+)"', b.get("/enter/join/sure").text)[1]


def yes(b, word, **more):
    return b.post("/enter/join/sure", word=word, **{"answer": "yes", "both": "yes", **more})


def two_still(club):
    assert count(club, User) == 2 and count(club, HeldName) == 0
    assert service.account_of(club.db, "north", N) != service.account_of(club.db, "south", S)


def rows(club, *columns, where=True):
    with club.db.session() as s:
        return sorted(tuple(r) for r in s.execute(select(*columns).where(where)))


# --- the way ------------------------------------------------------------------------------------


def test_two_accounts_are_made_one(club, pair):
    ilinca, ileana = pair
    assert 'href="/enter/join"' in ilinca.get("/enter/linked").text
    page = ilinca.get("/enter/join")
    assert "You are signed in as Ilinca" in page.text and 'value="south"' in page.text and 'value="west"' not in page.text
    assert "form-action 'self' https://north.example https://south.example;" in page.headers["content-security-policy"]
    word = question(ilinca, next="/account/account")
    asked = ilinca.get("/enter/join/sure")
    assert "Make Ileana and Ilinca one account?" in asked.text and "for 180 days" in asked.text and "passkeys" not in asked.text
    assert asked.headers["cache-control"] == "no-store" and asked.headers["referrer-policy"] == "no-referrer"
    assert S not in asked.text
    two_still(club)  # nothing by itself
    unsure = yes(ilinca, word, both="")
    assert unsure.status_code == 400 and "tick the box" in unsure.text
    two_still(club)
    done = yes(ilinca, word)
    assert done.status_code == 303 and done.headers["location"] == "/account/account"
    assert who(ilinca) == "Ilinca" and who(ileana) is None and count(club, User) == 1
    assert {i.iss for i in service.identities(club.db, ilinca.id)} == {"north", "south"}
    again = club.another_browser()
    assert arrive(again, "south", S).headers["location"] == "/" and who(again) == "Ilinca"
    # in the log: numbers alone, found under either account
    with club.db.session() as s:
        row = s.scalar(select(AuditEntry).where(AuditEntry.action == "auth.join"))
        assert (row.target, row.account, row.user_id) == (f"account:{ilinca.id}", ileana.id, None)
        assert "Il" not in f"{row.before}{row.after}{row.reason}{row.who}" and count(club, AuditWords) == 0


def test_the_pages_in_romanian(club, pair):
    ro = {"accept-language": "ro"}
    assert "Mai am un cont aici" in pair[0].c.get("/enter/join", headers=ro).text
    question(pair[0])
    page = pair[0].c.get("/enter/join/sure", headers=ro).text
    assert "Unim Ileana și Ilinca într-un singur cont?" in page and "Da, unește-le" in page


def test_a_no_leaves_both(club, pair):
    word = question(pair[0])
    kept = dict(pair[0].c.cookies)
    assert yes(pair[0], word, answer="no").headers["location"] == "/enter/linked"
    carry(pair[0], kept)
    assert "already used" in refused(yes(pair[0], word))
    two_still(club)


def test_the_yes_pressed_twice_is_done_once(club, pair):
    word = question(pair[0])
    kept = dict(pair[0].c.cookies)
    assert yes(pair[0], word).status_code == 303
    carry(pair[0], kept)
    assert yes(pair[0], word).status_code == 303 and count(club, User) == 1


def test_a_site_with_no_account_here_is_linked_as_ever(club, pair):
    r = back(pair[0], sub="x" * 43)
    assert r.headers["location"] == "/enter/link"
    assert "nothing to make one" in pair[0].get("/enter/link").text
    assert pair[0].post("/enter/link", answer="yes").status_code == 303
    assert len(service.identities(club.db, pair[0].id)) == 2
    two_still(club)


# --- what is refused ------------------------------------------------------------------------------


def test_the_same_account_is_not_joined_with_itself(club, pair):
    assert "the very account you are in" in refused(back(pair[0], "north", N), 409)
    with pytest.raises(JoinRefused, match="cannot"):
        join_accounts(club.nest, club.db, pair[0].id, pair[0].id)
    two_still(club)


CARE = {
    "role": lambda db, uid: update_account(db, uid, roles=["editor"], active=True, by=0),
    "a role that gives nothing": lambda db, uid: update_account(db, uid, roles=["tester"], active=True, by=0),
    "in a part": lambda db, uid: grant(db, uid, "moderator", "club:chess"),
    "a board": lambda db, uid: moderation.add_moderator(db, forum.ensure_board(db, "Chess").id, uid),
}


@pytest.mark.parametrize("which", [0, 1], ids=["kept", "other"])
@pytest.mark.parametrize("care", CARE)
@pytest.mark.parametrize("when", ["before", "after the question"])
def test_an_account_in_the_team_is_not_joined(club, pair, which, care, when):
    if when == "before":
        CARE[care](club.db, pair[which].id)
        r = pair[0].post("/enter/join", site="south")
        if r.status_code == 303:
            state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
            r = pair[0].get(f"/enter/back?t={note(state, iss='south', sub=S, key=KEY2)}")
        if r.status_code == 303:  # (a board's moderator: known to the forum alone)
            r = yes(pair[0], re.search(r'name="word" value="([^"]+)"', pair[0].get("/enter/join/sure").text)[1])
    else:
        word = question(pair[0])
        CARE[care](club.db, pair[which].id)
        r = yes(pair[0], word)
    assert "only the team can make them one" in refused(r)
    two_still(club)


def test_a_suspended_account_is_not_joined(club, pair):
    word = question(pair[0])
    update_account(club.db, pair[1].id, roles=None, active=False, by=0)
    assert "closed or suspended" in refused(yes(pair[0], word))
    assert "closed or suspended" in refused(back(pair[0]))
    two_still(club)


def test_one_barred_by_the_application_is_not_joined(club, pair):
    club.nest._lookups["vouch.refused"] = [("test", lambda uid: uid == pair[1].id or None)]
    assert "closed or suspended" in refused(back(pair[0]))
    two_still(club)


def test_no_join_where_a_module_would_lose_its_part(club, pair):
    word = question(pair[0])
    club.nest._lookups["account.forget"].append(("letters", lambda uid: True))
    assert unjoined(club.nest) == ["letters"]
    assert "/enter/join" not in pair[0].get("/enter/linked").text
    assert pair[0].get("/enter/join").status_code == 404 and yes(pair[0], word).status_code == 404
    with pytest.raises(JoinRefused):
        join_accounts(club.nest, club.db, pair[1].id, pair[0].id)
    two_still(club)


def test_a_visitor_has_none_of_it(club):
    assert club.get("/enter/join").status_code == 303 and club.get("/enter/join/sure").status_code == 303
    assert club.post("/enter/join", site="south").status_code in (303, 401)


# --- someone else's hand ------------------------------------------------------------------------------


def test_no_link_begins_it_and_no_form_of_another_site(club, pair):
    b = pair[0]
    assert b.get("/enter/join?site=south").status_code == 200  # only the page
    b.get("/enter/start/south?join=1")  # an ordinary sign-in, whatever is added
    assert b.c.post("/enter/join", data={"site": "south"}).status_code == 403  # without the form's token
    word = question(b)
    assert b.c.post("/enter/join/sure", data={"word": word, "answer": "yes", "both": "yes"}).status_code == 403
    assert b.get(f"/enter/join/sure?word={word}&answer=yes&both=yes").status_code == 200
    two_still(club)


def test_a_note_got_by_another_browser_opens_nothing_here(club, pair):
    """One sends their own note to someone signed in, to be let into their account, or has them bring theirs."""
    ilinca, ileana = pair
    state = begin(ileana, "north")  # Ileana's browser asked; Ilinca's brings the answer
    assert "begun in another browser" in refused(ilinca.get(f"/enter/back?t={note(state, sub=N)}"))
    begin(ilinca)
    assert "begun in another browser" in refused(ilinca.get(f"/enter/back?t={note(state, sub=N)}"))
    two_still(club)


@pytest.mark.parametrize("begun", [False, True])
def test_a_note_that_went_to_another_browser_is_good_no_more(club, pair, begun):
    """One sends to another a link to their site's question with a state of one's own, then asks for the address it led to."""
    thief, victim = pair
    t = note(begin(thief), iss="south", sub=S, key=KEY2)
    if begun:
        begin(victim, "north")
    assert "begun in another browser" in refused(victim.get(f"/enter/back?t={t}"))
    assert "already used" in refused(thief.get(f"/enter/back?t={t}"))
    two_still(club)


def test_a_note_is_good_once_and_for_a_minute(club, pair):
    state = begin(pair[0])
    kept = dict(pair[0].c.cookies)
    t = note(state, iss="south", sub=S, key=KEY2)
    assert pair[0].get(f"/enter/back?t={t}").status_code == 303
    carry(pair[0], kept)
    assert "already used" in refused(pair[0].get(f"/enter/back?t={t}"))
    old = note(begin(pair[0]), iss="south", sub=S, key=KEY2, now=utcnow().timestamp() - 3600 * 24)
    refused(pair[0].get(f"/enter/back?t={old}"))
    two_still(club)


def test_the_question_is_of_one_browser_and_one_sign_in(club, pair):
    word = question(pair[0])
    kept = {k: v for k, v in pair[0].c.cookies.items() if k == "nest_vouch"}
    elsewhere = club.another_browser()
    arrive(elsewhere, "north", N)  # the same account, another sign-in
    carry(elsewhere, kept)
    assert elsewhere.get("/enter/join/sure").headers["location"] == "/enter/join"
    refused(yes(elsewhere, word), 400)
    carry(pair[1], kept)  # the other account's own browser
    refused(yes(pair[1], word), 400)
    two_still(club)


def test_the_way_begun_in_one_sign_in_is_not_ended_in_another(club, pair):
    state = begin(pair[0])
    carry(pair[1], {k: v for k, v in pair[0].c.cookies.items() if k == "nest_vouch"})
    refused(pair[1].get(f"/enter/back?t={note(state, iss='south', sub='x' * 43, key=KEY2)}"))
    two_still(club)


def test_the_answer_is_to_the_question_shown(club, pair):
    """Two tabs: the page of the first question does not answer the second."""
    third = come(club, "south", "t" * 43, "Tudor")
    first = question(pair[0])
    second = question(pair[0], sub="t" * 43)
    refused(yes(pair[0], first), 400)
    refused(yes(pair[0], ""), 400)
    assert count(club, User) == 3 and who(third) == "Tudor"
    assert yes(pair[0], second).status_code == 303 and who(third) is None and who(pair[1]) == "Ileana"


def test_unlinked_meanwhile_it_is_not_joined(club, pair):
    word = question(pair[0])
    with club.db.session() as s, s.begin():
        s.delete(s.scalar(select(Identity).where(Identity.iss == "south")))
    refused(yes(pair[0], word), 400)
    assert count(club, User) == 2
    # and in the very last moment
    with pytest.raises(JoinRefused) as e:
        join_accounts(club.nest, club.db, pair[1].id, pair[0].id, still=lambda s: service.held_by(s, "south", S, pair[1].id))
    assert e.value.code == "gone" and count(club, User) == 2


# --- all of it or nothing ------------------------------------------------------------------------------


def test_a_module_that_fails_undoes_all_and_it_can_be_tried_again(club, pair, monkeypatch):
    ilinca, ileana = pair
    chat.say(club.db, "hub.lounge", f"u{ileana.id}", "Ileana", "Good evening", user_id=ileana.id)
    word = question(ilinca)
    asked = club.nest._lookups["account.join"]
    after = []

    def broken(ask):
        assert ask["s"].scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.user_id == ilinca.id)) == 1
        raise RuntimeError("the disk is full")

    monkeypatch.setitem(club.nest._lookups, "account.join", [("first", lambda ask: lambda: after.append(1)), *asked, ("test", broken)])
    assert "both accounts are as they were" in refused(yes(ilinca, word), 503)
    two_still(club)
    assert after == [] and rows(club, ChatMessage.user_id, ChatMessage.name) == [(ileana.id, "Ileana")] and who(ileana) == "Ileana"
    monkeypatch.undo()
    assert yes(ilinca, question(ilinca)).status_code == 303 and count(club, User) == 1


def test_what_is_told_after_may_fail(club, pair):
    def told():
        raise RuntimeError("nobody listens")

    club.nest._lookups["account.join"].append(("test", lambda ask: told))
    join_accounts(club.nest, club.db, pair[1].id, pair[0].id)
    assert count(club, User) == 1


def test_two_at_once_each_way_leave_one_account(club, pair):
    a, b = pair[0].id, pair[1].id
    ends, go = [], threading.Barrier(2)

    def join(old, new):
        go.wait()
        try:
            join_accounts(club.nest, club.db, old, new)
            ends.append("done")
        except JoinRefused as e:
            ends.append(e.code)

    both = [threading.Thread(target=join, args=x) for x in ((a, b), (b, a))]
    [t.start() for t in both], [t.join() for t in both]
    assert sorted(ends) == ["closed", "done"] and count(club, User) == 1 and count(club, Identity) == 2


# --- the name left -----------------------------------------------------------------------------------


def test_the_name_left_is_nobody_elses_for_a_while(club, pair):
    ilinca = pair[0]
    join_accounts(club.nest, club.db, pair[1].id, ilinca.id)
    other = club.another_browser()
    arrive(other, "north", "x" * 43)
    for like in ("Ileana", "ILEANA", "ileana ", "Ileаna", "lleana"):  # also by letters that look the same
        assert refused(other.post("/enter/name", name=like), 400)
    assert all(name_taken(club.db, n) for n in ("Ileana", "Ileana.", "Ileană", "I-leana")) and not name_taken(club.db, "Ileana", but=ilinca.id)
    assert ilinca.post("/enter/name", name="Ileana").status_code == 303 and who(ilinca) == "Ileana"  # theirs still
    assert ilinca.post("/enter/name", name="Ilinca").status_code == 303
    with club.db.session() as s, s.begin():
        s.scalar(select(HeldName)).until = utcnow() - timedelta(minutes=1)
    assert other.post("/enter/name", name="Ileana").status_code == 303 and who(other) == "Ileana"
    assert count(club, HeldName) == 0  # and kept no longer than said


def test_the_names_held_go_on_with_the_account_and_end_with_it(club, pair):
    third = come(club, "south", "t" * 43, "Tudor")
    join_accounts(club.nest, club.db, pair[1].id, pair[0].id)
    join_accounts(club.nest, club.db, pair[0].id, third.id)
    assert rows(club, HeldName.name, HeldName.user_id) == [("Ileana", third.id), ("Ilinca", third.id)]
    remove_account(club.db, third.id)
    assert count(club, HeldName) == 0


def test_a_name_taken_in_the_moment_it_is_left(club, pair, monkeypatch):
    """Someone writes the name as the two accounts are being made one: it is seen in one place or the other."""
    from nest_auth import sessions

    thief, plain = create_keyless(club.db, "Radu"), sessions.rename

    def meanwhile(db, user_id, name, **how):
        plain(db, user_id, name, **how)
        if name == "Ileana" and count(club, User) == 3:
            join_accounts(club.nest, club.db, pair[1].id, pair[0].id)

    monkeypatch.setattr(sessions, "rename", meanwhile)
    assert rename_alone(club.db, thief.id, "Ileana") is False
    assert active_user(club.db, thief.id).name == "Radu" and count(club, User) == 2


def test_many_at_once_for_one_name(club, pair):
    """The name left, wanted by several in the same moment as it is left: none of them has it."""
    ids = [create_keyless(club.db, f"Radu {x}").id for x in "abcdef"]
    go, got = threading.Barrier(7), []

    def take(uid):
        go.wait()
        got.append(rename_alone(club.db, uid, "Ileana"))

    def join():
        go.wait()
        join_accounts(club.nest, club.db, pair[1].id, pair[0].id)

    all_ = [threading.Thread(target=take, args=(i,)) for i in ids] + [threading.Thread(target=join)]
    [t.start() for t in all_], [t.join() for t in all_]
    assert got == [False] * 6 and not rows(club, User.id, where=User.name == "Ileana")


def test_the_name_changed_as_the_account_goes(club, pair):
    join_accounts(club.nest, club.db, pair[1].id, pair[0].id)
    with pytest.raises(AccountError):
        rename_alone(club.db, pair[1].id, "Someone")


# --- what each module moves ---------------------------------------------------------------------------


@pytest.fixture
def three(club, pair):
    return pair[0].id, pair[1].id, create_keyless(club.db, "Tudor").id


def joined(club, new, old):
    join_accounts(club.nest, club.db, old, new)


def test_the_rooms(club, three):
    new, old, third = three
    db, say = club.db, lambda who, name, room="hub.lounge", **m: chat.say(club.db, room, f"u{who}", name, "Hello", user_id=who, **m)["id"]
    first, second, theirs = say(new, "Ilinca"), say(old, "Ileana"), say(third, "Tudor")
    chat.say(db, "game.x", "c7", "Captain", "Ahoy", user_id=old)  # an application's own speaker keeps its name
    for user_id in (new, old):
        chat.report(db, theirs, user_id)
    chat.report(db, first, third), chat.report(db, second, third)
    chat.block(db, old, f"u{third}"), chat.block(db, new, f"u{third}"), chat.block(db, old, f"u{new}"), chat.block(db, new, f"u{old}")
    chat.block(db, third, f"u{old}")
    chat.mute(db, old, 48, by=third, reason="noise"), chat.mute(db, new, 2)
    chat.mute(db, old, 2, scope="club:chess"), chat.mute(db, new, 48, scope="club:chess"), chat.mute(db, old, 5, scope="club:go")
    with db.session() as s, s.begin():
        s.add_all([HubRead(user_id=new, room="lounge", last_read=first), HubRead(user_id=old, room="lounge", last_read=second),
                   HubRead(user_id=old, room="garden", last_read=5)])
    club.nest.module_state["hub"]["marks"].note(old, "lounge", theirs)  # not written yet
    heard = []
    club.nest._lookups["chat.blocked"].append(("test", heard.append))
    joined(club, new, old)
    assert rows(club, ChatMessage.speaker, ChatMessage.name, ChatMessage.user_id) == sorted(
        [(f"u{new}", "Ilinca", new), (f"u{new}", "Ilinca", new), (f"u{third}", "Tudor", third), ("c7", "Captain", new)])
    assert rows(club, ChatReport.message_id, ChatReport.user_id) == [(first, third), (second, third), (theirs, new)]
    assert rows(club, ChatBlock.user_id, ChatBlock.speaker) == [(new, f"u{third}"), (third, f"u{new}")]
    assert {"user_id": third, "speaker": f"u{new}", "on": True} in heard  # their open page leaves the words out at once
    left = lambda scope="": (chat.muted_until(db, new, scope=scope) - utcnow()).total_seconds() / 3600  # noqa: E731
    assert 47 < left() < 49 and 47 < left("club:chess") < 49 and 4 < left("club:go") < 6
    assert [m["reason"] for m in chat.mutes(db)] == ["noise"] and not chat.muted_until(db, old)
    assert club.nest.module_state["hub"]["marks"].of(new) == {"lounge": theirs, "garden": 5}
    assert chat.unread(db, {"lounge": 0}, user_id=new) == {"lounge": 0}


def test_the_talks_between_two(club, three):
    new, old, third = three
    names = {new: "Ilinca", old: "Ileana", third: "Tudor"}

    def talk(a, b, body):
        chat.say(club.db, f"site.talk.u{a}.u{b}", f"u{a}", names[a], body, user_id=a, members=tuple((f"u{i}", names[i]) for i in (a, b)))

    talk(new, third, "one"), talk(old, third, "two"), talk(old, new, "to myself")
    joined(club, new, old)
    room = f"site.talk.u{new}.u{third}"
    assert rows(club, ChatMessage.room, ChatMessage.body) == [(room, "one"), (room, "two")]
    assert rows(club, ChatMember.room, ChatMember.speaker) == [(room, f"u{new}"), (room, f"u{third}")]
    mine = chat.talks(club.db, [f"u{new}"])
    assert [(t["name"], t["last"]["body"]) for t in mine] == [("Tudor", "two")] and chat.talks(club.db, [f"u{third}"])[0]["unread"] == 2


def test_the_forum(club, three):
    new, old, third = three
    db, b = club.db, forum.ensure_board(club.db, "Chess", support=True)
    t1, p1 = forum.start_topic(db, b, old, "Hers", "Opening")
    t2, p2 = forum.start_topic(db, b, new, "Mine", "Opening")
    t3, p3 = forum.start_topic(db, b, third, "Theirs", "Opening")
    r1 = forum.reply(db, t3.id, old, "Answer")
    forum.edit(db, r1.id, "Answer, better", by=old)
    community.thank(db, p1.id, new), community.thank(db, p2.id, old), community.thank(db, p1.id, third)
    community.thank(db, p3.id, new), community.thank(db, p3.id, old)
    community.open_poll(db, t3.id, "Which?", ["a", "b"]), community.open_poll(db, t2.id, "Which?", ["a", "b"])
    (a, c), (d, _e) = ([o["id"] for o in community.poll(db, t.id, None)["options"]] for t in (t3, t2))
    community.vote(db, t3.id, new, a), community.vote(db, t3.id, old, c), community.vote(db, t2.id, old, d)
    moderation.report(db, p3.id, new), moderation.report(db, p3.id, old, "rude")
    moderation.mute(db, old, 24, third, "noise"), moderation.mute(db, old, 24, third, "chess", scope="club:chess")
    notify.follow_topic(db, new, t3.id), notify.follow_topic(db, old, t3.id), notify.follow_topic(db, old, t1.id)
    notify.follow_board(db, old, b.id)
    notify.save_prefs(db, old, auto_follow=False, email_daily=True), notify.add_endpoint(db, old, "https://push.example/1")
    community.save_profile(db, new, signature="", avatar="new.webp"), community.save_profile(db, old, signature="Pawn", avatar="old.webp")
    now = utcnow()
    reading.see(db, new, t1.id, now - timedelta(days=2)), reading.see(db, old, t1.id, now), reading.see(db, old, t2.id, now)
    with db.session() as s, s.begin():
        s.add_all([Notice(user_id=old, kind="reply", post_id=p3.id, actor_id=third), Notice(user_id=old, kind="reply", post_id=p2.id, actor_id=new),
                   Notice(user_id=third, kind="reply", post_id=r1.id, actor_id=old)])  # fmt: skip
    joined(club, new, old)
    assert {x for (x,) in rows(club, Post.author_id)} | {x for (x,) in rows(club, Topic.author_id)} == {new, third}
    assert forum.topic(db, t3.id).last_author_id == new
    # one thanks a member, none to one's own; one vote, the kept account's
    assert rows(club, Thanks.post_id, Thanks.user_id) == [(p1.id, third), (p3.id, new)]
    assert rows(club, PollVote.topic_id, PollVote.user_id, PollVote.option_id) == sorted([(t3.id, new, a), (t2.id, new, d)])
    assert rows(club, Report.post_id, Report.reporter_id) == [(p3.id, new)]
    assert moderation.muted_until(db, new) and moderation.muted_until(db, new, "club:chess")
    assert notify.follows_topic(db, new, t1.id) and notify.follows_topic(db, new, t3.id) and notify.follows_board(db, new, b.id)
    assert rows(club, Notice.user_id, Notice.post_id, Notice.actor_id) == sorted([(new, p3.id, third), (third, r1.id, new)])
    assert rows(club, Read.topic_id, Read.user_id, Read.seen_at) == [(t1.id, new, now), (t2.id, new, now)]
    assert rows(club, Prefs.user_id, Prefs.email_daily, Prefs.push) == [(new, True, False)] and count(club, PushEndpoint) == 0
    assert rows(club, Profile.user_id, Profile.signature, Profile.avatar) == [(new, "Pawn", "new.webp")]


def test_an_older_mute_does_not_shorten_a_longer_one(club, three):
    new, old, third = three
    moderation.mute(club.db, new, 100, third, "long"), moderation.mute(club.db, old, 1, third, "short")
    joined(club, new, old)
    assert [(m.user_id, m.reason) for m in moderation.mutes(club.db)] == [(new, "long")]


def test_comments_reports_and_keys(club, three):
    new, old, _third = three
    with club.db.session() as s, s.begin():
        s.add_all([Comment(subject="x:1", user_id=old, author_name="Ileana", author_email="a@example.org", body="Hi"),
                   Issue(user_id=old, user_name="Ileana", body="Broken"),
                   Passkey(id="p", user_id=old, public_key=b"k"),
                   Invite(id="i", role="tester", expires_at=utcnow(), used_by=old)])  # fmt: skip
        s.flush()
        its = s.scalar(select(Issue.id))
        s.add_all([Note(issue_id=its, name="Ileana", body="Still"), Note(issue_id=its, staff=True, name="Tudor", body="Seen")])
    joined(club, new, old)
    assert rows(club, Comment.user_id, Comment.author_name, Comment.author_email) == [(new, "Ilinca", "")]
    assert rows(club, Issue.user_id, Issue.user_name) == [(new, "Ilinca")] and rows(club, Note.name) == [("Ilinca",), ("Tudor",)]
    assert count(club, Passkey) == 0 and rows(club, Invite.used_by) == [(new,)]


@pytest.mark.parametrize("turned", [False, True], ids=["in order", "the other way round"])
def test_the_ideas_their_support_and_reviews(club, three, turned, monkeypatch):
    """One support and one review a person, the kept account's; none for an idea of their own; whichever module answers first."""
    new, old, third = three
    db, state = club.db, club.nest.module_state["proposals"]
    if turned:
        club.nest._lookups["account.join"].reverse()
    shelf = state["shelves"]["chess"]
    board = proposals.board(state["host"], shelf)

    def idea(who, title):
        return proposals.add_idea(db, shelf, title, talk.open_one(club.nest, board, title, "We could try it.", author_id=who).id, author_id=who)

    def review(p, who, stars, words):
        proposals.reviewed(db, p.id, who, stars, 0, (post := forum.reply(db, p.topic_id, who, words, part="review")).id)
        return post

    hers, mine, theirs, twin, other = idea(old, "Hers"), idea(new, "Mine"), idea(third, "Theirs"), idea(third, "The same"), idea(third, "Another")
    track.join(db, "proposals", twin.id, theirs.id)
    for p, uid in ((theirs, new), (theirs, old), (theirs, third), (other, old), (hers, new), (hers, third), (mine, old)):
        track.support(db, "proposals", p.id, uid)
    with db.session() as s, s.begin():  # each account had supported one of two that were joined since; and a thing of another module's
        s.add_all([Support(kind="proposals", item=twin.id, user_id=old), Support(kind="x", item=theirs.id, user_id=old)])
    track.move(db, "proposals", other.id, "seen", by=old)
    kept, gone = review(theirs, new, 4, "The first word"), review(theirs, old, 1, "The second word")
    alone, own = review(other, old, 5, "The only word"), review(mine, old, 5, "Of my own")
    community.thank(db, gone.id, third), moderation.report(db, gone.id, third), forum.edit(db, gone.id, "The second word, better", by=old)
    forgotten = []
    monkeypatch.setattr(finding, "forget_posts", lambda _index, ids: forgotten.extend(ids))
    joined(club, new, old)
    assert rows(club, Proposal.title, Proposal.author_id) == sorted(
        [("Hers", new), ("Mine", new), ("Theirs", third), ("The same", third), ("Another", third)])
    assert track.supporters(db, "proposals", [hers.id, mine.id, theirs.id, other.id], new) == ({hers.id: 1, theirs.id: 2, other.id: 1}, {theirs.id, other.id})
    assert rows(club, Support.item, where=(Support.user_id == new) & (Support.kind == "x")) == [(theirs.id,)] and sorted(forgotten) == [gone.id, own.id]
    assert rows(club, Review.proposal_id, Review.user_id, Review.stars, Review.post_id) == sorted([(theirs.id, new, 4, kept.id), (other.id, new, 5, alone.id)])
    assert set(talk.posts(db, [kept.id, gone.id, alone.id, own.id])) == {kept.id, alone.id}
    assert forum.topic(db, theirs.topic_id).posts == 2 and forum.topic(db, theirs.topic_id).last_author_id == new
    assert old not in {x for (x,) in rows(club, Step.by_id, where=Step.by_id.is_not(None))}
    assert proposals.export(db, new)["proposals"] and proposals.today_of(db, new) == 2


def test_the_letters_signed_with_the_account(club, three):
    new, old, _third = three
    for uid, name, body in ((new, "Ilinca", "one"), (old, "Ileana", "two"), (None, "Ileana", "three")):
        letters.add(club.db, name=name, email="", topic="", about="", body=f"a letter, the {body}", address="", allowed_topics=[], max_length=500,
                    max_links=3, per_hour=9, user_id=uid)  # fmt: skip
    join_accounts(club.nest, club.db, old, new)
    got = rows(club, Letter.user_id, Letter.name, where=Letter.user_id.is_not(None))
    assert got == [(new, "Ilinca")] * 2
    assert rows(club, Letter.name, where=Letter.user_id.is_(None)) == [("Ileana",)]  # signed with no account: as it was typed
    assert len(letters.written_by(club.db, new)) == 2


def test_a_row_of_stops_goes_on_with_the_account(club, three, monkeypatch):
    """stop_most_days: who was kept from writing under the number that is gone is not kept a week more under the one that stays."""
    new, old, _third = three
    nest = club.nest
    monkeypatch.setitem(nest.module_state["auth"], "stop_most_days", 7)
    mod = CurrentUser(999, "", "Mod", frozenset({"moderator"}))
    record(club.db, None, "chat.mute", f"account:{old}", account=old, after="168")
    check_stop(nest, club.db, mod, new, 168)
    join_accounts(club.nest, club.db, old, new)
    with club.db.session() as s:
        assert accounts_behind(s, new) == {new, old}
        first = s.scalar(select(AuditEntry.at).where(AuditEntry.action == "chat.mute"))
    monkeypatch.setattr("nest_auth.judging.utcnow", lambda: first + timedelta(days=3))
    with pytest.raises(ActRefused):
        check_stop(nest, club.db, mod, new, 168)
    check_stop(nest, club.db, mod, new, 24)


def test_the_sessions_end_and_the_logs_words_go_on(club, three):
    new, old, _third = three
    open_session(club.db, active_user(club.db, old), days=14)
    record(club.db, "a moderator", "forum.post_hide", "forum.post:1", account=old, words="what was hidden")
    joined(club, new, old)
    assert sessions_of(club.db, old) == [] and sessions_of(club.db, new) and count(club, Grant) == 0
    assert rows(club, AuditWords.account, AuditWords.before) == [(new, "what was hidden")]
    assert erase_words(club.db, new) == 1  # so they are erased with the account that is left


def test_no_row_of_the_account_is_left_anywhere(club, three):
    """Every column that holds an account's number, in every table of these modules: none names the one gone,
    whatever a module adds later. (The audit log alone keeps numbers, for good.)"""
    new, old, third = three
    db, b = club.db, forum.ensure_board(club.db, "Chess")
    t, p = forum.start_topic(db, b, old, "Hers", "Opening")
    community.open_poll(db, t.id, "Which?", ["a", "b"])
    values = {"post_id": p.id, "topic_id": t.id, "board_id": b.id, "option_id": community.poll(db, t.id, None)["options"][0]["id"],
              "message_id": chat.say(db, "hub.lounge", f"u{old}", "Ileana", "Hi", user_id=old)["id"]}
    written = pairs.write(db, old, third, "Hi")
    with db.session() as s, s.begin():
        sent = Dispatch(kind="official", sender_id=third, body="Hi", subject="", recipients=1)
        group, kept = Group(name="Players", head_id=third), Shown(message_id=99, sent_at=utcnow(), sender_id=third, reporter_id=0)
        s.add_all([sent, group, kept])
        s.flush()
        values |= {"dispatch_id": sent.id, "group_id": group.id, "shown_id": kept.id, "conversation_id": written.conversation_id}
    board = proposals.board(club.nest.module_state["proposals"]["host"], club.nest.module_state["proposals"]["shelves"]["chess"])
    about, _p = forum.start_topic(db, board, third, "Theirs", "Opening", part="opening")
    values |= {"proposal_id": proposals.add_idea(db, club.nest.module_state["proposals"]["shelves"]["chess"], "Theirs", about.id, author_id=third).id}
    assert written.id == values["message_id"]  # (one number for both tables, the chat's and the messages')
    owners = re.compile(r"(user|author|reporter|editor|actor|by_user|by|blocked|sender|head|starter)_id|account|used_by|last_author_id|reply_to|not_for")
    looked = {}
    engine = db.engine()
    from sqlalchemy import MetaData

    meta = MetaData()
    meta.reflect(engine)
    apart = {"auth_audit", "auth_user", "auth_grant", "auth_password_link", "forum_moderator"}
    with engine.begin() as conn:
        for table in meta.tables.values():
            mine = [c for c in table.columns if owners.fullmatch(c.name)]
            if not mine or table.name in apart:
                continue
            row = {}
            for c in table.columns:
                if c in mine:
                    row[c.name] = old
                elif c.name in values:
                    row[c.name] = values[c.name]
                elif not (c.primary_key and len(table.primary_key.columns) == 1) and not c.nullable:
                    kind = c.type.python_type
                    row[c.name] = utcnow() + timedelta(days=1) if kind.__name__ == "datetime" else kind(1) if kind in (int, bool) else b"x" if kind is bytes else "x"
                elif c.primary_key and c.type.python_type is str:
                    row[c.name] = "x"
            conn.execute(table.insert().prefix_with("OR IGNORE").values(**row))
            looked[table.name] = [c.name for c in mine]
    assert {"forum_post", "chat_message", "hub_read", "vouch_identity", "keys_passkey", "comments_comment", "issues_issue",
            "messages_message", "messages_participant", "messages_shown_line", "messages_dispatch", "messages_group_member",
            "track_support", "track_step", "proposals_proposal", "proposals_review", "avatars_motif"} <= set(looked)  # fmt: skip
    joined(club, new, old)
    left = []
    with engine.connect() as conn:
        for name, columns in looked.items():
            for c in columns:
                if conn.execute(select(func.count()).select_from(meta.tables[name]).where(meta.tables[name].c[c] == old)).scalar():
                    left.append(f"{name}.{c}")
    # who muted, a moderator's number: theirs were never a member's (an account with a role is not joined)
    assert set(left) <= {"chat_mute.by_user_id", "chat_mute_in.by_user_id", "forum_mute.by_id", "forum_mute_in.by_id"}, left
    assert inspect(engine).has_table("auth_held_name")
