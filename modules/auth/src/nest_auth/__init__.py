"""Accounts, sign-in and server-side sessions.

Other modules protect a route with a dependency and never touch a password::

    from nest_auth import CurrentUser, require_role, require_user

    @router.get("/drafts")
    def drafts(user: CurrentUser = Depends(require_user)): ...

    @router.post("/terms/{id}/delete")
    def delete(id: int, user: CurrentUser = Depends(require_role("editor"))): ...
"""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.concurrency import run_in_threadpool

from nest import ModuleHost
from nest_auth import audit_guard, audit_page, handoff, sessions, staff, step  # noqa: E402
from nest_auth.audit import (
    JUDGED,
    Act,
    ActRefused,
    act,
    asks_why,
    changed,
    copy_in,
    erase_words,
    record,
    why,
)
from nest_auth.audit_page import ACTS, by_field, cell, in_words, numbered
from nest_auth.joining import (
    HELD_DAYS,
    ONE,
    JoinRefused,
    accounts_behind,
    join_accounts,
    join_problem,
    move_rows,
    unjoined,
)
from nest_auth.judging import (
    by_rank,
    check_anothers,
    check_stop,
    may_act_on,
    may_judge,
    stop_choices,
)
from nest_auth.models import AuditEntry, Grant
from nest_auth.passwords import hash_password, verify_password
from nest_auth.permissions import (
    Matrix,
    covers_account,
    entrust,
    entrusted_accounts,
    held_by,
    named_roles,
    other_way_in,
    told,
)
from nest_auth.places import (
    Place,
    place_access,
    place_memo,
    place_shown,
    place_team,
    place_wider,
    place_words,
)
from nest_auth.sessions import (
    IMPLIES,
    NAME_MAX,
    NAME_MIN,
    AccountError,
    CurrentUser,
    SessionInfo,
    active_user,
    close_all_sessions,
    close_other_sessions,
    close_session,
    close_session_id,
    create_keyless,
    find_named,
    find_person,
    find_user,
    hold_account,
    icons_beside,
    icons_of,
    keyless_accounts,
    known_as,
    marks_beside,
    name_for_new,
    name_problem,
    name_taken,
    never_used,
    remove_account,
    rename,
    rename_alone,
    sessions_of,
    tidy_name,
    token_id,
    users_by_ids,
    ways_from,
)
from nest_auth.sourced import Told, entrust_from, told_accounts, told_by, waits_for_panel
from nest_auth.step import (
    let_enrol,
    may_add,
    open_panel,
    opened_here,
    panel_asks,
    panel_opened,
    session_rights,
    way_added,
)
from nest_auth.streams import LOOK, Streams
from nest_auth.throttle import make_throttle
from nest_auth.users import admin
from nest_auth.web import (
    AuthMiddleware,
    by_browser,
    current_user,
    guard_page,
    key_only,
    key_refused,
    not_theirs,
    refusal,
    require,
    require_in,
    require_role,
    require_somewhere,
    require_user,
    router,
    session_token,
    sign_in,
    to_the_step,
    with_permissions,
    with_rights,
)

__all__ = [
    "HELD_DAYS",
    "JUDGED",
    "NAME_MAX",
    "NAME_MIN",
    "ONE",
    "AccountError",
    "Act",
    "ActRefused",
    "AuditEntry",
    "IMPLIES",
    "Grant",
    "CurrentUser",
    "JoinRefused",
    "Place",
    "SessionInfo",
    "Told",
    "accounts_behind",
    "act",
    "active_user",
    "asks_why",
    "audit_page",
    "by_field",
    "by_browser",
    "by_rank",
    "cell",
    "changed",
    "check_anothers",
    "check_stop",
    "close_all_sessions",
    "close_other_sessions",
    "close_session",
    "close_session_id",
    "copy_in",
    "covers_account",
    "create_keyless",
    "current_user",
    "entrust",
    "entrust_from",
    "erase_words",
    "find_named",
    "find_person",
    "find_user",
    "hash_password",
    "icons_beside",
    "icons_of",
    "held_by",
    "in_words",
    "join_accounts",
    "join_problem",
    "key_only",
    "key_refused",
    "hold_account",
    "keyless_accounts",
    "never_used",
    "not_theirs",
    "known_as",
    "let_enrol",
    "make_throttle",
    "marks_beside",
    "move_rows",
    "may_act_on",
    "may_add",
    "may_judge",
    "name_for_new",
    "name_problem",
    "name_taken",
    "numbered",
    "open_panel",
    "opened_here",
    "panel_asks",
    "panel_opened",
    "other_way_in",
    "place_access",
    "place_memo",
    "place_shown",
    "place_team",
    "place_wider",
    "place_words",
    "record",
    "refusal",
    "remove_account",
    "rename",
    "rename_alone",
    "require",
    "require_in",
    "require_role",
    "require_somewhere",
    "require_user",
    "session_rights",
    "session_token",
    "sessions_of",
    "sign_in",
    "stop_choices",
    "tidy_name",
    "told",
    "told_accounts",
    "to_the_step",
    "told_by",
    "waits_for_panel",
    "token_id",
    "unjoined",
    "users_by_ids",
    "verify_password",
    "way_added",
    "ways_from",
    "why",
    "with_permissions",
]


