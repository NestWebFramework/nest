"""The audit log: only added to (the database refuses the rest, looked at every start), a row before each
act, a reason and never an email, members' words erasable, its page and its file."""

import csv
import io
import json
import re
import sqlite3
import textwrap
import time
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from nest_auth import audit, audit_guard
from nest_auth.audit import Act, ActRefused, act, changed, copy_in, erase_words, record
from nest_auth.audit_page import by_field, cell
from nest_auth.models import AuditEntry, AuditWords, User, utcnow
from nest_auth.permissions import entries
from nest_auth.sessions import AccountError, create_keyless, remove_account, rename
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_roles_safe import AS_SHOWN, make, send, sign_in  # noqa: F401 - the site, a fixture

from nest import create_app

LOG = "/admin/auth/audit"


def rows(c):
    with c.db.session() as s:
        return list(s.scalars(select(AuditEntry).order_by(AuditEntry.id)))


def told(c):
    return [(r.action, r.target, r.outcome, r.after) for r in rows(c)]


class Asked:
    """As much of a request as an act looks at."""

    def __init__(self, nest, **form):
        self.app = type("App", (), {"state": type("S", (), {"nest": nest})})
        self._form = form


# --- the database refuses ------------------------------------------------------------------------------


REFUSED = ("UPDATE auth_audit SET reason = 'x'", "DELETE FROM auth_audit WHERE id = 1", "DELETE FROM auth_audit",
           "INSERT OR REPLACE INTO auth_audit (id, at, action) VALUES (1, '2026-01-01 00:00:00', 'y')",
           "INSERT INTO auth_audit (id, at, action) VALUES (1, '2026-01-01 00:00:00', 'y') ON CONFLICT (id) DO UPDATE SET reason = 'x'")


def test_the_database_refuses_to_change_or_delete_a_row(make):  # noqa: F811
    c = make()
    number = record(c.db, None, "x", "a:1", reason="because")
    for sql in REFUSED:
        with pytest.raises(DBAPIError, match="only added to"), c.db.engine().begin() as conn:
            conn.execute(text(sql))
    assert [(r.id, r.reason) for r in rows(c)] == [(number, "because")]


def test_triggers_that_are_gone_or_changed_are_put_back_and_told(make):  # noqa: F811
    c = make()
    assert audit_guard.ensure(c.db) == "ok" and not rows(c)
    for sql in ("DROP TRIGGER auth_audit_only_added_delete",
                "DROP TRIGGER auth_audit_only_added_update; CREATE TRIGGER auth_audit_only_added_update BEFORE UPDATE ON auth_audit BEGIN SELECT 1; END"):
        with sqlite3.connect(c.nest.workspace / "data/app.db") as raw:
            raw.executescript(sql)
        assert audit_guard.state(c.db) == "open"
        sign_in(c, "root")
        assert "does not guard the log" in c.get(LOG).text and "cannot be deleted" not in c.get(LOG).text
        assert audit_guard.ensure(c.db) == "ok"
    assert [r.action for r in rows(c)] == ["auth.audit_guard"] * 2 and "cannot be deleted" in c.get(LOG).text


def test_the_start_looks_for_them_and_never_fails_for_it(make, monkeypatch, tmp_path, caplog):  # noqa: F811
    from fastapi.testclient import TestClient  # noqa: PLC0415

    c = make()
    c.__exit__(None, None, None)
    with sqlite3.connect(tmp_path / "ws/data/app.db") as raw:  # as a migration that copies the table leaves it
        raw.executescript("CREATE TABLE t AS SELECT * FROM auth_audit; DROP TABLE auth_audit; ALTER TABLE t RENAME TO auth_audit")
        assert raw.execute("SELECT count(*) FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'auth_audit'").fetchone()[0] == 0
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "ws")}
    with TestClient(create_app(tmp_path / "site", environ=env)) as again:
        db = again.app.state.nest.bindings.get("nest.db")
        assert audit_guard.state(db) == "ok" and "not guarded" in caplog.text
        with sqlite3.connect(tmp_path / "ws/data/app.db") as raw:
            raw.execute("DROP TRIGGER auth_audit_only_added_delete")
        monkeypatch.setattr(audit_guard, "put", lambda conn: (_ for _ in ()).throw(RuntimeError("no right to")))
        assert audit_guard.ensure(db) == "open" and "NOT guarded" in caplog.text
    c.__enter__()  # (the fixture closes it)


