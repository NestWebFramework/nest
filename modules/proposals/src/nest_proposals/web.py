"""The proposals over HTTP. What the reader may do is asked in one place (``at``); what they may not see is not found."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from nest_auth import CurrentUser, act, current_user, require_user
from nest_forum import talk
from nest_forum.acts import Asking
from nest_forum.service import ForumError
from nest_track import service as track
from nest_track.service import TrackError

from nest import local_path, render, toast, translator
from nest.host import module_state
from nest_proposals import files, service
from nest_proposals.files import NotADocument
from nest_proposals.models import KIND, Proposal
from nest_proposals.service import LABELS, NOT_NOW, STEPS, ProposalError
from nest_proposals.shelves import Shelf, said

MOST = 2**31 - 1  # a number of a row, as the databases keep it
REFUSED = (ForumError, ProposalError, TrackError, NotADocument)
_one_at_a_time = threading.Lock()  # what is counted, then written: a member who presses many times at once writes no more than one may
router = APIRouter(route_class=Asking)  # (a missing reason is asked for on a page of its own, as in the forum)


async def _form(request: Request) -> Any:
    size = request.headers.get("content-length", "")
    if size.isdecimal() and int(size) > (module_state(request, "proposals")["document_kb"] + 256) * 3072:
        raise HTTPException(413)
    return await request.form(max_files=2, max_part_size=(module_state(request, "proposals")["document_kb"] + 1) * 3072)


@dataclass(frozen=True)
class At:
    """A shelf, and what the reader may do there."""

    shelf: Shelf
    board: Any
    may: Any  # (talk.May)
    manage: bool
    drafts: bool
    user: CurrentUser | None

    @property
    def everybody(self) -> bool:
        """Only what anyone may read is for them."""
        return not self.may.read


def _db(request: Request) -> Any:
    return request.app.state.nest.bindings.get("nest.db")


def _host(request: Request) -> Any:
    return module_state(request, "proposals")["host"]


def look(request: Request, key: str) -> At | None:
    """None: there is no such shelf, or nothing on it is for this reader."""
    s = module_state(request, "proposals")["shelves"].get(key)
    if s is None:
        return None
    b, user = service.board(_host(request), s), current_user(request)
    may = talk.may(request, b)

    def can(right: str) -> bool:
        return may.read and user is not None and (user.can(right) or bool(s.scope) and user.can_in(s.scope, right))

    manage = can("proposals.manage")
    found = At(s, b, may, manage, manage or can("proposals.drafts"), user)
    return found if may.read or service.any_open(_db(request), s) else None


def at(request: Request, shelf: str) -> At:
    if (found := look(request, shelf)) is None:
        raise HTTPException(404)
    return found


def managed(request: Request, shelf: str, _user: CurrentUser = Depends(require_user)) -> At:
    a = at(request, shelf)
    if not a.manage:
        raise HTTPException(404)
    return a


def one(request: Request, a: At, number: int) -> Proposal:
    """A proposal of the shelf this reader may open."""
    p = service.get(_db(request), number) if 0 < number <= MOST else None
    if p is None or p.shelf != a.shelf.key or p.withdrawn:
        raise HTTPException(404)
    if p.published_at is None:
        if not a.drafts:
            raise HTTPException(404)
    elif a.everybody:
        if not (p.open and p.form == "document" and service.seen_among(_db(request), a.shelf, [p.id], everybody=True)):
            raise HTTPException(404)
    elif not a.may.judge and not service.shown(_db(request), p):
        raise HTTPException(404)
    return p


def _least(a: At, p: Proposal) -> int:
    """The first of its versions this reader may read: for anyone, those since the team opened it to them."""
    return p.open_from if a.everybody else 1


def _url(request: Request, a: At, *parts: Any) -> str:
    return module_state(request, "proposals")["url"](a.shelf.key, *parts)


def _go(request: Request, a: At, *parts: Any, on: str = "") -> Response:
    return RedirectResponse(_url(request, a, *parts) + on, status_code=303)


def _say(request: Request, e: Any) -> str:
    """A refusal in the reader's language, by the words of the module it came from."""
    of = {ForumError: "forum", TrackError: "track"}.get(type(e), "proposals")
    return translator(request).scoped(of)[0](e.message, **e.params)


