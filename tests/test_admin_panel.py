"""The panel's pieces: accent and states, one title a page, tabs, tables as cards, notices and refused
forms, questions before risky acts, times, numbers."""

import re
import textwrap
from datetime import UTC, datetime, timedelta
from pathlib import Path

import nest_admin
import pytest
from fastapi.testclient import TestClient
from nest_admin.times import moment
from test_admin import sign_in

from nest import create_app

STATIC = Path(nest_admin.__file__).parent / "static"
HTML = {"Accept": "text/html,application/xhtml+xml"}

APP = """
module: {name: site, id: test.app.site, type: application, version: 0.1.0}
application: {title: Site, port: 8000, theme: base, languages: [en, ro], timezone: Europe/Bucharest}
modules:
  - {name: admin, route: /admin, config: {accent: blue}}
  - {name: auth, route: /cont}
  - {name: pieces}
bind:
  nest.db: {providers: [db-sqlite]}
"""

MANIFEST = """
module: {name: pieces, id: test.module.pieces, type: module, version: 0.1.0, title: Pieces}
main: pieces
pages: false
admin: {title: Pieces, order: 5, role: editor, group: work}
deps: {admin: ">=0.8,<1"}
"""

CODE = '''
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from markupsafe import Markup

from nest import render, toast
from nest_admin import ask, confirmed, refuse

router = APIRouter()
NAMES = ("Overview", "Sites", "Reports", "Rules", "Texts", "Pictures", "Lab", "Tests", "Releases", "Alerts", "Settings")


@router.get("/")
@router.get("/one/{name}")
def page(request: Request, name: str = "", tab: str = "Alerts"):
    now = datetime.now(UTC)
    return render(request, "pieces/page.html", name=name, now=now, tab=tab, names=NAMES, page_title="its own",
                  soon=now + timedelta(minutes=4), past=now - timedelta(days=1, hours=21, minutes=3),
                  recent=(now - timedelta(minutes=3)).replace(tzinfo=None), old=now - timedelta(days=40))


@router.get("/overview")
def overview(request: Request, cards: bool = False):
    more = {"cards": True} if cards else {}
    return render(request, "admin/overview.html", title="Rows", head=["Name", "Count"], rows=[[{"text": "Ana", "href": "/a"}, 3]], **more)


@router.post("/save")
async def save(request: Request):
    form = await request.form()
    if form.get("name") == "bad":
        raise HTTPException(400, "This name is <taken>.")
    toast(request, "Saved it.")
    return RedirectResponse("/admin/pieces/", status_code=303)


@router.post("/typed")
def typed(request: Request, hours: int = Form(...)):
    return RedirectResponse("/admin/pieces/", status_code=303)


@router.post("/refuse")
async def refuses(request: Request):
    return refuse(request, "Not today.", back="/admin/pieces/one/x")


@router.post("/stop")
async def stop(request: Request):
    form = await request.form()
    if not confirmed(form):
        return ask(request, form, title="Stop it?", facts=["12 are on it now"], button="Stop")
    request.app.state.done.append(("stop", form.get("why")))
    return RedirectResponse("/admin/pieces/", status_code=303)


@router.post("/delete")
async def delete(request: Request):
    form = await request.form()
    if not confirmed(form, typed="alfa"):
        return ask(request, form, title="Delete Alfa?", button="Delete it", typed="alfa")
    request.app.state.done.append(("delete", None))
    return RedirectResponse("/admin/pieces/", status_code=303)


@router.get("/fail")
def fail(request: Request, status: int = 400):
    raise HTTPException(status, None if status != 400 else "The far server said no.")


def setup(host):
    host.admin(router)
'''

