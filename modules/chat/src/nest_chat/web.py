"""The site's rooms over HTTP (JSON for scripts, a page for browsers); a message's own page, where all that may be
done about it is a plain form (when the settings let anything be done); the moderators' reports and timed mutes (from a message's menu, as JSON, or from the admin panel's page)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from nest_auth import (
    ActRefused,
    CurrentUser,
    act,
    check_anothers,
    check_stop,
    current_user,
    may_act_on,
    require,
    require_user,
)
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import admin_url, bound, render, translator
from nest.host import module_state
from nest_chat import acts, service, view
from nest_chat.models import ChatMessage
from nest_chat.policy import access, judges, policy_for
from nest_chat.service import ChatError

router = APIRouter()
admin = APIRouter()  # the admin panel mounts it at <admin route>/chat
moderator = require("chat.moderate")  # the panel lists its page by role; its routes say it too
SIGN_WORDS = {"like": "I like it", "thanks": "Thank you", "laugh": "It made me laugh", "bravo": "Bravo", "wonder": "It surprises me"}


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "chat")


def _room(request: Request, room: str):
    a = access(request, room)
    if a is None:
        raise HTTPException(404)
    return a


@router.get("/{room}/messages")
def messages(
    request: Request,
    room: str,
    before: int = 0,
    around: int = 0,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    a, limits = _room(request, room), _state(request)["limits"]()
    if around and limits.lively:  # a message no longer on the page, with what was said about it
        found = view.around(db, room, around, limit=limits.history, user_id=user.id)
        if found is None:
            raise HTTPException(404)
        shown = found["messages"]
    else:
        around, shown = 0, service.history(db, room, before=before or None, limit=limits.history, user_id=user.id)
    if a.members and shown:
        service.read(db, room, a.speaker, shown[-1]["id"])
    if limits.lively:
        shown = view.lines(db, shown, user_id=user.id, limits=limits, write=a.write)
    return {
        "room": room,
        "title": a.title,
        "me": {"speaker": a.speaker, "name": a.name},
        "write": a.write,
        "messages": shown,
        # whom the reader blocked: a script leaves out what they say live in a room
        "blocked": sorted(service.blocked(db, user.id)),
        **({"signs": list(limits.signs)} if limits.signs else {}),
        **({"older": found["older"], "newer": found["newer"]} if around else {}),
    }


@router.post("/block")
def block(
    request: Request,
    speaker: str = Body(..., embed=True),
    on: bool = Body(True, embed=True),
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    service.block(db, user.id, speaker[:80], on)
    # another module that shows the rooms live leaves them out at once
    request.app.state.nest.gather(
        "chat.blocked", {"user_id": user.id, "speaker": speaker[:80], "on": on}
    )
    return {"speaker": speaker, "blocked": on}


@router.post("/report/{message_id:int}")
def report(
    request: Request,
    message_id: int,
    reason: str = Body("", embed=True),
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    room = service.room_of(db, message_id) if 0 < message_id <= service.MOST else None
    # (a room no policy speaks for is its application's, which has a road of its own)
    if room is None or (policy_for(room) is not None and access(request, room) is None):
        raise HTTPException(404)
    if not service.report(db, message_id, user.id, reason):
        raise HTTPException(404)
    return {"reported": message_id}


@router.post("/mute/{message_id:int}")
def mute(
    request: Request,
    message_id: int,
    hours: int = Body(..., embed=True),
    reason: str = Body("", embed=True),
    user: CurrentUser = Depends(moderator),
    db: Database = bound(Database),
):
    """From a message's menu: its writer kept from writing for one of the choices (hours)."""
    try:
        who, until = mute_author(request, db, message_id, hours, user, reason)
    except ActRefused as e:
        raise _told(request, e) from None
    return {"muted": who, **service.told(until, _state(request)["limits"]().timezone)}


@router.post("/unmute/{user_id:int}")
def unmute(
    request: Request,
    user_id: int,
    reason: str = Body("", embed=True),
    user: CurrentUser = Depends(moderator),
    db: Database = bound(Database),
):
    try:
        lift_mute(request, db, user_id, user, reason)
    except ActRefused as e:
        raise _told(request, e) from None
    return {"unmuted": user_id}


