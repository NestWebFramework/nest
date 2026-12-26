"""The audit log: what those who run the site did, to whom or what, why, and what came of it.

``auth_audit`` only grows: nothing in the panel deletes a row, for any role, and the database refuses
to change one (nest_auth.audit_guard). Two ways to write in it:

* ``act``: around an act. The row is written first and the act done after it: no row, no act. A second
  row says it was refused or broke off, or what only the act itself could tell (``done``).
* ``record``: one row for something already done, or done by no request (a command, another module).

A row holds numbers and short values, never a name or an email: names are looked up when it is shown
(nest_auth.audit_page), so an account deleted takes its name with it and not the act. What a member
wrote or was called goes in ``words``: a table of its own (``auth_audit_words``), erased with the
account; the row keeps only a salted fingerprint, whose salt is erased with the words.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from anyio import from_thread
from fastapi import HTTPException, Request
from sqlalchemy import delete, insert, select, text
from starlette.concurrency import run_in_threadpool

from nest_auth.models import AuditEntry, AuditWords, User, utcnow
from nest_auth.sessions import AccountError

log = logging.getLogger("nest.auth")

WHY_MOST = 500  # characters of a reason
VALUE_MOST = 2000  # of what was before, and after
WORDS_MOST = 20_000  # of a member's words kept beside a row

# why a reported message was kept or hidden, where a reason of one's own is not needed: its key, kept
# in the row, and its words, translated when shown
JUDGED = {
    "insult": "Insult",
    "threat": "Threat",
    "advert": "Advert",
    "nothing": "Nothing wrong",
}
OWN_WORDS = "other"  # chosen from the same list: none of them, the reason is said in one's own words

REMOVED = "auth.removed"  # the row that keeps the name of an account gone, if it had acted in the log

# (begun only where a word begins: tried from each letter of a long one, a page of them took a minute)
_LOOSE = re.compile(r"(?<![^\s@])[^\s@]+@[^\s@]+\.[^\s@]+")
_EMAIL = re.compile(r"""[^\s@<>()\[\]{}"',;:=|/]{1,64}@[^\s@<>()\[\]{}"',;:=|/]+\.[^\s@<>()\[\]{}"',;:=|/.]{2,}""")
_CUT = re.compile(r"[^\s@]{0,64}@[^\s@]*$")
_CONTROL = {c: None for c in (*range(32), 127) if c not in (9, 10)}  # (a NUL is no text on PostgreSQL)


def without_email(value: Any, most: int = VALUE_MOST) -> str:
    """A text as the log keeps it: no email address, no control characters, at most so long."""
    full = "" if value is None else str(value)
    said = full[: 4 * most].translate(_CONTROL).encode("utf-8", "replace").decode("utf-8")
    if "@" in said:
        if len(full) > 4 * most:
            said = _CUT.sub("", said)  # an address cut in half
        said = _LOOSE.sub("(email)", _EMAIL.sub("(email)", said))
    return said[:most]


def why(text_: Any) -> str:
    """The reason as typed, checked: said, not too long, and with no email in it (the log outlives the
    account it speaks of). AccountError otherwise."""
    said = " ".join(str(text_ or "").split())
    if not said:
        raise AccountError("Say why.")
    if len(said) > WHY_MOST:
        raise AccountError("The reason has at most {n} characters.", n=WHY_MOST)
    if _LOOSE.search(said):
        raise AccountError("No email in the reason: it is kept in the log for good.")
    return said


class ActRefused(HTTPException):
    """An act not begun: no reason, or no row could be written. The panel says it in the reader's
    language (``message`` and ``params``); with ``needs_why``, it asks for the reason and goes on."""

    def __init__(self, status: int, error: AccountError, *, needs_why: bool = False):
        self.message, self.params, self.needs_why = error.message, error.params, needs_why
        super().__init__(status, str(error))


NOT_KEPT = "The log could not be written, so nothing was done. Try again; if it goes on, look at the server's log."


def changed(was: Mapping[str, Any], now: Mapping[str, Any]) -> tuple[str, str]:
    """What differs between two states of a thing, for ``before`` and ``after``: a line for each field changed
    ("price: 3"), read back in words by audit_page.by_field. Not for what a member wrote (that is ``words``)."""

    def line(key: str, value: Any) -> str:
        return f"{key}: {' '.join(str('' if value is None else value).split())[:200]}"

    keys = [k for k in now if was.get(k) != now[k]]
    return "\n".join(line(k, was.get(k)) for k in keys), "\n".join(line(k, now[k]) for k in keys)


# --- the rows -----------------------------------------------------------------------------------------


def _who(user: Any) -> tuple[int | None, str]:
    """Whose act: an account's number (its name is looked up when shown); else what a service or a
    command calls itself."""
    if user is None or isinstance(user, str):
        return None, without_email(user, 254)
    uid = getattr(user, "id", None)
    if isinstance(uid, int) and uid > 0:
        return uid, ""
    return None, without_email(getattr(user, "name", "") or getattr(user, "label", ""), 254)


def _row(user: Any, action: str, target: str, *, account: int | None = None, reason: Any = "", judged: str = "",
         before: Any = "", after: Any = "", scope: str = "", level: str = "write", outcome: str = "done",
         of: int | None = None, at: datetime | None = None, source: str = "") -> dict[str, Any]:
    uid, who = _who(user)
    target = without_email(target, 200)
    kind, _, number = target.partition(":")
    if account is None and kind == "account" and number.isascii() and number.isdigit() and len(number) < 10:
        account = int(number)
    return {
        "at": at or utcnow(), "user_id": uid, "who": who, "action": str(action)[:120], "target": target,
        "account": account, "scope": without_email(scope, 120), "level": str(level)[:12],
        "reason": without_email(reason, WHY_MOST), "judged": str(judged)[:40], "before": without_email(before),
        "after": without_email(after), "outcome": outcome, "of_id": of, "source": str(source)[:60],
        "words_print": "",
    }  # fmt: skip


def fingerprint(salt: str, before: str, after: str) -> str:
    return hashlib.sha256(json.dumps([salt, before, after], ensure_ascii=False).encode()).hexdigest()


def _keep(s: Any, row: dict[str, Any], words: Any = None) -> int:
    """The row written in the session given, a member's words beside it."""
    kept = None
    if words:
        was, now = (words, "") if isinstance(words, str) else words
        was, now, salt = without_email(was, WORDS_MOST), without_email(now, WORDS_MOST), secrets.token_hex(16)
        if was or now:
            kept = {"salt": salt, "before": was, "after": now, "account": row["account"]}
            row = {**row, "words_print": fingerprint(salt, was, now)}
            if row["account"] is None or (row["action"] != REMOVED and s.get(User, row["account"]) is None):
                kept = None  # nobody's, or of an account gone: nothing would ever erase them
    number = s.execute(insert(AuditEntry).values(**row)).inserted_primary_key[0]
    if kept is not None:
        s.execute(insert(AuditWords).values(audit_id=number, **kept))
    return number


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
    account: int | None = None,
    judged: str = "",
    outcome: str = "done",
    words: Any = None,
) -> int:
    """One row, of something done already or by no request; its number. ``user``: the one who did it (a
    CurrentUser), a service's or a command's own name, or None for the system. The rest as in ``act``."""
    with db.session() as s, s.begin():
        return _keep(s, _row(user, action, target, account=account, reason=reason, judged=judged, before=before,
                             after=after, scope=scope, level=level, outcome=outcome), words)


