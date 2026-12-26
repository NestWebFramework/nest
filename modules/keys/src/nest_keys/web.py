"""The keys module's pages (Romanian addresses under its route, /intrare in Voievodate):

/                start: play (the site's own first step), or come back with a passkey or
                 the key
/cheie           the key's link lands here (the code after # is read by the page, never
                 sent in the address); the code typed or pasted
/cheie/oprire    the key of an account that gets no new one (it has a role) stopped
/cheie/noua.json a new key for the account page to show (link, QR code, code), then
                 /cheie/salvata.json once its player kept it; beside it the other devices
                 may be signed out (/dispozitive/iesire-toate.json)
/nou             a new account, for a site without its own first step (a name)
/cont            the account: how one comes back, a passkey, a new key, the other devices,
                 one's data downloaded (/cont/date), the account deleted (/cont/sterge)
/invitatie       a one-time invitation's link lands here (its code after #, as the key's):
                 a new account with the invitation's role
/acces           a passkey offered as an account comes in by its password (?next=)
/acces/...       passkeys (JSON, for the page's script); /acces/panou: the panel's own step
                 (nest_auth.step), by a passkey of the account signed in already
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from nest_auth import (
    act,
    current_user,
    key_refused,
    may_add,
    name_for_new,
    other_way_in,
    panel_asks,
    session_token,
    sign_in,
    way_added,
)
from nest_auth.step import leads
from nest_db import Database

from nest import bound, local_path, render, toast, translator
from nest.host import module_state
from nest_keys import service

FOR_PANEL = ("/acces/inregistrare/optiuni", "/acces/inregistrare", "/acces/panou/optiuni", "/acces/panou")


def _for_panel(request: Request) -> None:
    """Where passkeys only open the panel (``panel_only``), nothing else of this module is there."""
    if _st(request)["panel_only"] and not request.url.path.endswith(FOR_PANEL):
        raise HTTPException(404)


router = APIRouter(dependencies=[Depends(_for_panel)])
log = logging.getLogger("nest.keys")


def _st(request: Request) -> dict[str, Any]:
    return module_state(request, "keys")


def _base(request: Request) -> str:
    return _st(request)["base"]


def _client(request: Request) -> str:
    return request.client.host if request.client else "-"


def key_link(request: Request, code: str) -> str:
    """The key as a link: the code after #, which browsers never send to the server."""
    return f"{str(request.base_url).rstrip('/')}{_base(request)}/cheie#{code}"


def _device(request: Request, response: Response, user: Any, via: str = "", opened: bool = False) -> None:
    """Sign this browser in as ``user`` (a device's session, sliding for a year); ``via``: "key"
    when the key alone did it; ``opened``: a passkey did that is also the panel's step (passkeys.opens)."""
    sign_in(request, response, user, days=int(_st(request)["device_days"] or 365), via=via, opened=opened)


def _tried(request: Request) -> int:
    """Seconds to wait when this address has tried too many keys or passkeys; else 0."""
    t = _st(request)["tries"]
    return t.window if t.blocked(f"keys|{_client(request)}") else 0


def _failed(request: Request) -> None:
    _st(request)["tries"].fail(f"keys|{_client(request)}")


def _after(request: Request) -> str:
    return str(_st(request)["after"] or "/")


def _next(request: Request, given: Any) -> str:
    """Where one who came in goes on, when it is the panel or the step before it (a helper with no email, sent here from
    there); else "" (the site's own place)."""
    nest = request.app.state.nest
    path = local_path(str(given or ""), "") if panel_asks(nest) else ""
    return path if path and leads(nest, path) else ""


def _in_app(request: Request) -> bool:
    """A social app's own browser (Facebook, Instagram…): its pages say how to keep the account."""
    return service.in_app(request.headers.get("user-agent", ""))


# --- start, and coming back with the key ------------------------------------------------


