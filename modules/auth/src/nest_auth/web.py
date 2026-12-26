"""Sign-in over HTTP: the middleware, the dependencies other modules use, the pages."""

from __future__ import annotations

import logging
import random
import time
from dataclasses import replace
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from nest_db import Database
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nest import bound, is_htmx, local_path, render, toast, translator
from nest.host import module_state
from nest.security import cookie_name
from nest_auth import permissions, sessions, staff, step
from nest_auth.sessions import WRONG_CURRENT, AccountError, CurrentUser
from nest_auth.streams import PATH as STREAM
from nest_auth.streams import Streams

log = logging.getLogger("nest.auth")
FAIL_DELAY = 0.5  # seconds a wrong password waits, and up to as much again: guessing slows

COOKIE = cookie_name("nest_session")  # NEST_COOKIE_SUFFIX: one machine, many applications
# no session looked up for these: static files, health probes, the language switch, the docs
# (the event stream is not skipped: a topic may be the signed-in user's own)
SKIP_PREFIXES = (
    "/assets/",
    "/healthz",
    "/_nest/health",
    "/_nest/language",
    "/_nest/docs",
    "/_nest/openapi",
)


# --- who is asking -----------------------------------------------------------------


class AuthMiddleware:
    """Resolves the session cookie once per request into ``request.state.user``; when the
    request slid the session forward, the answer gives the browser its cookie anew. In the
    admin panel a session the account's key alone opened is nobody's (``key_refused``)."""

    def __init__(self, app: ASGIApp, *, session_days: int, streams: Streams | None = None):
        self.app = app
        self.days = session_days
        self.streams = streams

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            user, renew = None, 0
            if "nest.vouched" in scope:  # in an engine: the worker found who it is (or no one)
                user, renew = sessions.from_vouch(scope["nest.vouched"])
            elif not scope["path"].startswith(SKIP_PREFIXES):
                user, renew = await self.who(scope)
            if user is not None:
                nest = scope["app"].state.nest
                inside = _in_panel(nest, scope["path"])
                asks = step.on(nest)
                if asks and (inside or (user.opened is not None and with_permissions(scope["app"], user).entrusted)):
                    step.forget(nest, user.id)  # what it may do is asked of the database at each step it takes
                user = with_permissions(scope["app"], user)
                if renew:
                    send = _renewing(scope, send, renew)
                if asks:
                    user = step.settle(nest, user)
                    if inside and user.asleep:
                        request = Request(scope)
                        if request.method != "POST" or is_htmx(request) or not by_browser(request):
                            await _not_open(request)(scope, receive, send)
                            return
                        undone = f"{nest.module_state['auth']['urls']['panel']}/undone"  # a form: not done, said there
                        scope = {**scope, "path": undone, "raw_path": undone.encode(), "query_string": b""}
                        scope.setdefault("state", {})["in_admin"] = inside = False
                    if inside and not user.entrusted:  # to them there is no panel: the site's own page of what is not there
                        scope = {**scope, "path": "/_nest/none", "raw_path": b"/_nest/none"}
                        scope.setdefault("state", {})["in_admin"] = False  # (said already, by its address)
                if user.via == "key" and inside and await run_in_threadpool(key_refused, nest, user):
                    user = None  # sent to sign in, where it reads why
            scope.setdefault("state", {})["user"] = user
            token = _cookie(scope, COOKIE) if user is not None and scope["path"] == STREAM else None
            if token and self.streams is not None:  # shut once the session ends
                await self.streams.run(sessions.token_id(token), self.app, scope, receive, send)
                return
        await self.app(scope, receive, send)

    async def who(self, scope: Scope) -> tuple[CurrentUser | None, int]:
        """The session's user: remembered (no thread, no database), else asked of the database;
        and the days its cookie is to be given anew for, if asking slid the session (else 0)."""
        token = _cookie(scope, COOKIE)
        if not token:
            return None, 0
        known = sessions.known(token)
        # (one with a role that gives rights is asked of the database each time: suspended, or its role
        # taken away, it is so at once in every process)
        # (and one that opened the panel: its roles may be held in a scope alone. A member with none who came in by a
        # passkey, which is that step, is remembered as the others)
        fresh = known is not None and (
            bool(known.roles) or (known.opened is not None and step.on(scope["app"].state.nest))
        ) and with_permissions(scope["app"], known).entrusted
        if known is not None and not fresh:
            return known, 0
        db = scope["app"].state.nest.bindings.get("nest.db")
        return await run_in_threadpool(sessions.user_and_slide, db, token, days=self.days, fresh=fresh)

    async def vouch(self, scope: Scope) -> str:
        """For an engine (auth.vouch): who the visitor is, as this worker finds it, written. The
        session slides here, but the answer is the engine's, passed on as it made it: so the
        engine is told to renew the cookie."""
        if scope["path"].startswith(SKIP_PREFIXES):
            return ""
        return sessions.to_vouch(*await self.who(scope))