# --- no row, no act ----------------------------------------------------------------------------------------


def test_the_row_is_written_before_the_act_and_a_second_says_what_came_of_it(make):  # noqa: F811
    c = make()
    asked = Asked(c.nest)
    with act(asked, "me", "shop.price", "item:1", before=1, after=2) as a:
        (first,) = rows(c)
        assert (first.id, first.outcome, first.before, first.after) == (a.id, "asked", "1", "2")
    assert len(rows(c)) == 1  # nothing more to say
    with act(asked, "me", "shop.make", "item") as a:
        a.done("3", target="item:7", account=5)
    with act(asked, "me", "shop.price", "item:1") as a:
        a.refused("sold out")
    with pytest.raises(HTTPException), act(asked, "me", "shop.price", "item:1"):
        raise HTTPException(409, "somebody was first")
    with pytest.raises(AccountError), act(asked, "me", "shop.price", "item:1"):
        raise AccountError("no such account")
    with pytest.raises(KeyError), act(asked, "me", "shop.price", "item:1"):
        raise KeyError("a secret detail")
    ends = [r for r in rows(c) if r.of_id]
    assert [(r.outcome, r.after) for r in ends] == [
        ("done", "3"), ("refused", "sold out"), ("refused", "somebody was first"), ("refused", "no such account"), ("failed", "KeyError")]
    assert (ends[0].target, ends[0].account) == ("item:7", 5)


