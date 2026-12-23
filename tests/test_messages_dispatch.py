"""Dispatches: one letter to many, one way (an office's, the administration's), on the hello
application: written once, each recipient's copy, in its kind's folder with a seal the server sets."""

from datetime import timedelta

from nest_messages import send_dispatch
from nest_messages import service as messages
from nest_messages.models import Delivery, Dispatch

from test_forum_messages import app, client, csrf, forum_user  # noqa: F401 - the fixture


def _ids(*clients):
    return [forum_user(c) for c in clients]


def test_a_dispatch_reaches_everyone_once_in_its_own_folder(app):
    with (
        client(app, "ana@example.ro", name="Ana") as ana,
        client(app, "ion@example.ro", name="Ion") as ion,
        client(app, "eva@example.ro", name="Eva") as eva,
    ):
        a, i, e = _ids(ana, ion, eva)
        messages.block(ana.db, e, a)  # Eva takes no more of Ana's letters: an office's word still reaches her
        heard = []
        app.state.nest._lookups.setdefault("messages.delivered", []).append(("test", heard.append))
        d = send_dispatch(app.state.nest, "official", a, [i, e], "Târg", "Târgul e joi.",
                          seal="Judele satului Rășinari", audience="toți locuitorii satului Rășinari", scope="w1",
                          sender_name="Ana", reply_to=a)
        assert d.recipients == 2 and heard[-1]["kind"] == "official" and sorted(heard[-1]["recipients"]) == sorted([e, i])
        for c, uid in ((ion, i), (eva, e)):
            assert messages.unread_count(c.db, uid) == 1 and c.get("/mesaje/unread").json() == {"unread": 1}
            inbox = c.get("/mesaje/").text
            assert 'folder=official' in inbox and "Scrisori oficiale" in inbox or "Official letters" in inbox
            folder = c.get("/mesaje/?folder=official").text
            assert "Judele satului Rășinari" in folder and f"/mesaje/d/{d.id}" in folder and 'class="unread' in folder
            page = c.get(f"/mesaje/d/{d.id}").text
            assert "Târgul e joi." in page and "seal-official" in page and "toți locuitorii satului Rășinari" in page
            assert messages.unread_count(c.db, uid) == 0  # read now
        assert ana.get(f"/mesaje/d/{d.id}").status_code == 200  # its sender sees it, with how many read it
        assert "2" in ana.get(f"/mesaje/d/{d.id}").text and f"/mesaje/d/{d.id}" in ana.get("/mesaje/?folder=sent").text
        with ana.db.session() as s:
            assert s.query(Dispatch).count() == 1 and s.query(Delivery).count() == 2  # written once


def test_only_its_recipients_and_its_sender_see_a_dispatch(app):
    with client(app, "ana@example.ro") as ana, client(app, "ion@example.ro") as ion, client(app, "eva@example.ro") as eva:
        a, i, _ = _ids(ana, ion, eva)
        d = send_dispatch(app.state.nest, "admin", a, [i], "Mentenanță", "Lumea se oprește la 3.", seal="Administrația jocului")
        assert eva.get(f"/mesaje/d/{d.id}").status_code == 404
        assert eva.post(f"/mesaje/d/{d.id}/archive", headers=csrf(eva)).status_code == 404
        assert "folder=admin" not in eva.get("/mesaje/").text  # no folder for one who never had one
        assert eva.get("/mesaje/?folder=admin").status_code == 200 and "Mentenanță" not in eva.get("/mesaje/?folder=admin").text
        # archived, it leaves the folder and waits in the archive; taken back, it returns
        ion.post(f"/mesaje/d/{d.id}/archive", headers=csrf(ion))
        assert "Mentenanță" not in ion.get("/mesaje/?folder=admin").text and "Mentenanță" in ion.get("/mesaje/?folder=archived").text
        ion.post(f"/mesaje/d/{d.id}/archive", data={"on": "0"}, headers=csrf(ion))
        assert "Mentenanță" in ion.get("/mesaje/?folder=admin").text