def setup(host: ModuleHost) -> None:
    settings = host.settings
    days = int(settings.get("session_days"))
    sessions.IMPLIES.clear()
    sessions.IMPLIES.update(sessions.parse_implies(str(settings.get("implies") or "")))
    sessions.STAFF.update(days=max(1, int(settings.get("staff_session_days"))),
                          most=max(1, int(settings.get("staff_session_most_days"))))
    host.state.update(
        session_days=days,
        allow_registration=host.live("allow_registration", bool),
        first_account_admin=host.live("first_account_admin", str),
        after_register=host.live("after_register", str),
        min_password_length=host.live("min_password_length", int),
        unique_names=host.live("unique_names", bool),
        reserved_names=host.live("reserved_names", str),
        hold_names_days=host.live("hold_names_days", int),
        password_link_days=host.live("password_link_days", int),
        matrix_groups=host.live("matrix_groups", str),
        audit_reasons=host.live("audit_reasons", bool),
        audit_export_most=host.live("audit_export_most", int),
        panel_step=host.live("panel_step", bool),
        roles_by_hand=host.live("roles_by_hand", str),
        panel_hours=host.live("panel_hours", int),
        panel_first_days=host.live("panel_first_days", int),
        panel_leads=host.live("panel_leads", bool),
        judge_by_rank=host.live("judge_by_rank", bool),
        stop_most_days=host.live("stop_most_days", int),
        # counted where every worker sees it: a shared cache, else the database
        throttle=make_throttle(
            host.bound("nest.db"),
            host.bound_if("nest.cache", shared=True),
            int(settings.get("login_attempts")),
            60 * int(settings.get("lockout_minutes")),
        ),
        # an account (whatever the address: a guesser changing addresses) and an address
        # (whatever the account: one trying many) are each paused on their own
        account_throttle=make_throttle(
            host.bound("nest.db"),
            host.bound_if("nest.cache", shared=True),
            int(settings.get("account_attempts")),
            60 * int(settings.get("lockout_minutes")),
        ),
        address_throttle=make_throttle(
            host.bound("nest.db"),
            host.bound_if("nest.cache", shared=True),
            int(settings.get("address_attempts")),
            60 * int(settings.get("lockout_minutes")),
        ),
        # the panel's password, for one account from all its devices (each device has account_attempts): above what one
        # address may try, so that nobody shuts a helper out from a single place
        panel_throttle=make_throttle(
            host.bound("nest.db"),
            host.bound_if("nest.cache", shared=True),
            2 * int(settings.get("address_attempts")),
            60 * int(settings.get("lockout_minutes")),
        ),
        register_throttle=make_throttle(
            host.bound("nest.db"),
            host.bound_if("nest.cache", shared=True),
            int(settings.get("registrations_per_hour")),
            3600,
        ),
        login_url=host.url("login"),
        in_language=lambda path, locale: host.language_url(path, locale) if locale in host.languages else path,
        sign_in=host.live("sign_in", str),
    )
    db = host.bound("nest.db")

    def dashboard(request: Any) -> dict[str, Any] | None:
        """The accounts at a glance, for the admin panel's home (administrators)."""
        from datetime import timedelta  # noqa: PLC0415

        from sqlalchemy import func, select  # noqa: PLC0415

        from nest.i18n import translator  # noqa: PLC0415
        from nest_auth.models import User, utcnow  # noqa: PLC0415

        _ = translator(request).scoped("auth")[0]
        now = utcnow()
        with db.session() as s:
            total = s.scalar(select(func.count(User.id))) or 0
            week = s.scalar(select(func.count(User.id)).where(User.created_at >= now - timedelta(days=7))) or 0
            today = s.scalar(
                select(func.count(User.id)).where(User.last_login_at >= now - timedelta(days=1))
            ) or 0
            staff = s.scalar(select(func.count(User.id)).where(User.roles != "")) or 0
        root = request.app.state.nest.admin_root or ""
        return {
            "title": _("Accounts"),
            "role": "admin",
            "order": 60,
            "facts": [
                {"label": _("Accounts"), "value": total, "href": f"{root}/auth/"},
                {"label": _("New this week"), "value": week},
                {"label": _("Signed in today"), "value": today},
                {"label": _("With a role"), "value": staff},
            ],
        }

    host.answer("admin.dashboard", dashboard)
    urls = {
        "login": host.url("login"),
        "logout": host.url("logout"),
        "register": host.url("register"),
        "account": host.url("account"),
        "password": host.url("password"),
        "panel": host.url("panel"),
    }
    host.state["urls"] = urls

    @host.context
    def _user(request):  # every page can say who is signed in
        from nest.i18n import translator  # noqa: PLC0415

        user = getattr(request.state, "user", None)
        return {"user": user, "auth": urls,
                # this session has the panel open, where it asks a step: the way to one's own ways in (nest_auth.step)
                "panel_ways": user is not None and not user.asleep and user.opened is not None and user.entrusted and step.on(request.app.state.nest),
                "role_word": lambda role: translator(request).scoped("auth")[0](role)}  # a role as the site names it, on any page

    host.state["streams"] = streams = Streams()
    host.add_middleware(AuthMiddleware, session_days=days, streams=streams)
    voucher = AuthMiddleware(None, session_days=days)  # its way of finding who asks, for an engine's
    host.answer("auth.vouch", lambda _key: voucher.vouch)  # requests: the worker vouches (nest.engine)
    if host.route is not None:  # sign-in pages; pulled in only as a dependency, it has none
        host.mount(router)
        host.mount(step.router)
    host.admin(admin)  # accounts and roles, in the admin panel
    # what may be done (the modules' permissions: declared) and who holds what (the matrix); every
    # admin page guarded by its role or permission, so one that forgot its own guard is not open
    host.state["matrix"] = matrix = Matrix(declared=host.permissions, implies=sessions.IMPLIES,
                                  grants=sessions.parse_implies(str(settings.get("grants") or "")),
                                  revokes=sessions.parse_implies(str(settings.get("revokes") or "")),
                                  admin_only=frozenset(
                                      str(settings.get("admin_only_permissions") or "").replace(",", " ").split()),
                                  named=lambda: named_roles(host),
                                  steps=lambda: bool(host.state["panel_step"]))
    # the accounts with a role that gives any right (all of them, or the one asked about): a set of ids
    host.answer("auth.entrusted", lambda only: entrusted_accounts(matrix, db, only))
    # whether an account is for the site's work alone (nest_auth.staff): what only members do asks first
    host.answer("auth.staff", lambda uid: staff.is_staff(db, uid))
    host.answer("auth.rights", lambda user: with_rights(matrix, db, user))
    host.guard_admin(guard_page)
    host.answer("audit.acts", lambda _key=None: ACTS)

    @host.background
    async def _streams_ended() -> None:
        """The live pages of the sessions that ended, wherever they were signed out from (each process its own)."""
        while True:
            await asyncio.sleep(LOOK)
            if not streams.open:
                continue
            try:
                streams.close(await run_in_threadpool(sessions.ended_among, db, list(streams.open)))
            except Exception:  # noqa: BLE001 - the database is away: again in a moment
                host.log.exception("auth: the live pages of the ended sessions were not looked at")

    @host.background(single=True)
    async def _daily() -> None:
        """What is kept for a time goes when it is over, whoever comes or does not (sessions.tidy)."""
        await asyncio.sleep(60)
        while True:
            try:
                await run_in_threadpool(sessions.tidy, db)
            except Exception:  # noqa: BLE001 - tried again later
                host.log.exception("auth: the ended sessions were not deleted")
            await asyncio.sleep(24 * 3600)

    @host.background(single=True)
    async def _begun() -> None:
        """The step turned on over a team that is there already (step.begin); its page looks too, should it be asked first."""
        try:
            await run_in_threadpool(step.begin, host._nest, db)
        except Exception:  # noqa: BLE001 - tried again as the step's page is asked for
            host.log.exception("auth: the first days of the panel's step did not begin")

    @host.on_startup
    def _guard() -> None:  # the audit log only grows: looked at each start, after the migrations
        audit_guard.ensure(db)
        try:
            with db.session() as s, s.begin():
                sessions.no_longer_held(s)
        except Exception:  # noqa: BLE001 - never keeps the site from starting (its tables not made yet)
            host.log.warning("the names held too long were not looked for", exc_info=True)
