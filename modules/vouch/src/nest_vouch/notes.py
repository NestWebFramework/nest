"""The signed note one site sends another about its member, and the number it calls them by.

A note is ``<body>.<signature>``: the body says who vouches (``iss``), to whom (``aud``), for whom
(``sub``), for which browser (``state``), until when (``x``) and carries a nonce (``j``); the
signature is HMAC-SHA256 with the key the two sites share. Nothing else of the member is in it, but where both sites were
set so (nest_vouch.roles) the word for what a helper is trusted with there (``r``) and when it was so (``rt``, in
thousandths of a second): a member with no role has neither.

Besides, one site's server may ask the other's for something (``call``): a header that says who asks,
whom, for which address and when, signed with the same key. It is no note; one about a member says their number in a header of its own
(``MEMBER``, never in an address, which logs keep), signed with the rest.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any

VERSION = 1
LASTS = 60  # seconds a note is good for
CLOCKS = 30  # by how much the two sites' clocks may differ
LONGEST = 2048  # characters: anything longer is no note
_WORD = re.compile(r"[A-Za-z0-9_-]{16,128}")
_ROLE = re.compile(r"[a-z][a-z0-9-]{0,39}")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _mac(key: str, text: str) -> str:
    return _b64(hmac.new(key.encode(), text.encode(), hashlib.sha256).digest())


def _sign(key: str, raw: str) -> str:
    return _mac(key, f"nest-vouch-note:{raw}")  # (what this key signs elsewhere is no note)


def is_word(value: Any) -> bool:
    """Whether it is a random word as made here (a state, a nonce, a member's number)."""
    return isinstance(value, str) and bool(_WORD.fullmatch(value))


def is_role(value: Any) -> bool:
    """Whether it is a word for a role ("none" is the word for having none)."""
    return isinstance(value, str) and value != "none" and bool(_ROLE.fullmatch(value))


def role(body: dict[str, Any]) -> str:
    """The role a note tells, "" for none (or for what is no word)."""
    said = body.get("r")
    return said if is_role(said) else ""


def role_at(body: dict[str, Any], now: float | None = None) -> float:
    """When what a note tells of a role was so: as the other site signed it, not when the note was brought here (one
    kept back a while is older than what was answered since). Never later than now, whatever that site's clock says."""
    said, t = body.get("rt"), time.time() if now is None else now
    return min(t, said / 1000 if isinstance(said, int) and not isinstance(said, bool) else float(body["x"] - LASTS))


def same(a: str, b: str) -> bool:
    """Compared in constant time, whatever characters they hold."""
    return hmac.compare_digest(a.encode(), b.encode())


def subject(secret: str, audience: str, user_id: int) -> str:
    """What ``audience`` knows an account by: always the same there, another at any other site."""
    return _mac(secret, f"nest-vouch-subject:{audience}:{int(user_id)}")


def make(key: str, *, iss: str, aud: str, sub: str, state: str, role: str = "", now: float | None = None) -> str:
    body = {"v": VERSION, "iss": iss, "aud": aud, "sub": sub, "state": state,
            "x": int((time.time() if now is None else now) + LASTS), "j": secrets.token_urlsafe(16)}
    if role:
        body["r"], body["rt"] = role, int((time.time() if now is None else now) * 1000)
    raw = _b64(json.dumps(body, separators=(",", ":")).encode())
    return f"{raw}.{_sign(key, raw)}"


def read(key: str, note: str, *, iss: str, aud: str, now: float | None = None) -> dict[str, Any] | None:
    """The note's body when ``key`` signed it, from ``iss`` to ``aud``, and it has not ended; else None."""
    if not key or len(note) > LONGEST or not note.isascii() or note.count(".") != 1:
        return None
    raw, signature = note.split(".")
    if not same(_sign(key, raw), signature):
        return None
    try:
        body = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except ValueError:
        return None
    t = time.time() if now is None else now
    if not isinstance(body, dict) or body.get("v") != VERSION or body.get("iss") != iss or body.get("aud") != aud:
        return None
    end = body.get("x")
    if not isinstance(end, int) or not t <= end <= t + LASTS + CLOCKS:
        return None
    return body if all(is_word(body.get(k)) for k in ("sub", "state", "j")) else None


# --- one server asking the other -------------------------------------------------------------------

HEADER = "Nest-Vouch-Call"
MEMBER = "Nest-Vouch-Member"  # whom it is about, by the number the site that asks knows them by


def _call(key: str, *said: str) -> str:
    return _mac(key, "nest-vouch-call:" + json.dumps(said))


def call(key: str, *, by: str, to: str, path: str, about: str = "", now: float | None = None) -> str:
    """The header's value for a GET of ``path`` (with its query) at the site ``to``, asked by ``by`` (``about``:
    the member it is about, as ``MEMBER`` says)."""
    at, nonce = str(int(time.time() if now is None else now)), secrets.token_urlsafe(16)
    return f"{by}.{at}.{nonce}.{_call(key, by, to, path, at, nonce, *_about(about))}"


def _about(member: str) -> tuple[str, ...]:
    return (f"about {member}",) if member else ()  # (one about nobody is not taken for one about somebody)


def called_by(value: str) -> str:
    """Who such a header says it is from: to look its key up with, not yet to be believed."""
    return value.partition(".")[0] if len(value) <= 256 and value.isascii() else ""


def called(key: str, value: str, *, to: str, path: str, about: str = "", now: float | None = None) -> bool:
    """Whether ``key`` signed this header, for this address here, a moment ago. (Heard on the way and said
    again within the minute it gets the same answer: such an address only tells, and changes nothing.)"""
    said = value.split(".")
    if not key or len(value) > 256 or not value.isascii() or len(said) != 4:
        return False
    by, at, nonce, signature = said
    if not same(_call(key, by, to, path, at, nonce, *_about(about)), signature) or not at.isdecimal() or len(at) > 12:
        return False
    return abs((time.time() if now is None else now) - int(at)) <= LASTS + CLOCKS