def keep(s: Any, user: Any, action: str, target: str = "", **more: Any) -> int:
    """``record`` in a session already open: written with what it tells of, or not at all."""
    words = more.pop("words", None)
    return _keep(s, _row(user, action, target, **more), words)


# --- no row, no act -------------------------------------------------------------------------------------


class Act:
    """An act and its rows (``act`` makes one). ``with`` or ``async with`` around the act itself; else
    ``open()`` before it and ``close()`` after (one that ends in another thread)."""

    def __init__(self, db: Any, row: dict[str, Any], words: Any = None, barred: Any = None):
        self._db, self._row, self._words, self._barred = db, row, words, barred
        self._then: dict[str, Any] | None = None
        self.id = 0  # its row's number, once open

    def done(self, after: Any = "", *, before: Any = "", target: str = "", account: int | None = None) -> None:
        """What is known only now that it is done (the number a new thing got, the value it came to): a
        second row, written as the act ends. Not needed otherwise."""
        self._then = {"outcome": "done", "before": before, "after": after, "target": target, "account": account}

    def refused(self, said: Any = "") -> None:
        """The act was not done, ``said`` why: a second row. An HTTPException, an AccountError or a module's
        own refusal (a ValueError with a ``message``) that leaves the ``with`` says so by itself."""
        self._then = {"outcome": "refused", "after": said}

    def open(self) -> Act:
        """Its first row; ActRefused (503) when it cannot be written: then nothing may be done."""
        try:
            with self._db.session() as s, s.begin():
                self.id = _keep(s, self._row, self._words)
        except Exception as e:  # noqa: BLE001 - whatever the database says
            log.exception("audit: %s on %s not kept, so not done", self._row["action"], self._row["target"])
            raise ActRefused(503, AccountError(NOT_KEPT)) from e
        if self._barred is not None:
            try:
                said = self._barred()
            except Exception as e:  # not known whether they may: not done
                self.close(e)
                raise
            if said:
                self.refused(said)
                self.close()
                raise ActRefused(403, AccountError(said))
        return self

    def close(self, error: BaseException | None = None) -> None:
        """Its second row, if there is something to say. The act stands whether it can be written or not."""
        if error is not None and self._then is not None and self._then["outcome"] == "refused":
            pass  # said already, better than the error would
        elif isinstance(error, HTTPException):
            self.refused(error.detail if isinstance(error.detail, str) else f"HTTP {error.status_code}")
        elif isinstance(error, AccountError) or (isinstance(error, ValueError) and isinstance(getattr(error, "message", None), str)):
            self.refused(error)
        elif error is not None:  # broken off: part of it may be done
            self._then = {"outcome": "failed", "after": type(error).__name__}
        said, self._then = self._then, None
        if said is None:
            return
        first = self._row
        row = {**first, "at": utcnow(), "of_id": self.id, "outcome": said["outcome"],
               "before": without_email(said.get("before")), "after": without_email(said.get("after"))}
        if said.get("target"):
            row["target"] = without_email(said["target"], 200)
        if said.get("account") is not None:
            row["account"] = said["account"]
        try:
            with self._db.session() as s, s.begin():
                _keep(s, row)
        except Exception:  # noqa: BLE001 - the first row stands
            log.exception("audit: what came of %s on %s not kept (row %s)", first["action"], first["target"], self.id)

    def __enter__(self) -> Act:
        return self.open()

    def __exit__(self, _type: Any, error: BaseException | None, _trace: Any) -> None:
        self.close(error)

    async def __aenter__(self) -> Act:
        return await run_in_threadpool(self.open)

    async def __aexit__(self, _type: Any, error: BaseException | None, _trace: Any) -> None:
        if error is None or isinstance(error, Exception):
            await run_in_threadpool(self.close, error)
        else:
            self.close(error)  # (cancelled: nothing more is awaited here)


