"""What another site's gallery module says of its galleries (its ``/places.json``).

Every gallery that has a place is asked for in one list, so a site with a thousand places
asks once. The answer is kept ten minutes; after that a page still shows the old one while
a new one is asked for behind it, and keeps showing it when the other site does not answer.
Only the first page after a start waits, a few seconds at most.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("nest.remote_gallery")

TIMEOUT = 4.0
KEEP = 600.0
KEEP_FAILED = 60.0  # it did not answer: not asked again by every page meanwhile
MOST = 24  # photos of a gallery asked for
KEPT = 500  # answers kept
SLUG = re.compile(r"^[\w-]{1,200}$")
REF = re.compile(r"^[a-z]{2,20}:[\w.-]{1,60}$")


@dataclass
class _Answer:
    galleries: list[dict[str, Any]] = field(default_factory=list)
    until: float = 0.0
    asking: threading.Lock = field(default_factory=threading.Lock)


_kept: dict[str, _Answer] = {}
_lock = threading.Lock()


@dataclass(frozen=True)
class Source:
    name: str
    url: str  # the galleries' address, no slash at its end

    @property
    def origin(self) -> str:
        parts = urllib.parse.urlsplit(self.url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def site(self) -> str:
        return (urllib.parse.urlsplit(self.url).hostname or "").removeprefix("www.")


def parse(text: Any) -> list[Source]:
    """The setting: one address, or ``name = address`` for each; https only."""
    out: list[Source] = []
    for part in re.split(r"[;\n]", str(text or "")):
        name, eq, url = part.partition("=")
        if not eq:
            name, url = "", part
        url = url.strip().rstrip("/")
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.query or parts.username:
            if url:
                log.warning("remote-gallery: not an https address: %s", url[:200])
            continue
        out.append(Source(name.strip() or parts.hostname.removeprefix("www."), url))
    return out


def _get(url: str) -> Any:
    request = urllib.request.Request(
        url, headers={"User-Agent": "nest-remote-gallery", "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as r:  # noqa: S310 - https, set by the site
        return json.loads(r.read(4_000_000))


def _gallery(source: Source, g: Any) -> dict[str, Any] | None:
    """A gallery as told, its addresses all on the source's site (a page's policy lets
    pictures come from there alone); None when it is not one."""
    here = source.origin + "/"
    if not isinstance(g, dict) or not str(g.get("url") or "").startswith(here):
        return None
    photos = [
        {k: str(p.get(k) or "") for k in ("small", "large", "alt", "caption", "credit")}
        for p in g.get("photos") or []
        if isinstance(p, dict)
        and all(str(p.get(k) or "").startswith(here) for k in ("small", "large"))
    ]
    if not photos:
        return None
    count = g.get("count")
    return {
        "slug": str(g.get("slug") or ""),
        "title": str(g.get("title") or "")[:300],
        "url": str(g["url"]),
        "count": count if isinstance(count, int) else len(photos),
        "places": [str(p.get("ref") or "") for p in g.get("places") or [] if isinstance(p, dict)],
        "photos": photos,
    }


def _ask(source: Source, url: str, kept: _Answer) -> None:
    """Ask, and keep the answer; when there is none, what was known stays."""
    try:
        told = _get(url)
        found = [_gallery(source, g) for g in told.get("galleries") or []]
        kept.galleries = [g for g in found if g]
        kept.until = time.monotonic() + KEEP
    except (OSError, ValueError, AttributeError, TypeError) as e:
        log.info("remote-gallery: %s did not answer: %s", source.site, e)
        kept.until = time.monotonic() + KEEP_FAILED
    finally:
        kept.asking.release()


def _galleries(source: Source, **asked: Any) -> list[dict[str, Any]]:
    url = f"{source.url}/places.json?{urllib.parse.urlencode({**asked, 'photos': MOST})}"
    with _lock:
        if url not in _kept and len(_kept) >= KEPT:
            _kept.pop(next(iter(_kept)))
        kept = _kept.setdefault(url, _Answer())
    first = kept.until == 0.0
    if time.monotonic() >= kept.until and kept.asking.acquire(blocking=False):
        if first:  # nothing to show meanwhile
            _ask(source, url, kept)
        else:
            threading.Thread(target=_ask, args=(source, url, kept), daemon=True).start()
    elif first and kept.asking.acquire(timeout=TIMEOUT):  # another page is asking: its answer
        kept.asking.release()
    return kept.galleries


def of_places(source: Source, refs: list[str], lang: str = "") -> list[dict[str, Any]]:
    """The galleries showing any of these places."""
    wanted = {r for r in refs if REF.match(r)}
    if not wanted:
        return []
    return [g for g in _galleries(source, all=1, lang=lang) if wanted & set(g["places"])]


def one(source: Source, slug: str, lang: str = "") -> list[dict[str, Any]]:
    """The gallery at ``slug``, whether it has a place or not."""
    return _galleries(source, gallery=slug, lang=lang) if SLUG.match(slug) else []
