"""Running for real: the production check, backups and restores, old folders redirected,
assets kept by caches, and only the site's own hosts answered."""

import tarfile
import textwrap

import pytest
from fastapi.testclient import TestClient
from nest_content import service
from nest_content.service import EntryData

from nest import create_app
from nest.ops import RestoreError, backup, check, restore

APP = """
module: {name: sat, id: test.app.sat, type: application, version: 0.1.0}
application: {title: Satul, port: 8000, theme: base}
modules:
  - {name: content, route: /}
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: media, route: /media}
  - {name: redirects}
bind:
  nest.db: {providers: [db-sqlite]}
  nest.search: {providers: [search-sqlite]}
  nest.storage: {providers: [storage-local]}
redirect_prefixes:
  /wp-content/uploads/: /media/uploads/
"""

KEY = "k" * 40


def make(tmp_path, **env):
    root = tmp_path / "site"
    root.mkdir(exist_ok=True)
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"), **env})


def test_an_old_folder_is_sent_on_with_the_rest_of_its_path(tmp_path):
    with TestClient(make(tmp_path)) as c:
        r = c.get("/wp-content/uploads/2012/12/a.jpg?x=1", follow_redirects=False)
        assert r.status_code == 301 and r.headers["location"] == "/media/uploads/2012/12/a.jpg?x=1"
        assert c.get("/wp-content/uploads/", follow_redirects=False).status_code == 404


def test_versioned_assets_are_kept_for_a_year(tmp_path):
    with TestClient(make(tmp_path)) as c:
        css = c.get("/assets/content/content.css?v=0.1.0")
        assert css.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert (
            c.get("/assets/content/content.css").headers["cache-control"] == "public, max-age=3600"
        )


def test_only_the_sites_hosts_are_answered(tmp_path):
    app = make(tmp_path, NEST_ALLOWED_HOSTS="satul.ro, www.satul.ro")
    with TestClient(app, base_url="https://satul.ro") as c:
        assert c.get("/healthz").status_code == 200
        assert c.get("/healthz", headers={"host": "evil.example.com"}).status_code == 400
        assert c.get("/healthz", headers={"host": "localhost"}).status_code == 200


def test_the_check_names_what_production_lacks(tmp_path):
    with TestClient(make(tmp_path)) as c:
        report = check(c.app.state.nest)
    text = "\n".join(f"{f.level} {f.text}" for f in report.findings)
    assert report.failed
    assert "fail NEST_ENV is not production" in text
    assert "fail NEST_SECRET_KEY" in text
    assert "warn NEST_ALLOWED_HOSTS" in text
    assert "warn no backup yet" in text and "warn 0 administrator" in text
    assert "ok SQLite app.db: journal wal" in text


def test_ready_for_production(tmp_path):
    with TestClient(make(tmp_path)):  # in development it migrates; production asks for it
        pass
    app = make(tmp_path, NEST_ENV="production", NEST_SECRET_KEY=KEY, NEST_ALLOWED_HOSTS="satul.ro")
    with TestClient(app, base_url="https://satul.ro"):
        nest = app.state.nest
        nest.settings.set("content.site_url", "https://satul.ro")
        from nest_auth.sessions import create_user

        create_user(
            nest.bindings.get("nest.db"), "a@satul.ro", "correct horse battery", roles=("admin",)
        )
        backup(nest)
        report = check(nest)
    assert not report.failed, [f.text for f in report.findings if f.level == "fail"]
    assert not [f for f in report.findings if f.level == "warn"]