def _renewing(scope: Scope, send: Send, days: int) -> Send:
    """``send``, giving the browser its session's cookie anew for ``days`` with the answer,
    unless the answer sets or deletes that cookie itself, or a shared cache may keep it (the
    next slide, an hour later, renews it then)."""
    token = _cookie(scope, COOKIE)

    async def renewing(message: Message) -> None:
        if token and message["type"] == "http.response.start":
            headers = Headers(raw=message.get("headers") or [])
            own = any(c.startswith(f"{COOKIE}=") for c in headers.getlist("set-cookie"))
            if not own and not _shareable(headers):
                carrier = Response()
                _set_cookie(scope["app"], carrier, token, days)
                cookie = carrier.headers["set-cookie"].encode("latin-1")
                message = {**message, "headers": [*headers.raw, (b"set-cookie", cookie)]}
        await send(message)

    return renewing


def _in_panel(nest: Any, path: str) -> bool:
    root = nest.admin_root
    return bool(root) and (path == root or path.startswith(root + "/"))


def _not_open(request: Request) -> Response:
    """The panel asked for by a session that did not take its step yet: sent to take it. A form a browser sent has a page
    of its own (step.panel_undone)."""
    target = step.from_panel(request, undone=request.method not in ("GET", "HEAD"))
    if is_htmx(request):
        return Response(status_code=401, headers={"HX-Redirect": target})
    if request.method == "GET" and "application/json" not in request.headers.get("accept", ""):
        return RedirectResponse(target, status_code=303)
    return Response(step.SHUT, status_code=401)


def key_only(nest: Any, user: CurrentUser) -> bool:
    """Whether an account with a role that gives rights has nothing but its key to come back with:
    the key then opens the panel too, or nobody could, and the panel says to set another way in. Never so
    where the panel has a step of its own: that asks for a way, whatever one signed in with."""
    return not step.on(nest) and _no_other_way(nest, user)


def _no_other_way(nest: Any, user: CurrentUser) -> bool:
    return user.entrusted and not permissions.other_way_in(nest, nest.bindings.get("nest.db"), user.id)


def key_refused(nest: Any, user: CurrentUser) -> bool:
    """Whether this session may not do what an account with such a role is trusted with (the panel,
    a new way in): its key alone opened it, and the account has a better way. Never so where the panel has a
    step of its own: that is asked, however one signed in."""
    return user.via == "key" and not step.on(nest) and user.entrusted and not _no_other_way(nest, user)


def _shareable(headers: Headers) -> bool:
    """Whether a shared cache may keep an answer: it says so (public, an age), or it is a file
    (it has a validator) and does not say it is private."""
    said = {w.strip().split("=")[0].lower() for w in ",".join(headers.getlist("cache-control")).split(",")}
    if said & {"private", "no-store"}:
        return False
    return bool(said & {"public", "max-age", "s-maxage"}) or "etag" in headers or "last-modified" in headers