def asks_why(nest: Any) -> bool:
    """Whether this site asks a reason for every act (auth's setting ``audit_reasons``)."""
    return bool(nest.module_state["auth"].get("audit_reasons"))


def _form(request: Request) -> Any:
    """The request's form: read already (by the handler, or for its CSRF field), or read now by a handler
    that runs in a thread. None in one that is async and has not read it."""
    form = getattr(request, "_form", None)
    if form is None and getattr(request, "method", "GET") != "GET":
        try:
            form = from_thread.run(request.form)
        except RuntimeError:  # (on the event loop itself, or its body already gone)
            return None
    return form


def act(
    request: Request,
    user: Any,
    action: str,
    target: str = "",
    *,
    reason: str | None = None,
    judged: str = "",
    ask_why: bool | None = None,
    account: int | None = None,
    before: Any = "",
    after: Any = "",
    words: Any = None,
    scope: str = "",
    level: str = "write",
    judges: bool | int = False,
) -> Act:
    """An act of ``user`` on ``target``, to be done inside ``with`` (or ``async with``)::

        with act(request, user, "shop.price", f"item:{item.id}", level="danger", before=item.price, after=price) as a:
            set_price(...)            # raises, or a.refused("sold out"): a second row says it was refused

    ``action``: its code, named in words by the module's ``audit.acts``. ``target``: "kind:number", named by
    ``audit.names``. ``account``: the account it concerns, where the target is not it. ``level``: "danger" for a
    grave one. ``words``: (before, after) of what a member wrote or was called, never put in ``before``/``after``.

    ``judges``: it decides about the account it concerns (what it wrote, whether it may write): the application
    may say that this one is not to, their own or one that looks theirs, by answering ``auth.may_not_judge``
    ((request, user, account)) with the reason; then ActRefused (403), and the log says so (with ``judge_by_rank``,
    auth says it itself of their own, and of one whose role is above theirs). The thing judged itself may be another's to
    decide, as a report passed to somebody above: ``audit.may_not``, ((request, user, target, scope)). A number: the
    account judged, where the row concerns another (a report's, under the one who wrote it).

    ``reason``: None takes the form's field ``why``. ``judged``: a key of JUDGED chosen instead of it, or
    OWN_WORDS: then the reason is asked for.
    ``ask_why``: True, never without a reason; False, never asked; None, as the site's setting says.
    ActRefused (400) without one, or with an email in it."""
    nest = request.app.state.nest
    if reason is None:
        form = _form(request)
        reason = str(form.get("why") or "") if form is not None else ""
    wanted = asks_why(nest) if ask_why is None else ask_why
    try:
        if judged == OWN_WORDS:
            judged, wanted = "", True
        if judged and judged not in JUDGED:
            raise AccountError("Choose a reason from the list.")
        said = why(reason) if reason.strip() or (wanted and not judged) else ""
    except AccountError as e:
        raise ActRefused(400, e, needs_why=not judged) from e
    row = _row(user, action, target, account=account, reason=said, judged=judged, before=before, after=after,
               scope=scope, level=level, outcome="asked")
    whose = None
    if judges is not False and isinstance(getattr(user, "id", None), int):
        whose = row["account"] if judges is True else int(judges)

    def barred() -> Any:
        from nest_auth import judging  # noqa: PLC0415

        said = judging.barred(nest, nest.bindings.get("nest.db"), user, whose, scope)
        if not said and target:  # what is judged may wait for somebody else, whoever wrote it
            said = nest.lookup("audit.may_not", (request, user, target, scope))
        return said or nest.lookup("auth.may_not_judge", (request, user, whose))

    return Act(nest.bindings.get("nest.db"), row, words, None if whose is None else barred)


