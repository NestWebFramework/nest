"""A site that runs by a systemd unit of its own, given to nest-site and nest-host as it is
(nest-adopt): its unit is the one driven, its data folder's owner and .env are kept, and one that
is not healthy afterwards is put back. Docker, systemctl and curl are stand-ins that keep what
they were asked."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parents[1] / "deploy/site"

DOCKER = '''#!%s
import json, os, sys
from pathlib import Path
box = Path(os.environ["BOX"])
args = sys.argv[1:]
with open(box / "docker.log", "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[0] == "ps":
    print("nest-gari")
elif args[0] == "inspect":
    print("sha256:running")
elif args[0] == "run" and "backup" in args:
    print("kept /data/backups/gari-20270101-030000.tar.gz")
''' % sys.executable
SYSTEMCTL = '#!/bin/sh\necho "$@" >>"$BOX/systemctl.log"\n[ "$1" != is-active ] || echo active\n'
CURL = '#!/bin/sh\n[ ! -e "$BOX/sick" ] || [ ! -e "$NEST_ETC/gari.conf" ]\n'  # sick: only while adopted

UNIT = """[Service]
Environment=DATA={data}
Environment=IMAGE=you/sites:gari-latest
# ExecStartPre=-/snap/bin/docker rm -f another
ExecStartPre=-/snap/bin/docker pull ${{IMAGE}}
ExecStartPre=-/snap/bin/docker rm -f nest-gari
ExecStartPre=-/snap/bin/docker network create nest-transport
ExecStart=/bin/sh -c 'exec /snap/bin/docker run --rm --name nest-gari --network nest-transport \\
    -v ${{DATA}}:/data -p 127.0.0.1:8400:8000 --memory 1g \\
    ${{IMAGE}}'
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    for folder in ("bin", "etc", "units", "data", "state"):
        (tmp_path / folder).mkdir()
    for name, text in (("docker", DOCKER), ("systemctl", SYSTEMCTL), ("curl", CURL)):
        (tmp_path / "bin" / name).write_text(text)
        (tmp_path / "bin" / name).chmod(0o755)
    (tmp_path / "units/nest-gari.service").write_text(UNIT.format(data=tmp_path / "data"))
    for name, value in (
        ("BOX", tmp_path), ("NEST_ETC", tmp_path / "etc"), ("NEST_UNITS", tmp_path / "units"),
        ("NEST_STATE", tmp_path / "state"), ("HEALTH_WAIT", 1), ("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}"),
    ):
        monkeypatch.setenv(name, str(value))
    return tmp_path


def run(script, *args):
    return subprocess.run([str(SITE / script), *args], capture_output=True, text=True, timeout=30)


def said(box, name):
    path = box / f"{name}.log"
    return path.read_text().splitlines() if path.exists() else []


def test_a_site_is_taken_as_it_runs_and_let_go_again(box):
    done = run("nest-adopt", "gari")
    assert done.returncode == 0, done.stderr
    conf = (box / "etc/gari.conf").read_text().splitlines()[1:]
    assert conf == ["UNIT=nest-gari.service", "PULL=you/sites", "TAG=gari-latest", "PORT=8400", f"DATA={box / 'data'}"]
    dropin = (box / "units/nest-gari.service.d/nest-site.conf").read_text().splitlines()[2:]
    assert dropin == [
        "[Service]", "Environment=IMAGE=nest-gari:current", "ExecStartPre=",
        "ExecStartPre=-/snap/bin/docker rm -f nest-gari", "ExecStartPre=-/snap/bin/docker network create nest-transport",
    ]
    asked = [json.loads(x) for x in said(box, "docker")]
    assert ["tag", "sha256:running", "nest-gari:current"] in asked  # what it runs, nothing pulled
    assert not any(a[0] == "pull" for a in asked)
    assert "restart nest-gari.service" in said(box, "systemctl")
    assert run("nest-adopt", "gari").returncode == 1  # once

    assert run("nest-adopt", "--undo", "gari").returncode == 0
    assert not (box / "etc/gari.conf").exists() and not (box / "units/nest-gari.service.d").exists()
    assert (box / "units/nest-gari.service").read_text() == UNIT.format(data=box / "data")


