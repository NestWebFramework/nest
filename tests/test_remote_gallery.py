"""Photos from another site's galleries: a gallery's places (its editor, the setting, the
list at /places.json), and the remote-gallery module that shows them on another site."""

import json
import re
import textwrap
import time

import pytest
from fastapi.testclient import TestClient
from nest_auth.sessions import create_user
from nest_gallery import places, service
from nest_gallery.models import Photo
from nest_remote_gallery import source

from nest import create_app

PASSWORD = "correct horse battery"
SOURCE = """
module: {name: photos, id: test.app.photos, type: application, version: 0.1.0}
application: {title: Foto, port: 8000, theme: base, languages: [ro, en], language_urls: prefix}
modules:
  - {name: auth, route: /cont}
  - {name: admin, route: /admin}
  - {name: media, route: /media}
  - name: gallery
    route: /galerii
    config: {places: "feldru = settlement:33257; none = settlement:1; dej = wrong"}
bind:
  nest.db: {providers: [db-sqlite]}
  nest.storage: {providers: [storage-local]}
"""
SHOWS = """
module: {name: valley, id: test.app.valley, type: application, version: 0.1.0}
application: {title: Valea, port: 8001, theme: base, languages: [ro]}
modules:
  - {name: auth, route: /cont}
  - {name: admin, route: /admin}
  - {name: media, route: /media}
  - {name: content, route: /, core: true}
  - name: remote-gallery
    config: {sources: "https://photos.example/galerii; altul = https://other.example/g", photos: 4}
bind:
  nest.db: {providers: [db-sqlite]}
  nest.storage: {providers: [storage-local]}
  nest.search: {providers: [search-sqlite]}
"""


def _site(tmp_path, name, manifest):
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    (root / "module.yml").write_text(textwrap.dedent(manifest), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / f"{name}-ws")})


def _gallery(db, title, n, parent=None):
    c = service.create(db, title, parent)
    with db.session() as s, s.begin():
        for i in range(n):
            s.add(Photo(collection_id=c.id, position=i, key=f"uploads/{c.slug}-{i}.jpg"))
    return c


@pytest.fixture
def photos(tmp_path):
    app = _site(tmp_path, "photos", SOURCE)
    db = app.state.nest.bindings.get("nest.db")
    feldru, dej = _gallery(db, "Feldru", 6), _gallery(db, "Dej", 2)
    app = _site(tmp_path, "photos", SOURCE)  # started again: the setting's places are given
    with TestClient(app, base_url="https://photos.example", follow_redirects=False) as client:
        client.nest = app.state.nest
        client.db = app.state.nest.bindings.get("nest.db")
        client.feldru, client.dej = feldru.id, dej.id
        create_user(client.db, "ed@example.ro", PASSWORD, roles=("editor",))
        client.get("/healthz")
        client.post(
            "/cont/login",
            data={
                "csrf_token": client.cookies["nest_csrf"],
                "email": "ed@example.ro",
                "password": PASSWORD,
            },
        )
        yield client


@pytest.fixture
def valley(tmp_path, photos, monkeypatch):
    """The site showing them: its questions go to the other application, in memory."""
    source._kept.clear()
    asked = []

    def get(url):
        asked.append(url)
        if not url.startswith("https://photos.example/"):
            raise OSError("unknown host")
        return photos.get(url.removeprefix("https://photos.example")).json()

    monkeypatch.setattr(source, "_get", get)
    app = _site(tmp_path, "valley", SHOWS)
    with TestClient(app) as client:
        client.nest, client.asked = app.state.nest, asked
        yield client


def _save(c, gallery, **more):
    row = service.by_id(c.db, gallery)
    data = {"title": row.title, "slug": row.slug, "published": "1", "places_form": "1"}
    return c.post(
        f"/admin/gallery/{gallery}", data={**data, **more, "csrf_token": c.cookies["nest_csrf"]}
    )


