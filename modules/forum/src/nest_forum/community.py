"""The forum's community side: members' profiles (a line under their posts, a picture), thanks,
pictures put with posts, polls.

Pictures are stored through the application's storage (nest.storage) and served by the media
module; each is re-encoded (no metadata kept, no larger than it needs to be). Without storage or
Pillow, no pictures are taken.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import logging
import threading
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from nest_forum.models import (
    UNNAMED,
    Board,
    Poll,
    PollOption,
    PollVote,
    Post,
    PostImage,
    Profile,
    Thanks,
    Topic,
    utcnow,
)
from nest_forum.service import ForumError

log = logging.getLogger("nest.forum")

SIGNATURE_MAX = 200
AVATAR_PX = 256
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


def save_profile(db: Any, user_id: int, *, signature: str | None = None, avatar: str | None = None,
                 storage: Any = None) -> None:
    """A member's line and picture; the file of the picture before it goes, where ``storage`` is given."""
    before = ""
    with db.session() as s, s.begin():
        p = s.get(Profile, user_id, with_for_update=True)
        if p is None:
            p = Profile(user_id=user_id, signature="", avatar="")
            s.add(p)
        if signature is not None:
            p.signature = " ".join(signature.split())[:SIGNATURE_MAX]
        if avatar is not None:
            before, p.avatar = p.avatar, avatar
    if before and before != avatar:
        _drop_avatar(db, storage, before)


def _drop_avatar(db: Any, storage: Any, key: str) -> None:
    """A profile's picture no longer used: its file deleted, unless another profile has the same
    (a file is named by what is in it). One that cannot be deleted now stops nobody."""
    if storage is None or not key:
        return
    with db.session() as s:
        if s.scalar(select(func.count()).select_from(Profile).where(Profile.avatar == key)):
            return
    try:
        storage.delete(key)
    except Exception:  # noqa: BLE001 - the profile is saved; the file is only left behind
        log.warning("a profile's old picture could not be deleted: %s", key, exc_info=True)


def stats(db: Any, user_id: int, without: Collection[int] = ()) -> dict[str, Any]:
    """What a profile tells: posts and topics written (visible), thanks received, the last post; nothing
    of what was written on the boards of ``without``."""
    shut = list(without) or [-1]
    seen = Post.topic_id.in_(select(Topic.id).where(Topic.board_id.not_in(shut)))
    with db.session() as s:
        posts = s.scalar(select(func.count()).select_from(Post).where(Post.author_id == user_id, Post.hidden.is_(False), seen)) or 0
        topics = s.scalar(select(func.count()).select_from(Topic).where(Topic.author_id == user_id, Topic.hidden.is_(False), Topic.board_id.not_in(shut))) or 0
        thanked = s.scalar(select(func.count()).select_from(Thanks).join(Post, Post.id == Thanks.post_id)
                           .where(Post.author_id == user_id, seen)) or 0
        first = s.scalar(select(func.min(Post.created_at)).where(Post.author_id == user_id, seen))
        last = s.scalar(select(func.max(Post.created_at)).where(Post.author_id == user_id, Post.hidden.is_(False), seen))
        return {"posts": posts, "topics": topics, "thanked": thanked, "first": first, "last": last}


# --- thanks ------------------------------------------------------------------------------------


def thank(db: Any, post_id: int, user_id: int) -> bool:
    """A member thanks a post, or takes it back (True: thanked now)."""
    with db.session() as s, s.begin():
        p = s.get(Post, post_id)
        if p is None or p.author_id == user_id:
            raise ForumError("Not one's own post.")
        t = s.get(Topic, p.topic_id)
        supports = s.get(Board, t.board_id).support and opening_id(s, t) == post_id
        if (t.locked or t.archived) and supports:
            raise ForumError("This topic is closed.")  # its supporters are counted as they were then
        row = s.get(Thanks, (post_id, user_id))
        if supports and row is not None and row.sign != UNNAMED:  # put there before the board asked for support: now it is
            row.sign = UNNAMED
            return True
        if row is None:
            s.add(Thanks(post_id=post_id, user_id=user_id, sign=UNNAMED))
            return True
        s.delete(row)
        return False


