"""Permissions: what may be done, as the modules declare it, and who holds what (the matrix).

A module declares its permissions in its module.yml::

    permissions:
      players.orders: {label: "Give or take coin and goods", level: danger, roles: [gamemaster]}

``roles`` are those that hold it by default. The matrix (``auth_role_permission``) is the
administrators' word over those defaults: a row grants a permission to a role, or takes it
away. A user holds a permission when one of its roles (with those ``implies`` adds) does; the
``admin`` role holds every one. An application adds to a module's defaults or takes from them
(auth's ``grants`` and ``revokes``), and may keep some for the administrators alone, whatever the
matrix says (``admin_only_permissions``). A request's user carries its permissions (``user.can(...)``),
worked out once per request from the matrix, which every worker reads again every
``REFRESH`` seconds (a change on one worker reaches the others).

The audit log (``auth_audit``) keeps what someone changed: ``record(db, user, action, ...)``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select

from nest_auth.models import AuditEntry, Grant, RolePermission, User, utcnow

REFRESH = 30.0  # seconds a worker keeps the matrix before reading it again


@dataclass
class Matrix:
    """The permissions declared (``declared``: name → spec) and the overrides read from the
    database; ``holds(roles)`` → the permissions those roles hold."""

    declared: dict[str, dict[str, Any]]
    implies: dict[str, set[str]]
    grants: dict[str, set[str]] = field(default_factory=dict)  # the site's defaults (auth's grants)
    revokes: dict[str, set[str]] = field(default_factory=dict)  # the defaults the site takes away (auth's revokes)
    admin_only: frozenset[str] = frozenset()  # what no other role may hold (auth's admin_only_permissions)
    named: Callable[[], set[str]] = lambda: {"admin"}  # the roles the site opens something to by name
    overrides: dict[tuple[str, str], bool] = field(default_factory=dict)
    read_at: float = 0.0
    _cache: dict[frozenset[str], frozenset[str]] = field(default_factory=dict)
    _giving: frozenset[str] | None = None
    _scoped: dict[int, tuple[float, tuple[tuple[str, frozenset[str]], ...]]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def load(self, db: Any) -> None:
        with db.session() as s:
            rows = s.execute(select(RolePermission.role, RolePermission.permission, RolePermission.granted)).all()
        with self._lock:
            self.overrides = {(r, p): bool(g) for r, p, g in rows}
            self._cache = {}
            self._giving = None
            self.read_at = time.monotonic()

    def fresh(self, db: Any) -> Matrix:
        """Read again when older than REFRESH (or never read)."""
        if db is not None and time.monotonic() - self.read_at > REFRESH:
            try:
                self.load(db)
            except Exception:  # noqa: BLE001 - before its table exists (a migration to come): the defaults
                self.read_at = time.monotonic()
        return self

    def expand(self, roles: frozenset[str] | set[str]) -> set[str]:
        held = set(roles)
        for r in roles:
            held |= self.implies.get(r, set())
        return held

    def granted(self, role: str, permission: str) -> bool:
        """Whether ``role`` itself (not through another) holds ``permission``."""
        if role == "admin":
            return True
        if permission in self.admin_only:  # whatever a row of before says
            return False
        o = self.overrides.get((role, permission))
        if o is not None:
            return o
        return self.default(role, permission)

    def default(self, role: str, permission: str) -> bool:
        """Its module's word (``roles:``) or the site's (auth's ``grants``, and ``revokes``, which wins)."""
        spec = self.declared.get(permission)
        if role == "admin":
            return True
        if permission in self.admin_only or permission in self.revokes.get(role, ()):
            return False
        return bool(spec) and (role in spec.get("roles", ()) or permission in self.grants.get(role, ()))

    def holds(self, roles: frozenset[str]) -> frozenset[str]:
        got = self._cache.get(roles)
        if got is not None:
            return got
        if "admin" in roles:
            out = frozenset(self.declared)
        else:
            held = self.expand(roles)
            out = frozenset(p for p in self.declared if any(self.granted(r, p) for r in held))
        with self._lock:
            self._cache[roles] = out
        return out

    def giving(self) -> frozenset[str]:
        """The roles that give any right: a permission, a page of the panel or a module's settings
        opened to them by name, or a part in ``implies``. The others only mark an account."""
        if self._giving is None:
            held = {r for r in self.roles() if any(self.granted(r, p) for p in self.declared)}
            self._giving = frozenset(held | self.named())
        return self._giving

    def scoped_of(self, db: Any, user_id: int) -> tuple[tuple[str, frozenset[str]], ...]:
        """An account's roles held in a scope only, by scope (read again after REFRESH seconds)."""
        now = time.monotonic()
        got = self._scoped.get(user_id)
        if got is not None and now - got[0] <= REFRESH:
            return got[1]
        try:
            with db.session() as s:
                rows = s.execute(select(Grant.scope, Grant.role).where(Grant.user_id == user_id)).all()
        except Exception:  # noqa: BLE001 - before its table exists: none
            rows = []
        by: dict[str, set[str]] = {}
        for scope, role in rows:
            by.setdefault(scope, set()).add(role)
        out = tuple(sorted((sc, frozenset(r)) for sc, r in by.items()))
        with self._lock:
            self._scoped[user_id] = (now, out)
        return out

    def forget(self, user_id: int) -> None:
        with self._lock:
            self._scoped.pop(user_id, None)

    def roles(self) -> list[str]:
        """Every role the matrix knows: the declared defaults', the overrides', ``implies``'."""
        out = {r for spec in self.declared.values() for r in spec.get("roles", ())}
        out |= {r for r, _ in self.overrides}
        out |= {*self.grants, *self.revokes}
        for head, rest in self.implies.items():
            out |= {head, *rest}
        out.discard("admin")
        return ["admin", *sorted(out)]

    def set(self, db: Any, role: str, permission: str, granted: bool, by: int | None) -> bool:
        """The matrix's word for one cell; a cell back at its default keeps no row. Whether it changed."""
        if role == "admin" or permission not in self.declared:
            return False  # the administrators hold everything, always
        if granted and permission in self.admin_only:
            return False
        was = self.granted(role, permission)
        with db.session() as s:
            s.execute(delete(RolePermission).where(RolePermission.role == role, RolePermission.permission == permission))
            if granted != self.default(role, permission):
                s.add(RolePermission(role=role, permission=permission, granted=granted, changed_at=utcnow(), changed_by=by))
            s.commit()
        self.load(db)
        return was != granted


def named_roles(host: Any) -> set[str]:
    """The roles a site names to open something: an administrator, those its admin pages and
    settings ask for (admin: role:, settings_role:), and those of auth's ``implies``."""
    from nest_auth import sessions  # noqa: PLC0415

    out = {"admin"}
    for p in host.admin_pages:
        out |= p.roles()
    for _module, spec in host.sections("admin"):
        if isinstance(spec, dict) and spec.get("settings_role"):
            out.add(str(spec["settings_role"]))
    for head, rest in sessions.IMPLIES.items():
        out |= {head, *rest}
    return out


def entrusted_accounts(matrix: Matrix, db: Any, only: int | None = None) -> set[int]:
    """The accounts with a role that gives any right, everywhere or in a scope (``only``: that
    account, or none): what cleans up, or gives a way in, asks first (the lookup ``auth.entrusted``)."""
    giving = matrix.fresh(db).giving()
    with db.session() as s:
        held = select(User.id, User.roles).where(User.roles != "")
        scoped = select(Grant.user_id, Grant.role)
        if only is not None:
            held, scoped = held.where(User.id == only), scoped.where(Grant.user_id == only)
        out = {uid for uid, roles in s.execute(held) if giving & set((roles or "").split(","))}
        return out | {uid for uid, role in s.execute(scoped) if role in giving}


def other_way_in(nest: Any, db: Any, user_id: int) -> bool:
    """Whether an account can sign in without its key: by its password, a keeper's hand-off, or what
    another module keeps for it (``auth.way_in``, the account's id: the keys module's passkeys)."""
    with db.session() as s:
        u = s.get(User, user_id)
        if u is None:
            return False
        if u.email and (u.password_hash or (u.via_handoff and nest.settings.get("auth.handoff_key"))):
            return True
    return any(nest.gather("auth.way_in", user_id))


def record(
    db: Any,
    user: Any,
    action: str,
    target: str = "",
    *,
    reason: str = "",
    before: Any = "",
    after: Any = "",
    scope: str = "",
    level: str = "write",
) -> None:
    """Keep in the audit log what ``user`` did (a CurrentUser, or None for the system)."""
    with db.session() as s:
        s.add(
            AuditEntry(
                at=utcnow(),
                user_id=getattr(user, "id", None),
                who=str(getattr(user, "label", "") or "")[:254],
                action=str(action)[:120],
                target=str(target)[:200],
                scope=str(scope)[:120],
                level=str(level)[:12],
                reason=str(reason or "")[:500],
                before=str(before if before is not None else "")[:2000],
                after=str(after if after is not None else "")[:2000],
            )
        )
        s.commit()


def entries(db: Any, *, target: str = "", action: str = "", scope: str = "", limit: int = 200, before_id: int = 0) -> list[AuditEntry]:
    with db.session() as s:
        q = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(limit)
        if target:
            q = q.where(AuditEntry.target == target)
        if action:
            q = q.where(AuditEntry.action.like(f"{action}%"))
        if scope:
            q = q.where(AuditEntry.scope == scope)
        if before_id:
            q = q.where(AuditEntry.id < before_id)
        rows = list(s.scalars(q))
        s.expunge_all()
        return rows


def grants_of(db: Any, user_id: int) -> list[Grant]:
    with db.session() as s:
        rows = list(s.scalars(select(Grant).where(Grant.user_id == user_id).order_by(Grant.scope, Grant.role)))
        s.expunge_all()
        return rows


def covers_account(db: Any, user: Any, user_id: int) -> bool:
    """Whether ``user`` covers every role an account holds, everywhere or in a scope: asked before
    anything is done to it (a mute, an order, a suspension). An account gone holds none."""
    with db.session() as s:
        roles = set((s.scalar(select(User.roles).where(User.id == user_id)) or "").split(",")) - {""}
    return user.covers(roles | {g.role for g in grants_of(db, user_id)})


def grant(db: Any, user_id: int, role: str, scope: str, by: int | None = None) -> bool:
    """A role for an account in a scope ("game:<slug>", "world:<slug>"); whether it is new."""
    role, scope = role.strip(), scope.strip()
    if not role or ":" not in scope or role == "admin":
        return False  # an administrator is one everywhere
    with db.session() as s:
        if s.scalar(select(Grant.id).where(Grant.user_id == user_id, Grant.role == role, Grant.scope == scope)):
            return False
        s.add(Grant(user_id=user_id, role=role, scope=scope, created_at=utcnow(), by=by))
        s.commit()
    return True


def ungrant(db: Any, grant_id: int) -> Grant | None:
    with db.session() as s:
        row = s.get(Grant, grant_id)
        if row is None:
            return None
        s.delete(row)
        s.commit()
        s.expunge(row)
        return row