@router.get("")
@router.get("/")
def start(request: Request):
    again = request.query_params.get("acces") == "1"  # signed in by the key, now by a passkey (for the panel)
    next_ = _next(request, request.query_params.get("next"))
    if current_user(request) is not None and not again:
        return RedirectResponse(next_ or f"{_base(request)}/cont", status_code=303)
    return render(
        request,
        "keys/start.html",
        play=str(_st(request)["play"] or "/"),
        base=_base(request),
        error="",
        deleted=request.query_params.get("sters") == "1",
        opens=opens_accounts(request) and not again and not next_,
        next=next_,
        in_app=_in_app(request),
    )


@router.get("/cheie")
def enter_key_page(request: Request):
    return render(request, "keys/enter.html", base=_base(request), error="", next="")


@router.post("/cheie")
def enter_key(request: Request, cod: str = Form(""), next: str = Form(""), db: Database = bound(Database)):
    next_ = _next(request, next)
    if wait := _tried(request):
        return render(
            request,
            "keys/enter.html",
            status_code=429,
            base=_base(request),
            next=next_,
            error=f"wait:{wait // 60 or 1}",
        )
    user = service.by_key(db, service.code_in(cod))  # the code, the whole link or the key's file pasted
    if user is None:
        _failed(request)
        return render(
            request, "keys/enter.html", status_code=400, base=_base(request), next=next_, error="wrong"
        )
    response = RedirectResponse(next_ or _after(request), status_code=303)
    _device(request, response, user, via="key")
    return response


# --- a new account ---------------------------------------------------------------------


class TooMany(Exception):
    """Too many new accounts from this address today."""


class Closed(TooMany):
    """This site makes no new accounts here (``new_accounts`` off, or none a day). A TooMany,
    so a caller that refuses on that refuses on this too."""


def opens_accounts(request: Request) -> bool:
    """Whether this module makes new accounts: ``new_accounts`` on and some allowed a day."""
    st = _st(request)
    return not st["panel_only"] and bool(st["accounts_open"]) and int(st["per_day"] or 0) > 0


def start_account(request: Request, db: Any, name: str = "") -> tuple[Response, str, Any]:
    """For a site's own first step (a game naming a character): a new account signed in on
    this browser, its key's code, and the account. Raises TooMany past the day's limit for
    the address. The account takes the name unless the site's rules for names refuse it (another
    has it): then it has none of its own. The response carries the session's cookie: copy it onto yours."""
    st = _st(request)
    if not opens_accounts(request):
        raise Closed()
    key = f"new|{_client(request)}"
    if st["new_accounts"].blocked(key):
        raise TooMany()
    st["new_accounts"].fail(key)
    user, code = service.start(db, name_for_new(request.app.state.nest, db, name))
    response = Response()
    _device(request, response, user)
    return response, code, user


def starter(request: Request, db: Any, name: str = "") -> dict:
    """For another module, through ``keys.starter``: {"response" (carries the session's
    cookie), "user", "code", "link"}. Raises TooMany."""
    response, code, user = start_account(request, db, name)
    return {"response": response, "user": user, "code": code, "link": key_link(request, code)}


def show_key(request: Request, code: str, status: int = 200) -> Response:
    link = key_link(request, code)
    page = render(
        request,
        "keys/key.html",
        status_code=status,
        code=code,
        link=link,
        qr=service.qr_svg(link),
        base=_base(request),
        in_app=_in_app(request),
    )
    page.headers["Cache-Control"] = "no-store"  # the key, shown once: never kept by a cache
    return page


@router.post("/nou")
def new_account(request: Request, nume: str = Form(""), db: Database = bound(Database)):
    """A new account for a site without a first step of its own (a game makes it as the
    character is named, through ``keys.starter``)."""
    if current_user(request) is not None:
        return RedirectResponse(f"{_base(request)}/cont", status_code=303)
    if not opens_accounts(request):
        raise HTTPException(403, "This site makes no new accounts here.")
    try:
        response, code, _user = start_account(request, db, nume)
    except TooMany:
        return render(
            request,
            "keys/start.html",
            status_code=429,
            base=_base(request),
            play=str(_st(request)["play"] or "/"),
            error="many",
            opens=True,
            in_app=_in_app(request),
        )
    page = show_key(request, code)
    for header, value in response.raw_headers:
        if header == b"set-cookie":
            page.raw_headers.append((header, value))
    return page