def test_an_act_that_cannot_be_written_is_not_done(make, monkeypatch):  # noqa: F811
    c = make()
    sign_in(c, "root")
    monkeypatch.setattr(audit, "_keep", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    r = send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.many": "13"})
    assert r.status_code == 503 and c.nest.settings.get("shop.many") == 12
    assert send(c, f"/admin/auth/{c.ids['mod']}", active="1", role="editor").status_code == 503
    with c.db.session() as s:
        assert s.get(User, c.ids["mod"]).roles == "moderator"


@pytest.mark.anyio
async def test_an_async_act_and_one_ended_elsewhere(make):  # noqa: F811
    c = make()
    async with act(Asked(c.nest), "me", "x.do", "a:1") as a:
        assert a.id
        a.refused("no")
    late = Act(c.db, audit._row("me", "x.late", "a:2", outcome="asked")).open()
    late.close()
    assert told(c) == [("x.do", "a:1", "asked", ""), ("x.do", "a:1", "refused", "no"), ("x.late", "a:2", "asked", "")]


@pytest.fixture
def anyio_backend():
    return "asyncio"


# --- the reason -----------------------------------------------------------------------------------------------


def test_a_reason_is_asked_as_the_site_says_or_the_act_itself(make):  # noqa: F811
    c = make()
    with act(Asked(c.nest), "me", "x", "a:1"):
        pass
    for form in ({}, {"why": "  "}, {"why": "a" * 501}, {"why": "ask ana@example.ro"}):
        with pytest.raises(ActRefused) as e:
            act(Asked(c.nest, **form), "me", "x", "a:1", ask_why=True)
        assert e.value.status_code == 400 and e.value.needs_why
    with act(Asked(c.nest, why=" it was  wrong "), "me", "x", "a:1", ask_why=True):
        pass
    with act(Asked(c.nest), "me", "x", "a:1", ask_why=True, judged="insult"):
        pass
    with pytest.raises(ActRefused):
        act(Asked(c.nest), "me", "x", "a:1", judged="whatever")
    assert [(r.reason, r.judged) for r in rows(c)] == [("", ""), ("it was wrong", ""), ("", "insult")]
    # none of the list: then one's own words are asked, on a site that asks no reasons too
    with pytest.raises(ActRefused) as e:
        act(Asked(c.nest), "me", "x", "a:1", judged="other")
    assert e.value.needs_why
    with act(Asked(c.nest, why="another thing"), "me", "x", "a:1", judged="other"):
        pass
    assert (rows(c)[-1].reason, rows(c)[-1].judged) == ("another thing", "")


def test_a_module_s_own_refusal_is_told_and_what_changed_by_its_field(make):  # noqa: F811
    class ShopError(ValueError):
        def __init__(self, message):
            self.message = message
            super().__init__(message)

    c = make()
    with pytest.raises(ShopError), act(Asked(c.nest), "me", "x", "a:1"):
        raise ShopError("Sold out.")
    with pytest.raises(ValueError), act(Asked(c.nest), "me", "x", "a:1"):
        raise ValueError("a fault, not a refusal")
    assert [(r.outcome, r.after) for r in rows(c) if r.of_id] == [("refused", "Sold out."), ("failed", "ValueError")]
    before, after = changed({"price": 3, "name": "Bread", "note": None}, {"price": 4, "name": "Bread", "note": "two\nlines"})
    assert (before, after) == ("price: 3\nnote: ", "price: 4\nnote: two lines")
    said = by_field({"price": "Price", "note": "Note"}, {"4": "four"})(type("S", (), {"_": staticmethod(str)}), before, after)
    assert said == ("Price: 3 · Note: —", "Price: four · Note: two lines")


def test_words_nothing_would_erase_are_not_kept(make):  # noqa: F811
    c = make()
    uid = create_keyless(c.db, "Ion").id
    remove_account(c.db, uid)
    for account in (None, uid):
        record(c.db, None, "x", "post:4", account=account, words=("what they wrote", ""))
        assert rows(c)[-1].words_print
    with c.db.session() as s:
        assert s.scalar(select(AuditWords)) is None


def test_a_site_that_asks_reasons_asks_for_one_on_a_page_of_its_own(make):  # noqa: F811
    c = make("audit_reasons: true")
    sign_in(c, "root")
    c.headers["accept"] = "text/html"
    uid = c.ids["mod"]
    page = send(c, f"/admin/auth/{uid}/grant", role="editor", scope="game:one")
    assert page.status_code == 400 and 'name="why"' in page.text and 'name="scope" value="game:one"' in page.text
    assert not rows(c)
    wrong = send(c, f"/admin/auth/{uid}/grant", role="editor", scope="game:one", why="ask ana@example.ro")
    assert "No email in the reason" in wrong.text and not rows(c)
    assert send(c, f"/admin/auth/{uid}/grant", role="editor", scope="game:one", why="helps there").status_code == 303
    assert [(r.action, r.reason, r.scope, r.after, r.account) for r in rows(c)] == [("auth.grant", "helps there", "game:one", "editor", uid)]
    # a script says its token in a header: nothing read the form before the handler, the reason is found all the same
    token = re.search(r'name="csrf_token" value="([^"]+)"', c.get("/admin/auth/matrix?change=1").text)[1]
    kept = len(rows(c))
    r = c.post(f"/admin/auth/{uid}/sign-out", data={"why": "a lost phone"}, headers={"x-csrf-token": token})
    assert r.status_code == 303 and [(x.action, x.reason) for x in rows(c)[kept:]] == [("auth.sign_out", "a lost phone")]
    # Settings says it on its own page, where a secret typed goes on no other
    r = send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.many": "13", "shop.code": "hush-hush"})
    assert r.status_code == 400 and "Say why." in r.text and "hush-hush" not in r.text and c.nest.settings.get("shop.many") == 12
    assert send(c, "/admin/settings/shop", **{**AS_SHOWN, "shop.many": "13", "why": "more of them"}).status_code == 303
    assert (rows(c)[-1].action, rows(c)[-1].reason, rows(c)[-1].after) == ("panel.settings", "more of them", "13")
    assert 'name="why"' in c.get("/admin/settings/shop").text


def test_the_keys_and_the_panel_s_own_pages_are_in_it(make):  # noqa: F811
    c = make()
    sign_in(c, "root")
    keyless = create_keyless(c.db, "Ion").id
    assert send(c, f"/admin/keys/{keyless}/new-key").status_code == 200
    send(c, "/admin/languages", action="add", code="hu")
    send(c, "/admin/languages", action="remove", code="hu")
    send(c, f"/admin/auth/{c.ids['ana']}/sign-out")
    send(c, f"/admin/auth/{c.ids['ana']}", role="editor", active="1")
    send(c, f"/admin/auth/{c.ids['ana']}", role="editor")
    send(c, "/admin/modules/forum/disable")
    send(c, "/admin/modules/auth/disable")  # the application cannot run without it
    kept = told(c)
    assert [(a, t) for a, t, _o, _x in kept[:7]] == [
        ("keys.new_key", f"account:{keyless}"), ("panel.language_add", "language:hu"), ("panel.language_remove", "language:hu"),
        ("auth.sign_out", f"account:{c.ids['ana']}"), ("auth.accounts", f"account:{c.ids['ana']}"),
        ("auth.suspend", f"account:{c.ids['ana']}"), ("panel.disable", "module:forum")]
    assert kept[-1][:3] == ("panel.disable", "module:auth", "refused")
    page = c.get(LOG).text
    for words in ("A new key made", "Language added", "Signed out everywhere", "Role changed", "Account suspended", "Module disabled", "refused"):
        assert words in page, words
    assert "<code>" not in page  # nothing told by its code


# --- no names, no emails; the words erased --------------------------------------------------------------------


def test_no_email_is_ever_written(make):  # noqa: F811
    c = make()
    for given in ("ana@example.ro", "to: <ana@example.ro>;", '{"to":"ana@example.ro"}', '"ana"@example.ro', "x" * 7990 + " ana@example.ro"):
        assert "example" not in audit.without_email(given), given
    record(c.db, "from ana@example.ro", "x", "mail:ana@example.ro", reason="ana@example.ro", before="ana@example.ro",
           after="ana@example.ro\0", scope="ana@example.ro", words=("ana@example.ro", ""))
    record(c.db, sessions_user(c, "root"), "x")
    with c.db.session() as s:
        kept = json.dumps([[str(v) for v in r] for t in ("auth_audit", "auth_audit_words") for r in s.execute(text(f"SELECT * FROM {t}"))])
    assert "@" not in kept and "root" not in kept
    assert audit.without_email("https://example.ro/@ana and 2 @ 3") == "https://example.ro/@ana and 2 @ 3"


def test_a_long_text_is_cleaned_quickly():
    began = time.perf_counter()
    assert audit.without_email("@ " + "a" * 80_000).startswith("@ aaa")
    assert time.perf_counter() - began < 5  # (it grew with the square of the length: most of a minute)


def test_a_cell_is_never_a_formula():
    for given in ("=1+1", "+1", "-1", "@x", " =1", '"=1', "a;=1+1", "a; =1+1", "a;b;@x", "=1\n+2", "＝1"):
        for part in cell(given).split(";"):  # a spreadsheet may part the columns at semicolons
            assert not re.match(r"[\s\"]*[=+\-@＝]", part), given
    assert cell("Ana; a-b = c\r\nd") == "Ana; a-b = c d" and cell(None) == "" and cell(7) == "7"


def sessions_user(c, name):
    from nest_auth.sessions import active_user  # noqa: PLC0415

    return active_user(c.db, c.ids[name])


def test_a_member_s_words_go_with_the_account_and_the_act_stays(make):  # noqa: F811
    c = make()
    uid = create_keyless(c.db, "Ion Moldoveanu").id
    number = record(c.db, sessions_user(c, "root"), "x.remove", "post:4", account=uid, judged="insult", words=("what Ion wrote", ""))
    with c.db.session() as s:
        w, r = s.get(AuditWords, number), s.get(AuditEntry, number)
        assert (w.before, w.account) == ("what Ion wrote", uid) and r.before == ""
        assert r.words_print == audit.fingerprint(w.salt, w.before, w.after)
    sign_in(c, "root")
    page = c.get(LOG).text
    assert "what Ion wrote" in page and "Ion Moldoveanu" in page and "Insult" in page
    remove_account(c.db, uid)
    page = c.get(LOG).text
    assert "Ion" not in page and f"#{uid}" in page and "the words were erased" in page and len(rows(c)) == 1
    with c.db.session() as s:
        assert s.scalar(select(AuditWords)) is None


def test_the_name_of_one_who_acted_stays_till_it_is_erased(make):  # noqa: F811
    c = make()
    left = create_keyless(c.db, "Vera Pop").id
    from nest_auth.sessions import active_user  # noqa: PLC0415

    record(c.db, active_user(c.db, left), "x.hide", "post:1")
    rename(c.db, left, "Vera Popescu")
    sign_in(c, "root")
    assert "Vera Popescu" in c.get(LOG).text  # as it is called now
    remove_account(c.db, left)
    assert "Vera Popescu" in c.get(LOG).text and rows(c)[-1].action == "auth.removed"
    assert "x.hide" in c.get(LOG, params={"q": "vera pop"}).text
    assert erase_words(c.db, left) == 1
    assert "Vera" not in c.get(LOG).text and len(rows(c)) == 2


def test_an_account_deleted_by_its_owner_or_by_the_purge_takes_its_words(make):  # noqa: F811
    from nest_keys import service  # noqa: PLC0415

    c = make()
    here, unused = create_keyless(c.db, "Ion").id, create_keyless(c.db, "Ilie").id
    for uid in (here, unused):
        record(c.db, "nest shop", "x.remove", "post:4", account=uid, words=("what they wrote", ""))
    c.cookies.clear()
    send(c, "/intrare/cheie", cod=service.new_key(c.db, here))
    assert send(c, "/intrare/cont/sterge", cuvant="DELETE").status_code == 303
    with c.db.session() as s:
        assert [w.account for w in s.scalars(select(AuditWords))] == [unused]
    heard = []
    assert service.cleanup(c.db, heard.append, now=utcnow() + timedelta(days=30)) == (1, 0) and heard == [unused]
    with c.db.session() as s:
        assert not list(s.scalars(select(AuditWords)))
        assert not set(s.scalars(select(User.id).where(User.id.in_((here, unused)))))
    assert [r.account for r in rows(c)] == [here, unused] and audit_guard.state(c.db) == "ok"


# --- another log's rows, once -----------------------------------------------------------------------------------


def test_rows_are_copied_in_once_and_whole(make):  # noqa: F811
    c = make()
    old = datetime(2026, 1, 2, 3, 4)
    given = [{"user": "old log", "action": "x.gift", "target": "item:1", "account": 3, "at": old, "words": ("a name", "")},
             {"user": None, "action": "x.gift", "target": "item:2", "at": old + timedelta(days=1), "reason": "ana@example.ro"}]
    with pytest.raises(KeyError):
        copy_in(c.db, "world:one", [given[0], {"target": "no action"}])
    assert not rows(c)
    assert copy_in(c.db, "world:one", given) == 2 and copy_in(c.db, "world:one", given) == 0
    assert copy_in(c.db, "world:two", given[:1]) == 1
    assert [(r.source, r.at, r.reason) for r in rows(c)][:2] == [("world:one", old, ""), ("world:one", old + timedelta(days=1), "(email)")]


# --- the page and the file -----------------------------------------------------------------------------------------


def shown(c, **asked):
    page = c.get(LOG, params=asked)
    assert page.status_code == 200
    return [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r'<tr id="act-\d+">(.*?)</tr>', page.text, re.S)]


