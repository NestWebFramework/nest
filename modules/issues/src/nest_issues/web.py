"""Members' reports (their pages), the pages' errors, the admin's panel, the keeper's API."""

from __future__ import annotations

import json
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from nest_auth import CurrentUser, act, changed, require, require_user
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import admin_url, bound, render, translator
from nest.host import module_state
from nest_issues import board, screenshots, service, shown, tokens
from nest_issues.models import ERROR_STATUSES, STATUSES
from nest_issues.service import IssueError

router = APIRouter()
feed = APIRouter()  # what another site is told of the reports shown, at <route>/_feed/v1, signed by it
keeper = APIRouter()  # the keeper's API, at <route>/_keeper/v1, to a bearer token
admin = APIRouter()  # the admin panel mounts it at <admin route>/issues
reader = require("issues.answer")
KEEPER = "keeper"  # who acts through the API, in the audit log (the name sent is only for the answers)


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "issues")


def _int(settings: Any, key: str, default: int) -> int:
    try:
        return int(settings.get(key) or default)
    except (TypeError, ValueError):
        return default


def _said(t: Any, e: IssueError) -> str:
    return t(e.message).format(**e.params) if e.params else t(e.message)


def _shots_on(state: dict[str, Any]) -> bool:
    return bool(state["settings"].get("screenshot", True)) and screenshots.available(
        state.get("storage")
    )


def _choice(state: dict[str, Any]) -> bool:
    """Whether the writers are asked who may see a report."""
    return bool(state["settings"].get("writer_choice"))


def _private(state: dict[str, Any]) -> frozenset[str]:
    return shown.private_kinds(state["settings"].get("private_kinds"))


def _never(state: dict[str, Any]) -> frozenset[str]:
    """The kinds that never go on the board, on a site that shows its reports by their writers' choice."""
    return _private(state) if _choice(state) or state["settings"].get("feed_to") else frozenset()


def _beyond(request: Request, state: dict[str, Any]) -> str:
    """The title of the other site told of the reports shown, while it may be: the writers are told so."""
    to = str(state["settings"].get("feed_to") or "").strip()
    return (request.app.state.nest.lookup("vouch.to", None) or {}).get(to, "") if to else ""


def _running(state: dict[str, Any]) -> dict[str, str]:
    """The application's version and its build (NEST_REVISION, baked into the image)."""
    out = {"version": str(state.get("version") or "")}
    if os.environ.get("NEST_REVISION"):
        out["revision"] = os.environ["NEST_REVISION"][:80]
    return {k: v for k, v in out.items() if v}


def _address(request: Request) -> str:
    return service.address_hash(
        request.app.state.nest.secret, request.client.host if request.client else ""
    )


# --- a member's reports --------------------------------------------------------------------


def _form(
    request: Request,
    *,
    error: str = "",
    values: dict[str, str] | None = None,
    status_code: int = 200,
    known: list[Any] | None = None,
):
    state = _state(request)
    settings = state["settings"]
    values = values or {}
    raw = values.get("context") if "context" in values else request.query_params.get("ctx", "")
    context = service.context_of(raw, _int(settings, "context_max", 8000))
    page = service.page_path(
        values.get("page") or request.query_params.get("pagina") or context.get("page")
    )
    return render(
        request,
        "issues/form.html",
        status_code=status_code,
        intro=str(settings.get("intro") or ""),
        kinds=service.kinds(settings.get("kinds")),
        categories=board.categories(settings.get("categories")),
        stamp=service.stamp(request.app.state.nest.secret),
        context=json.dumps(context, ensure_ascii=False) if context else "",
        context_keys=list(context)[:12],
        page=page,
        values=values,
        error=error,
        action=state["base"] + "/nou",
        base=state["base"],
        mine=state["base"] + "/",
        max_length=_int(settings, "max_length", 4000),
        screenshot=_shots_on(state),
        screenshot_mb=_int(settings, "screenshot_max_mb", 5),
        known=known or [],
        lang=_lang(request),
        title_of=board.title_of,
        choice=_choice(state),
        private_kinds=_private(state),
        beyond=_beyond(request, state),
    )


