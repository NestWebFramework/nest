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
steps in with its own password. An administrator lets a member's session by a link, once (``new_way_link``): it signs
nobody in, so it is worth something only to who is signed in as that member. Where the step is turned on over a team
that is there already, those of them with nothing but their key set theirs in the first ``panel_first_days``, from the
devices they were signed in on then (``begin``).
"""

from __future__ import annotations

import logging
import secrets
import threading
from dataclasses import replace
from datetime import timedelta
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from nest_db import Database
from sqlalchemy import delete, insert, select, update

from nest import bound, local_path, render, toast, translator
from nest_auth import sessions, staff
from nest_auth.audit import keep, record
from nest_auth.models import AuditEntry, PasswordLink, Session, User, utcnow
from nest_auth.passwords import hash_password, verify_password
from nest_auth.sessions import AccountError, CurrentUser
from nest_auth.sourced import ask_again, told_by

log = logging.getLogger("nest.auth")
router = APIRouter()
SHUT = "The panel is not open on this device."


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
    leads_on = nest.module_state["auth"].get("panel_leads")  # (else a page refuses as it does to any member)
    return replace(user, asleep=True, perms=frozenset(), scoped_perms=(), awake=user if leads_on else None)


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


BEGUN = "auth.panel_step"  # the log's row of the day the step began here
_beginning = threading.Lock()


def begin(nest: Any, db: Any) -> None:
    """Once, as the step is first seen on (``panel_first_days``, 0: nothing of this): the team's members with no email and
    no way into the panel, whose key alone opened it until now, may set one from the devices they are signed in on at
    this moment. Not from one signed in later, by a key somebody else may have."""
    state = nest.module_state["auth"]
    days = int(state.get("panel_first_days") or 0)
    if days <= 0 or not on(nest) or state.get("panel_begun"):
        return
    with _beginning:  # (the site's start and a first page at once: written once)
        _begin(nest, db, days)
        state["panel_begun"] = True


def _begin(nest: Any, db: Any, days: int) -> None:
    from nest_auth.permissions import entrusted_accounts  # noqa: PLC0415

    with db.session() as s:
        begun = s.scalar(select(AuditEntry.id).where(AuditEntry.action == BEGUN).limit(1)) is not None
    if not begun:
        with db.session() as s:
            keyed = set(s.scalars(select(User.id).where(User.id.in_(entrusted_accounts(nest.module_state["auth"]["matrix"], db)), User.email.is_(None), User.active)))
        without, now = [uid for uid in keyed if not any(ways(nest, db, uid).values())], utcnow()
        with db.session() as s, s.begin():
            keep(s, None, BEGUN, "panel", after=f"days: {days}, accounts: {len(without)}")
            s.execute(update(Session).where(Session.user_id.in_(without), Session.expires_at > now).values(enrol_until=now + timedelta(days=days)))
        sessions._forget()


# --- the link that lets a member set the first way ---------------------------------------------------------

LINK_OTHER = "This link is for another account than the one signed in on this device."


def new_way_link(db: Any, user_id: int, days: int, by: int | None = None) -> tuple[str, Any]:
    """A link's code for a member of the team with no email, to show once, and when it ends; the one before stops
    working. Kept as the staff accounts' password links are (one an account, its secret's hash alone), and ends as they
    do when the account's role changes; neither kind does the other's work."""
    with db.session() as s, s.begin():
        user = s.get(User, user_id)
        if user is None or user.staff or user.email is not None:
            raise AccountError("Such a link is for a member with no email.")
        if not user.active:
            raise AccountError("The account is suspended: let it in again first.")
        return staff.keep_link(s, user_id, days, by)


def take_way_link(db: Any, code: str, user: CurrentUser, token: str) -> None:
    """The link used, by the account it was made for, signed in here: this session may set the first way, within the hour."""
    with db.session() as s, s.begin():
        link = staff.link_of(s, code)
        account = s.get(User, link.user_id) if link is not None else None
        if link is None or account is None or not account.active or account.staff:
            raise AccountError(staff.LINK_GONE)
        if link.user_id != user.id:
            raise AccountError(LINK_OTHER)
        if s.execute(delete(PasswordLink).where(PasswordLink.id == link.id)).rowcount != 1:
            raise AccountError(staff.LINK_GONE)
    let_enrol(db, token, days=1 / 24)


def end_ways(nest: Any, db: Any, user_id: int) -> None:
    """A device lost: the account is signed out everywhere, and its ways into the panel end (its passkeys, which signed it
    in too; the password of one with no email). Its roles stay, and so does its key, which opens nothing of them."""
    with db.session() as s, s.begin():
        user = s.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None:
            raise AccountError("no such account")
        s.execute(delete(Session).where(Session.user_id == user_id))
        if user.email is None:
            s.execute(delete(PasswordLink).where(PasswordLink.user_id == user_id))
            user.password_hash = None
    sessions._forget()
    nest.lookup("auth.ways_in_end", user_id)
    nest.gather("place.changed", user_id)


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
        # (``via``: whatever signed it in, it has now shown more than the account's key)
        s.execute(insert(Session).values(**{**kept, "id": sessions.token_id(token), "opened_at": now, "enrol_until": None, "via": ""}))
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
    begin(nest, nest.bindings.get("nest.db"))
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
        ways=ways(nest, db, user.id), may_add=may_add(request, user), own_password=bool(user.email), handed=_handed(nest, db, user.id),
        undone=request.query_params.get("undone") == "1", elsewhere=not leads(nest, next_),
        passkeys=nest.answered("keys.panel"), keys_base=nest.lookup("keys.panel", None) or "", shortest=nest.module_state["auth"]["min_password_length"],
    )  # fmt: skip
    page.headers["Cache-Control"] = "no-store"
    return page


def _handed(nest: Any, db: Any, user_id: int) -> bool:
    """Whether the account comes in by a keeper's hand-off, which is the step too."""
    with db.session() as s:
        return bool(nest.settings.get("auth.handoff_key")) and bool(s.scalar(select(User.via_handoff).where(User.id == user_id)))