PAGE = """
{% extends "admin/layout.html" %}
{% import "admin/ui.html" as ui with context %}
{% if name == "trail" %}{% set admin_trail = [("Sites", "/admin/pieces/"), ("Alfa", None)] %}{% endif %}
{% block title %}{{ "Alfa & co" if name else "Pieces" }} · {{ app.title }}{% endblock %}
{% block admin_content %}<i>{{ page_title }}</i>
<nav class="tabs" aria-label="Pages">{% for n in names %}<a href="?tab={{ n }}"{% if n == tab %} aria-current="page"{% endif %}>{{ n }}{% if n == "Reports" %} <span class="count warn">4</span>{% endif %}</a>{% endfor %}</nav>
{% call ui.head("Alfa", note="What this page shows, in a line.") %}<a class="button secondary" href="#">Its log</a><button>Upgrade</button>{% endcall %}
<p class="row">{% for k in ("up", "ok", "warn", "held", "down", "running", "paused", "unknown") %}{{ ui.state(k) }} {% endfor %}</p>
{{ ui.notice("Kept for 03:00.", "warn") }}
<p id="times">{{ ui.when(recent) }} | {{ ui.state("down", "down for " ~ ui.when(past, "since")) }} | {{ ui.when(old) }} | {{ ui.when(soon) }} | {{ ui.when(recent, "exact") }} | {{ ui.when(none) }} | {{ ui.when("soon") }}</p>
<p class="error">No answer: Service Unavailable</p>
{{ ui.table([("#", "cell-shrink num"), "From", ("Report", "cell-title cell-grow"), ("Version", "cell-shrink"), ("State", "cell-shrink")],
  [[40, "Ana", {"text": "The map no longer opens on the phone after I turn the screen <b>", "href": "/admin/pieces/one/40"}, "app-0.230.0", ui.state("warn", "new")],
   [41, "Ion", {"text": "I bought it twice although I pressed once.", "href": "/admin/pieces/one/41"}, "app-0.229.1", ui.state("ok", "solved")]], caption="Reports") }}
{{ ui.table(["A", "B"], [], empty="None yet.") }}
<section class="card"><h2>Running it</h2>
<div class="row">
{% call ui.confirm("/admin/pieces/stop", "Stop", title="Stop Alfa?", facts=["12 are on it now", "It stops at once"]) %}<label>Why <input name="why"></label>{% endcall %}
{{ ui.confirm("/admin/pieces/delete", "Delete…", title="Delete Alfa?", facts=["Its data goes for good"], typed="alfa", button="Delete it", look="danger") }}
</div>
<form method="post" action="/admin/pieces/save" class="stack">{{ csrf_field }}
  <div class="field"><label for="n">Name</label><input id="n" name="name" value="{{ admin_kept.get('name', 'Alfa') }}"></div>
  <div class="field"><label for="p">Password</label><input id="p" name="password" type="password"></div>
  <label class="checks"><input type="checkbox" name="quiet" value="1"> Quietly</label>
  <button>Save</button></form></section>
{% endblock %}
"""


def build(tmp_path, manifest=APP):
    root = tmp_path / "site"
    files = {"module.yml": manifest, "modules/pieces/module.yml": MANIFEST, "modules/pieces/pieces/__init__.py": CODE,
             "modules/pieces/templates/page.html": PAGE}  # fmt: skip
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    app = create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    app.state.done = []  # what the risky acts did
    return app


@pytest.fixture
def panel(tmp_path):
    app = build(tmp_path)
    with TestClient(app) as c:
        sign_in(c, app, "root@example.ro", ("admin",))
        c.nest = app.state.nest
        yield c


def send(c, path, data=None, page="/admin/pieces/", **kw):
    headers = {**HTML, "Referer": f"http://testserver{page}"}
    return c.post(path, data={"csrf_token": c.cookies["nest_csrf"], **(data or {})}, headers=headers, follow_redirects=False, **kw)


# --- colours -----------------------------------------------------------------------------------------


def _rgb(c):
    return [int(c.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4)]


