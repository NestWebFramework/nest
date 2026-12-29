"""What a member left behind: all they wrote deleted (nest_forum.erase, nest_hub.erase, nest_proposals.erase), what is kept
for a time deleted when it is over, and the copy of an account's data an administrator makes for whoever asks for theirs."""

import asyncio
import json
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from nest_auth import active_user, record, remove_account
from nest_auth.export import copy_of
from nest_auth.models import (
    AuditEntry,
    Failure,
    Handoff,
    HeldName,
    PasswordLink,
    Session,
    User,
    utcnow,
)
from nest_auth.sessions import account, create_keyless, create_user, list_accounts, open_session
from nest_chat import service as chat
from nest_chat.models import ChatMessage, ChatMute, ChatMuteIn, ChatReport
from nest_forum import community, finding, leaving, moderation, notify, reading
from nest_forum import erase as erase_posts
from nest_forum import service as forum
from nest_forum.models import (
    Mute,
    MuteIn,
    Notice,
    PollVote,
    Read,
    Report,
    Thanks,
    Topic,
    TopicFollow,
)
from nest_hub import erase as erase_lines
from nest_hub.models import HubRead
from nest_keys.models import Challenge, Passkey
from nest_messages import pairs
from nest_proposals import erase as erase_proposals
from nest_proposals import service as proposals
from nest_track import service as track
from nest_vouch.models import Used
from sqlalchemy import func, select
from test_joining import KEY, KEY2, RECEIVER, rows
from test_vouch import CLUB, Site, make

PASSWORD = "a-long-passphrase-9"


