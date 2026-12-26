"""The users pages of the admin panel: accounts, their roles, active or not; the team (those with a
role that gives rights) and its staff accounts; the roles and rights. The audit log has its own
module (nest_auth.audit_page), among these pages."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from nest_db import Database

from nest import admin_url, bound, render, toast, translator
from nest_auth import audit_page, staff, step
from nest_auth.audit import act
from nest_auth.export import copy_of
from nest_auth.models import utcnow
from nest_auth.permissions import (
    covers_account,
    entrusted_accounts,
    grant,
    grants_of,
    held_by,
    look_again,
    other_way_in,
    trust_anew,
    ungrant,
)
from nest_auth.sessions import (
    AccountError,
    CurrentUser,
    account,
    close_all_sessions,
    list_accounts,
    name_problem,
    update_account,
)
from nest_auth.sourced import told_by
from nest_auth.web import _name_refused, password_link, require

admin = APIRouter()
administrator = require("auth.accounts")
PER_PAGE = 50


def scope_options(request: Request) -> list[tuple[str, str]]:
    """The scopes a role may be given in, as the application's modules say (auth.scopes: a keeper's
    games and worlds): (scope, label)."""
    nest = request.app.state.nest
    out: list[tuple[str, str]] = []
    try:
        for got in nest.gather("auth.scopes"):
            out += [(str(a), str(b)) for a, b in (got or [])]
    except Exception:  # noqa: BLE001 - none answers
        return []
    return out


def known_roles(request: Request) -> list[str]:
    """The roles this site uses: those it names to open something and those its matrix
    knows (the modules' permissions name them)."""
    matrix = _matrix(request)
    out = matrix.named() | set(matrix.roles())
    return ["admin"] + sorted(out - {"admin"})


def by_hand(request: Request) -> set[str] | None:
    """The only roles given on these pages (auth's ``roles_by_hand``); None: any."""
    return set(str(_state(request)["roles_by_hand"] or "").replace(",", " ").lower().split()) or None


def may_act(db: Database, user: CurrentUser, user_id: int, *, change: Any = (), roles: bool = False) -> None:
    """Refuse (403) what only an administrator may do to an account: anything, where it holds a role
    (everywhere or in a scope) that ``user`` does not cover; giving or taking a role above one's own
    (``change``: the roles given or taken); touching one's own (``roles``: the act is about them)."""
    if user.has("admin"):
        return
    if account(db, user_id) is None:
        raise HTTPException(404)
    if roles and user_id == user.id:
        raise HTTPException(403, "Nobody changes their own roles, nor deactivates themselves: an administrator does.")
    if not covers_account(db, user, user_id):
        raise HTTPException(403, "This account has a role above yours: only an administrator may change it.")
    if not user.covers(change):
        raise HTTPException(403, "You cannot give or take a role above your own.")


@admin.get("/")
def accounts(
    request: Request,
    q: str = "",
    page: int = 1,
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    page = max(1, page)
    rows, total = list_accounts(db, q.strip(), limit=PER_PAGE, offset=(page - 1) * PER_PAGE)
    return render(
        request,
        "auth/users.html",
        fragment="rows",
        accounts=rows,
        total=total,
        q=q,
        page=page,
        pages=max(1, -(-total // PER_PAGE)),
        base=admin_url(request, "auth"),
    )


@admin.get("/{user_id:int}")
def edit(
    request: Request,
    user_id: int,
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    return _account_page(request, db, user_id)


def _account_page(request: Request, db: Database, user_id: int, status: int = 200, error: str | None = None) -> Any:
    acct = account(db, user_id)
    if acct is None:
        raise HTTPException(404)
    on_team = acct.staff or bool(entrusted_accounts(_matrix(request), db, user_id))
    only, known = by_hand(request), known_roles(request)
    given = [r for r in known if only is None or r in only]
    return render(request, "auth/user.html", status_code=status, acct=acct, error=error, base=admin_url(request, "auth"),
                  known=given, only=only, elsewhere=[r for r in acct.roles if only is not None and r not in only],
                  grants=grants_of(db, user_id), scopes=scope_options(request),
                  on_team=on_team, may_mark=on_team and not acct.staff and not staff_refused(request, db, acct),
                  waiting=staff.links(db).get(user_id), now=utcnow(), panel=_way_in(request, db, acct) if on_team and acct.active else None,
                  keys_page=_keys_page(request, user_id))


def _way_in(request: Request, db: Database, acct: Any) -> dict[str, Any] | None:
    """How a member of the team comes into the panel, where it asks a step of its own (nest_auth.step)."""
    nest = request.app.state.nest
    if not step.on(nest):
        return None
    ways = step.ways(nest, db, acct.id)
    return {**ways, "passkeys": step.passkeys(nest, acct.id), "member": not acct.email, "handed": step._handed(nest, db, acct.id), "none": not any(ways.values())}


def _keys_page(request: Request, user_id: int) -> str:
    """Where a new key is made for a member who has none to come in with; "" where there are no keys."""
    nest = request.app.state.nest
    return admin_url(request, "keys", f"?q={user_id}") if nest.lookup("keys.sign_in", None) is not None else ""


@admin.post("/{user_id:int}")
def save(
    request: Request,
    user_id: int,
    roles: str = Form(""),
    role: list[str] = Form([]),
    active: str = Form(""),
    why: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    """The account's roles and whether it is active. Of a staff account, with the reason: suspended
    (it ends so, never deleted), it is signed out everywhere at once."""
    was = account(db, user_id)
    if was is None:
        raise HTTPException(404)
    wanted = {r.strip().lower() for r in [*role, *roles.replace(" ", ",").split(",")] if r.strip()}
    if (only := by_hand(request)) is not None:  # what is given another way stays as it is
        if wanted - only - set(was.roles):
            raise HTTPException(403, "This role is not given on this page.")
        wanted |= set(was.roles) - only
    may_act(db, user, user_id, change=wanted ^ set(was.roles), roles=True)
    try:
        if sorted(was.roles) != sorted(wanted) or was.active != bool(active):
            said = staff.reason(why) if why.strip() or was.staff else ""
            if sorted(was.roles) == sorted(wanted):
                what = ("auth.let_in", "suspended", "active") if active else ("auth.suspend", "active", "suspended")
            else:
                what = ("auth.accounts", f"{','.join(sorted(was.roles))}{'' if was.active else ' (inactive)'}",
                        f"{','.join(sorted(wanted))}{'' if active else ' (inactive)'}")
            with act(request, user, what[0], f"account:{user_id}", level="danger", reason=said, before=what[1], after=what[2]):
                told = bool(told_by(db, user_id))
                update_account(db, user_id, roles=sorted(wanted), active=bool(active), by=user.id, giving=_matrix(request).fresh(db).giving())
                if told and not active:  # (what another site told of went with it)
                    look_again(request.app.state.nest, user_id, ends=not held_by(db, user_id))
    except AccountError as e:
        return _account_page(request, db, user_id, 400, translator(request)(e.message, **e.params))
    toast(request, translator(request)("Saved."))
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)


@admin.post("/{user_id:int}/sign-out")
def sign_out(
    request: Request,
    user_id: int,
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    if account(db, user_id) is None:
        raise HTTPException(404)
    may_act(db, user, user_id)
    with act(request, user, "auth.sign_out", f"account:{user_id}", level="danger"):
        close_all_sessions(db, user_id)
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?signed_out=1"), status_code=303)


@admin.post("/{user_id:int}/copy")
def copy(request: Request, user_id: int, user: CurrentUser = Depends(administrator), db: Database = bound(Database)):
    """All the site keeps of an account, as a JSON file for whoever asked for theirs (nest_auth.export). The administrator's
    alone: it holds what no page shows, private messages among it. That it was made is in the log, before it is."""
    if not user.has("admin"):
        raise HTTPException(403, "Only an administrator makes the copy of an account's data.")
    if account(db, user_id) is None:
        raise HTTPException(404)
    with act(request, user, "auth.copy", f"account:{user_id}", level="danger"):
        said = json.dumps(copy_of(request.app.state.nest, db, user_id), ensure_ascii=False, indent=1, default=str)
    return Response(said, media_type="application/json; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="account-{user_id}.json"', "Cache-Control": "no-store"})  # fmt: skip


# --- the team, and its staff accounts ----------------------------------------------------------


def staff_refused(request: Request, db: Database, acct: Any) -> str:
    """Why an account may not become a staff one, in the reader's words, or "": what a module knows of
    it (``auth.staff_refused``: a game, that it has a character), or nothing to sign in with but its key."""
    nest, tr = request.app.state.nest, translator(request)
    for module, said in nest.gather_named("auth.staff_refused", acct.id):
        if said:
            return tr.scoped(module)[0](str(said))
    if not other_way_in(nest, db, acct.id):
        return tr("This account comes in by its key alone, which a staff account has not: set another way in first.")
    return ""


def _in_words(request: Request, role: str) -> dict[str, str]:
    """A role as the pages name it, and what it is for where the application's catalogue says so
    ("role:<its name>")."""
    _ = translator(request).scoped("auth")[0]
    about = _(f"role:{role}")
    return {"role": role, "name": _(role), "about": "" if about == f"role:{role}" else about}


def may_give(request: Request, user: CurrentUser) -> list[dict[str, str]]:
    """The roles a new staff account may be given: those that give rights, none above ``user``'s own,
    nor the administrator's (an administrator gives that one on the account's own page)."""
    m, only = _matrix(request), by_hand(request)
    giving = m.giving() - {"admin"}
    if only is not None:
        giving &= only
    return [_in_words(request, r) for r in by_reach(m, known_roles(request)) if r in giving and user.covers({r})]


def by_reach(m: Any, roles: list[str]) -> list[str]:
    """Roles, those that hold the most rights first."""
    return sorted(roles, key=lambda r: (r != "admin", -len(m.holds(frozenset({r}))), r))


@admin.get("/team")
def team_page(request: Request, user: CurrentUser = Depends(administrator), db: Database = bound(Database)):
    """Who has a role that gives rights, and the staff accounts, suspended ones too."""
    nest, m = request.app.state.nest, _matrix(request)
    m.load(db)
    accounts_ = [a for uid in entrusted_accounts(m, db) if (a := account(db, uid)) is not None]
    links, now, scopes = staff.links(db), utcnow(), dict(scope_options(request))
    rows = []
    for a in accounts_:
        roles = [_in_words(request, r)["name"] for r in by_reach(m, list(a.roles)) if r in m.giving()]
        roles += [f"{_in_words(request, g.role)['name']} ({scopes.get(g.scope, g.scope)})" for g in grants_of(db, a.id)]
        unset = a.staff and not other_way_in(nest, db, a.id)
        state = "suspended" if not a.active else "active" if not unset else (
            "waits" if (ends := links.get(a.id)) and ends > now else "ended")
        rows.append({"account": a, "roles": roles, "state": state, "admin": "admin" in a.roles,
                     "passkey": step.ways(nest, db, a.id)["passkey"] if step.on(nest) else any(nest.gather("auth.way_in", a.id)),
                     "no_way": step.on(nest) and a.active and not a.staff and not a.email and not any(step.ways(nest, db, a.id).values()),
                     "may_mark": not a.staff and a.active and not staff_refused(request, db, a)})
    rows.sort(key=lambda r: (r["state"] == "suspended", not r["admin"], (r["account"].name or "").casefold(), r["account"].id))
    return render(request, "auth/team.html", rows=rows, makes=by_hand(request) is None or bool(may_give(request, user)), passkeys=nest.answered("auth.way_in"), base=admin_url(request, "auth"))


def _new_page(request: Request, user: CurrentUser, status: int = 200, **values: Any) -> Any:
    return render(request, "auth/new.html", status_code=status, base=admin_url(request, "auth"), roles=may_give(request, user),
                  **({"name": "", "email": "", "role": "", "why": "", "error": None} | values))


def _link_page(request: Request, db: Database, user: CurrentUser, user_id: int, *, new: bool) -> Any:
    """A link that sets the account's password, made now and shown once."""
    code, ends = staff.new_link(db, user_id, int(_state(request)["password_link_days"] or 2), user.id)
    page = render(request, "auth/link.html", acct=account(db, user_id), link=password_link(request, code), ends=ends,
                  new=new, base=admin_url(request, "auth"))
    page.headers["Cache-Control"] = "no-store"
    return page


@admin.get("/new")
def new_page(request: Request, user: CurrentUser = Depends(administrator)):
    if by_hand(request) is not None and not may_give(request, user):
        raise HTTPException(404)
    return _new_page(request, user)


@admin.post("/new")
def new_staff(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    role: str = Form(""),
    why: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    """A staff account with a role, no more than one's own; its password is set by the link shown."""
    typed = {"name": name.strip()[:120], "email": email.strip()[:254], "role": role, "why": why.strip()[:staff.WHY_MOST]}
    _ = translator(request)
    if role and not user.covers({role}):
        raise HTTPException(403, "You cannot give or take a role above your own.")
    if role not in {r["role"] for r in may_give(request, user)}:
        return _new_page(request, user, 400, error=_("Choose a role."), **typed)
    try:
        said = staff.reason(why)
        if typed["name"] and _state(request)["unique_names"] and (
            wrong := name_problem(db, name, reserved="", nest=request.app.state.nest)
        ):
            return _new_page(request, user, 400, error=_name_refused(request, wrong), **typed)
        with act(request, user, "auth.staff", "account", level="danger", reason=said, after=f"a staff account: {role}") as a:
            made = staff.create(db, email, name, role)
            a.done(target=f"account:{made.id}", account=made.id)  # (its number, now that it has one)
    except AccountError as e:
        return _new_page(request, user, 400, error=_(e.message, **e.params), **typed)
    return _link_page(request, db, user, made.id, new=True)


@admin.post("/{user_id:int}/link")
def new_password_link(
    request: Request,
    user_id: int,
    why: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    """Another link for a staff account (the first ended, the password was forgotten): the one before
    stops working, the password it has works till a new one is set. Not for oneself: one's own password
    is changed knowing it (Your account)."""
    may_act(db, user, user_id)
    if user_id == user.id:
        raise HTTPException(403, "Your own password is changed on the page of your account.")
    try:
        said = staff.reason(why)
        with act(request, user, "auth.link", f"account:{user_id}", level="danger", reason=said, after="a link that sets its password"):
            return _link_page(request, db, user, user_id, new=False)
    except AccountError as e:
        return _account_page(request, db, user_id, 400, translator(request)(e.message, **e.params))


@admin.post("/{user_id:int}/way")
def let_set_a_way(
    request: Request,
    user_id: int,
    why: str = Form(""),
    lost: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    """A link with which a member of the team sets the first way into the panel, on the device they are signed in on; with
    ``lost``: a device of theirs is lost, so they are signed out everywhere and the ways they had end first. Not for oneself:
    one's own are changed on the step's page, with the panel open."""
    if not step.on(request.app.state.nest):
        raise HTTPException(404)
    may_act(db, user, user_id)
    acct = account(db, user_id)
    if acct is None or not entrusted_accounts(_matrix(request), db, user_id):
        raise HTTPException(404)
    if user_id == user.id:
        raise HTTPException(403, "Your own ways into the panel are changed on the page that opens it.")
    nest = request.app.state.nest
    try:
        said = staff.reason(why)
        if lost:
            with act(request, user, "auth.lost_device", f"account:{user_id}", level="danger", reason=said):
                step.end_ways(nest, db, user_id)
            if acct.email:  # it comes in by its password, its link or the keeper, as before
                toast(request, translator(request)("Signed out everywhere; the ways into the panel set on its devices no longer work."))
                return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)
        elif any(step.ways(nest, db, user_id).values()):  # (the link sets the first one only)
            raise AccountError("This account has a way into the panel already. If its device is lost, say so first.")
        with act(request, user, "auth.way_link", f"account:{user_id}", level="danger", reason=said):
            code, ends = step.new_way_link(db, user_id, int(_state(request)["password_link_days"] or 2), user.id)
    except AccountError as e:
        return _account_page(request, db, user_id, 400, translator(request)(e.message, **e.params))
    page = render(request, "auth/way_link.html", acct=account(db, user_id), link=step.way_link(request, code), ends=ends, lost=bool(lost),
                  base=admin_url(request, "auth"), keys_page=_keys_page(request, user_id))
    page.headers["Cache-Control"] = "no-store"
    return page


@admin.post("/{user_id:int}/passkey")
def remove_passkey(
    request: Request,
    user_id: int,
    id: str = Form(""),
    why: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    """One passkey of a member of the team ended: one they do not know, or of a device they no longer have. Not for oneself:
    one's own are ended on the step's page, with the panel open."""
    nest = request.app.state.nest
    may_act(db, user, user_id)
    one = next((p for p in step.passkeys(nest, user_id) if p["id"] == id), None) if step.on(nest) else None
    if one is None or not entrusted_accounts(_matrix(request), db, user_id):
        raise HTTPException(404)
    if user_id == user.id:
        raise HTTPException(403, "Your own ways into the panel are changed on the page that opens it.")
    try:
        with act(request, user, "auth.passkey_end", f"account:{user_id}", level="danger", reason=staff.reason(why), before=one["name"]) as a:
            if step.end_passkey(nest, db, user_id, id) is None:
                a.refused("Nothing changed.")
    except AccountError as e:
        return _account_page(request, db, user_id, 400, translator(request)(e.message, **e.params))
    toast(request, translator(request)("Taken off: it no longer signs in, nor opens the panel."))
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)


@admin.post("/{user_id:int}/staff")
def mark_staff(
    request: Request,
    user_id: int,
    why: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    """An account of the team made otherwise (a keeper's hand-off, the command line) becomes a staff one,
    if no module knows it for a member's (``auth.staff_refused``)."""
    may_act(db, user, user_id)
    acct = account(db, user_id)
    if acct is None:
        raise HTTPException(404)
    try:
        said = staff.reason(why)
        if not entrusted_accounts(_matrix(request), db, user_id):
            raise AccountError("Give the account a role first: a staff account is for the site's work.")
        if refused := staff_refused(request, db, acct):
            return _account_page(request, db, user_id, 400, refused)
        if not acct.staff:
            with act(request, user, "auth.staff", f"account:{user_id}", level="danger", reason=said, after="a staff account"):
                staff.mark(db, user_id)
    except AccountError as e:
        return _account_page(request, db, user_id, 400, translator(request)(e.message, **e.params))
    toast(request, translator(request)("It is a staff account now, signed out everywhere: it signs in anew."))
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)


# --- the roles and rights (the permission matrix) ------------------------------------------------


def _state(request: Request) -> Any:
    return request.app.state.nest.module_state["auth"]


def _matrix(request: Request) -> Any:
    return request.app.state.nest.module_state["auth"]["matrix"]


@admin.get("/matrix")
def matrix_page(
    request: Request,
    user: CurrentUser = Depends(require("auth.matrix")),
    db: Database = bound(Database),
):
    """What each role may do, to be read; with ``?change=1`` the same with its ticks open."""
    _matrix(request).load(db)
    return _matrix_page(request, change=request.query_params.get("change") == "1")


def _group_of(request: Request) -> Any:
    """In which group of the page a right goes: the application's word (auth's matrix_groups), else its
    module's group in the panel's menu, else the panel's own."""
    said: list[tuple[str, str]] = []
    for part in str(_state(request)["matrix_groups"] or "").split(";"):
        group, _sep, names = part.partition(":")
        said += [(n, group.strip()) for n in names.replace(",", " ").split() if group.strip()]
    menu = {p.module: p.group for p in request.app.state.nest.admin_pages}

    def group(name: str, module: str) -> str:
        held = max((x for x in said if name == x[0] or (x[0].endswith(".") and name.startswith(x[0]))),
                   key=lambda x: len(x[0]), default=None)
        return held[1] if held else menu.get(module) or "site"

    order = list(dict.fromkeys(g for _n, g in said))
    order += [g for g, _m in request.app.state.nest.admin_menu if g not in order]
    return group, order


def _fixed_rights(request: Request) -> list[dict[str, Any]]:
    """What is opened by a role's name and not by a permission, so no tick changes it: the pages of the
    modules that declare none, and what a module answers for its own (``auth.fixed_rights``: a list of
    {label, roles, level, group})."""
    nest, tr = request.app.state.nest, translator(request)
    with_rights = {spec.get("module") for spec in nest.permissions.values()}
    out = []
    for p in nest.admin_pages:
        if p.permission or p.module in with_rights:
            continue
        title = tr.about(p.module, "admin.title", tr.scoped(p.module)[0](p.title))
        more = tr.about(p.module, "admin.description", tr.scoped(p.module)[0](p.description) if p.description else "")
        out.append({"name": f"{p.module}.", "module": p.module, "label": f"{title}: {more}" if more else title, "level": "write",
                    "roles": p.roles()})
    for module, rights in nest.gather_named("auth.fixed_rights"):
        for x in rights:
            out.append({"name": f"{module}.", "module": module, "level": "write", **x, "label": tr.scoped(module)[0](x["label"]),
                        "roles": set(x.get("roles") or ("admin",))})
    return out


def _matrix_page(request: Request, *, change: bool, status: int = 200, error: str | None = None, why: str = "",
                 ticked: set[str] | None = None) -> Any:
    """``ticked``: the cells as a form refused had them ("role|permission"), not as they are."""
    m, tr = _matrix(request), translator(request)
    roles = [r for r in by_reach(m, known_roles(request)) if r != "admin"]
    group_of, order = _group_of(request)
    groups: dict[str, list[dict[str, Any]]] = {}
    for name, spec in sorted(m.declared.items(), key=lambda kv: (kv[1].get("module", ""), kv[0])):
        module = spec.get("module", "")
        cells = []
        for r in roles:
            through = sorted(x for x in m.expand({r}) - {r} if m.granted(x, name))
            on = m.granted(r, name)
            cells.append({"role": r, "holds": on or bool(through), "on": on if ticked is None else f"{r}|{name}" in ticked,
                          "default": m.default(r, name), "through": through})
        groups.setdefault(group_of(name, module), []).append(
            {**spec, "label": tr.scoped(module)[0](spec.get("label", name)), "admin_only": name in m.admin_only,
             "fixed": False, "cells": cells})
    for x in _fixed_rights(request):
        held = [bool(m.expand({r}) & x["roles"]) for r in roles]
        groups.setdefault(x.get("group") or group_of(x["name"], x["module"]), []).append(
            {**x, "admin_only": False, "fixed": True, "cells": [{"role": r, "holds": h} for r, h in zip(roles, held, strict=True)]})
    ordered = sorted(groups.items(), key=lambda kv: (order.index(kv[0]) if kv[0] in order else len(order), kv[0] == "site"))
    return render(request, "auth/matrix.html", status_code=status, roles=[_in_words(request, r) for r in roles],
                  owner=_in_words(request, "admin"), groups=ordered, base=admin_url(request, "auth"), change=change, error=error,
                  why=why, implies=[(_in_words(request, k)["name"], [_in_words(request, x)["name"] for x in by_reach(m, list(v))])
                                    for k, v in m.implies.items() if v])


@admin.post("/matrix")
async def matrix_save(
    request: Request,
    user: CurrentUser = Depends(require("auth.matrix")),
    db: Database = bound(Database),
):
    """The cells ticked: ``cell`` = "role|permission" for each one held; the form lists every
    role and permission it showed (``shown``), so an unticked box takes a permission away. Why is
    asked for, and kept with each change."""
    form = await request.form()
    m = _matrix(request)
    m.load(db)
    on = {str(x) for x in form.getlist("cell")}
    if any(cell.partition("|")[2] in m.admin_only and not cell.startswith("admin|") for cell in on):
        raise HTTPException(403, "This permission is the administrators' alone: no other role may hold it.")
    try:
        why = staff.reason(str(form.get("why") or ""))
    except AccountError as e:
        return _matrix_page(request, change=True, status=400, error=translator(request)(e.message, **e.params),
                            why=str(form.get("why") or "")[:staff.WHY_MOST], ticked=on)
    changed, trusted = 0, entrusted_accounts(m, db)
    for cell in {str(x) for x in form.getlist("shown")}:
        role, _, name = cell.partition("|")
        want = cell in on
        if m.granted(role, name) == want or role == "admin" or name not in m.declared:
            continue
        async with act(request, user, "auth.matrix", f"role:{role}", level="danger", reason=why,
                       before=f"{name}: {'yes' if not want else 'no'}", after=f"{name}: {'yes' if want else 'no'}") as a:
            if m.set(db, role, name, want, user.id):
                changed += 1
            else:
                a.refused("Nothing changed.")
    if changed and (new := entrusted_accounts(m, db) - trusted):  # (a role that gave nothing gives something now)
        trust_anew(db, new)
    _ = translator(request)
    toast(request, _("{n} changed.", n=changed) if changed else _("Nothing changed."))
    return RedirectResponse(admin_url(request, "auth", "matrix"), status_code=303)


@admin.post("/{user_id:int}/grant")
def grant_add(
    request: Request,
    user_id: int,
    role: str = Form(""),
    scope: str = Form(""),
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    """A role for the account in a scope only (a game, a world); one of ``roles_by_hand`` where that is set."""
    if account(db, user_id) is None:
        raise HTTPException(404)
    if (only := by_hand(request)) is not None and role.strip().lower() not in only:
        raise HTTPException(403, "This role is not given on this page.")
    may_act(db, user, user_id, change={role.strip()} - {""}, roles=True)
    role, scope = role.strip(), scope.strip()
    held = any((g.role, g.scope) == (role, scope) and not g.source for g in grants_of(db, user_id))
    if role and ":" in scope and role != "admin" and not held:
        with act(request, user, "auth.grant", f"account:{user_id}", level="danger", scope=scope, after=role) as a:
            if not grant(db, user_id, role, scope, by=user.id, giving=_matrix(request).fresh(db).giving()):
                a.refused("Nothing changed.")
        _matrix(request).forget(user_id)
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)


@admin.post("/{user_id:int}/grant/{grant_id:int}/delete")
def grant_delete(
    request: Request,
    user_id: int,
    grant_id: int,
    user: CurrentUser = Depends(administrator),
    db: Database = bound(Database),
):
    row = next((g for g in grants_of(db, user_id) if g.id == grant_id and not g.source), None)
    if row is not None:  # (this account's, given by hand: what another site told of is taken away there)
        may_act(db, user, user_id, change={row.role}, roles=True)
        with act(request, user, "auth.ungrant", f"account:{user_id}", level="danger", scope=row.scope, before=row.role) as a:
            if ungrant(db, grant_id) is None:
                a.refused("Nothing changed.")
        _matrix(request).forget(user_id)
    return RedirectResponse(admin_url(request, "auth", f"{user_id}?saved=1"), status_code=303)


# the audit log's own pages (nest_auth.audit_page)
admin.get("/audit")(audit_page.audit_page)
admin.post("/audit.csv")(audit_page.audit_csv)