# --- other rows, and the words erased ---------------------------------------------------------------------


def _one_at_a_time(s: Any) -> None:
    """The rest of this transaction with no other process in the same place."""
    if s.get_bind().dialect.name == "postgresql":
        s.execute(text("SELECT pg_advisory_xact_lock(hashtext('auth_audit_copy'))"))
    elif s.get_bind().dialect.name == "sqlite":
        s.connection().exec_driver_sql("BEGIN IMMEDIATE")


def copy_in(db: Any, source: str, rows: Iterable[Mapping[str, Any]]) -> int:
    """Rows another log kept, brought here once, whole or not at all: marked with ``source``, their own
    time in ``at``. Each: ``user``, ``action``, ``target`` and whatever else ``record`` takes. How many;
    none when that source was copied before."""
    if not source:
        raise ValueError("a copy names its source")
    n = 0
    with db.session() as s, s.begin():
        _one_at_a_time(s)
        if s.scalar(select(AuditEntry.id).where(AuditEntry.source == source).limit(1)) is not None:
            return 0
        for given in rows:
            r = dict(given)
            words = r.pop("words", None)
            _keep(s, _row(r.pop("user", None), r.pop("action"), r.pop("target", ""), source=source, **r), words)
            n += 1
    return n


def erase_words(db: Any, account: int) -> int:
    """The words of one account taken out of the log (its rows stay, their fingerprints meaning nothing
    now); how many rows held some. What a removed account's name was goes with them."""
    with db.session() as s, s.begin():
        return s.execute(delete(AuditWords).where(AuditWords.account == int(account))).rowcount


def account_gone(s: Any, user_id: int, name: str) -> None:
    """In the session that deletes an account: its words erased with it. The name of one who acted in
    the log is kept, as words that ``erase_words`` still takes away: the log answers for whoever acted."""
    s.execute(delete(AuditWords).where(AuditWords.account == user_id))
    if name and s.scalar(select(AuditEntry.id).where(AuditEntry.user_id == user_id).limit(1)) is not None:
        _keep(s, _row(None, REMOVED, f"account:{user_id}"), (name, ""))


def names_left(s: Any, ids: Iterable[int]) -> dict[int, str]:
    """The names kept of accounts that are gone, by number."""
    q = (select(AuditWords.account, AuditWords.before).join(AuditEntry, AuditEntry.id == AuditWords.audit_id)
         .where(AuditEntry.action == "auth.removed", AuditWords.account.in_(set(ids))).order_by(AuditWords.audit_id))
    return {uid: name for uid, name in s.execute(q)}


def entries(db: Any, *, target: str = "", action: str = "", scope: str = "", limit: int = 200, before_id: int = 0,
            account: int | None = None) -> list[AuditEntry]:
    """The rows as they are kept, the last written first (a page shows them by nest_auth.audit_page)."""
    with db.session() as s:
        q = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(limit)
        if target:
            q = q.where(AuditEntry.target == target)
        if action:
            q = q.where(AuditEntry.action.like(f"{action}%"))
        if scope:
            q = q.where(AuditEntry.scope == scope)
        if account is not None:
            q = q.where(AuditEntry.account == account)
        if before_id:
            q = q.where(AuditEntry.id < before_id)
        rows = list(s.scalars(q))
        s.expunge_all()
        return rows
