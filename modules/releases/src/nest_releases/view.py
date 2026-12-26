"""What is shown and served: this site's own releases and those of its sources, as one list,
newest first. Of two tellings of one version of one product, the one listed first is taken."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from nest_releases import form
from nest_releases.own import Own
from nest_releases.reader import Reader, Source

PICTURES = "/_releases/"  # where the pictures are served, whatever the module's route


@dataclass(frozen=True)
class Picture:
    src: str
    thumb: str
    caption: str


@dataclass(frozen=True)
class Release:
    """One release, in the reader's language: plain text, to be escaped where it is shown (as every
    template does by itself)."""

    version: str
    date: date
    title: str
    text: str
    url: str
    pictures: tuple[Picture, ...]
    name: str  # the product's
    key: str  # ... as an address has it: "my-game"
    source: str  # the address it was read at; "" for this site's own
    proposals: tuple[int, ...] = ()  # those it carries out, by their numbers where they are shown
    issues: tuple[int, ...] = ()  # the problems it mends, by theirs

    @property
    def paragraphs(self) -> list[str]:
        return [p for p in self.text.split("\n\n") if p]

    @property
    def anchor(self) -> str:
        return f"{self.key}-{self.version}"


class News:
    """The merged list, made again when the file or a source's copy changed."""

    def __init__(self, own: Own, reader: Reader, *, listed: Callable[[], list[Source]], name: Callable[[], str], last: Callable[[], bool]):
        self.own, self.reader, self.listed, self.name, self.last = own, reader, listed, name, last
        self._made: tuple[Any, list[dict[str, Any]]] = (None, [])
        self._bodies: OrderedDict[str, tuple[Any, bytes, str, str]] = OrderedDict()

    def all(self) -> list[dict[str, Any]]:
        own, name, last = self.own.read(), self.name(), self.last()
        held = [(s, self.reader.held(s)) for s in self.listed()]
        mark = (own.stamp, name, last, tuple((s, h.stamp) for s, h in held))
        made = self._made
        if made[0] == mark:
            return made[1]
        tellings = [(s.name or h.name or name, s.address, self._told(s, h), self._copies(h)) for s, h in held]
        tellings.insert(len(tellings) if last else 0, (name, "", own.told.releases, self._own_pictures))
        found: dict[tuple[str, str], dict[str, Any]] = {}
        for whose, address, releases, pictures in tellings:
            for r in releases:
                product = r.get("name") or whose
                key = (form.slug(product), r["version"])
                if key not in found:
                    found[key] = {**r, "name": product, "key": key[0], "source": address, "pictures": pictures(r)}
        rows = sorted(found.values(), key=lambda r: (r["date"], form.order(r["version"])), reverse=True)
        self._made = (mark, rows)
        return rows

    @staticmethod
    def _told(source: Source, held: Any) -> list[dict[str, Any]]:
        """A source's releases; one given a name in the setting tells of that product alone, whatever it says of others."""
        if not source.name:
            return held.releases
        its = {form.slug(source.name), form.slug(held.name)}
        return [{k: v for k, v in r.items() if k != "name"} for r in held.releases if not r.get("name") or form.slug(r["name"]) in its]

    @staticmethod
    def _own_pictures(r: dict[str, Any]) -> list[dict[str, Any]]:
        return [{**p, "src": PICTURES + p["src"], "thumb": PICTURES + p["thumb"]} for p in r.get("pictures", ())]

    @staticmethod
    def _copies(held: Any) -> Callable[[dict[str, Any]], list[dict[str, Any]]]:
        def here(r: dict[str, Any]) -> list[dict[str, Any]]:
            shown = []
            for p in r.get("pictures", ()):
                whole, small = held.copy_of(p["src"]), held.copy_of(p["thumb"])
                if whole:
                    thumb = whole.get("thumb") if p["thumb"] == p["src"] or not small else small["name"]
                    shown.append({**p, "src": PICTURES + whole["name"], "thumb": PICTURES + (thumb or whole["name"])})
            return shown

        return here

    def ready(self) -> bool:
        """Whether what is served is the whole: not while a source was never asked, or the site's own
        file cannot be read; who follows this site would take what is not told for withdrawn."""
        return self.own.read().problem is None and all(self.reader.held(s).tried for s in self.listed())

    def feed(self, base: str) -> tuple[bytes, str]:
        """/releases.json for the site at ``base``, and its ETag."""
        rows, name = self.all(), self.name()
        kept = self._bodies.get(base)
        if kept is None or kept[0] is not rows or kept[3] != name:
            out = []
            for r in rows:
                one = {k: r[k] for k in ("version", "date", "title", "text", "url", *form.BROUGHT) if k in r}
                if r["key"] != form.slug(name):
                    one["name"] = r["name"]
                if one.get("url", "").startswith("/"):
                    one["url"] = base + one["url"]
                one["pictures"] = [{**p, "src": base + p["src"], "thumb": base + p["thumb"]} for p in r["pictures"]]
                out.append(one)
            body = json.dumps({"format": form.FORMAT, "name": name, "releases": out}, ensure_ascii=False, separators=(",", ":")).encode()
            kept = self._bodies[base] = (rows, body, f'"{hashlib.sha256(body).hexdigest()[:32]}"', name)
            while len(self._bodies) > 4:  # (an address is what the visitor says it is)
                self._bodies.popitem(last=False)
        return kept[1], kept[2]


class Releases:
    """What a template has as ``releases``, and Python from ``nest_releases.of(request)``."""

    def __init__(self, news: News, locale: str, default: str, *, page: str | None, feed: str | None):
        self._news, self._locale, self._default = news, locale, default
        self.page, self.feed = page, feed  # the addresses of the module's page and of the feed, if any

    def _rows(self, name: str) -> list[dict[str, Any]]:
        rows = self._news.all()
        return [r for r in rows if r["source"] == name or r["key"] == form.slug(name)] if name else rows

    def latest(self, count: int = 3, name: str = "") -> list[Release]:
        """The newest ``count``: of every product, or of one (its name, or its source's address)."""
        return [self._one(r) for r in self._rows(name)[: max(0, int(count))]]

    def all(self, name: str = "") -> list[Release]:
        """Every release, newest first: of every product, or of one (its name, or its source's address)."""
        return [self._one(r) for r in self._rows(name)]

    def some(self, start: int, count: int, name: str = "") -> tuple[list[Release], int]:
        """A page of them, and how many there are."""
        rows = self._rows(name)
        return [self._one(r) for r in rows[start : start + count]], len(rows)

    def names(self) -> dict[str, str]:
        """The products told of, by key: {"my-game": "My Game"}, the one with the newest release first."""
        found: dict[str, str] = {}
        for r in self._news.all():
            found.setdefault(r["key"], r["name"])
        return found

    def _said(self, texts: dict[str, str] | None) -> str:
        if not texts:
            return ""
        for code in (self._locale, self._locale.split("-")[0], self._default, "en"):
            if code in texts:
                return texts[code]
        return next(iter(texts.values()))

    def _one(self, r: dict[str, Any]) -> Release:
        return Release(
            r["version"], date.fromisoformat(r["date"]), self._said(r["title"]), self._said(r.get("text")), r.get("url", ""),
            tuple(Picture(p["src"], p["thumb"], self._said(p.get("caption"))) for p in r["pictures"]),
            r["name"], r["key"], r["source"], *(tuple(r.get(what, ())) for what in form.BROUGHT),
        )
