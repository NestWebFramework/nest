"""What is new in a product (the releases module): an application's own file and its feed; another
site's reading of it, from a stand-in that answers well, late, too much, or something else; two
applications, one following the other."""

import io
import json
import re
import socket
import textwrap
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import uvicorn
from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user
from nest_releases import form, net, reader
from PIL import Image

from nest import create_app

PASSWORD = "correct horse battery"
APP = """
module: {{name: {name}, id: test.app.{name}, type: application, version: 0.1.0}}
application: {{title: {title}, port: 8000, theme: base, languages: [ro, en], browser_language: false, language_urls: prefix}}
modules:
  - {{name: auth, route: /cont, core: true}}
  - {{name: admin, route: /admin, core: true}}
  - name: releases
    route: /noutati
    config: {config}
bind:
  nest.db: {{providers: [db-sqlite]}}
"""
NASTY = "<script>alert(1)</script><img src=x onerror=alert(2)>"


def pic(colour="red", kind="WEBP", size=(64, 36)):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, kind)
    return out.getvalue()


def make(tmp_path, name="site", title="Situl", own=None, files=None, **config):
    root = tmp_path / name
    (root / "releases").mkdir(parents=True, exist_ok=True)
    (root / "module.yml").write_text(textwrap.dedent(APP).format(name=name, title=title, config=json.dumps(config)), encoding="utf-8")
    if own is not None:
        (root / "releases.yml").write_text(textwrap.dedent(own), encoding="utf-8")
    for path, data in (files or {}).items():
        (root / "releases" / path).parent.mkdir(parents=True, exist_ok=True)
        (root / "releases" / path).write_bytes(data)
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / f"{name}-ws")})


def parts(app):
    news = app.state.nest.module_state["releases"]["news"]
    return news, news.reader


def go(app):
    """A whole round, as the worker does it."""
    _, r = parts(app)
    for t in r.begin():
        t.join(60)
    r.tidy()
    return [r.held(s) for s in r.listed()]


class Stand:
    """Another site: what it answers at each path, a tuple or a function; what it was asked."""

    def __init__(self):
        self.answers, self.asked = {}, []
        stand = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                stand.asked.append((self.path, dict(self.headers)))
                found = stand.answers.get(self.path.partition("?")[0], (404, {}, b""))
                if callable(found):
                    return found(self)
                status, headers, body = found
                self.send_response(status)
                for k, v in {"Content-Length": str(len(body)), **headers}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tell(self, *releases, name="Jocul", **more):
        body = json.dumps({"format": 1, "name": name, "releases": list(releases), **more}).encode()
        etag = f'"{zlib.crc32(body):x}"'

        def answer(h):
            same = h.headers.get("If-None-Match") == etag
            h.send_response(304 if same else 200)
            h.send_header("ETag", etag)
            h.send_header("Content-Length", "0" if same else str(len(body)))
            h.end_headers()
            if not same:
                h.wfile.write(body)

        self.answers["/releases.json"] = answer

    def one(self, version="1.0.0", day="2026-12-01", *, pictures=(), **more):
        for p in pictures:
            self.answers.setdefault(f"/{p}.webp", (200, {}, pic()))
            self.answers.setdefault(f"/{p}.thumb.webp", (200, {}, pic("blue")))
        return {"version": version, "date": day, "title": {"ro": f"Titlu {version}", "en": f"Title {version}"}, "text": {"ro": "Vorbe."},
                "pictures": [{"src": f"{self.url}/{p}.webp", "thumb": f"{self.url}/{p}.thumb.webp", "caption": {"ro": p}} for p in pictures], **more}

    def paths(self):
        return [p for p, _ in self.asked]


@pytest.fixture
def stands():
    made = []

    def another():
        made.append(Stand())
        return made[-1]

    yield another
    for s in made:
        s.server.shutdown()
        s.server.server_close()


@pytest.fixture
def stand(stands):
    return stands()


def follow(tmp_path, *stands, **config):
    return make(tmp_path, sources="; ".join(s if isinstance(s, str) else s.url for s in stands), private_networks=True, **config)