def _contrast(a, b):
    def light(c):
        v = [x / 255 / 12.92 if x / 255 <= 0.03928 else ((x / 255 + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]

    a, b = sorted((light(a), light(b)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def _tokens():
    """The colours in light and in dark: the base theme's, then the panel's over them."""
    import nest_theme_base

    theme = (Path(nest_theme_base.__file__).parent / "static" / "nest.css").read_text(encoding="utf-8")
    ours = (STATIC / "panel.css").read_text(encoding="utf-8")
    out = {}
    for mode in ("light", "dark"):
        roots, accents = {}, {}
        for css in (theme, ours):
            first, _, rest = css.partition("@media (prefers-color-scheme: dark) {")
            dark = rest[: rest.index("\n}")]
            for part in (first, dark) if mode == "dark" else (first,):
                for body in re.findall(r":root \{([^}]*)\}", part):
                    roots.update(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", body))
                for name, body in re.findall(r"\.accent-(\w+) \{([^}]*)\}", part):
                    accents[name] = dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", body))
        out[mode] = roots, accents
    return out


def test_every_colour_that_carries_words_reads_on_its_ground():
    for mode, (root, accents) in _tokens().items():
        assert set(accents) == set(nest_admin.ACCENTS)
        for name in ("danger", "warn", "ok", "info", "muted"):
            ink = _rgb(root[name])
            for ground in (_rgb(root["surface"]), _rgb(root["bg"])):
                tint = [i * 0.13 + g * 0.87 for i, g in zip(ink, ground, strict=True)]
                assert _contrast(ink, ground) >= 4.5 and _contrast(ink, tint) >= 4.5, (mode, name)
        assert _contrast(_rgb(root["surface"]), _rgb(root["danger"])) >= 4.5  # a danger button's words
        for name, a in accents.items():
            assert _contrast(_rgb(a["accent-text"]), _rgb(a["accent"])) >= 4.5, (mode, name)
            assert min(_contrast(_rgb(a["accent"]), _rgb(root[g])) for g in ("surface", "bg")) >= 4.5, (mode, name)
            red, _green, blue = _rgb(a["accent"])
            assert blue > red  # never near the red of trouble


def test_stylesheets_are_whole():
    for sheet in STATIC.glob("*.css"):
        css = sheet.read_text(encoding="utf-8")
        assert css.count("/*") == css.count("*/") and css.count("{") == css.count("}"), sheet.name


def test_the_accent_is_the_applications_choice(panel, tmp_path):
    assert 'class="admin-page panel-shell accent-blue"' in panel.get("/admin/pieces/").text
    panel.nest.settings.set("admin.accent", "theme")
    assert 'class="admin-page panel-shell"' in panel.get("/admin/pieces/").text  # as every site until now


# --- the frame ----------------------------------------------------------------------------------------


def _trail(page):
    nav = re.search(r'<nav class="panel-crumbs".*?</nav>', page, re.S).group(0)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", nav)).strip(), nav


def test_the_breadcrumb_reaches_the_page(panel):
    words, nav = _trail(panel.get("/admin/pieces/").text)
    assert words == "Overview › Work › Pieces" and nav.count("aria-current") == 1
    words, nav = _trail(panel.get("/admin/pieces/one/40").text)  # from the page's own title
    assert words == "Overview › Work › Pieces › Alfa &amp; co" and nav.count("aria-current") == 1
    words, nav = _trail(panel.get("/admin/pieces/one/trail").text)  # as its template says
    assert words == "Overview › Work › Pieces › Sites › Alfa" and '<a href="/admin/pieces/">Sites</a>' in nav
    assert "<i>its own</i>" in panel.get("/admin/pieces/one/40").text  # the frame's names are not the page's
    assert _trail(panel.get("/admin/").text)[0] == "Overview"
    assert _trail(panel.get("/admin/settings/admin").text)[0].endswith("Settings › Admin panel")
    panel.nest._lookups.setdefault("admin.trail", []).append(("test", lambda request: [("Of a module", "/x")]))
    assert _trail(panel.get("/admin/pieces/one/40").text)[0] == "Overview › Work › Pieces › Of a module › Alfa &amp; co"


def test_numbers_on_the_bell_the_menu_and_the_phones_bar(panel):
    asked = []
    panel.nest._lookups.setdefault("admin.waiting", []).append(("t", lambda _k: asked.append(1) or {"pieces": 120, "auth": "x"}))
    page = panel.get("/admin/pieces/").text
    assert len(asked) == 1  # once a page
    assert "Waiting for someone: 120" in page and page.count("99+") == 2  # the bell, the bar
    assert '<span class="count warn">120' in page and "(120 waiting)" in page
    panel.get("/cont/account")
    assert len(asked) == 1  # never on the site's pages
    paths = []  # a module is told who asks (its count may be of what this user sees)
    panel.nest._lookups["admin.waiting"].append(("t", lambda request: paths.append(request.url.path) or {}))
    panel.get("/admin/pieces/")
    assert paths == ["/admin/pieces/"]
    panel.nest._lookups.setdefault("admin.bottom", []).append(
        ("t", lambda request: [{"href": "/admin/pieces/?a=1", "title": "Reports", "count": 7, "here": True}])
    )
    bar = re.search(r'<nav class="panel-bottom".*?</nav>', panel.get("/admin/pieces/").text, re.S).group(0)
    assert "Reports" in bar and ">7<" in bar and "Pieces" not in bar


def test_the_pieces(panel):
    page = panel.get("/admin/pieces/").text
    assert '<span class="state-label down"><span class="state-dot down" aria-hidden="true"></span><span>not working</span></span>' in page
    assert page.count("<h1>") == 1 and "Its log" in page
    # a card's labels are its headings, its first cell the one named so; markup in a cell only when it is markup
    assert '<td data-label="Report" class="cell-title cell-grow"><a href="/admin/pieces/one/40">' in page
    assert "screen &lt;b&gt;" in page and "None yet." in page
    # a question that works without script: a form inside a details
    ask = re.search(r'<details class="confirm">.*?</details>', page, re.S).group(0)
    assert 'action="/admin/pieces/stop"' in ask and 'name="csrf_token"' in ask and 'name="why"' in ask
    assert '<input type="hidden" name="confirmed" value="yes">' in ask and "<li>12 are on it now</li>" in ask
    assert 'data-typed="alfa"' in page
    assert "onclick" not in page and "style=" not in page  # the page policy allows neither


def test_an_overview_is_read_as_cards_only_when_asked(panel):
    plain = panel.get("/admin/pieces/overview").text
    assert "cards-on-phone" not in plain and 'data-label="Count"' in plain
    assert "table-wrap cards-on-phone" in panel.get("/admin/pieces/overview?cards=1").text


# --- times ---------------------------------------------------------------------------------------------


def test_times_are_told_in_words_with_the_hour_on_hover(panel):
    page = panel.get("/admin/pieces/").text
    said = re.search(r'<p id="times">(.*?)</p>', page, re.S).group(1)
    words = [re.sub(r"<[^>]+>", "", s).strip() for s in said.split(" | ")]
    assert words[0] == "3 min ago" and words[1] == "down for 1 day 21 h"
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4}", words[2]) and words[3] in ("in 3 min", "in 4 min")
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4} \d\d:\d\d", words[4]) and words[5:] == ["—", "soon"]
    assert re.search(r'<time class="when" datetime="[\dT:-]+Z" title="[\d. :]+ EES?T" data-when="ago">', said)
    ro = panel.get("/admin/pieces/", headers={"Accept-Language": "ro"}).text
    assert ">acum 3 min</time>" in ro and "1 zi 21 h" in ro and "nu merge" in ro
    assert "data-words=" in ro and "acum {t}" in ro


def test_a_time_is_utc_until_it_says_otherwise(panel):
    from starlette.requests import Request

    at = datetime(2026, 12, 23, 8, 49, tzinfo=UTC)
    for value in (at, at.replace(tzinfo=None), "2026-12-23T08:49:00Z", "2026-12-23 08:49:00", "2026-12-23T10:49:00+02:00", at.timestamp()):
        assert moment(value) == at, value
    for value in (None, "", "2026-12-23", "none at all, sorry", True, 1e30):
        assert moment(value) is None, value
    request = Request({"type": "http", "headers": [], "state": {}, "app": panel.app, "path": "/", "query_string": b""})
    assert ">23.12.2026 10:49</time>" in nest_admin.when(request, at, "exact")  # the site's zone, not the server's
    assert nest_admin.when(request, "<b>") == "&lt;b&gt;"
    assert nest_admin.lasted(request, 20 * 86400 + 60) == "20 days" and nest_admin.lasted(request, 3700) == "1 h 1 min"
    assert nest_admin.lasted(request, timedelta(minutes=5).total_seconds()) == "5 min"


# --- refusals and notices ---------------------------------------------------------------------------------


def test_a_refused_form_comes_back_with_the_reason_and_what_was_typed(panel):
    r = send(panel, "/admin/pieces/save", {"name": "bad", "password": "hunter2", "quiet": "1"}, page="/admin/pieces/?tab=Rules")
    assert r.status_code == 303 and r.headers["location"] == "/admin/pieces/?tab=Rules"
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Path=/admin" in cookie and "SameSite=Lax" in cookie
    page = panel.get("/admin/pieces/?tab=Rules").text
    assert '<p class="notice danger" role="alert">This name is &lt;taken&gt;.</p>' in page
    assert 'name="name" value="bad"' in page and 'data-kept-action="/admin/pieces/save"' in page
    assert "hunter2" not in page  # a secret is never carried
    again = panel.get("/admin/pieces/").text
    assert "taken" not in again and 'value="Alfa"' in again  # said once


def test_a_long_text_that_cannot_be_kept_is_said(panel):
    from nest_admin.notices import MAX_COOKIE

    send(panel, "/admin/pieces/save", {"name": "bad", "note": "ă" * 1200, "short": "x"})
    page = panel.get("/admin/pieces/").text  # (panel.js puts it back from the tab, and takes this word away)
    assert "data-kept-lost" in page and 'name="name" value="bad"' in page
    r = send(panel, "/admin/pieces/save", {"name": "bad", "note": "ă" * 900})  # short enough, but not for a cookie
    assert len(r.headers["set-cookie"].split(";")[0]) <= MAX_COOKIE + 40
    page = panel.get("/admin/pieces/").text
    assert "data-kept-lost" in page and 'name="name" value="bad"' in page  # the long one is dropped, the rest stays
    send(panel, "/admin/pieces/save", {"name": "bad"})
    assert "data-kept-lost" not in panel.get("/admin/pieces/").text


def test_a_script_gets_the_answer_it_always_did(panel):
    data = {"csrf_token": panel.cookies["nest_csrf"], "name": "bad"}
    r = panel.post("/admin/pieces/save", data=data, headers={"Referer": "http://testserver/admin/pieces/"})
    assert r.status_code == 400 and r.json() == {"detail": "This name is <taken>."}
    r = panel.post("/admin/pieces/save", data=data, headers={**HTML, "HX-Request": "true"})
    assert r.status_code == 400 and r.json()["detail"]
    r = panel.post("/admin/pieces/typed", data={"csrf_token": panel.cookies["nest_csrf"]})
    assert r.status_code == 422 and isinstance(r.json()["detail"], list)


def test_a_field_missing_is_said_in_words(panel):
    r = send(panel, "/admin/pieces/typed", {"hours": "many"})
    assert r.status_code == 303
    assert "missing or cannot be read" in panel.get("/admin/pieces/").text


def test_a_refusal_goes_back_only_inside_the_panel(panel):
    token = panel.cookies["nest_csrf"]
    for referer in ("http://evil.example/admin/pieces/", "http://testserver/cont/account", "http://testserver/administrator", ""):
        r = panel.post("/admin/pieces/save", data={"csrf_token": token, "name": "bad"}, headers={**HTML, "Referer": referer}, follow_redirects=False)
        assert r.status_code == 400 and "This name is &lt;taken&gt;." in r.text and "panel-shell" in r.text, referer
    r = send(panel, "/admin/pieces/save", {"name": "bad", "panel_back": "//evil.example/admin/"})
    assert r.headers["location"] == "/admin/pieces/"
    r = panel.post("/admin/pieces/save", data={"name": "bad"}, headers={**HTML, "Referer": "http://testserver/admin/pieces/"}, follow_redirects=False)
    assert r.status_code == 403 and "taken" not in panel.get("/admin/pieces/").text  # forged: nothing is carried back


def test_a_notice_is_only_what_the_panel_wrote(panel):
    panel.cookies.set("nest_admin_said", "eyJpdGVtcyI6W3sidGV4dCI6ImZha2UifV19.0123", path="/admin")
    assert "fake" not in panel.get("/admin/pieces/").text


def test_errors_are_said_in_the_panels_frame(panel):
    r = panel.get("/admin/pieces/fail", headers=HTML)
    assert r.status_code == 400 and "The far server said no." in r.text and "panel-shell" in r.text
    r = panel.get("/admin/pieces/fail?status=404", headers={**HTML, "Accept-Language": "ro"})
    assert r.status_code == 404 and "Pagina nu există." in r.text and "Not Found" not in r.text
    assert panel.get("/admin/nowhere", headers=HTML).status_code == 404
    assert panel.get("/nowhere", headers=HTML).text.count("panel-shell") == 0  # the site's own page there


def test_a_stranger_is_told_nothing_of_the_panel(tmp_path):
    with TestClient(build(tmp_path)) as c:
        assert "panel-shell" not in c.get("/admin/nowhere", headers=HTML).text


def test_what_was_done_is_said_without_the_notifications_module(panel):
    r = send(panel, "/admin/pieces/save", {"name": "good"})
    assert r.status_code == 303
    assert '<p class="notice ok" role="status">Saved it.</p>' in panel.get("/admin/pieces/").text
    assert "Saved it." not in panel.get("/admin/pieces/").text
    r = panel.post("/admin/pieces/save", data={"csrf_token": panel.cookies["nest_csrf"]}, headers={"HX-Request": "true"}, follow_redirects=False)
    assert r.status_code == 303
    r = send(panel, "/admin/pieces/refuse")
    assert r.headers["location"] == "/admin/pieces/one/x" and "Not today." in panel.get("/admin/pieces/one/x").text


def test_with_the_notifications_module_it_says_them(tmp_path):
    app = build(tmp_path, APP.replace("  - {name: pieces}", "  - {name: pieces}\n  - {name: notifications}"))
    with TestClient(app) as c:
        sign_in(c, app, "root@example.ro", ("admin",))
        send(c, "/admin/pieces/save", {"name": "good"})
        page = c.get("/admin/pieces/").text
        assert page.count("Saved it.") == 1 and "toast-success" in page
        send(c, "/admin/pieces/save", {"name": "bad"})  # a refusal stands atop the page all the same
        assert 'class="notice danger" role="alert"' in c.get("/admin/pieces/").text


# --- a question before a risky act ---------------------------------------------------------------------------


def test_a_risky_act_waits_for_its_confirmation(panel):
    done = panel.app.state.done
    r = send(panel, "/admin/pieces/stop", {"why": "a <test>"}, page="/admin/pieces/?tab=Lab")
    assert r.status_code == 200 and not done
    assert "Stop it?" in r.text and "<li>12 are on it now</li>" in r.text
    assert '<input type="hidden" name="why" value="a &lt;test&gt;">' in r.text
    assert r.text.count('name="csrf_token"') >= 1 and 'href="/admin/pieces/?tab=Lab"' in r.text
    r = send(panel, "/admin/pieces/stop", {"why": "a <test>", "confirmed": "yes"})
    assert r.status_code == 303 and done == [("stop", "a <test>")]


def test_a_script_is_told_that_nothing_was_done(panel):
    r = panel.post("/admin/pieces/stop", data={"csrf_token": panel.cookies["nest_csrf"], "why": "x"})
    assert r.status_code == 409 and r.json()["detail"] == "confirmation needed" and not panel.app.state.done


def test_a_time_to_come_is_not_how_long_it_took():
    """The modules' catalogs are one: a key of the panel's times is no other module's."""
    import json

    ours = json.loads((STATIC.parent / "locales" / "ro.json").read_text(encoding="utf-8"))
    for f in STATIC.parents[4].glob("*/src/*/locales/ro.json"):
        said = json.loads(f.read_text(encoding="utf-8"))
        for key in ("in {t}", "{t} ago", "now"):
            assert said.get(key, ours[key]) == ours[key], (f, key)


def test_what_is_wrong_stands_first_on_the_home(panel):
    from types import SimpleNamespace

    from nest_admin import dashboard

    given = [{"title": "Wide", "wide": True, "order": 0}, {"title": "Small", "order": 5}, {"title": "Wrong", "wide": True, "first": True, "order": 9}]
    nest = SimpleNamespace(gather=lambda *a: [given])
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(nest=nest)))
    user = SimpleNamespace(has=lambda role: False)
    assert [p["title"] for p in dashboard.panels(request, user)] == ["Wrong", "Small", "Wide"]


def test_the_worst_asks_for_a_name(panel):
    done = panel.app.state.done
    for said in ({}, {"confirmed": "yes"}, {"confirmed": "Alfa"}):
        r = send(panel, "/admin/pieces/delete", said)
        assert r.status_code == 200 and not done
        assert ("That is not the name" in r.text) is bool(said)
    assert send(panel, "/admin/pieces/delete", {"confirmed": " alfa "}).status_code == 303 and done


def test_both_languages_say_the_same_things():
    import json

    words = {}
    for lang in ("ro", "en"):
        words[lang] = json.loads((STATIC.parent / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    missing = {k for k in words["en"] if k not in words["ro"]}
    assert not missing
