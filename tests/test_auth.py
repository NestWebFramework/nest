"""The auth module, end to end, in an application with a protected module."""

import re
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nest_auth.passwords import hash_password, needs_rehash, verify_password
from nest_auth.web import _shareable, safe_next

from nest import create_app

FILES = {
    "module.yml": """
        module: {name: site, id: test.app.site, type: application, version: 0.1.0}
        application: {title: Site, port: 8000, theme: base}
        modules:
          - {name: auth, route: /auth}
          - {name: private, route: /private}
        bind:
          nest.db: {providers: [db-sqlite]}
    """,
    "modules/private/module.yml": """
        module: {name: private, id: test.module.private, type: module, version: 0.1.0}
        main: private
        deps: {auth: ">=0.1"}
    """,
    "modules/private/private/__init__.py": """
        from fastapi import APIRouter, Depends, Request
        from nest import ModuleHost, render
        from nest_auth import CurrentUser, require_role, require_user

        router = APIRouter()

        @router.get("/")
        def page(request: Request, user: CurrentUser = Depends(require_user)):
            return render(request, "private/page.html")

        @router.get("/admin")
        def admin(user: CurrentUser = Depends(require_role("admin"))):
            return {"admin": user.email}

        def setup(host: ModuleHost) -> None:
            host.mount(router)
    """,
    "modules/private/templates/page.html": """
        {% extends "layout.html" %}
        {% block nav %}{% include "auth/status.html" %}{% endblock %}
        {% block content %}<p>secret for {{ user.label }}</p>{% endblock %}
    """,
}

PASSWORD = "correct horse battery"


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    for rel, body in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    return root


def client_for(root: Path, ws: Path, **env: str) -> TestClient:
    return TestClient(create_app(root, environ={"NEST_APP_WORKSPACE": str(ws), **env}))


def token(c: TestClient) -> str:
    c.get("/healthz")
    return c.cookies["nest_csrf"]


def post(c: TestClient, url: str, **data: str):
    return c.post(url, data={"csrf_token": token(c), **data}, follow_redirects=False)


def register(c: TestClient, email: str = "ana@example.ro", password: str = PASSWORD):
    return post(c, "/auth/register", email=email, name="Ana", password=password)