def thanks_of(db: Any, post_ids: list[int], user_id: int | None, *only: Any) -> tuple[dict[int, int], set[int]]:
    """For these posts: how many thanked each, and which this member thanked (``only``: conditions on the thanks)."""
    if not post_ids:
        return {}, set()
    with db.session() as s:
        counts = dict(s.execute(select(Thanks.post_id, func.count()).where(Thanks.post_id.in_(post_ids), *only)
                                .group_by(Thanks.post_id)).all())
        mine = set(s.scalars(select(Thanks.post_id).where(Thanks.post_id.in_(post_ids), Thanks.user_id == user_id, *only))) if user_id else set()
        return counts, mine


# --- a topic's supporters: the thanks to its opening post, on the boards that ask for them -------

IS_SUPPORT = Thanks.sign == UNNAMED  # a sign with a name, put there while the board asked for no support, is none


def opening_id(s: Any, t: Topic) -> int | None:
    """The post a topic was opened with (its author's first; none when it was erased)."""
    return s.scalar(select(func.min(Post.id)).where(Post.topic_id == t.id, Post.author_id == t.author_id))


def opening_of(db: Any, topic_id: int) -> int:
    with db.session() as s:
        t = s.get(Topic, topic_id)
        return (opening_id(s, t) or 0) if t is not None else 0


def supporters(db: Any, topic_ids: list[int], user_id: int | None = None) -> tuple[dict[int, int], set[int]]:
    """How many support each of these topics, and which of them this member does."""
    if not topic_ids:
        return {}, set()
    with db.session() as s:
        opening = dict(s.execute(
            select(func.min(Post.id), Topic.id).select_from(Post).join(Topic, (Topic.id == Post.topic_id) & (Topic.author_id == Post.author_id))
            .where(Topic.id.in_(topic_ids)).group_by(Topic.id)).all())  # fmt: skip
    counts, mine = thanks_of(db, list(opening), user_id, IS_SUPPORT)
    return {opening[p]: n for p, n in counts.items()}, {opening[p] for p in mine}


def support(db: Any, topic_id: int, user_id: int, on: bool = True) -> None:
    """A member supports a topic (once; never their own), or no longer does."""
    with db.session() as s:
        t = s.get(Topic, topic_id)
        post_id = opening_id(s, t) if t is not None and not t.hidden else None
        row = s.get(Thanks, (post_id, user_id)) if post_id is not None else None
        already = row is not None and row.sign == UNNAMED
    if post_id is None:
        raise ForumError("This topic no longer exists.")
    if already != on:
        with contextlib.suppress(IntegrityError):  # pressed twice at once: it is there
            thank(db, post_id, user_id)


# --- pictures ----------------------------------------------------------------------------------


@dataclass
class Limits:
    """What the forum takes of pictures (its settings): their kinds, weight, size, how many."""

    types: tuple[str, ...] = ("JPEG", "PNG", "WEBP")
    most_bytes: int = 2 * 1024 * 1024
    most_px: int = 1280
    per_post: int = 2
    member_bytes: int = 10 * 1024 * 1024
    total_bytes: int = 300 * 1024 * 1024

    @classmethod
    def of(cls, state: dict[str, Any]) -> Limits:
        known = {"jpeg": "JPEG", "jpg": "JPEG", "png": "PNG", "webp": "WEBP", "gif": "GIF"}
        types = tuple(dict.fromkeys(known[x.strip().lower()] for x in str(state.get("picture_types") or "").split(",")
                                    if x.strip().lower() in known)) or cls.types
        mb = 1024 * 1024
        return cls(types=types, most_bytes=max(1, int(state.get("picture_mb") or 2)) * mb,
                   most_px=min(4000, max(320, int(state.get("picture_px") or 1280))),
                   per_post=min(10, max(1, int(state.get("pictures_per_post") or 2))),
                   member_bytes=max(1, int(state.get("pictures_member_mb") or 10)) * mb,
                   total_bytes=max(1, int(state.get("pictures_total_mb") or 300)) * mb)


MOST_PIXELS = 25_000_000  # of a picture sent, as it is decoded (a 24 megapixel camera's fits)
MOST_JPEG_PIXELS = 65_000_000  # of a JPEG decoded smaller (a phone's 48, 50 or 64 megapixels)
_one = threading.Lock()  # one picture decoded at a time, where the media module does not say


