"""The site's rooms over HTTP (JSON for scripts, a page for browsers); the moderators' reports."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from nest_auth import CurrentUser, require_user
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import bound, render, translator
from nest.host import module_state
from nest_chat import service
from nest_chat.policy import access
from nest_chat.service import ChatError

router = APIRouter()
admin = APIRouter()  # the admin panel mounts it at <admin route>/chat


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
            limits=_state(request)["limits"](),
        )
    except ChatError as e:
        if form is not None:
            return RedirectResponse(
                f"{_state(request)['base']}/{room}?error={e.code}", status_code=303
            )
        raise HTTPException(400, t(e.key, **e.params)) from None
    deliver(request, room, m, a.members)
    if form is not None:
        return RedirectResponse(f"{_state(request)['base']}/{room}", status_code=303)
    return m


def deliver(request: Request, room: str, m: dict[str, Any], members: Any = ()) -> None:
    """To whoever has the room open (chat.room.<key>), and to a talk's two (chat.inbox.<speaker>)."""
    rt = _state(request)["realtime"]
    data = json.dumps(m)
    rt.publish(f"chat.room.{room}", "chat", data)
    for who, _name in members:
        rt.publish(f"chat.inbox.{who}", "chat", data)


@router.get("/{room}")
def page(
    request: Request,
    room: str,
    error: str = "",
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
        base=_state(request)["base"],
    )


@admin.get("/")
def reports(request: Request, judged: int = 0, db: Database = bound(Database)):
    return render(
        request,
        "chat/reports.html",
        rows=service.reports(db, resolved=bool(judged)),
        judged=bool(judged),
        action=str(request.url.path).rstrip("/"),
    )


@admin.post("/{message_id:int}")
async def judge(request: Request, message_id: int, db: Database = bound(Database)):
    form = await request.form()
    service.judge(db, message_id, hide=str(form.get("do")) == "hide")
    return RedirectResponse(str(request.url.path).rsplit("/", 1)[0] + "/", status_code=303)