def _told(request: Request, words: str, **params: Any) -> None:
    toast(request, translator(request).scoped("proposals")[0](words, **params))


def _page(request: Request, template: str, a: At, *, status_code: int = 200, **more: Any) -> Response:
    language = translator(request).locale
    page = render(
        request, f"proposals/{template}.html", status_code=status_code, shelf=a.shelf, shelf_title=said(a.shelf.title, language),
        about=said(a.shelf.about, language), place=a.may.place, may=a.may, manage=a.manage, base=_url(request, a), labels=LABELS, looks=service.LOOKS, steps=STEPS, not_now=NOT_NOW, **more,
    )  # fmt: skip
    if a.user is not None:
        page.headers["cache-control"] = "private, no-store"
    return page


def _rows(request: Request, a: At, rows: list[Proposal]) -> list[dict[str, Any]]:
    db, language, numbers = _db(request), translator(request).locale, [p.id for p in rows]
    counts, mine = track.supporters(db, KIND, numbers, a.user.id if a.user else None)
    tags = track.tags_of(db, KIND, numbers)
    replies = talk.replies(db, [p.topic_id for p in rows if p.topic_id]) if a.may.read else {}
    return [
        {"p": p, "n": counts.get(p.id, 0), "mine": p.id in mine, "may": _may_support(a, p), "tags": [track.title(t, language) for t in tags.get(p.id, ())],
         "replies": replies.get(p.topic_id, 0)}
        for p in rows
    ]  # fmt: skip


def _may_support(a: At, p: Proposal) -> bool:
    return a.user is not None and a.may.write and p.published_at is not None and p.author_id != a.user.id and p.step != "released"


def _tags(request: Request, a: At) -> list[tuple[int, str]]:
    language = translator(request).locale
    return [(t.id, track.title(t, language)) for t in track.tags(_db(request), KIND, a.shelf.key)]


# --- the lists ----------------------------------------------------------------------------------------


@router.get("/")
def index(request: Request, shelf: str):
    a, q, db = at(request, shelf), request.query_params, _db(request)
    step = q.get("step", "") if q.get("step", "") in LABELS else ""
    tag = next((n for n, _name in _tags(request, a) if str(n) == q.get("tag", "")), 0)
    newest, page = q.get("order") == "new", _number(q.get("page"), 1, 100_000) or 1
    per = module_state(request, "proposals")["per_page"]
    rows, total = service.listing(db, a.shelf, everybody=a.everybody, step=step, tag=tag, newest=newest, page=page, per_page=per)
    kept = "".join(f"&{k}={v}" for k, v in (("step", step), ("tag", tag), ("order", "new" if newest else "")) if v)
    return _page(request, "list", a, rows=_rows(request, a, rows), total=total, page=page, per=per, step=step, tag=tag, newest=newest, kept=kept,
                 all_tags=_tags(request, a), drafts=service.drafts(db, a.shelf) if a.drafts and page == 1 else [])  # fmt: skip


@router.get("/board")
def board(request: Request, shelf: str):
    a = at(request, shelf)
    columns = []
    for step in service.COLUMNS:
        rows, total = service.listing(_db(request), a.shelf, everybody=a.everybody, step=step, newest=step == "released", per_page=12)
        columns.append({"step": step, "rows": _rows(request, a, rows), "total": total})
    return _page(request, "board", a, columns=columns)


def _number(text: Any, least: int, most: int) -> int:
    text = str(text or "").strip()
    return int(text) if text.isdecimal() and len(text) < 10 and least <= int(text) <= most else 0


# --- an idea -----------------------------------------------------------------------------------------------


def _writer(request: Request, shelf: str, _user: CurrentUser = Depends(require_user)) -> At:
    a = at(request, shelf)
    if not a.may.write:
        raise HTTPException(404)
    return a


def _idea(request: Request, a: At, *, status: int = 200, error: str = "", values: dict[str, Any] | None = None, near: Any = ()) -> Response:
    return _page(request, "new", a, status_code=status, error=error, values=values or {"title": "", "body": "", "tags": []}, near=_rows(request, a, list(near)),
                 all_tags=_tags(request, a), tags_most=module_state(request, "proposals")["tags_most"])  # fmt: skip


