"""The forum's community side: members' profiles (a line under their posts, a picture), thanks,
pictures put with posts, polls.

Pictures are stored through the application's storage (nest.storage) and served by the media
module; each is re-encoded (no metadata kept, no larger than it needs to be). Without storage or
Pillow, no pictures are taken.
"""

from __future__ import annotations

import hashlib
import io
from typing import Any

from sqlalchemy import delete, func, select

from nest_forum.models import Poll, PollOption, PollVote, Post, PostImage, Profile, Thanks, Topic
from nest_forum.service import ForumError

SIGNATURE_MAX = 200
AVATAR_PX = 256
IMAGE_PX = 1600
IMAGES_MOST = 4
UPLOAD_MOST = 8 * 1024 * 1024  # bytes a picture sent may have
OPTIONS_MOST = 8


# --- profiles ----------------------------------------------------------------------------------


def profile(db: Any, user_id: int) -> Profile:
    with db.session() as s:
        p = s.get(Profile, user_id)
        if p is None:
            return Profile(user_id=user_id, signature="", avatar="")
        s.expunge(p)
        return p


def profiles(db: Any, ids: list[int]) -> dict[int, Profile]:
    if not ids:
        return {}
    with db.session() as s:
        rows = list(s.scalars(select(Profile).where(Profile.user_id.in_(set(ids)))))
        for r in rows:
            s.expunge(r)
        return {r.user_id: r for r in rows}


def save_profile(db: Any, user_id: int, *, signature: str | None = None, avatar: str | None = None) -> None:
    with db.session() as s, s.begin():
        p = s.get(Profile, user_id)
        if p is None:
            p = Profile(user_id=user_id, signature="", avatar="")
            s.add(p)
        if signature is not None:
            p.signature = " ".join(signature.split())[:SIGNATURE_MAX]
        if avatar is not None:
            p.avatar = avatar


def stats(db: Any, user_id: int) -> dict[str, Any]:
    """What a profile tells: posts and topics written (visible), thanks received, the last post."""
    with db.session() as s:
        posts = s.scalar(select(func.count()).select_from(Post).where(Post.author_id == user_id, Post.hidden.is_(False))) or 0
        topics = s.scalar(select(func.count()).select_from(Topic).where(Topic.author_id == user_id, Topic.hidden.is_(False))) or 0
        thanked = s.scalar(select(func.count()).select_from(Thanks).join(Post, Post.id == Thanks.post_id)
                           .where(Post.author_id == user_id)) or 0
        first = s.scalar(select(func.min(Post.created_at)).where(Post.author_id == user_id))
        last = s.scalar(select(func.max(Post.created_at)).where(Post.author_id == user_id, Post.hidden.is_(False)))
        return {"posts": posts, "topics": topics, "thanked": thanked, "first": first, "last": last}


# --- thanks ------------------------------------------------------------------------------------


def thank(db: Any, post_id: int, user_id: int) -> bool:
    """A member thanks a post, or takes it back (True: thanked now)."""
    with db.session() as s, s.begin():
        p = s.get(Post, post_id)
        if p is None or p.author_id == user_id:
            raise ForumError("Not one's own post.")
        row = s.get(Thanks, (post_id, user_id))
        if row is None:
            s.add(Thanks(post_id=post_id, user_id=user_id))
            return True
        s.delete(row)
        return False


def thanks_of(db: Any, post_ids: list[int], user_id: int | None) -> tuple[dict[int, int], set[int]]:
    """For these posts: how many thanked each, and which this member thanked."""
    if not post_ids:
        return {}, set()
    with db.session() as s:
        counts = dict(s.execute(select(Thanks.post_id, func.count()).where(Thanks.post_id.in_(post_ids))
                                .group_by(Thanks.post_id)).all())
        mine = set(s.scalars(select(Thanks.post_id).where(Thanks.post_id.in_(post_ids), Thanks.user_id == user_id))) if user_id else set()
        return counts, mine


# --- pictures ----------------------------------------------------------------------------------


