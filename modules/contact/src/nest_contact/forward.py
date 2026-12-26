"""A new message mailed to the address the site set (``forward_to``, or its subject's own), as well as kept.

The address is a setting no page of the site shows (the administrators' settings alone). The mail says what
the message is about, who wrote (as they said) and the message; its Reply-To is the writer's
email, when they left one, so an answer goes straight to them. Sent after the visitor has
their answer (a slow mail server keeps nobody waiting), and never more than once.

With ``mail_most_a_day``, at most so many leave in any 24 hours, for the whole site: there are so many places
in the database, each taken once in 24 hours, whichever worker asks. A mail the server refused keeps its place,
and the panel says that the message was not mailed.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from nest import mail
from nest_contact.models import MailPlace, Message, utcnow


def wanted(to: str, environ: Mapping[str, str]) -> bool:
    """Whether a message is to be mailed: an address set, and mail said in the environment."""
    return bool(to.strip()) and mail.configured(environ)


def subject(t: Any, site: str, label: str) -> str:
    return f"[{site}] {t('Contact')}: {label}" if label else f"[{site}] {t('Contact')}"


class _Lost(Exception):
    """Another message took the same place meanwhile."""


def _take(db: Any, message_id: int, most: int) -> tuple[bool, bool]:
    with db.session() as s, s.begin():
        mine = update(Message).where(Message.id == message_id)
        if not s.execute(mine.where(Message.mail == "").values(mail="sent")).rowcount:
            return False, False  # mailed already, or deleted
        if most <= 0:
            return True, False
        now = utcnow()
        since = now - timedelta(days=1)
        places = {place: at for place, at in s.execute(select(MailPlace.place, MailPlace.at))}
        taken = {place for place, at in places.items() if at > since}
        if len(taken) >= most:
            s.execute(mine.values(mail="over"))
            return False, False
        place = min(set(range(1, most + 1)) - taken)
        if place not in places:
            s.add(MailPlace(place=place, at=now))
            s.flush()  # IntegrityError: another was first
        elif not s.execute(update(MailPlace).where(MailPlace.place == place, MailPlace.at <= since).values(at=now)).rowcount:
            raise _Lost
        return True, len(taken) + 1 == most


def take(db: Any, message_id: int, most: int) -> tuple[bool, bool]:
    """Whether the message may be mailed now (once, and within the day's ``most``; 0: no limit), and whether it is
    the last of the day. One that may not says so in the panel."""
    while True:  # each time round another message took a place: at most ``most`` times
        try:
            return _take(db, message_id, most)
        except (IntegrityError, _Lost):
            continue


def text(t: Any, m: Any, label: str, link: str, last: int = 0, *, signs: bool = False) -> str:
    """The mail's words, in the site's language: the message and what came with it, plain. ``signs``: the site's
    members may sign with their account, so it says whether this name is an account's or only typed."""
    lines = [
        f"{t('From')}: {m.name or '-'}" + (f" <{m.email}>" if m.email else ""),
        f"{t('About')}: {label or m.topic or '-'}",
    ]
    if signs:
        lines.insert(1, t("Signed with their account.") if m.user_id else t("The name is as they typed it, with no account."))
    if m.about:
        lines.append(f"{t('Page')}: {m.about}")
    lines += ["", m.body]
    if link:
        lines += ["", "--", f"{t('Kept in the admin panel:')} {link}"]
    if last:
        lines += ["", t("At most {n} messages are mailed in 24 hours, and this is the last: the next ones wait in the admin panel.", n=last)]
    return "\n".join(lines)


def send(db: Any, environ: Mapping[str, str], to: str, m: Any, *, most: int, t: Any, site: str, label: str, link: str,
         signs: bool = False) -> bool:
    """Mail message ``m`` to ``to`` (in a thread: a background task); True when it went."""
    may, last = take(db, m.id, most)
    if not may:
        return False
    went = False
    try:
        went = mail.send(
            to.strip(),
            subject(t, site, t(label) if label else ""),
            text(t, m, t(label) if label else "", link, most if last else 0, signs=signs),
            reply_to=m.email or None,
            environ=environ,
        )
    finally:
        if not went:  # said in the panel: nobody else would know
            with db.session() as s, s.begin():
                s.execute(update(Message).where(Message.id == m.id).values(mail="failed"))
    return went
