"""The contact form: a visitor's message kept for the admins, robots turned away."""

import re
import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user
from nest_contact import service

from nest import create_app

PASSWORD = "correct horse battery"
APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: Satul, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - name: contact
    route: /contact
    config: {min_seconds: 0, per_hour: 2}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app) as c:
        c.nest, c.db = app.state.nest, app.state.nest.bindings.get("nest.db")
        yield c


def fields(page: str) -> dict[str, str]:
    return dict(re.findall(r'name="(csrf_token|stamp)" value="([^"]*)"', page))


def send(c, about="", **values):
    page = c.get(f"/contact/?despre={about}").text
    data = {**fields(page), "name": "Ana", "email": "ana@example.ro", "topic": "correction",
            "about": about, "body": "Biserica din Feldru e din 1783, nu din 1790.", **values}
    return c.post("/contact/", data=data, follow_redirects=False)


def test_a_message_is_kept_for_the_admins(site):
    page = site.get("/contact/?despre=/localitati/feldru/").text
    assert "Scrieți-ne" in page and "/localitati/feldru/" in page and 'name="website"' in page
    r = send(site, about="/localitati/feldru/")
    assert r.status_code == 303 and r.headers["location"].endswith("/contact/?trimis=1")
    assert "Mulțumim" in site.get(r.headers["location"]).text
    (m,) = service.listing(site.db)
    assert m.name == "Ana" and m.about == "/localitati/feldru/" and m.topic == "correction" and m.status == "new"
    assert re.fullmatch("[0-9a-f]{64}", m.address)  # the address kept only as a keyed hash
    told = [x for answer in site.nest.gather("agent.attention") for x in (answer or []) if x["key"] == "contact.new"]
    assert told and told[0]["count"] == 1  # the keeper hears of it


def test_robots_and_floods_are_turned_away(site):
    assert send(site, website="http://spam.example").status_code == 303  # the honeypot: a quiet thank-you
    assert service.listing(site.db) == []
    assert send(site, body="hi").status_code == 400  # too short
    links = " ".join(f"http://x{i}.example" for i in range(5))
    assert "Prea multe linkuri" in send(site, body=f"Vedeți {links} aici, vă rog.").text
    assert "nu pare corectă" in send(site, email="nu-e-email").text
    assert send(site, about="//evil.example/").status_code == 303  # an outside address: not kept as its page
    assert service.listing(site.db)[0].about == ""
    send(site, body="Al doilea mesaj, cu altceva de spus.")
    assert "Prea multe mesaje" in send(site, body="Al treilea mesaj, unul de prea mult.").text  # 2 an hour
    before = len(service.listing(site.db, status=""))
    send(site, body="Biserica din Feldru e din 1783, nu din 1790.")  # sent again: kept once
    assert len(service.listing(site.db, status="")) == before
    page = site.get("/contact/").text
    bad = site.post("/contact/", data={**fields(page), "stamp": "1.nope", "body": "Un mesaj fără o ștampilă bună."})
    assert bad.status_code == 400  # a stamp not ours


def test_an_address_is_one_address_and_nothing_else(site, monkeypatch):
    """What would be a name, a list, a header, or a hidden copy in the answer's link, is no address."""
    for bad in ("Team <evil@example.ro>", "Team<evil@example.ro>", "a,b@example.ro", "a;b@example.ro", '"a"@example.ro', "a:b@example.ro",
                "a\x00b@example.ro", "a\u202eb@example.ro", "a\u200bb@example.ro", "a@b@example.ro", "a@example.ro\nBcc: x@example.ro",
                "a@example", "a@.ro", "a@exa/mple.ro"):  # fmt: skip
        assert send(site, email=bad).status_code == 400, bad
    assert not service.is_email("a\ud800@example.ro") and service.is_email("ana.maria+sat@posta.example.ro")
    assert service.listing(site.db) == []
    assert send(site, email="x?bcc=evil%40evil.example&a=@example.ro").status_code == 303  # odd, but one address
    (m,) = service.listing(site.db)
    create_user(site.db, "root@example.ro", PASSWORD, roles=("admin",))
    site.post("/cont/login", data={"csrf_token": site.cookies["nest_csrf"], "email": "root@example.ro", "password": PASSWORD})
    (link,) = re.findall(r'href="mailto:([^"]*)"', site.get(f"/admin/contact/{m.id}").text)
    assert link.startswith("x%3Fbcc%3Devil%2540evil.example%26a%3D@example.ro?subject=") and link.count("?") == 1