def test_a_backup_comes_back_whole(tmp_path):
    app = make(tmp_path)
    with TestClient(app) as c:
        nest = app.state.nest
        db, search, storage = (
            nest.bindings.get(k) for k in ("nest.db", "nest.search", "nest.storage")
        )
        types = nest.module_state["content"]["types"]
        service.save_entry(
            db, search, types, EntryData(type="page", title="Istoria", status="published")
        )
        storage.put("uploads/poza.jpg", b"\xff\xd8 poza", "image/jpeg")
        storage.put("_sized/640/uploads/poza.jpg.webp", b"made again", "image/webp")
        (nest.workspace / ".env").write_text("NEST_SECRET_KEY=" + KEY)
        archive = backup(nest, keep=1)
        assert c.get("/istoria/").status_code == 200  # the site ran on while it was taken
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert "backup.json" in names and "workspace/data/app.db" in names
    assert "workspace/data/search.db" in names
    assert "workspace/media/uploads/poza.jpg" in names
    assert not [n for n in names if n.endswith(".env") or "_sized" in n or n.endswith("-wal")]

    with pytest.raises(RestoreError, match="already holds data"):
        restore("sat", archive, tmp_path / "ws")
    with pytest.raises(RestoreError, match="not 'other'"):
        restore("other", archive, tmp_path / "elsewhere")
    fresh = tmp_path / "fresh"
    meta = restore("sat", archive, fresh)
    assert meta["application"] == "sat"
    assert (fresh / "media/uploads/poza.jpg").read_bytes() == b"\xff\xd8 poza"
    root = tmp_path / "site"
    with TestClient(create_app(root, environ={"NEST_APP_WORKSPACE": str(fresh)})) as c:
        assert c.get("/istoria/").status_code == 200


def test_the_machines_own_health_checks_stay_out_of_the_access_log():
    import logging

    from nest.serve import QuietChecks

    quiet = QuietChecks()

    def line(ip, path):
        return logging.LogRecord(
            "uvicorn.access",
            20,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            (ip, "GET", path, "1.1", 200),
            None,
        )

    assert not quiet.filter(line("127.0.0.1:47248", "/healthz"))  # Docker's, every 30 s
    assert quiet.filter(line("5.13.247.38:0", "/healthz"))  # from outside: kept
    assert quiet.filter(line("43.173.1.1:0", "/cfr/"))  # a visitor: kept


def test_every_footer_says_what_runs(monkeypatch):
    from nest.host import nest_credit, release

    monkeypatch.delenv("NEST_REVISION", raising=False)
    assert release("gari", "0.1.1").startswith("gari 0.1.1 · Nest ")
    monkeypatch.setenv("NEST_REVISION", "c81f0c3-2db07e4")
    running = release("gari", "0.1.1")
    assert running.endswith(" · c81f0c3-2db07e4")

    class T:
        locale = "ro"

        def gettext(self, key):
            return key

    html = str(nest_credit(T(), running))
    assert 'class="nest-release">gari 0.1.1 · Nest ' in html and "c81f0c3-2db07e4" in html


