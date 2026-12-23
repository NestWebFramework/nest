"""The keeper: Nest's applications, their plans and problems, whether they run, the packages."""

import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user
from nest_keeper import applications

from nest import create_app

REPO = Path(__file__).resolve().parents[1]

APP = """
module: {name: keeper, id: test.app.keeper, type: application, version: 0.1.0}
application: {title: Keeper, port: 8000, theme: base}
modules:
  - name: keeper
    route: /
    config: {apps: "APPS"}
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
bind:
  nest.db: {providers: [db-sqlite]}
"""


GAME = REPO.parent / "voievodate"  # voievodate's repo, checked out beside nest
SITES = [
    "gari",
    "morlaca",
    "regionalisme",
    "transilpedia",
]  # each in a repo of its own, beside nest
OWN = [REPO.parent / s for s in SITES if (REPO.parent / s / "module.yml").exists()]


def test_every_application_is_found_and_planned():
    apps = {a.name: a for a in applications([REPO / "applications"])}
    assert {"hello", "keeper"} <= set(apps)
    assert not ({"voievodate", *SITES} & set(apps))  # they live in repos of their own


def missing_only(problems):
    """A site's problems, here, may only be packages Nest's own environment lacks (a site's
    private packages are installed in the site's environment, not in Nest's)."""
    lines = [x for p in problems for x in p.splitlines()[1:]]
    return all(
        "installed" in x or "part of" in x or "is not known" in x for x in lines
    )  # a type its engine brings (a subsystem), unknown without the engine


@pytest.mark.skipif(len(OWN) < len(SITES), reason="not every site's repo is checked out")
def test_the_sites_in_their_own_repos_are_found_and_planned():
    apps = {a.name: a for a in applications([REPO / "applications", *OWN])}
    for site in SITES:
        assert site in apps and missing_only(apps[site].problems), (site, apps[site].problems)
    assert apps["gari"].port == 8400


@pytest.mark.skipif(not (GAME / "module.yml").exists(), reason="no voievodate checkout")
def test_a_game_in_its_own_repo_is_found_and_planned():
    apps = {a.name: a for a in applications([REPO / "applications", GAME])}
    voievodate = apps["voievodate"]
    assert voievodate.port == 8500 and missing_only(voievodate.problems), voievodate.problems


def test_an_application_is_planned_in_order():
    apps = {a.name: a for a in applications([REPO / "applications"])}
    hello = apps["hello"]
    assert hello.port == 8100 and not hello.problems, hello.problems
    names = [u["name"] for u in hello.units]
    assert names.index("auth") < names.index("forum") and hello.bindings["nest.db"] == ["db-sqlite"]


def test_a_broken_application_shows_its_problems(tmp_path):
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "module.yml").write_text(
        "module: {name: broken, id: x.broken, type: application, version: 0.1.0}\n"
        "application: {port: 9999}\nmodules:\n  - {name: nowhere}\n",
        encoding="utf-8",
    )
    (broken,) = [a for a in applications([tmp_path]) if a.name == "broken"]
    assert broken.problems and "nowhere" in " ".join(broken.problems)


def test_the_keepers_pages(tmp_path):
    root = tmp_path / "keeper"
    root.mkdir()
    (root / "module.yml").write_text(
        textwrap.dedent(APP).replace(
            "APPS", str(REPO / "applications")
        ),
        encoding="utf-8",
    )
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    with TestClient(app) as c:
        assert c.get("/", follow_redirects=False).headers["location"] == "/admin/keeper/"
        db = app.state.nest.bindings.get("nest.db")
        create_user(db, "ed@example.ro", "correct horse battery", roles=("editor",))
        create_user(db, "root@example.ro", "correct horse battery", roles=("admin",))
        c.get("/healthz")

        def sign_in(email):
            c.cookies.clear()
            c.get("/healthz")
            c.post(
                "/cont/login",
                data={
                    "csrf_token": c.cookies["nest_csrf"],
                    "email": email,
                    "password": "correct horse battery",
                },
            )

        sign_in("ed@example.ro")
        assert c.get("/admin/keeper/").status_code == 403  # the admin role only
        sign_in("root@example.ro")
        assert "Watch a site" in c.get("/admin/keeper/").text  # the dashboard of watched sites
        page = c.get("/admin/keeper/apps").text
        assert "/admin/keeper/app/hello" in page and ("runs" in page or "stopped" in page)
        detail = c.get("/admin/keeper/app/hello").text
        assert "Start order" in detail and "forum" in detail and "nest.db" in detail
        assert c.get("/admin/keeper/app/nowhere").status_code == 404
        packages = c.get("/admin/keeper/packages").text
        assert "nest.module.admin" in packages


def make_keeper(tmp_path):
    root = tmp_path / "keeper"
    root.mkdir()
    (root / "module.yml").write_text(
        textwrap.dedent(APP).replace(
            "APPS", str(REPO / "applications")
        ),
        encoding="utf-8",
    )
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