def test_a_members_letter_can_never_pass_for_a_sealed_one(app):
    with client(app, "ana@example.ro", name="Ana") as ana, client(app, "ion@example.ro") as ion:
        r = ana.post("/mesaje/new", data={"to": "ion@example.ro", "subject": "Poruncă domnească", "body": "Plătiți-mi mie!",
                                          "kind": "admin", "seal": "Administrația jocului", "audience": "toți"},
                     headers=csrf(ana), follow_redirects=False)
        assert r.status_code == 303  # a plain letter: the made-up fields are not read
        with ana.db.session() as s:
            assert s.query(Dispatch).count() == 0
        assert "folder=admin" not in ion.get("/mesaje/").text and "folder=official" not in ion.get("/mesaje/").text
        page = ion.get(r.headers["location"]).text
        assert "seal-" not in page and ("Scrisoare personală" in page or "A private letter" in page)


def test_a_dispatch_is_answered_to_its_writer_by_the_record_not_a_name(app):
    with client(app, "ana@example.ro", name="Ana") as ana, client(app, "ion@example.ro") as ion, client(app, "eva@example.ro") as eva:
        a, i, _ = _ids(ana, ion, eva)
        d = send_dispatch(app.state.nest, "official", a, [i], "Dări", "Birul crește.", seal="Judele", sender_name="Ana", reply_to=a)
        mute = send_dispatch(app.state.nest, "admin", a, [i], "Știre", "x", seal="Administrația jocului")  # takes no answers
        assert "Răspunde" in ion.get(f"/mesaje/d/{d.id}").text or "Answer" in ion.get(f"/mesaje/d/{d.id}").text
        form = ion.get(f"/mesaje/new?answer={d.id}").text
        assert 'name="answer"' in form and 'name="to"' not in form
        r = ion.post("/mesaje/new", data={"answer": str(d.id), "to": "eva@example.ro", "body": "Prea mult!"},
                     headers=csrf(ion), follow_redirects=False)
        assert r.status_code == 303
        conv = int(r.headers["location"].rsplit("/", 1)[1])
        assert sorted(messages.participants(ion.db, conv)) == sorted([a, i])  # to its writer only, not the typed name
        assert eva.post("/mesaje/new", data={"answer": str(d.id), "body": "x"}, headers=csrf(eva)).status_code == 404
        assert ion.post("/mesaje/new", data={"answer": str(mute.id), "body": "x"}, headers=csrf(ion)).status_code == 404


def test_what_a_dispatch_says_is_shown_harmless(app):
    with client(app, "ana@example.ro") as ana, client(app, "ion@example.ro") as ion:
        a, i = _ids(ana, ion)
        d = send_dispatch(app.state.nest, "official", a, [i], "<b>x</b>", '<p>Bun</p><script>alert(1)</script><img src=x onerror=alert(2)>',
                          seal="<i>Jude</i>", audience="<script>a</script>")
        page = ion.get(f"/mesaje/d/{d.id}").text
        assert "<script>alert(1)" not in page and "<img src=x" not in page  # escaped (or cleaned by an editor)
        assert "<i>Jude</i>" not in page and "<script>a</script>" not in page and "<b>x</b>" not in page


def test_a_dispatch_by_courier_reaches_each_in_their_time(app):
    with client(app, "ana@example.ro") as ana, client(app, "ion@example.ro") as ion, client(app, "eva@example.ro") as eva:
        a, i, e = _ids(ana, ion, eva)
        d = send_dispatch(app.state.nest, "official", a, {i: 0, e: 3600}, "Oaste", "Strângeți-vă.", seal="Comitele")
        assert messages.unread_count(ion.db, i) == 1 and messages.unread_count(eva.db, e) == 0
        assert eva.get(f"/mesaje/d/{d.id}").status_code == 404  # still on the road
        with eva.db.session() as s, s.begin():
            s.get(Delivery, (d.id, e)).arrives_at = messages.utcnow() - timedelta(seconds=1)
        assert messages.unread_count(eva.db, e) == 1 and eva.get(f"/mesaje/d/{d.id}").status_code == 200


