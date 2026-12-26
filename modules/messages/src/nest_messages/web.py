"""Conversations over HTTP; new messages reach their participants over SSE."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from nest_auth import CurrentUser, act, find_person, known_as, require, require_user
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import bound, is_htmx, render, translator
from nest.host import module_state
from nest_messages import service
from nest_messages.service import MessageError

router = APIRouter()
# the admin panel mounts it at <admin route>/messages: reported messages, for the moderators only
# (the panel guards nothing by itself: a page without its own guard was open to anyone)
moderator = require("messages.judge")
admin = APIRouter(dependencies=[Depends(moderator)])


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "messages")


FOLDERS = ("inbox", "sent", "archived", "blocked")
# a dispatch's kinds, each its own folder (shown to whoever has had one): an application may send
# others, named by its words ("messages::<kind>" in its locale)
KINDS = {"official": "Official letters", "admin": "From the administration"}


def _names(nest: Any, db: Any, ids: list[int]) -> dict[int, str]:
    """Names as the application shows them now (people.label), else the accounts'."""
    return {uid: u.label for uid, u in known_as(nest, db, list(set(ids))).items()}


def _labels(request: Request, db: Any, ids: list[int]) -> dict[int, str]:
    return _names(request.app.state.nest, db, ids)


def _kinds(request: Request, db: Any, user_id: int, folder: str) -> list[dict[str, Any]]:
    """The dispatch folders this member has (and the one open), each with its unread count."""
    unread = service.unread_dispatches(db, user_id)
    kinds = set(service.dispatch_kinds(db, user_id)) | ({folder} if folder in KINDS else set())
    order = list(KINDS) + sorted(kinds - set(KINDS))
    return [{"kind": k, "label": KINDS.get(k, k), "unread": unread.get(k, 0)} for k in order if k in kinds]


