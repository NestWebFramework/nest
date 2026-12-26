"""The other end: the feeds followed, each asked every few minutes by one worker, and this site's
copies of what they told, in the workspace (data/releases/): a file for each source, and the
pictures, named by their content. Every worker shows what the files say.

A source that does not answer, or answers with something else than a feed, changes nothing but the
word on when it was last read well. A release it no longer tells goes, with its pictures. A
picture replaced at the source is shown as it was until the new one is here.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

from nest_releases import form, net
from nest_releases.own import kind

FEED_MOST, FEED_SECONDS = 2 * 2**20, 20.0
PICTURE_MOST, PICTURE_SECONDS, PIXELS_MOST = 5 * 2**20, 30.0, 16_000_000
ROUND_SECONDS = 300.0  # one source's pictures in one round; the rest come with the next
SOURCE_MOST = 500 * 2**20  # bytes of pictures kept of one source
FREE_LEAST = 500 * 2**20  # ... and none more once the disk, the rest of the site's too, has only this left
SOURCES_MAX, AT_ONCE = 20, 3
AGAIN = {"status": 3600.0, "content": 86400.0}  # a picture refused is asked again after this long
THUMB = 640
ENDINGS = {"image/webp": "webp", "image/png": "png", "image/jpeg": "jpg"}
KEPT = re.compile(r"[0-9a-f]{32}\.(webp|png|jpg)")


@dataclass(frozen=True)
class Source:
    address: str
    name: str = ""  # instead of the one it gives itself

    @property
    def key(self) -> str:
        return hashlib.sha256(self.address.encode()).hexdigest()[:16]


def sources(text: str) -> tuple[list[Source], list[form.Note]]:
    """The feeds the setting names, in their order, and what is wrong with it."""
    found: dict[str, Source] = {}
    wrong: list[form.Note] = []
    for entry in (e.strip() for e in re.split(r"[;\n]", text or "")):
        if not entry:
            continue
        address, _, name = (p.strip() for p in entry.partition("|"))
        if not form.web(address) or urlsplit(address).fragment:
            wrong.append(("'{text}' is not a web address.", {"text": form.line(entry, 80)}))
            continue
        parts = urlsplit(address)
        if parts.path in ("", "/") and not parts.query:
            address = urlunsplit((parts.scheme, parts.netloc, "/releases.json", "", ""))
        if address in found:
            wrong.append(("'{text}' is written twice.", {"text": address[:80]}))
        elif len(found) == SOURCES_MAX:
            wrong.append(("At most {n} sources are read.", {"n": SOURCES_MAX}))
            break
        else:
            found[address] = Source(address, form.line(name, form.NAME_MAX))
    return list(found.values()), wrong


@dataclass
class Held:
    """What is kept of a source."""

    name: str = ""
    by: str = ""  # what read it: another version of this module reads it anew
    etag: str = ""
    tried: float = 0.0
    well: float = 0.0
    problem: Any = None  # a note: why the last reading did not go well
    notes: list[Any] = field(default_factory=list)
    releases: list[dict[str, Any]] = field(default_factory=list)  # its pictures' addresses there
    copies: dict[str, dict[str, Any]] = field(default_factory=dict)  # address → name, size (and thumb)
    refused: dict[str, float] = field(default_factory=dict)  # address → when to ask again
    stamp: tuple[int, ...] = field(default=(), compare=False)

    def copy_of(self, address: str) -> dict[str, Any] | None:
        """This site's copy of a picture: the very one, else the one it had at that address before."""
        if found := self.copies.get(address):
            return found
        plain = address.partition("?")[0]
        return next((c for a, c in self.copies.items() if a.partition("?")[0] == plain), None)

    def wanted(self) -> Iterator[tuple[str, bool]]:
        """Each picture's address, and whether a small one is to be made of it: newest first."""
        for r in self.releases:
            for p in r.get("pictures", ()):
                if p["thumb"] != p["src"]:
                    yield p["thumb"], False
                yield p["src"], p["thumb"] == p["src"]

    def missing(self) -> int:
        return len({a for a, _ in self.wanted() if a not in self.copies})