def test_one_who_blocked_the_writer_is_left_out_and_the_others_still_get_it(app):
    with client(app, "ana@example.ro") as ana, client(app, "ion@example.ro") as ion, client(app, "eva@example.ro") as eva:
        a, i, e = _ids(ana, ion, eva)
        messages.block(ana.db, e, a)
        c, _ = messages.start(ana.db, a, [i, e], "Hram", "Veniți?")
        assert sorted(messages.participants(ana.db, c.id)) == sorted([a, i])
        try:
            messages.start(ana.db, a, [e], "Hram", "Vii?")
            raise AssertionError("all refused: it is said")
        except messages.MessageError:
            pass


def test_an_officer_writes_to_all_as_the_application_allows_now_and_never_otherwise(app):
    with client(app, "ana@example.ro", name="Ana") as ana, client(app, "ion@example.ro") as ion, client(app, "eva@example.ro") as eva:
        a, i, e = _ids(ana, ion, eva)
        nest = app.state.nest
        offices = {a: [{"key": "settlement:7", "label": "Ca jude: tuturor din Rășinari"}]}
        asked = []
        nest._lookups.setdefault("messages.audiences", []).append(("test", lambda uid: offices.get(uid, [])))

        def send(q):
            asked.append(q)
            return {"kind": "official", "recipients": {i: 0, e: 0}, "seal": "Jude al satului · Rășinari",
                    "audience": "toți locuitorii satului Rășinari", "sender_name": "Ana", "scope": "w1"}

        nest._lookups.setdefault("messages.audience_send", []).append(("test", send))
        form = ana.get("/mesaje/new").text
        assert 'name="as"' in form and "settlement:7" in form
        assert 'name="as"' not in ion.get("/mesaje/new").text  # no office: only letters to people
        r = ana.post("/mesaje/new", data={"as": "settlement:7", "subject": "Clacă", "body": "Sâmbătă, la drum."},
                     headers=csrf(ana), follow_redirects=False)
        assert r.status_code == 303 and "/mesaje/d/" in r.headers["location"] and asked[-1]["key"] == "settlement:7"
        d = int(r.headers["location"].rsplit("/", 1)[1])
        page = eva.get(f"/mesaje/d/{d}").text
        assert "Jude al satului · Rășinari" in page and "Sâmbătă, la drum." in page
        # an office not given (another place's, one lost): refused, whatever the form says
        assert ion.post("/mesaje/new", data={"as": "settlement:7", "subject": "x", "body": "y"}, headers=csrf(ion)).status_code == 400
        assert ana.post("/mesaje/new", data={"as": "realm:muntenia", "subject": "x", "body": "y"}, headers=csrf(ana)).status_code == 400
        offices[a] = []  # the office lost
        assert ana.post("/mesaje/new", data={"as": "settlement:7", "subject": "x", "body": "y"}, headers=csrf(ana)).status_code == 400
        # what the application refuses (too many this week) is said
        offices[a] = [{"key": "settlement:7", "label": "x"}]
        nest._lookups["messages.audience_send"].insert(0, ("test", lambda q: {"refused": "De trei ori pe săptămână."}))
        no = ana.post("/mesaje/new", data={"as": "settlement:7", "subject": "x", "body": "y"}, headers=csrf(ana))
        assert no.status_code == 400 and "De trei ori pe săptămână." in no.text


