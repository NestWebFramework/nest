"""The proposals as they are kept: their lists, versions, reviews, steps; what a release or another site says of them. Who may do
it is web.py's to ask. Nothing here takes a request."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Collection
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from nest_auth import move_rows
from nest_forum import talk
from nest_forum.models import Post, Thanks
from nest_track import service as track
from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.exc import IntegrityError

from nest_proposals.models import KIND, Proposal, Review, Version, utcnow
from nest_proposals.shelves import Shelf, said

STEPS = ("proposed", "seen", "discussed", "accepted", "started", "released")
NOT_NOW = "not_now"
LABELS = {"proposed": "Proposed", "seen": "Seen", "discussed": "In discussion", "accepted": "Accepted", "started": "In the works",
          "released": "Released", NOT_NOW: "Not now"}
LOOKS = {"proposed": " is-early", "seen": " is-early", "released": " is-end", NOT_NOW: " is-out"}  # (track.css, .track-step)
COLUMNS = ("discussed", "accepted", "started", "released")  # of the board
TITLE_MOST, QUESTION_MOST = 200, 500


class ProposalError(ValueError):
    def __init__(self, message: str, **params: object):
        self.message, self.params = message, params
        super().__init__(message.format(**params) if params else message)


# --- the lists -------------------------------------------------------------------------------------


def get(db: Any, number: int) -> Proposal | None:
    with db.session() as s:
        return s.get(Proposal, number)


def many(db: Any, numbers: Collection[int]) -> dict[int, Proposal]:
    with db.session() as s:
        return {p.id: p for p in s.scalars(select(Proposal).where(Proposal.id.in_(list(numbers) or [-1])))}


def by_topic(db: Any, topic_id: int) -> Proposal | None:
    with db.session() as s:
        return s.scalar(select(Proposal).where(Proposal.topic_id == topic_id))


def _shown(shelf: Shelf | None, *, everybody: bool, joined: bool = False) -> Select[Any]:
    """Those a list may name: published, hidden by nobody, no duplicates; ``everybody``: only those anyone may read."""
    q = select(Proposal).where(Proposal.published_at.is_not(None), Proposal.withdrawn.is_(False), talk.shown_topics(Proposal.topic_id))
    if shelf is not None:
        q = q.where(Proposal.shelf == shelf.key)
    if everybody:
        q = q.where(Proposal.open.is_(True))
    return q if joined else q.where(track.not_joined(KIND, Proposal.id))


def listing(db: Any, shelf: Shelf, *, everybody: bool, step: str = "", tag: int = 0, newest: bool = False, page: int = 1,
            per_page: int = 30) -> tuple[list[Proposal], int]:
    q = _shown(shelf, everybody=everybody)
    if step:
        q = q.where(Proposal.step == step)
    if tag:
        q = q.where(track.with_tag(KIND, Proposal.id, tag))
    first = [Proposal.published_at.desc()] if newest else [track.support_count(KIND, Proposal.id).desc()]
    with db.session() as s:
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = list(s.scalars(q.order_by(*first, Proposal.id.desc()).offset((page - 1) * per_page).limit(per_page)))
    return rows, total


def drafts(db: Any, shelf: Shelf) -> list[Proposal]:
    with db.session() as s:
        return list(s.scalars(select(Proposal).where(Proposal.shelf == shelf.key, Proposal.published_at.is_(None)).order_by(Proposal.id.desc())))


def open_ones(db: Any) -> list[Proposal]:
    """Every document anyone may read."""
    with db.session() as s:
        return list(s.scalars(_shown(None, everybody=True).order_by(Proposal.id)))


def any_open(db: Any, shelf: Shelf) -> bool:
    with db.session() as s:
        return s.scalar(_shown(shelf, everybody=True).limit(1)) is not None


def seen_among(db: Any, shelf: Shelf, numbers: Collection[int], *, everybody: bool) -> list[Proposal]:
    """Of these, those a reader of the shelf may be led to."""
    with db.session() as s:
        return list(s.scalars(_shown(shelf, everybody=everybody).where(Proposal.id.in_(list(numbers) or [-1])).order_by(Proposal.id)))


def shown(db: Any, p: Proposal) -> bool:
    """Whether its topic is there and nobody hid it (a duplicate's page is read too)."""
    with db.session() as s:
        return s.scalar(_shown(None, everybody=False, joined=True).where(Proposal.id == p.id)) is not None


def of_shelf(db: Any, shelf: Shelf, numbers: Collection[int], *, published: bool = False) -> list[int]:
    """Those of these numbers that are proposals of the shelf."""
    found = many(db, numbers)
    return [n for n in dict.fromkeys(numbers) if n in found and found[n].shelf == shelf.key and not found[n].withdrawn
            and (not published or found[n].published_at is not None)]  # fmt: skip


def today_of(db: Any, user_id: int) -> int:
    """How many ideas a member proposed in the last day."""
    with db.session() as s:
        q = select(func.count()).select_from(Proposal).where(Proposal.author_id == user_id, Proposal.created_at > utcnow() - timedelta(days=1))
        return s.scalar(q) or 0


# --- those that are alike -----------------------------------------------------------------------------

_LITTLE = frozenset("""about and are can could for from have into like more not should some that the them then there they this want what when with would you your
  acum aici am ar ati au avea cand care cat ce cel cu cum daca de decat din doar ei ele este fara fie fiecare fost iar imi in intr intre isi la le mai mea mi mult
  nu or pe pentru poate pot prea prin sa sau se si sunt te tot un una unde unei unor unui vrea vreau""".split())  # noqa: SIM905


def stems(text: str) -> set[str]:
    """The first letters of its telling words, without their marks: "Bilete lăsate la hangiu" → {bile, lasa, hang}."""
    plain = "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))
    return {w[:4] for w in re.findall(r"[a-z0-9]{3,}", plain) if w not in _LITTLE}


def alike(db: Any, shelf: Shelf, title: str, most: int = 3) -> list[Proposal]:
    """The published ones whose titles share the most with this one, if they share a third at least."""
    mine = stems(title[:TITLE_MOST])
    if not mine:
        return []
    with db.session() as s:
        q = _shown(shelf, everybody=False).with_only_columns(Proposal.id, Proposal.title).order_by(Proposal.id.desc()).limit(2000)
        rows = s.execute(q).all()
    near = []
    for number, other in rows:
        theirs = stems(other)
        if theirs and (share := len(mine & theirs) / min(len(mine), len(theirs))) >= 1 / 3 and (len(mine & theirs) > 1 or share >= 1 / 2):
            near.append((share, number))
    first = [n for _share, n in sorted(near, reverse=True)[:most]]
    found = many(db, first)
    return [found[n] for n in first if n in found]


# --- made ------------------------------------------------------------------------------------------


def title_of(text: str) -> str:
    title = " ".join(str(text or "").split())
    if len(title) < 4:
        raise ProposalError("Give it a title.")
    if len(title) > TITLE_MOST:
        raise ProposalError("The title has at most {n} characters.", n=TITLE_MOST)
    return title


def add_idea(db: Any, shelf: Shelf, title: str, topic_id: int, *, author_id: int = 0, at: datetime | None = None, source: str | None = None) -> Proposal:
    now = at or utcnow()
    with db.session() as s, s.begin():
        p = Proposal(shelf=shelf.key, form="idea", title=title, author_id=author_id, topic_id=topic_id, created_at=now, published_at=now, source=source)
        s.add(p)
        s.flush()
        s.expunge(p)
    track.move(db, KIND, p.id, STEPS[0], by=author_id or None, at=now)
    return p


def add_document(db: Any, shelf: Shelf, *, title: str, form: str, body: str, question: str, reviews: bool, open_: bool) -> Proposal:
    """A draft, with its first version."""
    with db.session() as s, s.begin():
        p = Proposal(shelf=shelf.key, form="document", title=title, question=question[:QUESTION_MOST], reviews=reviews, open=open_, version=1)
        s.add(p)
        s.flush()
        s.add(Version(proposal_id=p.id, n=1, form=form, body=body))
        s.flush()
        s.expunge_all()
        return p


def add_version(db: Any, number: int, form: str, body: str) -> int:
    """The document as it is from now on; a draft nobody has read has one version, the last."""
    with db.session() as s, s.begin():
        p = s.get(Proposal, number, with_for_update=True)
        if p is None:
            raise ProposalError("This proposal is no longer here.")
        last = s.scalar(select(Version).where(Version.proposal_id == number, Version.n == p.version))
        if last is not None and (last.form, last.body) == (form, body):
            return p.version
        if p.published_at is None and last is not None:
            last.form, last.body, last.at = form, body, utcnow()
            return p.version
        p.version += 1
        s.add(Version(proposal_id=number, n=p.version, form=form, body=body))
        return p.version


def publish(db: Any, number: int, topic_id: int) -> bool:
    """The draft is read from now on, talked about in this topic; False: it was published already."""
    with db.session() as s, s.begin():
        q = update(Proposal).where(Proposal.id == number, Proposal.published_at.is_(None))
        return s.execute(q.values(published_at=utcnow(), topic_id=topic_id)).rowcount == 1


def version(db: Any, number: int, n: int) -> Version | None:
    with db.session() as s:
        return s.scalar(select(Version).where(Version.proposal_id == number, Version.n == n))


def versions(db: Any, number: int) -> list[tuple[int, datetime]]:
    """Its versions, the newest first: (number, when)."""
    with db.session() as s:
        return [(n, at) for n, at in s.execute(select(Version.n, Version.at).where(Version.proposal_id == number).order_by(Version.n.desc()))]


def change(db: Any, number: int, **values: Any) -> None:
    with db.session() as s, s.begin():
        s.execute(update(Proposal).where(Proposal.id == number).values(**values))


def delete_one(db: Any, number: int) -> None:
    """Gone with its versions and reviews (its topic is for who calls)."""
    with db.session() as s, s.begin():
        for table in (Version, Review):
            s.execute(delete(table).where(table.proposal_id == number))
        s.execute(delete(Proposal).where(Proposal.id == number))
    track.drop(db, KIND, number)


# --- reviewed -----------------------------------------------------------------------------------------


def review_of(db: Any, number: int, user_id: int) -> Review | None:
    with db.session() as s:
        return s.get(Review, (number, user_id))


def reviewed(db: Any, number: int, user_id: int, stars: int, version_: int, post_id: int) -> None:
    """A member's stars and the post with their words: one review each, about the version they last wrote of."""
    for again in (True, False):
        try:
            with db.session() as s, s.begin():
                row = s.get(Review, (number, user_id))
                if row is None:
                    s.add(Review(proposal_id=number, user_id=user_id, stars=stars, version=version_, post_id=post_id))
                else:
                    row.stars, row.version, row.post_id, row.at = stars, version_, post_id, utcnow()
            return
        except IntegrityError:
            if not again:
                raise


def reviews(db: Any, number: int) -> tuple[list[Review], dict[int, int]]:
    """Its reviews, the newest first, and how many gave each number of stars; without those whose words were hidden or taken away."""
    with db.session() as s:
        q = select(Review).where(Review.proposal_id == number, Review.post_id.in_(select(Post.id).where(Post.hidden.is_(False))))
        rows = list(s.scalars(q.order_by(Review.at.desc(), Review.user_id)))
    count = dict.fromkeys((5, 4, 3, 2, 1), 0)
    for r in rows:
        count[r.stars] = count.get(r.stars, 0) + 1
    return rows, count


# --- moved --------------------------------------------------------------------------------------------


def move(host: Any, p: Proposal, step: str, *, by: int | None = None, note: str = "", version_: str = "", at: datetime | None = None,
         quietly: bool = False) -> bool:
    """It comes to a step, dated, and those who follow it are told; whether anything changed."""
    db = host.bound("nest.db")
    if step not in LABELS:
        raise ProposalError("There is no such step.")
    if step == NOT_NOW and not note.strip():
        raise ProposalError("Say why not now: those who asked for it read it.")
    version_ = " ".join(version_.split())[:80] if step == "released" else ""
    if track.move(db, KIND, p.id, step, by=by, note=note, version=version_, at=at) is None:
        return False
    change(db, p.id, step=step, release=version_, **({"by_hand": True} if by else {}))
    if p.topic_id and not quietly and p.step != step:
        talk.told_of_step(host._nest, p.topic_id, f"proposals:{LABELS[step]}", by or 0)
    return True


def settle(host: Any) -> int:
    """The proposals the releases bring (``proposals: [12, 40]`` in their file) are released, each on its release's day: those
    of the shelf whose product it is. What was moved since stays as the team has it. How many were moved."""
    db, moved = host.bound("nest.db"), 0
    found = host.lookup("releases.of", host.default_language)
    if found is None:
        return 0
    for shelf in host.state["shelves"].values():
        rows = [(r, r.proposals) for r in reversed(found.all(shelf.product)) if r.proposals] if shelf.product else []
        numbers = {n for _r, ns in rows for n in ns}
        if not numbers:
            continue
        into = track.joined(db, KIND, numbers)
        there = many(db, numbers | set(into.values()))
        past = track.histories(db, KIND, list(there))
        for r, its in rows:
            for n in dict.fromkeys(into.get(n, n) for n in its):
                p = there.get(n)
                if p is None or p.shelf != shelf.key or p.published_at is None or p.withdrawn:
                    continue
                if any(x.step == "released" and x.version == r.version for x in past.get(n, ())):
                    continue
                if move(host, p, "released", version_=r.version, at=datetime.combine(r.date, time(12))):
                    moved += 1
                    there[n] = get(db, n)
                    past[n] = track.history(db, KIND, n)
    return moved


def news_of(host: Any, shelf: Shelf, version_: str, language: str) -> dict[str, str]:
    """Where a version is told of: {"name": "Chess 1.2", "href": the shelf's news, or ""}."""
    found = host.lookup("releases.of", language) if shelf.product else None
    r = next((r for r in found.all(shelf.product) if r.version == version_), None) if found is not None else None
    name = f"{r.name if r else shelf.product or said(shelf.title, language)} {version_}"
    return {"name": name, "href": f"{shelf.news}#{r.anchor}" if r and shelf.news else ""}


def released_in(db: Any, shelf: Shelf, version_: str, *, everybody: bool) -> list[Proposal]:
    with db.session() as s:
        q = _shown(shelf, everybody=everybody).where(Proposal.step == "released", Proposal.release == version_)
        return list(s.scalars(q.order_by(Proposal.id)))


# --- the shelf's board ------------------------------------------------------------------------------------


def board(host: Any, shelf: Shelf) -> Any:
    """The forum's board its discussions are on, the module's own: made, or taken over with its topics, the first time."""
    kept = host.state["boards"]
    b = kept.get(shelf.key)
    if b is None:
        db, language = host.bound("nest.db"), host.default_language
        word = host.translator().scoped(KIND)[0]("Proposals")
        more = {"description": said(shelf.about, language), "group": shelf.group or None, "support": False}
        for again in (True, False):
            try:
                b = talk.board(db, shelf.board, f"{word} · {said(shelf.title, language)}", owner=KIND, **more)
                break
            except IntegrityError:  # another process makes it now
                if not again:
                    raise
        kept[shelf.key] = b
    return b


def adopt(host: Any, shelf: Shelf, *, older: timedelta = timedelta(minutes=10)) -> int:
    """The topics that board already had are ideas from now on, each proposed on its day; those who thanked its first post
    support it. (Not one of the last minutes: its member may be proposing it right now.) How many."""
    db, n = host.bound("nest.db"), 0
    topics = talk.topics_of(db, board(host, shelf).id)
    with db.session() as s:
        known = set(s.scalars(select(Proposal.topic_id).where(Proposal.shelf == shelf.key, Proposal.topic_id.is_not(None))))
    for t in topics:
        if t.id in known or t.created_at > utcnow() - older:
            continue
        try:
            p = add_idea(db, shelf, t.title, t.id, author_id=t.author_id, at=t.created_at)
        except IntegrityError:
            continue
        with db.session() as s:
            thanked = select(Thanks.user_id).join(Post, Post.id == Thanks.post_id).where(Post.topic_id == t.id, Post.part == talk.OPENING)
            for uid in s.scalars(thanked).all():
                track.support(db, KIND, p.id, uid)
        n += 1
    return n


# --- told by another site --------------------------------------------------------------------------------------

TOLD = {"proposed": "proposed", "seen": "seen", "discussed": "discussed", "accepted": "accepted", "progress": "started", "started": "started",
        "released": "released", "not_now": NOT_NOW}


def _words(host: Any, value: Any) -> str:
    if isinstance(value, dict):
        value = value.get(host.default_language) or next(iter(value.values()), "")
    return str(value or "")


def _answers(value: Any) -> list[dict[str, str]]:
    """The last fifty, each {day, text}, of a day that is one."""
    out = []
    for a in value[-50:] if isinstance(value, list) else ():
        with contextlib.suppress(TypeError, ValueError, KeyError):
            day, text = date.fromisoformat(a["day"]).isoformat(), str(a["text"]).strip()[:6000]
            if text:
                out.append({"day": day, "text": text})
    return out


def answers_of(p: Proposal) -> list[dict[str, Any]]:
    return [{"at": datetime.combine(date.fromisoformat(a["day"]), time(12)), "text": a["text"]} for a in json.loads(p.answers or "[]")]


def take(host: Any, told: Any) -> int | None:
    """proposals.take: an idea sent from elsewhere (a game, another site), by its key there; the same key again brings it up to
    date. Its steps (``since``, the day of the last) are the other site's until somebody of the team moves it here, or a release that names it brings it.
    ``same_as``, another's key there: joined to it. ``answers``: what the team said of it there, shown before the discussion."""
    if not isinstance(told, dict) or not (key := str(told.get("key") or "")) or len(key) > 120:
        return None
    shelf = host.state["shelves"].get(str(told.get("place") or ""))
    title = " ".join(_words(host, told.get("title")).split())[:TITLE_MOST]
    if shelf is None or not title:
        return None
    db, text = host.bound("nest.db"), _words(host, told.get("text")).strip() or title
    mark = hashlib.sha256(json.dumps(told, sort_keys=True, default=str).encode()).hexdigest()
    with db.session() as s:
        p = s.scalar(select(Proposal).where(Proposal.source == key))
    if p is not None and p.shelf != shelf.key:
        return None
    if p is not None and p.told == mark and not p.withdrawn:
        return p.id
    day, since = _day_of(told.get("day")), _day_of(told.get("since"))
    if p is None:
        t = talk.open_one(host._nest, board(host, shelf), title, text)
        try:
            p = add_idea(db, shelf, title, t.id, at=day, source=key)
        except Exception as e:  # its topic alone would be an idea nobody could take back (adopt)
            talk.drop(host._nest, t.id)
            if isinstance(e, IntegrityError):  # another process took it at the same moment
                return None
            raise
    else:
        talk.retitle(host._nest, p.topic_id, title, text)
        if (p.withdrawn or not p.title) and not p.kept_hidden:
            talk.hide(host._nest, p.topic_id, False)
    change(db, p.id, title=title, withdrawn=False, answers=json.dumps(_answers(told.get("answers")), ensure_ascii=False))
    step, reason = TOLD.get(str(told.get("step") or "")), str(told.get("reason") or "")
    if step == NOT_NOW and not reason.strip():
        step = None
    p = get(db, p.id)
    if step and not p.by_hand and not (step != "released" and _brought(host, shelf, p)):
        move(host, p, step, note=reason, version_=str(told.get("version") or ""), at=since)
    other = _of_source(db, str(told.get("same_as") or ""))
    if other is not None and other.shelf == shelf.key and other.id != p.id and not track.joined(db, KIND, [p.id]):
        with contextlib.suppress(track.TrackError):  # two that say so of each other
            track.join(db, KIND, p.id, other.id)
            talk.lock(db, p.topic_id)
    if other is not None or not told.get("same_as"):
        change(db, p.id, told=mark)  # last: what was cut short (or waits for the other) is done again
    return p.id


def _day_of(value: Any) -> datetime:
    """The noon of a day told, never one to come; now, when it is none."""
    try:
        return min(datetime.combine(date.fromisoformat(str(value or "")), time(12)), utcnow())
    except ValueError:
        return utcnow()


def _of_source(db: Any, key: str) -> Proposal | None:
    with db.session() as s:
        return s.scalar(select(Proposal).where(Proposal.source == key, Proposal.withdrawn.is_(False))) if key else None


def _brought(host: Any, shelf: Shelf, p: Proposal) -> bool:
    """Whether it is released by the word of a release that names it."""
    found = host.lookup("releases.of", host.default_language) if p.step == "released" and shelf.product else None
    its = {p.id, *track.duplicates(host.bound("nest.db"), KIND, p.id)}
    return found is not None and any(r.version == p.release and its & set(r.proposals) for r in found.all(shelf.product))


def withdraw(host: Any, told: Any) -> int:
    """proposals.withdraw: those with a key of this ``prefix`` that are not among those to ``keep`` were withdrawn where they
    came from: hidden at once with all said under them, their words deleted, what was joined to them on its own again.
    ``keep_under``: prefixes whose own are all left alone. How many."""
    if not isinstance(told, dict) or not (prefix := str(told.get("prefix") or "")):
        return 0
    db, keep, under = host.bound("nest.db"), {str(k) for k in told.get("keep") or ()}, tuple(str(k) for k in told.get("keep_under") or ())
    with db.session() as s:
        rows = list(s.scalars(select(Proposal).where(Proposal.source.startswith(prefix, autoescape=True), Proposal.withdrawn.is_(False))))
    gone = [p for p in rows if p.source not in keep and not p.source.startswith(under)]
    for p in gone:  # marked so last: one cut short is withdrawn again
        change(db, p.id, title="", told="", answers="[]", **({"kept_hidden": talk.is_hidden(db, p.topic_id)} if p.title else {}))
        talk.hide(host._nest, p.topic_id)
        track.hush(db, KIND, p.id)
        was = track.duplicates(db, KIND, p.id)
        for n in (p.id, *was):
            track.part(db, KIND, n)
        for other in many(db, was).values():
            talk.lock(db, other.topic_id, False)
        talk.retitle(host._nest, p.topic_id, "-", "-")
        change(db, p.id, withdrawn=True)
    return len(gone)


# --- a member gone ------------------------------------------------------------------------------------------


def erase(host: Any, user_id: int) -> None:
    """After the forum has erased a member's words (nest_forum.erase): their ideas go where the discussion went, else (others
    had answered) stay without their title and name; their reviews and support go."""
    db = host.bound("nest.db")
    with db.session() as s, s.begin():
        s.execute(delete(Review).where(Review.user_id == user_id))
        mine = list(s.scalars(select(Proposal).where(Proposal.author_id == user_id)))
    track.erase_support(db, KIND, user_id)
    left = talk.titles(db, [p.topic_id for p in mine if p.topic_id])
    for p in mine:
        if p.topic_id not in left:
            delete_one(db, p.id)
        else:
            change(db, p.id, title=left[p.topic_id][0], author_id=0)


def forget(host: Any, user_id: int) -> bool:
    """account.forget: they support and review nothing any more (a review's words, that no page would show without its stars,
    go too), and no step or idea is theirs."""
    db = host.bound("nest.db")
    track.forget_member(db, user_id)
    with db.session() as s, s.begin():
        words = select(Post.id).where(Post.author_id == user_id, Post.id.in_(select(Review.post_id).where(Review.user_id == user_id)))
        done = talk.take_away(host._nest, s, list(s.scalars(words)))
        s.execute(delete(Review).where(Review.user_id == user_id))
        s.execute(update(Proposal).where(Proposal.author_id == user_id).values(author_id=0))
    if done is not None:
        done()
    return True


def join_members(host: Any, s: Any, old: int, new: int) -> Callable[[], None] | None:
    """account.join, in its session: the ideas and the reviews of ``old`` are ``new``'s. One review each: where both wrote one,
    ``new``'s stays and the other goes with its words. Nobody supports or reviews an idea of their own, now that they are one."""
    s.execute(update(Proposal).where(Proposal.author_id == old).values(author_id=new))
    both = [old, new]
    own = select(Proposal.id).where(Proposal.author_id == new)
    track.withdrawn_support(s, KIND, both, own)
    written = s.scalars(select(Review.proposal_id).where(Review.user_id == new))
    going = (Review.user_id == old) & Review.proposal_id.in_(list(written)) | Review.user_id.in_(both) & Review.proposal_id.in_(own)
    posts = list(s.scalars(select(Review.post_id).where(going)))
    s.execute(delete(Review).where(going))
    move_rows(s, Review.user_id, old, new)
    return talk.take_away(host._nest, s, posts)


def export(db: Any, user_id: int) -> dict[str, Any]:
    """account.export: what they proposed and reviewed."""
    with db.session() as s:
        ideas = [{"number": p.id, "title": p.title, "day": p.created_at.replace(tzinfo=UTC).isoformat()}
                 for p in s.scalars(select(Proposal).where(Proposal.author_id == user_id).order_by(Proposal.id))]  # fmt: skip
        stars = [{"number": r.proposal_id, "stars": r.stars, "version": r.version}
                 for r in s.scalars(select(Review).where(Review.user_id == user_id).order_by(Review.proposal_id))]  # fmt: skip
    return {"proposals": ideas, "reviews": stars}
