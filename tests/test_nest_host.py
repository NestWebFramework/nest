"""nest-host (deploy/site/nest-host): the keeper's restarts, backups and upgrades on the
server, through nest-site; and the keeper's Server section, against a real helper whose
nest-site is a stand-in that only says what it was asked."""

from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user

from nest import create_app

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "deploy/site/nest-host"


def load_helper():
    loader = importlib.machinery.SourceFileLoader("nest_host_script", str(SCRIPT))
    spec = importlib.util.spec_from_loader("nest_host_script", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def helper(tmp_path, monkeypatch):
    nh = load_helper()
    etc, state = tmp_path / "etc", tmp_path / "state"
    etc.mkdir()
    token = "nh_" + "x" * 43
    (etc / "host.conf").write_text(
        f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=restart backup upgrade\n"
    )
    (etc / "gari.conf").write_text("PORT=8400\n")
    (etc / "regionalisme.conf").write_text("PORT=8200\n")
    fake = tmp_path / "nest-site"
    fake.write_text('#!/bin/sh\necho "nest-site $*"\nsleep 0.3\necho "· done"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(nh, "NEST_SITE", str(fake))
    monkeypatch.setattr(nh, "STATE", str(state))
    monkeypatch.setattr(nh, "_out", lambda command, timeout=10: (0, "active\n"))
    nh.Handler.config, nh.Handler.jobs, nh.Handler.failures = nh.Config(str(etc)), nh.Jobs(), {}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), nh.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield nh, f"http://127.0.0.1:{server.server_address[1]}", token, state
    server.shutdown()


def ask(url, token=None, method="GET", who=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if who:
        headers["X-Nest-Who"] = who
    request = urllib.request.Request(
        url, method=method, headers=headers, data=b"" if method == "POST" else None
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait(base, token, job_id):
    for _ in range(50):
        _code, job = ask(f"{base}/v1/jobs/{job_id}", token)
        if not job["running"]:
            return job
        time.sleep(0.1)
    raise AssertionError("the job never ended")


def test_it_wants_its_token(helper):
    _nh, base, token, _state = helper
    assert ask(f"{base}/v1/")[0] == 401
    assert ask(f"{base}/v1/", "nh_wrong")[0] == 401
    code, info = ask(f"{base}/v1/", token)
    assert code == 200 and info["sites"] == ["gari", "regionalisme"]
    assert info["allow"] == ["restart", "backup", "upgrade"]


def test_bad_tokens_behind_its_proxy_never_shut_the_keeper_out(helper):
    """Behind Caddy (or cloudflared) every request comes from 127.0.0.1: the bad tokens are counted by
    the address the proxy forwards, and a valid token is let in however many bad ones others sent (a
    new server's name, in the certificate logs, is scanned within minutes: host-vps-2, 2026-12-20)."""
    _nh, base, token, _state = helper

    def ask_from(addr, tok=None):
        headers = {"X-Forwarded-For": addr, **({"Authorization": f"Bearer {tok}"} if tok else {})}
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{base}/v1/", headers=headers), timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    codes = [ask_from("203.0.113.9", "nh_wrong") for _ in range(25)]
    assert codes[0] == 401 and codes[-1] == 429  # the scanner: shut out a minute
    assert ask_from("198.51.100.7", "nh_wrong") == 401  # another caller: counted on its own
    assert ask_from("203.0.113.9", token) == 200  # the keeper's token: let in all the same


def test_the_server_s_own_files_are_no_sites(helper):
    """/etc/nest/db.conf (the server's Postgres, made at an enrolment with it) is no site: it was listed as "db"."""
    nh, base, token, _state = helper
    (Path(nh.Handler.config.etc) / "db.conf").write_text("NETWORK=nest-db\n")
    assert ask(f"{base}/v1/", token)[1]["sites"] == ["gari", "regionalisme"]


def test_each_keepers_token_opens_it(helper, tmp_path):
    nh, base, token, _state = helper
    other = "nh_" + "o" * 43
    assert ask(f"{base}/v1/", other)[0] == 401
    (tmp_path / "etc" / "host.conf").write_text(
        f"TOKEN_SHA256={nh.kept(token)},{nh.kept(other)}\nBIND=127.0.0.1\nPORT=0\nALLOW=restart backup upgrade\n")
    nh.Handler.config = nh.Config(str(tmp_path / "etc"))
    assert ask(f"{base}/v1/", other)[0] == 200 and ask(f"{base}/v1/", token)[0] == 200
    assert ask(f"{base}/v1/", "nh_wrong")[0] == 401


def test_it_runs_only_listed_actions_on_known_sites(helper):
    _nh, base, token, state = helper
    assert ask(f"{base}/v1/sites/nowhere/restart", token, "POST")[0] == 404
    assert ask(f"{base}/v1/sites/..%2Fetc/restart", token, "POST")[0] == 404
    assert ask(f"{base}/v1/sites/gari/stop", token, "POST")[0] == 403  # not in ALLOW
    assert ask(f"{base}/v1/sites/gari/rm%20-rf", token, "POST")[0] in (403, 404)
    code, job = ask(f"{base}/v1/sites/gari/restart", token, "POST", who="admin@example.org")
    assert code == 202 and job["running"]
    # one job at a time per site
    assert ask(f"{base}/v1/sites/gari/backup", token, "POST")[0] == 409
    done = wait(base, token, job["id"])
    assert done["code"] == 0 and "nest-site restart gari" in done["output"]
    log = (state / "host-jobs.log").read_text()
    assert '"who": "admin@example.org"' in log and '"code": 0' in log
    code, gari = ask(f"{base}/v1/sites/gari", token)
    assert code == 200 and gari["active"] == "active" and gari["jobs"][0]["id"] == job["id"]


def test_it_refuses_a_public_address(tmp_path):
    nh = load_helper()
    (tmp_path / "host.conf").write_text(f"TOKEN_SHA256={nh.kept('nh_a')}\nBIND=0.0.0.0\n")
    with pytest.raises(SystemExit):
        nh.Config(str(tmp_path))
    (tmp_path / "host.conf").write_text(f"TOKEN_SHA256={nh.kept('nh_a')}\nBIND=8.8.8.8\n")
    with pytest.raises(SystemExit):
        nh.Config(str(tmp_path))
    (tmp_path / "host.conf").write_text("BIND=127.0.0.1\n")  # no token: it does not start
    with pytest.raises(SystemExit):
        nh.Config(str(tmp_path))


# --- the keeper's Server section ---------------------------------------------------------

STATUS = {  # what a well site's agent says
    "ok": True,
    "app": {"name": "gari", "title": "Gări", "version": "0.1.0"},
    "nest": "0.3.0",
    "python": "3.13",
    "production": True,
    "uptime_s": 60,
    "requests": {"total": 1, "errors": 0, "slow": 0, "last_error": None},
    "migrations": {"pending": []},
    "backups": {"count": 0},
    "databases": [],
    "disk": {"free_gb": 10, "total_gb": 20},
    "checks": {},
    "scope": "read",
}

KEEPER = """
module: {name: keeper, id: test.app.keeper, type: application, version: 0.1.0}
application: {title: Keeper, port: 8000, theme: base}
modules:
  - {name: keeper, route: /, config: {apps: "applications"}}
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
bind:
  nest.db: {providers: [db-sqlite]}
"""


def test_the_keeper_restarts_a_site_through_the_helper(helper, tmp_path, monkeypatch):
    from nest_keeper import sites

    _nh, base, token, _state = helper
    # the site's agent is not what is tried here: it answers as a well site
    monkeypatch.setattr(
        sites,
        "call",
        lambda url, tok, path, **kw: (
            _real_call(url, tok, path, **kw) if url == base else sites.Answer(True, 200, STATUS, 3)
        ),
    )
    root = tmp_path / "keeper"
    root.mkdir()
    (root / "module.yml").write_text(KEEPER, encoding="utf-8")
    env = {
        "NEST_APP_WORKSPACE": str(tmp_path / "kws"),
        "NEST_KEEPER__KEEPER__HOST_URL": base,
        "NEST_KEEPER__KEEPER__HOST_TOKEN": token,
    }
    app = create_app(root, environ=env)
    with TestClient(app) as c:
        create_user(
            app.state.nest.bindings.get("nest.db"),
            "admin@example.org",
            "correct horse battery",
            roles=("admin",),
        )
        c.get("/healthz")
        c.post(
            "/cont/login",
            data={
                "csrf_token": c.cookies["nest_csrf"],
                "email": "admin@example.org",
                "password": "correct horse battery",
            },
        )
        h = {"X-CSRF-Token": c.cookies["nest_csrf"]}
        bad = c.post(
            "/admin/keeper/sites/new",
            data={
                "name": "Gări",
                "url": "https://gari.example",
                "token": "na_x",
                "host_site": "../gari",
            },
            headers=h,
        )
        assert bad.status_code == 400
        c.post(
            "/admin/keeper/sites/new",
            data={
                "name": "Gări",
                "url": "https://gari.example",
                "token": "na_x",
                "host_site": "gari",
            },
            headers=h,
        )
        page = c.get("/admin/keeper/sites/1").text
        assert "nest-site@gari.service" in page and "Restart" in page and "Upgrade" in page
        assert "Roll back" not in page  # not in the helper's ALLOW
        assert c.post("/admin/keeper/sites/1/server/restart", headers=h).status_code == 409  # asked first
        r = c.post(
            "/admin/keeper/sites/1/server/restart", data={"confirmed": "yes"}, headers=h, follow_redirects=False
        )
        assert r.status_code == 303 and "/server/jobs/" in r.headers["location"]
        job_id = r.headers["location"].rsplit("/", 1)[1]
        wait(base, token, job_id)
        job_page = c.get(r.headers["location"]).text
        assert "nest-site restart gari" in job_page and "admin@example.org" in job_page
        assert "server.restart" in c.get("/admin/keeper/sites/1").text  # in the actions' log
        assert c.post("/admin/keeper/sites/1/server/format", headers=h).status_code == 404
        logs = c.get("/admin/keeper/sites/1/server/logs").text
        assert "active" in logs  # the stand-in journal


def _real_call(url, token, path, **kw):
    from nest_keeper.sites import Answer

    method, who = kw.get("method", "GET"), kw.get("who", "")
    code, data = ask(f"{url}/v1/{path}", token, method, who or None)
    return Answer(True, code, data, 1, "" if code < 300 else f"HTTP {code}")


def test_plain_http_only_near():
    from nest_keeper import host

    assert host.check_url("http://127.0.0.1:8090") is None
    assert host.check_url("http://172.17.0.1:8090") is None  # the Docker bridge
    assert host.check_url("http://host.example:8090") is not None
    assert host.check_url("https://host.example:8090") is None


def post(url, token, body):
    request = urllib.request.Request(
        url,
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        data=json.dumps(body).encode(),
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_a_world_is_moved_to_another_release_and_cloned_when_allowed(helper, tmp_path):
    nh, base, token, _state = helper
    etc = tmp_path / "etc"
    (etc / "alfa.conf").write_text(
        "KIND=world\nPULL=miraur/nest-sites\nTAG=voievodate-0.78.0\nPORT=8601\nRUN=docker\n"
    )
    (etc / "proba.conf").write_text(
        "KIND=world\nPULL=miraur/nest-sites\nTAG=voievodate-edge\nPORT=8602\nRUN=docker\n"
    )
    code, _ = post(f"{base}/v1/sites/alfa/retag", token, {"tag": "voievodate-0.80.0"})
    assert code == 403  # this host's ALLOW does not name it
    (etc / "host.conf").write_text(
        f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=retag clone\n"
    )
    nh.Handler.config = nh.Config(str(etc))
    code, job = post(f"{base}/v1/sites/alfa/retag", token, {"tag": "voievodate-0.80.0"})
    assert code == 202
    assert "nest-site retag alfa voievodate-0.80.0" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/sites/alfa/retag", token, {"tag": "../etc; rm"})[0] == 400
    assert post(f"{base}/v1/sites/gari/retag", token, {"tag": "x-1"})[0] == 409  # built, not pulled
    code, job = post(f"{base}/v1/sites/alfa/clone", token, {"to": "proba"})
    assert code == 202
    assert post(f"{base}/v1/sites/proba/restart", token, {})[0] in (403, 409)  # held meanwhile
    assert "nest-site clone alfa proba" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/sites/alfa/clone", token, {"to": "nowhere"})[0] == 400
    assert post(f"{base}/v1/sites/alfa/clone", token, {"to": "alfa"})[0] == 400
    code, state = ask(f"{base}/v1/sites/alfa", token)
    assert (
        code == 200
        and state["kind"] == "world"
        and state["release"] == "miraur/nest-sites:voievodate-0.78.0"
    )
    assert state["run"] == "docker"


def test_a_world_is_made_given_its_game_master_and_retired_when_allowed(
    helper, tmp_path, monkeypatch
):
    nh, base, token, _state = helper
    etc = tmp_path / "etc"
    world = {"site": "alfa", "image": "miraur/nest-sites", "tag": "voievodate-0.78.1", "port": 8601}
    assert post(f"{base}/v1/sites", token, world)[0] == 403  # ALLOW does not name create
    (etc / "host.conf").write_text(
        f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\n"
        "ALLOW=create account retire\nCREATE_RUN=docker\nCREATE_LOCAL=1\nDATA_ROOT=/srv/worlds\n"
    )
    nh.Handler.config = nh.Config(str(etc))
    code, job = post(f"{base}/v1/sites", token, world)
    assert code == 202
    out = wait(base, token, job["id"])["output"]
    assert (
        "nest-site create alfa --image miraur/nest-sites --tag voievodate-0.78.1 --port 8601" in out
    )
    assert "--run docker --start --local --data /srv/worlds/alfa" in out
    assert post(f"{base}/v1/sites", token, {**world, "site": "gari"})[0] == 409  # it exists
    assert post(f"{base}/v1/sites", token, {**world, "site": "Bad Name"})[0] == 400
    assert post(f"{base}/v1/sites", token, {**world, "site": "beta", "port": 80})[0] == 400
    assert post(f"{base}/v1/sites", token, {**world, "site": "beta", "tag": "x; rm -rf"})[0] == 400
    assert (
        post(f"{base}/v1/sites", token, {**world, "site": "beta", "db": "postgres"})[0] == 409
    )  # no db.conf
    (etc / "db.conf").write_text(
        "DB_ADMIN_URL=postgresql://postgres:x@127.0.0.1/postgres\nDB_SITE_HOST=pg:5432\n"
    )
    code, job = post(f"{base}/v1/sites", token, {**world, "site": "beta", "db": "postgres"})
    assert code == 202 and "--db postgres" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/sites", token, {**world, "site": "gama", "db": "oracle"})[0] == 400
    code, job = post(f"{base}/v1/sites", token, {**world, "site": "delta", "settings": {"saga.chapter": "unirea"}})
    assert code == 202 and "--set saga.chapter=unirea" in wait(base, token, job["id"])["output"]  # a world's chapter
    for bad in ({"saga.chapter": "x; rm -rf /"}, {"SAGA": "x"}, {"saga.chapter": 3}, ["saga.chapter"]):
        assert post(f"{base}/v1/sites", token, {**world, "site": "eta", "settings": bad})[0] == 400
    (etc / "alfa.conf").write_text(
        "KIND=world\nPULL=miraur/nest-sites\nTAG=voievodate-0.78.1\nPORT=8601\n"
    )
    code, job = post(
        f"{base}/v1/sites/alfa/account", token, {"email": "gm@voievodate.ro", "role": "gamemaster"}
    )
    assert (
        code == 202
        and "nest-site account alfa gm@voievodate.ro gamemaster"
        in wait(base, token, job["id"])["output"]
    )
    assert post(f"{base}/v1/sites/alfa/account", token, {"email": "nobody"})[0] == 400
    # a tester's one-time link (nest keys invite): no email; its days and name checked, never an option
    code, job = post(f"{base}/v1/sites/alfa/account", token, {"invite": True, "role": "tester", "days": 5, "name": "Ana P."})
    assert code == 202 and "nest-site account alfa --invite tester 5 1 Ana P." in wait(base, token, job["id"])["output"]
    code, job = post(f"{base}/v1/sites/alfa/account", token, {"invite": True, "role": "tester", "days": 14, "uses": 40})
    assert code == 202 and "nest-site account alfa --invite tester 14 40" in wait(base, token, job["id"])["output"]  # a group's
    for bad in ({"days": 0}, {"days": "7"}, {"days": True}, {"name": "--role admin"}, {"name": "x;rm"}, {"role": "Admin!"},
                {"uses": 0}, {"uses": 5000}, {"uses": "9"}):
        assert post(f"{base}/v1/sites/alfa/account", token, {"invite": True, "role": "tester", "days": 7, **bad})[0] == 400, bad
    code, job = post(f"{base}/v1/sites/alfa/retire", token, {})
    assert code == 202 and "nest-site retire alfa" in wait(base, token, job["id"])["output"]
    monkeypatch.setattr(
        nh,
        "_out",
        lambda command, timeout=10: (
            0,
            "voievodate-0.78.1 2026-11-29 10:00:00 +0200 EET abc\nvoievodate-edge 2026-11-29 11:00:00 +0200 EET def\n",
        ),
    )
    code, found = ask(f"{base}/v1/releases?repo=miraur/nest-sites", token)
    assert code == 200 and [r["tag"] for r in found["releases"]] == [
        "voievodate-0.78.1",
        "voievodate-edge",
    ]
    assert ask(f"{base}/v1/releases?repo=../x", token)[0] == 400


def test_it_wakes_a_machine_it_knows(tmp_path, monkeypatch):
    nh = load_helper()
    etc = tmp_path / "etc"
    etc.mkdir()
    token = "nh_" + "w" * 43
    (etc / "host.conf").write_text(
        f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\n"
        "WAKE=ai-box=64:00:6A:69:0A:9F\nWAKE_BROADCAST=192.168.100.255\n"
    )
    sent = []
    monkeypatch.setattr(nh, "magic_packet", lambda mac, broadcast: sent.append((mac, broadcast)))
    monkeypatch.setattr(nh, "STATE", str(tmp_path / "state"))
    nh.Handler.config, nh.Handler.jobs, nh.Handler.failures = nh.Config(str(etc)), nh.Jobs(), {}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), nh.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert ask(f"{base}/v1/wake/ai-box", None, "POST")[0] == 401
        assert ask(f"{base}/v1/wake", token) == (200, {"wake": ["ai-box"]})
        code, woke = ask(f"{base}/v1/wake/ai-box", token, "POST", who="ai-lab")
        assert code == 202 and woke["woke"] == "ai-box"
        assert sent == [("64:00:6a:69:0a:9f", "192.168.100.255")]
        assert ask(f"{base}/v1/wake/elsewhere", token, "POST")[0] == 404
    finally:
        server.shutdown()
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nWAKE=ai-box=nope\n")
    with pytest.raises(SystemExit):
        nh.Config(str(etc))


def test_the_magic_packet_is_six_ff_and_the_mac_sixteen_times(monkeypatch):
    import socket

    nh = load_helper()
    sent = []

    class Sock:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def setsockopt(self, *a):
            pass

        def sendto(self, data, where):
            sent.append((data, where))

    monkeypatch.setattr(socket, "socket", Sock)
    nh.magic_packet("64:00:6a:69:0a:9f", "192.168.100.255")
    data, where = sent[0]
    assert len(sent) == 3 and where == ("192.168.100.255", 9)
    assert data == b"\xff" * 6 + bytes.fromhex("64006a690a9f") * 16


def test_the_systemd_unit_joins_the_network_the_conf_names():
    """nest-site@.service runs the container itself: NETWORK (the AI box's "ai", a database
    server's) must reach docker run there too, Docker's default when the conf names none."""
    unit = (REPO / "deploy/site/nest-site@.service").read_text()
    assert "Environment=NETWORK=bridge" in unit
    assert unit.index("Environment=NETWORK=bridge") < unit.index(
        "EnvironmentFile=/etc/nest/%i.conf"
    )
    assert "--network ${NETWORK}" in unit


OLD_HOST = b"#!/usr/bin/env python3\n# nest-host, an older one\n"
OLD_SITE = b"#!/usr/bin/env bash\n# nest-site, an older one\n"
NEW_HOST = b"#!/usr/bin/env python3\n# nest-host, the keeper's\nVERSION = 2\n"
NEW_SITE = b"#!/usr/bin/env bash\n# nest-site, the keeper's\necho new\n"


def test_the_keeper_updates_a_server_s_scripts_when_allowed(helper, tmp_path, monkeypatch):
    from nest_keeper import host

    nh, base, token, _state = helper
    bin_dir = tmp_path / "opt-nest-bin"
    bin_dir.mkdir()
    (bin_dir / "nest-host").write_bytes(OLD_HOST)
    (bin_dir / "nest-site").write_bytes(OLD_SITE)
    monkeypatch.setattr(nh, "script_path", lambda name: str(bin_dir / name))
    restarted = []
    monkeypatch.setattr(nh, "restart", lambda: restarted.append(True))
    monkeypatch.setattr(host, "own_scripts", lambda: {"nest-host": NEW_HOST, "nest-site": NEW_SITE})
    monkeypatch.setattr(
        nh,
        "check_script",
        lambda name, data: "" if b"keeper's" in data or b"older" in data else "bad",
    )
    root = tmp_path / "keeper"
    root.mkdir()
    (root / "module.yml").write_text(KEEPER, encoding="utf-8")
    env = {
        "NEST_APP_WORKSPACE": str(tmp_path / "kws"),
        "NEST_KEEPER__KEEPER__HOST_URL": base,
        "NEST_KEEPER__KEEPER__HOST_TOKEN": token,
    }
    app = create_app(root, environ=env)
    with TestClient(app) as c:
        create_user(
            app.state.nest.bindings.get("nest.db"),
            "admin@example.org",
            "correct horse battery",
            roles=("admin",),
        )
        c.get("/healthz")
        c.post(
            "/cont/login",
            data={
                "csrf_token": c.cookies["nest_csrf"],
                "email": "admin@example.org",
                "password": "correct horse battery",
            },
        )
        h = {"X-CSRF-Token": c.cookies["nest_csrf"]}
        page = c.get("/admin/keeper/servers").text
        assert "diferă" in page or "differ" in page
        assert "self-update" in page and "Update the scripts" not in page  # ALLOW does not name it
        r = c.post(
            "/admin/keeper/servers/settings/update", data={"confirmed": "yes"}, headers=h, follow_redirects=False
        )
        assert (
            "self-update" in c.get(r.headers["location"]).text
            and (bin_dir / "nest-host").read_bytes() == OLD_HOST
        )
        # allowed now
        nh.Handler.config.allow = (*nh.Handler.config.allow, "self-update")
        assert "Update the scripts" in c.get("/admin/keeper/servers").text
        r = c.post(
            "/admin/keeper/servers/settings/update", data={"confirmed": "yes"}, headers=h, follow_redirects=False
        )
        assert "The scripts are in place" in c.get(r.headers["location"]).text
        assert (bin_dir / "nest-host").read_bytes() == NEW_HOST and (
            bin_dir / "nest-site"
        ).read_bytes() == NEW_SITE
        assert (bin_dir / "nest-site").stat().st_mode & 0o111  # still runs
        for _ in range(30):
            if restarted:
                break
            time.sleep(0.1)
        assert restarted  # then out, for systemd to start it on the new code
        page = c.get("/admin/keeper/servers").text  # the same as the keeper's now
        assert "the keeper&#39;s</span>" in page and "differ from" not in page and "diferă" not in page


def test_the_helper_refuses_scripts_that_do_not_check(helper, tmp_path, monkeypatch):
    import base64
    import hashlib

    nh, base, token, _state = helper
    bin_dir = tmp_path / "b"
    bin_dir.mkdir()
    (bin_dir / "nest-host").write_bytes(OLD_HOST)
    (bin_dir / "nest-site").write_bytes(OLD_SITE)
    monkeypatch.setattr(nh, "script_path", lambda name: str(bin_dir / name))
    monkeypatch.setattr(nh, "restart", lambda: None)

    def sent(name, data, digest=None):
        return {
            name: {
                "content": base64.b64encode(data).decode(),
                "sha256": digest or hashlib.sha256(data).hexdigest(),
            }
        }

    assert (
        nh.replace_scripts(sent("nest-host", NEW_HOST, "0" * 64))[0] == 400
    )  # its hash does not match
    assert (
        nh.replace_scripts(sent("nest-host", b"#!/bin/sh\nrm -rf /\n"))[0] == 400
    )  # not how it begins
    assert (
        nh.replace_scripts(sent("nest-host", b"#!/usr/bin/env python3\ndef (:\n"))[0] == 400
    )  # does not compile
    assert nh.replace_scripts(sent("other", NEW_HOST))[0] == 400  # not one of the two
    assert (bin_dir / "nest-host").read_bytes() == OLD_HOST  # nothing replaced
    assert nh.replace_scripts(sent("nest-host", NEW_HOST)) == (
        200,
        {"updated": ["nest-host"], "restarting": True},
    )
    state = nh.scripts_state()
    assert (
        state["nest-host"]["sha256"] == hashlib.sha256(NEW_HOST).hexdigest()
        and state["nest-host"]["writable"]
    )
    # a site's action of that name is not one: the host's own
    assert ask(f"{base}/v1/sites/gari/self-update", token, "POST")[0] == 404


def test_a_release_upgrades_the_sites_set_to_upgrade_on_their_own(helper, tmp_path, monkeypatch):
    from nest_keeper import releases, sites, tokens

    _nh, base, token, _state = helper
    root = tmp_path / "keeper"
    root.mkdir()
    (root / "module.yml").write_text(KEEPER, encoding="utf-8")
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "kws"), "NEST_KEEPER__KEEPER__HOST_URL": base, "NEST_KEEPER__KEEPER__HOST_TOKEN": token}
    app = create_app(root, environ=env)
    with TestClient(app) as c:
        db = app.state.nest.bindings.get("nest.db")
        seal = app.state.nest.module_state["keeper"]["seal"]
        auto = sites.add(db, seal, name="Gări", url="https://gari.example", kind="web", host_site="gari")
        hand = sites.add(db, seal, name="Regionalisme", url="https://reg.example", kind="web", host_site="regionalisme")
        other = sites.add(db, seal, name="Altul", url="https://altul.example", kind="web", host_site="altul")
        sites.edit(db, seal, auto, name="Gări", url="https://gari.example", agent="https://gari.example", token="",
                   enabled=True, host_site="gari", upgrades="auto")
        # one more of the same application by hand: told, not upgraded
        sites.edit(db, seal, hand, name="Regionalisme", url="https://reg.example", agent="https://reg.example", token="",
                   enabled=True, host_site="gari")
        reader, _t = tokens.create(db, "reader")
        releaser, _t = tokens.create(db, "nest-images", ("release",))
        body = {"app": "gari", "version": "0.2.0"}
        assert c.post("/api/v1/releases", json=body, headers={"Authorization": f"Bearer {reader}"}).status_code == 401
        r = c.post("/api/v1/releases", json=body, headers={"Authorization": f"Bearer {releaser}"})
        done = {x["site"]: x["did"] for x in r.json()["sites"]}
        assert r.status_code == 200 and done["Gări"].startswith("upgrading (job ") and done["Regionalisme"] == "available"
        assert "Altul" not in done  # another application
        job_id = done["Gări"].split("job ")[1].rstrip(")")
        assert "nest-site upgrade gari" in wait(base, token, job_id)["output"]
        assert sites.one(db, seal, hand).update == "0.2.0" and sites.one(db, seal, other).update == ""
        log = sites.actions_log(db, auto)
        assert log[0].action == "server.upgrade" and "release (token nest-images): gari 0.2.0" in log[0].who
        assert c.post("/api/v1/releases", json={"app": "../x", "version": "1"}, headers={"Authorization": f"Bearer {releaser}"}).status_code == 400
        assert c.get("/api/v1/servers", headers={"Authorization": f"Bearer {releaser}"}).status_code == 401  # it only announces


def test_a_sites_settings_are_set_in_its_environment_when_allowed(helper, tmp_path):
    """The keeper sets a site's own settings (a world's hand-off key): nest-site writes them in
    its environment file and restarts it; only plain values, and only when ALLOW names it."""
    nh, base, token, _state = helper
    etc = tmp_path / "etc"
    (etc / "alfa.conf").write_text("KIND=world\nPULL=miraur/nest-sites\nTAG=voievodate-0.80.0\nPORT=8601\nRUN=docker\n")
    body = {"settings": {"auth.handoff_key": "Abc-123_xyz"}}
    assert post(f"{base}/v1/sites/alfa/setting", token, body)[0] == 403
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=setting\n")
    nh.Handler.config = nh.Config(str(etc))
    code, job = post(f"{base}/v1/sites/alfa/setting", token, body)
    assert code == 202
    assert "nest-site setting alfa auth.handoff_key=Abc-123_xyz" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/sites/alfa/setting", token, {"settings": {"auth.handoff_key": "a b; rm -rf /"}})[0] == 400
    assert post(f"{base}/v1/sites/alfa/setting", token, {"settings": {"../x": "1"}})[0] == 400
    assert post(f"{base}/v1/sites/alfa/setting", token, {"settings": {}})[0] == 400


def test_a_games_shared_settings_are_written_for_its_worlds_only_when_allowed(helper, tmp_path):
    """A keeper of several games gives a server each game's shared settings (its seals): written
    to worlds.d/GAME.env, 0600, their values never in the audit log; a world made names its game."""
    import os
    import stat

    nh, base, token, state = helper
    etc = tmp_path / "etc"
    body = {"env": {"NEST_VOIEVODATE__LINEAGE__CHARTER_KEY": "s3cr3t-Value_1"}}
    assert post(f"{base}/v1/games/voievodate/env", token, body)[0] == 403
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=game-env create\n")
    nh.Handler.config = nh.Config(str(etc))
    code, said = post(f"{base}/v1/games/voievodate/env", token, body)
    assert code == 200 and said["names"] == ["NEST_VOIEVODATE__LINEAGE__CHARTER_KEY"]
    written = etc / "worlds.d" / "voievodate.env"
    assert written.read_text() == "NEST_VOIEVODATE__LINEAGE__CHARTER_KEY=s3cr3t-Value_1\n"
    assert stat.S_IMODE(os.stat(written).st_mode) == 0o600
    assert "s3cr3t" not in (state / "host-jobs.log").read_text()
    for bad in ({"env": {"PATH": "/tmp"}}, {"env": {"NEST_X": "a b; rm"}}, {"env": "x"}):
        assert post(f"{base}/v1/games/voievodate/env", token, bad)[0] == 400
    assert post(f"{base}/v1/games/..%2Fx/env", token, body)[0] in (400, 404)
    code, job = post(f"{base}/v1/sites", token, {"site": "alfa", "image": "miraur/nest-sites", "tag": "voievodate-0.80.0",
                                                 "port": 18601, "game": "voievodate"})
    assert code == 202 and "--game voievodate" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/sites", token, {"site": "beta", "image": "miraur/nest-sites", "tag": "voievodate-0.80.0",
                                            "port": 18602, "game": "../x"})[0] == 400