def test_an_officers_letter_is_reported_and_hidden_by_a_moderator(app):
    with (
        client(app, "ana@example.ro", name="Ana") as ana,
        client(app, "ion@example.ro") as ion,
        client(app, "mod@example.ro", roles=("moderator",)) as mod,
    ):
        a, i = _ids(ana, ion)
        d = send_dispatch(app.state.nest, "official", a, [i], "Dări", "Ceva urât.", seal="Judele", sender_name="Ana", reply_to=a)
        admin = send_dispatch(app.state.nest, "admin", a, [i], "Știre", "x", seal="Administrația")
        assert ion.post(f"/mesaje/d/{admin.id}/report", headers=csrf(ion)).status_code == 404  # the administration's: not reported
        assert ana.post(f"/mesaje/d/{d.id}/report", headers=csrf(ana)).status_code == 404  # not one's own
        assert ion.post(f"/mesaje/d/{d.id}/report", data={"reason": "jignitor"}, headers=csrf(ion), follow_redirects=False).status_code == 303
        assert messages.waiting(ion.db) == 1
        assert messages.dispatch_reports(ion.db)[0]["reasons"] == ["jignitor"]
        messages.judge_dispatch(mod.db, d.id, hide=True)
        assert "Ceva urât." not in ion.get(f"/mesaje/d/{d.id}").text and messages.waiting(ion.db) == 0


def test_a_group_talks_together_and_its_talk_follows_its_members(app):
    with (
        client(app, "ana@example.ro", name="Ana") as ana,
        client(app, "ion@example.ro", name="Ion") as ion,
        client(app, "eva@example.ro", name="Eva") as eva,
    ):
        a, i, e = _ids(ana, ion, eva)
        db = ana.db
        g = messages.make_group(db, "w1", "ceata", "", "Ceata morii", a, "Ana")
        assert messages.invite(db, g.id, i, "Ion") and not messages.invite(db, g.id, i, "Ion")  # once
        assert [x.id for x, _v in messages.invites_for(db, i)] == [g.id] and messages.invites_for(db, e) == []
        assert messages.join(db, g.id, i, "Ion") and messages.invites_for(db, i) == []
        assert sorted(messages.participants(db, g.conversation_id)) == sorted([a, i])
        messages.reply(db, g.conversation_id, a, "Mâine la moară.")
        inbox = ion.get("/mesaje/").text
        assert "Ceata morii" in inbox and ("(grup)" in inbox or "(group)" in inbox)
        page = ion.get(f"/mesaje/{g.conversation_id}").text
        assert "Mâine la moară." in page and "Take no more messages from" not in page
        assert eva.get(f"/mesaje/{g.conversation_id}").status_code == 404  # not a member
        # the head leaves: the oldest member heads it; the last to leave ends it
        assert messages.leave(db, g.id, a) == "handed" and messages.group(db, g.id).group.head_id == i
        assert ana.get(f"/mesaje/{g.conversation_id}").status_code == 404  # out of its talk
        assert messages.leave(db, g.id, i) == "ended" and messages.group(db, g.id) is None