@pytest.fixture
def club(tmp_path):
    whole = RECEIVER.replace("  - {name: comments,", "  - {name: admin, route: /admin}\n  - {name: comments,") + "  nest.search: {providers: [search-sqlite]}\n"
    return Site(make(tmp_path, "club", whole, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, south={KEY2}, west={KEY}"), CLUB)


@pytest.fixture
def three(club):
    return tuple(create_keyless(club.db, name).id for name in ("Ileana", "Ilinca", "Tudor"))


def asked(club):
    """A request, for the functions a page would call."""
    return SimpleNamespace(app=club.app, state=SimpleNamespace(), query_params={}, headers={}, cookies={}, scope={"type": "http"})


def how_many(club, model, *where):
    with club.db.session() as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


# --- all one wrote -----------------------------------------------------------------------------------


def test_all_one_left_in_the_forum_goes_and_the_counts_are_right(club, three):
    uid, ion, dan = three
    db, b = club.db, forum.ensure_board(club.db, "Chess", support=True)
    t, p = forum.start_topic(db, b, ion, "His", "Opening")
    community.open_poll(db, t.id, "Which?", ["a", "b"])
    options = [o["id"] for o in community.poll(db, t.id, None)["options"]]
    for who in (uid, dan):
        community.vote(db, t.id, who, options[0]), community.thank(db, p.id, who), notify.follow_topic(db, who, t.id, True)
        notify.follow_board(db, who, b.id, True), reading.see(db, who, t.id, utcnow())
    second = forum.reply(db, t.id, ion, "More")
    moderation.report(db, p.id, uid, "judged"), moderation.resolve(db, p.id)
    moderation.report(db, second.id, uid, "to be judged"), moderation.report(db, second.id, dan, "to be judged as well")
    community.save_profile(db, uid, signature="under every post")
    with db.session() as s, s.begin():
        s.add(Notice(user_id=uid, kind="reply", post_id=second.id, actor_id=ion))
    erase_posts(asked(club), uid)
    said = community.poll(db, t.id, uid)
    assert [o["votes"] for o in said["options"]] == [1, 0] and said["mine"] is None
    assert community.supporters(db, [t.id])[0] == {t.id: 1}
    for column in (PollVote.user_id, Thanks.user_id, TopicFollow.user_id, Read.user_id, Notice.user_id, Report.reporter_id):
        assert how_many(club, column.class_, column == uid) == 0, column
        assert column is Notice.user_id or how_many(club, column.class_, column == dan) == 1, column
    assert rows(club, Report.reporter_id, Report.reason, Report.resolved) == [(0, "to be judged", False), (dan, "to be judged as well", False)]
    assert len(moderation.waiting_about(db, ion)) == 2 and community.profiles(db, [uid]).get(uid, SimpleNamespace(signature="")).signature == ""
    # judged at last, the one nobody sent is not kept
    moderation.resolve(db, second.id), leaving.tidy(db)
    assert rows(club, Report.reporter_id) == [(dan,)]


def test_a_topic_others_wrote_in_is_no_longer_found_by_its_title(club, three):
    uid, ion, _dan = three
    db, index = club.db, club.nest.bindings.get("nest.search")
    t, _p = forum.start_topic(db, forum.ensure_board(db, "Chess"), uid, "Openings of the Sicilian", "Mine")
    forum.reply(db, t.id, ion, "His answer")
    base = club.nest.module_state["forum"]["base"]
    assert finding.search(index, db, base, "sicilian")[1] == 2
    erase_posts(asked(club), uid)
    assert finding.search(index, db, base, "sicilian")[1] == 0 and index.count("sicilian", kind=finding.KIND) == 0
    assert finding.search(index, db, base, "answer")[1] == 1


def test_the_support_of_the_proposals_goes_and_a_review_leaves_no_words(club, three):
    uid, ion, dan = three
    state, db = club.nest.module_state["proposals"], club.db
    shelf, board = state["shelves"]["chess"], proposals.board(state["host"], state["shelves"]["chess"])
    t, _p = forum.start_topic(db, board, ion, "His idea", "Opening", part="opening")
    his = proposals.add_idea(db, shelf, "His idea", t.id, author_id=ion)
    for who in (uid, dan):
        track.support(db, "proposals", his.id, who), track.support(db, "other", 7, who)
    words = [forum.reply(db, t.id, who, "Four stars", part="review") for who in (uid, dan)]
    proposals.reviewed(db, his.id, uid, 4, 1, words[0].id), proposals.reviewed(db, his.id, dan, 5, 1, words[1].id)
    erase_proposals(asked(club), uid)
    assert track.supporters(db, "proposals", [his.id])[0] == {his.id: 1} and track.supporters(db, "other", [7])[0] == {7: 2}
    # an account that goes without its words erased first: the review's go all the same
    club.nest.gather("account.forget", dan, strict=True)
    assert forum.post(db, words[1].id) is None and proposals.reviews(db, his.id)[0] == []
    assert track.supporters(db, "other", [7])[0] == {7: 1} and forum.topic(db, t.id).posts == 2


def test_the_rooms_and_the_reports_sent_from_them(club, three):
    uid, ion, _dan = three
    db = club.db
    say = lambda who, room="hub.lounge": chat.say(db, room, f"u{who}", "x", "Hello", user_id=who)["id"]  # noqa: E731
    say(uid), say(uid, "site.lounge")
    his, other = say(ion), say(ion)
    chat.report(db, his, uid, "judged"), chat.judge(db, his, hide=False), chat.report(db, other, uid, "to be judged")
    erase_lines(asked(club), uid)
    assert rows(club, ChatMessage.room, where=ChatMessage.user_id == uid) == [("site.lounge",)]
    assert rows(club, ChatReport.user_id, ChatReport.reason) == [(0, "to be judged")]
    club.nest.gather("account.forget", uid, strict=True)  # (the chat forgets before the hub asks what they said: nothing is left)
    assert rows(club, ChatMessage.user_id, where=ChatMessage.speaker == f"u{uid}") == [(None,)]


def test_the_hubs_lines_go_whoever_forgets_first(club, three):
    uid, _ion, _dan = three
    chat.say(club.db, "hub.lounge", f"u{uid}", "x", "Hello", user_id=uid)
    club.nest.gather("account.forget", uid, strict=True)
    assert rows(club, ChatMessage.user_id, ChatMessage.speaker, ChatMessage.name, ChatMessage.body) == [(None, "", "", "")]  # the youngest: its number is not given again


# --- kept for a time -----------------------------------------------------------------------------------


def daily(club, monkeypatch):
    """What runs once a day, run once."""
    real, slept = asyncio.sleep, []

    async def sleep(seconds, *more):
        if seconds < 1:
            return await real(seconds, *more)
        slept.append(seconds)
        if len(slept) % 2 == 0:
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", sleep)
    ran = [t for t in club.nest._background if t.__name__ == "_daily"]

    async def run():
        for task in ran:
            with pytest.raises(asyncio.CancelledError):
                await task()

    asyncio.run(run())
    monkeypatch.undo()
    return len(ran)


def test_what_is_past_its_time_is_deleted_daily(club, three, monkeypatch):
    uid, _ion, _dan = three
    db, now = club.db, utcnow()
    before, after = now - timedelta(days=3), now + timedelta(days=3)
    keep = open_session(db, active_user(db, uid), days=14)
    with db.session() as s, s.begin():
        s.add_all([
            Session(id="ended", user_id=uid, created_at=before, expires_at=before, last_seen_at=before),
            PasswordLink(id="ended", user_id=uid, secret_hash="x", expires_at=before),
            HeldName(name="Before", user_id=uid, until=before), HeldName(name="Lately", user_id=uid, until=after),
            Handoff(nonce="old", at=before), Handoff(nonce="new", at=now), Failure(key="old", at=before), Failure(key="new", at=now),
            Mute(user_id=1, until=before, reason="long ago"), Mute(user_id=2, until=after), MuteIn(scope="a", user_id=1, until=before), MuteIn(scope="b", user_id=1, until=after),
            ChatMute(user_id=1, until=before, reason="long ago"), ChatMute(user_id=2, until=after), ChatMuteIn(scope="a", user_id=1, until=before), ChatMuteIn(scope="b", user_id=1, until=after),
            Challenge(id="old", challenge=b"x", purpose="enter", expires_at=before), Challenge(id="new", challenge=b"x", purpose="enter", expires_at=after),
            Used(nonce="old", at=before), Used(nonce="new", at=now),
        ])  # fmt: skip
    assert daily(club, monkeypatch) >= 5
    assert how_many(club, Session) == 1 and keep and rows(club, HeldName.name) == [("Lately",)] and how_many(club, PasswordLink) == 0
    for column in (Handoff.nonce, Failure.key, Challenge.id, Used.nonce):
        assert rows(club, column) == [("new",)], column
    for table in (Mute, ChatMute):
        assert rows(club, table.user_id) == [(2,)]
    for table in (MuteIn, ChatMuteIn):
        assert rows(club, table.scope) == [("b",)]


# --- the copy ----------------------------------------------------------------------------------------


def lived(club, uid, ion):
    """One of each thing a copy tells of."""
    db, b = club.db, forum.ensure_board(club.db, "Chess")
    t, p = forum.start_topic(db, b, uid, "Mine", "First words")
    forum.edit(db, p.id, "Later words", by=uid)
    his, opening = forum.start_topic(db, b, ion, "His", "His words")
    community.open_poll(db, his.id, "Which?", ["the first", "the second"])
    community.vote(db, his.id, uid, community.poll(db, his.id, None)["options"][1]["id"]), community.thank(db, opening.id, uid)
    notify.follow_topic(db, uid, his.id, True), moderation.report(db, opening.id, uid, "not nice"), moderation.report(db, p.id, ion, "WHAT ION WROTE OF HER")
    chat.say(db, "hub.lounge", f"u{uid}", "Ileana", "In the room", user_id=uid)
    pairs.write(db, uid, ion, "A letter"), pairs.write(db, ion, uid, "An answer")
    gone = pairs.write(db, uid, ion, "Deleted from her copy")
    pairs.clear(db, pairs.between(db, uid, ion), uid, gone.id), pairs.write(db, ion, uid, "After that")
    track.support(db, "proposals", 3, uid)
    record(db, "a moderator", "forum.mute", f"account:{uid}", account=uid, reason="rule 1", after="24", words="First words")
    with db.session() as s, s.begin():
        s.add_all([Passkey(id="p", user_id=uid, public_key=b"SECRET", name="phone"), HubRead(user_id=uid, room="lounge", last_read=1)])
    open_session(db, active_user(db, uid), days=14, user_agent="A browser")


def test_a_copy_holds_all_of_theirs_and_nothing_of_the_others(club, three):
    uid, ion, _dan = three
    lived(club, uid, ion)
    said = copy_of(club.nest, club.db, uid)
    text = json.dumps(said, default=str)
    for theirs in ("Ileana", "First words", "Later words", "Which?", "the second", "not nice", "In the room", "After that", "rule 1", "A browser", "phone"):
        assert theirs in text, theirs
    for not_theirs in ("WHAT ION WROTE OF HER", "SECRET", "Deleted from her copy", "His words", "Ilinca"):
        assert not_theirs not in text, not_theirs
    assert {"account", "devices", "decisions", "avatars", "chat", "forum", "hub", "keys", "messages", "proposals", "track"} <= set(said)
    assert said["decisions"][0]["your_words"] == ["First words"] and said["messages"]["conversations"][0]["with"] == ion
    assert [m["text"] for m in said["messages"]["conversations"][0]["messages"]] == ["After that"]
    assert copy_of(club.nest, club.db, 10**6) == {}


def test_a_module_that_cannot_answer_leaves_no_copy(club, three):
    club.nest._lookups["account.export"].append(("broken", lambda _uid: 1 / 0))
    with pytest.raises(ZeroDivisionError):
        copy_of(club.nest, club.db, three[0])


def test_the_administrator_alone_makes_it_and_the_log_says_so(club, three):
    uid = three[0]
    page = f"/admin/auth/{uid}"
    create_user(club.db, "root@example.org", PASSWORD, name="Root", roles=("admin",))
    create_user(club.db, "looks@example.org", PASSWORD, name="Looks", roles=("keeper",))
    club.nest.module_state["auth"]["matrix"].set(club.db, "keeper", "auth.accounts", True, None)
    root, other = club.another_browser(), club.another_browser()
    for b, email in ((root, "root@example.org"), (other, "looks@example.org")):
        assert b.post("/account/login", email=email, password=PASSWORD).status_code == 303
    assert "A copy of their data" in root.get(page).text
    assert other.get(page).status_code == 200 and "A copy of their data" not in other.get(page).text
    assert other.post(f"{page}/copy").status_code == 403 and club.another_browser().post(f"{page}/copy").status_code in (303, 401, 403)
    assert root.post("/admin/auth/999999/copy").status_code == 404
    assert how_many(club, AuditEntry, AuditEntry.action == "auth.copy") == 0
    r = root.post(f"{page}/copy")
    assert r.status_code == 200 and r.json()["account"]["name"] == "Ileana" and r.headers["cache-control"] == "no-store"
    assert re.search(rf'attachment; filename="account-{uid}\.json"', r.headers["content-disposition"])
    assert rows(club, AuditEntry.target, AuditEntry.outcome, where=AuditEntry.action == "auth.copy") == [(f"account:{uid}", "asked")]  # (before it was made; no row says it broke off)
    remove_account(club.db, uid)
    assert root.post(f"{page}/copy").status_code == 404
    assert how_many(club, Topic) == 0


def test_accounts_say_the_last_visit_not_only_the_last_sign_in(club):
    db = club.db
    ana, ion = create_user(db, "ana@example.org", "a-long-passphrase-9", name="Ana"), create_user(db, "ion@example.org", "a-long-passphrase-9", name="Ion")
    open_session(db, active_user(db, ana.id), days=14)
    now = utcnow()
    with db.session() as s, s.begin():  # signed in ten days ago, here an hour ago
        s.get(User, ana.id).last_login_at = now - timedelta(days=10)
        s.scalars(select(Session).where(Session.user_id == ana.id)).one().last_seen_at = now - timedelta(hours=1)
    there = {a.name: a for a in list_accounts(db)[0]}
    assert there["Ana"].last_visit_at == now - timedelta(hours=1) and there["Ana"].last_login_at == now - timedelta(days=10)
    assert there["Ion"].last_visit_at is None and account(db, ion.id).last_visit_at is None
    with db.session() as s, s.begin():  # signed out: the last thing known
        s.query(Session).filter(Session.user_id == ana.id).delete()
    assert account(db, ana.id).last_visit_at == now - timedelta(days=10)
