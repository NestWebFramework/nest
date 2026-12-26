"""The application's own releases: a YAML file and the folder of its pictures.

    releases:
    - version: "1.2.0"            # in quotes: 1.20 is a number, and its nought is lost
      date: "2026-12-24"
      title: {ro: …, en: …}       # or one text, in the site's first language
      text: {ro: …, en: …}
      url: /blog/1-2/             # optional: a page of this site, or an address
      pictures:
      - file: 1.2/first           # first.webp whole, first.thumb.webp small (or .png, .jpg)
        caption: {ro: …, en: …}

The file is read again when it changes. An entry that does not hold is left out and said so; a
file that cannot be read leaves what was read before.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml

from nest_releases import form

KINDS = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def kind(head: bytes) -> str:
    """A picture's type by its first bytes; "" for what is none of the three."""
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return "image/jpeg" if head.startswith(b"\xff\xd8\xff") else ""


@dataclass
class Read:
    stamp: tuple[int, int] = (0, 0)
    told: form.Told = field(default_factory=form.Told)
    files: dict[str, tuple[Path, str]] = field(default_factory=dict)  # what is served: address → (file, type)
    problem: form.Note | None = None  # the file itself: missing, or not one


class Own:
    def __init__(self, path: Path, folder: Path | None, *, language: str, wanted: bool, log: logging.Logger):
        self.path, self.folder, self.language, self.log = path, folder.resolve() if folder else None, language, log
        self.wanted = wanted  # the file is expected: say so when it is missing
        self._read = Read()
        self._lock = threading.Lock()

    def read(self) -> Read:
        try:
            st = self.path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = (-1, 0)
        if stamp != self._read.stamp:
            with self._lock:
                if stamp != self._read.stamp:
                    self._read = self._anew(stamp)
        return self._read

    def _anew(self, stamp: tuple[int, int]) -> Read:
        before = self._read
        if stamp[0] == -1:
            problem = ("The file is missing.", {}) if self.wanted else None
            if problem:
                self.log.warning("%s: there is no such file", self.path)
            return Read(stamp, before.told, before.files, problem)
        new = Read(stamp)
        try:
            raw = yaml.load(self.path.read_text(encoding="utf-8"), _Loader)  # noqa: S506 - a safe loader
            listed = raw.get("releases") if isinstance(raw, dict) else raw
            form.releases([] if raw is None or listed is None and isinstance(raw, dict) and "releases" in raw else listed,
                          language=self.language, link=_link, into=new.told, picture=lambda p: self._picture(p, new.files))
        except (OSError, ValueError, RecursionError, yaml.YAMLError) as e:  # (FormatError is a ValueError)
            self.log.error("%s cannot be read: %s", self.path, " ".join(str(e).split())[:300])
            return Read(stamp, before.told, before.files, ("The file cannot be read.", {}))
        for words, params in new.told.notes:
            self.log.warning("%s: %s", self.path.name, words.format(**params))
        return new

    def _picture(self, raw: dict[str, Any], files: dict[str, tuple[Path, str]]) -> tuple[dict[str, str] | None, form.Note | None]:
        name = raw.get("file")
        if not isinstance(name, str) or not name.strip():
            return None, ("a picture has no file.", {})
        whole = self._find(name.strip())
        if whole is None:
            return None, ("the picture {file} is not there, or is none.", {"file": form.line(name, 120)})
        small = self._find(f"{whole.with_suffix('')}.thumb{whole.suffix}") or self._find(f"{whole.with_suffix('')}.thumb")
        src = self._serve(whole, files)
        return {"src": src, "thumb": self._serve(small, files) if small else src}, None

    def _find(self, name: str) -> Path | None:
        """A picture of the folder by its name, with or without its ending."""
        if self.folder is None:
            return None
        names = [name] if name.lower().endswith(tuple(KINDS)) else [name + ending for ending in KINDS]
        for n in names:
            try:
                path = (self.folder / n).resolve()
                if path.is_relative_to(self.folder) and path.is_file() and self._head(path):
                    return path
            except (OSError, ValueError):
                continue
        return None

    @staticmethod
    def _head(path: Path) -> str:
        with path.open("rb") as f:
            return kind(f.read(16))

    def _serve(self, path: Path, files: dict[str, tuple[Path, str]]) -> str:
        """Its address, another when the picture is another (by its size, its beginning and its end,
        never by its date: the same picture in the next release's image keeps its address)."""
        assert self.folder is not None
        with path.open("rb") as f:
            size = path.stat().st_size
            some = f.read(8192)
            f.seek(max(0, size - 8192))
            mark = hashlib.sha256(b"%d:" % size + some + f.read()).hexdigest()[:12]
        name = "own/" + path.relative_to(self.folder).as_posix()
        files[name] = (path, kind(some))
        return f"{quote(name)}?v={mark}"


def _link(value: Any) -> str:
    """An address, or a page of this site."""
    if isinstance(value, str) and value.startswith("/") and not value.startswith("//"):
        return value if form.web("https://x" + value) else ""
    return form.web(value)