@router.get("/new")
def new(request: Request, a: At = Depends(_writer)):
    return _idea(request, a)


@router.get("/alike")
def alike(request: Request, a: At = Depends(_writer)):
    """The proposals whose titles are like the one being written (for the form, while it is)."""
    near = service.alike(_db(request), a.shelf, request.query_params.get("title", ""))
    return _page(request, "_alike", a, near=_rows(request, a, near), asked=False)


@router.post("/new")
def create(request: Request, a: At = Depends(_writer), form: Any = Depends(_form)):
    db, state = _db(request), module_state(request, "proposals")
    values = {"title": str(form.get("title", "")), "body": str(form.get("body", "")), "tags": [_number(t, 1, MOST) for t in form.getlist("tags")]}
    try:
        title = service.title_of(values["title"])
        if not values["body"].strip():
            raise ProposalError("Say something about it.")
        if len(set(values["tags"])) > state["tags_most"]:
            raise TrackError("At most {n} tags.", n=state["tags_most"])
        if form.get("anyway") != "1" and (near := service.alike(db, a.shelf, title)):
            return _idea(request, a, status=409, values=values, near=near)
        with _one_at_a_time:
            if service.today_of(db, a.user.id) >= state["ideas_per_day"]:
                raise ProposalError("You have proposed {n} things in a day. The others can wait until tomorrow.", n=state["ideas_per_day"])
            talk.ready(request, a.board, a.user)
            t = talk.begin(request, a.board, title, values["body"], author_id=a.user.id)
            p = service.add_idea(db, a.shelf, title, t.id, author_id=a.user.id)
    except REFUSED as e:
        return _idea(request, a, status=400, values=values, error=_say(request, e))
    track.tag(db, KIND, a.shelf.key, p.id, values["tags"], most=state["tags_most"])
    _told(request, "Sent. Those who read here can support it now.")
    return _go(request, a, p.id)


# --- one of them --------------------------------------------------------------------------------------------


@router.get("/{number:int}/")
def item(request: Request, shelf: str, number: int):
    a = at(request, shelf)
    return _item(request, a, one(request, a, number))


def _item(request: Request, a: At, p: Proposal, *, status: int = 200, error: str = "", values: dict[str, Any] | None = None) -> Response:
    db, language, user = _db(request), translator(request).locale, a.user
    past = track.history(db, KIND, p.id)
    into = track.joined(db, KIND, [p.id]).get(p.id)
    target = next(iter(service.seen_among(db, a.shelf, [into], everybody=a.everybody)), None) if into else None
    seen, stars = service.reviews(db, p.id) if a.may.read else ([], {})
    t = talk.show(request, p.topic_id, also=[p.author_id, *(r.user_id for r in seen[:50])]) if p.topic_id and a.may.read else None
    if p.published_at is not None and a.may.read and t is None:
        raise HTTPException(404)
    counts, mine = track.supporters(db, KIND, [into or p.id], user.id if user else None)
    posts = talk.posts_shown(request, [r.post_id for r in seen[:50]]) if seen else {}
    my = service.review_of(db, p.id, user.id) if user is not None and p.reviews else None
    v = _number(request.query_params.get("v"), _least(a, p), p.version) or p.version
    names = talk.names(request, a.board, [p.author_id]) if p.author_id and a.may.read else {}
    tags = track.tags_of(db, KIND, [p.id]).get(p.id, [])
    return _page(
        request, "item", a, status_code=status, p=p, error=error, values=values or {}, life=track.life(STEPS, past), last=past[-1] if past else None,
        support={"n": counts.get(into or p.id, 0), "mine": (into or p.id) in mine, "may": _may_support(a, p) and not into and not (t and t.topic.locked)},
        into=target, say_labels={k: translator(request).scoped("proposals")[0](w) for k, w in LABELS.items()}, tag_name=lambda t: track.title(t, language),
        forum_url=(request.app.state.nest.module_url("forum") or "").rstrip("/"), joined=len(track.duplicates(db, KIND, p.id)) if a.may.read else 0, tags=tags, all_tags=_tags(request, a) if a.manage else [],
        linked=service.seen_among(db, a.shelf, track.linked(db, KIND, p.id), everybody=a.everybody), link_numbers=track.linked(db, KIND, p.id) if a.manage else [],
        talk=t, author=names.get(p.author_id, ""), author_icon=t.icons.get(p.author_id) if t else None, team=said(a.shelf.title, language), text=talk.opening_of(db, p.topic_id) if p.topic_id and p.form == "idea" else "",
        answers=service.answers_of(p) if a.may.read else [], doc=service.version(db, p.id, v) if p.form == "document" else None, versions=[x for x in service.versions(db, p.id) if x[0] >= _least(a, p)] if p.form == "document" else [],
        reviews=[(r, posts[r.post_id]) for r in seen if r.post_id in posts], stars=stars, reviewed=sum(stars.values()),
        average=sum(k * n for k, n in stars.items()) / max(1, sum(stars.values())),
        my=my, my_text=(talk.posts(db, [my.post_id]).get(my.post_id) if my else None), may_review=_may_review(a, p) and not into and bool(t and t.may_write),
        release=_news(request, a, p.release) if p.step == "released" and p.release else None,
        page=_number(request.query_params.get("page"), 1, 100_000) or 1,
    )  # fmt: skip


