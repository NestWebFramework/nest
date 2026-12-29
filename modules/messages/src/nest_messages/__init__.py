"""Private conversations between members, reusable by any application; and dispatches: one letter
to many, one way (an office's to all of a place, the administration's word), each in its kind's
folder with a seal the server sets (send_dispatch), so none can be imitated by a member's letter.

Only participants see a conversation (anyone else gets a 404). Each member has
a channel of their own, messages.user.<id>, which only they may follow: a new
message appears in their open conversation and their inbox refreshes. A page
can show the unread count with {% include "messages/badge.html" %}.

With the setting ``pairs`` the pages are others (pairs_web.py): one conversation for each two members, a
copy of it for each, and moderators who see only what one of the two shows them. Then the application may
answer ``messages.circle`` ({"user", "other"}: whether they have something in common), ``messages.may_start``
(an account: why it may not begin conversations) and ``messages.blocked`` (told of each block); a module
that shows members asks ``people.write`` (an account: where one writes to it).
"""

from __future__ import annotations

import asyncio
from typing import Any

from nest_auth import current_user, in_words, numbered
from starlette.concurrency import run_in_threadpool

from nest import ModuleHost
from nest.text import render_plain
from nest_messages import joining, pairs, pairs_web, service
from nest_messages.live import Pages
from nest_messages.web import admin, router, send_dispatch, send_letter

__all__ = ["send_dispatch", "send_letter"]


ACTS = {  # what the moderators did, in the audit log's words
    "messages.hide": ("Reported message hidden", in_words()),
    "messages.keep": ("Reported message kept", in_words()),
}
KINDS = {"messages.message": "Message {n}", "messages.dispatch": "Official letter {n}"}


def setup(host: ModuleHost) -> None:
    db = host.bound("nest.db")
    base = "" if host.route in (None, "/") else host.route

    def own_channel(request: Any, name: str) -> bool:
        user = current_user(request)
        return user is not None and name == f"messages.user.{user.id}"

    def join(ask: dict[str, Any]) -> Any:
        """account.join: see joining.py; the open pages then show the conversations as they are now."""
        others = joining.join(ask, host.state.get("who_default") or pairs.ANYONE)
        pages, old, new = host.state.get("pages"), ask["old"], ask["new"]
        if pages is None:
            return None

        def tell() -> None:
            pages.close(old)
            for user_id, other_id in ((new, old), *((new, x) for x in others), *((x, new) for x in others)):
                pairs_web.tell_pages(host.realtime, user_id, other_id, again=True)

        return tell

    host.answer("account.join", join)
    host.answer("reports.waiting", lambda uid: service.waiting_about(host.bound("nest.db"), int(uid)))
    if host.settings.get("pairs"):
        _pairs(host, db, base, own_channel)
        return
    host.realtime.topic("messages.user.*", authorize=own_channel)
    host.state.update(
        base=base,
        realtime=host.realtime,
        max_recipients=host.live("max_recipients", int),
        per_hour=host.live("per_hour", int),
    )
    host.template_filter("message_text", render_plain)

    @host.context
    def _messages(request: Any) -> dict[str, Any]:
        def unread() -> int:
            user = current_user(request)
            return service.unread_count(db, user.id) if user else 0

        return {"unread_messages": unread, "messages_url": base or "/"}

    def waiting(_question: Any = None) -> dict[str, int] | None:  # the admin panel's "to do"
        n = service.waiting(db) if db is not None else 0
        return {"messages": n} if n else None

    host.answer("admin.waiting", waiting)
    host.answer("audit.acts", lambda _key=None: ACTS)
    host.answer("audit.names", numbered("messages", KINDS))
    host.admin(admin)
    host.mount(router)


def _pairs(host: ModuleHost, db: Any, base: str, own_channel: Any) -> None:
    """The setting ``pairs``: conversations of two (pairs.py), on pages of their own (pairs_web.py)."""
    pages = Pages(db)
    host.realtime.topic("messages.user.*", authorize=own_channel, connect=pages.connect, disconnect=pages.discard)
    host.state.update(
        base=base,
        pairs=True,
        pages=pages,
        realtime=host.realtime,
        per_hour=host.live("per_hour", int),
        new_per_day=host.live("new_per_day", int),
        who_default=host.live("who_default", str),
        reports_days=host.live("reports_days", int),
        replies=host.live("replies", bool),
        grouped=host.live("grouped", bool),
        smileys=host.live("smileys", bool),
        marks=host.live("marks", bool),
    )
    host.template_filter("message_text", render_plain)

    @host.context
    def _messages(request: Any) -> dict[str, Any]:
        def unread() -> int:
            user = current_user(request)
            return pairs.unread(db, user.id) if user else 0

        return {"unread_messages": unread, "messages_url": base or "/"}

    def waiting(request: Any = None) -> dict[str, int] | None:
        user = current_user(request) if request is not None else None
        n = pairs.waiting(db, user.id, pairs_web.may(request, user)) if user is not None and user.can("messages.judge") else 0
        return {"messages": n} if n else None

    def forget(user_id: Any) -> bool:
        """account.forget: one's own copies go; the others keep theirs, with nobody's name on it."""
        pages.close(int(user_id))
        pairs.forget(db, int(user_id))
        return True

    @host.background
    async def _signed_out() -> None:
        while True:
            await asyncio.sleep(60)
            try:
                await run_in_threadpool(pages.look)
            except Exception:  # noqa: BLE001 - the database is away: again in a minute
                host.log.exception("messages: the open pages were not looked at")

    @host.background(single=True)
    async def _no_longer_kept() -> None:
        """The reports judged long ago, and what is left of accounts that are gone."""
        await asyncio.sleep(90)
        while True:
            try:
                await run_in_threadpool(pairs.drop_judged, db, max(1, host.state["reports_days"]))
                await run_in_threadpool(pairs.forget_gone, db)
            except Exception:  # noqa: BLE001 - tried again later
                host.log.exception("messages: what is no longer kept was not deleted")
            await asyncio.sleep(6 * 3600)

    host.answer("people.write", lambda user_id: f"{base}/with/{int(user_id)}")
    host.answer("account.forget", forget)
    host.answer("account.export", lambda uid: pairs.export(db, int(uid), host.state["who_default"]))
    host.answer("admin.waiting", waiting)
    host.answer("audit.acts", lambda _key=None: ACTS)
    host.answer("audit.names", numbered("messages", KINDS))
    host.admin(pairs_web.admin)
    host.mount(pairs_web.router)