# --- the account -----------------------------------------------------------------------


def entrusted(request: Request, user_id: int) -> bool:
    """Whether the account has a role that gives rights (asked of the database, not remembered)."""
    return bool(request.app.state.nest.lookup("auth.entrusted", user_id))


def may_key(request: Request, user: Any) -> bool:
    """Whether the account may make a key: any without an email; one with an email where the site
    says so (``key_with_email``). Not one with a role that gives rights: a key is a link, good for
    a year on any device that opens it; except where the panel asks a step of its own, which no key takes, one
    with no email, that has nothing else to come in with."""
    if entrusted(request, user.id) and (getattr(user, "email", None) or not panel_asks(request.app.state.nest)):
        return False
    return not getattr(user, "email", None) or bool(_st(request)["key_with_email"])


@router.get("/cont")
def account(request: Request, db: Database = bound(Database)):
    from nest_keys import passkeys

    user = current_user(request)
    if user is None:
        return RedirectResponse(f"{_base(request)}/", status_code=303)
    key, trusted = service.key_of(db, user.id), entrusted(request, user.id)
    keeps, step = may_key(request, user), panel_asks(request.app.state.nest)
    return render(
        request,
        "keys/account.html",
        key_kept=bool(key and key.saved),
        passkeys=len(passkeys.of(db, user.id)),
        with_email=bool(getattr(user, "email", None)),  # an account with an email and a password (one made by hand)
        may_key=keeps,
        entrusted=trusted,  # it gets no key (but where the panel has its step); one of before still signs in, till stopped here
        opens_panel=step and trusted and not user.asleep,  # (the way to its own ways into the panel)
        asleep=user.asleep,  # its role waits for the panel's step on this device
        may_add=not user.asleep or may_add(request, user),  # (so does another way into it)
        key_stops=trusted and not keeps and key is not None and other_way_in(request.app.state.nest, db, user.id),
        by_key=key_refused(request.app.state.nest, user),  # (a new way in is not set with the key alone)
        # a role beyond an invitation's: the key opens that work too, said beside it
        key_opens_more=not step and bool(set(user.roles) - set(service.roles_allowed(_st(request)["invite_roles"]))),
        signed_out=request.query_params.get("iesit") == "1",
        is_admin="admin" in user.roles,
        base=_base(request),
        in_app=_in_app(request),
    )


# --- one's own data, and one's own account's end ------------------------------------------


def _busy(request: Request, user: Any) -> int:
    """Seconds to wait when this account has downloaded or tried deleting too often; else 0.
    Each call counts."""
    t, key = _st(request)["account_actions"], f"account|{user.id}"
    if t.blocked(key):
        return t.window
    t.fail(key)
    return 0


