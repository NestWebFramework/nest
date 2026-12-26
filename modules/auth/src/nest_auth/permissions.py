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

The audit log (``auth_audit``) keeps what someone changed: nest_auth.audit.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update

from nest_auth.audit import entries, record  # noqa: F401 - found here before
from nest_auth.models import Grant, PasswordLink, RolePermission, Session, User, utcnow

Held = tuple[tuple[str, frozenset[str]], ...]  # roles by scope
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
    steps: Callable[[], bool] = lambda: False  # whether the panel asks a step of its own (auth's panel_step)
    _scoped: dict[int, tuple[float, datetime | None, Held, Held]] = field(default_factory=dict)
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

    def scoped_of(self, db: Any, user_id: int) -> Held:
        """An account's roles held in a scope only, by scope (read again after REFRESH seconds)."""
        return self._held(db, user_id)[0]

    def resting_of(self, db: Any, user_id: int) -> Held:
        """Those another site told of and has not told again in time (nest_auth.sourced): they give nothing. Nor do
        any of them where the panel asks no step of its own."""
        return self._held(db, user_id)[1]

    def _held(self, db: Any, user_id: int) -> tuple[Held, Held]:
        now, at = time.monotonic(), utcnow()
        got = self._scoped.get(user_id)
        if got is not None and now - got[0] <= REFRESH and (got[1] is None or got[1] > at):
            return got[2], got[3]
        try:
            with db.session() as s:
                rows = s.execute(select(Grant.scope, Grant.role, Grant.source, Grant.until).where(Grant.user_id == user_id)).all()
        except Exception:  # noqa: BLE001 - before its table exists: none
            rows = []
        steps = self.steps()
        held: dict[str, set[str]] = {}
        resting: dict[str, set[str]] = {}
        for scope, role, source, until in rows:
            holds = not source or (steps and until is not None and until > at)
            (held if holds else resting).setdefault(scope, set()).add(role)
        ends = min((u for _sc, _r, source, u in rows if source and u is not None and u > at), default=None)
        out, rest = (tuple(sorted((sc, frozenset(r)) for sc, r in by.items())) for by in (held, resting))
        with self._lock:
            self._scoped[user_id] = (now, ends, out, rest)
        return out, rest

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
    """The accounts with a role that gives any right, everywhere or in a scope, and the staff ones
    whatever their roles (``only``: that account, or none): what cleans up, or gives a way in, asks
    first (the lookup ``auth.entrusted``)."""
    giving = matrix.fresh(db).giving()
    with db.session() as s:
        held = select(User.id, User.roles, User.staff).where((User.roles != "") | User.staff)
        scoped = select(Grant.user_id, Grant.role)
        if only is not None:
            held, scoped = held.where(User.id == only), scoped.where(Grant.user_id == only)
        out = {uid for uid, roles, staff in s.execute(held) if staff or giving & set((roles or "").split(","))}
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


def grants_of(db: Any, user_id: int, *, holding: bool = False) -> list[Grant]:
    """An account's roles in a scope. ``holding``: without those another site told of and has not told again in time."""
    with db.session() as s:
        asked = select(Grant).where(Grant.user_id == user_id)
        if holding:
            asked = asked.where((Grant.source == "") | (Grant.until > utcnow()))
        rows = list(s.scalars(asked.order_by(Grant.scope, Grant.role)))
        s.expunge_all()
        return rows


def covers_account(db: Any, user: Any, user_id: int) -> bool:
    """Whether ``user`` covers every role an account holds, everywhere or in a scope: asked before
    anything is done to it (a mute, an order, a suspension). An account gone holds none; one another site told of
    and has not told again in time gives nothing, this neither."""
    with db.session() as s:
        roles = set((s.scalar(select(User.roles).where(User.id == user_id)) or "").split(",")) - {""}
    return user.covers(roles | {g.role for g in grants_of(db, user_id, holding=True)})


def trust_anew(db: Any, user_ids: Any) -> None:
    """Accounts whose role gives rights only from now on (the matrix changed): as for one given such a role."""
    from nest_auth import sessions  # noqa: PLC0415

    with db.session() as s, s.begin():
        for user in s.scalars(select(User).where(User.id.in_(set(user_ids)), User.staff.is_(False))).all():
            sessions.trust_from_now(s, user)
    sessions._forget()


def grant(db: Any, user_id: int, role: str, scope: str, by: int | None = None, giving: Any = None) -> bool:
    """A role for an account in a scope ("game:<slug>", "world:<slug>"); whether it is new. ``giving``: as
    ``sessions.newly_trusted`` takes it."""
    from nest_auth import sessions  # noqa: PLC0415

    role, scope = role.strip(), scope.strip()
    if not role or ":" not in scope or role == "admin":
        return False  # an administrator is one everywhere
    with db.session() as s:
        if s.scalar(select(Grant.id).where(Grant.user_id == user_id, Grant.role == role, Grant.scope == scope, Grant.source == "")):
            return False
        if (user := s.get(User, user_id)) is not None:
            sessions.newly_trusted(s, user, {role}, giving)
        s.add(Grant(user_id=user_id, role=role, scope=scope, created_at=utcnow(), by=by))
        s.execute(update(Session).where(Session.user_id == user_id).values(opened_at=None))
        s.execute(delete(PasswordLink).where(PasswordLink.user_id == user_id))  # (as update_account: it was made for less)
        s.commit()
    sessions._forget()
    return True