def test_odd_stamps_and_numbers_are_refused_not_errors(site):
    for bad in ("9" * 5000 + ".aa", "\u00b2.aa", "\u0663.aa", "1.\u0103", ".", ""):
        assert send(site, stamp=bad).status_code == 400
    create_user(site.db, "root@example.ro", PASSWORD, roles=("admin",))
    site.post("/cont/login", data={"csrf_token": site.cookies["nest_csrf"], "email": "root@example.ro", "password": PASSWORD})
    data = {"csrf_token": site.cookies["nest_csrf"], "status": "delete", "do": "reject"}
    for n in (0, 2**31, 2**63, 10**40):
        assert site.get(f"/admin/contact/{n}").status_code == 404
        assert site.get(f"/admin/contact/{n}/photos/{n}").status_code == 404
        for path in (f"{n}/status", f"{n}/photos/1", f"1/photos/{n}"):
            assert site.post(f"/admin/contact/{path}", data=data).status_code == 404


def test_a_home_s_network_is_one_place():
    def place(address):
        return service.address_hash("secret", address)

    assert place("2001:db8:1:2::1") == place("2001:db8:1:2:ffff::9") != place("2001:db8:1:3::1")
    assert place("192.0.2.1") != place("192.0.2.2") and place("::ffff:192.0.2.1") != place("::ffff:192.0.2.2")
    assert place("testclient") and place("")


def test_the_admins_read_archive_and_delete(site):
    send(site, body="Satul Nepos are o moară veche pe pârâu, la capătul satului.")
    create_user(site.db, "root@example.ro", PASSWORD, roles=("admin",))
    site.get("/healthz")
    site.post("/cont/login", data={"csrf_token": site.cookies["nest_csrf"], "email": "root@example.ro", "password": PASSWORD})
    inbox = site.get("/admin/contact/").text
    assert "moară veche" in inbox and "Noi (1)" in inbox
    (m,) = service.listing(site.db)
    page = site.get(f"/admin/contact/{m.id}").text
    assert "mailto:ana@example.ro" in page and service.one(site.db, m.id).status == "read"  # opened: read
    site.post(f"/admin/contact/{m.id}/status", data={"csrf_token": site.cookies["nest_csrf"], "status": "archived"})
    assert service.one(site.db, m.id).status == "archived"
    site.post(f"/admin/contact/{m.id}/status", data={"csrf_token": site.cookies["nest_csrf"], "status": "delete"})
    assert service.one(site.db, m.id) is None


def test_old_messages_are_forgotten(site):
    from datetime import timedelta  # noqa: PLC0415

    from nest_contact.models import Message, utcnow  # noqa: PLC0415

    send(site)
    assert service.forget_addresses(site.db) == 0  # it still counts for the hour's limit
    with site.db.session() as s, s.begin():
        s.query(Message).update({Message.created_at: utcnow() - timedelta(days=400)})
    assert service.forget_addresses(site.db) == 1 and service.listing(site.db)[0].address == ""
    assert service.forget_old(site.db, 365) == 1 and service.listing(site.db, status="") == []


# --- photos sent with a message ------------------------------------------------------------

PHOTO_APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: Satul, port: 8000, theme: base, languages: [ro, en]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: media, route: /media}
  - {name: gallery, route: /galerii}
  - name: contact
    route: /contact
    config: {min_seconds: 0, per_hour: 5, photos: 2, photo_max_mb: 1}
bind:
  nest.db: {providers: [db-sqlite]}
  nest.storage: {providers: [storage-local]}