def test_nest_site_makes_an_instance_on_a_release_and_lists_it(tmp_path):
    """nest-site create: a world's (an instance's) .conf on a release, its secret, its data
    folder; list: every site and instance here, its kind and release (docker a stand-in)."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    script = Path(__file__).resolve().parents[1] / "deploy/site/nest-site"
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "docker").write_text("#!/bin/sh\necho \"$*\" >> \"$DOCKER_LOG\"\nexit 0\n")
    (bin_ / "docker").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_}:{os.environ['PATH']}",
        "NEST_ETC": str(tmp_path / "etc"),
        "NEST_STATE": str(tmp_path / "state"),
        "DOCKER_LOG": str(tmp_path / "docker.log"),
    }
    made = subprocess.run(
        [str(script), "create", "alfa", "--image", "miraur/nest-sites", "--tag", "voievodate-0.78.0",
         "--port", "8601", "--kind", "world", "--run", "docker", "--local",
         "--data", str(tmp_path / "data" / "alfa")],
        env=env, capture_output=True, text=True, check=False,
    )
    assert made.returncode == 0, made.stderr
    conf = (tmp_path / "etc" / "alfa.conf").read_text()
    for line in ("KIND=world", "PULL=miraur/nest-sites", "TAG=voievodate-0.78.0", "PORT=8601",
                 "RUN=docker", "LOCAL=1", "HEALTH_WAIT=600"):  # a large land takes minutes to be founded
        assert line in conf
    assert "NEST_SECRET_KEY=" in (tmp_path / "etc" / "alfa.env").read_text()
    assert (tmp_path / "data" / "alfa").is_dir()
    again = subprocess.run([str(script), "create", "alfa", "--image", "x", "--port", "1"],
                           env=env, capture_output=True, text=True, check=False)
    assert again.returncode != 0 and "exists already" in again.stderr
    listed = subprocess.run([str(script), "list"], env=env, capture_output=True, text=True, check=True)
    assert "alfa" in listed.stdout and "world" in listed.stdout and "voievodate-0.78.0" in listed.stdout
    # its port: the loopback's only; never *, which believes the leftmost X-Forwarded-For (a
    # visitor's own); the proxy's hop alone: the loopback, and docker's gateway (a stand-in: none said)
    assert "NEST_TRUSTED_PROXIES=127.0.0.1,::1,172.16.0.0/12\n" in (tmp_path / "etc" / "alfa.env").read_text()
    (tmp_path / "etc" / "worlds.env").write_text("NEST_OLD__KEY=first-game\n")
    (tmp_path / "etc" / "worlds.d").mkdir()
    (tmp_path / "etc" / "worlds.d" / "principate.env").write_text("NEST_PRINCIPATE__LINEAGE__CHARTER_KEY=its-own\n")
    made = subprocess.run(
        [str(script), "create", "domn", "--image", "miraur/nest-sites", "--tag", "principate-0.1.0", "--port", "8701",
         "--kind", "world", "--run", "docker", "--local", "--game", "principate", "--data", str(tmp_path / "data" / "domn")],
        env=env, capture_output=True, text=True, check=False,
    )
    assert made.returncode == 0, made.stderr
    domn = (tmp_path / "etc" / "domn.env").read_text()
    assert "NEST_PRINCIPATE__LINEAGE__CHARTER_KEY=its-own" in domn and "first-game" not in domn  # its game's seals
    assert "GAME=principate" in (tmp_path / "etc" / "domn.conf").read_text()


def test_nest_site_gives_a_site_its_own_address_through_caddy(tmp_path):
    """nest-site address: on a server reached straight (a VPS), Caddy serves the hostname and
    streams to the site's port; --off and retire take it away (caddy, systemctl stand-ins)."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    script = Path(__file__).resolve().parents[1] / "deploy/site/nest-site"
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for tool in ("docker", "caddy", "systemctl"):
        (bin_ / tool).write_text(f"#!/bin/sh\necho \"{tool} $*\" >> \"$LOG\"\nexit 0\n")
        (bin_ / tool).chmod(0o755)
    etc = tmp_path / "etc"
    etc.mkdir()
    (etc / "alfa.conf").write_text(f"KIND=world\nPULL=miraur/nest-sites\nTAG=t\nPORT=8601\nRUN=docker\nDATA={tmp_path / 'data'}\n")
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "NEST_ETC": str(etc),
           "NEST_STATE": str(tmp_path / "state"), "LOG": str(tmp_path / "log"), "CADDY_SITES": str(tmp_path / "caddy")}
    run = lambda *a: subprocess.run([str(script), *a], env=env, capture_output=True, text=True, check=False)  # noqa: E731
    made = run("address", "alfa", "alfa.voievodate.ro")
    assert made.returncode == 0, made.stderr
    caddy = (tmp_path / "caddy" / "alfa.caddy").read_text()
    assert "alfa.voievodate.ro {" in caddy and "reverse_proxy 127.0.0.1:8601" in caddy and "flush_interval -1" in caddy
    assert "systemctl reload caddy" in (tmp_path / "log").read_text()
    assert run("address", "alfa", "alfa.voievodate.ro; rm -rf /").returncode != 0
    assert run("address", "alfa", "-x").returncode != 0
    assert run("address", "alfa", "--off").returncode == 0 and not (tmp_path / "caddy" / "alfa.caddy").exists()
    assert run("address", "alfa", "alfa.voievodate.ro").returncode == 0
    retired = run("retire", "alfa")
    assert retired.returncode == 0, retired.stderr
    assert not (tmp_path / "caddy" / "alfa.caddy").exists()


