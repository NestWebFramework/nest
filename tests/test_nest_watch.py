"""nest-watch (deploy/site/nest-watch): a server's own watch over its sites, run against a
stand-in world, an ntfy topic and a mail server that keep what they were told."""

from __future__ import annotations

import http.server
import os
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/site/nest-watch"
pytestmark = pytest.mark.skipif(shutil.which("curl") is None, reason="nest-watch needs curl")


class World(http.server.BaseHTTPRequestHandler):
    up = True

    def log_message(self, *a):  # noqa: ANN002
        pass

    def do_GET(self):  # noqa: N802
        ok = World.up and self.path in ("/joc/status.json", "/healthz")
        body = b'{"worlds": [{"slug": "voievodate"}]}' if ok else b"{}"
        self.send_response(200 if ok else 503)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Topic(http.server.BaseHTTPRequestHandler):
    posted: list = []

    def log_message(self, *a):  # noqa: ANN002
        pass

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        Topic.posted.append((dict(self.headers), body))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


def smtp_server(mails: list) -> int:
    """A mail server that takes everything (no TLS): what it was given, kept."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()

    def serve():
        while True:
            conn, _ = sock.accept()
            f = conn.makefile("rwb")
            f.write(b"220 stub\r\n")
            f.flush()
            data, rcpt = [], []
            while line := f.readline():
                cmd = line.decode().strip()
                if cmd.upper().startswith("DATA"):
                    f.write(b"354 go\r\n")
                    f.flush()
                    while (part := f.readline()) not in (b".\r\n", b""):
                        data.append(part.decode())
                    mails.append({"rcpt": rcpt, "data": "".join(data)})
                    f.write(b"250 ok\r\n")
                elif cmd.upper().startswith("RCPT"):
                    rcpt.append(cmd)
                    f.write(b"250 ok\r\n")
                elif cmd.upper().startswith("QUIT"):
                    f.write(b"221 bye\r\n")
                    f.flush()
                    break
                else:
                    f.write(b"250 ok\r\n")
                f.flush()
            conn.close()

    threading.Thread(target=serve, daemon=True).start()
    return sock.getsockname()[1]


def serve(handler):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def watch(tmp_path):
    World.up, Topic.posted = True, []
    world, topic = serve(World), serve(Topic)
    mails: list = []
    smtp = smtp_server(mails)
    etc, state = tmp_path / "etc", tmp_path / "state"
    etc.mkdir()
    (etc / "alfa.conf").write_text(f"PORT={world.server_address[1]}\nKIND=world\n")
    (etc / "watch.conf").write_text(
        f"NTFY_URL=http://127.0.0.1:{topic.server_address[1]}/vps-alerts\nWATCH_DOWN_AFTER=2\nWATCH_REPEAT_HOURS=6\n"
        f"SMTP_URL=smtp://127.0.0.1:{smtp}\nSMTP_STARTTLS=no\nMAIL_FROM=vps@example.org\nMAIL_TO=admin@example.org\n"
    )

    def run(*args):
        env = {**os.environ, "NEST_ETC": str(etc), "NEST_STATE": str(state)}
        return subprocess.run([str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60, check=False)

    yield run, state / "watch" / "alfa", mails
    world.shutdown()
    topic.shutdown()


def test_a_world_down_is_said_once_again_after_hours_and_when_it_answers(watch):
    run, state, mails = watch
    assert run("check").returncode == 0 and not Topic.posted
    World.up = False
    run("check")
    assert not Topic.posted  # one failed check is not yet an alert
    run("check")
    assert len(Topic.posted) == 1 and len(mails) == 1
    headers, body = Topic.posted[0]
    assert headers["Priority"] == "high" and "alfa" in headers["Title"] and "does not answer" in headers["Title"]
    assert "failed 2 checks" in body and "admin@example.org" in mails[0]["rcpt"][0] and "From: vps@example.org" in mails[0]["data"]
    run("check")
    assert len(Topic.posted) == 1  # said once
    state.write_text("fails=3\nsent=1\n")  # said long ago
    run("check")
    assert len(Topic.posted) == 2 and "still" in Topic.posted[1][0]["Title"]
    World.up = True
    run("check")
    assert len(Topic.posted) == 3 and Topic.posted[2][0]["Priority"] == "low" and "answers again" in Topic.posted[2][0]["Title"]
    run("check")
    assert len(Topic.posted) == 3 and state.read_text() == "fails=0\nsent=0\n"
    assert "0 failed" in run("status").stdout


def test_a_test_message_goes_on_every_channel(watch):
    run, _state, mails = watch
    done = run("test")
    assert done.returncode == 0 and len(Topic.posted) == 1 and len(mails) == 1 and "a test" in Topic.posted[0][0]["Title"]


def test_a_site_in_maintenance_is_not_asked_and_its_failures_not_counted(watch):
    """nest-site's flag (STATE/watch/SITE.maint, a time to come): the site stopped on purpose is not
    asked, nothing said; once the time has passed its failures count again from nothing."""
    import time

    run, state, _mails = watch
    flag = state.parent / "alfa.maint"
    World.up = False
    run("check")  # one failure before the upgrade
    flag.write_text(f"{int(time.time()) + 300}\n")
    for _ in range(3):
        assert run("check").returncode == 0
    assert not Topic.posted and state.read_text() == "fails=0\nsent=0\n"
    assert "in maintenance till" in run("status").stdout
    flag.write_text(f"{int(time.time()) - 1}\n")  # its grace over, still down
    run("check")
    assert not Topic.posted  # counted from then: one is not yet an alert
    run("check")
    assert len(Topic.posted) == 1 and "does not answer" in Topic.posted[0][0]["Title"]
    flag.write_text("not a time\n")
    run("check")
    assert len(Topic.posted) == 1  # a flag it cannot read holds nothing (said once already)


def test_nest_site_flags_a_site_in_maintenance_while_it_stops_it_and_a_grace_after(tmp_path):
    """nest-site stop/restart/upgrade/retag/restore/rollback: the flag holds nest-watch off while it
    runs (NEST_MAINT_MAX_MINUTES) and NEST_MAINT_GRACE_MINUTES after it ends, done or failed."""
    import time

    script = Path(__file__).resolve().parents[1] / "deploy/site/nest-site"
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    # docker, a stand-in that says what the flag held while nest-site was at work
    (bin_ / "docker").write_text('#!/bin/sh\ncat "$NEST_STATE/watch/alfa.maint" >> "$LOG" 2>/dev/null\nexit 0\n')
    (bin_ / "docker").chmod(0o755)
    etc, state = tmp_path / "etc", tmp_path / "state"
    etc.mkdir()
    (etc / "alfa.conf").write_text(f"KIND=world\nPULL=miraur/nest-sites\nTAG=t\nPORT=8601\nRUN=docker\nDATA={tmp_path / 'data'}\n")
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "NEST_ETC": str(etc), "NEST_STATE": str(state),
           "LOG": str(tmp_path / "log"), "NEST_MAINT_GRACE_MINUTES": "7", "NEST_MAINT_MAX_MINUTES": "45"}
    env.pop("NEST_MAINT_HELD", None)

    def run(*args):
        return subprocess.run([str(script), *args], env=env, capture_output=True, text=True,
                              timeout=60, check=False)

    begun = time.time()
    assert run("stop", "alfa").returncode == 0
    held = [int(x) for x in (tmp_path / "log").read_text().split()]
    assert held and all(begun + 45 * 60 - 5 <= t <= time.time() + 45 * 60 for t in held)  # while it runs
    till = int((state / "watch" / "alfa.maint").read_text())
    assert begun + 7 * 60 - 5 <= till <= time.time() + 7 * 60  # its grace after
    (state / "watch" / "alfa.maint").unlink()
    failed = run("restore", "alfa", str(tmp_path / "no-such.tar.gz"))
    assert failed.returncode != 0 and (state / "watch" / "alfa.maint").exists()  # failed: its grace all the same
    (state / "watch" / "alfa.maint").unlink()
    run("backup", "alfa")  # a backup does not stop it: no flag
    assert not (state / "watch" / "alfa.maint").exists()
