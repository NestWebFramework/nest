"""Accounts without email or password (the keys module): a new account and its key, the key
bringing the character back on another browser (typed, or the link pasted), a new key
downloaded from the account, the other devices signed out, passkeys, the day's limits, the
accounts that go."""

import re
import textwrap
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from nest import create_app

APP = """
module: {name: game, id: test.app.game, type: application, version: 0.1.0}
application: {title: Joc, port: 8000, theme: base, languages: [ro]}
modules:
  - {name: auth, route: /cont, core: true}
  - name: keys
    route: /intrare
    config: {play: /joc, after: /joc, new_accounts_per_day: 3}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app) as c:
        c.app_ = app
        c.db = app.state.nest.bindings.get("nest.db")
        yield c


def browser(game):
    """Another browser on the same site: its own cookies."""
    other = TestClient(game.app_)
    other.__enter__()
    return other


def post(c, path, **data):
    c.get("/healthz")
    token = c.cookies.get("nest_csrf")
    return c.post(path, data={"csrf_token": token, **data}, follow_redirects=False)


def signed_in(c) -> bool:
    return c.get("/intrare/", follow_redirects=False).headers.get("location", "").endswith("/cont")


def test_a_new_account_its_key_and_coming_back_on_another_browser(game):
    page = game.get("/intrare/").text
    assert "Începe jocul" in page and "Am deja un personaj" in page and 'href="/joc"' in page
    assert "sau cheia personajului: lipește-i linkul" in page  # the key's field, right there
    made = post(game, "/intrare/nou", nume="Ion")
    assert made.status_code == 200 and "nest_session" in made.headers.get("set-cookie", "")
    code = re.search(r"data-key-code>([a-z2-9-]{24})<", made.text).group(1)
    assert f"/intrare/cheie#{code}" in made.text  # the code only after #
    assert signed_in(game)
    assert 'class="keys-qr-code"' in made.text  # the key's QR code, shown with it
    assert made.headers["cache-control"] == "no-store"
    assert "Cheia personajului: încă nepăstrată" in game.get("/intrare/cont").text
    other = browser(game)
    assert not signed_in(other)
    wrong = post(other, "/intrare/cheie", cod="aaaa-bbbb-cccc-dddd-eeee")
    assert wrong.status_code == 400 and "nu deschide niciun personaj" in wrong.text
    back = post(other, "/intrare/cheie", cod=code.upper().replace("-", " "))  # as typed
    assert back.status_code == 303 and back.headers["location"] == "/joc" and signed_in(other)
    pasted = browser(game)  # the whole link pasted in the field
    assert (
        post(pasted, "/intrare/cheie", cod=f"http://testserver/intrare/cheie#{code}").status_code
        == 303
    )
    # no password: the email form never opens it
    from nest_auth.sessions import authenticate

    assert authenticate(game.db, "", "") is None


def test_a_new_key_from_the_account_and_the_other_devices_signed_out(game):
    made = post(game, "/intrare/nou")
    old = re.search(r"data-key-code>([a-z2-9-]{24})<", made.text).group(1)
    other = browser(game)
    post(other, "/intrare/cheie", cod=old)
    game.get("/healthz")
    fresh = game.post(
        "/intrare/cheie/noua.json", headers={"X-CSRF-Token": game.cookies["nest_csrf"]}
    ).json()
    assert re.fullmatch(r"[a-z2-9]{4}(-[a-z2-9]{4}){4}", fresh["code"]) and fresh["code"] != old
    assert fresh["link"].endswith(f"/intrare/cheie#{fresh['code']}")
    assert fresh["qr"].startswith("<svg") and "</svg>" in fresh["qr"]  # the link as a QR code
    # made is not kept: only once its player says so (or copied, sent or downloaded it)
    assert "Cheia personajului: încă nepăstrată" in game.get("/intrare/cont").text
    kept = game.post("/intrare/cheie/salvata.json", headers={"X-CSRF-Token": game.cookies["nest_csrf"]})
    assert kept.json() == {"ok": True}
    assert "Cheia personajului: păstrată" in game.get("/intrare/cont").text
    third = browser(game)
    assert post(third, "/intrare/cheie", cod=old).status_code == 400  # the old one: no more
    assert post(third, "/intrare/cheie", cod=fresh["code"]).status_code == 303
    out = post(game, "/intrare/dispozitive/iesire-toate")
    assert out.headers["location"].endswith("/cont?iesit=1")
    assert signed_in(game) and not signed_in(other) and not signed_in(third)
    assert "Toate celelalte dispozitive au ieșit din cont" in game.get("/intrare/cont?iesit=1").text


def ask(c, path):
    c.get("/healthz")
    return c.post(path, headers={"X-CSRF-Token": c.cookies["nest_csrf"]})


def test_a_new_key_offers_to_sign_the_other_devices_out_and_does_it_only_when_asked(game):
    page = post(game, "/intrare/nou").text
    assert "data-key-others" not in page  # the account's very first page: nothing to sign out
    first = re.search(r"data-key-code>([a-z2-9-]{24})<", page).group(1)
    key = ask(game, "/intrare/cheie/noua.json").json()  # the first its player makes: nobody used the one before
    assert key["others"] == 0 and first != key["code"]
    phone, stranger = browser(game), browser(game)
    for c in (phone, stranger):
        assert post(c, "/intrare/cheie", cod=key["code"]).status_code == 303
    page = game.get("/intrare/cont").text
    assert re.search(r"<div class=\"notice keys-others\" data-key-others hidden", page)  # shown by the script alone
    new = ask(game, "/intrare/cheie/noua.json").json()
    assert new["others"] == 2 and signed_in(phone) and signed_in(stranger)  # nobody out unasked
    # only its owner, and only with the form's token
    assert game.post("/intrare/dispozitive/iesire-toate.json").status_code == 403
    assert ask(browser(game), "/intrare/dispozitive/iesire-toate.json").status_code == 403
    out = ask(game, "/intrare/dispozitive/iesire-toate.json")
    assert out.json() == {"ok": True, "passkeys": []} and out.headers["cache-control"] == "no-store"
    assert signed_in(game) and not signed_in(phone) and not signed_in(stranger)
    assert post(stranger, "/intrare/cheie", cod=key["code"]).status_code == 400  # the old key: no way back
    assert post(phone, "/intrare/cheie", cod=new["code"]).status_code == 303  # the new one, still good
    post(game, "/intrare/dispozitive/iesire-toate")
    assert ask(game, "/intrare/cheie/noua.json").json()["others"] == 0  # no other device in: nothing to offer


def test_a_new_key_not_kept_and_made_again_still_offers_it(game):
    """The page left before choosing: the key just made was kept nowhere, but another device is in still."""
    code = re.search(r"data-key-code>([a-z2-9-]{24})<", post(game, "/intrare/nou").text).group(1)
    post(browser(game), "/intrare/cheie", cod=code)
    assert ask(game, "/intrare/cheie/noua.json").json()["others"] == 1
    from nest_auth.models import User

    with game.db.session() as s, s.begin():
        for u in s.query(User):
            u.created_at -= timedelta(days=2)
    assert ask(game, "/intrare/cheie/noua.json").json()["others"] == 1


def test_the_signing_out_says_which_passkeys_still_open_the_account(game):
    post(game, "/intrare/nou")
    soft = SoftKey()
    got = call(game, "/intrare/acces/inregistrare/optiuni").json()
    assert call(game, "/intrare/acces/inregistrare", {"ticket": got["ticket"], "credential": soft.create(got["options"])}).status_code == 200
    (name,) = ask(game, "/intrare/dispozitive/iesire-toate.json").json()["passkeys"]
    assert isinstance(name, str)
    other = browser(game)
    got = call(other, "/intrare/acces/optiuni").json()
    assert call(other, "/intrare/acces", {"ticket": got["ticket"], "credential": soft.get(got["options"])}).json()["ok"]


def test_codes_tried_and_new_accounts_are_limited(game):
    for _ in range(3):
        game.cookies.clear()
        assert post(game, "/intrare/nou").status_code == 200
    game.cookies.clear()
    assert post(game, "/intrare/nou").status_code == 429
    for _ in range(10):
        post(game, "/intrare/cheie", cod="aaaa-bbbb-cccc-dddd-eeee")
    assert post(game, "/intrare/cheie", cod="aaaa-bbbb-cccc-dddd-eeee").status_code == 429


def test_accounts_never_protected_go_after_two_weeks_all_after_a_year(game):
    from nest_auth.models import Session, User
    from nest_keys import service
    from nest_keys.models import utcnow

    kept, _ = service.start(game.db, "păstrat")
    lost, _ = service.start(game.db, "pierdut")
    old, _ = service.start(game.db, "vechi")
    service.mark_saved(game.db, kept.id)
    service.mark_saved(game.db, old.id)
    forgotten = []
    later = utcnow() + timedelta(days=15)
    assert service.cleanup(game.db, forgotten.append, now=later) == (1, 0)
    assert forgotten == [lost.id]
    much_later = utcnow() + timedelta(days=400)
    with game.db.session() as s, s.begin():
        s.add(
            Session(
                id="x" * 64,
                user_id=kept.id,
                expires_at=much_later,
                last_seen_at=much_later - timedelta(days=1),
            )
        )
    assert service.cleanup(game.db, forgotten.append, now=much_later) == (0, 1)
    with game.db.session() as s:
        assert {u.name for u in s.query(User)} == {"păstrat"}


# --- passkeys, with a software authenticator ------------------------------------------


class SoftKey:
    """A passkey authenticator in software: an ECDSA P-256 key, attestation "none", user
    verified, as a phone or Windows Hello answers the browser."""

    def __init__(self, rp_id="testserver", origin="http://testserver"):
        import os

        from cryptography.hazmat.primitives.asymmetric import ec

        self.rp_id, self.origin = rp_id, origin
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(16)
        self.count = 0
        self.user = None

    @staticmethod
    def b64(data: bytes) -> str:
        import base64

        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    @staticmethod
    def unb64(text: str) -> bytes:
        import base64

        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

    def _client(self, kind, challenge):
        import json

        return json.dumps(
            {"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}
        ).encode()

    def _auth_data(self, flags, extra=b""):
        import hashlib

        self.count += 1
        return (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([flags])
            + self.count.to_bytes(4, "big")
            + extra
        )

    def create(self, options):
        import cbor2

        nums = self.key.public_key().public_numbers()
        cose = cbor2.dumps(
            {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")}
        )
        attested = bytes(16) + len(self.cred_id).to_bytes(2, "big") + self.cred_id + cose
        auth = self._auth_data(
            0x45 | 0x18, attested
        )  # user present, verified, backed up; attested data
        self.user = options["user"]["id"]
        client = self._client("webauthn.create", options["challenge"])
        return {
            "id": self.b64(self.cred_id),
            "rawId": self.b64(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": self.b64(client),
                "attestationObject": self.b64(
                    cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
                ),
                "transports": ["internal", "hybrid"],
            },
            "clientExtensionResults": {},
        }

    def get(self, options):
        import hashlib

        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        auth = self._auth_data(0x05 | 0x18)  # present, verified, backed up
        client = self._client("webauthn.get", options["challenge"])
        signature = self.key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": self.b64(self.cred_id),
            "rawId": self.b64(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": self.b64(client),
                "authenticatorData": self.b64(auth),
                "signature": self.b64(signature),
                "userHandle": self.user,
            },
            "clientExtensionResults": {},
        }


def call(c, path, body=None, origin="http://testserver"):
    c.get("/healthz")
    return c.post(
        path,
        json=body or {},
        headers={"X-CSRF-Token": c.cookies.get("nest_csrf"), "Origin": origin},
        follow_redirects=False,
    )


def test_a_passkey_protects_the_character_and_signs_in_another_browser(game):
    post(game, "/intrare/nou", nume="Ion")
    soft = SoftKey()
    got = call(game, "/intrare/acces/inregistrare/optiuni").json()
    assert got["options"]["rp"]["id"] == "testserver"
    assert got["options"]["authenticatorSelection"]["residentKey"] == "required"
    assert got["options"]["authenticatorSelection"]["userVerification"] == "required"
    made = call(
        game,
        "/intrare/acces/inregistrare",
        {"ticket": got["ticket"], "credential": soft.create(got["options"])},
    )
    assert made.json() == {"ok": True}
    # the same ticket twice: refused (a challenge serves once)
    again = call(
        game,
        "/intrare/acces/inregistrare",
        {"ticket": got["ticket"], "credential": soft.create(got["options"])},
    )
    assert again.status_code == 400 and again.json()["why"] == "expired"  # not just "known"
    assert "Amprentă, față sau PIN: da" in game.get("/intrare/cont").text

    other = browser(game)
    opts = call(other, "/intrare/acces/optiuni").json()
    assert (
        opts["options"]["allowCredentials"] == []
        and opts["options"]["userVerification"] == "required"
    )
    entered = call(
        other, "/intrare/acces", {"ticket": opts["ticket"], "credential": soft.get(opts["options"])}
    )
    assert entered.json() == {"ok": True, "go": "/joc"} and signed_in(other)

    # another site's page (or a phishing copy) cannot use it: its origin is not this one
    third = browser(game)
    opts = call(third, "/intrare/acces/optiuni").json()
    assert (
        call(third, "/intrare/acces/optiuni", origin="https://elsewhere.example").status_code == 403
    )
    soft.origin = "https://elsewhere.example"
    refused = call(
        third, "/intrare/acces", {"ticket": opts["ticket"], "credential": soft.get(opts["options"])}
    )
    assert refused.status_code == 400 and not signed_in(third)
    soft.origin = "http://testserver"
    # a passkey nobody registered
    stranger = SoftKey()
    stranger.user = "eA"
    opts = call(third, "/intrare/acces/optiuni").json()
    unknown = call(
        third,
        "/intrare/acces",
        {"ticket": opts["ticket"], "credential": stranger.get(opts["options"])},
    )
    assert unknown.json()["why"] == "unknown"


def test_a_passkey_counts_as_protection_and_goes_with_its_account(game):
    from datetime import timedelta

    from nest_keys import passkeys, service
    from nest_keys.models import utcnow

    post(game, "/intrare/nou")
    soft = SoftKey()
    got = call(game, "/intrare/acces/inregistrare/optiuni").json()
    call(
        game,
        "/intrare/acces/inregistrare",
        {"ticket": got["ticket"], "credential": soft.create(got["options"])},
    )
    (user_id,) = passkeys.users_with(game.db)
    assert service.protected(game.db, user_id)  # key not saved, but a passkey
    assert service.cleanup(game.db, lambda uid: None, now=utcnow() + timedelta(days=30)) == (0, 0)
    assert service.cleanup(game.db, lambda uid: None, now=utcnow() + timedelta(days=400)) == (0, 1)
    assert passkeys.users_with(game.db) == set()


def test_an_administrator_gives_a_player_who_lost_their_key_a_new_one(tmp_path):
    """The keys in the admin panel: an account found by its name, a new key made for it (shown
    once); its old key stops working, the new one signs in; the administrator's alone."""
    from nest_auth.sessions import create_user

    root = tmp_path / "game"
    root.mkdir()
    app_text = textwrap.dedent(APP).replace("modules:\n", "modules:\n  - {name: admin, route: /admin}\n", 1)
    (root / "module.yml").write_text(app_text, encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app) as player:
        made = post(player, "/intrare/nou", nume="Aurel")
        old = re.search(r"/intrare/cheie#([a-z0-9-]+)", made.text).group(1)
    db = app.state.nest.bindings.get("nest.db")
    create_user(db, "root@example.ro", "correct horse battery", roles=("admin",))
    with TestClient(app) as c:
        c.get("/healthz")
        c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": "root@example.ro", "password": "correct horse battery"})
        found = c.get("/admin/keys/?q=aur")
        assert found.status_code == 200 and "Aurel" in found.text
        uid = int(re.search(r'/admin/keys/(\d+)/new-key', found.text).group(1))
        given = post(c, f"/admin/keys/{uid}/new-key")
        assert given.status_code == 200
        fresh = re.search(r"/intrare/cheie#([a-z0-9-]+)", given.text).group(1)
        assert fresh != old
    with TestClient(app) as other:
        assert post(other, "/intrare/cheie", cod=old).status_code == 400  # the lost one: no more
        assert post(other, "/intrare/cheie", cod=fresh).status_code == 303  # the new one signs in
    with TestClient(app) as stranger:  # not an administrator
        assert stranger.get("/admin/keys/", follow_redirects=False).status_code in (302, 303, 401, 403)