def _set_cookie(app: Any, response: Response, token: str, days: int) -> None:
    """The session's cookie on ``response``, for ``days``: the same at sign-in and renewed."""
    response.set_cookie(
        COOKIE,
        token,
        max_age=days * 86400,
        httponly=True,
        samesite="lax",
        secure=app.state.nest.production,
        path="/",
    )


def _cookie(scope: Scope, name: str) -> str | None:
    for key, value in scope.get("headers", []):
        if key == b"cookie":
            jar = SimpleCookie()
            try:
                jar.load(value.decode("latin-1"))
            except Exception:  # noqa: BLE001 - a malformed cookie is no cookie
                continue
            if name in jar:
                return jar[name].value
    return None


def current_user(request: Request) -> CurrentUser | None:
    """A dependency: who is signed in, or None."""
    return getattr(request.state, "user", None)


def _sign_in_redirect(request: Request) -> HTTPException:
    state = module_state(request, "auth")
    login = state.get("login_url", "/login")
    if not _in_panel(request.app.state.nest, request.url.path):  # the panel is the team's: its own way in
        login = local_path(state["sign_in"], "") or login
    target = f"{login}{'&' if '?' in login else '?'}next={quote(request.url.path + ('?' + request.url.query if request.url.query else ''))}"
    if is_htmx(request):
        return HTTPException(401, "sign in", headers={"HX-Redirect": target})
    if request.method == "GET":
        return HTTPException(303, "sign in", headers={"Location": target})
    return HTTPException(401, "sign in required")


def require_user(request: Request) -> CurrentUser:
    """A dependency: the signed-in user; anyone else is sent to sign in."""
    user = current_user(request)
    if user is None:
        raise _sign_in_redirect(request)
    return user


def not_theirs(request: Request) -> HTTPException:
    """What is raised to a signed-in user whose role does not reach something: 403; and where the panel opens apart
    (``panel_step``), for one of the panel's pages, 404: a helper finds their own part, and nothing says there is more."""
    nest = request.app.state.nest
    if step.on(nest) and _in_panel(nest, request.url.path):
        return HTTPException(404)
    return HTTPException(403, "not allowed")


def by_browser(request: Request) -> bool:
    """Whether a page is asked for, or a form sent, by the browser itself: not data, nor a script's own request."""
    return (request.headers.get("sec-fetch-mode", "navigate") == "navigate"
            and "application/json" not in f"{request.headers.get('accept', '')} {request.headers.get('content-type', '')}")


def to_the_step(request: Request) -> HTTPException:
    """What is raised, outside the panel, to a member whose right is only waiting for the panel's step on this device
    (``CurrentUser.sleeps``): sent to take it, then back to the page. A form sent is not done by itself afterwards: the
    step's page says to press again. A script reads why (403)."""
    asked = request.method in ("GET", "HEAD")
    if asked and not is_htmx(request):
        back = str(request.scope.get("state", {}).get("url_prefix", "")) + request.url.path + (f"?{request.url.query}" if request.url.query else "")
    else:  # the page the button stood on
        back = step.came_from(request, "/")
    target = step.address(request, back) + ("" if asked else "&undone=1")
    if is_htmx(request):
        return HTTPException(401, step.SHUT, headers={"HX-Redirect": target})
    if by_browser(request):
        return HTTPException(303, step.SHUT, headers={"Location": target})
    return HTTPException(403, step.SHUT)


def refusal(request: Request, user: CurrentUser, *permissions: str, scopes: Any = None) -> HTTPException:
    """What is raised to one without any of ``permissions`` (in ``scopes``): the way to the step where that is all that is
    missing, else ``not_theirs``."""
    return to_the_step(request) if user.sleeps(*permissions, scopes=scopes) else not_theirs(request)


