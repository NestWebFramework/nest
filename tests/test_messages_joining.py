"""Two accounts made one (account.join), in the messages: conversations of two that become one with everybody's
copy as it was, blocks, choices and reports, and the letters of the other way. With NEST_TEST_POSTGRES_URL set,
on PostgreSQL too (in a database of its own, made there)."""

import json
import os
import random
from datetime import timedelta
from types import SimpleNamespace

import pytest
from nest_auth import JoinRefused, join_accounts, unjoined
from nest_auth.sessions import create_keyless
from nest_db import migrate
from nest_messages import pairs, service
from nest_messages.models import (
    Block,
    Choice,
    Conversation,
    Delivery,
    DispatchReport,
    GroupInvite,
    GroupMember,
    Message,
    Participant,
    Report,
    Shown,
    ShownLine,
    utcnow,
)
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from test_forum_messages import listen
from test_messages_pairs import APP, SECRET, count, make, person, words

from nest import create_app

POSTGRES = os.environ.get("NEST_TEST_POSTGRES_URL", "")


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(not POSTGRES, reason="no Postgres to try"))])
def site(request, tmp_path):
    """make(config) → an application on this database, its accounts four numbers."""
    made = []

    def begin(config="pairs: true"):
        if request.param == "sqlite":
            app = make(tmp_path, config)
        else:
            url = make_url(POSTGRES).set(drivername="postgresql+psycopg")
            server = create_engine(url, isolation_level="AUTOCOMMIT")
            with server.connect() as conn:
                conn.execute(text("DROP DATABASE IF EXISTS nest_messages_try WITH (FORCE)"))
                conn.execute(text("CREATE DATABASE nest_messages_try"))
            root = tmp_path / "sat"
            root.mkdir()
            (root / "module.yml").write_text(APP.replace("PAIRS", config).replace("db-sqlite", "db-postgres"), encoding="utf-8")
            app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"),
                             "NEST_SAT__DB_POSTGRES__URL": url.set(database="nest_messages_try").render_as_string(hide_password=False)})  # fmt: skip
            made.append((app, server))
        nest = app.state.nest
        db = nest.bindings.get("nest.db")
        new, old, ion, eva = (create_keyless(db, n).id for n in ("Vulturul", "Corbul", "Ion", "Eva"))
        return SimpleNamespace(app=app, nest=nest, db=db, new=new, old=old, ion=ion, eva=eva, join=lambda: join_accounts(nest, db, old, new))

    yield begin
    for app, server in made:
        app.state.nest.bindings.get("nest.db").dispose()
        with server.connect() as conn:
            conn.execute(text("DROP DATABASE IF EXISTS nest_messages_try WITH (FORCE)"))
        server.dispose()


def copy(db, user_id, other_id):
    """What one has of a conversation, oldest first."""
    t = pairs.between(db, user_id, other_id)
    return [m.body for m in pairs.messages(db, t)[0]] if t else None


def rows(db, *columns):
    with db.session() as s:
        return sorted((tuple(r) for r in s.execute(select(*columns))), key=str)


def nothing_left_of(db, user_id):
    for model, *names in ((Message, "sender_id", "not_for"), (Participant, "user_id"), (Conversation, "starter_id"), (Block, "user_id", "blocked_id"),
                          (Choice, "user_id"), (Shown, "sender_id", "reporter_id"), (ShownLine, "sender_id"), (Report, "reporter_id"),
                          (DispatchReport, "reporter_id"), (Delivery, "user_id"), (GroupMember, "user_id"), (GroupInvite, "user_id")):  # fmt: skip
        for name in names:
            assert (user_id,) not in rows(db, getattr(model, name)), (model, name)
    assert not any(str(user_id) in (p or "").split(":") for (p,) in rows(db, Conversation.pair) if not str(p).startswith("gone"))


