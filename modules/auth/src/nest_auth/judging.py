"""How far a helper's word goes on another member (auth's ``judge_by_rank`` and ``stop_most_days``; both off by
default, for a site whose helpers do not all stand on the same step).

* ``judge_by_rank``: nobody decides about a report on themselves, nor hides, stops or lets write again an account
  whose role is above their own there. A role is above when theirs does not include it: a role held everywhere
  counts only against roles held everywhere, one held in a part against those they hold in the part acted in. One that
  another site told of and has not told again in time (nest_auth.sourced) is no role.
* ``stop_most_days``: who holds no ``auth.stop_longer`` keeps nobody from writing longer than this, counted from the
  first stop of a row: a second one, one after a lifted one, one from another module, or one for what was
  written before the first ended all belong to the row, and so do those of an account since made one with it.

The administrators are held to neither. A refusal is an ActRefused (403), in the audit log like the act it refused.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from nest_auth import permissions
from nest_auth.audit import ActRefused
from nest_auth.joining import accounts_behind
from nest_auth.models import AuditEntry, User, utcnow
from nest_auth.sessions import AccountError, CurrentUser

STOPS = ("chat.mute", "forum.member_mute")  # their ``after`` is the hours given
OWN = "This is about you: somebody else decides."
ABOVE = "This account holds a role above yours: pass it to somebody above."
ANOTHERS = "Somebody above you gave this one: only they, or somebody above, may change it."
LONGER = "Your role stops somebody for {n} days at most, counted from the first time."


def _state(nest: Any) -> dict[str, Any]:
    return nest.module_state.get("auth") or {}


def by_rank(nest: Any) -> bool:
    return bool(_state(nest).get("judge_by_rank"))


def above(db: Any, user: CurrentUser, user_id: int | None, scope: str = "") -> bool:
    """Whether the account holds a role ``user`` does not cover in this part of the site."""
    if user_id is None or user.has("admin"):
        return False
    with db.session() as s:
        row = s.execute(select(User.roles, User.staff).where(User.id == user_id)).first()
    if row is None:
        return False
    if row[1] or not user.covers({r for r in (row[0] or "").split(",") if r}):
        return True
    return not user.covers({g.role for g in permissions.grants_of(db, user_id, holding=True)}, scope)


def barred(nest: Any, db: Any, user: Any, user_id: int, scope: str = "") -> str:
    """Why ``user`` does not decide about this account; "" when they may, or where the site does not ask."""
    if not by_rank(nest) or not isinstance(user, CurrentUser) or user.has("admin"):
        return ""
    if user.id == user_id:
        return OWN
    return ABOVE if above(db, user, user_id, scope) else ""


def may_judge(request: Any, user: CurrentUser, user_id: int | None, scope: str = "") -> bool:
    """Whether to offer ``user`` a decision about what this account wrote (the act itself asks again)."""
    nest = request.app.state.nest
    return user_id is None or not barred(nest, nest.bindings.get("nest.db"), user, user_id, scope)


def may_act_on(nest: Any, db: Any, user: CurrentUser, user_id: int, scope: str = "") -> bool:
    """Whether a moderator may act on an account at all: it holds no role they do not (by the site's rule). By
    rank, ``barred`` says it as the act begins, so that the log has it."""
    return by_rank(nest) or permissions.covers_account(db, user, user_id)


def _rows(db: Any, user_id: int, scope: str, but: int) -> list[tuple[datetime, datetime]]:
    """The stops the log has of an account in this part of the site (and everywhere): from when, till when."""
    e = AuditEntry
    with db.session() as s:
        who = accounts_behind(s, user_id)
        undone = select(e.of_id).where(e.account.in_(who), e.of_id.is_not(None), e.outcome.in_(("refused", "failed")))
        rows = s.execute(select(e.at, e.after).where(
            e.account.in_(who), e.action.in_(STOPS), e.scope.in_({scope, ""}), e.of_id.is_(None), e.id != but,
            e.id.not_in(undone)).order_by(e.at)).all()  # fmt: skip
    return [(at, at + timedelta(hours=int(after))) for at, after in rows if str(after).isdecimal()]


def first_of_row(rows: list[tuple[datetime, datetime]], now: datetime, written: datetime | None) -> datetime:
    """When the row of stops a new one would belong to began: those that touch one another, up to now, or up to
    what was written before the last of them ended."""
    chains: list[list[datetime]] = []
    for start, end in rows:
        if chains and start <= chains[-1][1]:
            chains[-1][1] = max(chains[-1][1], end)
        else:
            chains.append([start, end])
    at = min(now, written or now)
    return min([now, *(start for start, end in chains if end >= at)])


def check_stop(
    nest: Any, db: Any, user: CurrentUser, user_id: int, hours: int, scope: str = "", *, written: datetime | None = None,
    act_id: int = 0,
) -> None:
    """ActRefused when this stop would keep the account from writing longer than ``user`` may (``written``: when
    what it is given for was written; ``act_id``: the row of the act itself)."""
    most = int(_state(nest).get("stop_most_days") or 0)
    if most <= 0 or user.can_in(scope, "auth.stop_longer"):
        return
    now = utcnow()
    began = first_of_row(_rows(db, user_id, scope, act_id), now, written)
    if now + timedelta(hours=hours) > began + timedelta(days=most, minutes=1):
        raise ActRefused(403, AccountError(LONGER, n=most))


def stop_choices(request: Any, user: Any, hours: list[int], scope: str = "") -> list[int]:
    """Of the stops offered, in hours, those ``user`` may give in this part of the site."""
    most = int(_state(request.app.state.nest).get("stop_most_days") or 0)
    if most <= 0 or user is None or user.can_in(scope, "auth.stop_longer"):
        return hours
    return [h for h in hours if h <= 24 * most]


def check_anothers(nest: Any, db: Any, user: CurrentUser, by: int | None, scope: str = "") -> None:
    """ActRefused when the stop to be changed or lifted was given by somebody above."""
    if by_rank(nest) and by is not None and by != user.id and above(db, user, by, scope):
        raise ActRefused(403, AccountError(ANOTHERS))