"""


def phone_photo(size=(3000, 400)) -> bytes:
    """A JPEG as a phone writes it: the place it was taken and the camera in it."""
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    img = Image.new("RGB", size, "blue")
    exif = Image.Exif()
    exif[0x0110] = "PhoneCam 12"
    exif[0x8825] = {1: "N", 2: (47.0, 10.0, 27.0), 3: "E", 4: (24.0, 30.0, 4.5)}
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif.tobytes())
    return out.getvalue()


@pytest.fixture
def photos_site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(PHOTO_APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app) as c:
        c.nest, c.db = app.state.nest, app.state.nest.bindings.get("nest.db")
        c.storage = app.state.nest.bindings.get("nest.storage")
        yield c


def send_photos(c, files, consent=True, about="/localitati/feldru/", body="Biserica veche din Feldru, iarna."):
    page = c.get(f"/contact/?despre={about}").text
    assert 'enctype="multipart/form-data"' in page and 'name="photos"' in page
    data = {**fields(page), "name": "Ana Pop", "topic": "story", "about": about, "body": body}
    if consent:
        data["consent"] = "1"
    return c.post("/contact/", data=data, files=[("photos", f) for f in files], follow_redirects=False)


def admin_login(c):
    create_user(c.db, "root@example.ro", PASSWORD, roles=("admin",))
    c.get("/healthz")
    c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": "root@example.ro", "password": PASSWORD})


def test_a_photo_is_cleaned_kept_privately_and_published_into_the_pages_gallery(photos_site):
    import io  # noqa: PLC0415

    from nest_contact import photos  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    c = photos_site
    r = send_photos(c, [("iarna.jpg", phone_photo(), "image/jpeg")])
    assert r.status_code == 303
    (m,) = service.listing(c.db)
    assert m.consent
    (p,) = photos.of_message(c.db, m.id)
    assert p.status == "pending" and p.key.startswith("private/contact/") and "iarna" not in p.key
    with c.storage.open(p.key) as f, Image.open(f) as img:
        assert dict(img.getexif()) == {} and img.size == (2560, 341)  # no place, no camera; made smaller
    assert c.get(f"/media/{p.key}").status_code == 404  # never public while it waits
    assert c.get(f"/media/{p.key}?w=320").status_code == 404
    assert c.get(f"/media/%20{p.key}").status_code == 404
    stranger = c.get(f"/admin/contact/{m.id}/photos/{p.id}", follow_redirects=False)
    assert stranger.status_code in (401, 403, 303) and not stranger.content.startswith(b"\xff\xd8")  # not to visitors
    told = [x for a in c.nest.gather("agent.attention") for x in (a or []) if x["key"] == "contact.photos"]
    assert told and told[0]["count"] == 1
    admin_login(c)
    shown = c.get(f"/admin/contact/{m.id}/photos/{p.id}")
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/jpeg"
    assert "no-store" in shown.headers["cache-control"] and shown.headers["x-content-type-options"] == "nosniff"
    page = c.get(f"/admin/contact/{m.id}").text
    assert "Publică" in page and 'value="Ana Pop"' in page and 'value="Feldru"' in page
    r = c.post(
        f"/admin/contact/{m.id}/photos/{p.id}",
        data={"csrf_token": c.cookies["nest_csrf"], "do": "publish", "gallery": "page", "title": "Feldru",
              "caption": "Biserica, iarna", "alt": "O biserică de lemn în zăpadă", "credit": "Ana Pop"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    (p,) = photos.of_message(c.db, m.id)
    assert p.status == "published" and p.key == "" and p.published_key.startswith("uploads/")
    assert c.storage.stat(p.published_key) is not None and not list(c.storage.keys("private/"))
    found = c.nest.lookup("gallery.of_page", "/localitati/feldru/")
    assert found["title"] == "Feldru" and found["url"] == "/galerii/feldru/"
    assert found["photos"][0]["credit"] == "Ana Pop" and found["photos"][0]["alt"] == "O biserică de lemn în zăpadă"
    gallery = c.get("/galerii/feldru/").text
    assert "Foto: Ana Pop" in gallery and "w=320" in gallery
    assert c.get(f"/media/{p.published_key}?w=640").headers["content-type"] == "image/webp"
    assert "Feldru" in c.get("/galerii/fotografii-vizitatori/").text  # the album, made the first time
    with c.storage.open(p.published_key) as f, Image.open(io.BytesIO(f.read())) as img:
        assert dict(img.getexif()) == {}


def test_photos_that_are_not_photos_or_too_many_are_refused(photos_site):
    from nest_contact import photos  # noqa: PLC0415

    c = photos_site
    html = b"\xff\xd8\xff<html><script>alert(1)</script></html>"
    assert send_photos(c, [("x.jpg", html, "image/jpeg")]).status_code == 400
    assert send_photos(c, [("x.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml")]).status_code == 400
    big = b"\xff\xd8\xff" + b"0" * (2 * 2**20)
    assert "cel mult 1 MB" in send_photos(c, [("big.jpg", big, "image/jpeg")]).text
    tiny = phone_photo((50, 50))
    assert "prea mică" in send_photos(c, [("t.jpg", tiny, "image/jpeg")]).text
    three = [(f"{i}.jpg", phone_photo((400, 300)), "image/jpeg") for i in range(3)]
    assert "Cel mult 2 fotografii" in send_photos(c, three).text
    assert service.listing(c.db, status="") == [] and not list(c.storage.keys("private/"))
    assert photos.pending_count(c.db) == 0


def test_without_consent_a_photo_is_only_seen_and_goes_with_its_message(photos_site):
    from nest_contact import photos  # noqa: PLC0415

    c = photos_site
    send_photos(c, [("a.jpg", phone_photo((400, 300)), "image/jpeg")], consent=False)
    (m,) = service.listing(c.db)
    (p,) = photos.of_message(c.db, m.id)
    assert not m.consent
    admin_login(c)
    page = c.get(f"/admin/contact/{m.id}").text
    assert "Publică" not in page and "doar pentru noi" in page
    r = c.post(f"/admin/contact/{m.id}/photos/{p.id}",
               data={"csrf_token": c.cookies["nest_csrf"], "do": "publish", "gallery": "page"})
    assert r.status_code == 400 and photos.of_message(c.db, m.id)[0].status == "pending"
    key = p.key
    c.post(f"/admin/contact/{m.id}/status", data={"csrf_token": c.cookies["nest_csrf"], "status": "delete"})
    assert c.storage.stat(key) is None and photos.of_message(c.db, m.id) == []


def test_a_rejected_photo_is_deleted(photos_site):
    from nest_contact import photos  # noqa: PLC0415

    c = photos_site
    send_photos(c, [("a.jpg", phone_photo((400, 300)), "image/jpeg")])
    (m,) = service.listing(c.db)
    (p,) = photos.of_message(c.db, m.id)
    admin_login(c)
    assert "Fotografii în așteptare (1)" in c.get("/admin/contact/?status=photos").text
    c.post(f"/admin/contact/{m.id}/photos/{p.id}", data={"csrf_token": c.cookies["nest_csrf"], "do": "reject"})
    assert c.storage.stat(p.key) is None and photos.of_message(c.db, m.id)[0].status == "rejected"


def test_a_form_without_storage_takes_no_photos(site):
    page = site.get("/contact/").text
    assert 'name="photos"' not in page and "multipart" not in page


def test_a_message_is_also_mailed_to_the_address_set_which_no_page_shows(tmp_path, monkeypatch):
    """forward_to: each new message mailed there (one mail; Reply-To the writer's email), kept
    all the same; the address never in the form's page. Without mail said, nothing is sent."""
    from nest import mail

    sent = []
    monkeypatch.setattr(mail, "send", lambda to, subject, text, reply_to=None, *, environ=None: sent.append(
        (to, subject, text, reply_to)) or True)
    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(
        textwrap.dedent(APP).replace("per_hour: 2}", "per_hour: 5, forward_to: secret-inbox@example.org}"),
        encoding="utf-8",
    )
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "ws"), "NEST_SMTP_URL": "smtp://mail.example.org",
           "NEST_MAIL_FROM": "Satul <site@example.org>"}
    with TestClient(create_app(root, environ=env)) as c:
        for path in ("/contact/", "/contact/?despre=/localitati/feldru/", "/contact/?trimis=1", "/en/contact/"):
            assert "secret-inbox" not in c.get(path).text
        assert send(c, about="/localitati/feldru/").status_code == 303
        assert len(sent) == 1
        to, subject, text, reply_to = sent[0]
        assert to == "secret-inbox@example.org" and reply_to == "ana@example.ro"
        assert subject == "[Satul] Contact: O corectură"
        assert "Biserica din Feldru e din 1783" in text and "/localitati/feldru/" in text and "/admin/contact/" in text
        assert send(c).status_code == 303 and len(sent) == 1  # the same sent again: kept once, mailed once
        assert send(c, email="", body="O fotografie veche a morii din Feldru.").status_code == 303
        assert len(sent) == 2 and sent[1][3] is None  # no email: no Reply-To
        assert len(service.listing(c.app.state.nest.bindings.get("nest.db"))) == 2  # kept as before
    sent.clear()
    del env["NEST_SMTP_URL"]  # no mail server said: kept, not mailed
    env["NEST_APP_WORKSPACE"] = str(tmp_path / "ws2")
    with TestClient(create_app(root, environ=env)) as c:
        assert send(c).status_code == 303 and sent == []


