"""The keeper's groups of sites: /groups lists them as a tree, makes, renames, moves, lets go
of one, folds one on the Sites page, and imports an indented text of groups and their sites."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import Depends, Form, Request
from fastapi.responses import RedirectResponse
from nest_auth import CurrentUser
from nest_db import Database

from nest import admin_url, bound, render
from nest_auth import require
from nest_keeper import admin, groups, sites


def _base(request: Request) -> str:
    return admin_url(request, "keeper")


def _back(request: Request, said: str = "", to: str = "/groups") -> RedirectResponse:
    query = f"?{urlencode({'said': said[:300]})}" if said else ""
    return RedirectResponse(f"{_base(request)}{to}{query}", status_code=303)


@admin.get("/groups")
def group_list(request: Request, user: CurrentUser = Depends(require("servers.view")), db: Database = bound(Database)):
    found = groups.tree(db)
    every = sites.listing(db, "")
    count = {g.id: sum(1 for s in every if s.group_id == g.id) for g in found}
    return render(
        request,
        "keeper/groups.html",
        groups=found,
        count=count,
        loose=sum(1 for s in every if s.group_id is None),
        said=request.query_params.get("said", "")[:300],
        base=_base(request),
    )


@admin.post("/groups/new")
def group_new(request: Request, name: str = Form(""), parent_id: str = Form(""), user: CurrentUser = Depends(require("servers.manage")),
              db: Database = bound(Database)):
    try:
        groups.add(db, name, parent_id or None)
    except sites.SiteError as e:
        return _back(request, str(e))
    return _back(request)


@admin.post("/groups/{group_id:int}/edit")
def group_edit(request: Request, group_id: int, name: str = Form(""), parent_id: str = Form(""),
               position: str = Form("0"), user: CurrentUser = Depends(require("servers.manage")), db: Database = bound(Database)):
    try:
        groups.edit(db, group_id, name=name, parent_id=parent_id or None, position=position)
    except sites.SiteError as e:
        return _back(request, str(e))
    return _back(request)


@admin.post("/groups/{group_id:int}/delete")
def group_delete(request: Request, group_id: int, user: CurrentUser = Depends(require("servers.manage")), db: Database = bound(Database)):
    groups.remove(db, group_id)
    return _back(request)


@admin.post("/groups/{group_id:int}/fold")
def group_fold(request: Request, group_id: int, user: CurrentUser = Depends(require("servers.manage")), db: Database = bound(Database)):
    groups.fold(db, group_id)
    return RedirectResponse(f"{_base(request)}/#g{group_id}", status_code=303)


@admin.post("/groups/import")
def group_import(request: Request, text: str = Form(""), user: CurrentUser = Depends(require("servers.manage")),
                 db: Database = bound(Database)):
    try:
        got = groups.import_text(db, text)
    except sites.SiteError as e:
        return _back(request, str(e))
    said = f"imported: {got['made']} groups made, {len(got['placed'])} sites placed"
    if got["missing"]:
        said += f"; not found: {', '.join(got['missing'][:20])}"
    return _back(request, said)
