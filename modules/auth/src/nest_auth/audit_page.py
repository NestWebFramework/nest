"""The audit log as it is read: its page in the panel (found by who, what, to whom, when), older pages,
and the same as CSV. Nothing here, or anywhere in the panel, deletes a row.

The rows keep codes and numbers; the words are the modules', asked as the page is made:

* ``audit.acts``: a module's acts by their code: ``{"shop.price": "A price changed"}``, or
  ``("A price changed", say)`` where ``say(s, before, after)`` answers the two values in words (``s._``: the
  module's own words, translated; ``s.act(code)``: an act or a permission in words). The words are English,
  translated by the module's own catalog.
* ``audit.names``: given ``(request, targets)``, a set of (target, scope), what those of the module's kinds are
  called: ``{("item:12", ""): {"name": ..., "href": ... or None}}``.
* ``audit.find``: given ``(request, text)``, the targets a reader may mean by it: ``["item:12"]``.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import Depends, Request
from fastapi.responses import Response
from nest_db import Database
from sqlalchemy import and_, func, or_, select

from nest import admin_url, bound, render, translator
from nest_auth import audit, audit_guard
from nest_auth.models import AuditEntry, AuditWords, User
from nest_auth.sessions import CurrentUser, known_as, users_by_ids
from nest_auth.web import require

reader = require("audit.view")
PER_PAGE = 50
FOUND_MOST = 200  # accounts a name searched for may mean

E_ = AuditEntry
_TARGET = re.compile(r"^[a-z][a-z0-9_.-]*:\S+$")


# --- what is asked for ---------------------------------------------------------------------------------


@dataclass
class Asked:
    """The rows wanted, as the page's address says them."""

    who: str = ""  # an account's number, or "=<name>" of a service
    action: str = ""
    q: str = ""  # a name, or a target's code
    scope: str = ""
    since: date | None = None
    until: date | None = None
    grave: bool = False
    accounts: list[int] = field(default_factory=list)  # what q may mean, once looked for
    targets: list[str] = field(default_factory=list)
    only: list[Any] = field(default_factory=list)  # conditions on AuditEntry of whoever shows only a part of the log

    @classmethod
    def of(cls, given: Any) -> Asked:
        def day(name: str) -> date | None:
            try:
                return date.fromisoformat(str(given.get(name) or ""))
            except ValueError:
                return None

        def said(name: str, most: int = 200) -> str:
            return str(given.get(name) or "").replace("\0", "").strip()[:most]

        return cls(said("who", 260), said("action"), said("q") or said("target"), said("scope"), day("since"), day("until"),
                   str(given.get("grave") or "") == "1")

    def values(self) -> dict[str, str]:
        out = {"who": self.who, "action": self.action, "q": self.q, "scope": self.scope,
               "since": self.since.isoformat() if self.since else "", "until": self.until.isoformat() if self.until else "",
               "grave": "1" if self.grave else ""}
        return {k: v for k, v in out.items() if v}