def _news(request: Request, a: At, version: str) -> dict[str, str]:
    """A version's name and where it is told of; an application whose news has pages of its own says where (proposals.news)."""
    found = service.news_of(_host(request), a.shelf, version, translator(request).locale)
    said_ = request.app.state.nest.lookup("proposals.news", {"request": request, "shelf": a.shelf.key, "version": version})
    return {**found, "href": local_path(str(said_), "") or found["href"]} if said_ else found


def _may_review(a: At, p: Proposal) -> bool:
    return p.reviews and p.published_at is not None and a.user is not None and a.may.write and p.author_id != a.user.id


@router.post("/{number:int}/support")
def support(request: Request, shelf: str, number: int, user: CurrentUser = Depends(require_user), form: Any = Depends(_form)):
    a = at(request, shelf)
    p, db = one(request, a, number), _db(request)
    if not a.may.read or not a.may.write or p.published_at is None:
        raise HTTPException(404)
    try:
        talk.held(request, a.board, user)
        if not _may_support(a, p) or track.joined(db, KIND, [p.id]) or talk.locked(db, p.topic_id):
            raise ProposalError("This one no longer gathers supporters, or it is yours.")
        track.support(db, KIND, p.id, user.id, form.get("on", "1") == "1")
    except REFUSED as e:
        toast(request, _say(request, e), "error")
    return RedirectResponse(local_path(str(form.get("back") or ""), _url(request, a, p.id)), status_code=303)


@router.post("/{number:int}/review")
def review(request: Request, shelf: str, number: int, user: CurrentUser = Depends(require_user), form: Any = Depends(_form)):
    a = at(request, shelf)
    p, db = one(request, a, number), _db(request)
    if not a.may.read or not _may_review(a, p):
        raise HTTPException(404)
    stars, body = _number(form.get("stars"), 1, 5), str(form.get("body", ""))
    try:
        if not stars:
            raise ProposalError("Choose from one star to five.")
        if not body.strip():
            raise ProposalError("Say a few words too.")
        if track.joined(db, KIND, [p.id]) or talk.locked(db, p.topic_id):
            raise ProposalError("Nothing more is written here.")
        with _one_at_a_time:
            mine = service.review_of(db, p.id, user.id)
            post = talk.post_of(db, mine.post_id) if mine else None
            if post is not None and post.hidden:
                raise ProposalError("A moderator hid your review.")
            post = talk.edit(request, post.id, user, body) if post is not None else talk.say(request, p.topic_id, user, body, part="review")
            service.reviewed(db, p.id, user.id, stars, p.version, post.id)
    except REFUSED as e:
        return _item(request, a, p, status=400, error=_say(request, e), values={"stars": stars, "body": body})
    _told(request, "Thank you for the review.")
    return _go(request, a, p.id, on="#reviews")


