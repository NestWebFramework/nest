"""Accounts, sign-in and server-side sessions.

Other modules protect a route with a dependency and never touch a password::

    from nest_auth import CurrentUser, require_role, require_user

    @router.get("/drafts")
    def drafts(user: CurrentUser = Depends(require_user)): ...

    @router.post("/terms/{id}/delete")
    def delete(id: int, user: CurrentUser = Depends(require_role("editor"))): ...
"""

from __future__ import annotations

from typing import Any

from nest import ModuleHost
from nest_auth.passwords import hash_password, verify_password
from nest_auth.sessions import (
    NAME_MAX,
    NAME_MIN,
    CurrentUser,
    SessionInfo,
    active_user,
    close_all_sessions,
    close_other_sessions,
    close_session,
    close_session_id,
    create_keyless,
    find_person,
    find_user,
    keyless_accounts,
    known_as,
    name_for_new,
    name_problem,
    name_taken,
    remove_account,
    rename,
    sessions_of,
    tidy_name,
    token_id,
    users_by_ids,
)
from nest_auth import handoff, sessions  # noqa: E402
from nest_auth.throttle import make_throttle
from nest_auth.users import admin
from nest_auth.permissions import Matrix, covers_account, entrusted_accounts, named_roles, other_way_in, record
from nest_auth.web import (
    AuthMiddleware,
    current_user,
    guard_page,
    key_only,
    key_refused,
    require,
    require_in,
    require_role,
    require_somewhere,
    require_user,
    router,
    session_token,
    sign_in,
    with_permissions,
)

__all__ = [
    "NAME_MAX",
    "NAME_MIN",
    "CurrentUser",
    "SessionInfo",
    "close_other_sessions",
    "close_session_id",
    "keyless_accounts",
    "make_throttle",
    "remove_account",
    "name_for_new",
    "name_problem",
    "name_taken",
    "tidy_name",
    "rename",
    "sessions_of",
    "active_user",
    "close_all_sessions",
    "close_session",
    "create_keyless",
    "session_token",
    "sign_in",
    "token_id",
    "current_user",
    "find_person",
    "find_user",
    "known_as",
    "hash_password",
    "covers_account",
    "key_only",
    "key_refused",
    "other_way_in",
    "record",
    "require",
    "require_in",
    "require_role",
    "require_somewhere",
    "require_user",
    "users_by_ids",
    "verify_password",
    "with_permissions",
]


def setup(host: ModuleHost) -> None:
    settings = host.settings
    days = int(settings.get("session_days"))
    sessions.IMPLIES.clear()
    sessions.IMPLIES.update(sessions.parse_implies(str(settings.get("implies") or "")))
    host.state.update(
        session_days=days,
        allow_registration=host.live("allow_registration", bool),
        first_account_admin=host.live("first_account_admin", str),
        after_register=host.live("after_register", str),
        min_password_length=host.live("min_password_length", int),
        unique_names=host.live("unique_names", bool),
        reserved_names=host.live("reserved_names", str),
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
        register_throttle=make_throttle(
            host.bound("nest.db"),
            host.bound_if("nest.cache", shared=True),
            int(settings.get("registrations_per_hour")),
            3600,
        ),
        login_url=host.url("login"),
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
    }
    host.state["urls"] = urls

    @host.context
    def _user(request):  # every page can say who is signed in
        return {"user": getattr(request.state, "user", None), "auth": urls}

    host.add_middleware(AuthMiddleware, session_days=days)
    voucher = AuthMiddleware(None, session_days=days)  # its way of finding who asks, for an engine's
    host.answer("auth.vouch", lambda _key: voucher.vouch)  # requests: the worker vouches (nest.engine)
    if host.route is not None:  # sign-in pages; pulled in only as a dependency, it has none
        host.mount(router)
    host.admin(admin)  # accounts and roles, in the admin panel
    # what may be done (the modules' permissions: declared) and who holds what (the matrix); every
    # admin page guarded by its role or permission, so one that forgot its own guard is not open
    host.state["matrix"] = matrix = Matrix(declared=host.permissions, implies=sessions.IMPLIES,
                                  grants=sessions.parse_implies(str(settings.get("grants") or "")),
                                  revokes=sessions.parse_implies(str(settings.get("revokes") or "")),
                                  admin_only=frozenset(
                                      str(settings.get("admin_only_permissions") or "").replace(",", " ").split()),
                                  named=lambda: named_roles(host))
    # the accounts with a role that gives any right (all of them, or the one asked about): a set of ids
    host.answer("auth.entrusted", lambda only: entrusted_accounts(matrix, db, only))
    host.guard_admin(guard_page)