@contextlib.contextmanager
def _turn() -> Iterator[None]:
    """One's turn to decode a picture: the media module's (one count for the whole process)
    when it is there. ForumError when too many wait."""
    try:
        from nest_media import ImageError, turn  # noqa: PLC0415
    except ImportError:
        with _one:
            yield
        return
    with contextlib.ExitStack() as held:
        try:
            held.enter_context(turn(sent=True))
        except ImageError as e:
            raise ForumError(e.message) from None
        yield


def _row_by_row(data: bytes) -> bool:
    """Whether a JPEG is decoded a few rows at a time, as the media module tells it (where it is
    not there: no, so it keeps to the pixels of every picture)."""
    try:
        from nest_media import row_by_row  # noqa: PLC0415
    except ImportError:
        return False
    return row_by_row(data)


def encode(data: bytes, most_px: int, *, square: bool = False, limits: Limits | None = None) -> tuple[bytes, int, int]:
    """A picture sent, made anew as WebP (no metadata; at most ``most_px`` on its longer side;
    ``square``: cut to its middle square). ForumError: not a picture, or not one taken here."""
    limits = limits or Limits()
    if len(data) > limits.most_bytes:
        raise ForumError("A picture has at most {n} MB.", n=max(1, limits.most_bytes // (1024 * 1024)))
    try:
        from PIL import Image, ImageOps  # noqa: PLC0415
    except ImportError:
        raise ForumError("Pictures are not taken here.") from None
    try:
        with _turn():
            img = Image.open(io.BytesIO(data))
            if img.format not in limits.types:
                raise ForumError("A picture of these kinds: {kinds}.", kinds=", ".join(limits.types))
            w, h = img.size  # said by its header, before any of its pixels is decoded
            large = ForumError("The picture is too large ({w}×{h} pixels).", w=w, h=h)
            if w * h > (MOST_JPEG_PIXELS if img.format == "JPEG" and _row_by_row(data) else MOST_PIXELS):
                raise large
            side = min(w, h) if square else max(w, h)
            if img.format == "JPEG" and side > most_px:  # decoded at 1/2, 1/4 or 1/8 of its size
                img.draft(None, (max(1, w * most_px // side), max(1, h * most_px // side)))
            if img.width * img.height > MOST_PIXELS:
                raise large
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
            if square:
                side = min(img.size)
                left, top = (img.width - side) // 2, (img.height - side) // 2
                img = img.crop((left, top, left + side, top + side))
            img.thumbnail((most_px, most_px))
            out = io.BytesIO()
            img.save(out, "WEBP", quality=80, method=4)
            return out.getvalue(), img.width, img.height
    except ForumError:
        raise
    except Exception:  # noqa: BLE001 - whatever Pillow says of a file that is not a picture
        raise ForumError("That is not a picture.") from None


def store(storage: Any, folder: str, data: bytes) -> str:
    key = f"forum/{folder}/{hashlib.sha256(data).hexdigest()[:24]}.webp"
    storage.put(key, data, "image/webp")
    return key


def kept_bytes(db: Any, author_id: int | None = None) -> int:
    """The pictures' bytes kept: one member's, or the whole forum's."""
    with db.session() as s:
        q = select(func.coalesce(func.sum(PostImage.size), 0))
        if author_id is not None:
            q = q.join(Post, Post.id == PostImage.post_id).where(Post.author_id == author_id)
        return int(s.scalar(q) or 0)


def add_images(db: Any, storage: Any, post_id: int, files: list[bytes], limits: Limits | None = None) -> list[str]:
    """Pictures put with a post, within the forum's limits (all checked before any is kept)."""
    limits = limits or Limits()
    if storage is None:
        raise ForumError("Pictures are not taken here.")
    with db.session() as s:
        have = s.scalar(select(func.count()).select_from(PostImage).where(PostImage.post_id == post_id)) or 0
        author = s.scalar(select(Post.author_id).where(Post.id == post_id))
    if have + len(files) > limits.per_post:
        raise ForumError("A post has at most {n} pictures.", n=limits.per_post)
    made = [encode(f, limits.most_px, limits=limits) for f in files]
    size = sum(len(d) for d, _w, _h in made)
    if kept_bytes(db) + size > limits.total_bytes:
        raise ForumError("The forum keeps no more pictures for now.")
    if author is not None and kept_bytes(db, author) + size > limits.member_bytes:
        raise ForumError("You keep as many pictures here as one may.")
    keys = []
    with db.session() as s, s.begin():
        for data, w, h in made:
            key = store(storage, "posts", data)
            s.add(PostImage(post_id=post_id, key=key, width=w, height=h, size=len(data)))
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


def set_avatar(db: Any, storage: Any, user_id: int, data: bytes, limits: Limits | None = None) -> str:
    if storage is None:
        raise ForumError("Pictures are not taken here.")
    body, _w, _h = encode(data, AVATAR_PX, square=True, limits=limits)
    key = store(storage, "avatars", body)
    save_profile(db, user_id, avatar=key, storage=storage)
    return key


def may_try_avatar(db: Any, user_id: int, per_hour: int) -> None:
    """A picture sent for one's profile, before it is read: within the hour's tries, each counted
    here, taken or refused (reading one costs; 0: no limit). ForumError when not."""
    if per_hour <= 0:
        return
    from nest_auth import make_throttle  # noqa: PLC0415 - counted in the database, for every worker

    counter = make_throttle(db, None, per_hour, 3600)
    key = f"forum-avatar|{user_id}"
    if counter.blocked(key):
        raise ForumError("You have changed your picture many times this hour; try again later.")
    counter.fail(key)


# --- polls -------------------------------------------------------------------------------------


def open_poll(db: Any, topic_id: int, question: str, options: list[str], ends_at: datetime | None = None) -> None:
    """A topic's poll; ``ends_at`` (UTC): when it ends by itself."""
    question = " ".join((question or "").split())[:300]
    options = [" ".join(o.split())[:200] for o in options if o.strip()]
    if not question:
        return
    if not 2 <= len(options) <= OPTIONS_MOST:
        raise ForumError("A poll has from 2 to {n} choices.", n=OPTIONS_MOST)
    with db.session() as s, s.begin():
        s.add(Poll(topic_id=topic_id, question=question, closed=False, ends_at=ends_at))
        s.flush()
        for i, o in enumerate(options):
            s.add(PollOption(topic_id=topic_id, text=o, position=i))


def _over(p: Poll) -> bool:
    return p.closed or (p.ends_at is not None and p.ends_at <= utcnow())


def polls_of(db: Any, topic_ids: Collection[int]) -> dict[int, bool]:
    """Of these topics, those with a poll, and whether it is still open."""
    if not topic_ids:
        return {}
    with db.session() as s:
        return {p.topic_id: not _over(p) for p in s.scalars(select(Poll).where(Poll.topic_id.in_(list(topic_ids))))}


def open_polls(db: Any, board_ids: Collection[int], n: int = 1, user_id: int | None = None) -> list[dict[str, Any]]:
    """The polls one may still vote in, of these boards (a board's own topics: ``service.subtree`` gives
    those in it), the newest first: each as ``poll`` gives it, with its ``topic`` and its ``board``. For a
    page of the application's; whether the reader may see these boards is for it to ask first."""
    if not board_ids:
        return []
    with db.session() as s:
        rows = s.execute(
            select(Topic, Board)
            .join(Poll, Poll.topic_id == Topic.id)
            .join(Board, Board.id == Topic.board_id)
            .where(
                Topic.board_id.in_(list(board_ids)),
                Topic.hidden.is_(False),
                Topic.archived.is_(False),
                Topic.locked.is_(False),
                Board.archived.is_(False),
                Poll.closed.is_(False),
                or_(Poll.ends_at.is_(None), Poll.ends_at > utcnow()),
            )
            .order_by(Topic.created_at.desc(), Topic.id.desc())
            .limit(max(1, min(n, 20)))
        ).all()
    return [{**p, "topic": t, "board": b} for t, b in rows if (p := poll(db, t.id, user_id)) is not None]


def poll(db: Any, topic_id: int, user_id: int | None) -> dict[str, Any] | None:
    """A topic's poll: its question, choices with their votes, this member's choice, whether it is over
    (``closed``: closed by hand, or past its last day, ``ends_at``)."""
    with db.session() as s:
        p = s.get(Poll, topic_id)
        if p is None:
            return None
        opts = list(s.scalars(select(PollOption).where(PollOption.topic_id == topic_id).order_by(PollOption.position)))
        votes = dict(s.execute(select(PollVote.option_id, func.count()).where(PollVote.topic_id == topic_id)
                               .group_by(PollVote.option_id)).all())
        mine = s.scalar(select(PollVote.option_id).where(PollVote.topic_id == topic_id, PollVote.user_id == user_id)) if user_id else None
        total = sum(votes.values())
        return {"topic_id": p.topic_id, "question": p.question, "closed": _over(p), "ends_at": p.ends_at,
                "last": p.ends_at - timedelta(seconds=1) if p.ends_at else None,  # its last moment: the day a page names
                "total": total, "mine": mine,
                "options": [{"id": o.id, "text": o.text, "votes": int(votes.get(o.id, 0)),
                             "share": round(100 * votes.get(o.id, 0) / total) if total else 0} for o in opts]}


def poll_words(db: Any, topic_id: int) -> str:
    """A poll as text: its question, then a choice on each line."""
    p = poll(db, topic_id, None)
    return "\n".join([p["question"], *(f"- {o['text']}" for o in p["options"])]) if p else ""


def vote(db: Any, topic_id: int, user_id: int, option_id: int) -> None:
    """A member's choice, one however quickly it is sent twice; changed while the poll is open."""
    try:
        _vote(db, topic_id, user_id, option_id)
    except IntegrityError:  # their other vote came in between: this one changes it
        _vote(db, topic_id, user_id, option_id)


def _vote(db: Any, topic_id: int, user_id: int, option_id: int) -> None:
    with db.session() as s, s.begin():
        p = s.get(Poll, topic_id)
        o = s.get(PollOption, option_id)
        if p is None or o is None or o.topic_id != topic_id:
            raise ForumError("No such choice.")
        t = s.get(Topic, topic_id)
        if _over(p) or t is None or t.locked or t.archived:
            raise ForumError("This poll is closed.")
        row = s.get(PollVote, (topic_id, user_id))
        if row is None:
            s.add(PollVote(topic_id=topic_id, user_id=user_id, option_id=option_id))
        else:
            row.option_id = option_id


def edit_poll(db: Any, topic_id: int, question: str, texts: dict[int, str], removed: set[int], added: list[str],
              ends_at: datetime | None | bool = False) -> None:
    """A poll edited by its topic's author or a moderator: its question and its choices' words changed,
    choices added; a choice removed only while no one chose it (a vote is never moved or lost). ``ends_at``:
    its end, None for none; False: as it was."""
    question = " ".join((question or "").split())[:300]
    if not question:
        raise ForumError("A poll needs its question.")
    added = [" ".join(o.split())[:200] for o in added if o and o.strip()]
    with db.session() as s, s.begin():
        p = s.get(Poll, topic_id)
        if p is None:
            raise ForumError("This topic has no poll.")
        opts = list(s.scalars(select(PollOption).where(PollOption.topic_id == topic_id).order_by(PollOption.position)))
        votes = dict(s.execute(select(PollVote.option_id, func.count()).where(PollVote.topic_id == topic_id)
                               .group_by(PollVote.option_id)).all())
        kept = []
        for o in opts:
            text = " ".join(str(texts.get(o.id, o.text) or "").split())[:200]
            if o.id in removed or not text:
                if votes.get(o.id):
                    raise ForumError("A choice someone chose stays: {text}", text=o.text)
                continue
            kept.append((o, text))
        if not 2 <= len(kept) + len(added) <= OPTIONS_MOST:
            raise ForumError("A poll has from 2 to {n} choices.", n=OPTIONS_MOST)
        p.question = question
        if ends_at is not False:
            p.ends_at = ends_at
        for o in opts:
            if all(o is not k for k, _ in kept):
                s.delete(o)
        for i, (o, text) in enumerate(kept):
            o.text, o.position = text, i
        for j, text in enumerate(added, len(kept)):
            s.add(PollOption(topic_id=topic_id, text=text, position=j))


def close_poll(db: Any, topic_id: int, closed: bool = True) -> None:
    with db.session() as s, s.begin():
        p = s.get(Poll, topic_id)
        if p is not None:
            p.closed = closed
            if not closed and p.ends_at is not None and p.ends_at <= utcnow():
                p.ends_at = None  # opened again after its last day: it has none now


def forget_member(db: Any, user_id: int, storage: Any = None) -> None:
    """A member's profile gone with their account, their picture's file too."""
    with db.session() as s, s.begin():
        avatar = s.scalar(select(Profile.avatar).where(Profile.user_id == user_id))
        s.execute(delete(Profile).where(Profile.user_id == user_id))
    _drop_avatar(db, storage, avatar or "")
