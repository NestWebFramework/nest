"""A screenshot a member adds to a report: made safe, kept privately, shown to the admins.

Refused unless it is a JPEG, PNG or WebP that can be read whole (nest_media's clean_image
reads it and writes it again, without its metadata); one larger than MAX_EDGE pixels is made
that large. Kept in storage under private/ (which the media module never serves), shown only
through the issues admin and the keeper's API; it goes with its report.
"""

from __future__ import annotations

import contextlib
import io
import secrets
from typing import Any

from nest_issues.service import IssueError

TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
PREFIX = "private/issues"
MAX_EDGE = 2560


def available(storage: Any) -> bool:
    if storage is None:
        return False
    try:
        import nest_media  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


def prepare(data: bytes, max_bytes: int) -> tuple[bytes, str]:
    """A screenshot made safe to keep: (its bytes, its type); IssueError when refused."""
    from nest_media import ImageError, clean_image  # noqa: PLC0415
    from nest_media.clean import sniff  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    if len(data) > max_bytes:
        raise IssueError("A screenshot may have at most {n} MB.", n=max(1, max_bytes // 2**20))
    if sniff(data[:16]) not in TYPES:
        raise IssueError("Only JPEG, PNG or WebP pictures.")
    try:
        cleaned, kind = clean_image(data)
    except ImageError as e:
        raise IssueError(e.message, **e.params) from e
    if kind not in TYPES:
        raise IssueError("Only JPEG, PNG or WebP pictures.")
    with Image.open(io.BytesIO(cleaned)) as img:
        if max(img.size) > MAX_EDGE:
            img.load()
            pic = img.copy()
            pic.thumbnail((MAX_EDGE, MAX_EDGE))
            out = io.BytesIO()
            pic.save(out, "WEBP", quality=85)
            cleaned, kind = out.getvalue(), "image/webp"
    return cleaned, kind


def store(storage: Any, issue_id: int, data: bytes, kind: str) -> str:
    key = f"{PREFIX}/{issue_id}-{secrets.token_hex(8)}.{TYPES[kind]}"
    storage.put(key, data, kind)
    return key


def read(storage: Any, key: str) -> bytes | None:
    if storage is None or not key:
        return None
    try:
        with storage.open(key) as f:
            return f.read()
    except (OSError, ValueError):
        return None


def forget(storage: Any, key: str) -> None:
    if storage is not None and key:
        with contextlib.suppress(OSError, ValueError):
            storage.delete(key)