def test_an_account_with_an_email_may_keep_a_passkey_too(game):
    """An account made with an email and a password (an administrator's) sees the same account page:
    a passkey to add, no character's key (its way back is the email), the password named for what it is."""
    from nest_auth.sessions import create_user

    create_user(game.db, "root@example.ro", "correct horse battery", roles=("admin",))
    game.get("/healthz")
    game.post("/cont/login", data={"csrf_token": game.cookies["nest_csrf"], "email": "root@example.ro", "password": "correct horse battery"})
    page = game.get("/intrare/cont")
    assert page.status_code == 200
    assert "data-passkey-register" in page.text and "Amprentă, față sau PIN" in page.text
    assert "data-key-new" not in page.text and "Cheia personajului" not in page.text
    assert "Email și parolă" in page.text and 'href="/cont/' in page.text


def _app(tmp_path, config: str):
    root = tmp_path / "game"
    root.mkdir()
    app_text = textwrap.dedent(APP).replace("{play: /joc, after: /joc, new_accounts_per_day: 3}", config)
    app_text = app_text.replace("modules:\n", "modules:\n  - {name: admin, route: /admin}\n", 1)
    (root / "module.yml").write_text(app_text, encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


@pytest.mark.parametrize("config", ["{play: /joc, new_accounts: false}", "{play: /joc, new_accounts_per_day: 0}"])
def test_a_site_that_makes_no_accounts_here_only_signs_in(tmp_path, config):
    """new_accounts off (a site of email and password adding passkeys), or none a day: no
    "Start playing", /nou refused, keys.starter refuses (a TooMany); a passkey and a key still sign in."""
    from nest_keys import Closed, TooMany, service

    app = _app(tmp_path, config)
    with TestClient(app) as c:
        page = c.get("/intrare/").text
        assert "Începe jocul" not in page and 'href="/joc"' not in page
        assert "data-passkey-enter" in page and "data-key-form" in page
        assert post(c, "/intrare/nou", nume="Ion").status_code == 403
        db = app.state.nest.bindings.get("nest.db")
        _user, code = service.start(db, "vechi")  # one made before: it still comes back
        assert post(c, "/intrare/cheie", cod=code).status_code == 303
        starter = app.state.nest.lookup("keys.starter", None)
        assert issubclass(Closed, TooMany)
        with pytest.raises(TooMany):
            starter(type("R", (), {"app": app, "client": None})(), db, "Ion")


def test_an_account_with_an_email_gets_no_key(tmp_path):
    """Its way back is its email and password: no key from the admin panel, none of its own."""
    from nest_auth.sessions import create_user

    app = _app(tmp_path, "{play: /joc}")
    db = app.state.nest.bindings.get("nest.db")
    create_user(db, "root@example.ro", "correct horse battery", roles=("admin",))
    member = create_user(db, "ana@example.ro", "correct horse battery")
    with TestClient(app) as c:
        c.get("/healthz")
        c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": "root@example.ro",
                                    "password": "correct horse battery"})
        assert post(c, f"/admin/keys/{member.id}/new-key").status_code == 404
        refused = c.post("/intrare/cheie/noua.json", headers={"X-CSRF-Token": c.cookies["nest_csrf"]})
        assert refused.status_code == 403