@router.post("/cont/date")
def my_data(request: Request, db: Database = bound(Database)):
    """What the site keeps of this account, as a JSON file to download."""
    import json

    user = current_user(request)
    if user is None:
        raise HTTPException(403)
    if wait := _busy(request, user):
        raise HTTPException(429, translator(request)("Too many tries. Wait {n} minutes.", n=wait // 60 or 1))
    data = service.export(db, user.id, _st(request)["export"](user.id))
    body = json.dumps(data, ensure_ascii=False, indent=1)
    return Response(body, media_type="application/json; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="account-{user.id}.json"',
        "Cache-Control": "no-store",
    })


def _delete_page(request: Request, user: Any, error: str = "", status: int = 200, trusted: bool = False) -> Response:
    return render(request, "keys/delete.html", status_code=status, base=_base(request),
                  is_admin="admin" in user.roles, entrusted=trusted, error=error)


@router.get("/cont/sterge")
def delete_page(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse(f"{_base(request)}/", status_code=303)
    return _delete_page(request, user, trusted=entrusted(request, user.id))


@router.post("/cont/sterge")
def delete_account(request: Request, cuvant: str = Form(""), db: Database = bound(Database)):
    """The account deleted by its owner, as the purge deletes one (the modules holding its
    data hear account.forget), this browser signed out. Never an administrator's, nor one with
    another role that gives rights: an administrator takes the role away first."""
    from nest_auth.web import COOKIE

    user = current_user(request)
    if user is None:
        raise HTTPException(403)
    if "admin" in user.roles or entrusted(request, user.id):
        return _delete_page(request, user, "admin", 403, trusted=True)
    if wait := _busy(request, user):
        return _delete_page(request, user, f"wait:{wait // 60 or 1}", 429)
    if not service.confirmed(cuvant):
        return _delete_page(request, user, "word", 400)
    service.remove(db, user.id, _st(request)["forget"])
    log.info("account %s deleted by its owner", user.id)
    after = str(_st(request)["after_delete"] or "")
    toast(request, translator(request)("Your account is deleted, with everything of it."))
    response = RedirectResponse(after or f"{_base(request)}/?sters=1", status_code=303)
    response.delete_cookie(COOKIE, path="/")
    return response


# --- one-time invitations ------------------------------------------------------------------


def invite_link(request: Request, code: str) -> str:
    """An invitation as a link: its code after #, as the key's."""
    return f"{str(request.base_url).rstrip('/')}{_base(request)}/invitatie#{code}"


def _invite_page(request: Request, error: str = "", status: int = 200) -> Response:
    return render(request, "keys/invite.html", status_code=status, base=_base(request), error=error,
                  adult_age=int(_st(request)["adult_age"] or 16))


@router.get("/invitatie")
def invite_page(request: Request):
    return _invite_page(request)


@router.post("/invitatie")
def invited(request: Request, cod: str = Form(""), adult: str = Form(""), db: Database = bound(Database)):
    """The invitation used: a new account with its role, signed in on this browser as a
    device, then to the play page as a new player goes. Its player says first they are of age;
    a group's invitation (good for many) counts against the address's new accounts of the day,
    as a start does, so a link posted anywhere is not a door for one machine's many accounts."""
    if wait := _tried(request):
        return _invite_page(request, f"wait:{wait // 60 or 1}", 429)
    st = _st(request)
    if not adult:
        return _invite_page(request, "adult", 400)
    invite = service.invite_of(db, cod.split("#")[-1])
    group = invite is not None and int(invite.uses or 1) > 1
    key = f"new|{_client(request)}"
    if group and st["new_accounts"].blocked(key):
        return _invite_page(request, "too_many", 429)
    try:
        user = service.use_invite(db, cod.split("#")[-1], allowed=service.roles_allowed(st["invite_roles"]),
                                  name_for=lambda name: name_for_new(request.app.state.nest, db, name))
    except service.InviteError as e:
        if e.code == "unknown":
            _failed(request)
        return _invite_page(request, e.code, 400)
    if group:  # an account made by a group's link: one of the network's new accounts of the day
        st["new_accounts"].fail(key)
    log.info("invitation used: account %s, role %s", user.id, ",".join(sorted(user.roles)))
    response = RedirectResponse(str(st["play"] or "/"), status_code=303)
    _device(request, response, user)
    return response


@router.post("/cheie/noua.json")
def new_key_json(request: Request, db: Database = bound(Database)):
    """A new key, for the page to show (its link, a QR code of it for another device's camera,
    the code; a file to download besides); the old one stops working. It counts as kept only
    once its player says so (/cheie/salvata.json: "I kept it", or the link copied, sent or
    downloaded), not by being made. Only for the signed-in owner, behind the form token; for an
    account with an email only where the site allows it (else it comes back by its email and password).
    ``others``: on how many other devices the account stays signed in, for the page to offer to sign them out
    (somebody may have learnt the old key); 0 with the first key, for there was none to learn."""
    user = current_user(request)
    if user is None or not may_key(request, user):
        raise HTTPException(403)
    first = service.first_key(db, user.id)
    code = service.new_key(db, user.id)
    link = key_link(request, code)
    others = 0 if first else service.others_in(db, user.id, session_token(request))
    return JSONResponse({"code": code, "link": link, "qr": service.qr_svg(link), "others": others},
                        headers={"Cache-Control": "no-store"})


@router.post("/cheie/oprire")
def stop_key(request: Request, db: Database = bound(Database)):
    """The key of an account with a role that gives rights stopped by its owner: it gets no new one, so
    a key someone else may have could not be replaced. Never its only way in."""
    user = current_user(request)
    if user is None or not entrusted(request, user.id) or not other_way_in(request.app.state.nest, db, user.id):
        raise HTTPException(403)
    with act(request, user, "keys.stop", f"account:{user.id}", ask_why=False) as a:  # (its own, by its owner)
        stopped = service.drop_key(db, user.id)
        if not stopped:
            a.refused("There was no key.")
    if stopped:
        toast(request, translator(request)("The key no longer works."))
    return RedirectResponse(f"{_base(request)}/cont", status_code=303)


@router.post("/cheie/salvata.json")
def key_saved_json(request: Request, db: Database = bound(Database)):
    """The key shown is kept (its player said so, or copied, sent or downloaded it): for the
    page's script, which stays where it is."""
    user = current_user(request)
    if user is None:
        raise HTTPException(403)
    service.mark_saved(db, user.id)
    return {"ok": True}


@router.post("/cheie/salvata")
def key_saved(request: Request, db: Database = bound(Database)):
    user = current_user(request)
    if user is None:
        raise HTTPException(403)
    service.mark_saved(db, user.id)
    return RedirectResponse(_after(request), status_code=303)


@router.post("/dispozitive/iesire-toate")
def sign_out_others(request: Request, db: Database = bound(Database)):
    user = current_user(request)
    if user is None:
        raise HTTPException(403)
    service.sign_out_others(db, user.id, session_token(request))
    return RedirectResponse(f"{_base(request)}/cont?iesit=1", status_code=303)


@router.post("/dispozitive/iesire-toate.json")
def sign_out_others_json(request: Request, db: Database = bound(Database)):
    """The same, for the page that shows a new key and must keep it shown. ``passkeys``: the devices the account's
    passkeys were set on, which still come in by them."""
    from nest_keys import passkeys

    user = current_user(request)
    if user is None:
        raise HTTPException(403)
    service.sign_out_others(db, user.id, session_token(request))
    return JSONResponse({"ok": True, "passkeys": [p.name for p in passkeys.of(db, user.id)]},
                        headers={"Cache-Control": "no-store"})


# --- passkeys (WebAuthn): JSON for the page's script -------------------------------------


def _party(request: Request) -> tuple[str, str]:
    """The relying party's id (the site's host) and the origin the browser must report:
    the request's Origin, accepted only when it is this very host (Nest keeps the Host
    header to the allowed hosts)."""
    from urllib.parse import urlsplit

    host = (request.headers.get("host") or request.url.netloc).lower()
    origin = request.headers.get("origin") or ""
    if urlsplit(origin).netloc.lower() != host:
        raise HTTPException(403)
    return host.split(":")[0], origin


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except (ValueError, RuntimeError):  # (a form, read already for its token)
        raise HTTPException(400) from None
    if not isinstance(body, dict):
        raise HTTPException(400)
    return body


def _fail(e: Exception) -> JSONResponse:
    return JSONResponse({"ok": False, "why": str(e) or "refused"}, status_code=400)


def _may_register(request: Request, user: Any) -> None:
    """No passkey added by a session the key alone opened, where the key is not enough: it would
    make itself the better way in. Nor, where the panel asks a step of its own, by one that has not taken it
    (but for the first: nest_auth.may_add)."""
    if _st(request)["panel_only"] and not user.entrusted:
        raise HTTPException(404)  # (a member's own passkey would open nothing here)
    if user.asleep and not may_add(request, user):
        raise HTTPException(403, "The panel is not open on this device.")
    if key_refused(request.app.state.nest, user):
        raise HTTPException(403, "Sign in with your email and password, or with a passkey you have, first.")


@router.post("/acces/inregistrare/optiuni")
def passkey_register_options(request: Request, db: Database = bound(Database)):
    from nest_keys import passkeys

    user = current_user(request)
    if user is None:
        raise HTTPException(403)
    _may_register(request, user)
    rp_id, _ = _party(request)
    title = request.app.state.nest.title
    label = f"{title} · {user.name}" if user.name else f"{title} #{user.id}"
    return passkeys.register_options(db, user, rp_id, title, label)


@router.post("/acces/inregistrare")
async def passkey_register(request: Request, db: Database = bound(Database)):
    from starlette.concurrency import run_in_threadpool

    from nest_keys import passkeys

    user = current_user(request)
    if user is None:
        raise HTTPException(403)
    await run_in_threadpool(_may_register, request, user)
    rp_id, origin = _party(request)
    body = await _json(request)
    name = service.device_name(request.headers.get("user-agent", ""))
    try:
        await run_in_threadpool(
            passkeys.register,
            db,
            user,
            str(body.get("ticket") or ""),
            body.get("credential"),
            rp_id,
            origin,
            name,
        )
    except passkeys.PasskeyError as e:
        return _fail(e)
    response = JSONResponse({"ok": True})
    if user.entrusted and _panel_step(request):  # the device has just asked its owner: that is the step
        await run_in_threadpool(way_added, request, response, user, "passkey")
    return response


def _panel_step(request: Request) -> bool:
    return bool(module_state(request, "auth")["panel_step"])


@router.get("/acces")
def passkey_offer(request: Request, next: str = "/"):
    """A passkey offered as an account comes in by its password: set here, or not now."""
    user = current_user(request)
    if user is None:
        return RedirectResponse(f"{_base(request)}/", status_code=303)
    return render(request, "keys/offer.html", base=_base(request), next=local_path(next))


@router.post("/acces/optiuni")
def passkey_enter_options(request: Request, db: Database = bound(Database)):
    from nest_keys import passkeys

    rp_id, _ = _party(request)
    return passkeys.enter_options(db, rp_id)


@router.post("/acces")
async def passkey_enter(request: Request, db: Database = bound(Database)):
    from starlette.concurrency import run_in_threadpool

    from nest_keys import passkeys

    if wait := _tried(request):
        return JSONResponse(
            {"ok": False, "why": "wait", "minutes": wait // 60 or 1}, status_code=429
        )
    rp_id, origin = _party(request)
    body = await _json(request)
    try:
        user, opens = await run_in_threadpool(
            passkeys.enter, db, str(body.get("ticket") or ""), body.get("credential"), rp_id, origin
        )
    except passkeys.PasskeyError as e:
        _failed(request)
        return _fail(e)
    response = JSONResponse({"ok": True, "go": _after(request)})
    _device(request, response, user, opened=opens)
    return response


# --- the panel's step (nest_auth.step) by a passkey -----------------------------------------------------


def _stepping(request: Request) -> Any:
    user = current_user(request)
    if user is None or not user.entrusted or not _panel_step(request):
        raise HTTPException(404)
    return user


@router.post("/acces/panou/optiuni")
def panel_options(request: Request, db: Database = bound(Database)):
    from nest_keys import passkeys

    user = _stepping(request)
    rp_id, _ = _party(request)
    return passkeys.enter_options(db, rp_id, user.id)


@router.post("/acces/panou")
async def panel_enter(request: Request, db: Database = bound(Database)):
    """The step taken: the passkey must be of the account signed in, and the session goes on open."""
    from nest_auth import open_panel
    from starlette.concurrency import run_in_threadpool

    from nest_keys import passkeys

    user = _stepping(request)
    if wait := _tried(request):
        return JSONResponse({"ok": False, "why": "wait", "minutes": wait // 60 or 1}, status_code=429)
    rp_id, origin = _party(request)
    body = await _json(request)
    try:
        await run_in_threadpool(
            passkeys.enter, db, str(body.get("ticket") or ""), body.get("credential"), rp_id, origin, user.id)
    except passkeys.PasskeyError as e:
        _failed(request)
        return _fail(e)
    response = JSONResponse({"ok": True})
    await run_in_threadpool(open_panel, request, response, user)
    return response