def with_permissions(app: Any, user: CurrentUser) -> CurrentUser:
    """The user with the permissions its roles hold (the app's matrix, read again when old)."""
    nest = getattr(getattr(app, "state", None), "nest", None)
    auth = nest.module_state.get("auth") if nest is not None else None
    matrix = auth.get("matrix") if auth else None
    if matrix is None:
        return user
    return with_rights(matrix, nest.bindings.get("nest.db"), user)


def with_rights(matrix: Any, db: Any, user: CurrentUser) -> CurrentUser:
    """The user with the rights of its roles, everywhere and in scopes (outside a request: the lookup
    ``auth.rights``, a CurrentUser)."""
    matrix.fresh(db)
    scoped, resting = matrix._held(db, user.id) if db is not None and user.id else ((), ())
    return replace(user, perms=matrix.holds(user.roles), scoped=scoped, resting=resting, giving=matrix.giving(),
                   scoped_perms=tuple((sc, matrix.holds(frozenset(roles | user.roles))) for sc, roles in scoped))


def require(*permissions: str) -> Any:
    """A dependency: a signed-in user holding one of ``permissions`` (the matrix's word)."""

    def check(request: Request, user: CurrentUser = Depends(require_user)) -> CurrentUser:
        if not user.can(*permissions):
            raise refusal(request, user, *permissions, scopes=())
        return user

    return check


def require_in(permission: str, scopes_of: Any) -> Any:
    """A dependency: a signed-in user holding ``permission`` everywhere, or in one of the scopes
    ``scopes_of(request)`` names (a world's: ("world:alfa", "game:voievodate"))."""

    def check(request: Request, user: CurrentUser = Depends(require_user)) -> CurrentUser:
        if user.can(permission):
            return user
        scopes = scopes_of(request)
        if scopes and user.can_in(scopes, permission):
            return user
        raise refusal(request, user, permission, scopes=scopes or ())

    return check


def require_somewhere(*permissions: str) -> Any:
    """A dependency: a signed-in user holding one of ``permissions`` everywhere or in any scope
    (a list it then sees only its part of)."""

    def check(request: Request, user: CurrentUser = Depends(require_user)) -> CurrentUser:
        if not user.can_anywhere(*permissions):
            raise refusal(request, user, *permissions)
        return user

    return check


def guard_page(page: Any) -> Any:
    """The admin panel's guard of a module's pages: a signed-in user with one of the roles it and
    its pages name, or holding its permission or any its module declares (each route may ask
    for more)."""
    roles = tuple(sorted(page.roles())) if hasattr(page, "roles") else (getattr(page, "role", "admin"),)
    permission = getattr(page, "permission", "") or ""
    module = getattr(page, "module", "")

    def check(request: Request, user: CurrentUser = Depends(require_user)) -> CurrentUser:
        if user.has(*roles) or (permission and user.can(permission)):
            return user
        declared = request.app.state.nest.permissions  # or any permission its module declares
        held = set(user.perms).union(*(p for _sc, p in user.scoped_perms))  # (anywhere: a scope's too)
        if any(spec.get("module") == module for name, spec in declared.items() if name in held):
            return user
        raise not_theirs(request)

    return check


def require_role(*roles: str) -> Any:
    """A dependency: a signed-in user with one of ``roles`` (admin has every role)."""

    def check(request: Request, user: CurrentUser = Depends(require_user)) -> CurrentUser:
        if not user.has(*roles):
            raise to_the_step(request) if user.awake is not None and user.awake.has(*roles) else not_theirs(request)
        return user

    return check


# --- the pages ---------------------------------------------------------------------


def safe_next(value: str | None) -> str:
    return local_path(value)


router = APIRouter()


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "auth")


def _signed_in(request: Request, token: str, target: str, user: CurrentUser) -> Response:
    response: Response
    if is_htmx(request):
        response = Response(status_code=200, headers={"HX-Redirect": target})
    else:
        response = RedirectResponse(target, status_code=303)
    _set_cookie(request.app, response, token, sessions.session_span(user, _state(request)["session_days"]))
    return response


