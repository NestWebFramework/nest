"""The other sites, as the settings name them (see module.yml): those this one vouches to and
those whose word it takes, each with the key the two share."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import urlsplit

KEY_MIN = 32
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
# (letters that could end an address in a header or a page are not among these)
_ADDRESS = re.compile(r"https?://[A-Za-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9._~/-]*)?")


@dataclass(frozen=True)
class Site:
    slug: str
    title: str
    address: str  # where it is answered (vouch_to) or asked (vouch_from)
    open: bool = True
    note: str = ""
    key: str = field(default="", repr=False)

    @property
    def usable(self) -> bool:
        return self.open and bool(self.key)

    @property
    def begins(self) -> str:
        """Where a member's way in from this site begins at the one that asks (vouch_to: its answer's address ends in
        /back); "" when that is not known."""
        return f"{self.address.removesuffix('/back')}/start" if self.address.endswith("/back") else ""

    @property
    def origin(self) -> str:
        parts = urlsplit(self.address)
        return f"{parts.scheme}://{parts.netloc}"


def entries(text: str) -> list[str]:
    return [e.strip() for e in re.split(r"[;\n]", text or "") if e.strip()]


@lru_cache(maxsize=64)
def keys_of(text: str) -> tuple[dict[str, str], tuple[str, ...]]:
    """"club=…, north=…" → {slug: key}, and what is wrong with it (never a key in the words)."""
    keys, wrong = {}, []
    for part in (text or "").replace(",", " ").replace(";", " ").split():
        slug, eq, key = part.partition("=")
        if not eq or not SLUG.fullmatch(slug):
            wrong.append("keys: each is written name=key")
        elif len(key) < KEY_MIN:
            wrong.append(f"keys: the key for '{slug}' has fewer than {KEY_MIN} characters")
        else:
            keys[slug] = key
    return keys, tuple(wrong)


@lru_cache(maxsize=64)
def parse(text: str, keys: str = "", *, asked: bool = False, https: bool = True) -> tuple[dict[str, Site], tuple[str, ...]]:
    """The sites of ``vouch_to`` (or, ``asked``, of ``vouch_from``) by their short name, and what is
    wrong with what is written. ``https``: a plain http address is refused (in production)."""
    of, (known, _) = {}, keys_of(keys or "")
    wrong = []
    for entry in entries(text):
        slug, title, address, state, note = [p.strip() for p in (entry.split("|", 4) + [""] * 5)[:5]]
        if not SLUG.fullmatch(slug):
            wrong.append(f"'{slug[:40]}' is not a short name (lower-case letters, digits, -)")
        elif slug in of:
            wrong.append(f"'{slug}' is written twice")
        elif not title:
            wrong.append(f"'{slug}' has no title")
        elif not _ADDRESS.fullmatch(address) or (https and not address.startswith("https://")):
            wrong.append(f"'{slug}' has no {'https' if https else 'web'} address without ? or #")
        elif asked and state.lower() not in ("", "on", "off"):
            wrong.append(f"'{slug}' is on or off")
        elif not asked and state:
            wrong.append(f"'{slug}' has more than a name, a title and an address")
        else:
            of[slug] = Site(slug, title, address, open=state.lower() != "off", note=note, key=known.get(slug, ""))
    return of, tuple(wrong)
