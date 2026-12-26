"""The signed note one site sends another about its member, and the number it calls them by.

A note is ``<body>.<signature>``: the body says who vouches (``iss``), to whom (``aud``), for whom
(``sub``), for which browser (``state``), until when (``x``) and carries a nonce (``j``); the
signature is HMAC-SHA256 with the key the two sites share. Nothing else of the member is in it.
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


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _mac(key: str, text: str) -> str:
    return _b64(hmac.new(key.encode(), text.encode(), hashlib.sha256).digest())


def _sign(key: str, raw: str) -> str:
    return _mac(key, f"nest-vouch-note:{raw}")  # (what this key signs elsewhere is no note)


def is_word(value: Any) -> bool:
    """Whether it is a random word as made here (a state, a nonce, a member's number)."""
    return isinstance(value, str) and bool(_WORD.fullmatch(value))


def same(a: str, b: str) -> bool:
    """Compared in constant time, whatever characters they hold."""
    return hmac.compare_digest(a.encode(), b.encode())


def subject(secret: str, audience: str, user_id: int) -> str:
    """What ``audience`` knows an account by: always the same there, another at any other site."""
    return _mac(secret, f"nest-vouch-subject:{audience}:{int(user_id)}")


def make(key: str, *, iss: str, aud: str, sub: str, state: str, now: float | None = None) -> str:
    body = {"v": VERSION, "iss": iss, "aud": aud, "sub": sub, "state": state,
            "x": int((time.time() if now is None else now) + LASTS), "j": secrets.token_urlsafe(16)}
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