def test_a_site_gets_its_own_address_only_when_allowed(helper, tmp_path):
    """A server reached straight (a VPS, no tunnel): the keeper gives a world its hostname
    (Caddy, through nest-site address), or takes it off; only a plain hostname."""
    nh, base, token, _state = helper
    etc = tmp_path / "etc"
    (etc / "alfa.conf").write_text("KIND=world\nPULL=miraur/nest-sites\nTAG=voievodate-0.80.0\nPORT=8601\nRUN=docker\n")
    assert "address" not in nh.DEFAULT_ALLOW
    assert post(f"{base}/v1/sites/alfa/address", token, {"hostname": "alfa.voievodate.ro"})[0] == 403
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=address\n")
    nh.Handler.config = nh.Config(str(etc))
    code, job = post(f"{base}/v1/sites/alfa/address", token, {"hostname": "alfa.voievodate.ro"})
    assert code == 202
    assert "nest-site address alfa alfa.voievodate.ro" in wait(base, token, job["id"])["output"]
    code, job = post(f"{base}/v1/sites/alfa/address", token, {"off": True})
    assert code == 202 and "nest-site address alfa --off" in wait(base, token, job["id"])["output"]
    for bad in ("alfa.voievodate.ro; rm -rf /", "-x", "localhost", "ALFA.ro", "a" * 300 + ".ro"):
        assert post(f"{base}/v1/sites/alfa/address", token, {"hostname": bad})[0] == 400, bad


