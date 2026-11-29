"""The contact form, and the admin's messages."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from nest_auth import CurrentUser, require_role
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import admin_url, bound, render, translator
from nest.host import module_state
from nest_contact import service
from nest_contact.models import STATUSES
from nest_contact.service import ContactError

router = APIRouter()
admin = APIRouter()  # the admin panel mounts it at <admin route>/contact
reader = require_role("admin")


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "contact")


def _privacy(request: Request, state: dict[str, Any]) -> str:
    """The privacy page set; else the template links the consent module's, when there is one."""
    return str(state["settings"].get("privacy_url") or "")


def _form(request: Request, *, error: str = "", values: dict[str, str] | None = None, status_code: int = 200):
    state = _state(request)
    settings = state["settings"]
    nest = request.app.state.nest
    values = values or {}
    about = service.about_path(values.get("about") or request.query_params.get("despre"))
    return render(
        request,
        "contact/form.html",
        status_code=status_code,
        intro=str(settings.get("intro") or ""),
        topics=service.topics(settings.get("topics")),
        stamp=service.stamp(nest.secret),
        about=about,
        values=values,
        error=error,
        sent=request.query_params.get("trimis") == "1",
        privacy=_privacy(request, state),
        action=state["base"] + "/",
        max_length=int(settings.get("max_length") or 5000),
    )


@router.get("/")
def form(request: Request):
    return _form(request)


@router.post("/")
async def send(request: Request, db: Database = bound(Database)):
    nest = request.app.state.nest
    state = _state(request)
    settings = state["settings"]
    t = translator(request)
    form = await request.form()
    values = {k: str(form.get(k, "")) for k in ("name", "email", "topic", "about", "body")}
    done = RedirectResponse(state["base"] + "/?trimis=1", status_code=303)
    if str(form.get("website", "")):  # the honeypot: people cannot see it, robots fill it
        return done
    age = service.stamp_age(nest.secret, str(form.get("stamp", "")))
    if age is None or age < float(settings.get("min_seconds") or 0) or age > 86400:
        return _form(request, error=t("That was quick. Please send it again."), values=values, status_code=400)
    address = service.address_hash(nest.secret, request.client.host if request.client else "")
    try:
        await run_in_threadpool(
            lambda: service.add(
                db,
                name=values["name"],
                email=values["email"],
                topic=values["topic"],
                about=values["about"],
                body=values["body"],
                address=address,
                allowed_topics=[k for k, _ in service.topics(settings.get("topics"))],
                max_length=int(settings.get("max_length") or 5000),
                max_links=int(settings.get("max_links") or 3),
                per_hour=int(settings.get("per_hour") or 3),
            )
        )
    except ContactError as e:
        return _form(request, error=t(str(e)), values=values, status_code=400)
    await run_in_threadpool(service.forget_old, db, int(settings.get("keep_days") or 0))
    return done


# --- the admin's messages ------------------------------------------------------------------


@admin.get("/")
def inbox(request: Request, status: str = "new", user: CurrentUser = Depends(reader), db: Database = bound(Database)):
    status = status if status in STATUSES else "new"
    return render(
        request,
        "contact/admin.html",
        messages=service.listing(db, status),
        counts=service.counts(db),
        status=status,
        topics=dict(service.topics(_state(request)["settings"].get("topics"))),
        action=admin_url(request, "contact"),
    )


@admin.get("/{message_id:int}")
def message(request: Request, message_id: int, user: CurrentUser = Depends(reader), db: Database = bound(Database)):
    m = service.one(db, message_id, read=True)
    if m is None:
        raise HTTPException(404)
    return render(
        request,
        "contact/message.html",
        m=m,
        topics=dict(service.topics(_state(request)["settings"].get("topics"))),
        action=admin_url(request, "contact"),
    )


@admin.post("/{message_id:int}/status")
async def change(request: Request, message_id: int, user: CurrentUser = Depends(reader), db: Database = bound(Database)):
    form = await request.form()
    status = str(form.get("status", ""))
    if status == "delete":
        await run_in_threadpool(service.remove, db, message_id)
    else:
        await run_in_threadpool(service.set_status, db, message_id, status)
    return RedirectResponse(admin_url(request, "contact") + "/", status_code=303)
