"""The keys in the admin panel: the accounts kept by a key (no email, no password), found by
their name or number, and a new key for one whose player lost theirs (shown once; the old one
stops working), never for one with a role that gives rights, but where the panel asks a step of its own (auth's
``panel_step``): no key opens it there, and a helper who lost everything needs one to come in with; a one-time
invitation with a role (a tester's), its link shown once. Both are in the audit log before they are made, without the key. The
administrator's alone."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from nest_auth import CurrentUser, act, panel_asks, require_role
from nest_auth.models import User
from nest_db import Database
from sqlalchemy import or_, select

from nest import admin_url, bound, render
from nest.host import module_state
from nest_keys import service
from nest_keys.models import AccountKey
from nest_keys.web import invite_link, key_link

admin = APIRouter()
owner = require_role("admin")


def _found(request: Request, db: Any, q: str) -> list[dict[str, Any]]:
    """The keyless accounts whose name holds q (or whose number is q), newest first, 50 at most."""
    trusted = set() if panel_asks(request.app.state.nest) else request.app.state.nest.lookup("auth.entrusted", None)
    with db.session() as s:
        query = select(User, AccountKey).outerjoin(AccountKey, AccountKey.user_id == User.id).where(User.email.is_(None))
        q = (q or "").strip()
        if q:
            query = query.where(or_(User.name.ilike(f"%{q}%"), User.id == int(q)) if q.isdigit() else User.name.ilike(f"%{q}%"))
        rows = s.execute(query.order_by(User.id.desc()).limit(50)).all()
        return [{"id": u.id, "name": u.name, "created": u.created_at, "key": k is not None,
                 "used": k.used_at if k else None, "saved": bool(k.saved) if k else False, "entrusted": u.id in trusted} for u, k in rows]


def _page(request: Request, status: int = 200, **values: Any) -> Any:
    st = module_state(request, "keys")
    shown = {"rows": [], "q": "", "code": "", "link": "", "who": None, "invited": None, "error": "",
             "roles": service.roles_allowed(st["invite_roles"]), "days": int(st["invite_days"] or 7)}
    return render(request, "keys/admin.html", status_code=status, base=admin_url(request, "keys"), **(shown | values))


@admin.get("/")
def keys_page(request: Request, q: str = "", user: CurrentUser = Depends(owner), db: Database = bound(Database)):
    return _page(request, rows=_found(request, db, q), q=q)


@admin.post("/invite")
def invite(
    request: Request,
    role: str = Form(""),
    days: str = Form(""),
    name: str = Form(""),
    uses: str = Form("1"),
    user: CurrentUser = Depends(owner),
    db: Database = bound(Database),
):
    """An invitation with a role among those allowed (one account, or a group's: so many): its link
    shown once."""
    st = module_state(request, "keys")
    span = int(days) if days.strip().isdigit() else int(st["invite_days"] or 7)
    try:
        many = int(uses) if uses.strip().isdigit() else 1
        allowed = service.roles_allowed(st["invite_roles"])
        service.check_invite(role, span, allowed=allowed, uses=many)
    except service.InviteError as e:
        return _page(request, rows=_found(request, db, ""), error=e.code)
    with act(request, user, "keys.invite", "invitation", after=f"role: {role}, uses: {many}, days: {span}") as a:
        code = service.new_invite(db, role, span, name, allowed=allowed, uses=many)
        a.done(target=service.invite_target(service.invite_id(code)))
    return _page(request, invited={"role": role, "days": span, "name": name.strip(), "uses": many,
                                   "link": invite_link(request, code)})


@admin.post("/{user_id:int}/new-key")
def new_key(request: Request, user_id: int, user: CurrentUser = Depends(owner), db: Database = bound(Database)):
    """A new key for that account: its code and link shown once; its old key stops working. None for
    one with a role that gives rights: whoever is handed the key would hold them (not where the panel has its step)."""
    with db.session() as s:
        who = s.get(User, user_id)
        if who is None or who.email is not None:
            raise HTTPException(404, "no account kept by a key with that number")
        name = who.name
    if not panel_asks(request.app.state.nest) and request.app.state.nest.lookup("auth.entrusted", user_id):
        return _page(request, 403, rows=_found(request, db, str(user_id)), q=str(user_id), error="entrusted")
    with act(request, user, "keys.new_key", f"account:{user_id}", level="danger"):
        code = service.new_key(db, user_id)
    return _page(request, code=code, link=key_link(request, code), who={"id": user_id, "name": name})