def test_a_release_is_pulled_ahead_and_a_world_given_its_memory_and_mirrors(helper, tmp_path):
    nh, base, token, _state = helper
    etc = tmp_path / "etc"
    (etc / "alfa.conf").write_text("KIND=world\nPULL=miraur/nest-sites\nTAG=voievodate-0.80.0\nPORT=8601\nRUN=docker\n")
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=pull resources\n")
    nh.Handler.config = nh.Config(str(etc))
    code, job = post(f"{base}/v1/pull", token, {"repo": "miraur/nest-sites", "tag": "voievodate-0.81.0"})
    assert code == 202
    assert "nest-site pull miraur/nest-sites voievodate-0.81.0" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/pull", token, {"repo": "miraur/nest-sites", "tag": "x; rm -rf /"})[0] == 400
    code, job = post(f"{base}/v1/forget", token, {"repo": "miraur/nest-sites", "tags": ["voievodate-0.78.1", "voievodate-0.79.0"]})
    assert code == 202  # older releases taken off its disk: allowed wherever pull is
    assert "nest-site forget miraur/nest-sites voievodate-0.78.1 voievodate-0.79.0" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/forget", token, {"repo": "miraur/nest-sites", "tags": ["x; rm -rf /"]})[0] == 400
    assert post(f"{base}/v1/forget", token, {"repo": "miraur/nest-sites", "tags": []})[0] == 400
    code, job = post(f"{base}/v1/sites/alfa/resources", token, {"memory": "3g", "env": {"NEST_ENGINE_MIRRORS": "2"}})
    assert code == 202
    assert "nest-site resources alfa MEMORY=3g NEST_ENGINE_MIRRORS=2" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/sites/alfa/resources", token, {"env": {"PATH": "/tmp"}})[0] == 400
    assert post(f"{base}/v1/sites/alfa/resources", token, {"memory": "lots"})[0] == 400
    code, job = post(f"{base}/v1/sites/alfa/resources", token, {"cpus": "3"})  # at most three cores (several worlds on a server)
    assert code == 202 and "nest-site resources alfa CPUS=3" in wait(base, token, job["id"])["output"]
    assert post(f"{base}/v1/sites/alfa/resources", token, {"cpus": "all"})[0] == 400