def _told(request: Request, e: ActRefused) -> HTTPException:
    """A script told in its reader's language that a reason is wanted, or that the log cannot be written."""
    return HTTPException(e.status_code, translator(request)(e.message, **e.params))


def lift_mute(request: Request, db: Any, who: int, by: CurrentUser, reason: str = "", *, scope: str = "") -> None:
    """A member may write again (``scope``: in that part of the site). The caller has asked whether ``by`` may."""
    _may_act_on(request, db, who, by, scope)
    with act(request, by, "chat.unmute", f"account:{who}", reason=reason, judges=True, scope=scope):
        check_anothers(request.app.state.nest, db, by, service.muted_by(db, who, scope), scope)
        service.unmute(db, who, scope)


def _may_act_on(request: Request, db: Any, who: int, by: CurrentUser, scope: str = "") -> None:
    """403, said plainly, when the account holds a role, everywhere or in a scope, the moderator does
    not (an administrator's, say): none mutes it, nor lifts its mute. An account gone has none."""
    if not may_act_on(request.app.state.nest, db, by, who, scope):
        raise HTTPException(
            403, translator(request)("This account holds a role you do not have: only an administrator may act on it.")
        )


def mute_author(
    request: Request, db: Any, message_id: int, hours: int, by: CurrentUser, reason: str = "", *, scope: str = ""
) -> tuple[int, datetime]:
    """Mute the writer of a message: (their account, until when); ``scope``: in that part of the site alone. 400 for hours not among the
    choices or one's own message, 403 for a writer holding a role the moderator does not, 404 for
    no message (or none behind it)."""
    if hours not in _state(request)["mute_hours"]():
        raise HTTPException(400, "not one of the mutes offered")
    room, who = service.room_of(db, message_id), service.author(db, message_id)
    if room is None or who is None or not judges(request, room):
        raise HTTPException(404)
    if who == by.id:
        raise HTTPException(400, "not one's own")
    _may_act_on(request, db, who, by, scope)
    nest, written = request.app.state.nest, service.said_at(db, message_id)
    with act(request, by, "chat.mute", f"account:{who}", reason=reason, after=hours, judges=True, scope=scope) as a:
        check_anothers(nest, db, by, service.muted_by(db, who, scope), scope)
        check_stop(nest, db, by, who, hours, scope, written=written, act_id=a.id)
        return who, service.mute(db, who, hours, by=by.id, reason=reason, scope=scope)