def test_the_rest_api_answers_only_to_a_token(tmp_path):
    from nest_keeper import rest as keeper_api
    from nest_keeper import tokens
    from nest_keeper.models import KeeperToken
    from sqlalchemy import select

    keeper_api._failures.clear()
    app = make_keeper(tmp_path)
    db = app.state.nest.bindings.get("nest.db")
    secret, t = tokens.create(db, "orchestrator")
    with TestClient(app) as c:
        assert c.get("/api/v1/apps").status_code == 401
        assert c.get("/api/v1/apps").headers["www-authenticate"].startswith("Bearer")
        assert (
            c.get("/api/v1/apps", headers={"Authorization": "Bearer nk_wrong"}).status_code == 401
        )
        auth = {"Authorization": f"Bearer {secret}"}
        r = c.get("/api/v1/", headers=auth)
        assert (
            r.status_code == 200
            and r.json()["token"]["name"] == "orchestrator"
            and r.headers["cache-control"] == "no-store"
        )
        eco = c.get("/api/v1/ecosystem", headers=auth).json()
        assert (
            eco["name"] == "nest"
            and eco["kind"] == "web"
            and {"module", "application"} <= set(eco["types"])
        )
        apps = {a["name"]: a for a in c.get("/api/v1/apps", headers=auth).json()["apps"]}
        assert apps["hello"]["port"] == 8100 and apps["hello"]["running"] in (True, False)
        one = c.get("/api/v1/apps/hello", headers=auth).json()
        assert one["bindings"]["nest.db"] == ["db-sqlite"] and any(
            u["name"] == "forum" for u in one["units"]
        )
        assert c.get("/api/v1/apps/nowhere", headers=auth).status_code == 404
        assert any(
            p["name"] == "keeper"
            for p in c.get("/api/v1/packages", headers=auth).json()["packages"]
        )
        with db.session() as s:
            row = s.scalar(select(KeeperToken))
            assert (
                row.digest != secret
                and secret not in row.prefix + row.digest
                and row.last_used_at is not None
            )
        tokens.revoke(db, t.id)
        assert c.get("/api/v1/", headers=auth).status_code == 401
        for _ in range(25):
            c.get("/api/v1/", headers={"Authorization": "Bearer nk_guess"})
        assert c.get("/api/v1/", headers={"Authorization": "Bearer nk_guess"}).status_code == 429
    keeper_api._failures.clear()


def test_tokens_in_the_panel_are_shown_once(tmp_path):
    from nest_keeper import rest as keeper_api

    keeper_api._failures.clear()
    app = make_keeper(tmp_path)
    with TestClient(app) as c:
        create_user(
            app.state.nest.bindings.get("nest.db"),
            "root@example.ro",
            "correct horse battery",
            roles=("admin",),
        )
        c.get("/healthz")
        c.post(
            "/cont/login",
            data={
                "csrf_token": c.cookies["nest_csrf"],
                "email": "root@example.ro",
                "password": "correct horse battery",
            },
        )
        h = {"X-CSRF-Token": c.cookies["nest_csrf"]}
        page = c.post("/admin/keeper/tokens", data={"name": "orchestrator"}, headers=h).text
        import re

        (secret,) = re.findall(r"<code>(nk_[A-Za-z0-9_-]{20,})</code>", page)
        assert secret not in c.get("/admin/keeper/tokens").text  # never shown again
        assert c.get("/api/v1/", headers={"Authorization": f"Bearer {secret}"}).status_code == 200
        assert c.get("/api/v1/").status_code == 401  # a signed-in browser's cookie is not a token
        asked = c.post("/admin/keeper/tokens/1/revoke", headers={**h, "Accept": "text/html"})  # not confirmed: the question, nothing done
        assert asked.status_code == 200 and "Revoke orchestrator?" in asked.text
        assert c.get("/api/v1/", headers={"Authorization": f"Bearer {secret}"}).status_code == 200
        c.post("/admin/keeper/tokens/1/revoke", data={"confirmed": "yes"}, headers=h)
        assert c.get("/api/v1/", headers={"Authorization": f"Bearer {secret}"}).status_code == 401
        assert c.post("/admin/keeper/tokens", data={"name": ""}, headers=h).status_code == 400