def test_a_worlds_mail_is_set_in_its_environment_and_never_said_back(helper, tmp_path):
    """The keeper gives a world its game's mail (its SMTP account, its sender, its contact address):
    nest-site mail writes them and restarts it; a line break or a shell's quote is refused; the
    job's record never gives its arguments back (the account's password)."""
    nh, base, token, _state = helper
    etc = tmp_path / "etc"
    (etc / "alfa.conf").write_text("KIND=world\nPULL=miraur/nest-sites\nTAG=voievodate-0.80.0\nPORT=8601\nRUN=docker\n")
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=mail\n")
    nh.Handler.config = nh.Config(str(etc))
    body = {"smtp_url": "smtp://9a1b2c%40smtp-brevo.com:p%40ss@smtp-relay.brevo.com:587",
            "mail_from": "Voievodate <admin@voievodate.ro>", "contact": "admin@voievodate.ro"}
    code, job = post(f"{base}/v1/sites/alfa/mail", token, body)
    assert code == 202
    done = wait(base, token, job["id"])
    assert "args" not in done and "nest-site mail alfa NEST_SMTP_URL=smtp://" in done["output"]  # (the fake echoes them)
    assert post(f"{base}/v1/sites/alfa/mail", token, {**body, "mail_from": "x\nNEST_EVIL=1"})[0] == 400
    assert post(f"{base}/v1/sites/alfa/mail", token, {**body, "smtp_url": "smtp://a'$(id)@h"})[0] == 400
    assert post(f"{base}/v1/sites/alfa/mail", token, {**body, "contact": "not an address"})[0] == 400