def test_a_conversation_goes_on_with_the_account_that_stays(site):
    a = site()
    pairs.write(a.db, a.old, a.ion, "salut")
    pairs.write(a.db, a.ion, a.old, "noroc")
    a.join()
    assert copy(a.db, a.new, a.ion) == copy(a.db, a.ion, a.new) == ["salut", "noroc"]
    assert pairs.unread(a.db, a.new) == 1 and pairs.unread(a.db, a.ion) == 1
    assert pairs.begun_lately(a.db, a.new) == 1 and pairs.answered(a.db, a.new, a.ion)
    assert rows(a.db, Message.sender_name) == [("",), ("",)]  # a page asks who they are now: no name is kept
    nothing_left_of(a.db, a.old)
    pairs.write(a.db, a.ion, a.new, "tot aici")
    assert count(a.db, Conversation) == 1 and copy(a.db, a.new, a.ion)[-1] == "tot aici"


def test_two_conversations_with_the_same_member_become_one_in_the_order_written(site):
    a = site()
    for who, to, body in ((a.old, a.ion, "1"), (a.new, a.ion, "2"), (a.ion, a.old, "3"), (a.ion, a.new, "4"), (a.old, a.ion, "5"), (a.new, a.eva, "e")):
        pairs.write(a.db, who, to, body)
    with a.db.session() as s, s.begin():  # (the kept account's was begun later)
        s.scalar(select(Conversation).where(Conversation.pair == pairs.key(a.old, a.ion))).created_at = utcnow() - timedelta(days=3)
    a.join()
    assert copy(a.db, a.new, a.ion) == copy(a.db, a.ion, a.new) == ["1", "2", "3", "4", "5"]
    assert count(a.db, Conversation) == 2 and count(a.db, Participant) == 4 and copy(a.db, a.eva, a.new) == ["e"]
    assert pairs.begun_lately(a.db, a.new) == 1  # the first of the two was not begun today
    nothing_left_of(a.db, a.old)


def test_what_one_had_deleted_does_not_come_back_nor_go_what_one_kept(site):
    a = site()
    pairs.write(a.db, a.new, a.ion, "kept, the oldest")
    for body in ("deleted by Ion", "deleted by Ion too"):
        pairs.write(a.db, a.old, a.ion, body)
    pairs.clear(a.db, pairs.between(a.db, a.ion, a.old), a.ion)
    pairs.write(a.db, a.ion, a.new, "deleted by Vulturul")
    pairs.clear(a.db, pairs.between(a.db, a.new, a.ion), a.new)
    pairs.write(a.db, a.ion, a.old, "for both")
    a.join()
    hers, his = copy(a.db, a.new, a.ion), copy(a.db, a.ion, a.new)
    assert hers == ["deleted by Ion", "deleted by Ion too", "for both"]
    assert his == ["kept, the oldest", "deleted by Vulturul", "for both"]
    # nor is it reported, added to a report, counted or listed
    t = pairs.between(a.db, a.ion, a.new)
    ids = dict((b, i) for i, b in rows(a.db, Message.id, Message.body))
    assert pairs.around(a.db, t, ids["deleted by Ion"])[0] is None
    assert [m.body for m in pairs.around(a.db, t, ids["for both"])[1]] == ["kept, the oldest", "deleted by Vulturul"]
    # one's copy deleted now: what was in it alone is gone from the database, the other's stays
    pairs.clear(a.db, pairs.between(a.db, a.new, a.ion), a.new)
    assert copy(a.db, a.new, a.ion) == [] and copy(a.db, a.ion, a.new) == his and count(a.db, Message) == 3
    pairs.write(a.db, a.new, a.ion, "again")
    assert copy(a.db, a.new, a.ion) == ["again"] and copy(a.db, a.ion, a.new) == [*his, "again"]
    pairs.clear(a.db, t, a.ion)
    pairs.clear(a.db, pairs.between(a.db, a.new, a.ion), a.new)
    assert count(a.db, Message) == count(a.db, Conversation) == count(a.db, Participant) == 0


def test_a_number_given_again_hides_nothing(site):
    """The last message, in one copy alone, deleted: the next may bear its number (SQLite), and both have it."""
    a = site()
    pairs.write(a.db, a.new, a.ion, "first")
    pairs.write(a.db, a.old, a.ion, "last")
    pairs.clear(a.db, pairs.between(a.db, a.ion, a.old), a.ion)
    a.join()
    pairs.clear(a.db, pairs.between(a.db, a.new, a.ion), a.new)
    pairs.write(a.db, a.new, a.ion, "next")
    assert copy(a.db, a.new, a.ion) == ["next"] and copy(a.db, a.ion, a.new) == ["first", "next"]
    assert pairs.unread(a.db, a.ion) >= 1