def _show(c, text):
    """A shortcode, as a page's text has it."""
    from starlette.requests import Request

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [],
        "query_string": b"",
        "app": c.app,
    }
    request = Request(scope)
    request.state.locale = "ro"
    return str(c.nest.shortcodes.expand(text, request))


# -- the site that has the photos -------------------------------------------------------------


def test_the_settings_places_are_given_once(photos, tmp_path):
    assert [p["ref"] for p in places.of(photos.db, photos.feldru)] == ["settlement:33257"]
    assert places.of(photos.db, photos.dej) == []  # "wrong" is no reference
    places.save(photos.db, photos.feldru, [])  # an editor takes it away
    assert places.give(photos.db, "feldru = settlement:33257") == 0
    assert places.of(photos.db, photos.feldru) == []


def test_the_list_gives_the_galleries_of_a_place(photos):
    got = photos.get("/galerii/places.json", params={"ref": "settlement:33257", "photos": 2}).json()
    (g,) = got["galleries"]
    assert (g["slug"], g["count"], len(g["photos"])) == ("feldru", 6, 2)
    assert g["url"] == "https://photos.example/galerii/feldru/"
    assert g["photos"][0]["small"].startswith("https://photos.example/media/uploads/feldru-0.jpg")
    assert g["photos"][0]["alt"] == "Feldru (1)"
    english = photos.get("/galerii/places.json?all=1&lang=en").json()
    assert english["all"] and english["galleries"][0]["url"].endswith("/en/galerii/feldru/")
    for nothing in ("", "?ref=settlement:9", "?ref=<b>", "?gallery=none"):
        assert photos.get(f"/galerii/places.json{nothing}").json()["galleries"] == []
    assert len(photos.get("/galerii/places.json?gallery=dej").json()["galleries"][0]["photos"]) == 2


def test_an_unpublished_gallery_is_not_given_nor_one_in_an_album_hidden(photos):
    album = service.create(photos.db, "Valea")
    _gallery(photos.db, "Una", 3, album.id)
    two = _gallery(photos.db, "Doua", 3, album.id)
    places.save(photos.db, album.id, [{"ref": "region:valea", "name": "Valea"}])
    (g,) = photos.get("/galerii/places.json?ref=region:valea").json()["galleries"]
    names = [re.search(r"uploads/(\w+)-", p["small"])[1] for p in g["photos"]]
    assert g["count"] == 6 and sorted(names[:2]) == ["doua", "una"]  # one of each in turn
    for gallery in (two.id, photos.feldru):
        with photos.db.session() as s, s.begin():
            s.get(service.Collection, gallery).published = False
    assert photos.get("/galerii/places.json?ref=region:valea").json()["galleries"][0]["count"] == 3
    assert photos.get("/galerii/places.json?ref=settlement:33257").json()["galleries"] == []


def test_the_editor_finds_a_place_ticks_it_and_takes_it_away(photos):
    known = {
        "ref": "settlement:55017",
        "name": "Dej",
        "detail": "municipiu, județul Cluj",
        "url": "",
    }
    page = photos.get(f"/admin/gallery/{photos.dej}").text
    assert 'name="place_refs"' in page and "place_q" not in page  # nobody finds places here
    assert _save(photos, photos.dej, place_refs="settlement:55017 <x>").status_code == 303
    assert places.of(photos.db, photos.dej)[0]["name"] == "settlement:55017"

    def find(asked):
        if asked.get("refs"):
            return [known] if known["ref"] in asked["refs"] else []
        return [known] if asked["q"] == "Dej" else []

    photos.nest._lookups["places.find"] = [("atlas", find)]
    _save(photos, photos.dej)  # none ticked
    assert places.of(photos.db, photos.dej) == []
    found = _save(photos, photos.dej, action="find", place_q="Dej", title="Dej nou")
    assert found.status_code == 200 and "județul Cluj" in found.text and "Dej nou" in found.text
    assert places.of(photos.db, photos.dej) == []  # only looked for
    assert (
        "Niciun loc cu acest nume." in _save(photos, photos.dej, action="find", place_q="Nu").text
    )
    _save(photos, photos.dej, place="settlement:55017")
    assert places.of(photos.db, photos.dej) == [{k: known[k] for k in ("ref", "name", "detail")}]
    # a form without the field (another page's, an older one) leaves the places alone
    row = service.by_id(photos.db, photos.dej)
    photos.post(
        f"/admin/gallery/{photos.dej}",
        data={"title": row.title, "slug": row.slug, "csrf_token": photos.cookies["nest_csrf"]},
    )
    assert len(places.of(photos.db, photos.dej)) == 1