def versions(app, name=""):
    news, _ = parts(app)
    return [r["version"] for r in news.all() if not name or r["key"] == name]


# --- the publisher ---------------------------------------------------------------------------

OWN = """
releases:
- version: 0.9.0
  date: 2026-12-01
  title: Prima
- version: 0.10.0
  date: "2026-12-24"
  title: {ro: A doua, en: The second}
  text: {ro: "Vorbe.\\n\\nAltele.", en: Words.}
  url: /despre/
  pictures:
  - file: 0.10/1-first
    caption: {ro: Întâia, en: The first}
  - {file: 0.10/lost}
  - {file: ../../secret}
- version: 0.23
  date: "2026-12-02"
  title: A number
- {version: 0.8.0, title: No day}
- {version: 0.8.1, date: "2026-13-01", title: No such day}
- {version: 0.8.2, date: "2026-12-01"}
- {version: 0.9.0, date: "2026-12-01", title: Twice}
- just words
"""
FILES = {"0.10/1-first.webp": pic(), "0.10/1-first.thumb.webp": pic("blue"), "0.10/not-told.webp": pic("green")}


def test_the_file_is_served_and_what_does_not_hold_left_out(tmp_path, caplog):
    app = make(tmp_path, own=OWN, files=FILES)
    assert "write it in quotes" in caplog.text and "0.10/lost" in caplog.text
    c = TestClient(app, base_url="http://game.example")
    r = c.get("/releases.json")
    assert r.status_code == 200 and r.headers["content-type"] == "application/json"
    assert r.headers["cache-control"] == "public, max-age=300" and "set-cookie" not in r.headers
    said = r.json()
    assert said["format"] == 1 and said["name"] == "Situl"
    assert [x["version"] for x in said["releases"]] == ["0.10.0", "0.9.0"]
    first = said["releases"][0]
    assert first["title"] == {"ro": "A doua", "en": "The second"} and first["url"] == "http://game.example/despre/"
    assert said["releases"][1]["title"] == {"ro": "Prima"} and said["releases"][1]["pictures"] == []
    [p] = first["pictures"]
    assert p["src"].startswith("http://game.example/_releases/own/0.10/1-first.webp?v=") and ".thumb.webp?v=" in p["thumb"]
    got = c.get(p["src"])
    assert got.content == FILES["0.10/1-first.webp"] and got.headers["content-type"] == "image/webp" and "immutable" in got.headers["cache-control"]
    # unchanged: said in a word, also to a proxy's weak mark
    etag = r.headers["etag"]
    for mark in (etag, "W/" + etag, f'"x", {etag}'):
        same = c.get("/releases.json", headers={"If-None-Match": mark})
        assert same.status_code == 304 and not same.content and same.headers["etag"] == etag
    assert c.head("/releases.json").status_code == 200
    # no file but those told
    for path in ("own/0.10/not-told.webp", "own/../releases.yml", "own/%2e%2e/module.yml", "0" * 32 + ".webp", "../../module.yml"):
        assert c.get("/_releases/" + path).status_code == 404


def test_the_file_read_again_and_a_broken_one_changes_nothing(tmp_path):
    app = make(tmp_path, own=OWN, files=FILES)
    file, c = tmp_path / "site" / "releases.yml", TestClient(app)
    file.write_text(OWN + '- {version: 0.11.0, date: "2026-12-25", title: Nou}\n', encoding="utf-8")
    assert versions(app)[0] == "0.11.0"
    file.write_text("releases: [{", encoding="utf-8")
    assert versions(app)[0] == "0.11.0" and "0.11.0" in c.get("/noutati/").text
    assert c.get("/releases.json").status_code == 503  # who follows keeps what it has
    app = make(tmp_path, name="other", own="nothing: here")
    assert TestClient(app).get("/noutati/").status_code == 200 and versions(app) == []


