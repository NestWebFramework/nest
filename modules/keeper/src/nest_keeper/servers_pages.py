"""The keeper's servers: each one's host helper (nest-host), where the sites it acts on run.

/servers                every server, its helper asked at once: its host's name, its
                        sites, the actions it allows (and the helper of the settings, if any)
/servers/new            a server: its helper's address, token, Cloudflare Access client
/servers/{id}/edit      change it (an empty token or secret keeps the one it has); forget it
/servers/{id}/wake      wake a server that sleeps (another server's nest-host sends the packet)
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlencode

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from nest_auth import CurrentUser
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import admin_url, bound, render
from nest.host import module_state
from nest_auth import require
from nest_keeper import admin, host, sites


def _seal(request: Request) -> str:
    return module_state(request, "keeper")["seal"]


def _base(request: Request) -> str:
    return admin_url(request, "keeper")


async def _ask(h: host.Helper | None, own: dict[str, bytes] | None = None) -> dict[str, Any]:
    if h is None:
        return {"ok": False, "problem": "its token cannot be read: give it again"}
    answer = await run_in_threadpool(host.about, h)
    if answer.code == 200 and isinstance(answer.data, dict):
        return {"ok": True, **answer.data, "compared": host.compare_scripts(answer.data, own or {})}
    return {"ok": False, "problem": answer.problem or "no answer"}


@admin.get("/servers")
async def server_list(
    request: Request, user: CurrentUser = Depends(require("servers.view")), db: Database = bound(Database)
):
    seal = _seal(request)
    found = await run_in_threadpool(host.servers, db, seal)
    helpers = [await run_in_threadpool(host.helper_of, db, seal, x.id) for x in found]
    own = await run_in_threadpool(host.own_scripts)
    answers = await asyncio.gather(*(_ask(h, own) for h in helpers))
    settings_helper = host.helper(module_state(request, "keeper")["settings"])
    return render(
        request,
        "keeper/servers.html",
        servers=list(zip(found, answers, strict=True)),
        settings_helper=settings_helper,
        settings_answer=await _ask(settings_helper, own) if settings_helper else None,
        said=request.query_params.get("said", "")[:300],
        names={x.id: x.name for x in found},
        base=_base(request),
    )


def _form(request: Request, *, server: Any = None, error: str = "", values: Any = None, code=200):
    db = request.app.state.nest.bindings.get("nest.db")
    others = [x for x in host.servers(db, _seal(request)) if server is None or x.id != server.id]
    return render(
        request,
        "keeper/server_form.html",
        status_code=code,
        server=server,
        others=others,
        error=error,
        values=values or {},
        base=_base(request),
    )


@admin.get("/servers/new")
def server_new(request: Request, user: CurrentUser = Depends(require("servers.view"))):
    return _form(request)


@admin.post("/servers/new")
def server_create(
    request: Request,
    name: str = Form(""),
    url: str = Form(""),
    token: str = Form(""),
    access_id: str = Form(""),
    access_secret: str = Form(""),
    wake_via: str = Form(""),
    wake_name: str = Form(""),
    tunnel: str = Form(""),
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    try:
        host.add_server(
            db,
            _seal(request),
            name=name,
            url=url,
            token=token,
            access_id=access_id,
            access_secret=access_secret,
            wake_via=wake_via,
            wake_name=wake_name,
            tunnel=tunnel,
        )
    except sites.SiteError as e:  # never a secret back in the page
        values = {
            "name": name,
            "url": url,
            "access_id": access_id,
            "wake_via": wake_via,
            "tunnel": tunnel,
            "wake_name": wake_name,
        }
        return _form(request, error=str(e), values=values, code=400)
    return RedirectResponse(f"{_base(request)}/servers", status_code=303)


def _server_or_404(db: Database, seal: str, server_id: int) -> host.Server:
    found = host.server(db, seal, server_id)
    if found is None:
        raise HTTPException(404)
    return found


@admin.get("/servers/{server_id:int}/edit")
def server_edit_form(
    request: Request,
    server_id: int,
    user: CurrentUser = Depends(require("servers.view")),
    db: Database = bound(Database),
):
    found = _server_or_404(db, _seal(request), server_id)
    values = {
        "name": found.name,
        "url": found.url,
        "access_id": found.access_id,
        "wake_via": str(found.wake_via or ""),
        "wake_name": found.wake_name,
        "tunnel": found.tunnel,
    }
    return _form(request, server=found, values=values)


@admin.post("/servers/{server_id:int}/edit")
def server_edit(
    request: Request,
    server_id: int,
    name: str = Form(""),
    url: str = Form(""),
    token: str = Form(""),
    access_id: str = Form(""),
    access_secret: str = Form(""),
    wake_via: str = Form(""),
    wake_name: str = Form(""),
    tunnel: str = Form(""),
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    seal = _seal(request)
    found = _server_or_404(db, seal, server_id)
    try:
        host.edit_server(
            db,
            seal,
            server_id,
            name=name,
            url=url,
            token=token,
            access_id=access_id,
            access_secret=access_secret,
            wake_via=wake_via,
            wake_name=wake_name,
            tunnel=tunnel,
        )
    except sites.SiteError as e:
        values = {
            "name": name,
            "url": url,
            "access_id": access_id,
            "wake_via": wake_via,
            "tunnel": tunnel,
            "wake_name": wake_name,
        }
        return _form(request, server=found, error=str(e), values=values, code=400)
    return RedirectResponse(f"{_base(request)}/servers", status_code=303)


@admin.post("/servers/{server_id:int}/delete")
def server_delete(
    request: Request,
    server_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    if not host.remove_server(db, server_id):
        raise HTTPException(404)
    return RedirectResponse(f"{_base(request)}/servers", status_code=303)


@admin.post("/servers/{server_id:int}/wake")
async def server_wake(
    request: Request,
    server_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    """Wake a server that sleeps: the server beside it sends the magic packet."""
    _server_or_404(db, _seal(request), server_id)
    who = user.email or f"user #{user.id}"
    answer = await run_in_threadpool(host.wake, db, _seal(request), server_id, who)
    data = answer.data if isinstance(answer.data, dict) else {}
    said = "woke" if answer.code == 202 else (data.get("error") or answer.problem or "not woken")
    return RedirectResponse(
        f"{_base(request)}/servers?{urlencode({'said': said})}", status_code=303
    )


def _updated(request: Request, answer: Any) -> RedirectResponse:
    data = answer.data if isinstance(answer.data, dict) else {}
    said = (
        "updated" if answer.code == 200 else (data.get("error") or answer.problem or "not updated")
    )
    return RedirectResponse(
        f"{_base(request)}/servers?{urlencode({'said': said})}", status_code=303
    )


@admin.post("/servers/{server_id:int}/update")
async def server_update(
    request: Request,
    server_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    """The server's nest-site and nest-host replaced by the keeper's (its helper restarts)."""
    _server_or_404(db, _seal(request), server_id)
    h = await run_in_threadpool(host.helper_of, db, _seal(request), server_id)
    if h is None:
        raise HTTPException(409, "its token cannot be read: give it again")
    answer = await run_in_threadpool(host.update_scripts, h, user.email or f"user #{user.id}")
    return _updated(request, answer)


@admin.post("/servers/settings/update")
async def settings_update(request: Request, user: CurrentUser = Depends(require("servers.manage"))):
    """The same for the helper of the keeper's settings (its own server)."""
    h = host.helper(module_state(request, "keeper")["settings"])
    if h is None:
        raise HTTPException(404)
    answer = await run_in_threadpool(host.update_scripts, h, user.email or f"user #{user.id}")
    return _updated(request, answer)
