"""The keeper's servers: each one's host helper (nest-host), where the sites it acts on run.

/servers                every server, its helper asked at once: its host's name, its
                        sites, the actions it allows (and the helper of the settings, if any)
/servers/new            a server: its helper's address, token, Cloudflare Access client
/servers/{id}/edit      change it (an empty token or secret keeps the one it has); forget it
/servers/{id}/wake      wake a server that sleeps (another server's nest-host sends the packet)
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, Form, HTTPException, Request
from nest_auth import CurrentUser, require
from nest_db import Database

from nest import admin_url, bound, render
from nest.host import module_state
from nest_keeper import admin, host, quick, sites, words
from nest_keeper.pages import done, failed, form_of, sure, text_of, wrong


def _seal(request: Request) -> str:
    return module_state(request, "keeper")["seal"]


def _base(request: Request) -> str:
    return admin_url(request, "keeper")


def _answers(helpers: dict[Any, host.Helper | None], own: dict[str, bytes]) -> dict[Any, dict[str, Any]]:
    """What each helper says of itself, all asked at once: one that hangs shows what it last said."""
    got = quick.ask({k: (("about", h.url), lambda h=h: host.about(h)) for k, h in helpers.items() if h is not None})
    out = {}
    for k, h in helpers.items():
        if h is None:
            out[k] = {"ok": False, "late": False, "at": None, "problem": "its token cannot be read: give it again"}
            continue
        g, answer = got[k], got[k].value
        if answer is not None and answer.code == 200 and isinstance(answer.data, dict):
            out[k] = {"host": "", "sites": [], "allow": [], **answer.data, "ok": True, "late": g.late, "at": g.at,
                      "problem": "", "compared": host.compare_scripts(answer.data, own)}
        else:
            out[k] = {"ok": False, "late": g.late, "at": g.at,
                      "problem": "" if g.late else (answer.problem if answer else str(g.error or "")) or "no answer"}
    return out


@admin.get("/servers")
def server_list(
    request: Request, user: CurrentUser = Depends(require("servers.view")), db: Database = bound(Database)
):
    seal = _seal(request)
    found = host.servers(db, seal)
    settings_helper = host.helper(module_state(request, "keeper")["settings"])
    helpers: dict[Any, host.Helper | None] = {x.id: host.helper_of(db, seal, x.id) for x in found}
    if settings_helper:
        helpers["settings"] = settings_helper
    answers = _answers(helpers, host.own_scripts())
    return render(
        request,
        "keeper/servers.html",
        servers=[(x, answers[x.id]) for x in found],
        settings_helper=settings_helper,
        settings_answer=answers.get("settings"),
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
        return _form(request, error=words.told(request, e), values=values, code=400)
    return done(request, "/servers", text_of(request)("{name} is one of the keeper's servers now.", name=name.strip()))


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
        return _form(request, server=found, error=words.told(request, e), values=values, code=400)
    return done(request, "/servers", text_of(request)("Saved."))


@admin.post("/servers/{server_id:int}/delete")
def server_delete(
    request: Request,
    server_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
    form: Any = Depends(form_of),
):
    found = _server_or_404(db, _seal(request), server_id)
    _ = text_of(request)
    asked = sure(request, form, title=_("Forget {name}?", name=found.name), button=_("Forget") + f" {found.name}",
                 facts=[_("Sites on it: {list}", list=", ".join(found.sites) or "—"), _("Its address and its keys are deleted from the keeper.")],
                 back=f"/servers/{server_id}/edit")
    if asked is not None:
        return asked
    host.remove_server(db, server_id)
    return done(request, "/servers", _("{name} is forgotten.", name=found.name))


@admin.post("/servers/{server_id:int}/wake")
def server_wake(
    request: Request,
    server_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    """Wake a server that sleeps: the server beside it sends the magic packet."""
    _server_or_404(db, _seal(request), server_id)
    answer = host.wake(db, _seal(request), server_id, user.email or f"user #{user.id}")
    if answer.code == 202:
        return done(request, "/servers", text_of(request)("The packet went: give it a minute to come up."))
    data = answer.data if isinstance(answer.data, dict) else {}
    return failed(request, "/servers", data.get("error") or answer.problem or "not woken")


def _update(request: Request, h: host.Helper, name: str, user: CurrentUser, form: Any) -> Any:
    _ = text_of(request)
    asked = sure(request, form, title=_("Update the scripts of {name}?", name=name), button=_("Update the scripts"),
                 facts=[_("Its nest-host and nest-site are replaced by the keeper's; its helper restarts, its sites do not.")], back="/servers")
    if asked is not None:
        return asked
    answer = host.update_scripts(h, user.email or f"user #{user.id}")
    if answer.code == 200:
        return done(request, "/servers", _("The scripts are in place; the helper is restarting."))
    data = answer.data if isinstance(answer.data, dict) else {}
    return failed(request, "/servers", data.get("error") or answer.problem or "not updated")


@admin.post("/servers/{server_id:int}/update")
def server_update(
    request: Request,
    server_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
    form: Any = Depends(form_of),
):
    """The server's nest-site and nest-host replaced by the keeper's (its helper restarts)."""
    found = _server_or_404(db, _seal(request), server_id)
    h = host.helper_of(db, _seal(request), server_id)
    if h is None:
        raise wrong(request, "its token cannot be read: give it again", 409)
    return _update(request, h, found.name, user, form)


@admin.post("/servers/settings/update")
def settings_update(request: Request, user: CurrentUser = Depends(require("servers.manage")), form: Any = Depends(form_of)):
    """The same for the helper of the keeper's settings (its own server)."""
    h = host.helper(module_state(request, "keeper")["settings"])
    if h is None:
        raise HTTPException(404)
    return _update(request, h, text_of(request)("This server"), user, form)