def test_the_page_finds_by_who_what_whom_and_when(make):  # noqa: F811
    c = make()
    root, mod, ana = (sessions_user(c, x) for x in ("root", "mod", "ana"))
    record(c.db, root, "auth.suspend", f"account:{ana.id}", level="danger", before="active", after="suspended")
    record(c.db, mod, "x.hide", "post:1", account=ana.id, scope="world:a")
    record(c.db, "a command", "x.other", "thing:50%", scope="world:b")
    copy_in(c.db, "old", [{"user": root, "action": "x.old", "target": "thing:9", "at": datetime(2025, 6, 1, 23, 30)}])
    sign_in(c, "root")
    assert len(shown(c)) == 4 and "x.old" in shown(c)[-1]  # by its own time, not by when it was written
    assert len(shown(c, who=str(root.id))) == 2 and len(shown(c, who="=a command")) == 1
    assert len(shown(c, action="x.hide")) == 1 and len(shown(c, grave="1")) == 1 and len(shown(c, scope="world:b")) == 1
    assert len(shown(c, q="ANA")) == 2 and len(shown(c, target=f"account:{ana.id}")) == 2 and len(shown(c, q="50%")) == 1
    assert len(shown(c, q="%")) == 1 and shown(c, q="nobody") == []
    assert len(shown(c, since="2025-06-01", until="2025-06-01")) == 1 and len(shown(c, until="2025-05-31")) == 0
    for odd in ({"since": "x"}, {"who": "'; --"}, {"older": "x_y"}, {"who": "9" * 30}, {"until": "9999-12-31"}, {"since": "0001-01-01"}, {"q": "a\0b"}):
        assert c.get(LOG, params=odd).status_code == 200, odd
    page = c.get(LOG).text
    assert f'<option value="{mod.id}">mod</option>' in page and '<option value="=a command">a command</option>' in page
    assert "example.ro" not in page.partition("<main")[2]


