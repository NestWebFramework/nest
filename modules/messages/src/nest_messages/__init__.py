"""Private conversations between members, reusable by any application; and dispatches: one letter
to many, one way (an office's to all of a place, the administration's word), each in its kind's
folder with a seal the server sets (send_dispatch), so none can be imitated by a member's letter.

Only participants see a conversation (anyone else gets a 404). Each member has
a channel of their own, messages.user.<id>, which only they may follow: a new
message appears in their open conversation and their inbox refreshes. A page
can show the unread count with {% include "messages/badge.html" %}.
"""

from __future__ import annotations

from typing import Any

from nest_auth import current_user, in_words, numbered

from nest import ModuleHost
from nest.text import render_plain
from nest_messages import service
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