def test_the_shape_another_file_has_and_a_module_s_static_folder(tmp_path):
    mod = tmp_path / "site" / "modules" / "extra"
    (mod / "static" / "shots" / "0.2").mkdir(parents=True)
    (mod / "static" / "shots" / "0.2" / "a.webp").write_bytes(pic())
    (mod / "module.yml").write_text("module: {name: extra, id: test.extra, type: module, version: 0.1.0}\nmain: extra\npages: false\n")
    (mod / "extra.py").write_text("def setup(host):\n    pass\n")
    (tmp_path / "site" / "timeline.yml").write_text('releases:\n- version: 0.2.0\n  date: "2026-12-01"\n  title: {ro: Unu}\n  pictures:\n  - {file: 0.2/a, caption: {ro: A}}\n')
    global APP
    before = APP
    APP = APP.replace("  - name: releases", "  - {{name: extra}}\n  - name: releases")
    try:
        app = make(tmp_path, file="timeline.yml", pictures="extra:shots")
    finally:
        APP = before
    [r] = TestClient(app).get("/releases.json").json()["releases"]
    assert "/_releases/own/0.2/a.webp?v=" in r["pictures"][0]["src"] and r["pictures"][0]["src"] == r["pictures"][0]["thumb"]


def test_the_page_the_shortcode_and_the_languages(tmp_path):
    app = make(tmp_path, own=OWN, files=FILES)
    c = TestClient(app)
    page = c.get("/noutati/").text
    assert "A doua" in page and "<p class=\"release-text\">Altele.</p>" in page and "24.12.2026" in page
    assert 'loading="lazy"' in page and "Ce e nou" in page
    english = c.get("/en/noutati/").text
    assert "The second" in english and "Prima" in english and 'src="/_releases/own/' in english  # one address, whatever the language
    assert c.get("/noutati/?page=2").status_code == 404 and c.get("/noutati/?name=nobody").status_code == 404

    nest = app.state.nest

    @app.get("/try/{what}", response_class=HTMLResponse)
    def tried(request: Request, what: str):
        if what == "code":
            return nest.shortcodes.expand('<p>x</p>[releases count="1"][releases count="x" name="nobody"]', request)
        block = {"count": "1"} if what == "block" else {"count": "many", "name": "nobody"}
        return nest.templates.get_template("releases/block_latest.html").render(**nest.template_context(request), block=block)

    code, block = c.get("/try/code").text, c.get("/try/block").text
    assert "A doua" in code and "Prima" not in code and "Încă nu e nimic nou." in code
    assert "<h3>A doua" in block and 'href="/noutati/"' in block and not c.get("/try/none").text.strip()
    of = nest.lookup("releases.of", "en")
    assert [r.title for r in of.latest(1)] == ["The second"] and len(of.all()) == 2 and of.names() == {"situl": "Situl"}
    assert of.all("Situl") == of.all() and of.latest(3, "other") == [] and of.page == "/noutati/"
    assert nest.lookup("releases.of", None).latest(1)[0].title == "A doua"


def test_an_empty_site(tmp_path):
    app = make(tmp_path)
    c = TestClient(app)
    assert "Încă nu e nimic nou." in c.get("/noutati/").text
    assert c.get("/releases.json").status_code == 503


# --- the reader ------------------------------------------------------------------------------


def test_read_kept_and_shown_from_here(tmp_path, stand):
    stand.tell(stand.one("1.1.0", "2026-12-02", pictures=["a"]), stand.one(pictures=["b"]))
    app = follow(tmp_path, stand)
    c = TestClient(app)
    assert c.get("/releases.json").status_code == 503  # not read yet
    [held] = go(app)
    assert held.problem is None and held.well and held.missing() == 0 and held.name == "Jocul"
    page = c.get("/noutati/").text
    assert "Titlu 1.1.0" in page and stand.url not in page
    said = c.get("/releases.json").json()
    assert [r["version"] for r in said["releases"]] == ["1.1.0", "1.0.0"] and said["releases"][0]["name"] == "Jocul"
    src = said["releases"][0]["pictures"][0]["src"]
    assert re.fullmatch(r"http://testserver/_releases/[0-9a-f]{32}\.webp", src) and c.get(src).content == pic()
    # unchanged: asked with its mark, answered 304, no picture asked again, the same mark here
    etag, count = c.get("/releases.json").headers["etag"], len(stand.asked)
    [held] = go(app)
    assert stand.asked[-1][1]["If-None-Match"] == held.etag and len(stand.asked) == count + 1 and held.problem is None
    assert c.get("/releases.json").headers["etag"] == etag
    # the site started again: there at once, whatever the source does
    stand.answers.clear()
    again = follow(tmp_path, stand)
    assert versions(again) == ["1.1.0", "1.0.0"] and TestClient(again).get("/releases.json").headers["etag"] == etag