def test_a_server_that_allows_settings_allows_a_worlds_mail(helper, tmp_path):
    """A server enrolled before the mail action (its ALLOW written then, with setting): mail too."""
    nh, _base, token, _state = helper
    etc = tmp_path / "etc"
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=restart setting\n")
    assert "mail" in nh.Config(str(etc)).allow
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW=restart\n")
    assert "mail" not in nh.Config(str(etc)).allow


def test_an_old_archive_is_dropped_when_allowed_never_the_newest(helper, tmp_path):
    """POST /v1/sites/SITE/drop: an old archive deleted from its backups/ (its .sha256 too), only when ALLOW
    names drop; the newest always stays."""
    nh, base, token, _state = helper
    data = tmp_path / "gari-data"
    (data / "backups").mkdir(parents=True)
    (tmp_path / "etc" / "gari.conf").write_text(f"PORT=8400\nDATA={data}\n")
    old, new = "gari-20261201-030000.tar.gz", "gari-20261202-030000.tar.gz"
    for i, name in enumerate((old, new)):
        p = data / "backups" / name
        p.write_bytes(b"x" * 100)
        os.utime(p, (1_700_000_000 + i * 100, 1_700_000_000 + i * 100))
    (data / "backups" / f"{old}.sha256").write_text("abc  x\n")
    code, _ = post(f"{base}/v1/sites/gari/drop", token, {"archive": old})
    assert code == 403  # not in ALLOW
    (tmp_path / "etc" / "host.conf").write_text(
        (tmp_path / "etc" / "host.conf").read_text().replace("ALLOW=restart backup upgrade", "ALLOW=restart backup upgrade drop"))
    nh.Handler.config = nh.Config(str(tmp_path / "etc"))
    assert post(f"{base}/v1/sites/gari/drop", token, {"archive": new})[0] == 409  # the newest stays
    code, said = post(f"{base}/v1/sites/gari/drop", token, {"archive": old})
    assert code == 200 and said["freed"] == 100
    assert not (data / "backups" / old).exists() and not (data / "backups" / f"{old}.sha256").exists()
    assert post(f"{base}/v1/sites/gari/drop", token, {"archive": "../etc-20261201-030000.tar.gz"})[0] == 404