def encode(data: bytes, most_px: int, *, square: bool = False) -> tuple[bytes, int, int]:
    """A picture sent, made anew as WebP (no metadata; at most ``most_px`` on its longer side;
    ``square``: cut to its middle square). ForumError: not a picture."""
    if len(data) > UPLOAD_MOST:
        raise ForumError("A picture has at most {n} MB.", n=UPLOAD_MOST // (1024 * 1024))
    try:
        from PIL import Image, ImageOps  # noqa: PLC0415
    except ImportError:
        raise ForumError("Pictures are not taken here.") from None
    try:
        Image.MAX_IMAGE_PIXELS = 40_000_000
        img = Image.open(io.BytesIO(data))
        if img.format not in ("JPEG", "PNG", "WEBP", "GIF"):
            raise ForumError("A picture: JPEG, PNG, WebP or GIF.")
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
        if square:
            side = min(img.size)
            left, top = (img.width - side) // 2, (img.height - side) // 2
            img = img.crop((left, top, left + side, top + side))
        img.thumbnail((most_px, most_px))
        out = io.BytesIO()
        img.save(out, "WEBP", quality=82, method=4)
        return out.getvalue(), img.width, img.height
    except ForumError:
        raise
    except Exception:  # noqa: BLE001 - whatever Pillow says of a file that is not a picture
        raise ForumError("That is not a picture.") from None


def store(storage: Any, folder: str, data: bytes) -> str:
    key = f"forum/{folder}/{hashlib.sha256(data).hexdigest()[:24]}.webp"
    storage.put(key, data, "image/webp")
    return key


def add_images(db: Any, storage: Any, post_id: int, files: list[bytes]) -> list[str]:
    """Pictures put with a post (at most IMAGES_MOST in all)."""
    if storage is None:
        raise ForumError("Pictures are not taken here.")
    with db.session() as s:
        have = s.scalar(select(func.count()).select_from(PostImage).where(PostImage.post_id == post_id)) or 0
    if have + len(files) > IMAGES_MOST:
        raise ForumError("A post has at most {n} pictures.", n=IMAGES_MOST)
    made = [encode(f, IMAGE_PX) for f in files]  # all checked before any is kept
    keys = []
    with db.session() as s, s.begin():
        for data, w, h in made:
            key = store(storage, "posts", data)
            s.add(PostImage(post_id=post_id, key=key, width=w, height=h))
            keys.append(key)
    return keys


def images_of(db: Any, post_ids: list[int]) -> dict[int, list[PostImage]]:
    if not post_ids:
        return {}
    with db.session() as s:
        out: dict[int, list[PostImage]] = {}
        for im in s.scalars(select(PostImage).where(PostImage.post_id.in_(post_ids)).order_by(PostImage.id)):
            s.expunge(im)
            out.setdefault(im.post_id, []).append(im)
        return out


def set_avatar(db: Any, storage: Any, user_id: int, data: bytes) -> str:
    if storage is None:
        raise ForumError("Pictures are not taken here.")
    body, _w, _h = encode(data, AVATAR_PX, square=True)
    key = store(storage, "avatars", body)
    save_profile(db, user_id, avatar=key)
    return key


# --- polls -------------------------------------------------------------------------------------


def open_poll(db: Any, topic_id: int, question: str, options: list[str]) -> None:
    question = " ".join((question or "").split())[:300]
    options = [" ".join(o.split())[:200] for o in options if o.strip()]
    if not question:
        return
    if not 2 <= len(options) <= OPTIONS_MOST:
        raise ForumError("A poll has from 2 to {n} choices.", n=OPTIONS_MOST)
    with db.session() as s, s.begin():
        s.add(Poll(topic_id=topic_id, question=question, closed=False))
        s.flush()
        for i, o in enumerate(options):
            s.add(PollOption(topic_id=topic_id, text=o, position=i))


def poll(db: Any, topic_id: int, user_id: int | None) -> dict[str, Any] | None:
    """A topic's poll: its question, choices with their votes, this member's choice."""
    with db.session() as s:
        p = s.get(Poll, topic_id)
        if p is None:
            return None
        opts = list(s.scalars(select(PollOption).where(PollOption.topic_id == topic_id).order_by(PollOption.position)))
        votes = dict(s.execute(select(PollVote.option_id, func.count()).where(PollVote.topic_id == topic_id)
                               .group_by(PollVote.option_id)).all())
        mine = s.scalar(select(PollVote.option_id).where(PollVote.topic_id == topic_id, PollVote.user_id == user_id)) if user_id else None
        total = sum(votes.values())
        return {"question": p.question, "closed": p.closed, "total": total, "mine": mine,
                "options": [{"id": o.id, "text": o.text, "votes": int(votes.get(o.id, 0)),
                             "share": round(100 * votes.get(o.id, 0) / total) if total else 0} for o in opts]}


def vote(db: Any, topic_id: int, user_id: int, option_id: int) -> None:
    with db.session() as s, s.begin():
        p = s.get(Poll, topic_id)
        o = s.get(PollOption, option_id)
        if p is None or o is None or o.topic_id != topic_id:
            raise ForumError("No such choice.")
        if p.closed:
            raise ForumError("This poll is closed.")
        row = s.get(PollVote, (topic_id, user_id))
        if row is None:
            s.add(PollVote(topic_id=topic_id, user_id=user_id, option_id=option_id))
        else:
            row.option_id = option_id


def close_poll(db: Any, topic_id: int, closed: bool = True) -> None:
    with db.session() as s, s.begin():
        p = s.get(Poll, topic_id)
        if p is not None:
            p.closed = closed


def forget_member(db: Any, user_id: int) -> None:
    with db.session() as s, s.begin():
        s.execute(delete(Profile).where(Profile.user_id == user_id))