def test_the_account_page_shows_a_new_key_with_its_qr_code_only_to_its_owner(game):
    post(game, "/intrare/nou", nume="Ion")
    page = game.get("/intrare/cont").text
    assert "data-key-new" in page and "data-kept" not in page  # no kept key: no word first
    assert "data-key-panel" in page and "Copiază linkul" in page and "Descarcă fișierul" in page
    game.post("/intrare/cheie/salvata.json", headers={"X-CSRF-Token": game.cookies["nest_csrf"]})
    assert "data-kept" in game.get("/intrare/cont").text  # a kept key: the word that it stops working
    fresh = game.post("/intrare/cheie/noua.json", headers={"X-CSRF-Token": game.cookies["nest_csrf"]})
    assert fresh.headers["cache-control"] == "no-store"
    import segno  # noqa: PLC0415

    assert fresh.json()["qr"] == segno.make(fresh.json()["link"], error="m").svg_inline(
        scale=5, border=3, dark="#000", light="#fff", svgclass="keys-qr-code")
    # nobody else: a stranger, or without the form's token
    stranger = browser(game)
    stranger.get("/healthz")
    assert stranger.post("/intrare/cheie/noua.json", headers={"X-CSRF-Token": stranger.cookies["nest_csrf"]}).status_code == 403
    assert stranger.post("/intrare/cheie/salvata.json", headers={"X-CSRF-Token": stranger.cookies["nest_csrf"]}).status_code == 403
    assert game.post("/intrare/cheie/noua.json").status_code in (400, 403)


