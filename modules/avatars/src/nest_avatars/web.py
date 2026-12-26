"""One's own icon: its page, and the button that gives another. No address here takes an account's number: an icon is
seen beside its member's name, where the name is, and nowhere else."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from nest_auth import CurrentUser, current_user, icons_of, require_user
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import bound, local_path, render, toast, translator
from nest.host import module_state
from nest_avatars import service

router = APIRouter()
SAID = {
    "often": "You have changed your icon enough for today. You can take another one tomorrow.",
    "stays": "You cannot change your icon while you are kept from writing.",
    "none": "There is no other icon to give right now. Yours stays as it is.",
}


def stays(request: Request, user_id: int) -> bool:
    """Whether the application says this member may not change it now (avatars.stays)."""
    return any(request.app.state.nest.gather("avatars.stays", user_id))


def mine(request: Request) -> dict[str, Any] | None:
    """The reader's own icon, how many times more they may change it today, and where; None for a visitor."""
    user, state = current_user(request), module_state(request, "avatars")
    if user is None:
        return None
    db, a_day = request.app.state.nest.bindings.get("nest.db"), state["changes_a_day"]
    n = service.left(db, user.id, a_day)
    return {
        "icon": icons_of(request, [user.id]).get(user.id),
        "left": n,
        "why": "" if n and not stays(request, user.id) else "stays" if n else "often" if a_day else "never",
        "another": f"{state['base']}/another" if state["base"] is not None else "",
    }


@router.get("/")
def page(request: Request, user: CurrentUser = Depends(require_user)):
    answer = render(request, "avatars/mine.html")
    answer.headers["Cache-Control"] = "no-store"
    return answer


@router.post("/another")
async def another(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    form = await request.form(max_files=0, max_fields=5)
    state = module_state(request, "avatars")
    _ = translator(request).scoped("avatars")[0]

    def change() -> None:
        if stays(request, user.id):
            raise service.Refused("stays")
        service.another(db, user.id, state["hold_days"], state["changes_a_day"])

    try:
        await run_in_threadpool(change)
        toast(request, _("You have another icon. Nobody will be given the old one for a while."))
    except service.Refused as e:
        toast(request, _(SAID[e.why]), "warning")
    return RedirectResponse(local_path(str(form.get("next", "")), f"{state['base']}/"), status_code=303)