def test_a_thing_made_is_found_by_its_number(make):  # noqa: F811
    c = make()
    with act(Asked(c.nest), "me", "auth.staff", "account") as a:
        a.done(target=f"account:{c.ids['ana']}", account=c.ids["ana"])
    sign_in(c, "root")
    (line,) = shown(c, q="ana")
    assert "ana" in line and len(shown(c)) == 1


def test_older_pages_leave_none_out(make, monkeypatch):  # noqa: F811
    from nest_auth import audit_page  # noqa: PLC0415

    c = make()
    same = utcnow()
    copy_in(c.db, "old", [{"user": None, "action": "x", "target": f"n:{i}", "at": same - timedelta(seconds=i // 3)} for i in range(120)])
    sign_in(c, "root")
    url, seen = LOG, []
    while url:
        page = c.get(url).text
        seen += re.findall(r"n:(\d+)", page)
        nxt = re.search(r'<a href="([^"]*older=[^"]*)"', page)
        url = nxt.group(1).replace("&amp;", "&") if nxt else ""
        record(c.db, None, "y", "z:1")  # one more meanwhile
    assert sorted(map(int, seen)) == list(range(120)) and audit_page.PER_PAGE == 50


def test_the_file_is_safe_to_open_and_is_itself_in_the_log(make):  # noqa: F811
    c = make("audit_export_most: 3")
    ana = c.ids["ana"]
    rename(c.db, ana, "=HYPERLINK(1)")
    for i, bad in enumerate(("=1+1", "+1", "-1", "@x", " =1", "\t=1", "＝1")):
        record(c.db, None, "x", f"n:{i}", after=bad)
    record(c.db, None, "x.remove", "post:1", account=ana, words=("what was written", ""))
    sign_in(c, "root")
    assert c.get("/admin/auth/audit.csv").status_code == 405
    c.cookies.clear()
    assert c.post("/admin/auth/audit.csv").status_code in (401, 403)  # no token, nobody
    sign_in(c, "mod")
    assert send(c, "/admin/auth/audit.csv").status_code == 403
    sign_in(c, "root")
    got = send(c, "/admin/auth/audit.csv")
    assert got.status_code == 200 and got.headers["content-type"].startswith("text/csv") and got.headers["cache-control"] == "no-store"
    lines = list(csv.reader(io.StringIO(got.content.decode("utf-8-sig"))))
    # the export's own row is the newest: written before the file was made
    assert len(lines) == 4 and "Log downloaded" in lines[1] and "'=HYPERLINK(1)" in lines[2][5] and "what was written" not in got.text
    assert not [v for line in lines for v in line if v.strip()[:1] in ("=", "+", "-", "@", "＝")]
    (asked, done) = [r for r in rows(c) if r.action == "auth.audit_export"]
    assert (asked.user_id, done.of_id, done.after) == (c.ids["root"], asked.id, "3")
    send(c, "/admin/auth/audit.csv", q="HYPERLINK")
    assert rows(c)[-2].before == f"q: account:{ana}"  # the account it meant, not the name


def test_nobody_reads_it_without_the_right_and_nothing_deletes(make):  # noqa: F811
    c = make('grants: "keeper: audit.view"')
    record(c.db, None, "x", "a:1")
    c.cookies.clear()
    assert c.get(LOG).status_code in (303, 401)
    sign_in(c, "mod")
    assert c.get(LOG).status_code == 403
    sign_in(c, "keeper")
    page = c.get(LOG)
    assert page.status_code == 200 and "/admin/auth/1" not in page.text  # no link to accounts they may not open
    main = page.text.partition("<main")[2]
    assert re.findall(r'<form method="post" action="([^"]+)"', main) == ["/admin/auth/audit.csv"]
    routes = [r for p in c.nest.admin_pages for r in p.router.routes if "audit" in getattr(r, "path", "")]
    assert sorted((r.path, *sorted(r.methods - {"HEAD"})) for r in routes) == [("/audit", "GET"), ("/audit.csv", "POST")]


def test_a_name_is_escaped_and_a_module_failing_leaves_the_page(make):  # noqa: F811
    c = make()
    rename(c.db, c.ids["ana"], "<script>alert(1)</script>")
    record(c.db, None, "x", f"account:{c.ids['ana']}", reason="<b>no</b>")
    c.nest._lookups.setdefault("audit.acts", []).append(("shop", lambda _k: {"x": ("An act", lambda s, b, a: 1 / 0)}))
    c.nest._lookups.setdefault("audit.names", []).append(("shop", lambda asked: {(t, sc): {"name": "Named", "href": "/x"} for t, sc in asked[1]}))
    sign_in(c, "root")
    page = c.get(LOG).text
    assert "<script>alert" not in page and "<b>no</b>" not in page and "An act" in page and '<a href="/x">Named</a>' in page


# --- the migration ------------------------------------------------------------------------------------------------------


SITE = """
module: {name: site, id: test.app.old, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base}
modules: [{name: auth, route: /cont}]
bind:
  nest.db: {providers: [db-sqlite]}
"""


def test_the_migration_cleans_the_rows_of_before_once_and_guards_them(tmp_path):
    from nest_db import migrate  # noqa: PLC0415

    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(SITE), encoding="utf-8")
    nest = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"), "NEST_MIGRATE": "off"}).state.nest
    db = nest.bindings.get("nest.db")
    m = next(x for x in migrate.discover(nest.plan) if x.name == "auth")
    assert audit_guard.ensure(db) == "none"  # no table yet
    migrate.upgrade(db, m, "auth_0009")
    assert audit_guard.ensure(db) == "none"  # not cleaned yet: not to be shut
    before = [
        (7, "ana@example.ro", "auth.accounts", "account:9", "", "moderator", "editor"),
        (8, "Gone", "x", "a:1", "write to ana@example.ro", "", ""),
        (8, "gone@example.ro", "x", "a:1", "", "", ""),
        (None, "a command", "x.remove", "porch:4", "insults", "Ana Pop (account:12): what was\nwritten", "removed"),
        (None, "a command", "x.remove", "porch:5", "", "Ana Pop (account:12): ", "removed"),  # a picture alone
        (None, "a command", "x.remove", "porch:6", "", "Gone (account:88): of an account gone", "removed"),
    ]
    with db.engine().begin() as conn:
        conn.execute(text("INSERT INTO auth_user (id, email, name, roles, active, created_at) VALUES (7, 'ana@example.ro', '', 'admin', 1, '2026-01-01'), "
                          "(12, 'pop@example.ro', 'Ana Pop', '', 1, '2026-01-01')"))
        for r in before:
            conn.execute(text("INSERT INTO auth_audit (at, user_id, who, action, target, reason, before, after) "
                              "VALUES ('2026-01-01 00:00:00', :u, :w, :a, :t, :r, :b, :c)"), dict(zip("uwatrbc", r, strict=True)))
    migrate.upgrade(db, m)
    with db.session() as s:
        kept = list(s.scalars(select(AuditEntry).order_by(AuditEntry.id)))
        words = list(s.scalars(select(AuditWords)))
    assert [(r.who, r.account, r.reason, r.before, r.outcome) for r in kept] == [
        ("", 9, "", "moderator", "done"), ("Gone", None, "write to (email)", "", "done"), ("", None, "", "", "done"),
        ("a command", 12, "insults", "", "done"), ("a command", 12, "", "", "done"), ("a command", 88, "", "", "done")]
    assert [(w.audit_id, w.account, w.before) for w in words] == [(4, 12, "what was\nwritten")]
    assert kept[3].words_print == audit.fingerprint(words[0].salt, words[0].before, "")
    assert not kept[4].words_print and kept[5].words_print  # nothing written; what nobody could erase, by its print alone
    assert audit_guard.state(db) == "ok"
    with pytest.raises(DBAPIError, match="only added to"), db.engine().begin() as conn:
        conn.execute(text("DELETE FROM auth_audit"))
    migrate.downgrade(db, m, "auth_0009")
    migrate.upgrade(db, m)
    assert audit_guard.state(db) == "ok" and len(entries(db)) == 6
    with db.engine().begin() as conn:  # (an older revision takes no account without a password back)
        conn.execute(text("DELETE FROM auth_user"))
    migrate.downgrade(db, m, "base")  # the module uninstalled: nothing of it left
    with db.engine().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM sqlite_master WHERE name LIKE 'auth_%' AND name NOT LIKE '%alembic%'")).scalar() == 0


def test_a_backup_and_its_restore_keep_the_guard(make, tmp_path):  # noqa: F811
    from nest import ops  # noqa: PLC0415

    c = make()
    record(c.db, None, "x", "a:1")
    archive = ops.backup(c.nest)
    record(c.db, None, "x", "a:2")
    ops.restore("site", archive, tmp_path / "back")
    with sqlite3.connect(tmp_path / "back/data/app.db") as raw:
        assert raw.execute("SELECT target FROM auth_audit").fetchall() == [("a:1",)]
        with pytest.raises(sqlite3.IntegrityError, match="only added to"):
            raw.execute("DELETE FROM auth_audit")


def test_on_postgres_the_guard_the_move_and_a_restore(make, tmp_path):  # noqa: F811
    """With a server to try (NEST_TEST_POSTGRES_URL; a database of its own is made there): the same
    refusals, a guard put back, the rows of a SQLite site moved in under it, a backup put back over it."""
    import os  # noqa: PLC0415
    import shutil  # noqa: PLC0415

    from sqlalchemy import create_engine  # noqa: PLC0415
    from sqlalchemy.engine import make_url  # noqa: PLC0415

    from nest import ops  # noqa: PLC0415

    given = os.environ.get("NEST_TEST_POSTGRES_URL", "")
    if not given:
        pytest.skip("no Postgres to try (NEST_TEST_POSTGRES_URL)")
    url = make_url(given).set(drivername="postgresql+psycopg")
    server = create_engine(url, isolation_level="AUTOCOMMIT")
    own = "nest_audit_try"

    def drop():
        with server.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS {own} WITH (FORCE)"))

    def refused(db):
        for sql in ("UPDATE auth_audit SET reason = 'x'", "DELETE FROM auth_audit", "TRUNCATE auth_audit"):
            with pytest.raises(DBAPIError, match="only added to"), db.engine().begin() as conn:
                conn.execute(text(sql))
        return True

    c = make()
    ion = create_keyless(c.db, "Ion").id
    record(c.db, None, "x", f"account:{ion}", words=("his words", ""))
    drop()
    with server.connect() as conn:
        conn.execute(text(f"CREATE DATABASE {own}"))
    manifest = tmp_path / "site/module.yml"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace("db-sqlite", "db-postgres"), encoding="utf-8")
    try:
        nest = create_app(tmp_path / "site", environ={
            "NEST_APP_WORKSPACE": str(tmp_path / "pg"),
            "NEST_SITE__DB_POSTGRES__URL": url.set(database=own).render_as_string(hide_password=False)}).state.nest
        db = nest.bindings.get("nest.db")
        assert ops.sqlite_into_server(nest, tmp_path / "ws/data/app.db")["auth_audit"] == 1
        assert audit_guard.state(db) == "ok" and refused(db) and record(db, None, "y") > 1
        for spoil in ("DROP TRIGGER {} ON auth_audit", "ALTER TABLE auth_audit DISABLE TRIGGER {}"):
            with db.engine().begin() as conn:
                conn.execute(text(spoil.format(audit_guard.NAME)))
            assert audit_guard.state(db) == "open" and audit_guard.ensure(db) == "ok" and refused(db)
        if shutil.which("pg_dump"):
            kept, archive = len(entries(db)), ops.backup(nest, tmp_path / "copies")
            record(db, None, "z")
            ops.restore(nest.name, archive, tmp_path / "pg", force=True, urls=ops.server_urls(nest))
            assert len(entries(db)) == kept and audit_guard.state(db) == "ok" and refused(db)
        remove_account(db, ion)
        with db.session() as s:
            assert not list(s.scalars(select(AuditWords)))
    finally:
        drop()
