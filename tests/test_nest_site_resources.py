"""nest-site retag with a change of how the site runs (its memory, its cores, its mirrors, its web
workers), in the same restart: a release that does not hold brings the old values back with it.
Docker and curl are stand-ins that keep what they were asked."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/site/nest-site"

DOCKER = '''#!%s
import json, os, sys
from pathlib import Path

box = Path(os.environ["BOX"])
state = json.loads((box / "state.json").read_text())
args = sys.argv[1:]
with open(box / "docker.log", "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[0] == "ps":
    print("nest-alfa" if state["running"] else "")
elif args[:2] == ["image", "inspect"]:
    image = state["images"].get(args[-1])
    if image is None:
        sys.exit(1)
    if "{{.Id}}" in args:
        print(image)
elif args[0] == "tag":
    state["images"][args[2]] = state["images"][args[1]]
elif args[0] == "inspect":
    print(state.get("fell", 0) if "{{.RestartCount}}" in args else state["running"])
elif args[0] in ("stop", "rm"):
    state["running"] = ""
elif args[0] == "run" and "-d" in args:
    state["running"] = state["images"][args[-1]]
    env = Path(args[args.index("--env-file") + 1]).read_text()
    option = lambda name: args[args.index(name) + 1] if name in args else None
    started = {"image": state["running"], "memory": option("--memory"), "cpus": option("--cpus"), "env": env}
    with open(box / "started.log", "a") as f:
        f.write(json.dumps(started) + "\\n")
elif args[0] == "run" and "backup" in args:
    if (box / "no-backup").exists():
        sys.exit(1)
    print("kept /data/backups/alfa-20270101-030000.tar.gz")
(box / "state.json").write_text(json.dumps(state))
''' % sys.executable

CURL = '''#!%s
import json, os, sys
from pathlib import Path

running = json.loads((Path(os.environ["BOX"]) / "state.json").read_text())["running"]
sys.exit(0 if running and running != "bad" else 22)
''' % sys.executable

CONF = "KIND=world\nPULL=you/sites\nTAG=game-1.0.0\nPORT=8601\nRUN=docker\nLOCAL=1\nHEALTH_WAIT=1\nDATA={data}\nMEMORY=3g\n"
ENV = "NEST_SECRET_KEY=s3cret\nNEST_ENGINE_MIRRORS=1\nNEST_OTHER=a b $c\n"


@pytest.fixture
def box(tmp_path):
    bin_, etc = tmp_path / "bin", tmp_path / "etc"
    bin_.mkdir()
    etc.mkdir()
    for name, text in (("docker", DOCKER), ("curl", CURL)):
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    (etc / "alfa.conf").write_text(CONF.format(data=tmp_path / "data"))
    (etc / "alfa.env").write_text(ENV)
    (etc / "alfa.env").chmod(0o600)
    images = {"you/sites:game-1.0.0": "old", "you/sites:game-1.1.0": "new", "you/sites:game-1.2.0": "bad", "nest-alfa:current": "old"}
    (tmp_path / "state.json").write_text(json.dumps({"running": "old", "images": images}))
    return tmp_path


def run(box, *args):
    env = {**os.environ, "PATH": f"{box / 'bin'}:{os.environ['PATH']}", "BOX": str(box),
           "NEST_ETC": str(box / "etc"), "NEST_STATE": str(box / "state")}
    for name in ("MEMORY", "CPUS", "NEST_RESOURCES_BACK"):
        env.pop(name, None)
    return subprocess.run([str(SCRIPT), *args], env=env, capture_output=True, text=True, check=False)


def starts(box):
    log = box / "started.log"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def files(box):
    return (box / "etc" / "alfa.conf").read_text(), (box / "etc" / "alfa.env").read_text()


def left(box):
    return sorted(p.name for p in (box / "etc").iterdir())


def test_a_retag_changes_how_it_runs_in_the_same_restart(box):
    done = run(box, "retag", "alfa", "game-1.1.0", "MEMORY=4g", "CPUS=2.5", "NEST_ENGINE_MIRRORS=2", "NEST_WORKERS=3")
    assert done.returncode == 0, done.stderr
    [once] = starts(box)  # one start alone
    assert (once["image"], once["memory"], once["cpus"]) == ("new", "4g", "2.5")
    assert "NEST_ENGINE_MIRRORS=2\n" in once["env"] and "NEST_WORKERS=3\n" in once["env"] and "NEST_ENGINE_MIRRORS=1" not in once["env"]
    conf, env = files(box)
    assert "TAG=game-1.1.0\n" in conf and "MEMORY=4g\n" in conf and "MEMORY=3g" not in conf and "CPUS=2.5\n" in conf
    assert "NEST_SECRET_KEY=s3cret\n" in env and "NEST_OTHER=a b $c\n" in env  # the rest as it was
    assert stat.S_IMODE((box / "etc" / "alfa.env").stat().st_mode) == 0o600
    assert left(box) == ["alfa.conf", "alfa.env"]  # no copy of its secrets left
    assert "s3cret" not in done.stdout + done.stderr


def test_a_retag_alone_leaves_how_it_runs(box):
    done = run(box, "retag", "alfa", "game-1.1.0")
    assert done.returncode == 0, done.stderr
    assert [(s["image"], s["memory"], s["cpus"], s["env"]) for s in starts(box)] == [("new", "3g", None, ENV)]


def test_a_release_that_does_not_hold_brings_the_old_values_back(box):
    before = files(box)
    done = run(box, "retag", "alfa", "game-1.2.0", "MEMORY=1g", "CPUS=1", "NEST_ENGINE_MIRRORS=4", "NEST_WORKERS=3")
    assert done.returncode != 0 and "back on game-1.0.0" in done.stderr
    first, back = starts(box)
    assert (first["image"], first["memory"]) == ("bad", "1g")
    # the old release started again with its old values, not only their files put back
    assert (back["image"], back["memory"], back["cpus"], back["env"]) == ("old", "3g", None, ENV)
    assert files(box) == before and left(box) == ["alfa.conf", "alfa.env"]


def test_an_upgrade_that_never_began_leaves_the_old_values(box):
    (box / "no-backup").touch()
    before = files(box)
    done = run(box, "retag", "alfa", "game-1.1.0", "MEMORY=4g", "NEST_WORKERS=3")
    assert done.returncode != 0 and starts(box) == []  # still running, untouched
    assert files(box) == before and left(box) == ["alfa.conf", "alfa.env"]


@pytest.mark.parametrize("bad", [
    "MEMORY=lots", "MEMORY=", "MEMORY=4g\nTAG=x", "MEMORY=$(id)", "CPUS=all", "CPUS=1;id", "PATH=/tmp", "NEST_SECRET_KEY=x",
    "NEST_WORKERS=1 2", "NEST_WORKERS=`id`", "NEST_WORKERS=3\nNEST_SECRET_KEY=x", "--no-pull", "",
])
def test_a_bad_value_changes_nothing(box, bad):
    before = files(box)
    for command in (("retag", "alfa", "game-1.1.0"), ("resources", "alfa")):
        done = run(box, *command, "MEMORY=4g", bad)
        assert done.returncode != 0 and f"{command[0]}: MEMORY=" in done.stderr
    assert files(box) == before and starts(box) == [] and left(box) == ["alfa.conf", "alfa.env"]


def test_a_retag_wants_a_tag_and_with_values_another_than_its_own(box):
    before = files(box)
    assert run(box, "retag", "alfa", "x|e id").returncode != 0 and run(box, "retag", "alfa", "x\ny").returncode != 0
    same = run(box, "retag", "alfa", "game-1.0.0", "MEMORY=4g")
    assert same.returncode != 0 and "nest-site resources" in same.stderr
    assert files(box) == before and starts(box) == []


def test_resources_alone_as_before(box):
    done = run(box, "resources", "alfa", "MEMORY=4g", "CPUS=3", "NEST_ENGINE_MIRRORS=2")
    assert done.returncode == 0, done.stderr
    assert [(s["image"], s["memory"], s["cpus"]) for s in starts(box)] == [("old", "4g", "3")]
    assert run(box, "resources", "alfa", "CPUS=", "NEST_ENGINE_MIRRORS=").returncode == 0  # its ceiling lifted, a line taken away
    conf, env = files(box)
    assert "CPUS" not in conf and "NEST_ENGINE_MIRRORS" not in env and "NEST_SECRET_KEY=s3cret\n" in env


def test_nest_host_knows_a_nest_site_that_takes_them():
    helper = (SCRIPT.parent / "nest-host").read_text()
    [mark] = re.findall(r'^RETAG_TAKES = b"(.+?)"', helper, re.M)
    assert mark in SCRIPT.read_text()


def test_the_data_go_back_whatever_the_tables_there_are(box):
    """After a release that changed the database (or into an empty one) production would refuse to open it: not asked while an
    archive is put back, neither by a rollback nor by a restore."""
    (box / "data" / "backups").mkdir(parents=True)
    archive = box / "data" / "backups" / "alfa-20270101-030000.tar.gz"
    archive.touch()
    assert run(box, "retag", "alfa", "game-1.2.0").returncode != 0  # does not hold: rolled back
    assert run(box, "restore", "alfa", str(archive)).returncode == 0
    said = [json.loads(line) for line in (box / "docker.log").read_text().splitlines()]
    put = [a for a in said if "restore" in a]
    assert len(put) == 2 and all(a[a.index("-e") + 1] == "NEST_MIGRATE=off" and "--env-file" in a for a in put)
    assert not any("NEST_MIGRATE=off" in a for a in said if "-d" in a)  # what serves asks as ever


def test_one_that_keeps_falling_is_not_waited_for(box):
    conf = box / "etc" / "alfa.conf"
    conf.write_text(conf.read_text().replace("HEALTH_WAIT=1\n", "HEALTH_WAIT=600\n"))
    state = json.loads((box / "state.json").read_text())
    (box / "state.json").write_text(json.dumps({**state, "fell": 5}))
    done = run(box, "retag", "alfa", "game-1.2.0")
    assert done.returncode != 0 and "nest-alfa fell 5 times" in done.stderr and "back on game-1.0.0" in done.stderr
    assert starts(box)[-1]["image"] == "old"
