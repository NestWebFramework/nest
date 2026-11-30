"""The keeper's token for a site's issues: made at random, the site keeps only its SHA-256.

A token reads ``ni_`` and 43 random characters; the site's environment holds
``sha256:<hex>`` of it (``nest issues token APP``, or the keeper when it makes a world),
the keeper the token itself.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

PREFIX = "ni_"


def make() -> tuple[str, str]:
    """A new token and what the site keeps of it: (token, "sha256:…")."""
    token = PREFIX + secrets.token_urlsafe(32)
    return token, kept(token)


def kept(token: str) -> str:
    return "sha256:" + hashlib.sha256(token.encode()).hexdigest()


def matches(token: str, setting: str) -> bool:
    setting = str(setting or "").strip()
    if not token.startswith(PREFIX) or len(token) > 100:
        return False
    if not setting.startswith("sha256:") or len(setting) != 71:
        return False  # never a token in clear in the settings, never an empty one
    return hmac.compare_digest(kept(token), setting.lower())