@pytest.mark.parametrize("seed", range(6))
def test_whatever_was_written_read_and_deleted_each_copy_is_as_it_was(site, seed):
    a, dice = site(), random.Random(seed)
    both, ends = {a.new, a.old}, [(a.new, a.ion), (a.old, a.ion), (a.old, a.eva), (a.new, a.old)]
    has, seen = {}, {}
    for n in range(70):
        x, y = dice.choice(ends)
        x, y = dice.choice([(x, y), (y, x)])
        t, do = pairs.between(a.db, x, y), dice.random()
        if t is None or do < 0.6:
            pairs.write(a.db, x, y, str(n))
            has.setdefault((x, y), []).append(n), has.setdefault((y, x), []).append(n)
            seen.setdefault((x, y), set()).add(n)
        elif do < 0.8:
            lines = pairs.messages(a.db, t)[0]
            if lines:
                pairs.read(a.db, t, x, lines[-1].id)
            seen.setdefault((x, y), set()).update(has[x, y])
        else:
            gone = dice.choice([0, len(has[x, y]) // 2])
            lines = pairs.messages(a.db, t)[0]
            if lines:
                pairs.clear(a.db, t, x, lines[gone - 1].id if gone else 0)
            has[x, y] = has[x, y][gone:] if gone else []
    a.join()
    for other in (a.ion, a.eva):
        for x, y, was in ((a.new, other, [(z, other) for z in both]), (other, a.new, [(other, z) for z in both])):
            kept = sorted(n for k in was for n in has.get(k, []))
            assert [int(b) for b in copy(a.db, x, y) or []] == kept
            unseen = [n for k in was for n in has.get(k, []) if n not in seen.get(k, ())]
            t = pairs.between(a.db, x, y)
            if t is None:
                assert not kept
                continue
            new = [int(m.body) for m in pairs.messages(a.db, t)[0] if m.id > t.read_id and m.sender_id != x]
            assert set(unseen) <= set(new) and new[:1] == sorted(unseen)[:1]  # nothing unread is lost, and it begins at the first of them
    assert pairs.between(a.db, a.new, a.old) is None
    nothing_left_of(a.db, a.old)
    with a.db.session() as s:
        ids = select(Conversation.id)
        assert not list(s.scalars(select(Message).where(Message.conversation_id.not_in(ids))))
        for cid in s.scalars(ids):  # nothing is kept that is in nobody's copy
            held = [pairs.has(p.user_id, p.cleared_id) for p in s.scalars(select(Participant).where(Participant.conversation_id == cid))]
            for m in s.scalars(select(Message.id).where(Message.conversation_id == cid)):
                assert any(s.scalar(select(Message.id).where(Message.id == m, h)) for h in held)


def test_what_the_two_wrote_to_each_other_goes(site):
    a = site()
    pairs.write(a.db, a.new, a.old, "mine to me")
    m = pairs.write(a.db, a.old, a.new, "and back")
    pairs.show(a.db, pairs.between(a.db, a.new, a.old), a.new, m.id, set())
    pairs.write(a.db, a.ion, a.old, "from Ion")
    a.join()
    assert rows(a.db, Message.body) == [("from Ion",)] and count(a.db, Conversation) == 1
    assert count(a.db, Shown) == count(a.db, ShownLine) == 0  # a report of oneself is none
    nothing_left_of(a.db, a.old)


def test_with_an_account_that_is_gone_it_goes_on_too(site):
    a = site()
    for who in (a.new, a.old):
        pairs.write(a.db, who, a.eva, "to Eva")
        pairs.write(a.db, a.ion, who, "from Ion")
    pairs.clear(a.db, pairs.between(a.db, a.ion, a.old), a.ion)
    a.nest.gather("account.forget", a.eva)
    a.join()
    listed, _more = pairs.talks(a.db, a.new)
    assert sorted((r.last.body, r.talk.other) for r in listed) == [("from Ion", a.ion), ("to Eva", None), ("to Eva", None)]
    a.nest.gather("account.forget", a.ion)  # and one who goes afterwards leaves the whole of the copy
    assert len(pairs.talks(a.db, a.new)[0]) == 3
    left = next(r.talk for r in pairs.talks(a.db, a.new)[0] if r.last.body == "from Ion")
    assert len(pairs.messages(a.db, left)[0]) == 2 and {n for (n,) in rows(a.db, Message.not_for)} == {None}


def test_the_blocks_by_and_of_either_stay(site):
    a = site()
    dan = create_keyless(a.db, "Dan").id
    for who, whom in ((a.old, a.ion), (a.new, a.ion), (a.old, dan), (a.eva, a.old), (a.old, a.new), (a.new, a.old)):
        service.block(a.db, who, whom)
    a.join()
    assert rows(a.db, Block.user_id, Block.blocked_id) == sorted([(a.new, a.ion), (a.new, dan), (a.eva, a.new)], key=str)


@pytest.mark.parametrize(("old", "new", "default", "left"), [
    ("nobody", "anyone", "circle", "nobody"), ("anyone", "nobody", "circle", "nobody"), ("circle", "anyone", "anyone", "circle"),
    ("anyone", None, "circle", "circle"), ("nobody", None, "anyone", "nobody"), (None, "anyone", "circle", "anyone"), (None, None, "circle", None),
])  # fmt: skip
def test_the_narrower_choice_holds(site, old, new, default, left):
    a = site(f"pairs: true, who_default: {default}")
    for who, chose in ((a.old, old), (a.new, new)):
        if chose:
            pairs.choose(a.db, who, chose)
    a.join()
    assert rows(a.db, Choice.user_id, Choice.who) == ([(a.new, left)] if left else [])


def test_the_reports_go_on(site):
    a = site()
    his = pairs.write(a.db, a.ion, a.old, "rude")
    hers = pairs.write(a.db, a.old, a.ion, "ruder")
    pairs.show(a.db, pairs.between(a.db, a.old, a.ion), a.old, his.id, {hers.id})
    pairs.write(a.db, a.new, a.ion, "another conversation")
    pairs.show(a.db, pairs.between(a.db, a.ion, a.old), a.ion, hers.id, set())
    a.join()
    assert rows(a.db, Shown.sender_id, Shown.reporter_id) == sorted([(a.ion, a.new), (a.new, a.ion)], key=str)
    assert set(rows(a.db, ShownLine.sender_id)) == {(a.ion,), (a.new,)}
    (one,) = [i for i, sender in rows(a.db, Shown.id, Shown.sender_id) if sender == a.new]
    assert pairs.judge(a.db, one, hide=True) == pairs.between(a.db, a.ion, a.new).id  # the message is still found, and hidden
    assert {(b, h) for b, h in rows(a.db, Message.body, Message.hidden)} >= {("rude", False), ("ruder", True)}


def test_a_refusal_or_a_failure_leaves_every_copy(site):
    a = site()
    pairs.write(a.db, a.new, a.ion, "one")
    pairs.write(a.db, a.old, a.ion, "two")
    before = [rows(a.db, *m.__table__.columns) for m in (Conversation, Participant, Message)]

    def broken(_ask):
        raise JoinRefused("later")

    a.nest._lookups["account.join"].append(("test", broken))
    with pytest.raises(JoinRefused):
        a.join()
    assert before == [rows(a.db, *m.__table__.columns) for m in (Conversation, Participant, Message)]
    assert unjoined(a.nest) == []


def test_the_letters_of_the_other_way(site):
    a = site("per_hour: 60")
    db, names = a.db, {a.new: "Vulturul", a.old: "Corbul", a.ion: "Ion", a.eva: "Eva"}
    c1, m1 = service.start(db, a.old, [a.ion], "Hram", "Vii?", names)
    c2, _ = service.start(db, a.ion, [a.new, a.old], "Clacă", "Veniți?", names)
    c3, m3 = service.start(db, a.old, [a.new], "Mie", "singur", names)
    service.start(db, a.new, [a.ion], "Alta", "Rămâne alta", names)
    service.mark_read(db, c2.id, a.new)
    service.report(db, m3.id, a.new), service.report(db, m1.id, a.ion)
    service.block(db, a.eva, a.old, name="Corbul")
    d = service.dispatch(db, "official", a.eva, [a.new, a.old, a.ion], "Veste", "Se adună", reply_to=a.old)
    service.dispatch(db, "official", a.eva, [a.old], "Alta", "Numai unuia")
    service.report_dispatch(db, d.id, a.new), service.report_dispatch(db, d.id, a.old)
    g = service.make_group(db, "", "group", "", "Ceata", a.old, "Corbul")
    service.invite(db, g.id, a.new, "Vulturul"), service.invite(db, service.make_group(db, "", "group", "", "Alta", a.ion, "Ion").id, a.old, "Corbul")
    a.join()
    assert set(service.participants(db, c1.id)) == {a.new, a.ion}
    assert service.names(db, c1.id)[a.new] == "Vulturul" and set(service.participants(db, c2.id)) == {a.new, a.ion}
    assert service.conversation(db, c3.id, a.new) is None and ("singur",) not in rows(db, Message.body)
    assert ("Corbul",) not in rows(db, Message.sender_name) and ("Corbul",) not in rows(db, Block.name)
    listed = service.inbox(db, a.new)
    assert len(listed) == 3 and next(r for r in listed if r.conversation.id == c2.id).unread  # one of the two had not read it
    assert rows(db, Report.message_id, Report.reporter_id) == [(m1.id, a.ion)]
    assert rows(db, DispatchReport.dispatch_id, DispatchReport.reporter_id) == [(d.id, a.new)]
    assert len(service.dispatches(db, a.new)) == 2 and count(db, Delivery) == 3
    view = service.group(db, g.id)
    assert view.group.head_id == a.new and [(m.user_id, m.name) for m in view.members] == [(a.new, "Vulturul")] and not view.invites
    assert [(i.user_id, i.name) for _g, i in service.invites_for(db, a.new)] == [(a.new, "Vulturul")]
    assert service.groups_by_conversation(db, [view.group.conversation_id]) and set(service.participants(db, view.group.conversation_id)) == {a.new}
    nothing_left_of(db, a.old)


def test_the_pages_after_it(tmp_path):
    app = make(tmp_path)
    ana, twin, ion = person(app, "Ana"), person(app, "Geamana"), person(app, "Ion")
    ana.say(ion, "prima"), twin.say(ion, SECRET), ion.say(twin, "a treia"), ana.say(twin, "către mine")
    hears = {c.uid: listen(app, f"messages.user.{c.uid}") for c in (ana, ion)}
    join_accounts(app.state.nest, ana.db, twin.uid, ana.uid)
    page = words(ana.get(f"/mesaje/with/{ion.uid}").text)
    assert page.index("prima") < page.index(SECRET) < page.index("a treia") and "către mine" not in ana.get("/mesaje/").text
    listed = ion.get("/mesaje/").text
    assert listed.count("talk-row") == 1 and "Ana" in listed and "Geamana" not in listed and "deleted account" not in listed
    assert SECRET in ion.get(f"/mesaje/with/{ana.uid}").text and ion.get(f"/mesaje/with/{twin.uid}").status_code == 404
    told = {uid: [json.loads(data) for _event, data in heard()] for uid, heard in hears.items()}
    assert told[ion.uid] == [{"with": ana.uid, "again": True}] and {"with": ion.uid, "again": True} in told[ana.uid]
    assert SECRET not in str(told) and twin.get("/mesaje/", follow_redirects=False).status_code == 303


def test_the_column_comes_and_goes(site):
    a = site()
    pairs.write(a.db, a.new, a.ion, "stays")
    pairs.write(a.db, a.old, a.ion, "stays too")
    mine = next(m for m in migrate.discover(a.nest.plan) if m.name == "messages")
    migrate.downgrade(a.db, mine, "messages_0007")
    with a.db.engine().connect() as conn:
        assert "not_for" not in conn.execute(text("SELECT * FROM messages_message")).keys()  # noqa: SIM118
    migrate.upgrade(a.db, mine)
    assert count(a.db, Message) == 2 and count(a.db, Participant) == 4 and copy(a.db, a.ion, a.new) == ["stays"]