def _a_world(nh, etc, token, allow="retag resources"):
    (etc / "alfa.conf").write_text("KIND=world\nPULL=you/sites\nTAG=game-0.80.0\nPORT=8601\nRUN=docker\nMEMORY=3g\nCPUS=2.5\n")
    (etc / "alfa.env").write_text("NEST_SECRET_KEY=never-told\nNEST_ENGINE_MIRRORS=2\nSAGA_KEY=never-told-either\n")
    (etc / "host.conf").write_text(f"TOKEN_SHA256={nh.kept(token)}\nBIND=127.0.0.1\nPORT=0\nALLOW={allow}\n")
    nh.Handler.config = nh.Config(str(etc))


def test_a_retag_changes_how_a_site_runs_only_where_its_nest_site_can(helper, tmp_path):
    nh, base, token, _state = helper
    etc = tmp_path / "etc"
    _a_world(nh, etc, token)
    retag, asked = f"{base}/v1/sites/alfa/retag", {"tag": "game-0.81.0", "memory": "4g", "cpus": "", "env": {"NEST_WORKERS": "3"}}
    # a nest-site from before it would drop them without a word: refused, and not offered
    code, said = post(retag, token, asked)
    assert code == 409 and "update it" in said["error"]
    assert ask(f"{base}/v1/sites/alfa", token)[1]["retag_takes"] == []
    code, job = post(retag, token, {"tag": "game-0.81.0"})  # the retag alone as before
    assert code == 202 and "nest-site retag alfa game-0.81.0\n" in wait(base, token, job["id"])["output"]
    fake = tmp_path / "nest-site"
    fake.write_text(fake.read_text() + "# " + nh.RETAG_TAKES.decode() + "\n")
    assert ask(f"{base}/v1/sites/alfa", token)[1]["retag_takes"] == ["memory", "cpus", "env"]
    code, job = post(retag, token, asked)
    assert code == 202
    assert "nest-site retag alfa game-0.81.0 MEMORY=4g CPUS= NEST_WORKERS=3\n" in wait(base, token, job["id"])["output"]
    for bad in ({"memory": "lots"}, {"memory": 4}, {"memory": "4g\n"}, {"cpus": "all"}, {"cpus": "1;id"}, {"env": {"PATH": "/tmp"}},
                {"env": {"NEST_SECRET_KEY": "x"}}, {"env": {"NEST_WORKERS": "$(id)"}}, {"env": {"NEST_WORKERS": 3}}, {"env": ["x"]}):
        assert post(retag, token, {"tag": "game-0.81.0", **bad})[0] == 400, bad
    # where resources are not allowed, a retag is no way round it
    _a_world(nh, etc, token, allow="retag")
    assert post(retag, token, asked)[0] == 403 and post(retag, token, {"tag": "game-0.81.0"})[0] == 202
    assert ask(f"{base}/v1/sites/alfa", token)[1]["retag_takes"] == []