def slow(h):
    h.send_response(200)
    h.end_headers()
    for _ in range(100):
        h.wfile.write(b" ")
        h.wfile.flush()
        time.sleep(0.05)


def slow_head(h):
    for _ in range(100):
        h.wfile.write(b"H")
        h.wfile.flush()
        time.sleep(0.05)


def endless(h):
    h.send_response(200)
    h.end_headers()
    while True:
        h.wfile.write(b"[" * 65536)


def broken_off(h):
    h.send_response(200)
    h.send_header("Content-Length", "5000")
    h.end_headers()
    h.wfile.write(b'{"format": 1, "releases": []}')


ELSE = {
    "gone": ((404, {}, b""), "It answered 404."),
    "failing": ((500, {}, b"{}"), "It answered 500."),
    "slow": (slow, "It is too slow."),
    "slow to begin": (slow_head, "It is too slow."),
    "huge": ((200, {}, b" " * (reader.FEED_MOST + 1)), "It is too large."),
    "endless": (endless, "It is too large."),
    "broken off": (broken_off, "Its answer broke off."),
    "a page": ((200, {"Content-Type": "text/html"}, b"<!doctype html><p>Hello"), "It is not a feed of releases."),
    "a deep one": ((200, {}, b"[" * 100000), "It is not a feed of releases."),
    "a list": ((200, {}, b"[]"), "It is not a feed of releases."),
    "another format": ((200, {}, b'{"format": 2, "releases": []}'), "It is not of a format this version reads."),
    "no list": ((200, {}, b'{"format": 1, "releases": {"a": 1}}'), "It has no list of releases."),
    "nothing usable": ((200, {}, b'{"format": 1, "releases": [1, null, {"version": []}]}'), "None of its releases can be read."),
    "packed": ((200, {"Content-Encoding": "gzip"}, b"xx"), "It answered in a way that was not asked for."),
}


@pytest.mark.parametrize("what", ELSE)
def test_a_source_that_goes_wrong_changes_nothing(tmp_path, stand, monkeypatch, what):
    monkeypatch.setattr(reader, "FEED_SECONDS", 0.6)
    stand.tell(stand.one(pictures=["a"]))
    app = follow(tmp_path, stand)
    [before] = go(app)
    page = TestClient(app).get("/noutati/").text
    stand.answers["/releases.json"], said = ELSE[what]
    began = time.monotonic()
    [held] = go(app)
    assert time.monotonic() - began < 3
    assert held.problem == [said if "404" not in said and "500" not in said else "It answered {status}.", held.problem[1]]
    assert held.well == before.well and held.tried > before.tried and held.releases == before.releases
    assert TestClient(app).get("/noutati/").text == page and "Titlu 1.0.0" in page
    stand.tell(stand.one("2.0.0"))  # and it comes back
    [held] = go(app)
    assert held.problem is None and versions(app) == ["2.0.0"]


def test_a_source_that_is_down(tmp_path, stand):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    stand.tell(stand.one())
    app = follow(tmp_path, f"http://127.0.0.1:{port}", stand, "http://no-such-host.invalid/")
    down, up, unknown = go(app)
    assert down.problem[0] == "It does not answer." and unknown.problem[0] == "Its name is not known." and up.problem is None
    assert versions(app) == ["1.0.0"] and TestClient(app).get("/releases.json").status_code == 200