def _like(text: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", text.lower()) + "%"


def look_for(request: Request, db: Any, asked: Asked) -> None:
    """What the text searched for may mean: accounts by name or number, and what the modules know."""
    nest, q = request.app.state.nest, asked.q
    if not q or _TARGET.match(q):
        asked.targets = [q] if q else []
        if q.startswith("account:") and q[8:].isdecimal() and len(q) < 18:
            asked.accounts = [int(q[8:])]
        return
    with db.session() as s:
        found = set(s.scalars(select(User.id).where(func.lower(User.name).like(_like(q), escape="\\")).limit(FOUND_MOST)))
        found |= set(s.scalars(select(AuditWords.account).join(E_, E_.id == AuditWords.audit_id).where(
            E_.action == "auth.removed", func.lower(AuditWords.before).like(_like(q), escape="\\")).limit(FOUND_MOST)))
    if q.isdecimal() and len(q) < 10:
        found.add(int(q))
    if nest.answered("people.find") and (one := nest.lookup("people.find", q)) is not None:
        found.add(int(one))
    asked.accounts = sorted(x for x in found if x)
    asked.targets = [f"account:{x}" for x in asked.accounts]
    for got in nest.gather("audit.find", (request, q)):
        asked.targets += [str(t) for t in got or []][:FOUND_MOST]


def _where(request: Request, asked: Asked) -> list[Any]:
    zone = request.app.state.nest.timezone

    def start(day: date) -> datetime:
        from datetime import UTC  # noqa: PLC0415

        return datetime.combine(day, time.min, zone).astimezone(UTC).replace(tzinfo=None)

    out: list[Any] = [E_.of_id.is_(None), *asked.only]
    if asked.who.startswith("="):
        out += [E_.user_id.is_(None), E_.who == asked.who[1:]]
    elif asked.who:
        out.append(E_.user_id == (int(asked.who) if asked.who.isdecimal() and len(asked.who) < 10 else -1))
    if asked.action:
        out.append(E_.action == asked.action)
    if asked.scope:
        out.append(E_.scope == asked.scope)
    if asked.grave:
        out.append(E_.level == "danger")
    try:
        if asked.since:
            out.append(E_.at >= start(asked.since))
        if asked.until:
            out.append(E_.at < start(asked.until + timedelta(days=1)))
    except (OverflowError, ValueError):  # a year no clock knows
        pass
    if asked.q:
        # a thing made has its number only in the row that says what came of it
        then = select(E_.of_id).where(E_.of_id.is_not(None))
        ways = [E_.target.in_(asked.targets), E_.id.in_(then.where(E_.target.in_(asked.targets)))]
        if asked.accounts:
            ways += [E_.account.in_(asked.accounts), E_.id.in_(then.where(E_.account.in_(asked.accounts)))]
        if not _TARGET.match(asked.q):
            ways.append(func.lower(E_.target).like(_like(asked.q), escape="\\"))
        out.append(or_(*ways))
    return out


def _cursor(text: str) -> tuple[datetime, int] | None:
    at, _, number = str(text or "").rpartition("_")
    try:
        return (datetime.fromisoformat(at).replace(tzinfo=None), int(number)) if number.isdecimal() and len(number) < 19 else None
    except ValueError:
        return None


def read(request: Request, db: Any, asked: Asked, *, limit: int = PER_PAGE, older: str = "") -> tuple[list[Any], str]:
    """The rows asked for, the last first, each an act with what came of it (``then``) and its words
    (``words``); and where the older ones begin, or ""."""
    q = select(E_).where(*_where(request, asked))
    if at := _cursor(older):
        q = q.where(or_(E_.at < at[0], and_(E_.at == at[0], E_.id < at[1])))
    with db.session() as s:
        rows = list(s.scalars(q.order_by(E_.at.desc(), E_.id.desc()).limit(limit + 1)))
        s.expunge_all()
    more = f"{rows[limit - 1].at.isoformat()}_{rows[limit - 1].id}" if len(rows) > limit else ""
    return _together(db, rows[:limit]), more


def about(db: Any, *, account: int | None = None, targets: Iterable[str] = (), limit: int = 20) -> list[Any]:
    """The acts on one account, or on ``targets`` (its things, by their codes), the last first: for a
    page about them (``lines`` gives their words). Whoever makes that page says who may see it."""
    ways = [E_.target.in_(list(targets))]
    if account is not None:
        ways += [E_.account == int(account), E_.target == f"account:{int(account)}"]
    with db.session() as s:
        ids = select(func.coalesce(E_.of_id, E_.id)).where(or_(*ways))
        rows = list(s.scalars(select(E_).where(E_.id.in_(ids)).order_by(E_.at.desc(), E_.id.desc()).limit(limit)))
        s.expunge_all()
    return _together(db, rows)


def _together(db: Any, rows: list[Any]) -> list[Any]:
    ids = [r.id for r in rows]
    then: dict[int, Any] = {}
    words: dict[int, Any] = {}
    with db.session() as s:
        for n in range(0, len(ids), 500):
            some = ids[n : n + 500]
            for r in s.scalars(select(E_).where(E_.of_id.in_(some)).order_by(E_.id)):
                then[r.of_id] = r
            for w in s.scalars(select(AuditWords).where(AuditWords.audit_id.in_(some))):
                words[w.audit_id] = w
        s.expunge_all()
    for r in rows:
        r.then, r.words = then.get(r.id), words.get(r.id)
    return rows


# --- in words -------------------------------------------------------------------------------------------


@dataclass
class Say:
    """What an act's ``say`` speaks with."""

    _: Any
    act: Any


class Words:
    """What the codes of the log are called, for one request."""

    def __init__(self, request: Request, db: Any):
        self.request, self.db, self.nest = request, db, request.app.state.nest
        self.tr = translator(request)
        self._ = self.tr.scoped("auth")[0]
        self.acts: dict[str, tuple[str, Any, Any]] = {}
        for module, acts in self.nest.gather_named("audit.acts"):
            for code, words in (acts or {}).items():
                words, say = (words, None) if isinstance(words, str) else words
                self.acts[code] = (words, say, self.tr.scoped(module)[0])

    def act(self, code: str) -> str:
        """An act in words; one no module names, by the permission of that name; else its code."""
        if code in self.acts:
            words, _say, tr = self.acts[code]
            return tr(words)
        spec = self.nest.permissions.get(code)
        return self.tr.scoped(spec.get("module", ""))[0](spec.get("label", code)) if spec else code

    def refusal(self, code: str, said: str) -> str:
        """Why an act was refused, in the reader's language: the words of the act's module, else auth's."""
        tr = self.acts[code][2] if code in self.acts else self._
        told = tr(said) if said else ""
        return told if told != said else self._(said) if said else ""

    def values(self, code: str, before: str, after: str) -> tuple[str, str]:
        _words, say, tr = self.acts.get(code, ("", None, None))
        if say is None:
            return before, after
        try:
            was, now = say(Say(tr, self.act), before, after)
            return str(was), str(now)
        except Exception:  # noqa: BLE001 - as they are kept, rather than no page
            return before, after

    def accounts(self, ids: Iterable[int]) -> dict[int, dict[str, Any]]:
        """Accounts by number: as the site shows them, else by their own name; gone, by the name left or
        their number. Never an email."""
        wanted = sorted({int(x) for x in ids if x})
        out: dict[int, dict[str, Any]] = {}
        opens = getattr(self.request.state, "user", None)
        opens = opens is not None and opens.can("auth.accounts")
        for n in range(0, len(wanted), 500):
            some = wanted[n : n + 500]
            users = users_by_ids(self.db, some)
            shown = known_as(self.nest, self.db, list(users)) if self.nest.answered("people.label") else {}
            for uid, u in users.items():
                other = shown[uid].name if uid in shown and not u.staff else ""
                out[uid] = _called((other if other not in ("", "?") else u.name) or f"#{uid}",
                                   href=admin_url(self.request, "auth", str(uid)) if opens else None)
            if missing := [x for x in some if x not in users]:
                with self.db.session() as s:
                    left = audit.names_left(s, missing)
                for uid in missing:
                    out[uid] = _called(left.get(uid) or f"#{uid}", gone=True)
        return out

    def targets(self, wanted: set[tuple[str, str]], people: dict[int, dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for target, scope in wanted:
            kind, _, number = target.partition(":")
            if kind == "account" and number.isdecimal() and len(number) < 10:
                out[target, scope] = people.get(int(number)) or _called(target)
            elif kind == "role":
                out[target, scope] = _called(self._(number))
            elif target in ("audit:guard", "audit:log"):
                out[target, scope] = _called(self._("the log"))
        for got in self.nest.gather("audit.names", (self.request, wanted)):
            for key, said in (got or {}).items():
                if said and said.get("name"):
                    out[key] = _called(**said)
        return out


def _called(name: str, **more: Any) -> dict[str, Any]:
    """Someone or something as the page draws it: its name, where it leads, gone, or only a code."""
    return {"name": name, "href": None, "gone": False, "code": False, **more}


def numbered(module: str, kinds: Mapping[str, str], opens: Callable[[Request, str, str], str | None] | None = None) -> Any:
    """An answer to ``audit.names`` for things called by their number: ``{"shop.review": "Review {n}"}``, in the
    words of ``module``. ``opens(request, kind, number)``: the page of one, where the reader may open it."""

    def names(asked: tuple[Request, set[tuple[str, str]]]) -> dict[tuple[str, str], dict[str, Any]]:
        request, wanted = asked
        _, out = translator(request).scoped(module)[0], {}
        for target, scope in wanted:
            kind, _sep, number = target.partition(":")
            if kind in kinds and number.isdecimal() and len(number) < 19:
                out[target, scope] = {"name": _(kinds[kind], n=number), "href": opens(request, kind, number) if opens else None}
        return out

    return names


def in_words(states: Mapping[str, str] | None = None) -> Callable[[Any, str, str], tuple[str, str]]:
    """A ``say`` for ``audit.acts`` where the two values are states: each by its words in ``states``, else as it
    is, translated by the module's catalog."""

    def say(s: Any, before: str, after: str) -> tuple[str, str]:
        was, now = ((states or {}).get(v, v) for v in (before, after))
        return s._(was) if was else "", s._(now) if now else ""

    return say


def by_field(labels: Mapping[str, str], states: Mapping[str, str] | None = None) -> Callable[[Any, str, str], tuple[str, str]]:
    """A ``say`` for values made with ``nest_auth.changed``: each line's field by its label, its value, when it
    is one of ``states``, by its words."""

    def told(s: Any, text: str) -> str:
        out = []
        for part in text.splitlines():
            key, sep, value = part.partition(": ")
            value = s._(states[value]) if states and value in states else value
            out.append(f"{s._(labels[key])}: {value or '—'}" if sep and key in labels else part)
        return " · ".join(out)

    return lambda s, before, after: (told(s, before), told(s, after))


def lines(request: Request, db: Any, rows: list[Any], words: Words | None = None) -> list[dict[str, Any]]:
    """The rows in the reader's words, each a mapping: at, who, what, whom (a list of {name, href}), why,
    before, after, outcome ("done", "refused", "failed"), said (of a refusal), grave, erased."""
    w = words or Words(request, db)
    _ = w._

    def target_of(r: Any) -> str:
        return r.then.target if r.then is not None and r.then.target else r.target

    def account_of(r: Any) -> int | None:
        return r.then.account if r.then is not None and r.then.account is not None else r.account

    numbers = {r.user_id for r in rows} | {account_of(r) for r in rows}
    for r in rows:
        if target_of(r).startswith("account:") and target_of(r)[8:].isdecimal() and len(target_of(r)) < 18:
            numbers.add(int(target_of(r)[8:]))
    people = w.accounts(x for x in numbers if x)
    called = w.targets({(target_of(r), r.scope) for r in rows if target_of(r)}, people)
    out = []
    for r in rows:
        then, target, about_ = r.then, target_of(r), account_of(r)
        if r.user_id:
            who = people.get(r.user_id) or _called(f"#{r.user_id}", gone=True)
            if who.get("gone") and r.who:
                who = {**who, "name": r.who}  # (a row of before kept its name)
        else:
            who = _called(_(r.who or "the system"))  # (a service, or an account of before)
        named = called.get((target, r.scope))
        whom = [named or _called(target, code=True)] if target else []
        if about_ and people.get(about_) and not target.startswith("account:"):
            whom.append(people[about_]) if named else whom.insert(0, people[about_])
        outcome = then.outcome if then is not None else "done" if r.outcome == "asked" else r.outcome
        before, after = r.before, r.after
        if then is not None and outcome == "done":
            before, after = then.before or before, then.after or after
        before, after = w.values(r.action, before, after)
        erased = bool(r.words_print) and r.words is None
        if r.words is not None:
            before, after = r.words.before or before, r.words.after or after
        reasons = [_(audit.JUDGED[r.judged])] if r.judged in audit.JUDGED else []
        out.append({
            "id": r.id, "at": r.at, "who": who, "what": w.act(r.action), "code": r.action, "target": target, "whom": whom,
            "scope": r.scope, "why": ", ".join([*reasons, *([r.reason] if r.reason else [])]), "before": before, "after": after,
            "outcome": outcome, "grave": r.level == "danger", "erased": erased, "words": r.words is not None,
            "said": w.refusal(r.action, (then if then is not None else r).after) if outcome == "refused" else "", "copied": bool(r.source),
        })  # fmt: skip
    return out


def _choices(w: Words) -> dict[str, list[tuple[str, str]]]:
    """What the lists above the rows offer: who acted, what was done, in which part (where the log speaks
    of more than one)."""
    with w.db.session() as s:
        acts = list(s.scalars(select(E_.action).distinct()))
        ids = [x for x in s.scalars(select(E_.user_id).distinct()) if x]
        services = [x for x in s.scalars(select(E_.who).where(E_.user_id.is_(None)).distinct()) if x]
        parts = [x for x in s.scalars(select(E_.scope).distinct()) if x]
    people = w.accounts(ids)
    named = w.targets({(p, p) for p in parts}, {}) if len(parts) > 1 else {}
    by_name = lambda x: x[1].casefold()  # noqa: E731
    return {
        "people": sorted(((str(i), people[i]["name"]) for i in ids), key=by_name) + sorted((f"={x}", w._(x)) for x in services),
        "acts": sorted(((a, w.act(a)) for a in acts), key=by_name),
        "parts": sorted(((p, (named.get((p, p)) or {}).get("name") or p) for p in parts), key=by_name) if len(parts) > 1 else [],
    }


def _role_words(s: Say, before: str, after: str) -> tuple[str, str]:
    """"moderator,editor (inactive)" in words."""

    def one(kept: str) -> str:
        if " in " in kept or kept == "taken away":  # (a role in a part only, as rows of before have it)
            return kept if " in " in kept else s._(kept)
        roles, _sep, off = kept.partition(" (inactive)")
        said = ", ".join(s._(r) for r in roles.split(",") if r) or s._("no role")
        return f"{said}, {s._('suspended')}" if _sep else said

    return one(before), one(after)


def _right_words(s: Say, before: str, after: str) -> tuple[str, str]:
    """"forum.moderate: yes" in words: the right once, then no and yes."""
    name, _sep, was = before.partition(": ")
    return f"{s.act(name)}: {s._(was)}", s._(after.partition(": ")[2])


def _in_words(s: Say, before: str, after: str) -> tuple[str, str]:
    return s._(before) if before else "", s._(after) if after else ""


def _staff_words(s: Say, before: str, after: str) -> tuple[str, str]:
    kind, _sep, role = after.partition(": ")
    return before, f"{s._(kind)}: {s._(role)}" if _sep else s._(after)


def _numbers(s: Say, before: str, after: str) -> tuple[str, str]:
    """"days: 14, accounts: 2" in words."""
    return before, ", ".join(f"{s._(k)}: {v}" for k, _sep, v in (part.partition(": ") for part in after.split(", ") if part))


ACTS: dict[str, Any] = {
    "auth.accounts": ("Role changed", _role_words),
    "auth.suspend": ("Account suspended", _in_words),
    "auth.let_in": ("Account let in again", _in_words),
    "auth.sign_out": "Signed out everywhere",
    "auth.copy": "Copy of an account's data made",
    "auth.grant": ("Role given in a part only", _in_words),
    "auth.ungrant": ("Role taken away in a part", _in_words),
    "auth.role_given": ("Role given by another site", _in_words),
    "auth.role_changed": ("Role changed by another site", _in_words),
    "auth.role_ended": ("Role taken away by another site", _in_words),
    "auth.role_left": ("Role from another site gone with the tie to it", _in_words),
    "auth.staff": ("Staff account", _staff_words),
    "auth.link": ("Link for the password", _in_words),
    "auth.password": ("Password set", _in_words),
    "auth.matrix": ("Right changed", _right_words),
    "auth.panel_way": ("A way into the panel set", _in_words),
    "auth.panel_step": ("The panel asks a step of its own from now on", _numbers),
    "auth.way_link": "Link for the way into the panel",
    "auth.passkey_end": "A fingerprint, face or PIN taken off",
    "auth.lost_device": "A device lost: signed out, its ways into the panel ended",
    "auth.removed": "Account deleted",
    "auth.join": ("Two accounts of one person made one", lambda _s, before, after: (before, after)),
    "auth.audit_export": "Log downloaded",
    "auth.audit_guard": ("The log's guard", _in_words),
    "auth.handoff": ("Sign-in from the keeper", _in_words),
}


# --- the page and the file (their addresses: nest_auth.users) --------------------------------------------------


def audit_page(request: Request, older: str = "", user: CurrentUser = Depends(reader), db: Database = bound(Database)):
    """What the team did, the last first, found by lists; ``older``: where a page before begins."""
    asked = Asked.of(request.query_params)
    look_for(request, db, asked)
    w = Words(request, db)
    rows, more = read(request, db, asked, older=older)
    with db.session() as s:
        total = s.scalar(select(func.count(E_.id)).where(*_where(request, asked))) or 0
    base = f"{admin_url(request, 'auth')}/audit"
    return render(request, "auth/audit.html", fragment="rows", rows=lines(request, db, rows, w), asked=asked, total=total,
                  base=base, choices=_choices(w), more=f"{base}?{urlencode({**asked.values(), 'older': more})}" if more else "",
                  first=not older, guard=audit_guard.state(db), most=_most(request))


def _most(request: Request) -> int:
    return max(1, int(request.app.state.nest.module_state["auth"]["audit_export_most"] or 1))


# where a formula could begin: a cell's start, and after a semicolon, which parts the cells of the same file
# where the comma parts the decimals (a Romanian spreadsheet)
_FORMULA = re.compile(r"(?:^|(?<=;))(?=[\s\"']*[=+\-@＝＋－＠|%])")


def cell(value: Any) -> str:
    """A value no spreadsheet takes for a formula: what begins as one is told as text."""
    return _FORMULA.sub("'", re.sub(r"[\r\n\t\0]+", " ", str(value if value is not None else "")))


async def audit_csv(request: Request, user: CurrentUser = Depends(reader), db: Database = bound(Database)):
    """The rows the page was asked for, as CSV, no more than audit_export_most; itself in the log. What
    members wrote stays out of it: a file cannot be erased with their account."""
    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

    asked = Asked.of(await request.form())
    await run_in_threadpool(look_for, request, db, asked)
    # (a name typed is not kept: the accounts and things it was found to mean are)
    kept = asked.values() | ({"q": " ".join(asked.targets[:5]) or "(nothing found)"} if asked.q else {})
    act = audit.act(request, user, "auth.audit_export", "audit:log", reason="", ask_why=False, level="read",
                    before=", ".join(f"{k}: {v}" for k, v in kept.items()))
    async with act as a:
        body, n = await run_in_threadpool(_csv, request, db, asked)
        a.done(f"{n}")
    stamp = datetime.now(request.app.state.nest.timezone).strftime("%Y%m%d-%H%M")
    return Response(body, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="log-{stamp}.csv"', "Cache-Control": "no-store"})


def _csv(request: Request, db: Any, asked: Asked) -> tuple[bytes, int]:
    w, zone = Words(request, db), request.app.state.nest.timezone
    from nest.templating import local_time  # noqa: PLC0415

    _, out, left, older, n = w._, io.StringIO(), _most(request), "", 0
    write = csv.writer(out)
    write.writerow([_(x) for x in ("Number", "When", "Who", "What they did", "Code", "To whom, where", "Its code", "Part", "Why",
                                   "Before", "After", "What came of it")])
    results = {"done": _("done"), "refused": _("refused"), "failed": _("broke off")}
    while left > 0:
        rows, older = read(request, db, asked, limit=min(500, left), older=older)
        for x in lines(request, db, rows, w):
            said = [_("(kept in the panel)")] * 2 if x["words"] or x["erased"] else [x["before"], x["after"] if x["outcome"] != "refused" else x["said"]]
            write.writerow([cell(v) for v in (
                x["id"], local_time(x["at"], zone, "%Y-%m-%d %H:%M:%S"), x["who"]["name"], x["what"], x["code"],
                ", ".join(p["name"] for p in x["whom"]), x["target"], x["scope"], x["why"], *said, results.get(x["outcome"], x["outcome"]))])
        n, left = n + len(rows), left - len(rows)
        if not older:
            break
    return "\ufeff".encode() + out.getvalue().encode("utf-8", "replace"), n
