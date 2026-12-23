"""The keeper's pages: a risky act asked first, a server that hangs holding no page, what the code
says in the reader's language."""

from __future__ import annotations

import json
import re
import socket
import time
from pathlib import Path

import pytest
from nest_keeper import host, quick, sites, words
from test_keeper_sleep import TOKEN, keeper  # noqa: F401 - its keeper, its servers

HTML = {"Accept": "text/html"}  # as a browser asks
LOCALES = Path(words.__file__).parent / "locales"


@pytest.fixture
def hanging():
    """An address that takes a connection and never answers."""
    s = socket.create_server(("127.0.0.1", 0))
    yield f"http://127.0.0.1:{s.getsockname()[1]}"
    s.close()


@pytest.mark.parametrize("lang", ["ro", "en"])
def test_every_text_the_code_says_has_its_translation(lang):
    known = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
    assert [p for p in words.PATTERNS if p not in known] == []
    for p in words.PATTERNS:  # the parts it names are the ones it was given
        assert set(re.findall(r"\{(\w+)\}", known[p])) <= set(re.findall(r"\{(\w+)\}", p)), p


def test_what_the_code_says_is_turned_with_its_reason():
    said = json.loads((LOCALES / "ro.json").read_text(encoding="utf-8"))
    ro = lambda text, **p: said.get(text, text).format(**p) if p else said.get(text, text)  # noqa: E731
    assert words.phrases.say(ro, "no answer: timed out") == "niciun răspuns: n-a răspuns la timp"
    assert words.phrases.say(ro, "agent: at most 300 characters") == "agent: cel mult 300 de caractere"
    assert words.phrases.say(ro, "disk full on /dev/sda1") == "disk full on /dev/sda1"  # a server's own words
    assert words.phrases.say(ro, "HTTP 409: alfa has a job running") == "pe alfa se lucrează deja: așteaptă să se termine"
    assert words.phrases.say(ro, "HTTP 502: disk full") == "disk full"
    began = time.monotonic()
    words.phrases.say(ro, "on " * 3000)  # a long output is not searched
    assert time.monotonic() - began < 0.2


@pytest.mark.parametrize("act", ["stop", "restart", "upgrade", "rollback"])
def test_a_risky_act_is_asked_first(keeper, act, monkeypatch):  # noqa: F811
    started = []
    monkeypatch.setattr(host, "awake", lambda *a, **k: "")
    monkeypatch.setattr(host, "start", lambda h, site, action, who: started.append(action) or sites.Answer(True, 202, {"id": "j1"}))
    at = f"/admin/keeper/sites/{keeper.site}/server/{act}"
    r = keeper.post(at, headers=keeper.h | HTML, follow_redirects=False)
    assert r.status_code == 200 and 'name="confirmed" value="yes"' in r.text and started == []
    r = keeper.post(at, data={"confirmed": "yes"}, headers=keeper.h, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/server/jobs/j1") and started == [act]


def test_a_backup_is_made_at_one_press(keeper, monkeypatch):  # noqa: F811
    monkeypatch.setattr(host, "awake", lambda *a, **k: "")
    monkeypatch.setattr(host, "start", lambda h, site, action, who: sites.Answer(True, 202, {"id": "j2"}))
    r = keeper.post(f"/admin/keeper/sites/{keeper.site}/server/backup", headers=keeper.h, follow_redirects=False)
    assert r.status_code == 303


def test_a_site_is_forgotten_only_when_confirmed(keeper):  # noqa: F811
    at = f"/admin/keeper/sites/{keeper.site}/delete"
    assert keeper.post(at, headers=keeper.h | HTML).status_code == 200
    assert sites.one(keeper.db, keeper.seal, keeper.site) is not None
    keeper.post(at, data={"confirmed": "yes"}, headers=keeper.h)
    assert sites.one(keeper.db, keeper.seal, keeper.site) is None


def test_a_server_that_hangs_holds_no_page(keeper, hanging):  # noqa: F811
    quick.forget()
    host.add_server(keeper.db, keeper.seal, name="stuck", url=hanging, token=TOKEN)
    stuck = next(x.id for x in host.servers(keeper.db, keeper.seal) if x.name == "stuck")
    site = sites.add(keeper.db, keeper.seal, name="far", url="https://far.example", agent=f"{hanging}/_agent",
                     token="na_" + "a" * 43, host_site="far", server_id=stuck)
    for page in ("servers", f"sites/{site}", f"sites/{site}/backups", f"sites/{site}/server/restore",
                 f"sites/{site}/server/logs", f"sites/{site}/server/jobs/j1", f"sites/{site}/findings"):
        began = time.monotonic()
        r = keeper.get(f"/admin/keeper/{page}")
        assert r.status_code == 200, page
        assert time.monotonic() - began < quick.LIMIT + 1.5, page


def test_a_jobs_page_is_followed_in_its_part_alone(keeper, monkeypatch):  # noqa: F811
    job = {"id": "j1", "site": "nest-lab", "action": "upgrade", "who": "root", "running": True, "code": None,
           "output": "building", "started_at": "2026-12-01T10:00:00+00:00", "finished_at": None}
    monkeypatch.setattr(host, "job", lambda h, job_id: sites.Answer(True, 200, job))
    at = f"/admin/keeper/sites/{keeper.site}/server/jobs/j1"
    page = keeper.get(at).text
    assert f'data-follow="{at}"' in page and "follow.js" in page and "building" in page
    part = keeper.get(at, headers={"HX-Request": "true"}).text
    assert "data-followed" in part and "<html" not in part
    job.update(running=False, code=0, finished_at="2026-12-01T10:03:00+00:00")
    done = keeper.get(at, headers={"HX-Request": "true"}).text
    assert "data-follow=" not in done and "3 min" in done  # ended: not asked again, and how long it took