@router.get("/nou")
def form(request: Request, user: CurrentUser = Depends(require_user)):
    return _form(request)


@router.post("/nou")
async def send(
    request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    nest = request.app.state.nest
    state = _state(request)
    settings = state["settings"]
    t = translator(request)
    form = await request.form()
    values = {k: str(form.get(k, "")) for k in ("kind", "body", "context", "page", "category", "title", "who")}
    if str(form.get("website", "")):  # the honeypot: people cannot see it, robots fill it
        return RedirectResponse(state["base"] + "/", status_code=303)
    age = service.stamp_age(nest.secret, str(form.get("stamp", "")))
    if age is None or age < float(settings.get("min_seconds") or 0) or age > 86400:
        return _form(
            request,
            error=t("That was quick. Please send it again."),
            values=values,
            status_code=400,
        )
    shot = form.get("screenshot")
    has_shot = bool(getattr(shot, "filename", "")) and hasattr(shot, "read")
    prepared: tuple[bytes, str] | None = None
    max_length = _int(settings, "max_length", 4000)
    max_links = _int(settings, "max_links", 5)
    per_hour = _int(settings, "per_hour", 6)
    allowed = [k for k, _ in service.kinds(settings.get("kinds"))]
    share: bool | None = None  # (never asked)
    if _choice(state):  # only for a kind the form offers it with, whatever it sent
        share = values["who"] == "all" and values["kind"] in allowed and values["kind"] not in _private(state)
    try:
        if share:
            service.check_title(values["title"])
        if has_shot and not _shots_on(state):
            raise IssueError("This form takes no screenshot.")
        if str(form.get("anyway", "")) != "1":  # published ones like it: shown first, to vote on
            alike = await run_in_threadpool(board.similar, db, f"{values['title']} {values['body']}")
            if alike:
                return _form(request, values=values, known=alike)
        if has_shot:  # read last: what would refuse the report is looked at first
            service.check(values["body"], max_length=max_length, max_links=max_links)
            tries = int(settings.get("screenshot_tries") or 0)
            await run_in_threadpool(
                service.may_send_screenshot, db, user.id, _address(request), per_hour, tries
            )
            max_bytes = _int(settings, "screenshot_max_mb", 5) * 2**20
            data = await shot.read(max_bytes + 1)
            prepared = await run_in_threadpool(screenshots.prepare, data, max_bytes)
        context = service.context_of(values["context"], _int(settings, "context_max", 8000))
        context.pop("author_account", None)  # whom a report is about is said by a module, never by the page
        context.update(
            _running(state)
        )  # what runs, as the server knows it, over what the page said
        issue_id = await run_in_threadpool(
            lambda: service.add(
                db,
                kind=values["kind"],
                body=values["body"],
                context=context,
                page=values["page"],
                user_id=user.id,
                user_name=str(context.get("character") or user.label or ""),
                address=_address(request),
                allowed_kinds=allowed,
                title=values["title"] if _choice(state) else "",
                share=share,
                category=values["category"],
                allowed_categories=[k for k, _ in board.categories(settings.get("categories"))],
                max_length=max_length,
                max_links=max_links,
                per_hour=per_hour,
            )
        )
    except IssueError as e:
        return _form(request, error=_said(t, e), values=values, status_code=400)
    if prepared is not None:
        key = await run_in_threadpool(screenshots.store, state["storage"], issue_id, *prepared)
        await run_in_threadpool(_keep_shot, db, issue_id, key, prepared[1])
    await run_in_threadpool(
        service.forget_old,
        db,
        _int(settings, "keep_days", 365),
        _int(settings, "errors_keep_days", 90),
        state.get("storage"),
    )
    return RedirectResponse(f"{state['base']}/{issue_id}?trimis=1", status_code=303)


def _keep_shot(db: Any, issue_id: int, key: str, kind: str) -> None:
    from nest_issues.models import Issue  # noqa: PLC0415

    with db.session() as s, s.begin():
        row = s.get(Issue, issue_id)
        if row is not None:
            row.screenshot_key, row.screenshot_kind = key, kind


@router.get("/")
def mine(
    request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    state = _state(request)
    voted = request.app.state.nest.lookup("rating.voted_by", (user.id, "issues.issue:")) or {}
    ids = [int(k.rsplit(":", 1)[1]) for k in voted if k.rsplit(":", 1)[1].isdigit()]
    return render(
        request,
        "issues/mine.html",
        issues=service.mine(db, user.id),
        followed=board.listing(db, ids=ids) if ids else [],
        kinds=dict(service.kinds(state["settings"].get("kinds"))),
        base=state["base"],
    )


# --- the board: what the admins published -------------------------------------------------


def _lang(request: Request) -> str:
    return str(getattr(request.state, "language", "") or "ro")[:2]


def _board(request: Request, db: Any, *, proposals: bool | None, q: str = ""):
    state = _state(request)
    rows = board.listing(db, proposals=proposals, q=q)
    summaries = (
        request.app.state.nest.lookup("rating.summaries", [board.subject(r.id) for r in rows])
        if rows
        else {}
    )
    return render(
        request,
        "issues/board.html",
        groups=board.grouped(board.ordered(rows, summaries), board.categories(state["settings"].get("categories"))),
        searching=bool(q),
        proposals=proposals,
        q=q,
        lang=_lang(request),
        kinds=dict(service.kinds(state["settings"].get("kinds"))),
        base=state["base"],
        title_of=board.title_of,
    )


@router.get("/cunoscute")
def known(
    request: Request,
    q: str = "",
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    """The board: what the admins published, problems and proposals together, by category."""
    return _board(request, db, proposals=None, q=q[:80])  # problems and proposals together


@router.get("/propuneri")
def proposals(
    request: Request,
    q: str = "",
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    """The proposals, published by the admins."""
    return _board(request, db, proposals=True, q=q[:80])


@router.get("/p/{issue_id:int}")
def published(
    request: Request,
    issue_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    """One published: its title (a proposal's text too), status, the admins' answers to all,
    votes (the rating module) and replies (the comments module)."""
    row = board.one(db, issue_id)
    if row is None:
        raise HTTPException(404)
    state = _state(request)
    if row.user_id == user.id:
        service.seen_by_writer(db, issue_id)
    return render(
        request,
        "issues/published.html",
        r=row,
        subject=board.subject(row.id),
        answers=board.answers(db, issue_id),
        proposal=board.is_proposal(row.kind),
        text=row.body if board.shows_text(row) else "",
        lang=_lang(request),
        title=board.title_of(row, _lang(request)),
        kinds=dict(service.kinds(state["settings"].get("kinds"))),
        base=state["base"],
    )


def _own(db: Any, issue_id: int, user: CurrentUser) -> Any:
    row = service.one(db, issue_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404)  # another's report is not found, not forbidden
    return row


def _report_page(request: Request, row: Any, db: Any, *, error: str = "", status_code: int = 200):
    state = _state(request)
    return render(
        request,
        "issues/report.html",
        status_code=status_code,
        r=row,
        notes=service.notes(db, row.id, internal=False),
        kinds=dict(service.kinds(state["settings"].get("kinds"))),
        sent=request.query_params.get("trimis") == "1",
        error=error,
        base=state["base"],
        max_length=_int(state["settings"], "max_length", 4000),
        choice=_choice(state),
        beyond=_beyond(request, state),
        may_show=_choice(state) and row.kind not in _private(state) and not row.held,
    )


@router.get("/{issue_id:int}")
def report(
    request: Request,
    issue_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    row = _own(db, issue_id, user)
    service.seen_by_writer(db, issue_id)
    return _report_page(request, row, db)


@router.post("/{issue_id:int}")
async def add_more(
    request: Request,
    issue_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    row = _own(db, issue_id, user)
    form = await request.form()
    try:
        await run_in_threadpool(
            lambda: service.add_note(
                db,
                issue_id,
                str(form.get("body", "")),
                staff=False,
                name=row.user_name,
                max_length=_int(_state(request)["settings"], "max_length", 4000),
            )
        )
    except IssueError as e:
        return _report_page(request, row, db, error=_said(translator(request), e), status_code=400)
    return RedirectResponse(f"{_state(request)['base']}/{issue_id}", status_code=303)


@router.post("/{issue_id:int}/who")
async def who(
    request: Request, issue_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """Its writer lets the others see it, or makes it private again. The second is possible even where the
    choice is offered no more."""
    row = _own(db, issue_id, user)
    form = await request.form()
    share = str(form.get("who", "")) == "all"
    state = _state(request)
    if share and not _choice(state):
        raise HTTPException(404)
    try:
        await run_in_threadpool(
            lambda: shown.choose(db, issue_id, user.id, share=share, title=str(form.get("title", "")), private=_private(state))
        )
    except IssueError as e:
        return _report_page(request, row, db, error=_said(translator(request), e), status_code=400)
    return RedirectResponse(f"{state['base']}/{issue_id}", status_code=303)


@router.get("/v1/unread")
def unread(request: Request, db: Database = bound(Database)):
    user = getattr(request.state, "user", None)
    n = service.unread(db, user.id) if user is not None else 0
    return JSONResponse({"unread": n}, headers={"Cache-Control": "no-store"})


@router.post("/v1/errors")
async def page_error(request: Request, db: Database = bound(Database)):
    """A page's script error (window.onerror, an unhandled rejection), from its own script:
    the CSRF header proves it is this site's page. Limited per address; fields capped."""
    state = _state(request)
    if not state["limit"].allow(
        _address(request), _int(state["settings"], "client_errors_per_minute", 10)
    ):
        return Response(status_code=429)
    try:
        sent = await request.json()
    except (ValueError, RuntimeError):  # (a form, read already for its token)
        sent = None
    if not isinstance(sent, dict):
        return Response(status_code=400)
    stack = service.clean(sent.get("stack"))[:3000]
    frame = next(
        (ln.strip() for ln in stack.split("\n") if ln.strip().startswith("at ") or "@" in ln), ""
    )
    location = service.line(sent.get("source") or frame, 300)
    user = getattr(request.state, "user", None)
    sample = {
        "page": service.page_path(sent.get("page")),
        "stack": stack[:1500],
        "browser": service.line(request.headers.get("user-agent"), 200),
        "user": user.id if user is not None else None,
        "context": service.context_of(sent.get("context"), 1500),
    }
    await run_in_threadpool(
        lambda: service.record_error(
            db,
            source="client",
            kind=service.line(sent.get("kind") or "Error", 120),
            message=service.line(sent.get("message"), 500),
            location=_strip_origin(location, request),
            version=service.line(state.get("version") or sent.get("version"), 80),
            sample=sample,
        )
    )
    return Response(status_code=204)


def _strip_origin(text: str, request: Request) -> str:
    """A script's address without the site's own origin and its build's hash (one group for
    the same line across releases: play.3f2a1c.js:120 -> play.js)."""
    import re  # noqa: PLC0415

    text = text.replace(str(request.base_url).rstrip("/"), "")
    text = re.sub(r"\.[0-9a-f]{6,}\.js", ".js", text)
    return re.sub(r":\d+(:\d+)?\)?$", "", text)


# --- the admin's panel ---------------------------------------------------------------------


@admin.get("/")
def inbox(
    request: Request,
    status: str = "new",
    user: CurrentUser = Depends(reader),
    db: Database = bound(Database),
):
    status = status if status in STATUSES or status in ("all", "show") else "new"
    return render(
        request,
        "issues/admin.html",
        issues=shown.waiting(db) if status == "show" else service.listing(db, status),
        to_show=shown.how_many(db),
        counts=service.counts(db),
        error_counts=service.error_counts(db),
        status=status,
        kinds=dict(service.kinds(_state(request)["settings"].get("kinds"))),
        action=admin_url(request, "issues"),
    )


def _admin_page(request: Request, row: Any, db: Any, *, error: str = "", status_code: int = 200):
    return render(
        request,
        "issues/admin_report.html",
        status_code=status_code,
        r=row,
        context=json.dumps(service.loads(row.context, {}), ensure_ascii=False, indent=2),
        notes=service.notes(db, row.id),
        kinds=dict(service.kinds(_state(request)["settings"].get("kinds"))),
        statuses=STATUSES,
        categories=board.categories(_state(request)["settings"].get("categories")),
        waits=shown.waits(row),
        shows_text=board.shows_text(row),
        error=error,
        action=admin_url(request, "issues"),
    )


@admin.get("/{issue_id:int}")
def admin_report(
    request: Request,
    issue_id: int,
    user: CurrentUser = Depends(reader),
    db: Database = bound(Database),
):
    row = service.one(db, issue_id)
    if row is None:
        raise HTTPException(404)
    if row.status == "new":
        service.change(db, issue_id, status="seen")
        row = service.one(db, issue_id)
    return _admin_page(request, row, db)


def _on(request: Request, user: Any, row: Any, code: str, *, ask_why: bool | None = False, **more: Any) -> Any:
    """An act on a report, in the audit log, under its writer: a reason only where their words are deleted, shown
    to everyone or taken off the board; answers, notes and states need none. A report about what another member
    wrote (``author_account`` in its context, set by the module that made it) is judged by none of theirs."""
    about = service.loads(row.context, {}).get("author_account")
    judges = about if isinstance(about, int) and not isinstance(about, bool) and about > 0 else False
    return act(request, user, f"issues.{code}", f"issues.issue:{row.id}", account=row.user_id, ask_why=ask_why, judges=judges, **more)


def _state_changed(row: Any, sent: Any, statuses: tuple[str, ...]) -> tuple[str, str]:
    """What a form (or the keeper) changes of a report's or an error's state, as before and after."""
    of_report = hasattr(row, "duplicate_of")
    now = {"status": str(sent.get("status") or ""), "fixed_in": service.line(sent.get("fixed_in") or "", 80)}
    now = {k: v for k, v in now.items() if v and (k != "status" or v in statuses)}
    if now.get("status") == "duplicate" and of_report:
        now["duplicate_of"] = service.line(sent.get("duplicate_of") or "", 12)
    if of_report and service.line(sent.get("found_in") or "", 80):
        now["version"] = service.line(sent["found_in"], 80)
    if of_report and (now.get("status") or row.status) == "wontfix" and service.line(sent.get("reason") or "", 500):
        now["reason"] = service.line(sent["reason"], 500)
    if sent.get("github") is not None:
        now["github"] = service.line(sent.get("github"), 300)
    return changed({k: str(getattr(row, k) or "") for k in now}, now)


@admin.post("/{issue_id:int}")
async def admin_act(
    request: Request,
    issue_id: int,
    user: CurrentUser = Depends(reader),
    db: Database = bound(Database),
):
    form = await request.form()
    do = str(form.get("do", ""))
    back = RedirectResponse(f"{admin_url(request, 'issues')}/{issue_id}", status_code=303)
    r = await run_in_threadpool(service.one, db, issue_id)
    if r is None:
        raise HTTPException(404)
    if do == "delete":
        async with _on(request, user, r, "delete", ask_why=None, level="danger", before=r.kind, words=(r.body, "")):
            await run_in_threadpool(service.remove, db, issue_id, _state(request).get("storage"))
        return RedirectResponse(admin_url(request, "issues") + "/", status_code=303)
    never = _never(_state(request))
    if do in ("show", "keep"):  # its writer would let the others see it
        try:
            if do == "show":
                title = service.line(str(form.get("public_title", "")), 200)
                # (the title begins as its writer's: member's words in the log, erased with theirs)
                async with _on(request, user, r, "show", words=(r.title, title)):
                    await run_in_threadpool(
                        lambda: board.publish(db, issue_id, title, str(form.get("public_title_en", "")),
                                              str(form.get("category", "")), never=never, words=True)
                    )
            else:
                async with _on(request, user, r, "keep"):
                    await run_in_threadpool(lambda: shown.hold(db, issue_id, str(form.get("body", "")), user.label))
        except IssueError as e:
            row = service.one(db, issue_id)
            if row is None:
                raise HTTPException(404) from None
            return _admin_page(request, row, db, error=_said(translator(request), e), status_code=400)
        return back
    if do in ("publish", "unpublish", "answer_all"):
        try:
            if do == "publish":
                title = service.line(str(form.get("public_title", "")), 200)
                shows = board.is_proposal(r.kind) and r.share is None and not r.public  # its writer's text, to everyone
                async with _on(request, user, r, "publish", ask_why=None if shows else False, before=r.public_title, after=title):
                    await run_in_threadpool(
                        lambda: board.publish(
                            db,
                            issue_id,
                            title,
                            str(form.get("public_title_en", "")),
                            str(form.get("category", "")),
                            never=never,
                        )
                    )
            elif do == "unpublish":
                async with _on(request, user, r, "unpublish", ask_why=None, before=r.public_title):
                    await run_in_threadpool(board.unpublish, db, issue_id)
            else:
                async with _on(request, user, r, "answer_all"):
                    await run_in_threadpool(
                        lambda: board.answer_all(db, issue_id, str(form.get("body", "")), user.label)
                    )
        except IssueError as e:
            row = service.one(db, issue_id)
            if row is None:
                raise HTTPException(404) from None
            return _admin_page(
                request, row, db, error=_said(translator(request), e), status_code=400
            )
        return back
    if do in ("answer", "note"):
        try:
            async with _on(request, user, r, "reply" if do == "answer" else "note"):
                await run_in_threadpool(
                    lambda: service.add_note(
                        db,
                        issue_id,
                        str(form.get("body", "")),
                        staff=True,
                        name=user.label,
                        internal=do == "note",
                    )
                )
        except IssueError as e:
            row = service.one(db, issue_id)
            if row is None:
                raise HTTPException(404) from None
            return _admin_page(
                request, row, db, error=_said(translator(request), e), status_code=400
            )
        return back
    before, after = _state_changed(r, {"github": "", **form}, STATUSES)
    async with _on(request, user, r, "state", before=before, after=after):
        await run_in_threadpool(
            lambda: service.change(
                db,
                issue_id,
                status=str(form.get("status", "")),
                fixed_in=str(form.get("fixed_in", "")),
                duplicate_of=str(form.get("duplicate_of", "")),
                github=str(form.get("github", "")),
                reason=str(form.get("reason", "")),
                found_in=str(form.get("found_in", "")),
            )
        )
    return back


PRIVATE_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Content-Disposition": "inline",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _shot(request: Request, db: Any, issue_id: int) -> Response:
    row = service.one(db, issue_id)
    if row is None or row.screenshot_kind not in screenshots.TYPES:
        raise HTTPException(404)
    data = screenshots.read(_state(request).get("storage"), row.screenshot_key)
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type=row.screenshot_kind, headers=PRIVATE_HEADERS)


@admin.get("/{issue_id:int}/screenshot")
def admin_shot(
    request: Request,
    issue_id: int,
    user: CurrentUser = Depends(reader),
    db: Database = bound(Database),
):
    return _shot(request, db, issue_id)


@admin.get("/errors")
def admin_errors(
    request: Request,
    status: str = "open",
    user: CurrentUser = Depends(reader),
    db: Database = bound(Database),
):
    status = status if status in ERROR_STATUSES or status == "all" else "open"
    return render(
        request,
        "issues/admin_errors.html",
        to_show=shown.how_many(db),
        errors=service.errors(db, status),
        error_counts=service.error_counts(db),
        counts=service.counts(db),
        status=status,
        action=admin_url(request, "issues"),
        loads=service.loads,
    )


@admin.post("/errors/{error_id:int}")
async def admin_error_act(
    request: Request,
    error_id: int,
    user: CurrentUser = Depends(reader),
    db: Database = bound(Database),
):
    form = await request.form()
    e = await run_in_threadpool(service.error, db, error_id)
    if e is None:
        raise HTTPException(404)
    before, after = _state_changed(e, {**form, "github": None}, ERROR_STATUSES)
    async with act(request, user, "issues.error", f"issues.error:{e.id}", ask_why=False, before=before, after=after):
        await run_in_threadpool(
            lambda: service.change_error(
                db, error_id, status=str(form.get("status", "")), fixed_in=str(form.get("fixed_in", ""))
            )
        )
    return RedirectResponse(f"{admin_url(request, 'issues')}/errors", status_code=303)


# --- the keeper's API ----------------------------------------------------------------------


def _keeper_ok(request: Request) -> None:
    sent = request.headers.get("authorization", "")
    token = sent[7:].strip() if sent.lower().startswith("bearer ") else ""
    if not tokens.matches(token, str(_state(request)["settings"].get("keeper_token_hash") or "")):
        raise HTTPException(401, "a keeper token is needed")


def _reply(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


@keeper.get("/_keeper/v1/issues")
def keeper_issues(
    request: Request,
    since: str = "",
    _ok: None = Depends(_keeper_ok),
    db: Database = bound(Database),
):
    """Reports changed since a time (ISO), the oldest change first, with their notes."""
    return _reply(
        {"issues": _with_votes(request, service.changed_issues(db, service.since_of(since)))}
    )


@keeper.get("/_keeper/v1/errors")
def keeper_errors(
    request: Request,
    since: str = "",
    _ok: None = Depends(_keeper_ok),
    db: Database = bound(Database),
):
    return _reply({"errors": service.changed_errors(db, service.since_of(since))})


@keeper.get("/_keeper/v1/issues/{issue_id:int}/screenshot")
def keeper_shot(
    request: Request, issue_id: int, _ok: None = Depends(_keeper_ok), db: Database = bound(Database)
):
    return _shot(request, db, issue_id)


async def _sent(request: Request) -> dict[str, Any]:
    try:
        sent = await request.json()
    except (ValueError, RuntimeError):  # (a form, read already for its token)
        sent = None
    if not isinstance(sent, dict):
        raise HTTPException(400, "a JSON object")
    return sent


@keeper.post("/_keeper/v1/issues/{issue_id:int}")
async def keeper_issue_act(
    request: Request, issue_id: int, _ok: None = Depends(_keeper_ok), db: Database = bound(Database)
):
    """{answer?, note?, answer_all?, name?, status?, fixed_in?, duplicate_of?, github?,
    publish?: {title, title_en, category?, words?} | false, keep?, reason?, found_in?}: an answer the writer
    sees, an internal note, an answer to everyone on the board, a status, a GitHub issue linked, published
    (``words``: with its writer's text, whose yes it needs) or taken off the board, kept private though its
    writer would show it (the word they read), why it will not be changed, the version it was found in.
    The report as it is now."""
    sent = await _sent(request)
    name = service.line(sent.get("name") or "", 120)
    r = await run_in_threadpool(service.one, db, issue_id)
    if r is None:
        return _reply({"error": "No such report."}, 404)
    try:
        if isinstance(sent.get("publish"), dict):
            p = sent["publish"]
            title = service.line(str(p.get("title") or ""), 200)
            async with _on(request, KEEPER, r, "publish", before=r.public_title, after=title):
                await run_in_threadpool(
                    lambda: board.publish(
                        db,
                        issue_id,
                        title,
                        str(p.get("title_en") or ""),
                        str(p["category"]) if "category" in p else None,
                        never=_never(_state(request)),
                        words=p.get("words") is True,
                    )
                )
        elif str(sent.get("keep") or "").strip():
            async with _on(request, KEEPER, r, "keep"):
                await run_in_threadpool(lambda: shown.hold(db, issue_id, str(sent["keep"]), name))
        elif sent.get("publish") is False:
            async with _on(request, KEEPER, r, "unpublish", before=r.public_title):
                await run_in_threadpool(board.unpublish, db, issue_id)
        if str(sent.get("answer_all") or "").strip():
            async with _on(request, KEEPER, r, "answer_all"):
                await run_in_threadpool(
                    lambda: board.answer_all(db, issue_id, str(sent["answer_all"]), name)
                )
        for key, internal in (("answer", False), ("note", True)):
            if str(sent.get(key) or "").strip():
                async with _on(request, KEEPER, r, "note" if internal else "reply"):
                    await run_in_threadpool(
                        lambda k=key, i=internal: service.add_note(
                            db, issue_id, str(sent[k]), staff=True, name=name, internal=i
                        )
                    )
    except IssueError as e:
        return _reply({"error": e.message}, 400 if e.message != "No such report." else 404)
    before, after = _state_changed(r, sent, STATUSES)

    def change() -> bool:
        return service.change(
            db,
            issue_id,
            status=str(sent.get("status") or ""),
            fixed_in=str(sent.get("fixed_in") or ""),
            duplicate_of=sent.get("duplicate_of"),
            github=sent.get("github"),
            reason=str(sent.get("reason") or ""),
            found_in=sent.get("found_in"),
        )

    if before or after:
        async with _on(request, KEEPER, r, "state", before=before, after=after):
            found = await run_in_threadpool(change)
    else:  # (nothing of it changes; its time does, for the keeper's next reading)
        found = await run_in_threadpool(change)
    if not found:
        return _reply({"error": "No such report."}, 404)
    row = service.one(db, issue_id)
    return _reply(_with_votes(request, [service.issue_shown(row, service.notes(db, issue_id))])[0])


@keeper.post("/_keeper/v1/errors/{error_id:int}")
async def keeper_error_act(
    request: Request, error_id: int, _ok: None = Depends(_keeper_ok), db: Database = bound(Database)
):
    """{status?, fixed_in?, github?}: an error group's status, its GitHub issue."""
    sent = await _sent(request)
    e = await run_in_threadpool(service.error, db, error_id)
    if e is None:
        return _reply({"error": "No such error."}, 404)
    before, after = _state_changed(e, sent, ERROR_STATUSES)
    async with act(request, KEEPER, "issues.error", f"issues.error:{e.id}", ask_why=False, before=before, after=after):
        await run_in_threadpool(
            lambda: service.change_error(
                db,
                error_id,
                status=str(sent.get("status") or ""),
                fixed_in=str(sent.get("fixed_in") or ""),
                github=sent.get("github"),
            )
        )
    return _reply(service.error_shown(service.error(db, error_id)))


# --- another site's reading -----------------------------------------------------------------


@feed.get("/_feed/v1")
def feed_page(request: Request, after: str = "", db: Database = bound(Database)):
    """The reports shown to everyone, told to one other site alone (``feed_to``), whose server signs its
    asking (vouch); for anybody else there is nothing here."""
    state = _state(request)
    to = str(state["settings"].get("feed_to") or "").strip()
    nest = request.app.state.nest
    if not to or nest.lookup("vouch.caller", request) != to:
        raise HTTPException(404)  # (before anything is said of ``after``)
    start = int(after) if after.isdecimal() and len(after) < 10 else 0
    items, following = shown.page(db, after=start, language=nest.catalogs.default, private=_private(state))
    labels = {}
    for key, label in board.categories(state["settings"].get("categories")):
        labels[key] = {code: nest.catalogs.translator(code).scoped("issues")[0](label) for code in nest.site_languages}
    return _reply({"format": shown.FORMAT, "categories": labels, "issues": items, "next": following})


def _with_votes(request: Request, shown: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The published ones' votes (the rating module's summaries) added to what the keeper reads."""
    public = [x for x in shown if x.get("public")]
    found = (
        request.app.state.nest.lookup("rating.summaries", [board.subject(x["id"]) for x in public])
        if public
        else {}
    )
    for x in shown:
        got = (found or {}).get(board.subject(x["id"])) or {}
        x["votes"] = {
            "up": got.get("up", 0),
            "down": got.get("down", 0),
            "score": got.get("score", 0),
        }
    return shown


@keeper.get("/_keeper/v1/votes")
def keeper_votes(request: Request, _ok: None = Depends(_keeper_ok), db: Database = bound(Database)):
    """Every published one's votes now ({id: {up, down, score}}): votes do not change a report's
    time, so the keeper reads them apart."""
    rows = board.listing(db)
    found = (
        request.app.state.nest.lookup("rating.summaries", [board.subject(r.id) for r in rows])
        if rows
        else {}
    )
    out = {}
    for r in rows:
        got = (found or {}).get(board.subject(r.id)) or {}
        out[str(r.id)] = {
            "up": got.get("up", 0),
            "down": got.get("down", 0),
            "score": got.get("score", 0),
        }
    return _reply({"votes": out})


@keeper.get("/_keeper/v1/categories")
def keeper_categories(request: Request, _ok: None = Depends(_keeper_ok)):
    """The board's categories, as the site sets them ([[key, label], ...])."""
    settings = _state(request)["settings"]
    return _reply({"categories": [list(x) for x in board.categories(settings.get("categories"))]})
