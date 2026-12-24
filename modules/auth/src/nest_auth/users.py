"""The users page of the admin panel: accounts, their roles, active or not."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from nest_db import Database

from nest import admin_url, bound, render, toast, translator
from nest_auth.sessions import (
    AccountError,
    CurrentUser,
    account,
    close_all_sessions,
    list_accounts,
    update_account,
)
from nest_auth.permissions import covers_account, entries, grant, grants_of, record, ungrant
from nest_auth.web import require

admin = APIRouter()
administrator = require("auth.accounts")
PER_PAGE = 50


def scope_options(request: Request) -> list[tuple[str, str]]:
    """The scopes a role may be given in, as the application's modules say (auth.scopes: a keeper's
    games and worlds): (scope, label)."""
    nest = request.app.state.nest
    out: list[tuple[str, str]] = []
    try:
        for got in nest.gather("auth.scopes"):
            out += [(str(a), str(b)) for a, b in (got or [])]
    except Exception:  # noqa: BLE001 - none answers
        return []
    return out


def known_roles(request: Request) -> list[str]:
    """The roles this site uses: those it names to open something and those its matrix
    knows (the modules' permissions name them)."""
    matrix = _matrix(request)
    out = matrix.named() | set(matrix.roles())
    return ["admin"] + sorted(out - {"admin"})


def may_act(db: Database, user: CurrentUser, user_id: int, *, change: Any = (), roles: bool = False) -> None:
    """Refuse (403) what only an administrator may do to an account: anything, where it holds a role
    (everywhere or in a scope) that ``user`` does not cover; giving or taking a role above one's own
    (``change``: the roles given or taken); touching one's own (``roles``: the act is about them)."""
    if user.has("admin"):
        return
    if account(db, user_id) is None:
        raise HTTPException(404)
    if roles and user_id == user.id:
        raise HTTPException(403, "Nobody changes their own roles, nor deactivates themselves: an administrator does.")
    if not covers_account(db, user, user_id):
        raise HTTPException(403, "This account has a role above yours: only an administrator may change it.")
    if not user.covers(change):
        raise HTTPException(403, "You cannot give or take a role above your own.")


@admin.get("/")
def accounts(
    request: Request,
    q: str = "",
    page: int = 1,
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    page = max(1, page)
    rows, total = list_accounts(db, q.strip(), limit=PER_PAGE, offset=(page - 1) * PER_PAGE)
    return render(
        request,
        "auth/users.html",
        fragment="rows",
        accounts=rows,
        total=total,
        q=q,
        page=page,
        pages=max(1, -(-total // PER_PAGE)),
        base=admin_url(request, "auth"),
    )


@admin.get("/{user_id:int}")
def edit(
    request: Request,
    user_id: int,
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    acct = account(db, user_id)
    if acct is None:
        raise HTTPException(404)
    return render(request, "auth/user.html", acct=acct, error=None, base=admin_url(request, "auth"),
                  known=known_roles(request), grants=grants_of(db, user_id), scopes=scope_options(request))


@admin.post("/{user_id:int}")
def save(
    request: Request,
    user_id: int,
    roles: str = Form(""),
    role: list[str] = Form([]),
    active: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    was = account(db, user_id)
    wanted = {r.strip().lower() for r in [*role, *roles.replace(" ", ",").split(",")] if r.strip()}
    may_act(db, user, user_id, change=wanted ^ set(was.roles if was is not None else ()), roles=True)
    try:
        update_account(db, user_id, roles=sorted(wanted), active=bool(active), by=user.id)
        now = account(db, user_id)
        if was is not None and now is not None and (sorted(was.roles) != sorted(now.roles) or was.active != now.active):
            record(db, user, "auth.accounts", f"account:{user_id}", level="danger",
                   before=f"{','.join(sorted(was.roles))}{'' if was.active else ' (inactive)'}",
                   after=f"{','.join(sorted(now.roles))}{'' if now.active else ' (inactive)'}")
    except AccountError as e:
        acct = account(db, user_id)
        if acct is None:
            raise HTTPException(404) from None
        _ = translator(request)
        return render(
            request,
            "auth/user.html",
            status_code=400,
            acct=acct,
            error=_(e.message, **e.params),
            base=admin_url(request, "auth"),
            known=known_roles(request),
            grants=grants_of(db, user_id),
            scopes=scope_options(request),
        )
    toast(request, translator(request)("Saved."))
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)


@admin.post("/{user_id:int}/sign-out")
def sign_out(
    request: Request,
    user_id: int,
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    if account(db, user_id) is None:
        raise HTTPException(404)
    may_act(db, user, user_id)
    close_all_sessions(db, user_id)
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?signed_out=1"), status_code=303)


# --- the permission matrix and the audit log -------------------------------------------------


def _matrix(request: Request) -> Any:
    return request.app.state.nest.module_state["auth"]["matrix"]


@admin.get("/matrix")
def matrix_page(
    request: Request,
    user: CurrentUser = Depends(require("auth.matrix")),
    db: Database = bound(Database),
):
    """Every permission the modules declare, by module, against every role: who holds what."""
    m = _matrix(request)
    m.load(db)
    roles = [r for r in known_roles(request) if r != "admin"]
    by_module: dict[str, list[dict[str, Any]]] = {}
    tr = translator(request)
    for name, spec in sorted(m.declared.items(), key=lambda kv: (kv[1].get("module", ""), kv[0])):
        say = tr.scoped(spec.get("module", ""))[0]  # its label in its own module's words
        by_module.setdefault(spec.get("module", ""), []).append(
            {**spec, "label": say(spec.get("label", name)), "admin_only": name in m.admin_only, "cells": [{"role": r, "on": m.granted(r, name), "default": m.default(r, name),
                                "through": sorted(x for x in m.expand({r}) - {r} if m.granted(x, name))} for r in roles]}
        )
    return render(request, "auth/matrix.html", roles=roles, modules=by_module, base=admin_url(request, "auth"),
                  implies={k: sorted(v) for k, v in m.implies.items()})


@admin.post("/matrix")
async def matrix_save(
    request: Request,
    user: CurrentUser = Depends(require("auth.matrix")),
    db: Database = bound(Database),
):
    """The cells ticked: ``cell`` = "role|permission" for each one held; the form lists every
    role and permission it showed (``shown``), so an unticked box takes a permission away."""
    form = await request.form()
    m = _matrix(request)
    m.load(db)
    on = {str(x) for x in form.getlist("cell")}
    if any(cell.partition("|")[2] in m.admin_only and not cell.startswith("admin|") for cell in on):
        raise HTTPException(403, "This permission is the administrators' alone: no other role may hold it.")
    changed = 0
    for cell in {str(x) for x in form.getlist("shown")}:
        role, _, name = cell.partition("|")
        want = cell in on
        if m.granted(role, name) != want and m.set(db, role, name, want, user.id):
            changed += 1
            record(db, user, "auth.matrix", f"role:{role}", level="danger",
                   before=f"{name}: {'yes' if not want else 'no'}", after=f"{name}: {'yes' if want else 'no'}")
    _ = translator(request)
    toast(request, _("{n} changed.", n=changed) if changed else _("Nothing changed."))
    return RedirectResponse(admin_url(request, "auth", "matrix"), status_code=303)


@admin.get("/audit")
def audit_page(
    request: Request,
    target: str = "",
    action: str = "",
    scope: str = "",
    before: int = 0,
    user: CurrentUser = Depends(require("audit.view")),
    db: Database = bound(Database),
):
    rows = entries(db, target=target.strip(), action=action.strip(), scope=scope.strip(), before_id=before, limit=100)
    return render(request, "auth/audit.html", fragment="rows", rows=rows, target=target, action=action, scope=scope,
                  base=admin_url(request, "auth"), more=rows[-1].id if len(rows) == 100 else 0)


@admin.post("/{user_id:int}/grant")
def grant_add(
    request: Request,
    user_id: int,
    role: str = Form(""),
    scope: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    """A role for the account in a scope only (a game, a world)."""
    if account(db, user_id) is None:
        raise HTTPException(404)
    may_act(db, user, user_id, change={role.strip()} - {""}, roles=True)
    if grant(db, user_id, role, scope, by=user.id):
        record(db, user, "auth.accounts", f"account:{user_id}", level="danger", scope=scope.strip(),
               after=f"{role.strip()} in {scope.strip()}")
        _matrix(request).forget(user_id)
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)


@admin.post("/{user_id:int}/grant/{grant_id:int}/delete")
def grant_delete(
    request: Request,
    user_id: int,
    grant_id: int,
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    row = next((g for g in grants_of(db, user_id) if g.id == grant_id), None)
    if row is not None:  # (this account's: another's is not the one looked at)
        may_act(db, user, user_id, change={row.role}, roles=True)
        row = ungrant(db, grant_id)
    if row is not None:
        record(db, user, "auth.accounts", f"account:{row.user_id}", level="danger", scope=row.scope,
               before=f"{row.role} in {row.scope}", after="taken away")
        _matrix(request).forget(row.user_id)
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)
