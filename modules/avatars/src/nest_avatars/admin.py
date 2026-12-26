"""The team gives a member another icon: found by name, one at a time (no list of members), kept in the audit log."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from nest_auth import CurrentUser, act, covers_account, find_person, icons_beside, known_as, require
from nest_db import Database

from nest import admin_url, bound, render, toast, translator
from nest.host import module_state
from nest_avatars import service

admin = APIRouter()
keeper = require("avatars.change")


def _page(request: Request, db: Any, person: CurrentUser | None, *, who: str = "", error: str = "", status_code: int = 200) -> Any:
    return render(
        request,
        "avatars/admin.html",
        status_code=status_code,
        here=admin_url(request, "avatars"),
        who=who,
        person=person,
        icon=icons_beside(request.app.state.nest, [person.id]).get(person.id) if person else None,
        error=error,
    )


@admin.get("/")
def find(request: Request, who: str = "", user: CurrentUser = Depends(keeper), db: Database = bound(Database)):
    who = who.strip()[:200]
    person = find_person(request.app.state.nest, db, who) if who else None
    said = translator(request).scoped("avatars")[0]("No member has this name.") if who and person is None else ""
    return _page(request, db, person, who=who, error=said)


@admin.post("/")
def give(
    request: Request, account: int = Form(gt=0, lt=2**31), why: str = Form(""),
    user: CurrentUser = Depends(keeper), db: Database = bound(Database),
):  # fmt: skip
    _ = translator(request).scoped("avatars")[0]
    person = known_as(request.app.state.nest, db, [account]).get(account)
    if person is None:
        raise HTTPException(404)
    if not covers_account(db, user, account):
        raise HTTPException(403, _("This account holds a role you do not have: only an administrator may act on it."))
    try:
        with act(request, user, "avatars.change", f"account:{account}", reason=why) as a:
            try:
                service.another(db, account, module_state(request, "avatars")["hold_days"])
            except service.Refused:
                a.refused("There is no other icon to give right now.")
                raise
    except service.Refused:
        return _page(request, db, person, error=_("There is no other icon to give right now."), status_code=409)
    toast(request, _("{name} has another icon.", name=person.name or f"#{account}"))
    return RedirectResponse(admin_url(request, "avatars"), status_code=303)