@router.post("/{room}")
async def post(
    request: Request,
    room: str,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    a = _room(request, room)
    if not a.write:
        raise HTTPException(403)
    t = translator(request)
    limits = _state(request)["limits"]()
    keep_days = getattr(policy_for(room), "keep_days", None)
    if keep_days is not None:  # these rooms keep their messages longer, or less
        limits = replace(limits, keep_days=keep_days(request, room))
    form, sent = await _sent(request)
    body, answered = str(sent.get("body", "")), _number(sent.get("reply_to")) if limits.replies else 0
    try:
        m = await run_in_threadpool(
            service.say,
            db,
            room,
            a.speaker,
            a.name,
            body,
            user_id=user.id,
            members=a.members,
            limits=limits,
            reply_to=answered or None,
        )
    except ChatError as e:
        if form is not None and limits.lively:  # (nothing of what was typed is lost)
            return await run_in_threadpool(_page, request, db, room, a, user, limits, e, body, 0 if e.code == "no_original" else answered)
        if form is not None:
            until = f"&until={quote(str(e.params.get('until', '')))}" if e.code == "muted" else ""
            return RedirectResponse(
                f"{_state(request)['base']}/{room}?error={e.code}{until}", status_code=303
            )
        raise HTTPException(400, t(e.key, **e.params)) from None
    refused = await run_in_threadpool(_refused_by, db, room, a.speaker, a.members)
    deliver(request, room, m, a.members, refused)
    await run_in_threadpool(request.app.state.nest.gather, "chat.said", m)  # who else shows the room
    if form is not None:
        return RedirectResponse(f"{_state(request)['base']}/{room}", status_code=303)
    return m


def _refused_by(db: Any, room: str, speaker: str, members: Any) -> set[str]:
    """Which of a talk's members blocked the speaker (as the room's policy knows their accounts)."""
    account = getattr(policy_for(room), "account", None)
    if account is None:
        return set()
    accounts = {who: account(who) for who, _name in members if who != speaker}
    found = set(service.blocked_by(db, speaker, [i for i in accounts.values() if i is not None]))
    return {who for who, i in accounts.items() if i in found}


def deliver(
    request: Request,
    room: str,
    m: dict[str, Any],
    members: Any = (),
    refused: set[str] | frozenset[str] = frozenset(),
) -> None:
    """To whoever has the room open (chat.room.<key>), and to a talk's two (chat.inbox.<speaker>);
    a talk one of whom blocked the speaker (``refused``) reaches the others' inboxes only."""
    rt = _state(request)["realtime"]
    data = json.dumps(m)
    if not refused:
        rt.publish(f"chat.room.{room}", "chat", data)
    for who, _name in members:
        if who not in refused:
            rt.publish(f"chat.inbox.{who}", "chat", data)


@router.get("/{room}")
def page(
    request: Request,
    room: str,
    error: str = "",
    until: str = "",
    reply: int = 0,
    around: int = 0,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    """``reply``: the message the writing box answers; ``around``: the room opened there, not at its end."""
    a, limits = _room(request, room), _state(request)["limits"]()
    if limits.lively:
        return _page(request, db, room, a, user, limits, reply=reply, around=around)
    shown = service.history(db, room, limit=limits.history, user_id=user.id)
    return render(
        request,
        "chat/room.html",
        room=room,
        access=a,
        messages=shown,
        error=error,
        until=until[:40],
        max_length=limits.max_length,
        base=_state(request)["base"],
    )


def _page(
    request: Request, db: Any, room: str, a: Any, user: CurrentUser, limits: Any, error: ChatError | None = None, typed: str = "",
    reply: int = 0, around: int = 0,
) -> Any:
    """The room's page where a message may be answered, signed, corrected or deleted."""
    found = view.around(db, room, around, limit=limits.history, user_id=user.id) if around else None
    if around and found is None:
        raise HTTPException(404)
    shown = found["messages"] if found else service.history(db, room, limit=limits.history, user_id=user.id)
    original = view.lines(db, [reply], user_id=user.id, limits=limits) if reply and limits.replies and service.message(db, room, reply) else []
    return render(
        request, "chat/lively.html", status_code=400 if error else 200, room=room, access=a, base=_state(request)["base"],
        lines=view.lines(db, shown, user_id=user.id, limits=limits, write=a.write),
        newer=bool(found and found["newer"]), reply=original[0] if original else None, words=SIGN_WORDS,
        error=_said(request, error), typed=typed, max_length=limits.max_length,
    )  # fmt: skip


# --- one message: its own page, and what may be done about it ----------------------------------------------


async def _sent(request: Request) -> tuple[Any, Any]:
    """What was sent: (the form, or None from a script; its fields)."""
    if "form" in request.headers.get("content-type", ""):
        form = await request.form(max_files=0, max_fields=10)
        return form, form
    try:
        found = await request.json()
    except ValueError:
        found = None
    if not isinstance(found, dict):
        raise HTTPException(400)
    return None, found


def _number(text: Any) -> int:
    """A message's number as a form or a script sends it; 0 when it is none."""
    text = str(text or "")
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 10 else 0


def _said(request: Request, e: ChatError | None) -> str:
    return translator(request).scoped("chat")[0](e.key, **e.params) if e is not None else ""


def _one(request: Request, db: Any, room: str, message_id: int, user: CurrentUser) -> tuple[Any, Any, dict[str, Any]]:
    """The room, its limits and one message as its reader sees it; 404 for one not there for them, and where the
    settings let nothing be done."""
    a, limits = _room(request, room), _state(request)["limits"]()
    m = service.message(db, room, message_id) if limits.lively else None
    found = view.lines(db, [service.as_dict(m)], user_id=user.id, limits=limits, write=a.write) if m is not None else []
    if not found:
        raise HTTPException(404)
    return a, limits, found[0]


@router.get("/{room}/m/{message_id:int}")
def one(
    request: Request, room: str, message_id: int, done: str = "", user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    return _message_page(request, db, room, message_id, user, done=done)


def _message_page(
    request: Request, db: Any, room: str, message_id: int, user: CurrentUser, *, done: str = "", error: ChatError | None = None, typed: str | None = None
) -> Any:
    a, limits, m = _one(request, db, room, message_id, user)
    return render(
        request, "chat/message.html", status_code=400 if error else 200, room=room, access=a, base=_state(request)["base"], m=m, words=SIGN_WORDS,
        signers=view.signers(db, m["id"], user_id=user.id, signs=limits.signs),
        done=done if done == "report" and service.has_reported(db, m["id"], user.id) else "", error=_said(request, error),
        typed=m["body"] if typed is None else typed, max_length=limits.max_length,
    )  # fmt: skip


@router.get("/{room}/m/{message_id:int}/signs")
def who_signed(request: Request, room: str, message_id: int, db: Database = bound(Database)):
    """Who put which sign: to whoever may read the room and has an account; for all others there is no such address."""
    user = current_user(request)
    if user is None:
        raise HTTPException(404)
    _a, limits, m = _one(request, db, room, message_id, user)
    return {"id": m["id"], "signs": m["signs"], "who": view.signers(db, m["id"], user_id=user.id, signs=limits.signs)}


@router.post("/{room}/m/{message_id:int}")
async def act_on(
    request: Request, room: str, message_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """``do``: sign (``sign``; ``on``: only put, or only taken back), edit (``body``), delete, report (``reason``) or block. A script
    reads the line as it now is; a form is led back to the room."""
    form, sent = await _sent(request)
    return await run_in_threadpool(_act_on, request, db, room, message_id, user, form is not None, dict(sent))


def _act_on(request: Request, db: Any, room: str, message_id: int, user: CurrentUser, form: bool, sent: dict[str, Any]) -> Any:
    a, limits, m = _one(request, db, room, message_id, user)
    do, back, base = str(sent.get("do") or ""), "", _state(request)["base"]
    try:
        if do == "sign":
            on = {"1": True, "true": True, "0": False, "false": False}.get(str(sent.get("on", "")).lower())
            if not a.write:  # what one gave may be taken back all the same
                on = False
            done = acts.sign(db, m["id"], user.id, a.speaker, a.name, str(sent.get("sign") or ""), limits=limits, room=room, on=on)
            if done and done["changed"]:
                tell_changed(request, room, [m["id"]], "signs")
            elif done and not a.write:
                raise HTTPException(403)
        elif do == "edit":
            if not a.write:
                raise HTTPException(403)
            done = acts.edit(db, m["id"], user.id, str(sent.get("body") or ""), limits=limits, room=room)
            if done and done["changed"]:
                tell_changed(request, room, [m["id"]], "edit")
        elif do == "delete" and limits.delete_own:
            done = acts.delete_own(db, m["id"], user.id, room=room)
            if done:
                tell_gone(request, room, [m["id"]])
        elif do == "report" and not m["mine"]:
            done, back = service.report(db, m["id"], user.id, str(sent.get("reason") or "")), f"/m/{m['id']}?done=report"
        elif do == "block" and not m["mine"]:
            block(request, m["speaker"], True, user, db)
            done = True
        else:
            raise HTTPException(400)
    except ChatError as e:
        if form:
            return _message_page(request, db, room, m["id"], user, error=e, typed=str(sent["body"]) if do == "edit" and "body" in sent else None)
        raise HTTPException(400, _said(request, e)) from None
    if not done:  # gone in the meantime, or not one's own
        raise HTTPException(404)
    if form:
        there = "" if do in ("delete", "block") else f"#chat-{m['id']}"
        return RedirectResponse(f"{base}/{room}{back or there}", status_code=303)
    now = view.lines(db, [m["id"]], user_id=user.id, limits=limits, write=a.write)
    return {"id": m["id"], "done": do, "line": now[0] if now else None}


def tell_changed(request: Request, room: str, ids: list[int], what: str) -> None:
    """Messages corrected (``what``: "edit"), or whose signs are others now ("signs"): the modules that show the room hear
    ``chat.changed``, and the pages that have it open that they should ask again. No word of the messages is in it."""
    _tell(request, "changed", {"room": room, "ids": ids, "what": what})


def tell_gone(request: Request, room: str, ids: list[int]) -> None:
    """Messages deleted by their writer: ``chat.gone``."""
    _tell(request, "gone", {"room": room, "ids": ids})


def _tell(request: Request, event: str, what: dict[str, Any]) -> None:
    module_state(request, "chat")["realtime"].publish(f"chat.room.{what['room']}", event, json.dumps(what))
    request.app.state.nest.gather(f"chat.{event}", what)


def judge_message(
    request: Request, db: Any, m: ChatMessage, hide: bool, by: CurrentUser, judged: str = "", reason: str | None = None,
    *, scope: str = "",
) -> None:
    """A moderator hides a message or keeps it, in the audit log (``reason``: None takes the form's ``why``);
    the modules that show the room hear ``chat.judged``."""
    with act(request, by, "chat.hide" if hide else "chat.keep", f"chat.message:{m.id}", account=m.user_id, judges=True,
             judged=judged, reason=reason, scope=scope, before="hidden" if m.hidden else "shown",
             after="hidden" if hide else "shown", words=(service.reported_words(db, m), "") if hide else None):
        service.judge(db, m.id, hide=hide)
    request.app.state.nest.gather("chat.judged", {"id": m.id, "room": m.room, "hidden": hide})


@admin.get("/")
def reports(
    request: Request, judged: int = 0, user: CurrentUser = Depends(moderator), db: Database = bound(Database)
):
    return _reports(request, db, judged)


def _reports(request: Request, db: Any, judged: int = 0, *, changed: bool = False) -> Any:
    """``changed``: what was to be judged says something else than what the moderator had read."""
    if theirs := request.app.state.nest.lookup("reports.open", request):  # the application's own page for all of them
        return RedirectResponse(theirs["href"], status_code=303)
    state = _state(request)
    zone = state["limits"]().timezone
    return render(
        request,
        "chat/reports.html",
        rows=[r for r in service.reports(db, resolved=bool(judged)) if judges(request, r["message"]["room"])],
        judged=bool(judged),
        mutes=[x | service.told(x["until"], zone) for x in service.mutes(db)],  # its end as text
        choices=state["mute_hours"](),
        action=admin_url(request, "chat"),
        may_change=state["limits"]().edit_minutes > 0,
        changed=changed,
        **({"status_code": 409} if changed else {}),
    )


@admin.post("/{message_id:int}")
async def judge(
    request: Request, message_id: int, user: CurrentUser = Depends(moderator), db: Database = bound(Database)
):
    """A reported message hidden, or kept: its reports are closed."""
    form = await request.form()
    hide = str(form.get("do")) == "hide"
    m = await run_in_threadpool(service.reported, db, message_id)
    if m is None or not await run_in_threadpool(judges, request, m.room):
        raise HTTPException(404)  # nobody reported it, or not this moderator's to see
    if "wording" in form and str(form["wording"]) != service.wording(m) and m.gone_at is None:
        return await run_in_threadpool(_reports, request, db, changed=True)
    await run_in_threadpool(judge_message, request, db, m, hide, user, str(form.get("judged") or ""))
    return RedirectResponse(admin_url(request, "chat") + "/", status_code=303)


@admin.post("/mute/{message_id:int}")
async def mute_from_panel(
    request: Request, message_id: int, user: CurrentUser = Depends(moderator), db: Database = bound(Database)
):
    """The moderation queue: a reported message's writer muted for one of the choices."""
    form = await request.form()
    hours = str(form.get("hours", ""))
    await run_in_threadpool(
        mute_author, request, db, message_id, int(hours) if hours.isdigit() else 0, user, str(form.get("why") or "")
    )
    return RedirectResponse(admin_url(request, "chat") + "/", status_code=303)


@admin.post("/unmute/{user_id:int}")
async def unmute_from_panel(
    request: Request, user_id: int, user: CurrentUser = Depends(moderator), db: Database = bound(Database)
):
    form = await request.form()
    await run_in_threadpool(lift_mute, request, db, user_id, user, str(form.get("why") or ""))
    return RedirectResponse(admin_url(request, "chat") + "/", status_code=303)