def sign_in(
    request: Request, response: Response, user: CurrentUser, *, days: int | None = None, via: str = "",
    opened: bool = False,
) -> str:
    """Sign this browser in as ``user`` (another module's way in: a passkey, a device):
    a new session, its cookie on ``response``; ``days``: the session slides by these (a
    device's year) instead of the site's; ``via``: "key" when only the account's key was shown; ``opened``:
    what was shown is also the step the panel asks (a passkey: nest_auth.step).
    The token, whose SHA-256 is the session's id."""
    state = _state(request)
    db = request.app.state.nest.bindings.get("nest.db")
    span = days or state["session_days"]
    if opened:
        step.ask_before(request.app.state.nest, db, user.id)
    token = sessions.open_session(
        db, user, days=span, user_agent=request.headers.get("user-agent", ""), slide_days=days, via=via, opened=opened
    )
    _set_cookie(request.app, response, token, sessions.session_span(user, span))
    return token


def session_token(request: Request) -> str:
    """This browser's session token ("" when it has none)."""
    return request.cookies.get(COOKIE, "") or ""


def _form_page(request: Request, template: str, status: int, **values: Any) -> Response:
    # htmx swaps only 2xx answers, so a refused form is answered 200 to htmx.
    return render(
        request,
        template,
        fragment="form",
        status_code=200 if is_htmx(request) else status,
        **values,
    )


def _first_admin(request: Request, db: Any) -> bool:
    """Whether the next account registered here is the site's first and becomes its
    administrator: only where ``first_account_admin`` lets it (``auto``: in development,
    never in production, where the administrator is made from the command line)."""
    if sessions.count_users(db) != 0:
        return False
    mode = str(_state(request)["first_account_admin"] or "auto").lower()
    if mode == "auto":
        return not request.app.state.nest.production
    return mode == "yes"


def _can_register(request: Request, db: Any) -> bool:
    return bool(_state(request)["allow_registration"]) or _first_admin(request, db)


@router.get("/login")
def login_page(request: Request, next: str = "/", db: Database = bound(Database)):
    nest, user = request.app.state.nest, current_user(request)
    return render(
        request,
        "auth/login.html",
        next=safe_next(next),
        email="",
        error=None,
        can_register=_can_register(request, db),
        password_set=request.query_params.get("ready") == "1",  # come from the link that sets it
        # sent here from the panel with a session its key opened: told why, and the way by a passkey
        by_key=user is not None and key_refused(nest, user),
        keys_pages=(nest.lookup("keys.pages", None) or "").rstrip("/") if nest.answered("keys.pages") else None,
        # to the panel, where a helper may be a member with no email: they come in as they always do, then take its step
        members=nest.lookup("keys.sign_in", None) if step.on(nest) and step.leads(nest, safe_next(next)) else None,
    )


@router.post("/login")
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    next: str = Form("/"),
    db: Database = bound(Database),
):
    state = _state(request)
    target = safe_next(next)
    values = {"next": target, "email": email, "can_register": _can_register(request, db)}
    counted = _counters(request, email)
    if paused := _paused(counted):
        return _too_many(request, "auth/login.html", paused, **values)
    first = staff.never_in(db, email)
    user = sessions.authenticate(db, email, password)
    if user is None:
        _failed(counted)
        return _form_page(
            request,
            "auth/login.html",
            401,
            error=translator(request)("Wrong email or password."),
            **values,
        )
    for throttle, key in counted[:2]:  # the email's counts; the address keeps its own
        throttle.clear(key)
    step.ask_before(request.app.state.nest, db, user.id)
    token = sessions.open_session(
        db, user, days=state["session_days"], user_agent=request.headers.get("user-agent", ""), opened=True
    )
    if first:  # a staff account's first time: a module may offer it a better way in (a passkey), then on
        target = request.app.state.nest.lookup("auth.first_sign_in", {"user": user.id, "next": target}) or target
    return _signed_in(request, token, target, user)


