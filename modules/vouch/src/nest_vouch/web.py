"""The pages of both ends, under the module's route.

The site asked (vouch_to):
/ask              what the other site learns of a member and what it does not; their yes or no
/role             (that site's server alone) what a member is trusted with now, in one word
/waiting          how much waits for the one signed in on the other site, for a page of this one

The site that asked (vouch_from):
/                 the sites one may sign in from
/start/<site>     to that site, with a random state this browser keeps in a cookie
/back             the note read; signed in, or on to one of the two below
/name             the name others see: before the first sign-in, or changed later
/have             "I already have a name here": the member never seen, linked to the account another site opens
/link             another site linked to the account signed in, after asking
/linked           the account's sites, each to unlink but the last way in
/waits            whether a site may be told how much waits here (a form); (its server alone) how much does
/join             "I have another account here": to the site that opens the other one, asked by a form
/join/sure        both accounts named and what happens said; at the yes the other is made one with this one

One cookie carries the way from step to step, signed by this site: which step (``p``), until when
(``x``) and its values. Another holds the step of the name, for one may go to a second site from
it. Every answer is kept by no cache and gives no referrer.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import timedelta
from ipaddress import ip_address, ip_network
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from nest_auth import (
    HELD_DAYS,
    NAME_MAX,
    NAME_MIN,
    AccountError,
    CurrentUser,
    JoinRefused,
    active_user,
    current_user,
    held_by,
    join_accounts,
    join_problem,
    key_refused,
    name_problem,
    other_way_in,
    panel_asks,
    remove_account,
    rename_alone,
    require_user,
    session_token,
    sign_in,
    tidy_name,
    token_id,
    told_by,
    unjoined,
    users_by_ids,
)
from nest_db import Database

from nest import bound, local_path, render, toast, translator
from nest.host import module_state
from nest.security import cookie_name
from nest_vouch import notes, roles, service, waits
from nest_vouch.models import utcnow
from nest_vouch.sites import Site

log = logging.getLogger("nest.vouch")
router = APIRouter()
COOKIE = cookie_name("nest_vouch")
NAMING = cookie_name("nest_vouch_name")  # who is choosing a name here, kept while another site is asked
WAITING = cookie_name("nest_vouch_ask")  # (apart: one site may be asked while it asks another)
MINUTES = 15  # a sign-in begun is finished within these


def _st(request: Request) -> dict[str, Any]:
    return module_state(request, "vouch")


def _client(request: Request) -> str:
    """The address the counts are kept by: of an IPv6 one its network, for a home has all of it."""
    host = request.client.host if request.client else "-"
    try:
        ip = ip_address(host)
    except ValueError:
        return host
    return str(ip_network((int(ip), 64), strict=False)) if ip.version == 6 and ip.ipv4_mapped is None else host


def _quiet(response: Response) -> Response:
    """Kept nowhere, and the address it had told to nobody."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _page(request: Request, template: str, status: int = 200, **values: Any) -> Response:
    return _quiet(render(request, f"vouch/{template}.html", status_code=status, base=_st(request)["base"], **values))


def _to(address: str) -> Response:
    return _quiet(RedirectResponse(address, status_code=303))


def _refused(request: Request, why: str, status: int = 403, **values: Any) -> Response:
    """A refusal said plainly: ``why`` is one of refused.html's."""
    page = _page(request, "refused", status, why=why, **{"site": None, "minutes": 0, "naming": False, **values})
    if status == 429:
        page.headers["Retry-After"] = str(60 * values["minutes"])
    return page