def test_it_tells_how_a_site_runs_and_nothing_else_of_its_environment(helper, tmp_path, monkeypatch):
    nh, base, token, _state = helper
    _a_world(nh, tmp_path / "etc", token)
    asked = []

    def docker(command, timeout=10):
        if command[1] != "inspect":
            return 0, "active\n"
        asked.append(command[3])
        return 0, f"true 41 {'a' * 64} {2 << 30} 1500000000 NEST_WORKERS=4 NEST_ENGINE_MIRRORS=1\n"

    monkeypatch.setattr(nh, "_out", docker)
    monkeypatch.setattr(nh, "container_memory", lambda container, pid: 1 << 30 if (container, pid) == ("a" * 64, "41") else None)
    code, state = ask(f"{base}/v1/sites/alfa", token)
    # what is set in its files, and what its container runs with in truth (they differ: a file changed by hand)
    assert code == 200 and state["resources"] == {
        "memory": "3g", "cpus": "2.5", "env": {"NEST_ENGINE_MIRRORS": "2", "NEST_WORKERS": None},
        "running": {"memory": 2 << 30, "used": 1 << 30, "cpus": "1.5", "env": {"NEST_ENGINE_MIRRORS": "1", "NEST_WORKERS": "4"}}}
    assert "never-told" not in json.dumps(state)
    # docker itself is asked for those two lines alone of the environment
    assert '{{if eq (printf "%.20s" .) "NEST_ENGINE_MIRRORS="}} {{.}}{{end}}{{if eq (printf "%.13s" .) "NEST_WORKERS="}} {{.}}{{end}}' in asked[-1]
    # a value that is no plain number is not told either; a site that does not run runs with nothing
    (tmp_path / "etc" / "alfa.env").write_text("NEST_WORKERS=never-told\n")
    monkeypatch.setattr(nh, "_out", lambda command, timeout=10: (1, "no such object"))
    state = ask(f"{base}/v1/sites/alfa", token)[1]
    assert state["resources"]["env"]["NEST_WORKERS"] is None and state["resources"]["running"] is None and "never-told" not in json.dumps(state)


def test_a_containers_memory_is_read_from_its_own_control_group(tmp_path):
    nh = load_helper()
    ours = "a" * 64
    for version, line, folder, used, cache in (
        ("v2", f"0::/system.slice/docker-{ours}.scope", f"system.slice/docker-{ours}.scope", "memory.current", "inactive_file"),
        ("v1", f"5:cpu:/x\n4:memory:/docker/{ours}", f"memory/docker/{ours}", "memory.usage_in_bytes", "total_inactive_file"),
    ):
        proc, cgroups = tmp_path / version / "proc", tmp_path / version / "cg"
        (proc / "41").mkdir(parents=True)
        (proc / "41" / "cgroup").write_text(line + "\n")
        (cgroups / folder).mkdir(parents=True)
        (cgroups / folder / used).write_text("1000\n")
        (cgroups / folder / "memory.stat").write_text(f"anon 700\n{cache} 300\n")
        assert nh.container_memory(ours, "41", str(proc), str(cgroups)) == 700
        assert nh.container_memory("b" * 64, "41", str(proc), str(cgroups)) is None  # that process is another's
        assert nh.container_memory(ours, "42", str(proc), str(cgroups)) is None and nh.container_memory("../x", "41") is None