# --- several teams, a subject each -------------------------------------------------------------

CLUBS = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: The clubs, port: 8000, theme: base, languages: [en, ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont, config: {grants: "moderator: contact.manage"}}
  - name: contact
    route: /contact
    config:
      min_seconds: 0
      per_hour: 20
      keep_days: 90
      topics: "site = The site; chess = Chess club; go = Go club; data = My data"
      topic_scopes: "chess = club:chess; go = club:go"
      topic_addresses: "chess = chess@example.org"
      private_topics: data
      member_name: true
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def clubs(tmp_path):
    root = tmp_path / "clubs"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(CLUBS), encoding="utf-8")
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "ws"), "NEST_SITE__CONTACT__FORWARD_TO": "all@example.org",
           "NEST_SMTP_URL": "smtp://mail.example.org", "NEST_MAIL_FROM": "Site <site@example.org>"}  # fmt: skip
    app = create_app(root, environ=env)
    with TestClient(app) as c:
        c.nest, c.db = app.state.nest, app.state.nest.bindings.get("nest.db")
        yield c


def signed_in(site, email, roles=(), scope="", name=""):
    from nest_auth.permissions import grant  # noqa: PLC0415

    user = create_user(site.db, email, PASSWORD, name=name, roles=() if scope else roles)
    if scope:
        for role in roles:
            grant(site.db, user.id, role, scope)
    c = TestClient(site.app)
    c.db, c.id = site.db, user.id
    c.get("/healthz")
    sent = c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": email, "password": PASSWORD}, follow_redirects=False)
    assert sent.status_code == 303
    return c