# --- the document itself ----------------------------------------------------------------------------------------


@router.get("/{number:int}/file/{v:int}")
def file(request: Request, shelf: str, number: int, v: int):
    a = at(request, shelf)
    p = one(request, a, number)
    doc = service.version(_db(request), p.id, v) if _least(a, p) <= v <= p.version else None
    if doc is None or doc.form != "html":
        raise HTTPException(404)
    if not files.in_a_frame(request):  # opened by itself: its page shows it
        return RedirectResponse(_url(request, a, p.id) + (f"?v={v}" if v != p.version else ""), status_code=303, headers={"cache-control": "private, no-store"})
    return files.answer(doc.body)


@router.get("/{number:int}/read")
def read(request: Request, shelf: str, number: int):
    """The document over the whole page."""
    a = at(request, shelf)
    p = one(request, a, number)
    v = _number(request.query_params.get("v"), _least(a, p), p.version) or p.version
    doc = service.version(_db(request), p.id, v)
    if doc is None:
        raise HTTPException(404)
    return _page(request, "read", a, p=p, doc=doc)


# --- the team's --------------------------------------------------------------------------------------------------


def _target(p: Proposal) -> str:
    return f"proposals.item:{p.id}"


def _document(request: Request, a: At, p: Proposal | None, *, status: int = 200, error: str = "", values: dict[str, Any] | None = None) -> Response:
    if values is None:
        doc = service.version(_db(request), p.id, p.version) if p else None
        values = {"title": p.title if p else "", "text": doc.body if doc and doc.form == "text" else "", "question": p.question if p else "",
                  "reviews": p.reviews if p else True, "open": p.open if p else False}  # fmt: skip
        values["html"] = bool(doc and doc.form == "html")
    return _page(request, "document", a, status_code=status, p=p, error=error, values=values, most=module_state(request, "proposals")["document_kb"],
                 members=not talk.open_to_all(request, a.board))  # fmt: skip


@router.get("/document")
def document(request: Request, a: At = Depends(managed)):
    return _document(request, a, None)


@router.get("/{number:int}/document")
def document_again(request: Request, number: int, a: At = Depends(managed)):
    p = one(request, a, number)
    if p.form != "document":
        raise HTTPException(404)
    return _document(request, a, p)


def _given(request: Request, form: Any) -> tuple[str, str] | None:
    """What was put in: the file, else the text; None: neither."""
    most, up = module_state(request, "proposals")["document_kb"], form.get("file")
    if up is not None and not isinstance(up, str) and up.filename:
        return "html", files.read(up.file.read(most * 1024 + 1), most)
    text = str(form.get("text") or "").replace("\r\n", "\n").replace("\0", "").strip()
    if len(text.encode()) > most * 1024:
        raise NotADocument("The file has at most {n} KB.", n=most)
    return ("text", text) if text else None


def _values(form: Any) -> dict[str, Any]:
    return {"title": str(form.get("title", "")), "question": " ".join(str(form.get("question", "")).split())[: service.QUESTION_MOST],
            "text": str(form.get("text", "")), "reviews": form.get("reviews") == "1", "open": form.get("who") == "all", "html": False}  # fmt: skip


@router.post("/document")
def document_new(request: Request, a: At = Depends(managed), form: Any = Depends(_form)):
    values, db = _values(form), _db(request)
    try:
        title, given = service.title_of(values["title"]), _given(request, form)
        if given is None:
            raise ProposalError("Choose a file, or write the text.")
    except REFUSED as e:
        return _document(request, a, None, status=400, error=_say(request, e), values=values)
    with act(request, a.user, "proposals.document", f"proposals.shelf:{a.shelf.key}", ask_why=False, scope=a.shelf.scope) as done:
        p = service.add_document(db, a.shelf, title=title, form=given[0], body=given[1], question=values["question"], reviews=values["reviews"], open_=values["open"])
        done.done(target=_target(p))
    _told(request, "Kept as a draft: only the team sees it.")
    return _go(request, a, p.id) if form.get("then") == "look" else _go(request, a)