def ungrant(db: Any, grant_id: int) -> Grant | None:
    """A role given by hand in a scope, taken away; None when there is no such one (one that another site told of
    is taken away there)."""
    from nest_auth import sessions  # noqa: PLC0415

    with db.session() as s:
        row = s.get(Grant, grant_id)
        if row is None or row.source:
            return None
        s.execute(update(Session).where(Session.user_id == row.user_id).values(opened_at=None, enrol_until=None))
        s.delete(row)
        s.commit()
        s.expunge(row)
    sessions._forget()
    return row


def held_by(db: Any, user_id: int, *, by_hand: bool = False) -> set[tuple[str, str]]:
    """The roles of an account: {(role, scope)}, the scope "" for one held everywhere. ``by_hand``: only those given
    here (what ``entrust`` changes), not those another site told of."""
    with db.session() as s:
        everywhere = {(r, "") for r in (s.scalar(select(User.roles).where(User.id == user_id)) or "").split(",") if r}
        scoped = select(Grant.role, Grant.scope).where(Grant.user_id == user_id)
        if by_hand:
            scoped = scoped.where(Grant.source == "")
        return everywhere | {(r, sc) for r, sc in s.execute(scoped)}


def told(held: Any) -> str:
    """Roles as the log keeps them: "editor@club:chess, keeper"."""
    return ", ".join(sorted(f"{role}@{scope}" if scope else role for role, scope in held))


def entrust(nest: Any, db: Any, user_id: int, held: Any, by: int | None = None, *, renew: bool = False) -> set[tuple[str, str]]:
    """An account's roles given by hand, all of them, become ``held`` ({(role, scope)}; "": everywhere), at once and
    whole; what they were. Those another site told of stay as they are (``sourced.entrust_from``). Whatever its sessions had opened of the panel is shut, in every process, and its live pages are looked
    at again. With no role left (or ``renew``), its ways into the panel end too: the passkeys, and the password of an
    account with no email. It stays signed in as a member. Never an administrator's nor a staff account's, whose
    roles are changed on their own page (AccountError)."""
    from nest_auth import sessions  # noqa: PLC0415

    held = {(str(r).strip(), str(sc).strip()) for r, sc in held}
    bad = [r for r, sc in held if not sessions.ROLE.match(r) or r == "admin" or (sc and ":" not in sc)]
    if bad:
        raise sessions.AccountError("Choose a role.")
    matrix = (nest.module_state.get("auth") or {}).get("matrix")
    giving = matrix.fresh(db).giving() if matrix is not None else None
    with db.session() as s, s.begin():
        user = s.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None or not user.active:
            raise sessions.AccountError("no such account")
        was = {(r, "") for r in (user.roles or "").split(",") if r}
        if user.staff or ("admin", "") in was:
            raise sessions.AccountError("This account's roles are changed on its own page.")
        theirs = list(s.scalars(select(Grant).where(Grant.user_id == user_id)))
        rows = {(g.role, g.scope): g for g in theirs if not g.source}
        was |= set(rows)
        ends = renew or not (held or any(g.source for g in theirs))
        sessions.newly_trusted(s, user, {r for r, _sc in held}, giving)
        user.roles = ",".join(sorted(r for r, sc in held if not sc))
        for key, row in rows.items():
            if key not in held:
                s.delete(row)
        s.add_all(Grant(user_id=user_id, role=r, scope=sc, created_at=utcnow(), by=by)
                  for r, sc in held if sc and (r, sc) not in rows)
        s.execute(update(Session).where(Session.user_id == user_id).values(opened_at=None, enrol_until=None))
        s.execute(delete(PasswordLink).where(PasswordLink.user_id == user_id))
        if ends and user.email is None:
            user.password_hash = None
    look_again(nest, user_id, ends=ends)
    return was


def look_again(nest: Any, user_id: int, *, ends: bool = False) -> None:
    """Said after an account's roles changed: what is remembered of it is forgotten, its open pages are looked at
    again, and with ``ends`` its ways into the panel kept by other modules (the passkeys) end."""
    from nest_auth import sessions  # noqa: PLC0415

    sessions._forget()
    matrix = (nest.module_state.get("auth") or {}).get("matrix")
    if matrix is not None:
        matrix.forget(user_id)
    if ends:
        nest.lookup("auth.ways_in_end", user_id)
    nest.gather("place.changed", user_id)