def test_the_key_s_field_takes_the_code_its_link_or_the_whole_file():
    from nest_keys import service  # noqa: PLC0415

    code = "abcd-efgh-jkmn-pqrs-tuvw"
    assert service.code_in(code) == code
    assert service.code_in(f"https://joc.ro/intrare/cheie#{code}") == code
    whole = f"Cheia personajului tău pe Joc. Deschide linkul:\n\nhttps://joc.ro/intrare/cheie#{code}\n\n{code}\n"
    assert service.code_in(whole) == code
    assert service.clean(service.code_in("ABCD EFGH JKMN PQRS TUVW")) == code  # typed by hand


FACEBOOK_ANDROID = ("Mozilla/5.0 (Linux; Android 14; SM-A546B Build/UP1A.231005.007; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Version/4.0 Chrome/131.0.6778.135 Mobile Safari/537.36 [FB_IAB/FB4A;FBAV/494.0.0.48.79;]")
FACEBOOK_IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
                   "[FBAN/FBIOS;FBAV/490.0.0.32.106;FBBV/650000000;FBDV/iPhone15,2;FBMD/iPhone;FBSN/iOS;FBSV/18.1;FBSS/3;FBCR/;FBID/phone;FBLC/ro_RO;FBOP/5]")
INSTAGRAM = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
             "Instagram 350.0.0.0.0 (iPhone14,5; iOS 17_5; ro_RO; ro; scale=3.00; 1170x2532; 640000000)")