def test_one_that_is_not_healthy_is_put_back(box):
    (box / "sick").touch()
    done = run("nest-adopt", "gari")
    assert done.returncode == 1 and "serving again, as before" in done.stderr
    assert not (box / "etc/gari.conf").exists() and not (box / "units/nest-gari.service.d").exists()
    assert said(box, "systemctl").count("restart nest-gari.service") == 2


def test_a_dry_run_writes_nothing_and_a_unit_of_another_shape_is_refused(box):
    assert run("nest-adopt", "--dry-run", "gari").returncode == 0
    assert not list((box / "etc").iterdir()) and not said(box, "docker") and not said(box, "systemctl")
    unit = box / "units/nest-gari.service"
    for without in ("Environment=IMAGE=you/sites:gari-latest\n", "-p 127.0.0.1:8400:8000", "--name nest-gari "):
        unit.write_text(UNIT.format(data=box / "data").replace(without, ""))
        assert run("nest-adopt", "gari").returncode == 1
    assert run("nest-adopt", "../gari").returncode == 1
    assert not list((box / "etc").iterdir()) and not said(box, "systemctl")


def test_nest_site_drives_its_own_unit(box):
    assert run("nest-adopt", "gari").returncode == 0
    env = box / "data/.env"
    env.write_text("NEST_SECRET_KEY=s3cret\n")
    env.chmod(0o600)
    assert run("nest-site", "restart", "gari").returncode == 0
    assert said(box, "systemctl")[-1] == "restart nest-gari.service"

    assert run("nest-site", "backup", "gari").returncode == 0
    ran = [a for a in map(json.loads, said(box, "docker")) if "backup" in a][-1]
    assert ran[ran.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}" and "--env-file" not in ran

    assert run("nest-site", "resources", "gari", "NEST_WORKERS=2").returncode == 0
    assert env.read_text() == "NEST_SECRET_KEY=s3cret\nNEST_WORKERS=2\n" and env.stat().st_mode & 0o777 == 0o600
    before = (box / "etc/gari.conf").read_text()
    for words in (("resources", "gari", "MEMORY=2g"), ("retire", "gari"), ("init", "gari")):
        assert "its own unit" in run("nest-site", *words).stderr
    assert (box / "etc/gari.conf").read_text() == before and env.exists()

    (box / "etc/gari.conf").write_text(before.replace("nest-gari.service", "ssh.service", 2))
    assert run("nest-site", "stop", "gari").returncode == 1  # only its own
    assert "stop ssh.service" not in said(box, "systemctl")


@pytest.fixture
def nh():
    loader = importlib.machinery.SourceFileLoader("nest_host_adopt", str(SITE / "nest-host"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_the_helper_names_its_own_unit_and_no_other(nh):
    assert nh.unit_of({"UNIT": "nest-gari.service"}, "gari") == "nest-gari.service"
    assert nh.unit_of({}, "gari") == nh.unit_of({"UNIT": "ssh.service"}, "gari") == "nest-site@gari.service"


def test_docker_from_the_snap_is_its_own_program(nh, tmp_path, monkeypatch):
    snap, login = tmp_path / "snap", tmp_path / "login"
    snap.mkdir()
    login.mkdir()
    (snap / "docker").write_text("#!/bin/sh\n")
    (snap / "docker").chmod(0o755)
    monkeypatch.delenv("DOCKER_CONFIG", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "none"))
    nh.find_docker(str(snap), str(login))
    assert nh.shutil.which("docker") == str(snap / "docker") and os.environ["DOCKER_CONFIG"] == str(login)
    other = tmp_path / "usual"
    other.mkdir()
    (other / "docker").write_text("#!/bin/sh\n")
    (other / "docker").chmod(0o755)
    monkeypatch.setenv("PATH", str(other))
    nh.find_docker(str(snap), str(login))
    assert os.environ["PATH"] == str(other)  # docker as usual: left alone
