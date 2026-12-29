"""nest-to-postgres: a site's SQLite database moved onto a PostgreSQL server. What fails on the way puts the site back
as it was. docker, nest-site and curl are stand-ins that keep what they were asked; the copying itself is tested with
`nest restore` (tests/test_audit.py)."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/site/nest-to-postgres"
STAND_IN = '''#!%s
import json, os, sys
from pathlib import Path

box = Path(os.environ["BOX"])
name, args = Path(sys.argv[0]).name, sys.argv[1:]
said = " ".join(args)
asked = sys.stdin.read() if "-i" in args else ""
with open(box / "log", "a") as f:
    f.write(json.dumps([name, *args, asked]) + "\\n")
fails = os.environ.get("FAILS", "")
if name != "docker":
    sys.exit(0)
if "/src/release.json" in args:
    print(json.dumps({"application": "club"}))
elif args[0] == "inspect":
    sys.exit(1)  # no server yet
elif args[:2] == ["network", "inspect"]:
    print("172.30.0.0/16," if "-f" in args else "")
elif args[:2] == ["image", "inspect"]:
    print("NEST_APP=/src/app")
elif "psql" in said:
    if asked.strip() == "select 1":
        print(1)
elif "nest backup" in said:
    print("written: /data/backups/club-1.tar.gz")
elif "nest restore" in said:
    if fails == "copy":
        sys.exit(3)
    if "--network nest-db" in said:
        (box / "data/data/app.db").rename(box / "data/data/app.db.copied-to-postgres")
    else:  # put back
        (box / "data/data/app.db").write_text("as it was")
elif "python - NEST_CLUB__DB_POSTGRES__URL" in said:
    sys.exit(1 if fails == "count" else 0)
'''


@pytest.fixture
def box(tmp_path):
    (tmp_path / "bin").mkdir(), (tmp_path / "etc").mkdir(), (tmp_path / "data/data").mkdir(parents=True)
    for tool in ("docker", "nest-site", "curl"):
        p = tmp_path / "bin" / tool
        p.write_text(STAND_IN % sys.executable)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    (tmp_path / "data/data/app.db").write_text("as it was")
    (tmp_path / "etc/club.conf").write_text(f"PORT=8840\nRUN=docker\nIMAGE=nest-club\nDATA={tmp_path}/data\n")
    (tmp_path / "etc/club.env").write_text("NEST_TRUSTED_PROXIES=127.0.0.1\nNEST_SECRET_KEY=x")  # its last line without an end
    return tmp_path


def move(box, *args, **env):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env={
        "PATH": f"{box}/bin:{os.environ['PATH']}", "BOX": str(box), "NEST_ETC": f"{box}/etc", "PG_DATA": f"{box}/pg", "HEALTH_WAIT": "3", **env})


def files(box):
    return {p.name: p.read_text() for p in (box / "etc").iterdir() if p.name != "db.conf"}


def asked(box):
    return [json.loads(line) for line in (box / "log").read_text().splitlines()]


def test_check_changes_nothing(box):
    was = files(box)
    r = move(box, "club", "--check")
    assert r.returncode == 0 and "can move" in r.stdout and "a server would be made" in r.stdout
    assert files(box) == was and not (box / "etc/db.conf").exists() and not (box / "pg").exists()


def test_the_move(box):
    r = move(box, "club")
    assert r.returncode == 0, r.stderr
    env, conf = files(box)["club.env"], files(box)["club.conf"]
    url = re.search(r"^NEST_CLUB__DB_POSTGRES__URL=postgresql://w_club:([0-9a-f]{48})@nest-postgres:5432/w_club$", env, re.M)
    assert url and "\nNEST_SECRET_KEY=x\nNEST_BIND__NEST_DB=db-postgres\n" in env
    assert "NEST_TRUSTED_PROXIES=127.0.0.1,172.30.0.0/16\n" in env  # the proxy comes from the new network
    assert "NETWORK=nest-db" in conf and "DB=postgres" in conf and "PORT=8840" in conf
    assert set(files(box)) == {"club.env", "club.conf"}  # nothing left of the way there
    assert (box / "etc/db.conf").stat().st_mode & 0o077 == 0
    server = next(a for a in asked(box) if a[1:3] == ["run", "-d"])
    assert "127.0.0.1:5432:5432" in server  # reached from this machine alone
    words = [" ".join(a[:-1]) for a in asked(box)]
    assert not any(url[1] in w or "postgresql://" in w for w in words)  # no password on a command line
    steps = [next(i for i, w in enumerate(words) if s in w) for s in ("nest-site stop", "nest backup", "nest restore", "nest-site start")]
    assert steps == sorted(steps)


@pytest.mark.parametrize("fails", ["copy", "count"])
def test_what_fails_puts_the_site_back(box, fails):
    was = files(box)
    r = move(box, "club", FAILS=fails)
    assert r.returncode == 1 and "put back on its file" in r.stderr
    assert files(box) == was
    assert (box / "data/data/app.db").read_text() == "as it was" and not (box / "data/data/app.db.copied-to-postgres").exists()
    assert "drop database if exists w_club" in "".join(a[-1] for a in asked(box))
    assert [a[1] for a in asked(box) if a[0] == "nest-site"][-1] == "start"


def test_one_on_postgresql_already_is_left_alone(box):
    with open(box / "etc/club.env", "a") as f:
        f.write("\nNEST_BIND__NEST_DB=db-postgres\n")
    r = move(box, "club")
    assert r.returncode == 1 and "already" in r.stderr and not any(a[0] == "nest-site" for a in (asked(box) if (box / "log").exists() else []))