# -- the site that shows them -----------------------------------------------------------------


def test_a_places_photos_are_shown_linked_to_their_gallery(valley):
    html = _show(valley, '[photos place="settlement:33257"]')
    assert html.count("<img") == 4  # the setting's number
    assert html.count('href="https://photos.example/galerii/feldru/"') == 5
    assert "Fotografii de pe photos.example" in html and "Feldru (6 fotografii)" in html
    assert "remote-gallery-strip" in _show(
        valley, '[photos place="settlement:33257" look="strip" n="2"]'
    )
    assert _show(valley, '[photos gallery="dej"]').count("<img") == 2
    for nothing in ('place="settlement:9"', 'place=""', 'gallery="../x"', 'gallery="dej" from="altul"',
                    'gallery="dej" from="nobody"'):  # fmt: skip
        assert _show(valley, f"[photos {nothing}]") == ""


def test_the_page_policy_takes_pictures_from_the_sources(valley):
    policy = valley.get("/").headers["content-security-policy"]
    pictures = next(d for d in policy.split("; ") if d.startswith("img-src"))
    assert "https://photos.example" in pictures and "https://other.example" in pictures


def test_the_other_site_is_asked_once_and_may_be_away(valley, monkeypatch):
    for ref in ("settlement:33257", "settlement:9", "settlement:10"):
        _show(valley, f'[photos place="{ref}"]')
    assert len(valley.asked) == 1

    def down(url):
        valley.asked.append(url)
        raise OSError("down")

    monkeypatch.setattr(source, "_get", down)
    for kept in source._kept.values():
        kept.until = 1e-9  # its time has passed
    assert _show(valley, '[photos place="settlement:33257"]').count("<img") == 4
    until = time.monotonic() + 5
    while len(valley.asked) < 2 and time.monotonic() < until:
        time.sleep(0.01)
    assert _show(valley, '[photos place="settlement:33257"]').count("<img") == 4
    assert len(valley.asked) == 2  # not asked again at once
    source._kept.clear()
    assert _show(valley, '[photos place="settlement:33257"]') == ""


def test_what_is_told_from_another_address_is_not_shown():
    s = source.parse("https://photos.example/galerii/")[0]
    good = {"small": "https://photos.example/a", "large": "https://photos.example/b"}
    bad = {"small": "https://photos.example.evil/a", "large": "https://photos.example/b"}
    g = {
        "url": "https://photos.example/galerii/x/",
        "title": "X",
        "photos": [good, bad, "no", None],
    }
    assert len(source._gallery(s, g)["photos"]) == 1
    assert source._gallery(s, {**g, "url": "javascript:alert(1)"}) is None
    assert source._gallery(s, {**g, "photos": [bad]}) is None
    assert source.parse("http://plain.example/g; ftp://x; nothing; https://u:p@x.example/") == []
    two = source.parse("a = https://a.example/g; https://www.b.example/h/")
    assert [(x.name, x.url) for x in two] == [
        ("a", "https://a.example/g"),
        ("b.example", "https://www.b.example/h"),
    ]
    assert json.dumps(source._gallery(s, g))


def test_the_block_shows_them_in_a_themes_region(valley):
    asked = []
    html = valley.nest.templates.get_template("remote-gallery/block_photos.html").render(
        block={"gallery": "feldru", "n": "3"},
        photos_from=lambda block, **kw: asked.append({**block, **kw}) or "shown",
        _=lambda text: text,
    )
    assert "shown" in html and asked == [{"gallery": "feldru", "n": "3", "title": "Photographs"}]
