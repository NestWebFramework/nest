"""The keys in the admin panel: the accounts kept by a key (no email, no password), found by
their name or number, and a new key for one whose player lost theirs (shown once; the old one
stops working). The administrator's alone."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from nest_auth import CurrentUser, require_role
from nest_auth.models import User
from nest_db import Database
from sqlalchemy import or_, select

from nest import admin_url, bound, render
from nest_keys import service
from nest_keys.models import AccountKey
from nest_keys.web import key_link

admin = APIRouter()
owner = require_role("admin")


def _found(db: Any, q: str) -> list[dict[str, Any]]:
    """The keyless accounts whose name holds q (or whose number is q), newest first, 50 at most."""
    with db.session() as s:
        query = select(User, AccountKey).outerjoin(AccountKey, AccountKey.user_id == User.id).where(User.email.is_(None))
        q = (q or "").strip()
        if q:
            query = query.where(or_(User.name.ilike(f"%{q}%"), User.id == int(q)) if q.isdigit() else User.name.ilike(f"%{q}%"))
        rows = s.execute(query.order_by(User.id.desc()).limit(50)).all()
        return [{"id": u.id, "name": u.name, "created": u.created_at, "key": k is not None,
                 "used": k.used_at if k else None, "saved": bool(k.saved) if k else False} for u, k in rows]


@admin.get("/")
def keys_page(request: Request, q: str = "", user: CurrentUser = Depends(owner), db: Database = bound(Database)):
    return render(request, "keys/admin.html", rows=_found(db, q), q=q, code="", link="", who=None,
                  base=admin_url(request, "keys"))


@admin.post("/{user_id:int}/new-key")
def new_key(request: Request, user_id: int, user: CurrentUser = Depends(owner), db: Database = bound(Database)):
    """A new key for that account: its code and link shown once; its old key stops working."""
    with db.session() as s:
        who = s.get(User, user_id)
        if who is None or who.email is not None:
            raise HTTPException(404, "no account kept by a key with that number")
        name = who.name
    code = service.new_key(db, user_id)
    return render(request, "keys/admin.html", rows=[], q="", code=code, link=key_link(request, code),
                  who={"id": user_id, "name": name}, base=admin_url(request, "keys"))