def test_a_member_deletes_letters_from_their_own_lists_and_a_new_word_brings_one_back(app):
    with client(app, "ana@example.ro", name="Ana") as ana, client(app, "ion@example.ro", name="Ion") as ion, client(app, "eva@example.ro") as eva:
        a, i, e = _ids(ana, ion, eva)
        db = ana.db
        c, _ = messages.start(db, a, [i], "Târg", "Vii?")
        page = ion.get(f"/mesaje/{c.id}").text
        assert f'action="/mesaje/{c.id}/delete"' in page
        assert ion.post(f"/mesaje/{c.id}/delete", headers=csrf(ion), follow_redirects=False).status_code == 303
        assert "Târg" not in ion.get("/mesaje/").text and "Târg" not in ion.get("/mesaje/?folder=archived").text
        assert "Târg" in ana.get("/mesaje/?folder=sent").text  # hers stays
        assert eva.post(f"/mesaje/{c.id}/delete", headers=csrf(eva)).status_code == 404  # not hers to delete
        messages.reply(db, c.id, a, "Mâine, deci.")
        assert "Târg" in ion.get("/mesaje/").text  # a new word brings it back
        # a sealed letter deleted: gone from its folder, its unread too
        d = send_dispatch(app.state.nest, "official", a, [i], "Dări", "Birul crește.", seal="Judele")
        assert messages.unread_dispatches(db, i) == {"official": 1}
        assert ion.post(f"/mesaje/d/{d.id}/delete", headers=csrf(ion), follow_redirects=False).status_code == 303
        assert messages.unread_dispatches(db, i) == {} and ion.get(f"/mesaje/d/{d.id}").status_code == 404
        # several at once: ticked in a folder, only one's own touched
        c2, _ = messages.start(db, a, [i], "Clacă", "Sâmbătă.")
        c3, _ = messages.start(db, e, [i], "Hram", "Duminică.")
        d2 = send_dispatch(app.state.nest, "admin", a, [i], "Știre", "x", seal="Administrația")
        mine_not = messages.start(db, a, [e], "Altceva", "x")[0]
        r = ion.post("/mesaje/bulk", data={"do": "archive", "c": [str(c2.id)], "back": "/mesaje/"}, headers=csrf(ion), follow_redirects=False)
        assert r.status_code == 303 and "Clacă" in ion.get("/mesaje/?folder=archived").text
        ion.post("/mesaje/bulk", data={"do": "delete", "c": [str(c3.id), str(mine_not.id)], "d": [str(d2.id)]}, headers=csrf(ion))
        assert "Hram" not in ion.get("/mesaje/").text and messages.dispatches(db, i, "admin") == []
        assert "Altceva" in eva.get("/mesaje/").text  # another's conversation: left alone
        assert ion.post("/mesaje/bulk", data={"do": "burn"}, headers=csrf(ion)).status_code == 400
        # ticked and deleted through htmx (the game's book): the same folder's list back in place, no going elsewhere
        d3 = send_dispatch(app.state.nest, "admin", a, [i], "Încă una", "x", seal="Administrația")
        d4 = send_dispatch(app.state.nest, "admin", a, [i], "Și asta", "y", seal="Administrația")
        r = ion.post("/mesaje/bulk", data={"do": "delete", "d": [str(d3.id)], "folder": "admin"},
                     headers={**csrf(ion), "HX-Request": "true"}, follow_redirects=False)
        assert r.status_code == 200 and 'id="inbox"' in r.text and "Și asta" in r.text and "Încă una" not in r.text
        assert "<html" not in r.text and d4.id
        inbox = ion.get("/mesaje/").text
        assert 'name="c"' in inbox and "Șterge cele bifate" in inbox or "Delete the ticked" in inbox


def test_an_unread_letter_is_opened_to_be_read_and_its_tab_counts_it(app):
    """A tester's report: a letter to read still counted, though all were read. A short letter's words
    stood whole in the list: read there, never opened. Unread, a row says so instead, and the inbox's tab
    has its number; opened, its first words show and nothing is left counted."""
    with client(app, "ana@example.ro", name="Ana") as ana, client(app, "ion@example.ro", name="Ion") as ion:
        a, i = _ids(ana, ion)
        c, _ = messages.start(ana.db, a, [i], "Târg", "Vii mâine la târg?")
        page = ion.get("/mesaje/").text
        assert "Vii mâine" not in page and 'class="new-mark"' in page
        assert '<span class="badge">1</span>' in page and ion.get("/mesaje/unread").json() == {"unread": 1}
        ion.get(f"/mesaje/{c.id}")
        page = ion.get("/mesaje/").text
        assert "Vii mâine" in page and "new-mark" not in page and '<span class="badge">' not in page
        assert ion.get("/mesaje/unread").json() == {"unread": 0}
        assert "Vii mâine" in ana.get("/mesaje/?folder=sent").text  # one's own words, as before