def test_every_field_is_text(tmp_path, stand):
    bad = {"ro": NASTY + "\u202e\x00\ud800", "en": NASTY, "x\"><b>": NASTY, "fr": 7}
    stand.tell(
        {"version": "1.0.0", "date": "2026-12-01", "title": bad, "text": bad, "url": "javascript:alert(1)", "name": NASTY,
         "pictures": [{"src": "/a.webp", "thumb": "javascript:alert(1)", "caption": bad}]},
        {"version": NASTY, "date": "2026-12-01", "title": bad},
        {"version": "1.0.1", "date": NASTY, "title": bad},
        {"version": "1.0.2", "date": "2026-12-01", "title": [NASTY], "pictures": NASTY},
        {"version": "1.0.3", "date": "2026-12-01", "title": "x" * 5000, "text": "y" * 50000, "pictures": [NASTY, {"src": 3}, {"src": "http://["}]},
        name=NASTY)
    stand.answers["/a.webp"] = (200, {"Content-Type": "text/html"}, pic())
    app = follow(tmp_path, stand)
    go(app)
    assert sorted(versions(app)) == ["1.0.0", "1.0.3"]
    c = TestClient(app)
    sign_in(app, c)
    for page in (c.get("/noutati/").text, c.get("/en/noutati/").text, c.get("/admin/releases/").text):
        assert "alert(1)" in page and "<script>alert" not in page and "<img src=x" not in page and "javascript:" not in page
        assert "\u202e" not in page and "\x00" not in page
    said = {r["version"]: r for r in c.get("/releases.json").json()["releases"]}
    assert set(said["1.0.0"]["title"]) == {"ro", "en"} and "url" not in said["1.0.0"]
    assert len(said["1.0.3"]["title"]["ro"]) == form.TITLE_MAX and len(said["1.0.3"]["text"]["ro"]) == form.TEXT_MAX


def test_only_pictures_and_only_the_source_s(tmp_path, stand, stands):
    other = stands()
    other.answers["/x.webp"] = (200, {}, pic())
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    moving = io.BytesIO()
    frames = [Image.new("RGB", (9, 9), x) for x in ("red", "blue")]
    frames[0].save(moving, "WEBP", save_all=True, append_images=frames[1:])
    stand.answers.update({
        "/svg.webp": (200, {"Content-Type": "image/webp"}, svg),
        "/html.webp": (200, {"Content-Type": "image/webp"}, b"<html><script>alert(1)</script>"),
        "/start.webp": (200, {}, pic()[:40] + svg),  # only begins as one
        "/gif.webp": (200, {}, b"GIF89a" + b"0" * 50),
        "/moving.webp": (200, {}, moving.getvalue()),
        "/wide.png": (200, {}, pic(kind="PNG", size=(5000, 4000))),
        "/big.webp": (200, {}, pic() + b"0" * reader.PICTURE_MOST),
        "/away.webp": (302, {"Location": f"{other.url}/x.webp"}, b""),
        "/good.jpg": (200, {"Content-Type": "text/html"}, pic(kind="JPEG", size=(1200, 800))),
    })
    names = ["svg.webp", "html.webp", "start.webp", "gif.webp", "moving.webp", "wide.png", "big.webp", "away.webp", "good.jpg"]
    r = stand.one(pictures=[]) | {"pictures": [{"src": f"{stand.url}/{n}"} for n in names] + [{"src": f"{other.url}/x.webp"}]}
    stand.tell(r)
    app = follow(tmp_path, stand)
    [held] = go(app)
    [shown] = parts(app)[0].all()
    assert len(shown["pictures"]) == 1 and shown["pictures"][0]["src"].endswith(".jpg") and shown["pictures"][0]["thumb"].endswith(".webp")
    assert other.asked == [] and any("source's own" in n[0] for n in held.notes)
    assert sorted(p.suffix for p in parts(app)[1].pictures.iterdir()) == [".jpg", ".webp"]
    c = TestClient(app)
    got = c.get(shown["pictures"][0]["src"])
    assert got.headers["content-type"] == "image/jpeg" and got.headers["x-content-type-options"] == "nosniff"
    count = len(stand.asked)
    go(app)
    assert len(stand.asked) == count + 1  # what was refused is not asked again at once
    app = follow(tmp_path, stand, picture_origins=other.url)
    go(app)
    assert len(parts(app)[0].all()[0]["pictures"]) == 2


