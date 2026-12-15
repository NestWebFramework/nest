"""Conversations over HTTP; new messages reach their participants over SSE."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from nest_auth import CurrentUser, find_person, known_as, require_role, require_user
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import bound, is_htmx, render, translator
from nest.host import module_state
from nest_messages import service
from nest_messages.service import MessageError

router = APIRouter()
# the admin panel mounts it at <admin route>/messages: reported messages, for the moderators only
# (the panel guards nothing by itself: a page without its own guard was open to anyone)
admin = APIRouter(dependencies=[Depends(require_role("moderator"))])


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "messages")


FOLDERS = ("inbox", "sent", "archived", "blocked")


def _labels(request: Request, db: Any, ids: list[int]) -> dict[int, str]:
    """Names as the application shows them now (people.label), else the accounts'."""
    return {uid: u.label for uid, u in known_as(request.app.state.nest, db, list(set(ids))).items()}


@router.get("/")
def inbox(
    request: Request,
    archived: int = 0,
    folder: str = "inbox",
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    folder = "archived" if archived else (folder if folder in FOLDERS else "inbox")
    rows, blocks = [], []
    if folder == "blocked":
        blocks = service.blocked(db, user.id)
    else:
        rows = service.inbox(db, user.id, archived=folder == "archived", sent=folder == "sent")
    now = _labels(request, db, [uid for r in rows for uid in r.others if not (r.names or {}).get(uid)])
    names = {}  # each row's others, as they were when they joined, else as they are now
    for r in rows:
        names[r.conversation.id] = [(r.names or {}).get(uid) or now.get(uid) or "?" for uid in r.others]
    return render(
        request,
        "messages/inbox.html",
        fragment="rows",
        rows=rows,
        names=names,
        blocks=blocks,
        me=user,
        folder=folder,
        archived=folder == "archived",
        base=_state(request)["base"],
    )


@router.get("/new")
def new(request: Request, to: str = "", user: CurrentUser = Depends(require_user)):
    return render(
        request, "messages/new.html", values={"to": to}, error=None, base=_state(request)["base"],
        search=request.app.state.nest.answered("people.search"),
    )


@router.get("/people")
def people(request: Request, q: str = "", user: CurrentUser = Depends(require_user)):
    """Whom one may write to, by the first letters of their name (people.search, when the
    application answers it): [{name, note, picture}], for the "To" field's choices."""
    nest = request.app.state.nest
    q = (q or "").strip()
    if len(q) < 2 or not nest.answered("people.search"):
        return JSONResponse([])
    found = nest.lookup("people.search", {"q": q[:60], "user": user.id, "limit": 8}) or []
    return JSONResponse([
        {"name": str(p.get("name", "")), "note": str(p.get("note", "")), "picture": str(p.get("picture", ""))}
        for p in found if p.get("name")
    ][:8])


def _body(request: Request, body: str) -> str:
    """What a member wrote: cleaned by the editor's allow-list when the application has the editor
    (it sends HTML), else kept as plain text."""
    nest = request.app.state.nest
    if nest.answered("editor.clean") and body.lstrip().startswith("<"):
        return nest.lookup("editor.clean", body) or ""
    return body


def _delay(request: Request, sender: int, recipients: list[int]) -> float:
    """How long a message takes to reach the others (the application's "messages.delay": a game's
    courier); none answered, at once."""
    try:
        return max(0.0, float(request.app.state.nest.lookup("messages.delay", {"sender": sender, "recipients": recipients}) or 0))
    except (TypeError, ValueError):
        return 0.0


def _barred(request: Request, uid: int) -> str | None:
    """Why the application bars this member from writing (messages.may_write), or None."""
    nest = request.app.state.nest
    if not nest.answered("messages.may_write"):
        return None
    return nest.lookup("messages.may_write", uid) or None


@router.post("/new")
async def create(
    request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    state = _state(request)
    t = translator(request)
    form = await request.form()
    values = {k: str(form.get(k, "")) for k in ("to", "subject", "body")}
    values["body"] = _body(request, values["body"])

    def again(error: str) -> Response:
        return render(
            request,
            "messages/new.html",
            values=values,
            error=error,
            base=state["base"],
            search=request.app.state.nest.answered("people.search"),
            status_code=400,
        )

    barred = _barred(request, user.id)
    if barred:  # the application says this member may not write (a game: one who cannot read)
        return again(barred)
    names = [n.strip() for n in values["to"].replace(";", ",").split(",") if n.strip()]
    if not names:
        return again(t("Say whom you are writing to."))
    if len(names) > state["max_recipients"]:
        return again(t("At most {n} people in one conversation.", n=state["max_recipients"]))
    found = []
    for name in names:
        member = await run_in_threadpool(find_person, request.app.state.nest, db, name)
        if member is None:
            return again(t("Nobody here is called “{name}”.", name=name))
        found.append(member.id)
    if await run_in_threadpool(service.sent_recently, db, user.id) >= state["per_hour"]:
        return again(t("You have sent many messages this hour; try again later."))
    names = await run_in_threadpool(_labels, request, db, [user.id, *found])
    delay = await run_in_threadpool(_delay, request, user.id, found)
    try:
        c, m = await run_in_threadpool(
            service.start, db, user.id, found, values["subject"], values["body"], names, delay
        )
    except MessageError as e:
        return again(t(e.message, **e.params))
    await run_in_threadpool(deliver, request, c.id, m)
    return RedirectResponse(f"{state['base']}/{c.id}", status_code=303)


@router.get("/{conversation_id:int}")
def conversation(
    request: Request,
    conversation_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    c = service.conversation(db, conversation_id, user.id)
    if c is None:
        raise HTTPException(404)
    rows = service.messages(db, c.id, viewer_id=user.id)
    kept = service.names(db, c.id)
    now = _labels(request, db, [uid for uid, n in kept.items() if not n] + [m.sender_id for m in rows if not m.sender_name])
    names = {uid: n or now.get(uid) or "?" for uid, n in kept.items()}
    blocked = {b.blocked_id for b in service.blocked(db, user.id)}
    service.mark_read(db, c.id, user.id)
    return render(
        request,
        "messages/conversation.html",
        conversation=c,
        messages=rows,
        names=names,
        people=list(kept),
        blocked=blocked,
        now=service.utcnow(),
        me=user,
        me_id=user.id,
        base=_state(request)["base"],
        error=None,
        body="",
    )


def message_html(request: Request, m: Any, viewer_id: int) -> str:
    nest = request.app.state.nest
    names = {} if m.sender_name else _labels(request, nest.bindings.get("nest.db"), [m.sender_id])
    extra = {"editor_on": True} if nest.answered("editor.clean") else {}  # a live message: no page context
    return nest.render_block(
        "messages/conversation.html", "message", m=m, names=names, me_id=viewer_id,
        conversation={"id": m.conversation_id}, base=_state(request)["base"], now=service.utcnow(), **extra,
    )


def deliver(request: Request, conversation_id: int, m: Any) -> None:
    """Push a new message to each participant's own channel, rendered for them; then tell the
    application ("messages.delivered": who wrote, to whom, about what: a game's notices)."""
    db = request.app.state.nest.bindings.get("nest.db")
    realtime = _state(request)["realtime"]
    people = service.participants(db, conversation_id)
    blocked_by = {uid for uid in people if uid != m.sender_id and m.sender_id in {b.blocked_id for b in service.blocked(db, uid)}}
    c = service.conversation(db, conversation_id, m.sender_id)
    request.app.state.nest.gather("messages.delivered", {
        "conversation": conversation_id, "sender": m.sender_id, "sender_name": m.sender_name,
        "subject": getattr(c, "subject", "") or "", "recipients": [u for u in people if u != m.sender_id and u not in blocked_by],
        "arrives_at": m.arrives_at})  # on the road (a courier): it reaches them then
    on_road = m.arrives_at is not None and m.arrives_at > service.utcnow()
    for uid in people:
        if on_road and uid != m.sender_id:
            continue  # not yet theirs to see: they find it when it arrives
        if uid != m.sender_id and m.sender_id in {b.blocked_id for b in service.blocked(db, uid)}:
            continue  # they take no more of this one's words
        channel = f"messages.user.{uid}"
        if not realtime.listening(channel):
            continue
        realtime.publish(channel, f"conversation-{conversation_id}", message_html(request, m, uid))
        realtime.publish(channel, "inbox", str(service.unread_count(db, uid)))


@router.post("/{conversation_id:int}/reply")
async def reply(
    request: Request,
    conversation_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    state = _state(request)
    form = await request.form()
    body = _body(request, str(form.get("body", "")))
    c = await run_in_threadpool(service.conversation, db, conversation_id, user.id)
    if c is None:
        raise HTTPException(404)
    error = None
    try:
        barred = _barred(request, user.id)
        if barred:
            raise MessageError(barred)
        if await run_in_threadpool(service.sent_recently, db, user.id) >= state["per_hour"]:
            raise MessageError("You have sent many messages this hour; try again later.")
        name = (await run_in_threadpool(_labels, request, db, [user.id])).get(user.id, "")
        others = [u for u in await run_in_threadpool(service.participants, db, conversation_id) if u != user.id]
        delay = await run_in_threadpool(_delay, request, user.id, others)
        m = await run_in_threadpool(service.reply, db, conversation_id, user.id, body, name, delay)
        await run_in_threadpool(deliver, request, conversation_id, m)
        body = ""
    except MessageError as e:
        error = translator(request)(e.message, **e.params)
    if is_htmx(request):
        return render(
            request,
            "messages/conversation.html",
            fragment="reply",
            conversation=c,
            base=state["base"],
            error=error,
            body=body,
        )
    if error:
        raise HTTPException(400, error)
    return RedirectResponse(f"{state['base']}/{conversation_id}", status_code=303)


@router.post("/{conversation_id:int}/archive")
def archive(
    request: Request,
    conversation_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    service.archive(db, conversation_id, user.id)
    return RedirectResponse(f"{_state(request)['base']}/", status_code=303)


@router.post("/block")
async def block(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """Take no more messages from a member (``on=0``: take them again); back where one was."""
    form = await request.form()
    try:
        other = int(str(form.get("user", "")))
    except ValueError:
        raise HTTPException(400) from None
    on = str(form.get("on", "1")) != "0"
    name = ""
    if on:  # as the application names them now, else as the conversations kept them
        name = (await run_in_threadpool(_labels, request, db, [other])).get(other, "")
        if not name or name == "?":
            name = await run_in_threadpool(service.kept_name, db, user.id, other)
    await run_in_threadpool(service.block, db, user.id, other, on, name)
    back = str(form.get("back", "")) or f"{_state(request)['base']}/?folder=blocked"
    return RedirectResponse(back if back.startswith("/") else "/", status_code=303)


@router.post("/{conversation_id:int}/report/{message_id:int}")
async def report(
    request: Request,
    conversation_id: int,
    message_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    form = await request.form()
    ok = await run_in_threadpool(service.report, db, message_id, user.id, str(form.get("reason", "")))
    if not ok:
        raise HTTPException(404)
    return RedirectResponse(f"{_state(request)['base']}/{conversation_id}?reported=1", status_code=303)


@admin.get("/")
def reports(request: Request, judged: int = 0, db: Database = bound(Database)):
    return render(
        request,
        "messages/reports.html",
        rows=service.reports(db, resolved=bool(judged)),
        judged=bool(judged),
        action=str(request.url.path).rstrip("/"),
    )


@admin.post("/{message_id:int}")
async def judge(request: Request, message_id: int, db: Database = bound(Database)):
    form = await request.form()
    service.judge(db, message_id, hide=str(form.get("do")) == "hide")
    return RedirectResponse(str(request.url.path).rsplit("/", 1)[0] + "/", status_code=303)