TIKTOK = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0 Mobile Safari/537.36 "
          "trill_350000 JsSdk/1.0 NetType/WIFI Channel/googleplay AppName/musical_ly app_version/35.0.0 ByteLocale/ro BytedanceWebview/d8a21c6")
CHROME_ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
SAFARI_IPAD = "Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"


@pytest.mark.parametrize("ua", [FACEBOOK_ANDROID, FACEBOOK_IPHONE, INSTAGRAM, TIKTOK])
def test_a_social_app_s_browser_is_told(ua):
    from nest_keys import service  # noqa: PLC0415

    assert service.in_app(ua)


@pytest.mark.parametrize("ua", [CHROME_ANDROID, SAFARI_IPAD, FIREFOX_LINUX, ""])
def test_a_plain_browser_is_not(ua):
    from nest_keys import service  # noqa: PLC0415

    assert not service.in_app(ua)


def test_the_start_and_account_pages_warn_in_a_social_app_s_browser(game):
    plain = game.get("/intrare/").text
    assert "data-in-app-note hidden" in plain  # there for the page's script, not shown
    start = game.get("/intrare/", headers={"User-Agent": FACEBOOK_ANDROID}).text
    assert "data-in-app-note hidden" not in start and "Deschide în browser" in start
    game.headers["User-Agent"] = FACEBOOK_IPHONE
    post(game, "/intrare/nou", nume="Ion")
    account = game.get("/intrare/cont").text
    assert "Fă mai jos o cheie" in account and "data-in-app-note hidden" not in account
    assert "data-key-download" not in account  # files do not download there: not offered
