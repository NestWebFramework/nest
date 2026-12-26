"""The panel's own step (auth's ``panel_step``): on a site whose members come in by another way than a password (a
game's account, a key), being signed in does not open what a role gives. Each session takes one step more, on its
device: a passkey (the keys module), or where the device has none, a password kept for the panel alone.

Until then the account's roles are asleep (``CurrentUser.asleep``): they give nothing, on any road (the panel, a
button in a room, JSON, a live page). A sign-in with a password, a passkey or a keeper's hand-off is that step
already. It holds ``panel_hours``, then is asked again; a role given, changed or taken away ends it
(``permissions.entrust``).

A role another site told of (nest_auth.sourced) is asked of that site again as the panel is opened: taken away there, it
opens nothing here; and where that site does not answer for long, it rests, and the step's page says so.

An account sets its first way from the one session that was let to (``let_enrol``: that which accepted the role), any
other from a session already open: a game account's session alone never makes itself one. An account with an email
steps in with its own password.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import replace
from datetime import timedelta
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from nest_db import Database
from sqlalchemy import insert, select

from nest import bound, local_path, render, toast, translator
from nest_auth import sessions
from nest_auth.audit import keep, record
from nest_auth.models import Session, User, utcnow
from nest_auth.passwords import hash_password, verify_password
from nest_auth.sessions import AccountError, CurrentUser
from nest_auth.sourced import ask_again, told_by

log = logging.getLogger("nest.auth")
router = APIRouter()


def on(nest: Any) -> bool:
    return bool((nest.module_state.get("auth") or {}).get("panel_step"))


def panel_asks(nest: Any) -> bool:
    """Whether the panel asks a step of its own here: a sign-in that another site vouched for opens no right."""
    return on(nest)


def settle(nest: Any, user: CurrentUser) -> CurrentUser:
    """The user as this session may act: its roles asleep until it takes the step, and once that is too old."""
    if not on(nest) or not user.entrusted:
        return user
    hours = max(1, int(nest.module_state["auth"].get("panel_hours") or 12))
    if not user.rests and user.opened is not None and user.opened > utcnow() - timedelta(hours=hours):
        return user
    return replace(user, asleep=True, perms=frozenset(), scoped_perms=())


def session_rights(app: Any, session_id: str) -> CurrentUser | None:
    """Who a session is and what it may do at this moment, asked of the database (a live page's, looked at again);
    None once it ended."""
    from nest_auth.web import with_permissions  # noqa: PLC0415

    nest = app.state.nest
    user = sessions.session_user(nest.bindings.get("nest.db"), session_id)
    if user is None:
        return None
    forget(nest, user.id)
    return settle(nest, with_permissions(app, user))


def forget(nest: Any, user_id: int) -> None:
    """Its roles in a scope are asked of the database again, not remembered."""
    matrix = nest.module_state["auth"].get("matrix")
    if matrix is not None:
        matrix.forget(user_id)


def panel_opened(nest: Any, db: Any, user_ids: Any) -> set[int]:
    """Of these accounts, those with the panel open on some device now."""
    since = utcnow() - timedelta(hours=max(1, int(nest.module_state["auth"].get("panel_hours") or 12)))
    ids = [int(u) for u in user_ids]
    with db.session() as s:
        return set(s.scalars(select(Session.user_id).where(
            Session.user_id.in_(ids), Session.opened_at > since, Session.expires_at > utcnow()))) if ids else set()


def opened_here(nest: Any, db: Any, token: str) -> bool:
    """Whether the session of this token has the panel's step taken, and not too long ago."""
    since = utcnow() - timedelta(hours=max(1, int(nest.module_state["auth"].get("panel_hours") or 12)))
    with db.session() as s:
        row = s.get(Session, sessions.token_id(token)) if token else None
        return row is not None and row.expires_at > utcnow() and row.opened_at is not None and row.opened_at > since


def ask_before(nest: Any, db: Any, user_id: int) -> None:
    """Before a sign-in that is the step already (a password, a passkey, a hand-off): what other sites told of the
    account is asked of them, as it is before the panel is opened."""
    if on(nest):
        ask_again(nest, db, user_id, now=True)


# --- the ways to take it -------------------------------------------------------------------------------


def ways(nest: Any, db: Any, user_id: int) -> dict[str, bool]:
    """What the account can take the step with."""
    with db.session() as s:
        password = s.scalar(select(User.password_hash).where(User.id == user_id))
    return {"passkey": any(nest.gather("auth.way_in", user_id)), "password": bool(password)}


def let_enrol(db: Any, token: str, days: int = 7) -> None:
    """This session may set the account's first way, for so many days: the one that accepted the role."""
    with db.session() as s, s.begin():
        row = s.get(Session, sessions.token_id(token)) if token else None
        if row is not None:
            row.enrol_until = utcnow() + timedelta(days=days)
    sessions._forget()


def may_add(request: Request, user: CurrentUser) -> bool:
    """Whether this session may give the account a way: it is open already, or it was let to set the first."""
    nest, db = request.app.state.nest, request.app.state.nest.bindings.get("nest.db")
    if not user.entrusted or user.rests:
        return False
    if not user.asleep:
        return True
    from nest_auth.web import session_token  # noqa: PLC0415

    with db.session() as s:
        row = s.get(Session, sessions.token_id(session_token(request)))
        let = row is not None and row.user_id == user.id and row.enrol_until is not None and row.enrol_until > utcnow()
    return let and not any(ways(nest, db, user.id).values())


def open_panel(request: Request, response: Response, user: CurrentUser) -> None:
    """The step taken: this browser's session goes on as a new one, open (its old token means nothing any more)."""
    from nest_auth.web import _set_cookie, session_token  # noqa: PLC0415

    nest, now = request.app.state.nest, utcnow()
    db, old = nest.bindings.get("nest.db"), sessions.token_id(session_token(request))
    if on(nest):  # what another site told of it is asked there now, and is so again before anything opens
        ask_again(nest, db, user.id, now=True)
        now_is = session_rights(request.app, old)
        if now_is is None or not now_is.entrusted:
            raise HTTPException(404)
        if now_is.rests:
            raise HTTPException(503, "The site that gave the role does not answer.")
    token = secrets.token_urlsafe(32)
    with db.session() as s, s.begin():
        was = s.get(Session, old)
        if was is None or was.user_id != user.id:
            raise HTTPException(401, "sign in required")
        kept = {c.name: getattr(was, c.name) for c in Session.__table__.columns}
        s.delete(was)
        s.flush()
        s.execute(insert(Session).values(**{**kept, "id": sessions.token_id(token), "opened_at": now, "enrol_until": None}))
        account = s.get(User, user.id)
        if account is not None:
            account.panel_at = now
        days = kept["slide_days"] or nest.module_state["auth"]["session_days"]
    sessions._forget(old)
    forget(nest, user.id)
    _set_cookie(request.app, response, token, sessions.session_span(user, days))


# --- its page ---------------------------------------------------------------------------------------------


def _here(request: Request) -> CurrentUser:
    """The member asking, whose role the page is for; to anyone else there is no such page."""
    from nest_auth.web import current_user, require_user, session_token  # noqa: PLC0415

    nest = request.app.state.nest
    if not on(nest):
        raise HTTPException(404)
    asking = current_user(request) or require_user(request)
    ask_again(nest, nest.bindings.get("nest.db"), asking.id)
    user = session_rights(request.app, sessions.token_id(session_token(request)))
    if user is None or not user.entrusted:
        raise HTTPException(404)
    return user


def _page(request: Request, user: CurrentUser, next_: str, *, status: int = 200, error: str = "") -> Response:
    nest, db = request.app.state.nest, request.app.state.nest.bindings.get("nest.db")
    told = told_by(db, user.id)
    page = render(
        request, "auth/panel.html", status_code=503 if user.rests else status, next=next_, error=error, asleep=user.asleep, rests=user.rests,
        silent=[t.name for t in told if t.rests], told=[t.name for t in told if not t.rests],
        ways=ways(nest, db, user.id), may_add=may_add(request, user), own_password=bool(user.email),
        passkeys=nest.answered("keys.panel"), keys_base=nest.lookup("keys.panel", None) or "", shortest=nest.module_state["auth"]["min_password_length"],
    )  # fmt: skip
    page.headers["Cache-Control"] = "no-store"
    return page


def _next(request: Request, given: str) -> str:
    return local_path(given, "") or f"{request.app.state.nest.admin_root or ''}/"


def address(request: Request, next_: str) -> str:
    return f"{request.app.state.nest.module_state['auth']['urls']['panel']}?next={quote(next_)}"


@router.get("/panel")
def panel_page(request: Request, next: str = ""):
    return _page(request, _here(request), _next(request, next))


@router.post("/panel")
def panel_by_password(request: Request, password: str = Form(""), next: str = Form(""), db: Database = bound(Database)):
    """The step taken with the password: the account's own, or the one kept for the panel."""
    from nest_auth.web import _failed, _paused  # noqa: PLC0415

    user, t = _here(request), translator(request).scoped("auth")[0]
    state, go = request.app.state.nest.module_state["auth"], _next(request, next)
    client = request.client.host if request.client else "-"
    if user.rests:
        return _page(request, user, go)
    counted = [(state["account_throttle"], f"account|panel|{user.id}"), (state["address_throttle"], f"address|{client}")]
    if paused := _paused(counted):
        page = _page(request, user, go, status=429, error=t(
            "Too many attempts. Try again in {minutes} minutes.", minutes=max(1, paused // 60)))
        page.headers["Retry-After"] = str(paused)
        return page
    with db.session() as s:
        stored = s.scalar(select(User.password_hash).where(User.id == user.id))
    if not stored or not verify_password(password, stored):
        _failed(counted)
        return _page(request, user, go, status=400, error=t("Wrong password."))
    counted[0][0].clear(counted[0][1])
    response = RedirectResponse(go, status_code=303)
    open_panel(request, response, user)
    return response


@router.post("/panel/password")
def panel_password(
    request: Request, new: str = Form(""), again: str = Form(""), next: str = Form(""), db: Database = bound(Database)
):
    """A password for the panel alone, chosen by an account with no email: it opens nothing at the sign-in page."""
    user, t, go = _here(request), translator(request).scoped("auth")[0], _next(request, next)
    if user.email or not may_add(request, user):
        raise HTTPException(403)
    if new != again:
        return _page(request, user, go, status=400, error=t("The two new passwords differ."))
    try:
        sessions._refuse_password(new, "", request.app.state.nest.module_state["auth"]["min_password_length"])
    except AccountError as e:
        return _page(request, user, go, status=400, error=t(e.message, **e.params))
    with db.session() as s, s.begin():
        account = s.get(User, user.id)
        if account is None:
            raise HTTPException(404)
        account.password_hash = hash_password(new)
        keep(s, user, "auth.panel_way", f"account:{user.id}", after="password")
    toast(request, t("The panel's password is set."))
    response = RedirectResponse(go, status_code=303)
    open_panel(request, response, user)
    return response


def way_added(request: Request, response: Response, user: CurrentUser, way: str) -> None:
    """Another module's way set for the account (a passkey): in the log, and the step taken by it."""
    record(request.app.state.nest.bindings.get("nest.db"), user, "auth.panel_way", f"account:{user.id}", after=way)
    open_panel(request, response, user)