# --- the link that sets a staff account's password, once ------------------------------------------


def password_link(request: Request, code: str) -> str:
    """The link's address: its code after #, which a browser sends to no server (nor a chat's preview)."""
    return f"{str(request.base_url).rstrip('/')}{_state(request)['urls']['password']}#{code}"


def _password_page(request: Request, status: int = 200, **values: Any) -> Response:
    page = render(request, "auth/password.html", status_code=status, **({"code": "", "error": None} | values))
    page.headers["Cache-Control"] = "no-store"
    return page


@router.get("/password")
def password_page(request: Request):
    return _password_page(request)


@router.post("/password")
def password_set(
    request: Request,
    code: str = Form(""),
    new: str = Form(""),
    again: str = Form(""),
    db: Database = bound(Database),
):
    """The password chosen by whoever the link was given to; then they sign in with it."""
    t, state = translator(request), _state(request)
    client = request.client.host if request.client else "-"
    counted = [(state["address_throttle"], f"password-link|{client}")]
    if paused := _paused(counted):
        page = _password_page(request, 429, code=staff.code_in(code), error=t(
            "Too many attempts. Try again in {minutes} minutes.", minutes=max(1, paused // 60)))
        page.headers["Retry-After"] = str(paused)
        return page
    if new != again:
        return _password_page(request, 400, code=staff.code_in(code), error=t("The two new passwords differ."))
    try:
        user = staff.set_password(db, code, new, min_length=state["min_password_length"])
    except AccountError as e:
        gone = e.message == staff.LINK_GONE
        if gone:
            _failed(counted)
        return _password_page(request, 400, code="" if gone else staff.code_in(code), error=t(e.message, **e.params))
    # whoever held the account before keeps no other way in: its passkeys end with its sessions
    ended = request.app.state.nest.lookup("auth.ways_in_end", user.id)  # (lookup, not gather: a failure is an error here)
    permissions.record(db, user, "auth.password", f"account:{user.id}",
                       after="set by its link, its passkeys ended" if ended else "set by its link")
    log.info("password set by its link: account %s", user.id)
    root = request.app.state.nest.admin_root
    return RedirectResponse(f"{state['urls']['login']}?ready=1{f'&next={quote(root)}/' if root else ''}", status_code=303)


def _counters(request: Request, email: str) -> list[tuple[Any, str]]:
    """The counts a sign-in is weighed against: the email from this address, the account
    from any address, the address for any account (in that order)."""
    state = _state(request)
    client = request.client.host if request.client else "-"
    who = sessions.normalize_email(email)
    return [
        (state["throttle"], f"{who}|{client}"),
        (state["account_throttle"], f"account|{who}"),
        (state["address_throttle"], f"address|{client}"),
    ]


def _paused(counted: list[tuple[Any, str]]) -> int:
    """The pause's length in seconds, if one of the counts is past its limit; else 0."""
    return max((t.window for t, key in counted if t.blocked(key)), default=0)


def _failed(counted: list[tuple[Any, str]]) -> None:
    for throttle, key in counted:
        throttle.fail(key)
        if key.startswith("account|") and throttle.blocked(key):
            log.warning("sign-in: an account is paused after %d wrong passwords", throttle.limit)
    time.sleep(FAIL_DELAY * (1 + random.random()))  # noqa: S311 - a delay, not a secret


def _too_many(request: Request, template: str, seconds: int, **values: Any) -> Response:
    minutes = max(1, seconds // 60)
    response = _form_page(
        request,
        template,
        429,
        error=translator(request)(
            "Too many attempts. Try again in {minutes} minutes.", minutes=minutes
        ),
        **values,
    )
    response.headers["Retry-After"] = str(seconds)
    return response


@router.post("/logout")
def logout(request: Request, db: Database = bound(Database)):
    token = request.cookies.get(COOKIE)
    if token:
        sessions.close_session(db, token)
    response: Response
    if is_htmx(request):
        response = Response(status_code=200, headers={"HX-Redirect": "/"})
    else:
        response = RedirectResponse("/", status_code=303)
    response.delete_cookie(COOKIE, path="/")
    return response


@router.get("/account")
def account_page(request: Request, saved: str = "", user: CurrentUser = Depends(require_user)):
    """A member's own account: their name, their password, their sessions."""
    return render(request, "auth/account.html", me=user, saved=saved, error=None)


def _account_again(request: Request, user: CurrentUser, error: str) -> Response:
    return render(request, "auth/account.html", me=user, saved="", error=error, status_code=400)


def _name_refused(request: Request, why: str) -> str:
    """What a member reads of a name they may not take (sessions.name_problem)."""
    t = translator(request)
    if why == "length":
        return t("A name has {a} to {b} characters.", a=sessions.NAME_MIN, b=sessions.NAME_MAX)
    if why == "address":
        return t("A name is neither an email nor an address.")
    if why == "reserved":
        return t("This name is kept for those who look after the site: choose another.")
    if why == "mixed":
        return t("A name is written with the letters of one alphabet.")
    return t("Another account already has this name: choose another.")


@router.post("/account/name")
def account_name(
    request: Request,
    name: str = Form(""),
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    state = _state(request)
    unique, reserved = bool(state["unique_names"]), str(state["reserved_names"] or "")
    if unique or reserved:
        name = sessions.tidy_name(name)
    # (no name: the account goes by what the application knows it as; its own again: as it was)
    if name not in ("", user.name) and (
        why := sessions.name_problem(
            db, name, user=user, unique=unique, reserved=reserved, nest=request.app.state.nest
        )
    ):
        return _account_again(request, user, _name_refused(request, why))
    if not (unique and name):
        sessions.rename(db, user.id, name)
    elif not sessions.rename_alone(db, user.id, name, nest=request.app.state.nest):
        return _account_again(request, user, _name_refused(request, "taken"))
    toast(request, translator(request)("Your name is saved."))
    return RedirectResponse(f"{_state(request)['urls']['account']}?saved=name", status_code=303)


@router.post("/account/password")
def account_password(
    request: Request,
    current: str = Form(""),
    new: str = Form(""),
    again: str = Form(""),
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    if not user.email:  # who comes in by another site has no password for this one (the panel's is changed there)
        raise HTTPException(404)
    t = translator(request)
    if new != again:
        return _account_again(request, user, t("The two new passwords differ."))
    counted = _counters(request, user.email)[1:2]  # guessing the current password: the account's
    if paused := _paused(counted):
        return _account_again(
            request,
            user,
            t("Too many attempts. Try again in {minutes} minutes.", minutes=max(1, paused // 60)),
        )
    try:
        sessions.change_password(
            db, user.id, current, new, min_length=_state(request)["min_password_length"]
        )
    except AccountError as e:
        if e.message == WRONG_CURRENT:
            _failed(counted)
        return _account_again(request, user, t(e.message, **e.params))
    sessions.close_other_sessions(db, user.id, request.cookies.get(COOKIE, ""))  # here stays in
    toast(
        request,
        translator(request)("Your password is changed; you are signed out everywhere else."),
    )
    return RedirectResponse(f"{_state(request)['urls']['account']}?saved=password", status_code=303)


@router.post("/account/sessions")
def account_sessions(
    request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """Sign out everywhere, here too."""
    sessions.close_all_sessions(db, user.id)
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(COOKIE, path="/")
    return response


@router.get("/register")
def register_page(request: Request, db: Database = bound(Database)):
    if not _can_register(request, db):
        raise HTTPException(404)
    return render(
        request,
        "auth/register.html",
        email="",
        name="",
        error=None,
        first=_first_admin(request, db),
    )


@router.post("/register")
def register(
    request: Request,
    email: str = Form(""),
    name: str = Form(""),
    password: str = Form(""),
    db: Database = bound(Database),
):
    if not _can_register(request, db):
        raise HTTPException(404)
    state = _state(request)
    first = _first_admin(request, db)
    client = request.client.host if request.client else "-"
    tries = (state["register_throttle"], f"register|{client}")
    if not first and tries[0].blocked(tries[1]):
        return _too_many(
            request, "auth/register.html", tries[0].window, email=email, name=name, first=first
        )
    if not first:  # every try counts: an address makes only so many accounts an hour
        tries[0].fail(tries[1])
    unique, reserved = bool(state["unique_names"]), str(state["reserved_names"] or "")
    if unique or reserved:
        name = sessions.tidy_name(name)
    if not first and name and (
        why := sessions.name_problem(db, name, unique=unique, reserved=reserved, nest=request.app.state.nest)
    ):
        return _form_page(request, "auth/register.html", 400, email=email, name=name,
                          error=_name_refused(request, why), first=first)
    try:
        user = sessions.create_user(
            db,
            email,
            password,
            name=name,
            roles=("admin",) if first else (),
            min_length=state["min_password_length"],
        )
    except AccountError as e:
        return _form_page(
            request,
            "auth/register.html",
            400,
            email=email,
            name=name,
            error=translator(request)(e.message, **e.params),
            first=first,
        )
    token = sessions.open_session(
        db, user, days=state["session_days"], user_agent=request.headers.get("user-agent", ""), opened=True
    )
    # where a new account goes: the application's choice (a game: its play page), else home
    target = safe_next(str(state["after_register"] or "/"))
    return _signed_in(request, token, target, user)


@router.get("/handoff")
def handoff_sign_in(request: Request, t: str = "", next: str = "/admin/", db: Database = bound(Database)):
    """A keeper's hand-off: a token signed with this site's hand-off key signs the browser in
    as the account it names, with the roles it gives (among ``handoff_roles``); good once."""
    from datetime import timedelta  # noqa: PLC0415

    from sqlalchemy import delete  # noqa: PLC0415
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    from nest_auth import handoff  # noqa: PLC0415
    from nest_auth.models import Handoff, utcnow  # noqa: PLC0415

    settings = request.app.state.nest.settings
    key = str(settings.get("auth.handoff_key") or "")
    body = handoff.read(key, t)
    if body is None:
        raise HTTPException(403, "This sign-in link is not valid, or it has ended.")
    try:
        with db.session() as s, s.begin():
            s.execute(delete(Handoff).where(Handoff.at < utcnow() - timedelta(days=1)))
            s.add(Handoff(nonce=str(body["j"])[:64], at=utcnow()))
    except IntegrityError:
        raise HTTPException(403, "This sign-in link was already used.") from None
    managed = {r.strip() for r in str(settings.get("auth.handoff_roles") or "").split(",") if r.strip()}
    try:
        user = sessions.handoff_account(db, str(body["e"]), str(body.get("n") or ""), set(body.get("r") or ()), managed,
                                        _state(request)["matrix"].fresh(db).giving())
    except sessions.HandoffRefused:
        log.warning("hand-off refused: an account with that email was not made by a hand-off "
                    "(nest auth allow-handoff APP EMAIL, if it is to be)")
        raise HTTPException(
            403, "An account with this email exists on this site and was not made by a hand-off: it cannot be signed in this way."
        ) from None
    if user is None:
        raise HTTPException(403, "This account may not sign in.")
    log.info("hand-off sign-in: account %s, roles %s", user.id, ",".join(sorted(user.roles)))
    response = RedirectResponse(safe_next(next), status_code=303)
    sign_in(request, response, user, opened=True)
    return response