def test_no_redirect_and_no_private_address(tmp_path, stand, stands):
    other = stands()
    other.tell(other.one())
    stand.answers["/releases.json"] = (302, {"Location": other.url + "/releases.json"}, b"")
    app = follow(tmp_path, stand)
    [held] = go(app)
    assert held.problem[0].startswith("It leads to another address") and other.asked == []
    stand.tell(stand.one())
    count = len(stand.asked)
    app = make(tmp_path, name="open", sources=f"{stand.url}; http://localhost:{stand.server.server_port}/releases.json; file:///etc/passwd")
    assert [h.problem[0] for h in go(app)] == ["It is on a private network."] * 2 and len(stand.asked) == count
    for ip in ("127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "::1", "fe80::1%eth0", "fd00::1",
               "::ffff:127.0.0.1", "::127.0.0.1", "::a00:1", "fec0::1", "64:ff9b::7f00:1", "2002:7f00:1::", "224.0.0.1", "ff02::1", "nonsense"):
        assert not net.public(ip), ip
    assert net.public("1.1.1.1") and net.public("2606:4700:4700::1111")


def test_a_version_withdrawn_goes_with_its_pictures(tmp_path, stand):
    stand.answers["/a.webp"] = (200, {}, pic("green"))
    stand.tell(stand.one("1.1.0", "2026-12-02", pictures=["a"]), stand.one(pictures=["b"]))
    app = follow(tmp_path, stand)
    go(app)
    _, r = parts(app)
    assert len(list(r.pictures.iterdir())) == 3  # (their small ones are the same picture)
    stand.tell(stand.one(pictures=["b"]))
    go(app)
    assert versions(app) == ["1.0.0"] and len(list(r.pictures.iterdir())) == 2
    # told badly is not withdrawn
    stand.tell({"version": "1.0.0", "date": "soon", "title": "x"}, stand.one("0.9.0", "2026-11-01"))
    go(app)
    assert versions(app) == ["1.0.0", "0.9.0"]


def test_a_picture_replaced_is_shown_until_the_new_one_is_here(tmp_path, stand):
    r = stand.one(pictures=["a"])
    stand.tell(r)
    app = follow(tmp_path, stand)
    go(app)
    news, _ = parts(app)
    before = news.all()[0]["pictures"]
    r["pictures"][0]["src"] += "?v=2"
    stand.answers["/a.webp"] = (503, {}, b"")
    stand.tell(r)
    [held] = go(app)
    assert news.all()[0]["pictures"] == before and held.missing() == 1
    stand.answers["/a.webp"] = (200, {}, pic("green"))
    [held] = go(app)  # (answered 304: the picture is asked all the same)
    assert news.all()[0]["pictures"][0]["src"] != before[0]["src"] and held.missing() == 0 and len(held.copies) == 2


def test_a_source_does_not_fill_the_disk(tmp_path, stand, monkeypatch):
    """One picture never here, at the address of another that is new at every reading: the older copies of
    that one go; and nothing more is kept once the disk is nearly full."""
    app, kept = follow(tmp_path, stand), []
    stand.answers["/p.webp"] = lambda h: (h.send_response(200), h.end_headers(), h.wfile.write(b"none" if "lost" in h.path else pic(colours.pop())))
    colours = ["red", "green", "blue", "white", "black"]
    for n in range(5):
        stand.tell(stand.one() | {"pictures": [{"src": f"/p.webp?{v}"} for v in ("lost", n)]})
        [held] = go(app)
        kept.append((len(held.copies), len(list(parts(app)[1].pictures.iterdir()))))
    assert kept[-1][0] <= 2 and kept[-1][1] <= 4, kept
    monkeypatch.setattr(reader, "FREE_LEAST", 2**62)
    stand.tell(stand.one("2.0.0", pictures=["new"]), stand.one())
    go(app)
    assert "/new.webp" not in stand.paths() and versions(app)[0] == "2.0.0"


