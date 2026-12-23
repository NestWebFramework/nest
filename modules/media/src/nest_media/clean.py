"""An uploaded picture made safe to keep: read whole, checked, its metadata dropped.

``clean(data)`` reads the picture with Pillow (all of it, not only its first bytes), so a
file that only starts like a picture, a "polyglot" with something else after its header,
or a broken one, is refused; so is one larger than MAX_PIXELS (a decompression bomb,
small on disk, enormous once decoded). It is then written again: turned upright as its
camera said (EXIF orientation), and without its metadata, the EXIF and XMP a phone puts
in (the place it was taken, to the metre; the camera; the time). Its colour profile is
kept, so its colours stay right. JPEG is written at quality 90, PNG and lossless WebP
losslessly; an animated GIF or WebP keeps its frames (all of them together at most
MAX_ANIMATED_PIXELS: a file of a few KB may hold hundreds of large ones).

``clean_sent(data)`` is the same for what a visitor or a member sends: never an animation
(refused before a frame is decoded), fewer pixels, made at most ``max_edge`` pixels on its
longer side. A phone's photo of 48-50 megapixels is taken all the same: a JPEG is decoded
at a half, a quarter or an eighth of its size, which needs little memory as long as it is
decoded row by row (``row_by_row``; any other keeps to the pixels of every picture).

Pictures are decoded a few at a time in a process (``turn``): SLOTS in all, one of those
visitors sent; past QUEUE of theirs at once (the one decoded among them), or one waiting
longer than WAIT seconds, they are asked to send it again.
"""

from __future__ import annotations

import contextlib
import io
import threading
from collections.abc import Iterator
from typing import Any

MAX_PIXELS = 50_000_000  # as for the sized copies: past this, a picture is refused
MAX_ANIMATED_PIXELS = 200_000_000  # an animation's frames together (4 bytes each while cleaned)
SENT_PIXELS = 25_000_000  # a visitor's or a member's picture (a 24 megapixel camera's fits)
SENT_JPEG_PIXELS = 65_000_000  # theirs, a JPEG decoded smaller (a phone's 48, 50 or 64)
SENT_EDGE = 2560  # the longest side kept of what they send
SLOTS, QUEUE, WAIT = 2, 6, 20.0
_slots = threading.BoundedSemaphore(SLOTS)
_sent_slot = threading.BoundedSemaphore(1)  # of the SLOTS: the site's own always have another
_sent_queue = threading.BoundedSemaphore(QUEUE)  # few threads wait: the rest answer the pages
TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}


class ImageError(ValueError):
    """Why a picture is refused: a message to translate, with its params."""

    def __init__(self, message: str, **params: Any):
        self.message, self.params = message, params
        super().__init__(message.format(**params) if params else message)


def sniff(head: bytes) -> str | None:
    """A picture's type from its first bytes (what it says it is, before it is read)."""
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def row_by_row(data: bytes) -> bool:
    """Whether this is a JPEG that is decoded a few rows at a time: not a progressive one, nor
    one whose colours come in scans of their own (libjpeg keeps either whole in memory, at its
    full size, whatever smaller size is asked of it), nor one of four colours. Read from its
    segments, up to the first scan; anything unexpected there: no."""
    if data[:2] != b"\xff\xd8":
        return False
    at, colours = 2, 0  # colours: of its frame, once said
    while at + 4 <= len(data) and data[at] == 0xFF:
        mark = data[at + 1]
        if mark == 0xFF:  # a fill byte
            at += 1
            continue
        length = int.from_bytes(data[at + 2 : at + 4], "big")
        said = data[at + 4 : at + 2 + length]
        if mark == 0xDA:  # the first scan: of all the frame's colours, or of some
            return bool(said) and 1 <= colours <= 3 and said[0] == colours
        if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):  # the frame
            if mark not in (0xC0, 0xC1, 0xC9) or colours or len(said) < 6:
                return False
            colours = said[5]
        elif mark == 0 or mark == 0x01 or 0xD0 <= mark <= 0xD9 or length < 2:
            return False
        at += 2 + length
    return False


@contextlib.contextmanager
def turn(sent: bool = False) -> Iterator[None]:
    """One's turn to decode a picture. The site's own editors wait for it; what visitors and
    members ``sent`` goes one at a time, and is refused (ImageError) when too many wait."""
    if not sent:
        with _slots:
            yield
        return
    busy = ImageError("Many pictures are arriving just now: please send it again in a minute.")
    if not _sent_queue.acquire(blocking=False):
        raise busy
    try:
        if not _sent_slot.acquire(timeout=WAIT):
            raise busy
        try:
            with _slots:
                yield
        finally:
            _sent_slot.release()
    finally:
        _sent_queue.release()