def leads(nest: Any, path: str) -> bool:
    """Whether a path of the site is the panel's, or of the step before it."""
    path, root, urls = urlsplit(path).path, nest.admin_root, nest.module_state["auth"]["urls"]
    return bool(root) and "/../" not in f"{path}/" and any(path == at or path.startswith(f"{at}/") for at in (root, urls["panel"]))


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


# (its code after #, as the password link's: sent to no server by the browser itself)
def way_link(request: Request, code: str) -> str:
    return f"{str(request.base_url).rstrip('/')}{request.app.state.nest.module_state['auth']['urls']['panel']}/way#{code}"


def _way_page(request: Request, *, status: int = 200, error: str = "") -> Response:
    from nest_auth.web import current_user  # noqa: PLC0415

    nest = request.app.state.nest
    page = render(request, "auth/way.html", status_code=status, error=error, here=current_user(request) is not None,
                  members=nest.lookup("keys.sign_in", None))
    page.headers["Cache-Control"] = "no-store"
    return page


@router.get("/panel/way")
def way_page(request: Request):
    """Where the link leads: to set the first way into the panel, signed in as the member it was made for."""
    if not on(request.app.state.nest):
        raise HTTPException(404)
    return _way_page(request)


@router.post("/panel/way")
def way_taken(request: Request, code: str = Form(""), db: Database = bound(Database)):
    from nest_auth.web import _failed, _paused, current_user, session_token  # noqa: PLC0415

    nest, t = request.app.state.nest, translator(request).scoped("auth")[0]
    if not on(nest):
        raise HTTPException(404)
    client = request.client.host if request.client else "-"
    counted = [(nest.module_state["auth"]["address_throttle"], f"way-link|{client}")]
    if paused := _paused(counted):
        page = _way_page(request, status=429, error=t("Too many attempts. Try again in {minutes} minutes.", minutes=max(1, paused // 60)))
        page.headers["Retry-After"] = str(paused)
        return page
    user = current_user(request)
    if user is None:  # (the link is as good as before: nothing was tried)
        return _way_page(request, status=401)
    try:
        if not user.entrusted:  # (its role was taken away meanwhile)
            raise AccountError(staff.LINK_GONE)
        take_way_link(db, code, user, session_token(request))
    except AccountError as e:
        if e.message == staff.LINK_GONE:
            _failed(counted)
        return _way_page(request, status=400, error=t(e.message))
    return RedirectResponse(address(request, _next(request, "")), status_code=303)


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
