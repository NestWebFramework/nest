"""Photos a visitor sends with a message: made safe, kept privately, published by an admin.

A photo is refused unless it is a JPEG, PNG or WebP that can be read whole (not a file
that only starts like one, not a decompression bomb, not an animation): nest_media's
clean_image reads it and writes it again, upright, without its metadata (the place it was
taken, the camera, the time). One larger than MAX_EDGE pixels is made that large (the
pages never show more; the media module makes the smaller sizes, as WebP). It is kept in
storage under private/, which the media module never serves: only the site's admins see
it, through the contact admin (its own route, no cache, no sniffing). Published, it goes
into a gallery (gallery.publish: cleaned again there) and its private file is deleted;
rejected, or its message deleted, its file goes too.
"""

from __future__ import annotations

import contextlib
import io
import secrets
from typing import Any

from sqlalchemy import delete, func, select

from nest_contact.models import Message, Photo
from nest_contact.service import ContactError

TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
PREFIX = "private/contact"
MAX_EDGE = 2560  # the longest side kept: the lightbox shows 1920
MIN_EDGE = 200  # smaller than this on its shorter side: an icon, not a photo


def prepare(data: bytes, max_bytes: int) -> tuple[bytes, str, int, int]:
    """A sent photo made safe to keep: (its bytes, its type, width, height); ContactError
    when it is refused."""
    from nest_media import ImageError, clean_image  # noqa: PLC0415
    from nest_media.clean import sniff  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    if len(data) > max_bytes:
        raise ContactError("A photo may have at most {n} MB.", n=max(1, max_bytes // 2**20))
    if sniff(data[:16]) not in TYPES:
        raise ContactError("Only JPEG, PNG or WebP photos.")
    try:
        cleaned, kind = clean_image(data)
    except ImageError as e:
        raise ContactError(e.message, **e.params) from e
    if kind not in TYPES:
        raise ContactError("Only JPEG, PNG or WebP photos.")
    with Image.open(io.BytesIO(cleaned)) as img:
        if getattr(img, "is_animated", False):
            raise ContactError("A photo, please, not an animation.")
        w, h = img.size
        if min(w, h) < MIN_EDGE:
            raise ContactError("The photo is too small.")
        if max(w, h) > MAX_EDGE:
            fmt, icc = img.format, img.info.get("icc_profile")
            img.load()
            pic = img.copy()
            pic.thumbnail((MAX_EDGE, MAX_EDGE))
            out = io.BytesIO()
            kept: dict[str, Any] = {"icc_profile": icc} if icc else {}
            if fmt == "JPEG":
                pic.save(out, "JPEG", quality=88, optimize=True, **kept)
            elif fmt == "PNG":
                pic.save(out, "PNG", optimize=True, **kept)
            else:
                pic.save(out, "WEBP", quality=88, **kept)
            cleaned, (w, h) = out.getvalue(), pic.size
    return cleaned, kind, w, h


def pending_count(db: Any) -> int:
    with db.session() as s:
        return s.scalar(select(func.count(Photo.id)).where(Photo.status == "pending")) or 0


def store(db: Any, storage: Any, message_id: int, prepared: list[tuple[bytes, str, int, int]]) -> int:
    """The prepared photos kept privately with their message (once: a message sent twice
    keeps the first's); how many."""
    with db.session() as s:
        if s.scalar(select(Photo.id).where(Photo.message_id == message_id).limit(1)) is not None:
            return 0
    rows = []
    for data, kind, w, h in prepared:
        key = f"{PREFIX}/{message_id}/{secrets.token_hex(12)}.{TYPES[kind]}"
        storage.put(key, data, kind)
        rows.append(Photo(message_id=message_id, key=key, kind=kind, size=len(data), width=w, height=h))
    with db.session() as s, s.begin():
        s.add_all(rows)
    return len(rows)


def of_message(db: Any, message_id: int) -> list[Photo]:
    with db.session() as s:
        return list(s.scalars(select(Photo).where(Photo.message_id == message_id).order_by(Photo.id)))


def one(db: Any, message_id: int, photo_id: int) -> Photo | None:
    with db.session() as s:
        return s.scalar(select(Photo).where(Photo.id == photo_id, Photo.message_id == message_id))


def _drop_file(storage: Any, key: str) -> None:
    if key and storage is not None:
        with contextlib.suppress(OSError, ValueError):
            storage.delete(key)


def publish(
    db: Any,
    storage: Any,
    lookup: Any,
    message_id: int,
    photo_id: int,
    *,
    caption: str,
    alt: str,
    credit: str,
    gallery: int | None,
    page: str,
    title: str,
    album: str,
    album_title: str,
    user_id: int | None,
) -> dict[str, Any]:
    """A pending photo, whose writer agreed, put into a gallery (``gallery``, else the gallery
    of ``page``, made with ``title`` in ``album`` the first time); its private file then
    deleted. The gallery's answer ({"key", "url"...}); ContactError when it cannot be."""
    with db.session() as s:
        p = s.scalar(select(Photo).where(Photo.id == photo_id, Photo.message_id == message_id))
        m = s.get(Message, message_id)
    if p is None or m is None or p.status != "pending" or not p.key:
        raise ContactError("That photo is no longer waiting.")
    if not m.consent:
        raise ContactError("Its sender did not agree that it may be published.")
    if not gallery and not page:
        raise ContactError("Choose a gallery, or the page it is about.")
    with storage.open(p.key) as f:
        data = f.read()
    answer = lookup(
        "gallery.publish",
        {
            "data": data,
            "filename": f"{(title or 'fotografie')}.{TYPES.get(p.kind, 'jpg')}",
            "caption": caption,
            "alt": alt,
            "credit": credit,
            "gallery": gallery,
            "page": page,
            "title": title,
            "album": album,
            "album_title": album_title,
            "uploaded_by": user_id,
        },
    )
    if not answer:
        raise ContactError("The site has no gallery to publish it in.")
    if answer.get("error"):
        raise ContactError(answer["error"], **(answer.get("params") or {}))
    with db.session() as s, s.begin():
        row = s.get(Photo, photo_id)
        row.status, row.published_key, row.published_url = "published", answer["key"], answer.get("url", "")
        old, row.key = row.key, ""
    _drop_file(storage, old)
    return answer


def reject(db: Any, storage: Any, message_id: int, photo_id: int) -> None:
    """A pending photo not published: its file deleted."""
    with db.session() as s, s.begin():
        row = s.scalar(select(Photo).where(Photo.id == photo_id, Photo.message_id == message_id))
        if row is None or row.status != "pending":
            return
        old, row.key, row.status = row.key, "", "rejected"
    _drop_file(storage, old)


def forget(db: Any, storage: Any, message_ids: list[int]) -> None:
    """The photos of these messages (being deleted) gone, their files with them; a
    published one stays in its gallery."""
    if not message_ids:
        return
    with db.session() as s, s.begin():
        keys = list(s.scalars(select(Photo.key).where(Photo.message_id.in_(message_ids), Photo.key != "")))
        s.execute(delete(Photo).where(Photo.message_id.in_(message_ids)))
    for key in keys:
        _drop_file(storage, key)
