"""What one visitor or one member could do to everyone else, held back: a few KB of pictures
filling the memory, votes put in another's name, a moderator's name taken, comments without
end, push addresses that hold up all the others', a blocked member still heard."""

import base64
import importlib
import io
import json
import re
import textwrap
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from nest_auth import sessions
from nest_chat import service as chat
from nest_comments.models import Comment, utcnow
from nest_forum import community, notify
from nest_forum.service import ForumError
from nest_media import ImageError, clean_image, clean_sent
from nest_push import jobs, store
from nest_push.models import Job, Subscription
from nest_rating import service as rating
from PIL import Image, ImageFile
from sqlalchemy import func, select

from nest import create_app

pictures = importlib.import_module("nest_media.clean")

PASSWORD = "correct horse battery"
APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: Satul, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont, config: {AUTH}}
  - {name: media, route: /media}
  - {name: contact, route: /contact, config: {min_seconds: 0, per_hour: 2, photo_tries: 2}}
  - {name: issues, route: /probleme, config: {min_seconds: 0, per_hour: 2, screenshot_tries: 1}}
  - {name: rating, route: /nota, config: {per_minute: 50, RATING}}
  - {name: comments, route: /comentarii, config: {min_seconds: 0, COMMENTS}}
  - {name: push, route: /push, config: {new_per_hour: 3}}
  - {name: chat, route: /taifas}
  - {name: forum, route: /forum, config: {public_names: account}}
bind:
  nest.db: {providers: [db-sqlite]}
  nest.storage: {providers: [storage-local]}