def test_a_postgres_database_is_backed_up_and_put_back(tmp_path):
    """With the Postgres client at hand and a database to try (NEST_TEST_POSTGRES_URL), a backup
    carries the bound Postgres database (pg_dump) and a restore puts it back (pg_restore)."""
    import os  # noqa: PLC0415
    import shutil  # noqa: PLC0415

    url = os.environ.get("NEST_TEST_POSTGRES_URL", "")
    if not url or not shutil.which("pg_dump"):
        pytest.skip("no Postgres to try (NEST_TEST_POSTGRES_URL) or no pg_dump here")
    import textwrap  # noqa: PLC0415

    from sqlalchemy import text  # noqa: PLC0415

    from nest import create_app  # noqa: PLC0415
    from nest.ops import backup, restore, server_urls  # noqa: PLC0415

    root = tmp_path / "app"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent("""
        module: {name: pgapp, id: test.app.pgapp, type: application, version: 0.1.0}
        application: {title: Pg, port: 8000, theme: base}
        modules: []
        bind:
          nest.db: {providers: [db-postgres]}
    """))
    env = {"NEST_APP_WORKSPACE": str(tmp_path / "ws"), "NEST_PGAPP__DB_POSTGRES__URL": url}
    app = create_app(root, environ=env)
    db = app.state.nest.bindings.get("nest.db")
    with db.engine().begin() as conn:
        conn.execute(text("drop table if exists kept; create table kept (n int); insert into kept values (7)"))
    archive = backup(app.state.nest)
    with db.engine().begin() as conn:
        conn.execute(text("update kept set n = 0"))
    meta = restore("pgapp", archive, tmp_path / "ws", force=True, urls=server_urls(app.state.nest))
    assert meta["restored_databases"] == ["db-postgres"]
    with db.engine().connect() as conn:
        assert conn.execute(text("select n from kept")).scalar() == 7


def test_the_visitors_address_is_the_one_the_proxy_added_not_one_written_by_the_visitor():
    """NEST_TRUSTED_PROXIES as nest-site writes it: through Cloudflare, X-Forwarded-For is what
    the visitor sent with the address Cloudflare saw appended; the proxy's hop (docker's gateway)
    is trusted, so the rightmost untrusted address is taken. With *, the forged leftmost one was."""
    import asyncio  # noqa: PLC0415

    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware  # noqa: PLC0415

    def seen(trusted: str, peer: str, forwarded: str) -> str:
        got = {}

        async def app(scope, receive, send):
            got["client"] = scope["client"][0]

        scope = {"type": "http", "client": (peer, 5000), "headers": [(b"x-forwarded-for", forwarded.encode())]}
        asyncio.run(ProxyHeadersMiddleware(app, trusted)(scope, None, None))
        return got["client"]

    written = "127.0.0.1,::1,172.16.0.0/12"
    forged = "6.6.6.6, 203.0.113.9"  # the visitor wrote 6.6.6.6; Cloudflare added 203.0.113.9
    assert seen(written, "172.17.0.1", forged) == "203.0.113.9"
    assert seen(written, "127.0.0.1", "203.0.113.9") == "203.0.113.9"  # Caddy: the visitor alone
    assert seen(written, "198.51.100.7", forged) == "198.51.100.7"  # not through the proxy: believed nothing
    assert seen("*", "172.17.0.1", forged) == "6.6.6.6"  # what * did
