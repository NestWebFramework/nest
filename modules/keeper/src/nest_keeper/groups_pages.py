"""The keeper's groups of sites: /groups lists them as a tree, makes, renames, moves, lets go
of one, folds one on the Sites page, and imports an indented text of groups and their sites."""

from __future__ import annotations

from fastapi import Depends, Form, Request
from fastapi.responses import RedirectResponse
from nest_auth import CurrentUser, require
from nest_db import Database

from nest import admin_url, bound, render
from nest_keeper import admin, groups, sites
from nest_keeper.pages import done, failed, text_of


def _base(request: Request) -> str:
    return admin_url(request, "keeper")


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
        base=_base(request),
    )


@admin.post("/groups/new")
def group_new(request: Request, name: str = Form(""), parent_id: str = Form(""), user: CurrentUser = Depends(require("servers.manage")),
              db: Database = bound(Database)):
    try:
        groups.add(db, name, parent_id or None)
    except sites.SiteError as e:
        return failed(request, "/groups", e)
    return done(request, "/groups", text_of(request)("Saved."))


@admin.post("/groups/{group_id:int}/edit")
def group_edit(request: Request, group_id: int, name: str = Form(""), parent_id: str = Form(""),
               position: str = Form("0"), user: CurrentUser = Depends(require("servers.manage")), db: Database = bound(Database)):
    try:
        groups.edit(db, group_id, name=name, parent_id=parent_id or None, position=position)
    except sites.SiteError as e:
        return failed(request, "/groups", e)
    return done(request, "/groups", text_of(request)("Saved."))


@admin.post("/groups/{group_id:int}/delete")
def group_delete(request: Request, group_id: int, user: CurrentUser = Depends(require("servers.manage")), db: Database = bound(Database)):
    groups.remove(db, group_id)
    return done(request, "/groups", text_of(request)("The group is gone; what was in it went to the group above."))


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
        return failed(request, "/groups", e)
    _ = text_of(request)
    said = _("{n} groups made, {m} sites placed.", n=got["made"], m=len(got["placed"]))
    if got["missing"]:
        said += " " + _("Not found: {list}", list=", ".join(got["missing"][:20]))
    return done(request, "/groups", said, "warning" if got["missing"] else "success")