def test_each_subject_to_its_own_team(clubs, monkeypatch):
    from nest import mail  # noqa: PLC0415

    mailed = []
    monkeypatch.setattr(mail, "send", lambda to, subject, text, **_: mailed.append((to, subject)) or True)
    for topic in ("site", "chess", "go", "data"):
        assert send(clubs, topic=topic, body=f"A word about the subject {topic}.").status_code == 303
    assert [to for to, _ in mailed] == ["all@example.org", "chess@example.org", "all@example.org", "all@example.org"]
    ids = {m.topic: m.id for m in service.listing(clubs.db)}

    def reads(c):
        page = c.get("/admin/contact/").text
        listed = {t for t in ids if f"the subject {t}." in page}
        opened = {t for t, n in ids.items() if c.get(f"/admin/contact/{n}").status_code == 200}
        assert listed == opened
        return listed

    chess = signed_in(clubs, "chess@example.ro", ["moderator"], "club:chess")
    assert "New (1)" in chess.get("/admin/contact/").text  # counted as they read them
    assert reads(chess) == {"chess"}
    data = {"csrf_token": chess.cookies["nest_csrf"], "status": "archived"}
    assert chess.post(f"/admin/contact/{ids['go']}/status", data=data).status_code == 404
    assert chess.post(f"/admin/contact/{ids['chess']}/status", data=data, follow_redirects=False).status_code == 303
    from nest_auth.audit import entries  # noqa: PLC0415

    assert [(e.action, e.scope) for e in entries(clubs.db, action="contact.")] == [("contact.status", "club:chess")]
    with clubs.db.session() as s, s.begin():  # as new again
        s.query(service.Message).update({"status": "new"})
    assert reads(signed_in(clubs, "keeper@example.ro", ["moderator"])) == {"site", "chess", "go"}
    with clubs.db.session() as s, s.begin():
        s.query(service.Message).update({"status": "new"})
    assert reads(signed_in(clubs, "owner@example.ro", ["admin"])) == set(ids)
    other = signed_in(clubs, "other@example.ro", ["moderator"], "club:bridge")  # a part no subject is of
    assert other.get("/admin/contact/").status_code == 403