def _too_many(request: Request, throttle: Any) -> Response:
    return _refused(request, "wait", 429, minutes=max(1, throttle.window // 60))


# --- what this browser is in the middle of -----------------------------------------------------


def _keep(request: Request, response: Response, step: str, name: str = COOKIE, **values: Any) -> Response:
    said = json.dumps({"p": step, "x": int(time.time()) + MINUTES * 60, **values}, separators=(",", ":"))
    response.set_cookie(
        name,
        _st(request)["host"].sign(urlsafe_b64encode(said.encode()).decode()),
        max_age=MINUTES * 60,
        httponly=True,
        samesite="lax",
        secure=request.app.state.nest.production or request.url.scheme == "https",
        path="/",
    )
    return response


def _kept(request: Request, step: str, name: str = COOKIE) -> dict[str, Any] | None:
    cookie = request.cookies.get(name, "")
    said = _st(request)["host"].unsign(cookie) if cookie.isascii() else None
    if said is None:
        return None
    body = json.loads(urlsafe_b64decode(said))  # (as this site wrote it: its signature holds)
    return body if body["p"] == step and body["x"] >= time.time() else None


def _drop(response: Response, name: str = COOKIE) -> Response:
    response.delete_cookie(name, path="/")
    return response


# --- the site asked ----------------------------------------------------------------------------


def _ask_address(request: Request, to: str, state: str) -> str:
    return f"{_st(request)['base']}/ask?{urlencode({'to': to, 'state': state})}"


def _receiver(request: Request, to: str, state: str) -> Site:
    site = _st(request)["receivers"]().get(to)
    if site is None or not site.usable or not notes.is_word(state):
        raise HTTPException(404)
    return site


def _sign_in_first(request: Request, to: str, state: str) -> Response:
    """To this site's own sign-in and back; ``waiting`` finds the way where that leads elsewhere."""
    own = local_path(_st(request)["sign_in"], "")
    if own:
        address = f"{own}{'&' if '?' in own else '?'}next={quote(_ask_address(request, to, state), safe='/')}"
    else:
        try:  # the accounts module's page, as it sends anyone to it
            require_user(request)
            address = ""
        except HTTPException as sent:
            address = (sent.headers or {}).get("Location", "")
    return _keep(request, _to(address or _ask_address(request, to, state)), "ask", WAITING, to=to, state=state)


def _barred(request: Request, db: Any, user_id: int) -> bool:
    """Asked now, of the database and of the application, whatever the session remembers."""
    return active_user(db, user_id) is None or bool(request.app.state.nest.lookup("vouch.refused", user_id))


def waiting(request: Request) -> dict[str, str] | None:
    """See nest_vouch.waiting."""
    kept = _kept(request, "ask", WAITING) if current_user(request) is not None else None
    site = _st(request)["receivers"]().get(kept["to"]) if kept else None
    return {"title": site.title, "url": _ask_address(request, site.slug, kept["state"])} if site and site.usable else None


def _too_weak(request: Request, user: CurrentUser) -> str:
    """Why this session tells no role: "asleep" (the panel is not open on this device, where it asks a step of its own),
    "key" (elsewhere: the account's key alone opened it); "" when it may."""
    if user.asleep:
        return "asleep"
    return "key" if user.via == "key" or key_refused(request.app.state.nest, user) else ""


def _role_kept(request: Request, db: Any, user: CurrentUser, site: Site) -> str:
    """The same, for one who has a role ``site`` would be told of; "" for everyone else."""
    pairs, why = _st(request)["roles_to"]().get(site.slug), _too_weak(request, user)
    return why if why and pairs and roles.word_for(db, pairs, user.id) else ""


def ways_to(request: Request) -> list[dict[str, str]]:
    """vouch.ways: the sites a member may go to with this account. Whoever has a role that is told there goes by the way
    that asks and tells it, also when they are signed in there already; the others to the site's first page."""
    st, user = _st(request), current_user(request)
    db, told, out = request.app.state.nest.bindings.get("nest.db"), st["roles_to"](), []
    for s in st["receivers"]().values():
        if s.usable:
            by_role = user is not None and s.begins and s.slug in told and roles.word_for(db, told[s.slug], user.id)
            out.append({"site": s.slug, "origin": s.origin, "title": s.title, "url": f"{s.begins}/{st['slug']}" if by_role else f"{s.origin}/"})
    return out


def way_to(ask: dict[str, Any]) -> dict[str, str] | None:
    """vouch.way: {"request", "site", "next"} → {"title", "url"}, straight to a page of a site one vouches to: whoever is
    signed in there is taken to it at once, the others by the question first. None where that is not known."""
    st = _st(ask["request"])
    s = st["receivers"]().get(str(ask.get("site")))
    if s is None or not s.usable or not s.begins:
        return None
    return {"title": s.title, "url": f"{s.begins}/{st['slug']}?{urlencode({'here': 1, 'next': local_path(str(ask.get('next') or '/'))})}"}


def _role_told(request: Request, db: Any, user: CurrentUser, site: Site) -> tuple[str, str]:
    """The word ``site`` is told of what this member is trusted with here, and the role as people here call it; ("", "")
    for none. Only from a session that could open the panel on this device: neither one opened by the account's key
    alone, nor one that has not taken the panel's own step."""
    pairs = _st(request)["roles_to"]().get(site.slug)
    if not pairs or _too_weak(request, user):
        return "", ""
    word = roles.word_for(db, pairs, user.id)
    # (the role they know themselves by, not one it includes)
    own = next((r for r, w in pairs if r in user.roles and w == word), "") or next((r for r, w in pairs if w == word), "")
    return word, own if word else ""


@router.get("/role")
def role_now(request: Request, db: Database = bound(Database)):
    """What a member is trusted with here now, told to the server of the site they went to and to nobody else: one
    word, or "none" (for a number that is nobody's too). It lists nobody and names nobody."""
    st, member = _st(request), request.headers.get(notes.MEMBER, "")
    told = st["roles_to"]()
    if not told or not notes.is_word(member):
        raise HTTPException(404)
    caller = st["caller"](request, about=member)
    site = st["receivers"]().get(caller) if caller in told else None
    if site is None or not site.usable:
        raise HTTPException(404)
    counted = f"vouch-role|{site.slug}"
    if st["role_asks"].blocked(counted):
        return _quiet(Response("Too many.", 429, media_type="text/plain", headers={"Retry-After": str(st["role_asks"].window)}))
    st["role_asks"].fail(counted)
    secret = str(st["host"].settings.get("subject_secret"))
    whose = next((uid for uid in request.app.state.nest.lookup("auth.entrusted", None) or ()
                  if notes.same(notes.subject(secret, site.slug, uid), member)), None)
    word = roles.word_for(db, told[site.slug], whose) if whose is not None and not _barred(request, db, whose) else ""
    return _quiet(Response(word or roles.NONE, media_type="text/plain"))


@router.get("/waiting")
def waiting_there(request: Request):
    """How much waits for the one signed in on the site of ``waits_from``: a number, asked by a page of this site."""
    st, user = _st(request), current_user(request)
    if user is None or st["waiting_there"].site() is None:
        raise HTTPException(404)
    return _quiet(JSONResponse({"n": st["waiting_there"].of(user.id)}))


@router.get("/ask")
def ask_page(request: Request, to: str = "", state: str = "", db: Database = bound(Database)):
    site, user = _receiver(request, to, state), current_user(request)
    if user is None:
        return _sign_in_first(request, to, state)
    if active_user(db, user.id) is None:
        return _refused(request, "barred")
    word, name = _role_told(request, db, user, site)
    page = _page(request, "ask", site=site, state=state, role={"word": word, "name": name} if word else None,
                 kept=_role_kept(request, db, user, site))
    # a browser holds a form's answer to the page's policy too: its yes may lead to that site alone
    csp = request.app.state.nest.csp
    page.headers["Content-Security-Policy"] = csp.replace("form-action 'self'", f"form-action 'self' {site.origin}")
    return page


@router.post("/ask")
def answered(
    request: Request, to: str = Form(""), state: str = Form(""), answer: str = Form(""), role: str = Form(""),
    db: Database = bound(Database)
):
    """``role``: the word the page said would be told. Another by now, or a page that said none: none is told."""
    st, user = _st(request), current_user(request)
    site = _receiver(request, to, state)
    if user is None:  # signed out meanwhile
        return _to(_ask_address(request, to, state))
    if answer != "yes":
        return _drop(_to(local_path(st["stay"])), WAITING)
    if _barred(request, db, user.id):
        return _refused(request, "barred")
    counted = f"vouch-note|{user.id}"
    if st["notes"].blocked(counted):
        return _too_many(request, st["notes"])
    st["notes"].fail(counted)
    secret = str(st["host"].settings.get("subject_secret"))
    word = _role_told(request, db, user, site)[0]
    note = notes.make(site.key, iss=st["slug"], aud=site.slug, sub=notes.subject(secret, site.slug, user.id), state=state,
                      role=word if word and word == role else "")
    log.info("vouched for account %s to %s", user.id, site.slug)
    return _drop(_to(f"{site.address}?t={note}"), WAITING)


# --- the site that asked -------------------------------------------------------------------------


def listed(base: str, issuers: dict[str, Site]) -> list[dict[str, Any]]:
    return [{"slug": s.slug, "title": s.title, "note": s.note, "open": s.usable, "start": f"{base}/start/{s.slug}"}
            for s in issuers.values()]


def shown(request: Request) -> list[dict[str, Any]]:
    """The sites one may sign in from, for a page."""
    return listed(_st(request)["base"], _st(request)["issuers"]())


def _issuers(request: Request) -> dict[str, Site]:
    found = _st(request)["issuers"]()
    if not found:
        raise HTTPException(404)
    return found


RECEIVES = [Depends(_issuers)]  # a site that takes nobody's word has none of the pages below


@router.get("")
@router.get("/")
def enter(request: Request, next: str = "/"):
    _issuers(request)
    if current_user(request) is not None:
        return _to(f"{_st(request)['base']}/linked")
    return _page(request, "enter", sites=shown(request), next=local_path(next))


@router.get("/start/{slug}")
def start(request: Request, slug: str, next: str = "/", have: str = "", here: str = "", db: Database = bound(Database)):
    """``here``: one who is signed in here already, by whatever way, goes straight to ``next``."""
    st, site = _st(request), _issuers(request).get(slug)
    if site is None or not site.usable:
        raise HTTPException(404)
    if here and current_user(request) is not None:
        return _to(local_path(next))
    # begun from the page of the name by one who has a name here already: what comes back is asked
    # about. That step over, or another site than those it offers: nothing is begun
    unnamed = _unnamed(request, db) if have else None
    if have and (unnamed is None or slug not in {s.slug for s in _others(request, db, *unnamed)}):
        return _to(f"{st['base']}/name")
    return _ask_there(request, site, next, have=bool(have))


def _ask_there(request: Request, site: Site, next: str, **values: Any) -> Response:
    """To the other site's question, with a state this browser keeps."""
    st, counted = _st(request), f"vouch-start|{_client(request)}"
    if st["starts"].blocked(counted):
        return _too_many(request, st["starts"])
    st["starts"].fail(counted)
    state = secrets.token_urlsafe(24)
    response = _to(f"{site.address}?{urlencode({'to': st['slug'], 'state': state})}")
    target = local_path(next)
    return _keep(request, response, "state", iss=site.slug, state=state, next=target if len(target) <= 500 else "/", **values)


def _may_link(request: Request, user: CurrentUser, *, here: bool = False) -> bool:
    """Not an account with a role that gives rights: another site's word would open all of it. But where the panel asks a
    step of its own (auth's ``panel_step``) that word opens none of them, so such a member links a site, never staff: themselves,
    signed in on this browser (``here``) with the panel open on it."""
    nest = request.app.state.nest
    if not nest.lookup("auth.entrusted", user.id):
        return True
    return here and not user.staff and panel_asks(nest) and not user.asleep


def _why_not_linked(request: Request, user: CurrentUser) -> str:
    """refused.html's word for an account ``_may_link`` said no to, signed in here."""
    return "asleep" if user.asleep and not user.staff and panel_asks(request.app.state.nest) else "entrusted"


def _why_not_given(request: Request, user: CurrentUser) -> str:
    """refused.html's word for a name another site is not linked to from outside: whoever looks after the site links it
    from within, where their panel is open."""
    return "from-inside" if _enters(request, user) and panel_asks(request.app.state.nest) else "entrusted"


def _may_join(request: Request, db: Any, user: CurrentUser) -> bool:
    """Whether this account may be made one with another of theirs: not one entrusted with something here. What another
    site told of it does not keep it from that, with the panel open here: it goes, and is told again as they come in from
    there."""
    return not user.staff and _may_link(request, user, here=True) and not held_by(db, user.id, by_hand=True)


def _why_not_joined(request: Request, db: Any, user: CurrentUser) -> str:
    """refused.html's word for an account ``_may_join`` said no to."""
    return "join-asleep" if user.asleep and not user.staff and not held_by(db, user.id, by_hand=True) else "join-entrusted"


def _enters(request: Request, user: CurrentUser) -> bool:
    """Whether another site's word may sign them in. Never a staff account; an administrator's (one given that role since,
    too) only where the panel asks a step of its own: until it is taken they come in as any member. Elsewhere they come in by
    the site's own sign-in alone."""
    return not user.staff and ("admin" not in user.roles or panel_asks(request.app.state.nest))


@router.get("/back", dependencies=RECEIVES)
def back(request: Request, t: str = "", db: Database = bound(Database)):
    st, began = _st(request), _kept(request, "state")
    counted = f"vouch-back|{_client(request)}"
    if st["refusals"].blocked(counted):
        return _too_many(request, st["refusals"])
    # the key is the one of the site this browser went to, never one the note asks for
    site = _issuers(request).get(began["iss"]) if began else None
    note = notes.read(site.key, t, iss=site.slug, aud=st["slug"]) if site is not None and site.usable else None
    if note is None or not notes.same(note["state"], began["state"]):
        _spent(request, db, t)
        if began:  # (without a sign-in begun here nothing was tried: another site's page may send such requests)
            st["refusals"].fail(counted)
        log.warning("a note was refused: %s", "not this browser's" if note or not began else "not signed, or ended")
        return _refused(request, "invalid", naming=_unnamed(request, db) is not None)
    if not service.use(db, note["j"]):
        st["refusals"].fail(counted)
        return _refused(request, "used", naming=_unnamed(request, db) is not None)

    role = {"r": notes.role(note), "rt": notes.role_at(note)}  # (kept through the steps below, signed as they are)
    iss, sub, target, user = site.slug, note["sub"], local_path(began["next"]), current_user(request)
    known = service.account_of(db, iss, sub)
    if began.get("have") and (user is None or user.id == known):
        return _has_a_name(request, db, site, sub, known)
    if "join" in began:
        if user is None or not _of_this_session(request, user, began["join"]):
            return _drop(_refused(request, "invalid"))
        if known == user.id:
            return _drop(_refused(request, "same", 409, site=site))
        if known is not None and not _free(request, db, known):
            return _other_account(request, db, user, known, iss, sub, target, role["r"])
        # (no account there to be joined: the site alone is linked, after the usual question)
    if user is not None:
        if known == user.id:
            _noted(request, {**role, "iss": iss, "sub": sub}, user.id, session_token(request))
            return _drop(_to(target))
        if known is not None and not _free(request, db, known):
            return _drop(_refused(request, "elsewhere", 409, site=site))
        if not _may_link(request, user, here=True):
            return _drop(_refused(request, _why_not_linked(request, user), site=site))
        return _keep(request, _to(f"{st['base']}/link"), "link", iss=iss, sub=sub, uid=user.id, next=target,
                     sought="join" in began, **role)
    if known is None:
        made = f"vouch-new|{_client(request)}"
        if st["new_accounts"].blocked(made):
            return _drop(_too_many(request, st["new_accounts"]))
        st["new_accounts"].fail(made)
        known = service.new_account(db, iss, sub)
    account = active_user(db, known)
    if account is None:
        return _drop(_refused(request, "closed"))
    if not _enters(request, account):
        return _drop(_refused(request, "entrusted", site=site))
    if not account.name:  # signed in once they have a name others can know them by
        return _keep(request, _drop(_to(f"{st['base']}/name")), "name", NAMING, uid=known, iss=iss, sub=sub, next=target, **role)
    log.info("account %s signed in on the word of %s", known, iss)
    return _come_in(request, account, target, {**role, "iss": iss, "sub": sub})


def _noted(request: Request, kept: dict[str, Any], user_id: int, token: str) -> None:
    """What the note this browser came with told of a role ("iss", "sub", "r" the word, "rt" when) made so here, for the
    account it is of now. Nothing of it keeps a member from coming in."""
    at = utcnow() - timedelta(seconds=max(0, time.time() - float(kept.get("rt") or 0)))
    try:
        st = _st(request)
        if not st["helpers"].noted(kept["iss"], kept["sub"], user_id, str(kept.get("r") or ""), at, token):
            t = translator(request).scoped("vouch")[0]
            toast(request, t("Your role from {site} is not here yet. Open the panel, or sign in with your password, then come in from {site} once more.",
                             site=_called(request, st["issuers"]()[kept["iss"]])), level="warning")
    except Exception:  # noqa: BLE001 - they come in as any member, with nothing opened
        log.exception("the role account %s came with was not written", user_id)


def _spent(request: Request, db: Any, t: str) -> None:
    """A note that came to a browser it is not for, good no more: whoever had its address from them could still end with it
    what they had begun themselves."""
    for site in _issuers(request).values():
        if site.usable and (note := notes.read(site.key, t, iss=site.slug, aud=_st(request)["slug"])):
            service.use(db, note["j"])


def _come_in(request: Request, account: CurrentUser, target: str, kept: dict[str, Any]) -> Response:
    response = _drop(_drop(_to(target)), NAMING)
    _noted(request, kept, account.id, sign_in(request, response, account))
    return response


# --- the name others see --------------------------------------------------------------------------


def _unnamed(request: Request, db: Any) -> tuple[dict[str, Any], CurrentUser] | None:
    """The member at the step of the name in this browser, and the account made for them: while it has
    no name (named, this step was done and opens nothing twice) and is still theirs."""
    kept = _kept(request, "name", NAMING)
    account = active_user(db, kept["uid"]) if kept else None
    if account is None or account.name or not _enters(request, account):
        return None
    return (kept, account) if service.account_of(db, kept["iss"], kept["sub"]) == account.id else None


def _naming(request: Request, db: Any) -> tuple[CurrentUser | None, bool, str]:
    """Who chooses a name here, whether they come in by it, and where they go then."""
    user = current_user(request)
    if user is not None:
        return user, False, "/"
    unnamed = _unnamed(request, db)
    return (unnamed[1], True, local_path(unnamed[0]["next"])) if unnamed else (None, False, "/")


def _name_page(request: Request, db: Any, first: bool, status: int = 200, **values: Any) -> Response:
    """``have``: the sites one may have a name here from, for a member never seen."""
    unnamed = _unnamed(request, db) if first else None
    have = listed(_st(request)["base"], {s.slug: s for s in _others(request, db, *unnamed)}) if unnamed else []
    here = _st(request)["issuers"]().get(unnamed[0]["iss"]) if have else None
    return _page(request, "name", status, first=first, site=_called(request, here) if here else "",
                 have=[{**s, "start": f"{s['start']}?have=1"} for s in have], **values)


def _name_words(request: Request, why: str) -> str:
    t = translator(request).scoped("vouch")[0]
    return {
        "length": t("A name has {a} to {b} characters.", a=NAME_MIN, b=NAME_MAX),
        "address": t("A name is neither an email nor an address."),
        "reserved": t("This name is kept for those who look after the site: choose another."),
        "mixed": t("A name is written with the letters of one alphabet."),
    }.get(why) or t("Another account already has this name: choose another.")


@router.get("/name", dependencies=RECEIVES)
def name_page(request: Request, next: str = "", known: str = "", db: Database = bound(Database)):
    account, first, _target = _naming(request, db)
    if account is None:
        return _to(f"{_st(request)['base']}/")
    return _name_page(request, db, first, name=account.name, next=local_path(next, ""), error=None, stranger=known == "no")


@router.post("/name", dependencies=RECEIVES)
def name_chosen(request: Request, name: str = Form(""), next: str = Form(""), db: Database = bound(Database)):
    st = _st(request)
    account, first, target = _naming(request, db)
    if account is None:
        return _to(f"{st['base']}/")
    target, name = local_path(next, "") or target, tidy_name(name)

    def again(error: str, status: int) -> Response:
        return _name_page(request, db, first, status, name=name[:120], next=local_path(next, ""), error=error, stranger=False)

    counted = f"vouch-name|{account.id}"
    if st["names"].blocked(counted):
        t = translator(request).scoped("vouch")[0]
        return again(t("Too many tries. Wait {n} minutes.", n=st["names"].window // 60), 429)
    if name != account.name or first:
        st["names"].fail(counted)
        if why := name_problem(db, name, user=account, unique=True, reserved=None, nest=request.app.state.nest):
            return again(_name_words(request, why), 400)
        try:
            alone = rename_alone(db, account.id, name, nest=request.app.state.nest)
        except AccountError:  # linked to the name they had, from another tab, this moment
            return _drop(_to(f"{st['base']}/"), NAMING)
        if not alone:
            return again(_name_words(request, "taken"), 400)
    if first:
        kept = _kept(request, "name", NAMING) or {}
        if service.account_of(db, kept.get("iss", ""), kept.get("sub", "")) != account.id:  # (the same, a moment earlier)
            return _drop(_to(f"{st['base']}/"), NAMING)
        log.info("account %s has its name, and is signed in", account.id)
        return _come_in(request, account, target, kept)
    toast(request, translator(request).scoped("vouch")[0]("Your name is saved."))
    return _to(target)


# --- "I already have a name here" ----------------------------------------------------------------


def _free(request: Request, db: Any, user_id: int) -> bool:
    """An account made for a member who never came in: what opens it may go to another account."""
    return service.unfinished(db, user_id) and not request.app.state.nest.lookup("vouch.stays", user_id)


def _others(request: Request, db: Any, kept: dict[str, Any], account: CurrentUser) -> list[Site]:
    """The sites a member at the step of the name may have come from before: open, and not the one they
    came from now. None for an account that was already used, nameless as it is: it is not given away."""
    found = _st(request)["issuers"]()
    here = found.get(kept["iss"])
    if here is None or not here.usable or not _free(request, db, account.id):
        return []
    return [s for s in found.values() if s.usable and s.slug != here.slug]


def _called(request: Request, site: Site) -> str:
    """A site by its title; with its note where another has the same title (two of one kind)."""
    t = translator(request).scoped("vouch")[0]
    twins = [s for s in _st(request)["issuers"]().values() if s.title == site.title]
    return f"{t(site.title)} ({t(site.note)})" if len(twins) > 1 and site.note else t(site.title)


def _has_a_name(request: Request, db: Any, by: Site, sub: str, known: int | None) -> Response:
    """Back from the other site: the question, when its member has a name here. Nobody is signed in
    and nothing is linked before the yes; whatever is refused, the step of the name still stands."""
    base, unnamed = _st(request)["base"], _unnamed(request, db)
    if unnamed is None:  # it ended meanwhile, or was done in another tab
        return _drop(_refused(request, "invalid"))
    has = users_by_ids(db, [known]).get(known) if known else None
    if has is None or not has.name:
        return _drop(_to(f"{base}/name?known=no"))
    if active_user(db, has.id) is None:
        return _drop(_refused(request, "closed", naming=True))
    if not _enters(request, has) or not _may_link(request, has):
        return _drop(_refused(request, _why_not_given(request, has), site=_st(request)["issuers"]().get(unnamed[0]["iss"]) or by, naming=True))
    kept = unnamed[0]
    return _keep(request, _to(f"{base}/have"), "have", iss=kept["iss"], sub=kept["sub"], uid=kept["uid"],
                 to=has.id, by=by.slug, by_sub=sub, j=secrets.token_urlsafe(16))


def _having(request: Request, db: Any) -> tuple[dict[str, Any], dict[str, Any], CurrentUser, Site, Site] | None:
    """The question asked in this browser, while all it was asked about holds: the member at the step of
    the name is the same, the other site's member is still that account's, both sites are open."""
    kept, unnamed, found = _kept(request, "have"), _unnamed(request, db), _st(request)["issuers"]()
    if kept is None or unnamed is None or any(kept[k] != unnamed[0][k] for k in ("uid", "iss", "sub")):
        return None
    site, by, user = found.get(kept["iss"]), found.get(kept["by"]), current_user(request)
    if site is None or by is None or not site.usable or not by.usable or (user is not None and user.id != kept["to"]):
        return None
    has = active_user(db, kept["to"]) if service.account_of(db, by.slug, kept["by_sub"]) == kept["to"] else None
    return (kept, unnamed[0], has, site, by) if has is not None and has.name else None


@router.get("/have", dependencies=RECEIVES)
def have_page(request: Request, db: Database = bound(Database)):
    asked = _having(request, db)
    if asked is None:
        return _to(f"{_st(request)['base']}/name")
    has, site, by = asked[2:]
    return _page(request, "have", name=has.name, site=_called(request, site), by=_called(request, by))


@router.post("/have", dependencies=RECEIVES)
def have(request: Request, answer: str = Form(""), db: Database = bound(Database)):
    base, asked = _st(request)["base"], _having(request, db)
    if asked is None:
        return _drop(_refused(request, "invalid", 400, naming=_unnamed(request, db) is not None))
    kept, naming, has, site, _by = asked
    if not service.use(db, kept["j"]):  # (answered already, whatever the answer was)
        return _drop(_refused(request, "used", naming=True))
    if answer != "yes":
        return _drop(_to(f"{base}/name"))
    if not _enters(request, has) or not _may_link(request, has):  # given the site's care since
        return _drop(_refused(request, _why_not_given(request, has), site=site, naming=True))
    if not _give(request, db, site.slug, kept["sub"], has.id):
        return _drop(_refused(request, "invalid", 409, naming=_unnamed(request, db) is not None))
    log.info("account %s linked to its account on %s", has.id, site.slug)
    toast(request, translator(request).scoped("vouch")[0]("You can now sign in from {site} too.", site=_called(request, site)))
    target = local_path(naming["next"])
    if current_user(request) is not None:  # (in already, from another tab: as that account, seen above)
        _noted(request, naming, has.id, session_token(request))
        return _drop(_drop(_to(target)), NAMING)
    return _come_in(request, has, target, naming)


def _give(request: Request, db: Any, iss: str, sub: str, user_id: int) -> bool:
    """The identity made this account's: a new one, or one whose own account was never come in to,
    which goes then. False when it is another's."""
    holder = service.account_of(db, iss, sub)
    if holder is None or holder == user_id:
        return service.link(db, iss, sub, user_id)
    if not _free(request, db, holder) or not service.take(db, iss, sub, holder, user_id):
        return False
    request.app.state.nest.gather("account.forget", holder)
    remove_account(db, holder)
    return True


# --- the sites an account is linked to --------------------------------------------------------------


def _linking(request: Request, user: CurrentUser) -> tuple[dict[str, Any], Site] | None:
    """The link asked about, of the account that is signed in and no other."""
    kept = _kept(request, "link")
    site = _st(request)["issuers"]().get(kept["iss"]) if kept else None
    return (kept, site) if site is not None and site.usable and kept["uid"] == user.id else None


@router.get("/link", dependencies=RECEIVES)
def link_page(request: Request, user: CurrentUser = Depends(require_user)):
    asked = _linking(request, user)
    return _page(request, "link", site=asked[1], me=user, sought=asked[0].get("sought")) if asked else _to(f"{_st(request)['base']}/linked")


@router.post("/link", dependencies=RECEIVES)
def link(
    request: Request, answer: str = Form(""), user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    asked = _linking(request, user)
    if asked is None:
        return _refused(request, "invalid", 400)
    kept, site = asked
    target = local_path(kept["next"])
    if answer != "yes":
        return _drop(_to(target))
    if not _may_link(request, user, here=True):  # given the site's care since, or the panel's hours ended
        return _drop(_refused(request, _why_not_linked(request, user), site=site))
    if not _give(request, db, site.slug, kept["sub"], user.id):
        return _drop(_refused(request, "elsewhere", 409, site=site))
    log.info("account %s linked to its account on %s", user.id, site.slug)
    _noted(request, kept, user.id, session_token(request))
    toast(request, translator(request).scoped("vouch")[0]("You can now sign in from {site} too.", site=site.title))
    return _drop(_to(target))


def _linked(request: Request, db: Any, user: CurrentUser, status: int = 200, error: str = "") -> Response:
    issuers, mine = _st(request)["issuers"](), service.identities(db, user.id)
    rows = [{"id": i.id, "title": issuers[i.iss].title if i.iss in issuers else i.iss, "since": i.created_at} for i in mine]
    held = {i.iss for i in mine}
    more = [s for s in shown(request) if s["open"] and s["slug"] not in held] if _may_link(request, user, here=True) else []
    # (a role begins with a note alone: those linked, whose words are roles here, and who have none from there yet)
    st, told = _st(request), {t.source for t in told_by(db, user.id)}
    lacking = {i.iss for i in mine if roles.source(i) not in told} & set(st["helpers"].taken())
    again = [s for s in shown(request) if s["open"] and s["slug"] in lacking and "admin" not in user.roles]
    return _page(request, "linked", status, me=user, rows=rows, more=more, again=again, error=error, shut=_why_not_linked(request, user) == "asleep")


@router.get("/linked", dependencies=RECEIVES)
def linked_page(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    return _linked(request, db, user)


def waits_told(request: Request) -> list[dict[str, Any]]:
    """The sites of the one signed in that may be told how much waits here: ``slug``, ``title``, ``on`` (None: not asked yet).
    One not asked yet is here only once that site's server has come for the numbers (since this process began): before, a
    yes would show nothing there."""
    st, user = _st(request), current_user(request)
    if user is None or not (told := st["waits_to"]()):
        return []
    issuers = st["issuers"]()
    return [{"slug": i.iss, "title": issuers[i.iss].title, "on": i.waits}
            for i in waits.asked_of(request.app.state.nest.bindings.get("nest.db"), user.id, told)
            if issuers[i.iss].usable and (i.waits is not None or i.iss in st["waits_heard"])]


@router.post("/waits", dependencies=RECEIVES)
def waits_answered(request: Request, site: str = Form(""), answer: str = Form(""), next: str = Form("/"),
                   user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A member's yes or no to a site being told how much waits for them here."""
    if site not in _st(request)["waits_to"]() or answer not in ("yes", "no") or not waits.answer(db, user.id, site, answer == "yes"):
        raise HTTPException(404)
    toast(request, translator(request).scoped("vouch")[0]("Saved."))
    return _to(local_path(next))


@router.get("/waits", dependencies=RECEIVES)
def waits_now(request: Request, db: Database = bound(Database)):
    """How much waits here for each member of a site who said it may be told: to that site's server and to nobody else."""
    st = _st(request)
    value = request.headers.get(notes.HEADER, "")
    site = st["issuers"]().get(notes.called_by(value)) if notes.called_by(value) in st["waits_to"]() else None
    if site is None or not site.usable or request.url.query or not notes.called(
            site.key, value, to=str(st["host"].settings.get("slug")), path=request.url.path):
        raise HTTPException(404)
    counted = f"vouch-waits|{site.slug}"
    if st["waits_asks"].blocked(counted):
        return _quiet(Response("Too many.", 429, media_type="text/plain", headers={"Retry-After": "60"}))
    st["waits_asks"].fail(counted)
    st["waits_heard"].add(site.slug)
    nest = request.app.state.nest
    return _quiet(Response(waits.lines(db, site.slug, lambda uid: nest.lookup("vouch.waits", uid)), media_type="text/plain"))


@router.post("/unlink", dependencies=RECEIVES)
def unlink(
    request: Request, identity: int = Form(0), user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    nest = request.app.state.nest
    if nest.lookup("vouch.stays", user.id):
        return _linked(request, db, user, 409, "stays")
    issuers = [s.slug for s in _st(request)["issuers"]().values() if s.usable]
    # (a password or a passkey; the keys module's own word for a key that was kept)
    other = other_way_in(nest, db, user.id) or bool(nest.lookup("keys.protected", user.id))
    try:
        going = service.member_of(db, user.id, identity)
        gone = service.unlink(db, user.id, identity, issuers=issuers, other_way=other)
    except service.LastWayIn:
        return _linked(request, db, user, 409, "last")
    if gone:
        log.info("account %s unlinked one of its sites", user.id)
        if going is not None:
            _st(request)["helpers"].unlinked(user.id, going)  # what it was trusted with by that site's word goes too
        nest.gather("place.changed", user.id)  # what was open to them through that site closes at once
        toast(request, translator(request).scoped("vouch")[0]("The link is gone."))
    return _to(f"{_st(request)['base']}/linked")


# --- "I have another account here": two accounts of one person made one ------------------------------


def joins(request: Request) -> bool:
    """Whether a member may make two accounts one here: a site's word is taken, and every module moves its part."""
    return bool(_st(request)["issuers"]()) and not unjoined(request.app.state.nest)


def _joins(request: Request) -> None:
    if not joins(request):
        raise HTTPException(404)


JOINS = [Depends(_joins)]


def _bound(request: Request, user: CurrentUser) -> str:
    """This account in this very sign-in: what is begun in it is finished in it. (Not the session's own id.)"""
    return token_id(f"nest-vouch-join|{user.id}|{token_id(session_token(request) or '')}")


def _of_this_session(request: Request, user: CurrentUser, said: Any) -> bool:
    return bool(session_token(request)) and isinstance(said, str) and notes.same(said, _bound(request, user))


def _why_not(request: Request, db: Any, user: CurrentUser, old: int, iss: str, sub: str, word: str) -> str:
    """refused.html's word for why ``old``, shown by the member ``sub`` of ``iss`` with ``word`` for a role, is not made one with
    the account signed in; "" when it may be. Whichever has a role by another site's word was opened by more than
    a sign-in that opens none of it: the panel here, or a note that told the role."""
    if not _may_join(request, db, user):
        return _why_not_joined(request, db, user)
    if not _st(request)["helpers"].shown_by(iss, sub, old, word):
        return "join-weak"
    new = user.id
    nest = request.app.state.nest
    barred = any(nest.lookup("vouch.refused", uid) for uid in (old, new))
    return _said("closed" if barred else join_problem(nest, db, old, new))


def _said(code: str) -> str:
    return {"": "", "same": "same", "closed": "join-closed", "entrusted": "join-entrusted", "gone": "invalid"}.get(code, "join-failed")


def _named(user: CurrentUser) -> str:
    return user.name or f"#{user.id}"


@router.get("/join", dependencies=JOINS)
def join_page(request: Request, next: str = "", user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    found = {slug: s for slug, s in _st(request)["issuers"]().items() if s.usable}
    page = _page(request, "join", me=_named(user), sites=listed(_st(request)["base"], found), next=local_path(next, ""),
                 allowed=(may := _may_join(request, db, user)), shut=not may and _why_not_joined(request, db, user) == "join-asleep")
    # a browser holds a form's answer to the page's policy too: it leads to one of those sites
    away = " ".join(["form-action 'self'", *dict.fromkeys(s.origin for s in found.values())])
    page.headers["Content-Security-Policy"] = request.app.state.nest.csp.replace("form-action 'self'", away)
    return page


@router.post("/join", dependencies=JOINS)
def join_begun(
    request: Request, site: str = Form(""), next: str = Form(""), user: CurrentUser = Depends(require_user),
    db: Database = bound(Database)
):  # fmt: skip
    """Begun by a form of this site's alone: no link leads into it."""
    asked = _issuers(request).get(site)
    if asked is None or not asked.usable:
        raise HTTPException(404)
    if not _may_join(request, db, user):
        return _refused(request, _why_not_joined(request, db, user))
    return _ask_there(request, asked, local_path(next, "") or f"{_st(request)['base']}/linked", join=_bound(request, user))


def _other_account(request: Request, db: Any, user: CurrentUser, other: int, iss: str, sub: str, target: str, told: str) -> Response:
    """Back from the site that opens the other account: on to the question, when the two may be made one."""
    if why := _why_not(request, db, user, other, iss, sub, told):
        return _drop(_refused(request, why, site=_st(request)["issuers"]().get(iss)))
    return _keep(request, _to(f"{_st(request)['base']}/join/sure"), "join", by=_bound(request, user), other=other,
                 iss=iss, sub=sub, r=told, next=target, j=secrets.token_urlsafe(16))


def _joining(request: Request, db: Any, user: CurrentUser) -> tuple[dict[str, Any], CurrentUser, Site] | None:
    """The question asked in this sign-in, while what it was asked about holds: the site's member is still the
    other account's, and the site is open."""
    kept = _kept(request, "join")
    site = _st(request)["issuers"]().get(kept["iss"]) if kept else None
    if kept is None or site is None or not site.usable or not _of_this_session(request, user, kept["by"]):
        return None
    if service.account_of(db, site.slug, kept["sub"]) != kept["other"]:
        return None
    other = users_by_ids(db, [kept["other"]]).get(kept["other"])
    return (kept, other, site) if other is not None and other.id != user.id else None


def _sure_page(request: Request, db: Any, user: CurrentUser, asked: tuple[dict[str, Any], CurrentUser, Site], status: int = 200) -> Response:
    kept, other, site = asked
    nest = request.app.state.nest
    keyed = other_way_in(nest, db, other.id) or bool(nest.lookup("keys.protected", other.id))
    return _page(request, "sure", status, me=_named(user), other=_named(other), site=_called(request, site), word=kept["j"],
                 days=HELD_DAYS, keyed=keyed, trusted=bool(told_by(db, other.id) or told_by(db, user.id)), unsure=status != 200)


@router.get("/join/sure", dependencies=JOINS)
def sure_page(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    asked = _joining(request, db, user)
    return _sure_page(request, db, user, asked) if asked else _to(f"{_st(request)['base']}/join")


@router.post("/join/sure", dependencies=JOINS)
def sure(
    request: Request, answer: str = Form(""), both: str = Form(""), word: str = Form(""),
    user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):  # fmt: skip
    asked = _joining(request, db, user)
    if asked is None and (done := _kept(request, "join")) and _of_this_session(request, user, done["by"]) \
            and service.account_of(db, done["iss"], done["sub"]) == user.id:  # pressed twice: it is done
        return _drop(_to(local_path(done["next"])))
    # (the word: the answer is to the question this page asked, not to a later one of another tab)
    if asked is None or not notes.same(word, asked[0]["j"]):
        return _refused(request, "invalid", 400)
    kept, other, site = asked
    target, nest = local_path(kept["next"]), request.app.state.nest
    if answer == "yes" and both != "yes":
        return _sure_page(request, db, user, asked, 400)
    if not service.use(db, kept["j"]):
        return _drop(_refused(request, "used"))
    if answer != "yes":
        return _drop(_to(target))
    if why := _why_not(request, db, user, other.id, site.slug, kept["sub"], str(kept.get("r") or "")):  # (since the question was asked)
        return _drop(_refused(request, why, site=site))
    try:
        join_accounts(nest, db, other.id, user.id, still=lambda s: service.held_by(s, site.slug, kept["sub"], other.id))
    except JoinRefused as e:
        return _drop(_refused(request, _said(e.code)))
    except Exception:  # noqa: BLE001 - whatever failed, nothing was changed: said so, and it may be tried again
        log.exception("account %s was not made one with %s", other.id, user.id)
        return _drop(_refused(request, "join-failed", 503))
    for uid in (other.id, user.id):  # the pages of the one gone close, and what is newly open to the other opens
        nest.gather("place.changed", uid)
    toast(request, translator(request).scoped("vouch")[0]("You now have one account here: {name}.", name=_named(user)))
    return _drop(_to(target))
