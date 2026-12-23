"""A server that sleeps when idle (the AI box): the keeper shows its sites asleep, not down;
wakes it through the server beside it (whose nest-host sends the magic packet) before an
action, waits for it; and copies its backups while it is awake."""

from __future__ import annotations

import http.server
import json
import threading
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from nest_keeper import copies, host, sites
from nest_keeper.models import KeeperSite, utcnow
from test_agent import KEEPER
from test_keeper_backups import _sign_in

from nest import create_app

TOKEN = "nh_" + "k" * 43


class FakeHosts:
    """Two nest-hosts: server 2's (it wakes the box) and the box's (it answers once woken)."""

    def __init__(self):
        self.box_up = False
        self.woke = []
        hosts = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _reply(self, code, data):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if self.path.startswith("/box/"):
                    if not hosts.box_up:
                        self.close_connection = True
                        return self._reply(503, {"error": "asleep"})
                    return self._reply(200, {"host": "homeserver3", "sites": ["nest-lab"], "allow": ["upgrade"]})
                return self._reply(200, {"host": "homeserver2", "sites": [], "allow": []})

            def do_POST(self):  # noqa: N802
                if self.path == "/two/v1/wake/ai-box":
                    hosts.woke.append(self.headers.get("X-Nest-Who"))
                    hosts.box_up = True
                    return self._reply(202, {"woke": "ai-box"})
                if self.path.startswith("/box/v1/sites/nest-lab/") and hosts.box_up:
                    return self._reply(202, {"id": "job1", "running": True})
                return self._reply(404, {"error": "not found"})

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture
def keeper(tmp_path):
    root = tmp_path / "keeper"
    root.mkdir()
    (root / "module.yml").write_text(KEEPER, encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "kws")})
    hosts = FakeHosts()
    with TestClient(app) as c:
        _sign_in(c, app)
        c.db = app.state.nest.bindings.get("nest.db")
        c.seal = app.state.nest.module_state["keeper"]["seal"]
        c.hosts = hosts
        two = host.add_server(c.db, c.seal, name="server 2", url=f"{hosts.base}/two", token=TOKEN)
        c.box = host.add_server(
            c.db, c.seal, name="ai box", url=f"{hosts.base}/box", token=TOKEN,
            wake_via=str(two), wake_name="ai-box",
        )
        c.site = sites.add(
            c.db, c.seal, name="nest-lab", url="http://127.0.0.1:9", agent="http://127.0.0.1:9/_agent",
            token="na_" + "a" * 43, host_site="nest-lab", server_id=c.box,
        )
        yield c
    hosts.server.shutdown()


def test_a_sleeping_servers_site_is_asleep_not_down(keeper):
    sites.check(keeper.db, keeper.seal, keeper.site)
    site = sites.one(keeper.db, keeper.seal, keeper.site)
    assert site.state == "asleep" and "asleep" in site.problem
    page = keeper.get("/admin/keeper/").text
    assert "adormit" in page or "asleep" in page
    servers = keeper.get("/admin/keeper/servers").text
    assert "server 2" in servers and ("Trezește" in servers or "Wake" in servers)


def test_an_action_wakes_the_box_first_and_waits(keeper):
    assert host.awake(keeper.db, keeper.seal, keeper.box, "admin@example.org", wait=10, pause=lambda s: None) == ""
    assert keeper.hosts.woke == ["admin@example.org"]
    assert host.awake(keeper.db, keeper.seal, keeper.box, wait=10, pause=lambda s: None) == ""
    assert keeper.hosts.woke == ["admin@example.org"]  # awake already: not woken again


def test_the_wake_button(keeper):
    r = keeper.post(f"/admin/keeper/servers/{keeper.box}/wake", headers=keeper.h, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/admin/keeper/servers")
    said = keeper.get("/admin/keeper/servers").text
    assert "Pachetul a plecat" in said or "The packet went" in said
    assert keeper.hosts.woke


def test_a_server_cannot_wake_itself_and_needs_a_name(keeper):
    with pytest.raises(sites.SiteError):
        host.edit_server(keeper.db, keeper.seal, keeper.box, name="ai box", url=f"{keeper.hosts.base}/box", wake_via=str(keeper.box), wake_name="ai-box")
    with pytest.raises(sites.SiteError):
        host.add_server(keeper.db, keeper.seal, name="x", url=f"{keeper.hosts.base}/x", token=TOKEN, wake_via="1", wake_name="Bad Name!")


def test_its_backups_are_due_when_it_is_awake(keeper):
    sites.check(keeper.db, keeper.seal, keeper.site)
    assert copies.due_awake(keeper.db) == []  # asleep: not now
    with keeper.db.session() as s, s.begin():
        row = s.get(KeeperSite, keeper.site)
        row.up, row.asleep, row.fetched_at = True, False, utcnow() - timedelta(days=2)
    assert copies.due_awake(keeper.db) == [keeper.site]
    with keeper.db.session() as s, s.begin():
        s.get(KeeperSite, keeper.site).fetched_at = utcnow()
    assert copies.due_awake(keeper.db) == []