@router.get("/")
def inbox(
    request: Request,
    archived: int = 0,
    folder: str = "inbox",
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    kinds = service.dispatch_kinds(db, user.id)
    folder = "archived" if archived else (folder if folder in FOLDERS or folder in kinds else "inbox")
    rows, blocks, sealed = [], [], []
    if folder == "blocked":
        blocks = service.blocked(db, user.id)
    elif folder in kinds:
        sealed = service.dispatches(db, user.id, folder)
    else:
        rows = service.inbox(db, user.id, archived=folder == "archived", sent=folder == "sent")
        if folder == "archived":
            sealed = service.dispatches(db, user.id, archived=True)
        elif folder == "sent":
            sealed = service.dispatches_sent(db, user.id)
    now = _labels(request, db, [uid for r in rows for uid in r.others if not (r.names or {}).get(uid)])
    names = {}  # each row's others, as they were when they joined, else as they are now
    groups = service.groups_by_conversation(db, [r.conversation.id for r in rows])
    for r in rows:
        names[r.conversation.id] = [(r.names or {}).get(uid) or now.get(uid) or "?" for uid in r.others]
    return render(
        request,
        "messages/inbox.html",
        fragment="rows",
        rows=rows,
        names=names,
        blocks=blocks,
        sealed=sealed,
        groups=groups,
        kinds=_kinds(request, db, user.id, folder),
        waiting=service.unread_talk(db, user.id),
        kind_labels=KINDS,
        me=user,
        folder=folder,
        archived=folder == "archived",
        base=_state(request)["base"],
    )


@router.get("/unread")
def unread(user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """How many conversations and dispatches wait unread (a game's badge)."""
    return JSONResponse({"unread": service.unread_count(db, user.id)})


def _answering(db: Any, dispatch_id: int, user_id: int) -> Any:
    """The dispatch one answers (its writer, as it named itself then): only a recipient's, and only
    where it takes answers."""
    row = service.dispatch_for(db, dispatch_id, user_id) if dispatch_id else None
    if row is None or row.delivery is None or not row.dispatch.reply_to or row.dispatch.reply_to == user_id:
        return None
    return row.dispatch


def _audiences(request: Request, user_id: int) -> list[dict[str, str]]:
    """What the application lets this member write to as a dispatch ("messages.audiences": a game's
    officer, to all of their place): [{key, label}]; none, only letters to people."""
    nest = request.app.state.nest
    if not nest.answered("messages.audiences"):
        return []
    found = nest.lookup("messages.audiences", user_id) or []
    return [{"key": str(a.get("key", "")), "label": str(a.get("label", ""))} for a in found if a.get("key")][:20]


@router.get("/new")
def new(request: Request, to: str = "", answer: int = 0, user: CurrentUser = Depends(require_user),
        db: Database = bound(Database)):
    answering = _answering(db, answer, user.id)
    subject = f"Re: {answering.subject}"[:200] if answering is not None and answering.subject else ""
    return render(
        request, "messages/new.html", values={"to": to, "subject": subject}, error=None, base=_state(request)["base"],
        search=request.app.state.nest.answered("people.search"), answering=answering,
        audiences=[] if answering is not None else _audiences(request, user.id),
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
    values = {k: str(form.get(k, "")) for k in ("to", "subject", "body", "as")}
    values["body"] = _body(request, values["body"])
    try:
        answer = int(str(form.get("answer", "") or 0))
    except ValueError:
        answer = 0
    answering = await run_in_threadpool(_answering, db, answer, user.id) if answer else None
    audiences = [] if answering is not None else await run_in_threadpool(_audiences, request, user.id)

    def again(error: str) -> Response:
        return render(
            request,
            "messages/new.html",
            values=values,
            error=error,
            base=state["base"],
            search=request.app.state.nest.answered("people.search"),
            answering=answering,
            audiences=audiences,
            status_code=400,
        )

    barred = _barred(request, user.id)
    if barred:  # the application says this member may not write (a game: one who cannot read)
        return again(barred)
    if values["as"]:  # a dispatch, as the application allows this member now (asked again: never the form's word)
        if values["as"] not in {a["key"] for a in audiences}:
            return again(t("You may not write to them as that."))
        if not values["subject"].strip() or not values["body"].strip():
            return again(t("A letter to many needs a subject and its words."))
        got = await run_in_threadpool(request.app.state.nest.lookup, "messages.audience_send",
                                      {"user": user.id, "key": values["as"], "body": values["body"]})
        if not isinstance(got, dict) or got.get("refused") or not got.get("recipients"):
            return again(str((got or {}).get("refused") or t("Nobody to send it to.")) if isinstance(got, dict) else t("Nobody to send it to."))
        try:
            d = await run_in_threadpool(
                send_dispatch, request.app.state.nest, str(got.get("kind") or "official"), user.id,
                {int(k): float(v or 0) for k, v in dict(got["recipients"]).items()}, values["subject"], values["body"],
                seal=str(got.get("seal") or ""), mark=str(got.get("mark") or ""), audience=str(got.get("audience") or ""),
                scope=str(got.get("scope") or ""), sender_name=str(got.get("sender_name") or ""), reply_to=user.id)
        except MessageError as e:
            return again(t(e.message, **e.params))
        return RedirectResponse(f"{state['base']}/d/{d.id}", status_code=303)
    if answer and answering is None:
        raise HTTPException(404)
    found = []
    if answering is not None:  # an answer to a dispatch: to whoever wrote it, by the server's record
        found = [int(answering.reply_to)]
    else:
        names = [n.strip() for n in values["to"].replace(";", ",").split(",") if n.strip()]
        if not names:
            return again(t("Say whom you are writing to."))
        if len(names) > state["max_recipients"]:
            return again(t("At most {n} people in one conversation.", n=state["max_recipients"]))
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
        group=service.groups_by_conversation(db, [c.id]).get(c.id),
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


def _module(nest: Any) -> dict[str, Any]:
    return nest.module_state.setdefault("messages", {})


def message_html(nest: Any, m: Any, viewer_id: int) -> str:
    names = {} if m.sender_name else _names(nest, nest.bindings.get("nest.db"), [m.sender_id])
    extra = {"editor_on": True} if nest.answered("editor.clean") else {}  # a live message: no page context
    return nest.render_block(
        "messages/conversation.html", "message", m=m, names=names, me_id=viewer_id,
        conversation={"id": m.conversation_id}, base=_module(nest).get("base", ""), now=service.utcnow(), **extra,
    )


def deliver_to(nest: Any, conversation_id: int, m: Any) -> None:
    """Push a new message to each participant's own channel, rendered for them; then tell the
    application ("messages.delivered": who wrote, to whom, about what: a game's notices)."""
    db = nest.bindings.get("nest.db")
    realtime = _module(nest).get("realtime")
    people = service.participants(db, conversation_id)
    blocked_by = set(service.blocked_by(db, m.sender_id, people))
    c = service.conversation(db, conversation_id, m.sender_id)
    nest.gather("messages.delivered", {
        "conversation": conversation_id, "sender": m.sender_id, "sender_name": m.sender_name,
        "subject": getattr(c, "subject", "") or "", "recipients": [u for u in people if u != m.sender_id and u not in blocked_by],
        "arrives_at": m.arrives_at})  # on the road (a courier): it reaches them then
    if realtime is None:
        return
    on_road = m.arrives_at is not None and m.arrives_at > service.utcnow()
    for uid in people:
        if on_road and uid != m.sender_id:
            continue  # not yet theirs to see: they find it when it arrives
        if uid in blocked_by:
            continue  # they take no more of this one's words
        channel = f"messages.user.{uid}"
        if not realtime.listening(channel):
            continue
        realtime.publish(channel, f"conversation-{conversation_id}", message_html(nest, m, uid))
        realtime.publish(channel, "inbox", str(service.unread_count(db, uid)))


def deliver(request: Request, conversation_id: int, m: Any) -> None:
    deliver_to(request.app.state.nest, conversation_id, m)


def clean(nest: Any, body: str) -> str:
    """What is written: cleaned by the editor's allow-list where the application has the editor and
    it is HTML, else kept as plain text (shown escaped)."""
    body = body or ""
    if nest.answered("editor.clean") and body.lstrip().startswith("<"):
        return nest.lookup("editor.clean", body) or ""
    return body


def _not_pairs(nest: Any) -> None:
    if _module(nest).get("pairs"):  # its pages would show them to nobody
        raise RuntimeError("messages: with the setting pairs there are no dispatches and no letters of the application's")


def send_letter(nest: Any, sender: int, recipients: list[int], subject: str, body: str) -> Any:
    """A letter sent by the application in a member's name (a game's scribe), as one from the page:
    their names kept, the courier's time, the live delivery and the notices. The conversation."""
    _not_pairs(nest)
    db = nest.bindings.get("nest.db")
    names = _names(nest, db, [sender, *recipients])
    try:
        delay = max(0.0, float(nest.lookup("messages.delay", {"sender": sender, "recipients": recipients}) or 0))
    except (TypeError, ValueError):
        delay = 0.0
    c, m = service.start(db, sender, recipients, subject, clean(nest, body), names, delay)
    deliver_to(nest, c.id, m)
    return c


def send_dispatch(nest: Any, kind: str, sender: int, recipients: dict[int, float] | list[int], subject: str, body: str,
                  *, notify: bool = True, **sealed: Any) -> Any:
    """A dispatch from the application (an office's letter to all of a place, the administration's
    word): written once, each recipient's copy; the unread count told live to those it reached at
    once; then "messages.delivered" with its kind and each one's arrival (a game's notices; ``notify``
    false: the application tells no phone). Its
    seal, audience, scope, sender_name and reply_to (``sealed``) are the caller's, checked there."""
    _not_pairs(nest)
    db = nest.bindings.get("nest.db")
    d = service.dispatch(db, kind, sender, recipients, subject, clean(nest, body), **sealed)
    delays = recipients if isinstance(recipients, dict) else dict.fromkeys(recipients, 0.0)
    now = service.utcnow()
    arrivals = {int(uid): service._arrival(now, float(v or 0)) for uid, v in delays.items()}
    nest.gather("messages.delivered", {
        "dispatch": d.id, "kind": d.kind, "sender": d.sender_id, "sender_name": d.sender_name, "seal": d.seal,
        "subject": d.subject, "recipients": list(arrivals), "arrivals": arrivals, "notify": bool(notify)})
    realtime = _module(nest).get("realtime")
    if realtime is not None:
        for uid, at in arrivals.items():
            channel = f"messages.user.{uid}"
            if at is None and realtime.listening(channel):
                realtime.publish(channel, "inbox", str(service.unread_count(db, uid)))
    return d


@router.get("/d/{dispatch_id:int}")
def dispatch_page(request: Request, dispatch_id: int, user: CurrentUser = Depends(require_user),
                  db: Database = bound(Database)):
    row = service.dispatch_for(db, dispatch_id, user.id)
    if row is None:
        raise HTTPException(404)
    if row.delivery is not None:
        service.dispatch_read(db, dispatch_id, user.id)
    reads = service.dispatch_reads(db, dispatch_id) if row.delivery is None else None
    return render(
        request, "messages/dispatch.html", d=row.dispatch, mine=row.delivery, reads=reads,
        kind_label=KINDS.get(row.dispatch.kind, row.dispatch.kind), base=_state(request)["base"], me_id=user.id,
    )


@router.post("/d/{dispatch_id:int}/report")
async def dispatch_report(request: Request, dispatch_id: int, user: CurrentUser = Depends(require_user),
                          db: Database = bound(Database)):
    form = await request.form()
    ok = await run_in_threadpool(service.report_dispatch, db, dispatch_id, user.id, str(form.get("reason", "")))
    if not ok:
        raise HTTPException(404)
    return RedirectResponse(f"{_state(request)['base']}/d/{dispatch_id}?reported=1", status_code=303)


@router.post("/d/{dispatch_id:int}/archive")
async def dispatch_archive(request: Request, dispatch_id: int, user: CurrentUser = Depends(require_user),
                           db: Database = bound(Database)):
    form = await request.form()
    on = str(form.get("on", "1")) != "0"
    row = await run_in_threadpool(service.dispatch_for, db, dispatch_id, user.id)
    if row is None or row.delivery is None:
        raise HTTPException(404)
    await run_in_threadpool(service.dispatch_archive, db, dispatch_id, user.id, on)
    folder = row.dispatch.kind if on else "archived"
    return RedirectResponse(f"{_state(request)['base']}/?folder={folder}", status_code=303)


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


@router.post("/{conversation_id:int}/delete")
def delete(request: Request, conversation_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A conversation gone from one's own lists (a new word in it brings it back)."""
    if not service.delete_conversation(db, conversation_id, user.id):
        raise HTTPException(404)
    return RedirectResponse(f"{_state(request)['base']}/", status_code=303)


@router.post("/d/{dispatch_id:int}/delete")
def dispatch_delete(request: Request, dispatch_id: int, user: CurrentUser = Depends(require_user),
                    db: Database = bound(Database)):
    row = service.dispatch_for(db, dispatch_id, user.id)
    if row is None or row.delivery is None or not service.delete_dispatch(db, dispatch_id, user.id):
        raise HTTPException(404)
    return RedirectResponse(f"{_state(request)['base']}/?folder={row.dispatch.kind}", status_code=303)


@router.post("/bulk")
async def bulk(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """Several at once, ticked in a folder: deleted or put aside (only one's own: the others' are left alone)."""
    form = await request.form()
    what = str(form.get("do", ""))
    if what not in ("delete", "archive"):
        raise HTTPException(400)

    def ids(key: str) -> list[int]:
        out = []
        for v in form.getlist(key)[:200]:
            try:
                out.append(int(str(v)))
            except ValueError:
                continue
        return out

    def run() -> None:
        for cid in ids("c"):
            if what == "delete":
                service.delete_conversation(db, cid, user.id)
            elif service.conversation(db, cid, user.id) is not None:
                service.archive(db, cid, user.id)
        for did in ids("d"):
            if service.dispatch_for(db, did, user.id) is None:
                continue
            if what == "delete":
                service.delete_dispatch(db, did, user.id)
            else:
                service.dispatch_archive(db, did, user.id, True)

    await run_in_threadpool(run)
    if is_htmx(request):  # the folder's list again, in place (one stays where one was)
        folder = str(form.get("folder", "") or "inbox")
        return await run_in_threadpool(inbox, request, 0, folder, user, db)
    back = str(form.get("back", "")) or f"{_state(request)['base']}/"
    return RedirectResponse(back if back.startswith("/") else "/", status_code=303)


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
        sealed=service.dispatch_reports(db, resolved=bool(judged)),
        judged=bool(judged),
        action=str(request.url.path).rstrip("/"),
    )


def _judging(request: Request, user: CurrentUser, form: Any, hide: bool, target: str, letter: Any, said: str) -> Any:
    """A reported letter hidden or kept, in the audit log: its text only when hidden, under its writer."""
    return act(request, user, "messages.hide" if hide else "messages.keep", target, account=letter.sender_id, judges=True,
               judged=str(form.get("judged") or ""), before="hidden" if letter.hidden else "shown",
               after="hidden" if hide else "shown", words=(said, "") if hide else None)


@admin.post("/d/{dispatch_id:int}")
async def judge_dispatch(request: Request, dispatch_id: int, user: CurrentUser = Depends(moderator),
                         db: Database = bound(Database)):
    form = await request.form()
    d = await run_in_threadpool(service.reported_dispatch, db, dispatch_id)
    if d is None:
        raise HTTPException(404)  # nobody reported it
    hide = str(form.get("do")) == "hide"
    async with _judging(request, user, form, hide, f"messages.dispatch:{d.id}", d, f"{d.subject}\n\n{d.body}"):
        await run_in_threadpool(service.judge_dispatch, db, dispatch_id, hide=hide)
    return RedirectResponse(str(request.url.path).rsplit("/", 2)[0] + "/", status_code=303)


@admin.post("/{message_id:int}")
async def judge(request: Request, message_id: int, user: CurrentUser = Depends(moderator),
                db: Database = bound(Database)):
    form = await request.form()
    m = await run_in_threadpool(service.reported, db, message_id)
    if m is None:
        raise HTTPException(404)  # nobody reported it
    hide = str(form.get("do")) == "hide"
    async with _judging(request, user, form, hide, f"messages.message:{m.id}", m, m.body):
        await run_in_threadpool(service.judge, db, message_id, hide=hide)
    return RedirectResponse(str(request.url.path).rsplit("/", 1)[0] + "/", status_code=303)
