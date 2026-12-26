"""The site's rooms over HTTP (JSON for scripts, a page for browsers); the moderators' reports
and timed mutes (from a message's menu, as JSON, or from the admin panel's page)."""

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
    may_act_on,
    require,
    require_user,
)
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import admin_url, bound, render, translator
from nest.host import module_state
from nest_chat import service
from nest_chat.models import ChatMessage
from nest_chat.policy import access, judges, policy_for
from nest_chat.service import ChatError

router = APIRouter()
admin = APIRouter()  # the admin panel mounts it at <admin route>/chat
moderator = require("chat.moderate")  # the panel lists its page by role; its routes say it too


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
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    a = _room(request, room)
    shown = service.history(
        db, room, before=before or None, limit=_state(request)["limits"]().history, user_id=user.id
    )
    if a.members and shown:
        service.read(db, room, a.speaker, shown[-1]["id"])
    return {
        "room": room,
        "title": a.title,
        "me": {"speaker": a.speaker, "name": a.name},
        "write": a.write,
        "messages": shown,
        # whom the reader blocked: a script leaves out what they say live in a room
        "blocked": sorted(service.blocked(db, user.id)),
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
    form = await request.form() if "form" in request.headers.get("content-type", "") else None
    body = (
        str(form.get("body", ""))
        if form is not None
        else str((await request.json()).get("body", ""))
    )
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
        )
    except ChatError as e:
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
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    a = _room(request, room)
    shown = service.history(db, room, limit=_state(request)["limits"]().history, user_id=user.id)
    return render(
        request,
        "chat/room.html",
        room=room,
        access=a,
        messages=shown,
        error=error,
        until=until[:40],
        max_length=_state(request)["limits"]().max_length,
        base=_state(request)["base"],
    )


def judge_message(
    request: Request, db: Any, m: ChatMessage, hide: bool, by: CurrentUser, judged: str = "", reason: str | None = None,
    *, scope: str = "",
) -> None:
    """A moderator hides a message or keeps it, in the audit log (``reason``: None takes the form's ``why``);
    the modules that show the room hear ``chat.judged``."""
    with act(request, by, "chat.hide" if hide else "chat.keep", f"chat.message:{m.id}", account=m.user_id, judges=True,
             judged=judged, reason=reason, scope=scope, before="hidden" if m.hidden else "shown",
             after="hidden" if hide else "shown", words=(m.body, "") if hide else None):
        service.judge(db, m.id, hide=hide)
    request.app.state.nest.gather("chat.judged", {"id": m.id, "room": m.room, "hidden": hide})


@admin.get("/")
def reports(
    request: Request, judged: int = 0, user: CurrentUser = Depends(moderator), db: Database = bound(Database)
):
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
