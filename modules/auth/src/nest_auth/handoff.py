"""Signing in by a hand-off, and tokens for a site's services.

Another site holding this site's hand-off key (a keeper holding each of its sites' own
keys) sends a browser here with a token it signed: the account (its email and name), its
roles, and an end a minute or so away. The token is good once (its nonce is kept a day).
The account is made at the first hand-off (no password: it signs in only this way, or by
whatever else the site offers it); its roles among those the site lets hand-offs give
(``handoff_roles``) follow the token each time, the others it holds are kept.

A **service token** is derived from the same key for one purpose (``service_token(key,
"status")``): a site that serves a keeper something private (its statistics) checks the
bearer it is sent against it, so the keeper needs no other secret per site.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

MOST_SECONDS = 300  # a token ending further away than this is refused (a keeper gives a minute)


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _sign(key: str, raw: str) -> str:
    return _b64(hmac.new(key.encode(), raw.encode(), hashlib.sha256).digest())


def make(key: str, email: str, *, name: str = "", roles: tuple[str, ...] | list[str] = (), ttl: int = 60,
         now: float | None = None) -> str:
    """A hand-off token for ``email``, signed with the receiving site's ``key``."""
    body = {"e": email, "n": name, "r": sorted(set(roles)), "x": int((time.time() if now is None else now) + ttl),
            "j": secrets.token_urlsafe(12)}
    raw = _b64(json.dumps(body, separators=(",", ":")).encode())
    return f"{raw}.{_sign(key, raw)}"


def read(key: str, token: str, *, now: float | None = None) -> dict[str, Any] | None:
    """The token's body when ``key`` signed it and it has not ended (else None):
    ``{"e": email, "n": name, "r": [roles], "x": end, "j": nonce}``."""
    if not key or not token or token.count(".") != 1:
        return None
    raw, sig = token.split(".")
    if not hmac.compare_digest(_sign(key, raw), sig):
        return None
    try:
        body = json.loads(_unb64(raw))
    except (ValueError, json.JSONDecodeError):
        return None
    t = time.time() if now is None else now
    end = int(body.get("x") or 0)
    if not body.get("e") or not body.get("j") or end < t or end > t + MOST_SECONDS:
        return None
    return body


def service_token(key: str, purpose: str) -> str:
    """The bearer a keeper sends for ``purpose`` (derived from the site's hand-off key)."""
    return _sign(key, f"service:{purpose}") if key else ""


def service_ok(key: str, purpose: str, authorization: str | None) -> bool:
    """Whether an ``Authorization: Bearer …`` header carries the token for ``purpose``."""
    want = service_token(key, purpose)
    got = (authorization or "").removeprefix("Bearer ").strip()
    return bool(want) and bool(got) and hmac.compare_digest(want, got)