def test_a_member_signs_only_if_they_say_so(clubs):
    from nest_contact import erase  # noqa: PLC0415

    ana = signed_in(clubs, "ana@example.ro", name="Ana B.")
    page = ana.get("/contact/?topic=data").text
    assert "my name here, Ana B." in page and '<option value="data" selected>' in page and "after 90 days" in page
    assert "my name here" not in clubs.get("/contact/").text
    send(ana, name="", body="A question without a name.")
    send(ana, name="Somebody else", sign="1", body="A question with my name.")
    send(clubs, name="Ana B.", sign="1", body="A visitor who says a name.")
    said = {m.body: (m.name, m.user_id) for m in service.listing(clubs.db)}
    assert said == {"A question without a name.": ("", None), "A question with my name.": ("Ana B.", ana.id),
                    "A visitor who says a name.": ("Ana B.", None)}  # fmt: skip
    (given,) = [x for x in clubs.nest.gather("account.export", ana.id) if x and "messages" in x]
    assert [m["message"] for m in given["messages"]] == ["A question with my name."]

    class Request:
        app = clubs.app

    assert erase(Request, ana.id) == 1 and len(service.listing(clubs.db)) == 2
    nobody = signed_in(clubs, "bob@example.ro")  # no name of their own: their email is not offered
    assert "bob@example.ro" not in nobody.get("/contact/").text


def test_the_mail_says_whose_name_it_is(clubs, monkeypatch):
    from nest import mail  # noqa: PLC0415

    mailed = []
    monkeypatch.setattr(mail, "send", lambda to, subject, text, **_: mailed.append(text) or True)
    ana = signed_in(clubs, "ana@example.ro", name="Ana B.")
    send(ana, sign="1", body="A question with my name.")
    send(clubs, name="Ana B.", body="Signed with their account. A visitor who says a name.")
    assert [text.split("\n")[1] for text in mailed] == ["Signed with their account.", "The name is as they typed it, with no account."]


def test_what_is_said_of_subjects_that_are_not_there():
    from nest_contact import subjects  # noqa: PLC0415

    said = {"topics": "a = A", "topic_addresses": "a = nowhere; b = b@example.org", "private_topics": "c"}
    assert [p["key"] for _, p in subjects.problems(said)] == ["b", "c", "a"]
    assert subjects.problems({"topics": "a = A", "topic_addresses": "a = ; "}) == []


def test_a_form_sent_too_soon_is_not_begun_anew(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP).replace("min_seconds: 0", "min_seconds: 60"), encoding="utf-8")
    with TestClient(create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})) as c:
        shown = service.stamp(c.app.state.nest.secret, __import__("time").time() - 50)
        again = send(c, stamp=shown)
        assert again.status_code == 400 and fields(again.text)["stamp"] == shown
        assert fields(send(c, stamp="1.no").text)["stamp"] != "1.no"
