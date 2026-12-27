"""The hub's part of the site's bell: who was answered or named in the rooms, told anew at each showing for who reads."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from nest_auth import join_accounts, remove_account, users_by_ids
from nest_chat import service as chat
from nest_chat.models import ChatMessage, ChatSign, utcnow
from nest_hub import bell
from nest_hub.models import HubLook, HubNotice
from sqlalchemy import event, func, select
from test_hub import _fresh_minute, client, post, say  # noqa: F401
from test_hub_answers import ON, act, answer, site

KEYS = {"at", "kind", "parts", "href", "new", "where", "by", "quiet"}


@pytest.fixture
def app(tmp_path):
    return site(tmp_path)


@pytest.fixture
def people(app):
    ana, ion = client(app, "ana@example.ro", name="Ana"), client(app, "ion@example.ro", name="Ion")
    return SimpleNamespace(ana=ana, ion=ion, mod=client(app, "mod@example.ro", ("moderator",), "Mod"))


def reader(app, c):
    user = users_by_ids(c.db, [c.uid])[c.uid]
    return app.state.nest.lookup("auth.rights", user) or user


def rows(app, c, language="ro", limit=30):
    [found] = app.state.nest.gather("bell.rows", {"user": reader(app, c), "language": language, "limit": limit, "memo": {}})
    return found


def count(app, c):
    [n] = app.state.nest.gather("bell.count", {"user": reader(app, c), "memo": {}})
    return n


def seen(app, c, at=None):
    app.state.nest.gather("bell.seen", {"user": reader(app, c), "at": at or utcnow()})


def said(row):
    return "".join(p["text"] for p in row["parts"])


def told(c):
    """Everything the bell may have been told of so far, from nothing."""
    with c.db.session() as s, s.begin():
        for table in (HubNotice, HubLook):
            s.query(table).delete()


def answers(app, people, body="Merg și eu"):
    first = say(people.ana, "Mergem la târg?")
    m = answer(people.ion, first["id"], body).json()
    told(people.ana)
    assert bell.answered(people.ana.db, m["id"], "hub.lounge", people.ana.uid, people.ion.uid)
    return first, m


def test_one_answered_is_told_with_the_words_as_they_are_now(app, people):
    _first, m = answers(app, people)
    [row] = rows(app, people.ana)
    assert set(row) == KEYS and row["kind"] == "hub.answer" and row["new"] and not row["quiet"] and row["by"] == people.ion.uid
    assert said(row) == "Ion ți-a răspuns: „Merg și eu”" and row["where"] == "Salon"
    assert [p["as"] for p in row["parts"]] == ["who", "", "words", ""]
    assert row["href"] == f"/discutii/lounge?around={m['id']}#m-{m['id']}" and people.ana.get(row["href"]).status_code == 200
    assert said(rows(app, people.ana, "en")[0]) == "Ion answered you: “Merg și eu”"
    assert count(app, people.ana) == 1 and count(app, people.ion) == 0 == len(rows(app, people.ion))
    act(people.ion, m["id"], do="edit", body="Nu mai merg")
    assert said(rows(app, people.ana)[0]) == "Ion ți-a răspuns: „Nu mai merg”"


def test_seen_until_a_moment_and_not_what_came_after(app, people):
    _first, m = answers(app, people)
    asked = utcnow()
    n = say(people.ion, "Ana, vii?")
    assert bell.named(people.ana.db, n["id"], "lounge", [people.ana.uid, people.ion.uid], people.ion.uid) == [people.ana.uid]  # not oneself
    seen(app, people.ana, asked)
    assert [(r["kind"], r["new"]) for r in rows(app, people.ana)] == [("hub.name", True), ("hub.answer", False)] and count(app, people.ana) == 1
    seen(app, people.ana, asked - timedelta(days=1))  # an older page: nothing is new again
    assert count(app, people.ana) == 1
    seen(app, people.ana, utcnow() + timedelta(days=9))  # a moment to come is now
    assert count(app, people.ana) == 0
    later = say(people.ion, "Ana!")
    bell.named(people.ana.db, later["id"], "lounge", [people.ana.uid], people.ion.uid)
    assert count(app, people.ana) == 1 and len(rows(app, people.ana, limit=2)) == 2


def test_one_message_is_one_row(app, people):
    _first, m = answers(app, people)
    db, ana, ion = people.ana.db, people.ana.uid, people.ion.uid
    assert bell.named(db, m["id"], "lounge", [ana], ion) == [] and [r["kind"] for r in rows(app, people.ana)] == ["hub.answer"]
    told(people.ana)
    assert bell.named(db, m["id"], "lounge", [ana], ion) == [ana] and not bell.answered(db, m["id"], "lounge", ana, ion)
    assert [r["kind"] for r in rows(app, people.ana)] == ["hub.answer"]
    assert bell.named(db, m["id"], "help", [ana], ion) == [] == bell.named(db, 999, "lounge", [ana], ion)  # not of that room, or none


def test_what_may_not_be_read_is_no_row_and_is_not_counted(app, people):
    _first, m = answers(app, people)
    db = people.ana.db

    def none():
        return rows(app, people.ana) == [] and count(app, people.ana) == 0

    post(people.ana, f"lounge/m/{m['id']}", do="block")  # whoever they blocked
    assert none()
    n = say(people.ion, "Ana?")
    assert bell.named(db, n["id"], "lounge", [people.ana.uid], people.ion.uid) == []  # nor kept for later
    post(people.ana, "blocked", who=people.ion.uid)
    assert count(app, people.ana) == 1 == len(rows(app, people.ana))
    with db.session() as s, s.begin():
        s.get(ChatMessage, m["id"]).hidden = True
    assert none()
    with db.session() as s, s.begin():
        s.get(ChatMessage, m["id"]).hidden = False
    act(people.ion, m["id"], do="delete")
    assert none()
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(HubNotice)) == 0  # gone with its message


def test_a_room_one_no_longer_reads(tmp_path):
    app = site(tmp_path, ON.replace("{slug: help, title: Ajutor, colour: green}", "{slug: help, title: Ajutor, read: staff}"))
    ana, mod = client(app, "ana@example.ro", name="Ana"), client(app, "mod@example.ro", ("moderator",), "Mod")
    m = say(mod, "Ana, aici", "help")
    assert bell.named(ana.db, m["id"], "help", [ana.uid], mod.uid) == [ana.uid]
    assert rows(app, ana) == [] and count(app, ana) == 0


def test_a_number_given_again_is_another_message(app, people):
    """SQLite gives the number of a last message erased to the next one."""
    _first, m = answers(app, people)
    with people.ana.db.session() as s, s.begin():
        s.get(ChatMessage, m["id"]).created_at = utcnow() + timedelta(seconds=5)
    assert rows(app, people.ana) == [] and count(app, people.ana) == 0


def test_reactions_are_one_soft_line_never_counted(app, people):
    db = people.ana.db
    one, two = say(people.ana, "Am terminat casa"), say(people.ana, "Și gardul", "help")
    act(people.ion, one["id"], do="sign", sign="like", on="1")
    [row] = rows(app, people.ana)
    assert said(row) == "1 reacție la mesajele tale" and row["quiet"] and not row["new"] and row["by"] is None and row["where"] == "Salon"
    assert row["href"].startswith(f"/discutii/lounge?around={one['id']}#") and count(app, people.ana) == 0
    act(people.mod, two["id"], "help", do="sign", sign="like", on="1")
    [row] = rows(app, people.ana)
    assert said(row) == "2 reacții la mesajele tale" and row["where"] == ""  # of more rooms
    chat.block(db, people.ana.uid, f"u{people.mod.uid}", True)
    assert said(rows(app, people.ana)[0]) == "1 reacție la mesajele tale"
    seen(app, people.ana)
    assert rows(app, people.ana) == []  # since the last look
    act(people.ion, one["id"], do="sign", sign="like", on="0")
    act(people.ion, one["id"], do="sign", sign="thanks", on="1")
    assert len(rows(app, people.ana)) == 1


def test_thirty_days(app, people):
    _first, m = answers(app, people)
    db = people.ana.db
    with db.session() as s, s.begin():
        s.scalars(select(HubNotice)).one().at -= timedelta(days=31)
        s.get(ChatMessage, m["id"]).created_at -= timedelta(days=31)
    assert rows(app, people.ana) == [] and count(app, people.ana) == 0
    assert bell.tidy(db) == 1 and bell.tidy(db) == 0
    assert bell.answered(db, m["id"], "lounge", people.ana.uid, people.ion.uid)
    with db.session() as s, s.begin():
        s.delete(s.get(ChatMessage, m["id"]))  # past its room's days
    assert bell.tidy(db) == 1


def test_an_account_ends_is_copied_and_joined(app, people):
    db, nest = people.ana.db, app.state.nest

    def ends(user_id):
        nest.gather("account.forget", user_id, strict=True)
        remove_account(db, user_id)

    _first, m = answers(app, people)
    seen(app, people.ana)
    copy = next(x for x in nest.gather("account.export", people.ana.uid) if "told_of" in x)
    assert [(t["message"], t["why"]) for t in copy["told_of"]] == [(m["id"], "answer")] and copy["bell_seen_until"].endswith("Z")
    assert "Merg și eu" not in str(copy)
    # the one who was told is made one with the one who wrote it: nobody is told of their own words
    n = say(people.mod, "Ana și Ion")
    for who in (people.ana.uid, people.ion.uid):
        bell.named(db, n["id"], "lounge", [who], people.mod.uid)
    join_accounts(nest, db, people.ana.uid, people.ion.uid)
    with db.session() as s:
        assert [(x.user_id, x.message_id) for x in s.scalars(select(HubNotice))] == [(people.ion.uid, n["id"])]
        assert s.scalar(select(HubLook.user_id)) == people.ion.uid
    ends(people.mod.uid)  # what they wrote goes, and with it that somebody was told of it
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(HubNotice)) == 0
    ends(people.ion.uid)
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(HubLook)) == 0


def test_as_many_questions_for_five_hundred_rows_as_for_one(app, people):
    db, uid, ion = people.ana.db, people.ana.uid, people.ion.uid
    answers(app, people)
    asked = []
    engine = db.engine()

    def heard(_c, _u, statement, *_more):
        asked.append(statement)

    event.listen(engine, "before_cursor_execute", heard)
    who = reader(app, people.ana)

    def ask(name):
        asked.clear()
        app.state.nest.gather(name, {"user": who, "language": "ro", "limit": 30, "memo": {}})
        return len(asked)

    few = ask("bell.rows"), ask("bell.count")
    now = utcnow()
    with db.session() as s, s.begin():
        s.add_all(ChatMessage(id=1000 + i, room="hub.lounge", speaker=f"u{ion}", user_id=ion, name="Ion", body=f"nr {i}", created_at=now - timedelta(minutes=1)) for i in range(500))
        s.add_all(HubNotice(user_id=uid, message_id=1000 + i, kind="name", at=now) for i in range(500))
        s.add_all(ChatSign(message_id=1, user_id=5000 + i, speaker=f"u{5000 + i}", name="X", sign="like") for i in range(40))
    assert (ask("bell.rows"), ask("bell.count")) == few and max(few) <= 5, few
    event.remove(engine, "before_cursor_execute", heard)
    assert count(app, people.ana) == 501 and len(rows(app, people.ana)) == 30