"""
STRICT = {
    "AUTH": 'unique_names: true, reserved_names: "admin, moderator"',
    "RATING": "members_only: true",
    "COMMENTS": "members_per_hour: 2",
}


def make(tmp_path, strict):
    root = tmp_path / "site"
    root.mkdir()
    manifest = textwrap.dedent(APP)
    for word, config in STRICT.items():
        manifest = manifest.replace(word, config if strict else "")
    manifest = manifest.replace(", }", "}")
    (root / "module.yml").write_text(manifest, encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


@pytest.fixture
def plain(tmp_path):
    """A site that sets nothing: as before."""
    with TestClient(make(tmp_path, False)) as c:
        c.db = c.app.state.nest.bindings.get("nest.db")
        yield c


@pytest.fixture
def strict(tmp_path):
    with TestClient(make(tmp_path, True)) as c:
        c.db = c.app.state.nest.bindings.get("nest.db")
        yield c


def member(c, who, roles=()):
    m = TestClient(c.app)
    m.uid = sessions.create_user(c.db, f"{who.lower()}@example.ro", PASSWORD, name=who, roles=roles).id
    m.get("/healthz")
    r = m.post("/cont/login", data={"csrf_token": m.cookies["nest_csrf"], "email": f"{who.lower()}@example.ro",
                                    "password": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return m


def head(c):
    c.get("/healthz")
    return {"X-CSRF-Token": c.cookies["nest_csrf"]}


# --- pictures ------------------------------------------------------------------------------


def animation(frames=8, size=(300, 300)) -> bytes:
    """A few KB, whatever its frames: each the same but for one corner."""
    made = []
    for i in range(frames):
        im = Image.new("RGB", size, "blue")
        im.putpixel((0, 0), (i, 0, 0))
        made.append(im)
    out = io.BytesIO()
    made[0].save(out, "WEBP", save_all=True, append_images=made[1:], duration=40, lossless=True)
    return out.getvalue()


def picture(fmt="PNG", size=(400, 300), **how) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "blue").save(out, fmt, **how)
    return out.getvalue()


def test_an_animation_sent_is_refused_before_a_frame_is_decoded(monkeypatch):
    data = animation()
    assert len(data) < 10_000
    assert clean_image(data)[1] == "image/webp"  # the site's own editors may still put one in
    monkeypatch.setattr(pictures, "_write", lambda *a, **k: pytest.fail("decoded"))
    with pytest.raises(ImageError, match="not an animation"):
        clean_sent(data)
    monkeypatch.setattr(pictures, "MAX_ANIMATED_PIXELS", 7 * 300 * 300)  # theirs has a limit too, of all its frames
    with pytest.raises(ImageError, match="8 frames"):
        clean_image(data)


def test_a_phone_s_large_photo_is_taken_and_a_large_png_is_not(monkeypatch):
    turned = Image.Exif()
    turned[0x0112] = 6
    photo = picture("JPEG", (8160, 6120), exif=turned.tobytes())  # 50 megapixels
    decoded, load = [], ImageFile.ImageFile.load
    monkeypatch.setattr(ImageFile.ImageFile, "load", lambda self: decoded.append(self.size) or load(self))
    cleaned, kind = clean_sent(photo)
    assert kind == "image/jpeg" and max(decoded, key=lambda s: s[0] * s[1]) == (4080, 3060)  # half its size
    with Image.open(io.BytesIO(cleaned)) as img:
        assert img.size == (1920, 2560) and not img.getexif()  # upright, small enough
    data, w, h = community.encode(picture("JPEG", (8160, 6120)), 1280)
    assert (w, h) == (1280, 960)
    wide, _kind = clean_sent(picture("JPEG", (16000, 1600)))  # a panorama keeps its shape
    with Image.open(io.BytesIO(wide)) as img:
        assert img.size == (2560, 256)
    monkeypatch.setattr(pictures, "_write", lambda *a, **k: pytest.fail("decoded"))
    large = picture("PNG", (5200, 5000))
    with pytest.raises(ImageError, match="too large"):
        clean_sent(large)
    with pytest.raises(ImageError, match="too large"):
        clean_sent(picture("JPEG", (5200, 5000), progressive=True))  # one libjpeg keeps whole
    with pytest.raises(ForumError, match="too large"):
        community.encode(large, 1280)


def in_scans(size, colours=3) -> bytes:
    """A baseline JPEG with a scan for each of its colours: what a grey one holds, once for each."""
    out = io.BytesIO()
    Image.new("L", size, 90).save(out, "JPEG")
    grey = out.getvalue()
    frame, scan = grey.index(b"\xff\xc0"), grey.index(b"\xff\xda")
    after = frame + 2 + int.from_bytes(grey[frame + 2 : frame + 4], "big")
    said = grey[frame + 5 : frame + 9]  # its height and width
    sof = b"\xff\xc0" + (8 + 3 * colours).to_bytes(2, "big") + b"\x08" + said + bytes([colours])
    sof += b"".join(bytes([n, 0x11, 0]) for n in range(1, colours + 1))
    coded = grey[scan + 10 : -2]
    scans = b"".join(b"\xff\xda\x00\x08\x01" + bytes([n, 0, 0, 63, 0]) + coded for n in range(1, colours + 1))
    return grey[:frame] + sof + grey[after:scan] + scans + b"\xff\xd9"


def test_a_jpeg_decoded_whole_keeps_to_the_pixels_of_every_picture(monkeypatch):
    small = in_scans((400, 300))
    assert clean_sent(small)[1] == "image/jpeg" and community.encode(small, 100)[1:] == (100, 75)
    assert pictures.row_by_row(picture("JPEG")) and pictures.row_by_row(picture("JPEG", exif=b"Exif\0\0" + b"\xff" * 9))
    out = io.BytesIO()
    Image.new("CMYK", (40, 30)).save(out, "JPEG")
    for whole in (small, in_scans((40, 30), 4), out.getvalue(), picture("JPEG", progressive=True), picture(),
                  b"", b"\xff\xd8", picture("JPEG")[:40], b"\xff\xd8\xff\xff\xff"):
        assert not pictures.row_by_row(whole)
    monkeypatch.setattr(pictures, "_write", lambda *a, **k: pytest.fail("decoded"))
    large = in_scans((5200, 5000))
    with pytest.raises(ImageError, match="too large"):
        clean_sent(large)
    with pytest.raises(ForumError, match="too large"):
        community.encode(large, 1280)


def test_few_pictures_are_decoded_at_once_and_the_editors_never_wait_for_visitors(monkeypatch):
    monkeypatch.setattr(pictures, "WAIT", 0.05)
    with pictures.turn(sent=True):
        with pictures.turn():  # the site's own have the other slot
            pass
        with pytest.raises(ImageError, match="Many pictures"):
            clean_sent(picture())
        with pytest.raises(ForumError, match="Many pictures"):
            community.encode(picture(), 100)
    assert clean_sent(picture())[1] == "image/png"  # its turn given back, refused or not
    monkeypatch.setattr(pictures, "WAIT", 5.0)
    done = []

    def wait():
        with pictures.turn(sent=True):
            done.append(1)

    with pictures.turn(sent=True):
        others = [threading.Thread(target=wait) for _ in range(pictures.QUEUE - 1)]
        for t in others:
            t.start()
        for _ in range(200):
            if pictures._sent_queue._value == 0:
                break
            threading.Event().wait(0.01)
        with pytest.raises(ImageError, match="Many pictures"):  # the queue is full: at once
            clean_sent(picture())
    for t in others:
        t.join()
    assert len(done) == pictures.QUEUE - 1  # those waiting had their turn


def contact(c, photo=None, body="Biserica veche din sat, iarna."):
    page = c.get("/contact/").text
    data = {**dict(re.findall(r'name="(csrf_token|stamp)" value="([^"]*)"', page)), "topic": "story", "body": body}
    files = [("photos", ("a.webp", photo, "image/webp"))] if photo else None
    return c.post("/contact/", data=data, files=files, follow_redirects=False)


def test_a_message_that_would_be_refused_has_its_photos_unread_and_tries_are_counted(plain, monkeypatch):
    from nest_contact import photos  # noqa: PLC0415

    read = []
    prepare = photos.prepare
    monkeypatch.setattr(photos, "prepare", lambda *a: read.append(1) or prepare(*a))
    assert contact(plain, picture(), body="scurt").status_code == 400 and not read
    for _ in range(4):  # two messages an hour and two more tries
        r = contact(plain, animation())
        assert r.status_code == 400 and "nu o animație" in r.text
    r = contact(plain, animation())
    assert "Prea multe mesaje" in r.text and len(read) == 4  # refused before it is read
    assert contact(plain).status_code == 303  # without a photo one may still write


def test_past_the_hour_s_messages_no_photo_is_read(plain, monkeypatch):
    from nest_contact import photos  # noqa: PLC0415

    assert contact(plain, picture(), body="Primul mesaj, cu poză.").status_code == 303
    assert contact(plain, picture(), body="Al doilea mesaj, cu poză.").status_code == 303
    monkeypatch.setattr(photos, "prepare", lambda *a: pytest.fail("read"))
    assert "Prea multe mesaje" in contact(plain, picture(), body="Al treilea mesaj, cu poză.").text


def test_a_screenshot_is_read_last_never_animated_and_its_tries_are_counted(plain, monkeypatch):
    from nest_issues import screenshots  # noqa: PLC0415
    from nest_issues import service as issues  # noqa: PLC0415

    ana = member(plain, "Ana")

    def report(shot, body="Am apăsat pe Târg și pagina a rămas goală."):
        page = ana.get("/probleme/nou").text
        data = {**dict(re.findall(r'name="(csrf_token|stamp)" value="([^"]*)"', page)), "kind": "bug", "body": body}
        return ana.post("/probleme/nou", data=data, files=[("screenshot", ("a", shot, "image/png"))],
                        follow_redirects=False)

    read = []
    prepare = screenshots.prepare
    monkeypatch.setattr(screenshots, "prepare", lambda *a: read.append(1) or prepare(*a))
    assert report(picture(), body="scurt").status_code == 400 and not read
    assert "nu o animație" in report(animation()).text
    assert report(picture(size=(3000, 1500))).status_code == 303  # a large one: smaller, as WebP
    (row,) = issues.listing(plain.db)
    kept = plain.app.state.nest.bindings.get("nest.storage")
    with kept.open(row.screenshot_key) as f, Image.open(f) as img:
        assert img.format == "WEBP" and img.size == (2560, 1280)
    assert "nu o animație" in report(animation()).text and len(read) == 3
    assert "Prea multe semnalări" in report(picture()).text and len(read) == 3


# --- votes ---------------------------------------------------------------------------------


def vote(c, value, subject="issues.issue:1"):
    h = head(c)
    return c.post("/nota/vot", headers={**h, "HX-Request": "true"}, data={
        "subject": subject, "kind": "updown", "value": str(value),
        "sig": rating.sign(c.app.state.nest.secret, subject, "updown")})


def test_a_forged_cookie_never_votes_as_a_member(plain):
    ana = member(plain, "Ana")
    vote(ana, 1)
    forger = TestClient(plain.app)
    forger.headers["user-agent"] = "another"
    forger.cookies.set(rating.COOKIE, f"u:{ana.uid}")
    vote(forger, -1)
    assert rating.voted_by(plain.db, ana.uid) == {"issues.issue:1": 1}  # hers, as she gave it
    s = rating.summary(plain.db, "issues.issue:1", "updown")
    assert (s.up, s.down) == (1, 1)  # a visitor's vote of its own: visitors may, by default
    assert rating.is_voter(rating.new_voter()) and not rating.is_voter("u:12")


def test_members_behind_one_address_each_keep_their_vote(plain):
    for i in range(5):
        vote(member(plain, f"Membru{i}"), 1)
    for _ in range(5):  # and a visitor there never takes over one of theirs
        vote(TestClient(plain.app), -1)
    s = rating.summary(plain.db, "issues.issue:1", "updown")
    assert (s.up, s.down) == (5, rating.PRINT_MOST)


def test_where_only_members_vote_a_visitor_is_told_so(strict):
    r = vote(strict, 1)
    assert r.status_code == 200 and "Intră în cont ca să votezi." in r.text and r.text.count("disabled") == 2
    assert rating.summary(strict.db, "issues.issue:1", "updown").count == 0 and not strict.cookies.get(rating.COOKIE)
    assert "disabled" not in vote(member(strict, "Ana"), 1).text
    assert rating.summary(strict.db, "issues.issue:1", "updown").count == 1


# --- names ---------------------------------------------------------------------------------


def named(c, name):
    return c.post("/cont/account/name", data={"name": name}, headers=head(c), follow_redirects=False)


def name_of(c):
    return sessions.users_by_ids(c.app.state.nest.bindings.get("nest.db"), [c.uid])[c.uid].name


def test_where_names_are_unique_no_one_takes_another_s_nor_the_keepers(strict):
    ana, ion = member(strict, "Ștefana"), member(strict, "Ion")
    member(strict, "Paznic", roles=("moderator",))
    for bad, why in (("Paznic", "Alt cont"), ("  paznic ", "Alt cont"), ("Paz\u200bnic", "Alt cont"),
                     ("Ștefana", "Alt cont"), ("Administrator", "păstrat"), ("Marele Ádmin", "păstrat"),
                     ("moderatorul-satului", "păstrat"), ("x@example.ro", "adresă"), ("Io", "între 3 și 40")):
        r = named(ion, bad)
        assert r.status_code == 400 and why in r.text, bad
    assert name_of(ion) == "Ion"
    assert named(ana, "Ștefana").status_code == 303  # her own, again
    assert named(ion, "Ion  al Mariei").status_code == 303 and name_of(ion) == "Ion al Mariei"
    assert named(ion, "").status_code == 303 and name_of(ion) == ""  # none: as the application knows them
    keeper = member(strict, "Radu", roles=("moderator",))
    assert named(keeper, "Moderator Radu").status_code == 303  # those who look after the site may


@pytest.mark.parametrize("bad", [
    "Adm1n", "Аdmіn", "admın", "ᴀᴅᴍɪɴ", "M0derator", "Moderat0r Ion", "Ad min", "A.d.m.i.n", "Аԁmin", "Adrnin", "ꓮꓓꓟꓲꓠ"])
def test_a_kept_word_is_kept_however_it_is_written(bad):
    assert sessions.name_reserved(bad, "admin, moderator"), bad


@pytest.mark.parametrize("good", ["Radu", "Dominic", "Adam", "Vlad Mihai", "Ștefana", "Андрей", "Модест"])
def test_a_name_that_only_resembles_a_kept_word_is_free(good):
    assert not sessions.name_reserved(good, "admin, moderator"), good


def test_a_name_that_looks_like_another_s_is_taken(strict):
    ana, ion = member(strict, "Ana"), member(strict, "Ion")
    assert named(ana, "Ilie Coman").status_code == 303
    for bad in ("llie Coman", "IIie C0man", "|lie Coman"):
        assert named(ion, bad).status_code != 303 and name_of(ion) == "Ion", bad
    assert named(ana, "Eco").status_code == 303
    assert named(ion, "\u0415\u0441\u043e").status_code != 303  # every letter of it Cyrillic


@pytest.mark.parametrize(("theirs", "bad"), [
    ("Ion-Vodă", "Ion–Vodă"), ("Ion-Vodă", "Ion\u2011Vodă"), ("Ion-Vodă", "Ion\u2212Vodă"), ("Ion-Vodă", "Ion-Vodǎ"),
    ("Ion-Vodă", "Ion-Voda"), ("Ștefan", "Stefan"), ("Ștefan", "Śtefan"), ("Ștefan", "Șteƒan"), ("D'Argeș", "D’Argeș"),
    ("D'Argeș", "D\u02bcArgeș"), ("Ana Maria", "AnaMaria"), ("Ana Maria", "Ana Maria."), ("Ana Maria", "Ana_Maria"),
    ("Ana Maria", "Ana Mari\u1ea1"), ("Moldova", "Mo\u2223dova"), ("Moldova", "Mo\u019adova"), ("Lup Alb", "Lup·Alb!"),
    ("Lup Alb", "Lup Alb \u20dd"), ("Will", "VViII"), ("Corneliu", "Comeliu"), ("Marin", "M\u0430r\u0456n"), ("Moldova", "M\u07c0ldova"),
    ("Moldova", "M\u0966ldova"), ("Moldova", "Moldo\u0667a"), ("Moldova", "M\u05e1ldova")])
def test_a_name_that_reads_like_another_s_is_refused(strict, theirs, bad):
    sessions.create_keyless(strict.db, theirs)
    assert sessions.name_problem(strict.db, bad) in ("taken", "mixed"), ascii(bad)


@pytest.mark.parametrize("good", ["Ștefana", "Ion Vodă cel Mic", "Мария", "Μαρία", "李小龍", "Kenji 健二", "山田 Taro", "김민수", "مريم ٧", "Oʻzbek", "★★★"])
def test_a_name_of_its_own_is_free_in_any_alphabet(strict, good):
    for theirs in ("Ștefan", "Ion Vodă", "☆☆☆"):
        sessions.create_keyless(strict.db, theirs)
    assert sessions.name_problem(strict.db, good) == ""


def test_a_name_has_letters_and_no_pile_of_marks(strict):
    ion = member(strict, "Ion")
    assert named(ion, "\u0301" * 6).status_code != 303 and name_of(ion) == "Ion"
    assert sessions.tidy_name("Zed" + "\u0336\u0489" * 18) == "Zed\u0336\u0489"


def test_of_two_taking_a_name_at_once_one_has_it(strict, monkeypatch):
    ana, ion = member(strict, "Ana"), member(strict, "Ion")
    assert named(ana, "Codreanu").status_code == 303
    monkeypatch.setattr(sessions, "name_problem", lambda *a, **k: "")  # asked before the other's was written
    assert named(ion, "Codreanu").status_code != 303 and name_of(ion) == "Ion"
    assert named(ion, "Codrescu").status_code == 303


def known(c, names):
    """An application (a game) that knows its people by names of its own: account -> name."""
    lookups = c.app.state.nest._lookups
    lookups.setdefault("people.label", []).append(("game", names.get))
    lookups.setdefault("people.find", []).append(
        ("game", lambda who: next((k for k, v in names.items() if v.casefold() == who.strip().casefold()), None)))


def test_a_name_that_only_looks_different_is_the_same_name(strict):
    ion = member(strict, "Ion")
    member(strict, "Paznic", roles=("moderator",))
    member(strict, "Ștefan")
    old = member(strict, "Vechi")
    sessions.rename(strict.db, old.uid, "Ra\u200bdu  Ţepeş")  # one from before the rule, as it was written
    for bad, why in (("Paznic\ufe0f", "Alt cont"), ("Paz\u034fnic", "Alt cont"), ("Paznic\u3164", "Alt cont"),
                     ("Paz\u2800nic", "Alt cont"), ("P\u0430znic", "alfabet"), ("Paznic\u03bf", "alfabet"),
                     ("\u015etefan", "Alt cont"), ("S\u034f\u0327tefan", "Alt cont"), ("Radu Țepeș", "Alt cont"),
                     ("Ad\ufe0fministrator", "păstrat"), ("Ad\u034fmin", "păstrat")):
        r = named(ion, bad)
        assert r.status_code == 400 and why in r.text, ascii(bad)
    for good in ("Șerban Țîrlea", "Győző Kőrösi", "Иван Петров", "Γιώργος", "Ion-Vasile d'Argeș"):
        assert named(ion, good).status_code == 303 and name_of(ion) == good
    assert named(ion, "\u015eerban\ufe0f").status_code == 303 and name_of(ion) == "Șerban"  # kept as it reads
    with pytest.raises(ForumError, match="one alphabet"):
        community_name(strict, ion, "P\u0430znic")


def community_name(c, who, name):
    from nest_forum.web import take_name  # noqa: PLC0415

    return take_name(c.db, sessions.users_by_ids(c.db, [who.uid])[who.uid], name, nest=c.app.state.nest)


def test_no_one_takes_the_name_the_application_knows_another_by(strict):
    ana, ion = member(strict, "Ana"), member(strict, "Ion")
    names = {ana.uid: "Ilinca Munteanu", ion.uid: "Toma \u015eelaru"}
    known(strict, names)
    assert named(ana, "").status_code == 303  # she posts as her character
    r = named(ion, "ilinca  munteanu")
    assert r.status_code == 400 and "Alt cont" in r.text
    with pytest.raises(ForumError, match="already posts"):
        community_name(strict, ion, "Ilinca Munteanu")
    assert named(ana, "Toma Șelaru").status_code == 400  # with a cedilla there
    assert named(ion, "Toma Șelaru").status_code == 303 and named(ana, "Ilinca Munteanu").status_code == 303  # one's own
    new = TestClient(strict.app)
    names[ana.uid] = "Safta"
    r = new.post("/cont/register", headers=head(new), data={"email": "x@example.ro", "name": "Safta", "password": PASSWORD})
    assert r.status_code in (400, 404) and not sessions.find_user(strict.db, "x@example.ro")


def test_elsewhere_two_people_may_share_a_name(plain):
    ana, ion = member(plain, "Ana"), member(plain, "Ion")
    assert named(ion, "Ana").status_code == 303 and name_of(ion) == name_of(ana) == "Ana"
    assert named(ion, "Administrator").status_code == 303


# --- comments ------------------------------------------------------------------------------


def comment(c, body):
    from nest_comments import service  # noqa: PLC0415

    secret = c.app.state.nest.secret
    return c.post("/comentarii/post", headers={**head(c), "HX-Request": "true"}, data={
        "subject": "issues.issue:1", "sig": service.sign(secret, "issues.issue:1"),
        "stamp": service.stamp(secret), "body": body}).text


def test_a_member_s_comments_have_the_limit_a_site_sets_and_moderators_none(strict):
    ana, ion, mod = member(strict, "Ana"), member(strict, "Ion"), member(strict, "Paznic", roles=("moderator",))
    for i in range(2):
        assert "a fost publicat" in comment(ana, f"Cuvântul {i}.")
    assert "multe comentarii în ora aceasta" in comment(ana, "Încă unul.")
    assert "a fost publicat" in comment(ion, "Și eu, de la aceeași adresă.")  # by account, not by address
    for i in range(4):
        assert "a fost publicat" in comment(mod, f"Răspunsul {i}.")
    with strict.db.session() as s, s.begin():
        s.query(Comment).update({Comment.created_at: utcnow() - timedelta(hours=2)})
    assert "a fost publicat" in comment(ana, "După o oră.")


def test_by_default_a_member_has_none_and_the_application_may_keep_one_from_writing(plain):
    ana, ion = member(plain, "Ana"), member(plain, "Ion")
    for i in range(12):
        assert "a fost publicat" in comment(ana, f"Cuvântul {i}.")
    asked = []
    said = [None]
    plain.app.state.nest._lookups.setdefault("comments.may_write", []).append(
        ("game", lambda q: asked.append(q) or (said[0] if q["user_id"] == ana.uid else None)))
    assert "a fost publicat" in comment(ana, "Nimeni nu are nimic împotrivă.")
    assert asked[-1] == {"user_id": ana.uid, "subject": "issues.issue:1"}
    said[0] = ("A moderator has kept you from writing in the chat until {until}.", {"until": "12.12.2026 18:00"})
    assert "până la 12.12.2026 18:00" in comment(ana, "Cu gura închisă.")
    said[0] = False
    assert "Deocamdată nu poți scrie aici." in comment(ana, "Tot așa.")
    assert "a fost publicat" in comment(ion, "Celălalt scrie mai departe.")


def test_comments_sent_at_once_do_not_pass_the_limit_together(strict, monkeypatch):
    """Each has asked what there is to ask before any is kept: the limit is counted as it is kept."""
    from nest_comments import service  # noqa: PLC0415

    ana = member(strict, "Ana")
    together, asked = threading.Barrier(8), service.repeated

    def repeated(*a, **k):
        together.wait(timeout=20)
        return asked(*a, **k)

    monkeypatch.setattr(service, "repeated", repeated)
    said = []

    def send(i):
        c = TestClient(strict.app, cookies=dict(ana.cookies))
        said.append(comment(c, f"Cuvântul {i}."))

    threads = [threading.Thread(target=send, args=(i,)) for i in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert sum("a fost publicat" in x for x in said) == 2 and sum("multe comentarii" in x for x in said) == 6
    with strict.db.session() as s:
        assert s.scalar(select(func.count(Comment.id))) == 2


def test_several_workers_count_a_guest_s_and_a_member_s_comments_together(strict):
    """Each worker with its own way into the database: nothing in this process holds them apart."""
    from nest_comments import service  # noqa: PLC0415
    from nest_db import SqlDatabase  # noqa: PLC0415
    from sqlalchemy import create_engine  # noqa: PLC0415

    ana = member(strict, "Ana")
    for who, whose in ((ana.uid, ""), (None, "adresa")):
        workers = [SqlDatabase(create_engine(strict.db.engine().url, connect_args={"timeout": 30})) for _ in range(8)]
        start, kept, refused = threading.Barrier(8), [], []

        def send(i, who=who, whose=whose, workers=workers, start=start, kept=kept, refused=refused):
            start.wait(timeout=20)
            for n in range(3):
                try:
                    kept.append(service.add(workers[i], "issues.issue:1", f"{i} {n}", author_name="Cineva",
                                            user_id=who, address=whose, per_hour=5).id)
                except service.CommentError as e:
                    refused.append(str(e))

        threads = [threading.Thread(target=send, args=(i,)) for i in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        for w in workers:
            w.dispose()
        assert (len(kept), len(refused)) == (5, 19)


# --- those who moderate the forum ------------------------------------------------------------


def test_the_posts_of_those_who_moderate_are_marked_where_the_site_says_so(plain):
    from nest_forum import service  # noqa: PLC0415

    db, nest = plain.db, plain.app.state.nest
    ana, mod = member(plain, "Ana"), member(plain, "Paznic", roles=("moderator",))
    chief = member(plain, "Radu", roles=("admin",))
    other = member(plain, "Editor", roles=("editor",))
    live = []
    state = nest.module_state["forum"]
    publish = state["realtime"].publish
    state["realtime"] = SimpleNamespace(publish=lambda topic, event, html: live.append(html) or publish(topic, event, html))
    for scope in (None, "game/place:1"):
        b = service.ensure_board(db, f"Sfat {scope}", scope=scope)
        t, _p = service.start_topic(db, b, ana.uid, "Pod nou", "Se cere un pod.")
        for who in (mod, chief, other):
            service.reply(db, t.id, who.uid, "Se va face.")
        mark = '<small class="forum-staff">moderator</small>'
        nest.settings.set("forum.staff_mark", False)
        assert mark not in chief.get(f"/forum/t/{t.id}/x").text  # as before, unless the site says so
        nest.settings.set("forum.staff_mark", True)
        page = chief.get(f"/forum/t/{t.id}/x").text
        marked = [mark in li for li in page.split('<li id="post-')[1:]]
        assert marked == ([False, True, True, False] if scope is None else [False] * 4)
        chief.post(f"/forum/t/{t.id}/reply", headers=head(chief), data={"body": "Și drumul."})
        assert (mark in live[-1]) is (scope is None)  # a reply arriving live too


def test_the_mark_never_tells_who_plays_a_character(plain):
    """One who moderates chooses a name of the account's own before posting on a public board; an
    account no longer active has no mark."""
    from nest_forum import service  # noqa: PLC0415

    db, nest = plain.db, plain.app.state.nest
    mark = '<small class="forum-staff">moderator</small>'
    ana = member(plain, "Ana")
    # one with no name, one named as its character when it was made
    mods = [member(plain, who, roles=("moderator",)) for who in ("Paznic", "Straja")]
    sessions.rename(db, mods[0].uid, "")
    sessions.rename(db, mods[1].uid, "Toma Șelaru")
    known(plain, {mods[0].uid: "Ilinca Munteanu", mods[1].uid: "Toma Șelaru", ana.uid: "Ana"})
    b = service.ensure_board(db, "Taverna")
    inner = service.ensure_board(db, "Sfat", scope="game/place:1")
    t, _p = service.start_topic(db, b, ana.uid, "Pod nou", "Se cere un pod.")
    s, _p = service.start_topic(db, inner, ana.uid, "Pod nou", "Se cere un pod.")
    reply = lambda who, t=t, **data: who.post(  # noqa: E731
        f"/forum/t/{t.id}/reply", headers=head(who), data={"body": "Se va face.", **data}, follow_redirects=False)
    assert reply(mods[0]).status_code == reply(mods[1]).status_code == 303  # no mark here: as before
    nest.settings.set("forum.staff_mark", True)
    page = ana.get(f"/forum/t/{t.id}/x").text
    assert "Ilinca Munteanu" in page and mark not in page  # what was written before tells nothing either
    assert reply(ana).status_code == 303
    for mod, character, own in ((mods[0], "Ilinca Munteanu", "Paznic"), (mods[1], "Toma Șelaru", "Straja")):
        assert 'name="forum_name"' in mod.get(f"/forum/t/{t.id}/x").text
        assert reply(mod).status_code == 400
        assert reply(mod, forum_name=character.upper()).status_code == 400
        assert mod.post(f"/forum/api/t/{t.id}/reply", headers=head(mod), json={"body": "Da."}).status_code == 400
        assert reply(mod, s).status_code == 303  # among the characters: as its character, no mark
        assert reply(mod, forum_name=own).status_code == 303 and name_of(mod) == own
        assert reply(mod).status_code == 303
    assert ana.get(f"/forum/t/{t.id}/x").text.count(mark) == 6  # their posts, those of before too
    assert mark not in mods[0].get(f"/forum/t/{s.id}/x").text
    sessions.update_account(db, mods[0].uid, roles=["moderator"], active=False, by=ana.uid)
    assert ana.get(f"/forum/t/{t.id}/x").text.count(mark) == 3


# --- push ----------------------------------------------------------------------------------


def browser(endpoint="https://fcm.googleapis.com/fcm/send/a", p256dh=None):
    point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return {"endpoint": endpoint, "keys": {"p256dh": b64(p256dh or point), "auth": b64(b"0" * 16)}}


def test_only_an_address_a_message_can_reach_is_kept():
    assert store.valid(browser()) and store.valid(browser("https://fcm.googleapis.com:443/x"))
    for bad in ("https://fcm.googleapis.com:81/x", "https://fcm.googleapis.com:x/x", "http://fcm.googleapis.com/x",
                "https://fcm.googleapis.com.evil.example/x", "https://[::1/x"):
        assert store.valid(browser(bad)) is None, bad
    assert store.valid(browser(p256dh=b"\x04" + b"\x00" * 64)) is None  # not a point of the curve


def test_an_address_subscribes_so_many_new_browsers_an_hour_and_known_ones_freely(plain):
    from nest_push import web  # noqa: PLC0415

    web._new.clear()
    subs = [browser(f"https://fcm.googleapis.com/fcm/send/{i}") for i in range(4)]
    send = lambda sub: plain.post("/push/abonare", content=json.dumps(sub), headers=head(plain))  # noqa: E731
    assert [send(s).status_code for s in subs] == [200, 200, 200, 429]
    assert "dispozitive" in send(subs[3]).text
    assert send(subs[0]).status_code == 200  # renewed: not a new one
    with plain.db.session() as s:
        assert s.scalar(select(func.count(Subscription.id))) == 3


@pytest.fixture
def pushing(plain):
    """(the host a job is given, an address that waits for a notification)."""
    host = plain.app.state.nest.module_state["push"]["host"]
    key = store.key_of(host)

    def wait_for(name, service="fcm.googleapis.com", tries=0):
        endpoint = f"https://{service}/{name}"
        store.subscribe(plain.db, key, {"endpoint": endpoint, **browser()["keys"]})
        assert store.schedule(plain.db, key, endpoint, "x", store.now(), {"title": name}) == "ok"
        with plain.db.session() as s, s.begin():
            job = s.scalar(select(Job).where(Job.subscription_id == store.find(plain.db, endpoint)))
            job.tries = tries
        return endpoint

    return SimpleNamespace(ctx=SimpleNamespace(host=host), db=plain.db, wait_for=wait_for)


def test_addresses_that_do_not_answer_hold_up_no_other(pushing, monkeypatch):
    dead = [pushing.wait_for(f"dead{i}") for i in range(7)]
    alive = pushing.wait_for("alive")
    together = threading.Barrier(8)  # all eight on their way at once, else this breaks

    def post(endpoint, _body, _headers):
        together.wait(timeout=10)
        return 0 if "dead" in endpoint else 201

    assert jobs.send(pushing.ctx, post) == "1 sent, 0 moved, 0 dropped, 7 failed"
    assert store.find(pushing.db, alive) and all(store.find(pushing.db, d) for d in dead)  # tried again later
    monkeypatch.setattr(jobs, "BUDGET", -1.0)
    pushing.wait_for("later")
    assert jobs.send(pushing.ctx, lambda *a: pytest.fail("sent")).startswith("0 sent")  # the run's time is over


def test_an_address_never_answering_is_forgotten_unless_its_service_is_down(pushing):
    last = jobs.TRIES - 1
    dead = pushing.wait_for("dead", tries=last)
    fox = pushing.wait_for("fox", service="updates.push.services.mozilla.com", tries=last)
    alive = pushing.wait_for("alive")
    jobs.send(pushing.ctx, lambda endpoint, *_: 201 if "alive" in endpoint else 0)
    assert store.find(pushing.db, dead) is None and store.find(pushing.db, alive)
    assert store.find(pushing.db, fox)  # no one of that service answered: the service is down, not the browser
    with pushing.db.session() as s:
        assert s.scalar(select(func.count(Job.id))) == 0  # the notifications given up all the same


def test_keys_no_message_can_be_sealed_with_do_not_stop_the_run(pushing):
    """One kept before its keys were checked: forgotten, the others told."""
    host, db = pushing.ctx.host, pushing.db
    endpoint = "https://fcm.googleapis.com/bad"
    store.subscribe(db, store.key_of(host), {"endpoint": endpoint, **browser(p256dh=b"\x04" + b"\x00" * 64)["keys"]})
    store.schedule(db, store.key_of(host), endpoint, "x", store.now() - timedelta(minutes=5), {"title": "bad"})
    pushing.wait_for("alive")
    assert jobs.send(pushing.ctx, lambda *a: 201).startswith("1 sent")
    assert store.find(db, endpoint) is None


def test_a_member_s_forum_notices_go_to_their_latest_browsers(plain):
    for i in range(notify.ENDPOINTS_MOST):
        notify.add_endpoint(plain.db, 7, f"https://push.example/{i}")
    notify.add_endpoint(plain.db, 7, "https://push.example/0")  # the oldest, still used
    notify.add_endpoint(plain.db, 7, "https://push.example/new")
    kept = notify.endpoints(plain.db, 7)
    assert len(kept) == notify.ENDPOINTS_MOST and "https://push.example/1" not in kept
    assert {"https://push.example/0", "https://push.example/new"} <= set(kept)


# --- blocks in the chat --------------------------------------------------------------------


def test_a_blocked_speaker_is_not_heard_live_nor_in_the_list_of_talks(plain):
    ana, ion = member(plain, "Ana"), member(plain, "Ion")
    a, i = f"u{ana.uid}", f"u{ion.uid}"
    talk = f"site.talk.{a}.{i}"
    say = lambda c, body: c.post(f"/taifas/{talk}", json={"body": body}, headers=head(c))  # noqa: E731
    heard = []
    realtime = plain.app.state.nest.module_state["chat"]["realtime"]
    publish = realtime.publish
    realtime_publish = lambda topic, *a, **k: heard.append(topic) or publish(topic, *a, **k)  # noqa: E731
    plain.app.state.nest.module_state["chat"]["realtime"] = SimpleNamespace(publish=realtime_publish)
    assert say(ion, "Bună ziua.").status_code == 200 and f"chat.inbox.{a}" in heard
    say(ana, "Lasă-mă în pace.")
    ana.post("/taifas/block", json={"speaker": i}, headers=head(ana))
    assert chat.blocked_by(plain.db, i, [ana.uid, ion.uid]) == [ana.uid] and chat.blocked_by(plain.db, a, [ion.uid]) == []
    heard.clear()
    assert say(ion, "Ba nu te las.").status_code == 200  # he is not told
    assert heard == [f"chat.inbox.{i}"]
    (t,) = chat.talks(plain.db, [a], user_id=ana.uid)
    assert t["blocked"] and t["unread"] == 0 and t["last"]["body"] == "Lasă-mă în pace."
    assert chat.talks(plain.db, [a])[0]["last"]["body"] == "Ba nu te las."  # with no reader named: as before
    got = ana.get(f"/taifas/{talk}/messages").json()
    assert got["blocked"] == [i] and [m["body"] for m in got["messages"]] == ["Lasă-mă în pace."]
    ana.post("/taifas/block", json={"speaker": i, "on": False}, headers=head(ana))  # taken back
    heard.clear()
    say(ion, "Iertare.")
    assert f"chat.inbox.{a}" in heard and chat.blocked_by(plain.db, i, [ana.uid]) == []
    (t,) = chat.talks(plain.db, [a], user_id=ana.uid)
    assert not t["blocked"] and t["last"]["body"] == "Iertare."


@pytest.mark.parametrize("road", ["page", "data", "topics", "talk"])
def test_posts_sent_at_once_do_not_pass_the_limit_of_a_minute(plain, monkeypatch, road):
    """All eight have been told that they may before any is written: the count that holds is the one made as it is written."""
    from nest_forum import service, talk  # noqa: PLC0415
    from nest_forum.models import Post, Topic  # noqa: PLC0415

    ana, mod = member(plain, "Ana"), member(plain, "Mara", roles=("moderator",))
    board = service.ensure_board(plain.db, "Piața")
    topic, _p = service.start_topic(plain.db, board, mod.uid, "Târgul", "Vorbe.")
    together, asked, said = threading.Barrier(8), service.not_too_many, []

    def not_too_many(*a, **k):
        asked(*a, **k)
        together.wait(timeout=20)

    monkeypatch.setattr(service, "not_too_many", not_too_many)

    def send(i):
        c = TestClient(plain.app, cookies=dict(ana.cookies))
        words, token = f"Cuvântul {i}.", {"X-CSRF-Token": ana.cookies["nest_csrf"]}
        if road == "page":
            r = c.post(f"/forum/t/{topic.id}/reply", data={"body": words}, headers=token, follow_redirects=False)
            said.append(r.status_code == 303)
        elif road == "data":
            said.append(c.post(f"/forum/api/t/{topic.id}/reply", json={"body": words}, headers=token).status_code == 200)
        elif road == "topics":
            said.append(c.post(f"/forum/{board.slug}/new", data={"title": words, "body": words}, headers=token, follow_redirects=False).status_code == 303)
        else:
            said.append(talked(words))

    def talked(words):
        request = SimpleNamespace(app=plain.app, state=SimpleNamespace(), headers={}, url=SimpleNamespace(path="/"))
        user = SimpleNamespace(id=ana.uid, name="Ana", roles=())
        monkeypatch.setattr(talk.web, "needs_name", lambda *a: False)
        monkeypatch.setattr(talk.web, "_not_muted", lambda *a: None)
        monkeypatch.setattr(talk.web, "tell", lambda *a, **k: None)
        monkeypatch.setattr(talk.web, "_body", lambda _r, body: body)
        try:
            talk.say(request, topic.id, user, words)
        except ForumError as e:
            assert e.message.startswith("Slow down")
            return False
        return True

    threads = [threading.Thread(target=send, args=(i,)) for i in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert sorted(said) == [False] * 3 + [True] * 5
    with plain.db.session() as s:
        assert s.scalar(select(func.count(Post.id)).where(Post.author_id == ana.uid)) == 5
        assert s.scalar(select(func.count(Topic.id))) == (6 if road == "topics" else 1)
        assert s.scalar(select(Topic.posts).where(Topic.id == topic.id)) == (1 if road == "topics" else 6)