@router.post("/{number:int}/document")
def document_changed(request: Request, number: int, a: At = Depends(managed), form: Any = Depends(_form)):
    p, values, db = one(request, a, number), _values(form), _db(request)
    if p.form != "document":
        raise HTTPException(404)
    try:
        title, given = service.title_of(values["title"]), _given(request, form)
        was = service.version(db, p.id, p.version)
        if given is None and (was is None or was.form == "text"):
            raise ProposalError("Choose a file, or write the text.")
    except REFUSED as e:
        return _document(request, a, p, status=400, error=_say(request, e), values=values)
    n = p.version
    if p.open and not values["open"]:  # closed to all: before a new version is put in
        service.change(db, p.id, open=False)
    if given is not None and (was is None or given != (was.form, was.body)):  # first: what is opened to all is what they are to read
        with act(request, a.user, "proposals.version", _target(p), ask_why=False, scope=a.shelf.scope, before=p.version) as done:
            n = service.add_version(db, p.id, *given)
            done.done(n, before=p.version)
        if p.published_at is not None and n != p.version:
            talk.stepped(request, p.topic_id, "proposals:New version", a.user.id)
    with act(request, a.user, "proposals.change", _target(p), ask_why=False, scope=a.shelf.scope, before="open" if p.open else "", after="open" if values["open"] else ""):
        service.change(db, p.id, title=title, question=values["question"], reviews=values["reviews"], open=values["open"],
                       **({"open_from": n} if values["open"] and not p.open else {}))
    if p.topic_id:
        talk.retitle(request.app.state.nest, p.topic_id, title, values["question"] or title)
    _told(request, "Saved.")
    return _go(request, a, p.id)


@router.post("/{number:int}/publish")
def publish(request: Request, number: int, a: At = Depends(managed)):
    p, db = one(request, a, number), _db(request)
    if p.published_at is not None:
        return _go(request, a, p.id)
    with act(request, a.user, "proposals.publish", _target(p), ask_why=False, scope=a.shelf.scope, after="open" if p.open else ""):
        t = talk.begin(request, a.board, p.title, p.question or p.title)
        if not service.publish(db, p.id, t.id):  # pressed twice at once
            talk.drop(request.app.state.nest, t.id)
        else:
            track.move(db, KIND, p.id, STEPS[0], by=a.user.id)
    _told(request, "Published.")
    return _go(request, a, p.id)


@router.post("/{number:int}/delete")
def delete(request: Request, number: int, a: At = Depends(managed)):
    """A draft: what was published is read and answered already, and is hidden, not lost."""
    p = one(request, a, number)
    if p.published_at is not None:
        raise HTTPException(404)
    with act(request, a.user, "proposals.delete", _target(p), ask_why=False, scope=a.shelf.scope, before=p.title):
        service.delete_one(_db(request), p.id)
    _told(request, "The draft is deleted.")
    return _go(request, a)


def _published(request: Request, a: At, number: int) -> Proposal:
    p = one(request, a, number)
    if p.published_at is None:
        raise HTTPException(404)
    return p


@router.post("/{number:int}/step")
def step(request: Request, number: int, a: At = Depends(managed), form: Any = Depends(_form)):
    p = _published(request, a, number)
    to, note, version = str(form.get("step", "")), str(form.get("note", "")), str(form.get("version", ""))
    try:
        if to not in LABELS:
            raise ProposalError("There is no such step.")
        if to == NOT_NOW and not note.strip():
            raise ProposalError("Say why not now: those who asked for it read it.")
        before, after = (f"{s}/{v}" if s == "released" and v else s for s, v in ((p.step, p.release), (to, " ".join(version.split())[:80])))
        with act(request, a.user, "proposals.step", _target(p), reason=note[:300] if to == NOT_NOW else None, ask_why=False, account=p.author_id or None,
                 scope=a.shelf.scope, before=before, after=after):  # fmt: skip
            service.move(_host(request), p, to, by=a.user.id, note=note, version_=version)
    except REFUSED as e:
        return _item(request, a, p, status=400, error=_say(request, e), values={"step": to, "note": note, "version": version})
    _told(request, "Moved.")
    return _go(request, a, p.id)