def test_two_tell_of_the_same_version(tmp_path, stand, stands):
    other = stands()
    stand.tell(stand.one("1.0.0", title="Aici", text="t"), stand.one("0.9.0", "2026-11-01"))
    other.tell(stand.one("1.0.0", title="Dincolo", text="t"), stand.one("0.8.0", "2026-10-01"))
    title = lambda app: next(r["title"]["ro"] for r in parts(app)[0].all() if r["version"] == "1.0.0")  # noqa: E731
    app = follow(tmp_path, stand, other)
    go(app)
    assert versions(app) == ["1.0.0", "0.9.0", "0.8.0"] and title(app) == "Aici"
    app = follow(tmp_path, other, stand)
    go(app)
    assert title(app) == "Dincolo"
    own = '- {version: 1.0.0, date: "2026-12-01", title: Al meu}'
    (tmp_path / "site" / "releases.yml").write_text(own, encoding="utf-8")
    app = make(tmp_path, sources=stand.url, private_networks=True, title="Jocul")
    go(app)
    assert title(app) == "Al meu"
    parts(app)[0].last = lambda: True
    assert title(app) == "Aici"
    # another product's version of the same number is another release
    app = follow(tmp_path, stand, f"{other.url} | Alt joc")
    go(app)
    assert versions(app).count("1.0.0") == 3 and versions(app, "alt-joc") == ["1.0.0", "0.8.0"]
    # a source given a name here tells of that product alone; one given none, of whatever it names
    other.tell(stand.one("1.0.0"), stand.one("9.0.0", name="Jocul"), stand.one("9.1.0", name="Alt nume"), name="Alt nume")
    app = follow(tmp_path, stand, f"{other.url} | Alt joc")
    go(app)
    assert "9.0.0" not in versions(app) and versions(app, "alt-joc") == ["9.1.0", "1.0.0"]
    app = follow(tmp_path, stand, other)
    go(app)
    assert "9.0.0" in versions(app, "jocul")
    # a source followed no more goes, with what was kept of it
    app = follow(tmp_path, other)
    go(app)
    assert len(list(parts(app)[1].folder.glob("*.json"))) == 1


def sign_in(app, c):
    create_user(app.state.nest.bindings.get("nest.db"), "root@example.org", PASSWORD, roles=("admin",))
    c.get("/healthz")
    c.post("/cont/login", data={"csrf_token": c.cookies["nest_csrf"], "email": "root@example.org", "password": PASSWORD})


def until(test, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.05)
    return False


def test_it_reads_by_itself_and_when_asked(tmp_path, stand):
    gate = threading.Event()
    stand.tell(stand.one(pictures=["a"]))
    answer = stand.answers["/releases.json"]
    stand.answers["/releases.json"] = lambda h: (gate.wait(10), answer(h))[1]
    app = follow(tmp_path, stand)
    began = time.monotonic()
    with TestClient(app) as c:  # started: the reading goes on beside it
        assert time.monotonic() - began < 5 and c.get("/noutati/").status_code == 200 and versions(app) == []
        gate.set()
        assert until(lambda: versions(app) == ["1.0.0"])
        assert c.post("/admin/releases/read").status_code in (401, 403)
        sign_in(app, c)
        page = c.get("/admin/releases/").text
        assert stand.url in page and "Citește acum" in page and "Ce e nou" in page
        assert c.post("/admin/releases/read").status_code == 403  # no token
        stand.tell(stand.one("1.1.0", "2026-12-02"))
        done = c.post("/admin/releases/read", data={"csrf_token": c.cookies["nest_csrf"]}, follow_redirects=False)
        assert done.status_code == 303 and until(lambda: versions(app) == ["1.1.0"])
        # the setting changed: read at once
        app.state.nest.settings.set("releases.sources", "")
        assert until(lambda: versions(app) == [])
        problems = app.state.nest.settings_checks["releases"]
        assert problems({"sources": "ftp://x", "address": "nowhere"}) and not problems({"sources": "https://a.example | A; https://b.example"})


