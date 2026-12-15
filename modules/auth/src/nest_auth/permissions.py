"""Permissions: what may be done, as the modules declare it, and who holds what (the matrix).

A module declares its permissions in its module.yml::

    permissions:
      players.orders: {label: "Give or take coin and goods", level: danger, roles: [gamemaster]}

``roles`` are those that hold it by default. The matrix (``auth_role_permission``) is the
administrators' word over those defaults: a row grants a permission to a role, or takes it
away. A user holds a permission when one of its roles (with those ``implies`` adds) does; the
``admin`` role holds every one. A request's user carries its permissions (``user.can(...)``),
worked out once per request from the matrix, which every worker reads again every
``REFRESH`` seconds (a change on one worker reaches the others).

The audit log (``auth_audit``) keeps what someone changed: ``record(db, user, action, ...)``.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select

from nest_auth.models import AuditEntry, Grant, RolePermission, utcnow

REFRESH = 30.0  # seconds a worker keeps the matrix before reading it again


@dataclass
class Matrix:
    """The permissions declared (``declared``: name → spec) and the overrides read from the
    database; ``holds(roles)`` → the permissions those roles hold."""

    declared: dict[str, dict[str, Any]]
    implies: dict[str, set[str]]
    grants: dict[str, set[str]] = field(default_factory=dict)  # the site's defaults (auth's grants)
    overrides: dict[tuple[str, str], bool] = field(default_factory=dict)
    read_at: float = 0.0
    _cache: dict[frozenset[str], frozenset[str]] = field(default_factory=dict)
    _scoped: dict[int, tuple[float, tuple[tuple[str, frozenset[str]], ...]]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def load(self, db: Any) -> None:
        with db.session() as s:
            rows = s.execute(select(RolePermission.role, RolePermission.permission, RolePermission.granted)).all()
        with self._lock:
            self.overrides = {(r, p): bool(g) for r, p, g in rows}
            self._cache = {}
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
        o = self.overrides.get((role, permission))
        if o is not None:
            return o
        return self.default(role, permission)

    def default(self, role: str, permission: str) -> bool:
        """Its module's word (``roles:``) or the site's (auth's ``grants``)."""
        spec = self.declared.get(permission)
        if role == "admin":
            return True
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
        out |= set(self.grants)
        for head, rest in self.implies.items():
            out |= {head, *rest}
        out.discard("admin")
        return ["admin", *sorted(out)]

    def set(self, db: Any, role: str, permission: str, granted: bool, by: int | None) -> bool:
        """The matrix's word for one cell; a cell back at its default keeps no row. Whether it changed."""
        if role == "admin" or permission not in self.declared:
            return False  # the administrators hold everything, always
        was = self.granted(role, permission)
        with db.session() as s:
            s.execute(delete(RolePermission).where(RolePermission.role == role, RolePermission.permission == permission))
            if granted != self.default(role, permission):
                s.add(RolePermission(role=role, permission=permission, granted=granted, changed_at=utcnow(), changed_by=by))
            s.commit()
        self.load(db)
        return was != granted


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