def _numbers(text: str) -> list[int]:
    """Proposals as they are written in a field: "12, 40" or their addresses."""
    found = []
    for word in re.split(r"[\s,;]+", text.strip()):
        n = re.fullmatch(r"#?(\d{1,9})", word) or re.search(r"/(\d{1,9})/?(?:[?#].*)?$", word)
        if n:
            found.append(int(n.group(1)))
    return found[:20]


@router.post("/{number:int}/sort")
def sort(request: Request, number: int, a: At = Depends(managed), form: Any = Depends(_form)):
    """Its tags, and the proposals it has to do with."""
    p, db = one(request, a, number), _db(request)
    others = service.of_shelf(db, a.shelf, _numbers(str(form.get("links", ""))))
    try:
        with act(request, a.user, "proposals.sort", _target(p), ask_why=False, scope=a.shelf.scope):
            track.tag(db, KIND, a.shelf.key, p.id, [_number(t, 1, MOST) for t in form.getlist("tags")], most=module_state(request, "proposals")["tags_most"])
            track.link(db, KIND, p.id, others)
    except REFUSED as e:
        return _item(request, a, p, status=400, error=_say(request, e))
    _told(request, "Saved.")
    return _go(request, a, p.id)


@router.post("/{number:int}/join")
def join(request: Request, number: int, a: At = Depends(managed), form: Any = Depends(_form)):
    """The same as another: their supporters count together there, and one writes there. An empty field: on its own again."""
    p, db = _published(request, a, number), _db(request)
    was, asked = track.joined(db, KIND, [p.id]).get(p.id), str(form.get("into", "")).strip()
    try:
        if not asked:
            if was:
                with act(request, a.user, "proposals.part", _target(p), ask_why=False, scope=a.shelf.scope, before=was):
                    track.part(db, KIND, p.id)
                    talk.lock(db, p.topic_id, False)
        else:
            into = service.of_shelf(db, a.shelf, _numbers(asked)[:1], published=True)
            if not into:
                raise ProposalError("There is no such proposal here.")
            with act(request, a.user, "proposals.join", _target(p), ask_why=False, scope=a.shelf.scope, after=into[0]):
                track.join(db, KIND, p.id, into[0])
                talk.lock(db, p.topic_id)
    except REFUSED as e:
        return _item(request, a, p, status=400, error=_say(request, e))
    _told(request, "Saved.")
    return _go(request, a, p.id)


@router.post("/{number:int}/poll")
def poll(request: Request, number: int, a: At = Depends(managed), form: Any = Depends(_form)):
    p = _published(request, a, number)
    given = {k: str(form.get(k, "")) for k in ("poll_question", "poll_choices", "poll_ends")}
    try:
        with act(request, a.user, "proposals.poll", _target(p), ask_why=False, scope=a.shelf.scope):
            talk.ask(request, p.topic_id, *given.values())
    except REFUSED as e:
        return _item(request, a, p, status=400, error=_say(request, e), values=given)
    return _go(request, a, p.id, on="#talk")


@router.get("/tags")
def tags(request: Request, a: At = Depends(managed)):
    return _tags_page(request, a)


def _tags_page(request: Request, a: At, *, status: int = 200, error: str = "") -> Response:
    rows = [(t.id, track.titles(t)) for t in track.tags(_db(request), KIND, a.shelf.key)]
    return _page(request, "tags", a, status_code=status, error=error, rows=rows, languages=_languages(request))


def _languages(request: Request) -> list[str]:
    return _host(request).languages


@router.post("/tags")
def tags_saved(request: Request, a: At = Depends(managed), form: Any = Depends(_form)):
    rows = []
    for key in form.getlist("row")[:80]:
        names = {code: str(form.get(f"{key}-{code}", "")) for code in _languages(request)}
        rows.append((_number(key, 1, MOST) or None, names))
    try:
        with act(request, a.user, "proposals.tags", f"proposals.shelf:{a.shelf.key}", ask_why=False, scope=a.shelf.scope):
            track.save_tags(_db(request), KIND, a.shelf.key, rows)
    except REFUSED as e:
        return _tags_page(request, a, status=400, error=_say(request, e))
    _told(request, "Saved.")
    return _go(request, a, "tags")