def test_two_applications_one_after_the_other(tmp_path):
    """A game tells; its site reads it and adds its own; a third reads the site."""
    servers = []

    def serve(app):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
        servers.append((server, threading.Thread(target=server.run, daemon=True)))
        servers[-1][1].start()
        assert until(lambda: server.started)
        return f"http://127.0.0.1:{port}"

    try:
        game = make(tmp_path, name="game", title="Jocul", own=OWN, files=FILES)
        there = serve(game)
        site = follow(tmp_path, there, title="Jocul", own='- {version: 0.1.0, date: "2026-01-01", title: De demult}')
        there2 = serve(site)
        hub = make(tmp_path, name="hub", title="Toate", sources=there2, private_networks=True)
        go(hub)
        assert parts(hub)[1].held(parts(hub)[1].listed()[0]).problem[1] == {"status": 503}  # the site has not read yet
        [held] = go(site)
        assert held.problem is None and versions(site) == ["0.10.0", "0.9.0", "0.1.0"]
        [held] = go(hub)
        assert held.problem is None and versions(hub, "jocul") == ["0.10.0", "0.9.0", "0.1.0"] and held.missing() == 0
        src = parts(hub)[0].all()[0]["pictures"][0]["src"]
        assert TestClient(hub).get(src).content == FILES["0.10/1-first.webp"]
        # the game is updated: everyone follows
        with (tmp_path / "game" / "releases.yml").open("a", encoding="utf-8") as f:
            f.write('- {version: 0.11.0, date: "2026-12-26", title: Azi}\n')
        go(site), go(hub)
        assert versions(hub)[0] == "0.11.0"
    finally:
        for server, thread in servers:
            server.should_exit = True
            thread.join(10)


def test_every_word_has_its_translation():
    import nest_releases  # noqa: PLC0415

    root = Path(nest_releases.__file__).parent
    ro, en = (json.loads((root / "locales" / f"{x}.json").read_text(encoding="utf-8")) for x in ("ro", "en"))
    assert set(ro) == set(en)
    said = set()
    for f in root.glob("templates/*.html"):
        said |= set(re.findall(r'_\("([^"]+)"', f.read_text(encoding="utf-8")))
    for f in root.glob("*.py"):
        code = f.read_text(encoding="utf-8")
        said |= set(re.findall(r'(?:Refused|FormatError)\("([^"]+)"', code))
        for note in re.findall(r'\("([^"]+)", \{', code):
            said.add(note if note[0] in "A{'" or note[0].isupper() and note not in ("A picture is not written as one.",) else "{version}: " + note)
    said = {"{version}: " + s if s == "A picture is not written as one." else s for s in said}
    assert said - set(en) == set()


def test_the_proposals_and_problems_of_a_release_are_told_from_site_to_site(tmp_path, stand):
    """Numbers alone, each once, whatever else is written there; carried through the reading and the feed."""
    stand.tell({"version": "1.2", "date": "2026-12-24", "title": {"ro": "A"}, "proposals": [12, 40, 12, "7", -1, 2**40, True, None], "issues": [7, "x"]},
               {"version": "1.1", "date": "2026-12-01", "title": {"ro": "B"}, "proposals": "12", "issues": {"7": 1}})
    app = make(tmp_path, own="releases:\n- {version: '9.0', date: '2026-12-25', title: C, proposals: [3], issues: [5, 5]}\n",
               sources=f"{stand.url} | Jocul", private_networks=True)
    with TestClient(app) as c:
        go(app)
        rows = app.state.nest.lookup("releases.of", "ro").all()
        assert {r.version: r.proposals for r in rows} == {"9.0": (3,), "1.2": (12, 40), "1.1": ()}
        assert {r.version: r.issues for r in rows} == {"9.0": (5,), "1.2": (7,), "1.1": ()}
        assert [r.get("issues") for r in c.get("/releases.json").json()["releases"]] == [[5], [7], None]
        told = {r["version"]: r.get("proposals") for r in c.get("/releases.json").json()["releases"]}
    assert told == {"9.0": [3], "1.2": [12, 40], "1.1": None}