class Reader:
    def __init__(
        self,
        folder: Path,
        *,
        version: str,
        language: str,
        listed: Callable[[], list[Source]],
        origins: Callable[[], set[tuple[str, str, int]]],
        private: Callable[[], bool],
        log: logging.Logger,
    ):
        self.folder, self.pictures = folder, folder / "pictures"
        self.version, self.language = version, language
        self.listed, self.origins, self.private, self.log = listed, origins, private, log
        self.stopping = threading.Event()
        self._held: dict[str, Held] = {}
        self._turns = threading.BoundedSemaphore(AT_ONCE)

    # --- what is kept ------------------------------------------------------------------

    def _file(self, key: str) -> Path:
        return self.folder / f"{key}.json"

    def held(self, source: Source) -> Held:
        """What is kept of a source, read again when another worker wrote it. Not to be changed."""
        try:
            st = self._file(source.key).stat()
            stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return Held()
        found = self._held.get(source.key)
        if found is None or found.stamp != stamp:
            found = self._held[source.key] = self._load(source.key, stamp)
        return found

    def _load(self, key: str, stamp: tuple[int, ...] = ()) -> Held:
        try:
            return Held(**json.loads(self._file(key).read_text(encoding="utf-8")), stamp=stamp)
        except (OSError, ValueError, TypeError):
            return Held(stamp=stamp)

    def _save(self, key: str, held: Held) -> None:
        kept = {k: v for k, v in vars(held).items() if k != "stamp"}
        _write(self._file(key), json.dumps(kept).encode())

    # --- asked for now -----------------------------------------------------------------

    def ask(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "asked").touch()

    def asked(self, *, take: bool = False) -> bool:
        there = (self.folder / "asked").exists()
        if there and take:
            (self.folder / "asked").unlink(missing_ok=True)
        return there

    # --- a round -----------------------------------------------------------------------

    def begin(self) -> list[threading.Thread]:
        """Every source read, each in a thread of its own (a few at a time), so that a slow one
        holds up neither the others nor the pages; the site may stop without waiting for them."""
        self.pictures.mkdir(parents=True, exist_ok=True)
        threads = [threading.Thread(target=self._one, args=(s,), name="nest-releases", daemon=True) for s in self.listed()]
        for t in threads:
            t.start()
        return threads

    def _one(self, source: Source) -> None:
        with self._turns:
            if self.stopping.is_set():
                return
            try:
                self.read(source)
            except Exception:  # one source never ends the rounds
                self.log.exception("reading %s failed", source.address)

    def read(self, source: Source) -> Held:
        """One source: its feed, then the pictures not here yet."""
        held = self._load(source.key)
        by = f"{self.version} {sorted(self.origins())}"
        held.tried = time.time()
        try:
            answer = net.get(source.address, most=FEED_MOST, seconds=FEED_SECONDS, private=self.private(),
                             etag=held.etag if held.by == by else "", accept="application/json")
            if answer.status == 200:
                self._take(source, held, answer.body)
                held.etag, held.by = answer.etag, by
            held.problem = None
            held.well = time.time()
        except (net.Refused, form.FormatError) as e:
            if held.problem is None or held.problem[0] != e.message:
                self.log.warning("%s: %s What it told before stays.", source.address, e)
            held.problem = [e.message, e.params]
            self._save(source.key, held)
            return held
        self._save(source.key, held)
        if self._fetch(source, held):
            self._save(source.key, held)
        return held

    def _take(self, source: Source, held: Held, body: bytes) -> None:
        try:
            raw = json.loads(body)
        except (ValueError, RecursionError):
            raise form.FormatError("It is not a feed of releases.") from None
        allowed = {form.origin(source.address), *self.origins()}

        def place(value: Any) -> str:
            """A picture's address, if it is of an origin allowed ("" if not)."""
            try:
                address = form.web(urljoin(source.address, value)) if isinstance(value, str) and value else ""
            except ValueError:
                return ""
            if not address:
                return ""
            if source.address.startswith("https:") and address.startswith("http:"):
                address = "https:" + address[5:]  # a site behind a proxy that did not say it was asked safely
            return address if form.origin(address) in allowed else ""

        def picture(p: dict[str, Any]) -> tuple[dict[str, str] | None, form.Note | None]:
            src = place(p.get("src"))
            if not src:
                return None, ("a picture is not at the source's own address.", {})
            return {"src": src, "thumb": place(p.get("thumb")) or src}, None

        told = form.feed(raw, language=self.language, picture=picture)
        # a release told badly this time is shown as it was told before
        told.releases += [r for r in held.releases if r["version"] in told.broken]
        held.name, held.releases, held.notes = told.name, told.releases, [list(n) for n in told.notes]

    def _fetch(self, source: Source, held: Held) -> bool:
        """The pictures not here yet; whether anything changed."""
        end, failed, got = time.monotonic() + ROUND_SECONDS, 0, 0
        now, changed = time.time(), False
        wanted = dict(held.wanted())
        size = sum(c["size"] for c in held.copies.values())
        for address, small in wanted.items():
            if address in held.copies or held.refused.get(address, 0) > now:
                continue
            if self.stopping.is_set() or time.monotonic() > end or failed >= 3 or size > SOURCE_MOST:
                break
            if shutil.disk_usage(self.pictures).free < FREE_LEAST:
                self.log.warning("%s: its pictures are not kept, the disk is nearly full", source.address)
                break
            try:
                answer = net.get(address, most=PICTURE_MOST, seconds=PICTURE_SECONDS, private=self.private(), accept="image/webp,image/png,image/jpeg")
                held.copies[address] = copy = self._keep(answer.body, small)
                held.refused.pop(address, None)
                size, failed, got, changed = size + copy["size"], 0, got + 1, True
                if got % 20 == 0:  # shown as they come
                    self._save(source.key, held)
            except net.Refused as e:
                self.log.info("%s: %s", address, e)
                if e.lasting:
                    held.refused[address], changed = now + AGAIN["status"], True
                else:
                    failed += 1
            except NotAPicture as e:
                self.log.warning("%s is not a picture that can be shown (%s)", address, e)
                held.refused[address], changed = now + AGAIN["content"], True
        # what is shown no more: neither wanted, nor standing in for one that has not come
        waiting = {a.partition("?")[0] for a in wanted if a not in held.copies}
        standing = {plain: a for a in held.copies if a not in wanted and (plain := a.partition("?")[0]) in waiting}  # (the last one)
        kept = {a: c for a, c in held.copies.items() if a in wanted or standing.get(a.partition("?")[0]) == a}
        refused = {a: t for a, t in held.refused.items() if a in wanted}
        changed = changed or len(kept) != len(held.copies) or len(refused) != len(held.refused)
        held.copies, held.refused = kept, refused
        return changed

    def _keep(self, data: bytes, small: bool) -> dict[str, Any]:
        type_, thumb = check(data, small)
        copy: dict[str, Any] = {"name": self._put(data, ENDINGS[type_]), "size": len(data) + len(thumb)}
        if thumb:
            copy["thumb"] = self._put(thumb, "webp")
        return copy

    def _put(self, data: bytes, ending: str) -> str:
        name = f"{hashlib.sha256(data).hexdigest()[:32]}.{ending}"
        path = self.pictures / name
        if not path.is_file():
            _write(path, data)
        return name

    def tidy(self) -> None:
        """After a round (no thread of it running): the sources followed no more go, and the
        pictures no source holds."""
        keys = {s.key for s in self.listed()}
        used: set[str] = set()
        for path in self.folder.glob("*.json"):
            if path.stem not in keys:
                path.unlink(missing_ok=True)
                continue
            for c in self._load(path.stem).copies.values():
                used |= {c["name"], c.get("thumb", "")}
        for path in self.pictures.iterdir():
            if path.name not in used:
                path.unlink(missing_ok=True)


class NotAPicture(Exception):
    pass


def check(data: bytes, small: bool = False) -> tuple[str, bytes]:
    """The type of a still picture (WebP, PNG or JPEG, read whole), and one made ``small`` of it."""
    from PIL import Image, ImageOps  # noqa: PLC0415 - only a new picture needs it

    type_ = kind(data[:16])
    if not type_:
        raise NotAPicture("not WebP, PNG or JPEG")
    try:
        with Image.open(io.BytesIO(data), formats=("WEBP", "PNG", "JPEG")) as img:
            if img.width * img.height > PIXELS_MOST or getattr(img, "n_frames", 1) > 1:
                raise NotAPicture("too many pixels, or moving")
            img.load()
            if not small:
                return type_, b""
            pic = ImageOps.exif_transpose(img)
            if pic.mode not in ("RGB", "RGBA"):
                pic = pic.convert("RGBA" if "transparency" in pic.info else "RGB")
            pic.thumbnail((THUMB, THUMB * 2))
            out = io.BytesIO()
            pic.save(out, "WEBP", quality=80)
            return type_, out.getvalue()
    except NotAPicture:
        raise
    except Exception as e:  # whatever Pillow says of a file it cannot read
        raise NotAPicture(type(e).__name__) from None


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