def test_the_rest_api_shares_the_servers_tunnels_and_no_secret(tmp_path):
    from nest_keeper import host, tokens
    from nest_keeper import rest as keeper_api

    keeper_api._failures.clear()
    app = make_keeper(tmp_path)
    db = app.state.nest.bindings.get("nest.db")
    secret, _t = tokens.create(db, "game keeper")
    with TestClient(app) as c:
        host.add_server(db, app.state.nest.module_state["keeper"]["seal"], name="Server 2",
                        url="https://host.example.org", token="nh_" + "s" * 43, access_id="abc.access",
                        access_secret="very-secret", tunnel="7a1e2b3c-4d5e-4f60-8a9b-0c1d2e3f4a5b")
        assert c.get("/api/v1/servers").status_code == 401
        r = c.get("/api/v1/servers", headers={"Authorization": f"Bearer {secret}"})
        (s,) = r.json()["servers"]
        assert s["name"] == "Server 2" and s["url"] == "https://host.example.org"
        assert s["tunnel"] == "7a1e2b3c-4d5e-4f60-8a9b-0c1d2e3f4a5b"
        assert "nh_" not in r.text and "very-secret" not in r.text and "access" not in r.text  # no secret


def test_a_server_s_tunnel_is_kept_shown_and_kept_on_saving(tmp_path):
    from nest_keeper import host

    app = make_keeper(tmp_path)
    db = app.state.nest.bindings.get("nest.db")
    with TestClient(app):
        seal = app.state.nest.module_state["keeper"]["seal"]
        sid = host.add_server(db, seal, name="Server 2", url="https://host.example.org",
                              token="nh_" + "s" * 43, tunnel="7A1E2B3C-4D5E-4F60-8A9B-0C1D2E3F4A5B")
        assert host.server(db, seal, sid).tunnel == "7a1e2b3c-4d5e-4f60-8a9b-0c1d2e3f4a5b"  # what the page shows
        host.edit_server(db, seal, sid, name="Server 2", url="https://host.example.org",
                         tunnel=host.server(db, seal, sid).tunnel)
        assert host.server(db, seal, sid).tunnel == "7a1e2b3c-4d5e-4f60-8a9b-0c1d2e3f4a5b"


def test_sites_are_grouped_nested_and_imported(tmp_path):
    from nest_keeper import groups, sites

    app = make_keeper(tmp_path)
    db = app.state.nest.bindings.get("nest.db")
    with TestClient(app) as c:
        seal = app.state.nest.module_state["keeper"]["seal"]
        ids = {n: sites.add(db, seal, name=n, url=u, kind="web") for n, u in (
            ("Gări", "https://gari.ro"), ("Transportul", "https://transportul.ro"),
            ("nest-lab", "https://ai.example.org"), ("Morlaca", "https://morlaca.ro"))}
        got = groups.import_text(db, """
Public
  Transport: gari.ro, Transportul
  Regional: morlaca
Internal
\tInfrastructure: nest-lab, nowhere.example
""")
        assert got["made"] == 5 and sorted(got["placed"]) == ["Gări", "Morlaca", "Transportul", "nest-lab"]
        assert got["missing"] == ["nowhere.example"]
        tree = groups.tree(db)
        assert [(g.path, g.depth) for g in tree] == [
            ("Public", 0), ("Public › Transport", 1), ("Public › Regional", 1),
            ("Internal", 0), ("Internal › Infrastructure", 1)]
        again = groups.import_text(db, "Public\n  Transport: gari")
        assert again["made"] == 0  # the groups already there are reused
        by = {g.path: g for g in tree}
        import pytest

        with pytest.raises(sites.SiteError):  # never inside one of its own
            groups.edit(db, by["Public"].id, name="Public", parent_id=by["Public › Transport"].id)
        secs = groups.sections(tree, sites.listing(db, seal))
        public = next(s for s in secs if s.group and s.group.name == "Public")
        assert sum(public.counts.values()) == 3 and public.sites == []  # its groups' sites counted
        groups.remove(db, by["Public › Transport"].id)
        assert {s.name: s.group_id for s in sites.listing(db, seal)}["Gări"] == by["Public"].id  # up a level
        create_user(db, "root@example.ro", "correct horse battery", roles=("admin",))
        c.get("/healthz")
        c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": "root@example.ro",
                                    "password": "correct horse battery"})
        page = c.get("/admin/keeper/").text
        assert page.index("Public") < page.index("Gări") < page.index("Internal") < page.index("nest-lab")
        assert "Morlaca" not in c.get("/admin/keeper/?q=gari").text  # found by its address
        groups.fold(db, by["Internal"].id)
        assert "nest-lab" not in c.get("/admin/keeper/").text.split("Internal", 1)[1]  # folded: its sites hidden
        h = {"X-CSRF-Token": c.cookies["nest_csrf"]}
        c.post(f"/admin/keeper/sites/{ids['Morlaca']}/edit", headers=h,
               data={"name": "Morlaca", "url": "https://morlaca.ro", "agent": "https://morlaca.ro",
                     "enabled": "true", "group_id": str(by["Internal › Infrastructure"].id)})
        assert {s.name: s.group_id for s in sites.listing(db, seal)}["Morlaca"] == by["Internal › Infrastructure"].id
        assert "Infrastructure" in c.get("/admin/keeper/groups").text