def test_the_first_account_registers_and_administers(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        assert "This is the first account" in c.get("/auth/register").text
        r = register(c)
        assert r.status_code == 303 and r.headers["location"] == "/"
        cookie = r.headers["set-cookie"]
        assert "nest_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
        assert c.get("/private/admin").json() == {"admin": "ana@example.ro"}
        page = c.get("/private/").text
        assert "secret for Ana" in page and "Sign out" in page


def test_registration_closes_after_the_first_account(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        register(c)
    with client_for(site, tmp_path / "ws") as other:
        assert other.get("/auth/register").status_code == 404
        assert register(other, "mihai@example.ro").status_code == 404


def test_registration_can_be_opened_and_new_accounts_are_not_admins(site, tmp_path):
    ws = tmp_path / "ws"
    with client_for(site, ws) as c:
        register(c)
    with client_for(site, ws, NEST_SITE__AUTH__ALLOW_REGISTRATION="true") as c:
        assert register(c, "mihai@example.ro").status_code == 303
        assert c.get("/private/").status_code == 200
        assert c.get("/private/admin").status_code == 403


def test_registration_refuses_weak_or_duplicate_accounts(site, tmp_path):
    with client_for(site, tmp_path / "ws", NEST_SITE__AUTH__ALLOW_REGISTRATION="1") as c:
        r = register(c, password="short")
        assert r.status_code == 400 and "at least 10 characters" in r.text
        assert register(c, "not-an-email").status_code == 400
        register(c)
        r = register(c, "ANA@example.ro")
        assert r.status_code == 400 and "already exists" in r.text


def test_anonymous_visitors_are_sent_to_sign_in_and_back(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        register(c)
    with client_for(site, tmp_path / "ws") as c:
        r = c.get("/private/?tab=1", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/auth/login?next=/private/%3Ftab%3D1"
        assert c.get("/private/admin", follow_redirects=False).status_code == 303
        r = post(
            c, "/auth/login", email="ana@example.ro", password=PASSWORD, next="/private/?tab=1"
        )
        assert r.status_code == 303 and r.headers["location"] == "/private/?tab=1"
        assert c.get("/private/").status_code == 200


@pytest.fixture(autouse=True)
def no_fail_delay(monkeypatch):
    import nest_auth.web

    monkeypatch.setattr(nest_auth.web, "FAIL_DELAY", 0.0)


def test_a_wrong_password_is_refused_and_repeated_failures_pause(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        register(c)
    with client_for(site, tmp_path / "ws") as c:
        for _ in range(3):  # an account: three wrong passwords, from any address
            r = post(c, "/auth/login", email="ana@example.ro", password="wrong password!")
            assert r.status_code == 401 and "Wrong email or password" in r.text
        r = post(c, "/auth/login", email="ana@example.ro", password=PASSWORD)
        assert r.status_code == 429 and "Too many attempts" in r.text
        assert r.headers["retry-after"] == str(15 * 60)
        r = post(c, "/auth/login", email="nobody@example.ro", password=PASSWORD)
        assert r.status_code == 401  # an unknown email reads like a wrong password
        for _ in range(3):  # and is paused the same: a pause tells nothing of who has an account
            post(c, "/auth/login", email="ghost@example.ro", password="wrong password!")
        r = post(c, "/auth/login", email="ghost@example.ro", password=PASSWORD)
        assert r.status_code == 429


def test_one_address_trying_many_accounts_is_paused(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        register(c)
        post(c, "/auth/logout")
        for i in range(20):  # twenty failures, each on another account
            r = post(c, "/auth/login", email=f"user{i}@example.ro", password="wrong password!")
            assert r.status_code == 401
        r = post(c, "/auth/login", email="ana@example.ro", password=PASSWORD)
        assert r.status_code == 429  # the address, whatever the account


def test_passwords_easy_to_guess_are_refused(site, tmp_path):
    from nest_auth.passwords import weak

    assert weak("parola2024!") and weak("Password123") and weak("qwertyuiop")
    assert weak("aaaaaaaaaaaa") and weak("1111122222") and weak("0987654321")
    assert weak("ana.popescu99", "ana.popescu@example.ro")
    assert weak(PASSWORD) is None and weak("Vlădeasa e sus 1836") is None
    with client_for(site, tmp_path / "ws") as c:
        r = register(c, password="iloveyou123")
        assert r.status_code == 400 and "among the first a guesser tries" in r.text


def test_an_address_makes_only_so_many_accounts_an_hour(site, tmp_path):
    with client_for(site, tmp_path / "ws", NEST_SITE__AUTH__ALLOW_REGISTRATION="true") as c:
        register(c)  # the administrator: the first account is never counted out
        post(c, "/auth/logout")
        codes = []
        for i in range(7):
            codes.append(register(c, email=f"x{i}@example.ro").status_code)
            post(c, "/auth/logout")
        assert codes[:5] == [303] * 5 and codes[5:] == [429, 429]


def test_htmx_sign_in_answers_a_fragment_or_a_redirect(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        register(c)
    with client_for(site, tmp_path / "ws") as c:
        headers = {"HX-Request": "true", "X-CSRF-Token": token(c)}
        r = c.post(
            "/auth/login", data={"email": "ana@example.ro", "password": "nope"}, headers=headers
        )
        assert r.status_code == 200 and r.text.lstrip().startswith('<form id="auth-form"')
        r = c.post(
            "/auth/login", data={"email": "ana@example.ro", "password": PASSWORD}, headers=headers
        )
        assert r.headers["hx-redirect"] == "/" and "nest_session=" in r.headers["set-cookie"]


def test_sign_out_ends_the_session_on_the_server(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        register(c)
        stolen = c.cookies["nest_session"]
        assert post(c, "/auth/logout").status_code == 303
        assert c.get("/private/", follow_redirects=False).status_code == 303
    with client_for(site, tmp_path / "ws") as thief:
        thief.cookies.set("nest_session", stolen)
        assert thief.get("/private/", follow_redirects=False).status_code == 303


def test_the_session_token_is_not_stored(site, tmp_path):
    from sqlalchemy import text

    with client_for(site, tmp_path / "ws") as c:
        register(c)
        raw = c.cookies["nest_session"]
        db = c.app.state.nest.bindings.get("nest.db")
        with db.engine().connect() as conn:
            ids = [row[0] for row in conn.execute(text("SELECT id FROM auth_session"))]
            hashes = [row[0] for row in conn.execute(text("SELECT password_hash FROM auth_user"))]
    assert raw not in ids and len(ids[0]) == 64
    assert hashes[0].startswith("scrypt$") and PASSWORD not in hashes[0]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/private/", "/private/"),
        ("/a?b=c", "/a?b=c"),
        ("//evil.example/x", "/"),
        ("https://evil.example", "/"),
        ("/\\evil.example", "/"),
        ("javascript:alert(1)", "/"),
        ("/x\r\nSet-Cookie: a=b", "/"),
        ("", "/"),
    ],
)
def test_next_goes_only_to_this_site(value, expected):
    assert safe_next(value) == expected


def test_passwords():
    stored = hash_password(PASSWORD)
    assert verify_password(PASSWORD, stored) and not verify_password("other", stored)
    assert not verify_password(PASSWORD, "bcrypt$whatever") and not verify_password(
        PASSWORD, "junk"
    )
    assert not needs_rehash(stored) and needs_rehash("scrypt$1024$8$1$aa$bb")
    assert re.fullmatch(r"scrypt\$16384\$8\$1\$[\w-]+\$[\w-]+", stored)
    assert not verify_password("x" * 2000, stored)


def test_the_auth_command_creates_an_account(site, tmp_path, monkeypatch, capsys):
    import io

    from nest.cli import main

    monkeypatch.setenv("NEST_APP_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert (
        main(
            [
                "auth",
                "create-user",
                str(site),
                "ed@example.ro",
                "--role",
                "editor",
                "--password-stdin",
            ]
        )
        == 0
    )
    assert "ed@example.ro (roles: editor)" in capsys.readouterr().out
    with client_for(site, tmp_path / "ws") as c:
        assert post(c, "/auth/login", email="ed@example.ro", password=PASSWORD).status_code == 303
        assert c.get("/private/admin").status_code == 403


def test_a_member_keeps_their_own_account(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c, client_for(site, tmp_path / "ws") as elsewhere:
        register(c)
        post(elsewhere, "/auth/login", email="ana@example.ro", password=PASSWORD)
        assert elsewhere.get("/private/").status_code == 200  # signed in on a second device
        page = c.get("/auth/account").text
        assert "ana@example.ro" in page and 'action="/auth/account/password"' in page
        assert (
            post(c, "/auth/account/name", name="Ana Popa").headers["location"]
            == "/auth/account?saved=name"
        )
        assert "secret for Ana Popa" in c.get("/private/").text
        wrong = post(
            c,
            "/auth/account/password",
            current="nope",
            new="a new long secret",
            again="a new long secret",
        )
        assert wrong.status_code == 400 and "current password is not right" in wrong.text
        differ = post(
            c, "/auth/account/password", current=PASSWORD, new="a new long secret", again="another"
        )
        assert differ.status_code == 400 and "differ" in differ.text
        done = post(
            c,
            "/auth/account/password",
            current=PASSWORD,
            new="a new long secret",
            again="a new long secret",
        )
        assert done.headers["location"] == "/auth/account?saved=password"
        assert c.get("/private/").status_code == 200  # here stays signed in
        assert elsewhere.get("/private/", follow_redirects=False).status_code in (
            302,
            303,
            307,
        )  # the other is out
        out = post(c, "/auth/account/sessions")
        assert out.status_code == 303 and c.get(
            "/private/", follow_redirects=False
        ).status_code in (302, 303, 307)
        assert post(c, "/auth/login", email="ana@example.ro", password=PASSWORD).status_code == 401
        assert (
            post(c, "/auth/login", email="ana@example.ro", password="a new long secret").status_code
            == 303
        )


def test_behind_a_proxy_the_sites_own_origin_is_accepted_and_others_refused(site, tmp_path):
    """nginx may pass its upstream (127.0.0.1:8600) as Host: the Origin a browser sends is
    then the site's name, which NEST_ALLOWED_HOSTS (or X-Forwarded-Host) declares."""
    with client_for(site, tmp_path / "ws") as c:
        register(c)
    env = {"NEST_ALLOWED_HOSTS": "registry.example.org,localhost,testserver"}
    with client_for(site, tmp_path / "ws", **env) as c:
        tok = token(c)
        form = {"csrf_token": tok, "email": "ana@example.ro", "password": PASSWORD}
        upstream = {"host": "127.0.0.1:8600"}
        ok = c.post(
            "/auth/login",
            data=form,
            headers={**upstream, "origin": "https://registry.example.org"},
            follow_redirects=False,
        )
        assert ok.status_code == 303
        evil = c.post(
            "/auth/login",
            data=form,
            headers={**upstream, "origin": "https://evil.example"},
            follow_redirects=False,
        )
        assert evil.status_code == 403 and "cross-origin" in evil.text
        fwd = c.post(
            "/auth/login",
            data=form,
            headers={
                **upstream,
                "origin": "https://other.example.org",
                "x-forwarded-host": "other.example.org",
            },
            follow_redirects=False,
        )
        assert fwd.status_code == 303


def test_a_forgotten_password_is_set_anew_from_the_command_line(site, tmp_path):
    from nest_auth.sessions import AccountError, reset_password

    with client_for(site, tmp_path / "ws") as c:
        register(c)
        db = c.app.state.nest.bindings.get("nest.db")
        with pytest.raises(AccountError):
            reset_password(db, "ana@example.ro", "short")
        with pytest.raises(AccountError):
            reset_password(db, "nobody@example.ro", "a long new password here")
        reset_password(db, "ANA@example.ro", "a long new password here")
        assert c.get("/private/admin", follow_redirects=False).status_code != 200  # its sessions ended
        r = post(c, "/auth/login", email="ana@example.ro", password="a long new password here")
        assert r.status_code == 303
        assert post(c, "/auth/login", email="ana@example.ro", password=PASSWORD).status_code != 303


KEY = "a-keeper-key-for-this-site-only"


def test_a_keepers_handoff_signs_in_once_with_the_roles_it_may_give(site, tmp_path):
    from nest_auth import handoff

    env = {"NEST_SITE__AUTH__HANDOFF_KEY": KEY, "NEST_SITE__AUTH__HANDOFF_ROLES": "keeper,admin"}
    with client_for(site, tmp_path / "ws", **env) as c:
        t = handoff.make(KEY, "Owner@Example.ro", name="Owner", roles=["admin", "spy"])
        r = c.get(f"/auth/handoff?t={t}&next=/private/admin", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/private/admin"
        assert c.get("/private/admin").json() == {"admin": "owner@example.ro"}  # "spy" not given: not a hand-off role
        assert c.get(f"/auth/handoff?t={t}", follow_redirects=False).status_code == 403  # good once
    with client_for(site, tmp_path / "ws", **env) as c:
        bad = handoff.make("another-key", "owner@example.ro", roles=["admin"])
        assert c.get(f"/auth/handoff?t={bad}", follow_redirects=False).status_code == 403
        old = handoff.make(KEY, "owner@example.ro", roles=["admin"], now=0)
        assert c.get(f"/auth/handoff?t={old}", follow_redirects=False).status_code == 403
        far = handoff.make(KEY, "owner@example.ro", roles=["admin"], ttl=3600)
        assert c.get(f"/auth/handoff?t={far}", follow_redirects=False).status_code == 403
        # a later hand-off with fewer roles takes the admin role away (it manages it)
        t = handoff.make(KEY, "owner@example.ro", roles=["keeper"])
        assert c.get(f"/auth/handoff?t={t}", follow_redirects=False).status_code == 303
        assert c.get("/private/admin", follow_redirects=False).status_code in (303, 403)


def test_without_a_key_there_are_no_handoffs(site, tmp_path):
    from nest_auth import handoff

    with client_for(site, tmp_path / "ws") as c:
        t = handoff.make("", "owner@example.ro", roles=["admin"])
        assert c.get(f"/auth/handoff?t={t}", follow_redirects=False).status_code == 403


def test_service_tokens_come_from_the_key():
    from nest_auth import handoff

    tok = handoff.service_token(KEY, "status")
    assert handoff.service_ok(KEY, "status", f"Bearer {tok}")
    assert not handoff.service_ok(KEY, "stats", f"Bearer {tok}")
    assert not handoff.service_ok("", "status", "Bearer ")


def test_a_role_includes_the_roles_it_implies():
    from nest_auth.sessions import IMPLIES, CurrentUser, parse_implies

    IMPLIES.clear()
    IMPLIES.update(parse_implies("keeper: gamemaster moderator, editor; chief: moderator"))
    try:
        k = CurrentUser(id=1, email="k@x.ro", name="", roles=frozenset({"keeper"}))
        assert k.has("gamemaster") and k.has("editor") and k.has("keeper") and not k.has("admin")
        m = CurrentUser(id=2, email="m@x.ro", name="", roles=frozenset({"moderator"}))
        assert not m.has("gamemaster")
    finally:
        IMPLIES.clear()


PRODUCTION = {"NEST_ENV": "production", "NEST_SECRET_KEY": "k" * 40, "NEST_MIGRATE": "auto"}


def test_in_production_the_first_to_register_is_no_administrator(site, tmp_path):
    """A fresh site in production: nobody becomes its administrator by registering first
    (registration off: no page at all; on: an ordinary account); the command line makes one.
    Where first_account_admin says yes, the first registered administers it, as in development."""
    with TestClient(create_app(site, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"), **PRODUCTION}),
                    base_url="https://testserver") as c:
        assert c.get("/auth/register").status_code == 404
        assert register(c).status_code == 404
        assert c.app.state.nest.bindings.get("nest.db") is not None
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "ws2"), **PRODUCTION, "NEST_SITE__AUTH__ALLOW_REGISTRATION": "true"}
    with TestClient(create_app(site, environ=env), base_url="https://testserver") as c:
        page = c.get("/auth/register").text
        assert "This is the first account" not in page
        assert register(c).status_code == 303
        assert c.get("/private/admin", follow_redirects=False).status_code == 403  # a member, no more
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "ws3"), **PRODUCTION, "NEST_SITE__AUTH__FIRST_ACCOUNT_ADMIN": "yes"}
    with TestClient(create_app(site, environ=env), base_url="https://testserver") as c:
        assert register(c).status_code == 303
        assert c.get("/private/admin").json() == {"admin": "ana@example.ro"}
        post(c, "/auth/logout")
        assert c.get("/auth/register").status_code == 404  # the first only


def test_in_development_first_account_admin_no_closes_it_too(site, tmp_path):
    with client_for(site, tmp_path / "ws", NEST_SITE__AUTH__FIRST_ACCOUNT_ADMIN="no") as c:
        assert c.get("/auth/register").status_code == 404


def test_a_handoff_never_takes_over_an_account_it_did_not_make(site, tmp_path, monkeypatch, capsys):
    """An account registered (or made from the command line) with the keeper's email is not
    signed in by a hand-off, nor given its roles; nest auth allow-handoff lets it, on purpose."""
    from nest_auth import handoff
    from nest_auth.models import User
    from sqlalchemy import select

    from nest.cli import main

    env = {"NEST_SITE__AUTH__HANDOFF_KEY": KEY, "NEST_SITE__AUTH__ALLOW_REGISTRATION": "true",
           "NEST_SITE__AUTH__FIRST_ACCOUNT_ADMIN": "no"}
    with client_for(site, tmp_path / "ws", **env) as c:
        register(c, email="owner@example.ro")  # someone registered the keeper's email first
        post(c, "/auth/logout")
        t = handoff.make(KEY, "owner@example.ro", roles=["admin"])
        r = c.get(f"/auth/handoff?t={t}&next=/private/admin", follow_redirects=False)
        assert r.status_code == 403 and "not made by a hand-off" in r.text
        db = c.app.state.nest.bindings.get("nest.db")
        with db.session() as s:
            assert s.scalar(select(User.roles).where(User.email == "owner@example.ro")) == ""  # no role given
        t = handoff.make(KEY, "new@example.ro", roles=["admin"])  # one the hand-off makes: marked as its own
        assert c.get(f"/auth/handoff?t={t}", follow_redirects=False).status_code == 303
        with db.session() as s:
            assert s.scalar(select(User.via_handoff).where(User.email == "new@example.ro")) is True
    monkeypatch.setenv("NEST_APP_WORKSPACE", str(tmp_path / "ws"))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert main(["auth", "allow-handoff", str(site), "owner@example.ro"]) == 0
    assert "hand-off may sign it in" in capsys.readouterr().out
    with client_for(site, tmp_path / "ws", **env) as c:
        t = handoff.make(KEY, "owner@example.ro", roles=["admin"])
        assert c.get(f"/auth/handoff?t={t}", follow_redirects=False).status_code == 303
        assert c.get("/private/admin").json() == {"admin": "owner@example.ro"}


# --- the cookie renewed as the session slides ----------------------------------------


def aged(c: TestClient, hours: int = 2, slide_days: int | None = None) -> None:
    """Every session last seen ``hours`` ago (this process's memory of them forgotten)."""
    from datetime import timedelta

    from nest_auth import sessions
    from nest_auth.models import Session, utcnow
    from sqlalchemy import update

    values = {"last_seen_at": utcnow() - timedelta(hours=hours)}
    if slide_days:
        values["slide_days"] = slide_days
    with c.app.state.nest.bindings.get("nest.db").session() as s, s.begin():
        s.execute(update(Session).values(**values))
    sessions._forget()


def session_cookies(r) -> list[str]:
    return [v for v in r.headers.get_list("set-cookie") if v.startswith("nest_session=")]


@pytest.mark.parametrize(("slide_days", "days"), [(None, 14), (365, 365)])
def test_a_session_that_slides_renews_its_cookie_once(site, tmp_path, slide_days, days):
    from nest_auth import sessions

    with client_for(site, tmp_path / "ws") as c:
        first = session_cookies(register(c))[0]
        raw = c.cookies["nest_session"]
        assert session_cookies(c.get("/private/")) == []  # just signed in: nothing slid
        aged(c, slide_days=slide_days)
        r = c.get("/private/")
        assert session_cookies(r) == [first.replace("Max-Age=1209600", f"Max-Age={days * 86400}")]
        assert f"Max-Age={days * 86400};" in session_cookies(r)[0] and c.cookies["nest_session"] == raw
        assert r.headers["cache-control"] == "private, no-cache"
        assert session_cookies(c.get("/private/")) == []  # remembered
        sessions._forget()
        assert session_cookies(c.get("/private/")) == []  # asked again of the database: slid already


def test_the_renewed_cookie_is_secure_in_production(site, tmp_path):
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "ws"), **PRODUCTION, "NEST_SITE__AUTH__FIRST_ACCOUNT_ADMIN": "yes"}
    with TestClient(create_app(site, environ=env), base_url="https://testserver") as c:
        register(c)
        aged(c)
        (cookie,) = session_cookies(c.get("/private/"))
        assert "; Secure" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/" in cookie


def test_an_answer_with_its_own_session_cookie_is_left_alone(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        register(c)
        raw = c.cookies["nest_session"]
        aged(c)
        (new,) = session_cookies(post(c, "/auth/login", email="ana@example.ro", password=PASSWORD))
        assert raw not in new  # signed in again: the new session's cookie alone
        for way_out in ("/auth/logout", "/auth/account/sessions"):
            aged(c)
            (gone,) = session_cookies(post(c, way_out))
            assert "Max-Age=0" in gone
            assert "nest_session" not in c.cookies
            post(c, "/auth/login", email="ana@example.ro", password=PASSWORD)


def test_a_dead_session_renews_nothing(site, tmp_path):
    with client_for(site, tmp_path / "ws") as c:
        register(c)
        raw = c.cookies["nest_session"]
        post(c, "/auth/logout")
        c.cookies.set("nest_session", raw)
        assert session_cookies(c.get("/private/", follow_redirects=False)) == []


def test_an_answer_a_shared_cache_may_keep_carries_no_session(site, tmp_path):
    from fastapi.responses import JSONResponse
    from starlette.datastructures import Headers

    app = create_app(site, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    app.add_api_route("/picture", lambda: JSONResponse({}, headers={"cache-control": "public, max-age=60"}))
    app.add_api_route("/poll", lambda: JSONResponse({}, headers={"cache-control": "no-store"}))
    with TestClient(app) as c:
        register(c)
        aged(c)
        assert session_cookies(c.get("/picture")) == []
        aged(c)
        assert len(session_cookies(c.get("/poll"))) == 1
    for said, kept in [
        ({}, False),
        ({"cache-control": "no-cache"}, False),
        ({"cache-control": "private, max-age=60", "etag": '"a"'}, False),
        ({"cache-control": "Public"}, True),
        ({"cache-control": "s-maxage=60"}, True),
        ({"cache-control": "max-age=60"}, True),
        ({"etag": '"a"'}, True),
    ]:
        assert _shareable(Headers(said)) is kept, said


def test_a_worker_lets_an_idle_connection_go_before_the_engine_closes_it():
    """Else a request sent just as the engine closes it is lost, and its visitor told the game is starting."""
    from types import SimpleNamespace

    import uvicorn

    from nest.engine import EngineProxy

    proxy = EngineProxy(None, nest=SimpleNamespace(secret="s"), url="unix:/run/engine.sock")
    closes = uvicorn.Config(None).timeout_keep_alive
    for client in (proxy._http(), proxy._http("unix:/run/engine-mirror-0.sock")):
        assert client._transport._pool._keepalive_expiry < closes


def test_a_worker_that_slides_a_session_has_the_engine_renew_the_cookie(site, tmp_path):
    """The engine's answers go out as it made them, past the worker's own middleware: the
    worker's word of who asks says the cookie is to be renewed, and the engine's answer does."""
    import httpx

    from nest.engine import EngineProxy

    manifest = site / "modules/private/module.yml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + "one_process: true\n", encoding="utf-8")
    ws = tmp_path / "ws"
    with (
        client_for(site, ws, NEST_ROLE="engine") as engine,
        client_for(site, ws, NEST_ROLE="web", NEST_ENGINE_URL="http://engine") as c,
    ):
        register(c)
        proxy = c.app.middleware_stack
        while not isinstance(proxy, EngineProxy):
            proxy = proxy.app
        asked = []

        async def to_engine(scope, receive, send):
            asked.append(dict(scope["headers"])[b"x-nest-user"])
            await engine.app(scope, receive, send)

        proxy._client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=to_engine), base_url="http://engine"
        )
        r = c.get("/private/")
        assert r.headers["x-nest-process"] == "engine" and session_cookies(r) == []
        raw = c.cookies["nest_session"]
        aged(c, slide_days=365)
        r = c.get("/private/")
        assert r.headers["x-nest-process"] == "engine" and "secret for Ana" in r.text
        (cookie,) = session_cookies(r)
        assert cookie.startswith(f"nest_session={raw};") and f"Max-Age={365 * 86400};" in cookie
        assert b'"renew": 365' in asked[-1] and raw.encode() not in asked[-1]
        assert session_cookies(c.get("/private/")) == [] and b"renew" not in asked[-1]


def test_members_may_sign_in_elsewhere(site, tmp_path):
    """sign_in: a page that needs an account leads there, and only ever to a path of the site."""
    c = client_for(site, tmp_path / "ws")
    nest = c.app.state.nest
    nest.settings.set("auth.sign_in", "/enter/")
    r = c.get("/private/?a=1", follow_redirects=False)
    assert r.headers["location"] == "/enter/?next=/private/%3Fa%3D1"
    for bad in ("https://evil.example/", "//evil.example"):
        nest.settings.set("auth.sign_in", bad)
        assert c.get("/private/", follow_redirects=False).headers["location"].startswith("/auth/login?next=")


def test_a_name_given_up_is_held_for_a_while(site, tmp_path):
    """hold_names_days: the last five a member gave up are nobody else's; without it they are free at once."""
    from datetime import timedelta  # noqa: PLC0415
    from types import SimpleNamespace  # noqa: PLC0415

    from nest_auth.models import HeldName  # noqa: PLC0415
    from nest_auth.sessions import HELD_MOST, create_user, name_taken, rename_alone  # noqa: PLC0415
    from sqlalchemy import select, update  # noqa: PLC0415

    with client_for(site, tmp_path / "ws") as c:
        db = c.app.state.nest.bindings.get("nest.db")
    ana, dan = (create_user(db, f"{n[:3]}@held.example", PASSWORD, name=n).id for n in ("Ana Maria", "Dan Munteanu"))

    def holding(days):
        return SimpleNamespace(module_state={"auth": {"hold_names_days": days}}, answered=lambda _name: False)

    assert rename_alone(db, ana, "Ioana Pop", nest=holding(0)) and not name_taken(db, "Ana Maria", but=dan)
    assert rename_alone(db, ana, "Ana Maria", nest=holding(180)) and name_taken(db, "Ioana-Pop", but=dan)
    assert not rename_alone(db, dan, "Ioana Pop", nest=holding(180)) and not name_taken(db, "Ioana Pop", but=ana)
    with db.session() as s:
        held = {(h.user_id, h.name) for h in s.scalars(select(HeldName))}
    assert held == {(ana, "Ioana Pop"), (dan, "Dan Munteanu")}  # not the name one did not get; one's own hinders no one
    for n in ("Barbu Unu", "Barbu Doi", "Barbu Trei", "Barbu Patru", "Barbu Cinci", "Barbu Sase"):
        assert rename_alone(db, ana, n, nest=holding(180))
    with db.session() as s, s.begin():
        held = [h.name for h in s.scalars(select(HeldName).where(HeldName.user_id == ana).order_by(HeldName.id))]
        assert len(held) == HELD_MOST and held[-1] == "Barbu Cinci" and "Ioana Pop" not in held
        s.execute(update(HeldName).values(until=HeldName.until - timedelta(days=181)))
    assert not name_taken(db, "Barbu Cinci", but=dan)