def clean(data: bytes, *, max_pixels: int = MAX_PIXELS) -> tuple[bytes, str]:
    """The picture written again without its metadata, and its type; ImageError if it is
    not one of JPEG, PNG, WebP or GIF that can be read whole, or is too large."""
    with _refusing(), turn():
        _probe(data, max_pixels)
        return _write(data)


def clean_sent(
    data: bytes, *, max_edge: int = SENT_EDGE, max_pixels: int = SENT_PIXELS, smaller_as: str = ""
) -> tuple[bytes, str]:
    """A visitor's or a member's picture, as ``clean`` does it but still, of fewer pixels and
    at most ``max_edge`` on its longer side; ``smaller_as``: one made smaller is written as
    this format ("WEBP": a large screenshot weighs less)."""
    with _refusing(), turn(sent=True):
        _probe(data, max_pixels, still=True)
        return _write(data, max_edge=max_edge, smaller_as=smaller_as)


@contextlib.contextmanager
def _refusing() -> Iterator[None]:
    """Whatever Pillow says of a file it cannot read, as an ImageError."""
    from PIL import Image  # noqa: PLC0415 - only an upload needs it

    try:
        yield
    except ImageError:
        raise
    except (OSError, SyntaxError, ValueError, EOFError, Image.DecompressionBombError) as e:
        raise ImageError(
            "The picture cannot be read: it is damaged, or not what it claims to be."
        ) from e


def _probe(data: bytes, max_pixels: int, *, still: bool = False) -> None:
    """What a picture says of itself, before any of its pixels is decoded: its kind, size and
    frames; then its structure, whole."""
    from PIL import Image  # noqa: PLC0415

    if sniff(data[:16]) is None:
        raise ImageError("Only JPEG, PNG, WebP and GIF pictures.")
    with Image.open(io.BytesIO(data)) as probe:
        if probe.format not in TYPES:
            raise ImageError("Only JPEG, PNG, WebP and GIF pictures.")
        size = probe.width * probe.height
        if still and probe.format == "JPEG" and row_by_row(data):
            max_pixels = max(max_pixels, SENT_JPEG_PIXELS)  # decoded smaller (_write)
        if size > max_pixels:
            raise ImageError(
                "The picture is too large ({w}×{h} pixels).", w=probe.width, h=probe.height
            )
        frames = getattr(probe, "n_frames", 1)
        if frames > 1 and still:
            raise ImageError("A still picture, please, not an animation.")
        if frames > 1 and probe.format in ("GIF", "WEBP") and frames * size > MAX_ANIMATED_PIXELS:
            raise ImageError(
                "The animation is too large ({n} frames of {w}×{h} pixels).",
                n=frames,
                w=probe.width,
                h=probe.height,
            )
        probe.verify()


def _write(data: bytes, *, max_edge: int = 0, smaller_as: str = "") -> tuple[bytes, str]:
    """The picture read whole and written again (at most ``max_edge`` on its longer side)."""
    from PIL import Image, ImageOps  # noqa: PLC0415

    with Image.open(io.BytesIO(data)) as img:
        fmt = str(img.format)
        icc = img.info.get("icc_profile")
        lossless = bool(img.info.get("lossless"))
        out = io.BytesIO()
        if getattr(img, "is_animated", False) and fmt in ("GIF", "WEBP"):
            frames = []
            for i in range(img.n_frames):
                img.seek(i)
                frames.append(img.copy())
            extra: dict[str, Any] = {"loop": img.info.get("loop", 0)}
            if "duration" in img.info:
                extra["duration"] = img.info["duration"]
            if fmt == "WEBP":
                extra.update(lossless=lossless, quality=90)
            frames[0].save(out, fmt, save_all=True, append_images=frames[1:], **extra)
            return out.getvalue(), TYPES[fmt]
        longest = max(img.size)
        smaller = bool(max_edge) and longest > max_edge
        if smaller and fmt == "JPEG":  # decoded at 1/2, 1/4 or 1/8, never under max_edge
            img.draft(None, tuple(max(1, side * max_edge // longest) for side in img.size))
        img.load()
        if smaller:
            img.thumbnail((max_edge, max_edge))
            if smaller_as:
                fmt, lossless = smaller_as, False
        pic = ImageOps.exif_transpose(img)  # upright; the orientation tag goes with the rest
        kept = {"icc_profile": icc} if icc else {}
        if fmt == "JPEG":
            if pic.mode not in ("RGB", "L", "CMYK"):
                pic = pic.convert("RGB")
            pic.save(out, "JPEG", quality=90, optimize=True, progressive=True, **kept)
        elif fmt == "PNG":
            pic.save(out, "PNG", optimize=True, **kept)
        elif fmt == "WEBP":
            pic.save(out, "WEBP", lossless=lossless, quality=90, method=4, **kept)
        else:  # a still GIF
            pic.save(out, "GIF")
    return out.getvalue(), TYPES[fmt]
