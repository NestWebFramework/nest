"""Live chat rooms and talks between two, reusable by any application.

A room is a key; its messages are kept (a room's for ``keep_days``, a talk's always). Who may
read and write it, and under what name, is the application's policy (``register``); the site's
own rooms (``site.``) are for signed-in members. An application with its own gate (a game)
calls ``service`` from its own routes and delivers on its own live topics.

A message may answer another, take signs, be corrected or deleted by its writer: each where the application's settings
say so (none by default). ``acts`` does it, ``view`` gives the lines as each reader sees them.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from nest_auth import in_words, numbered
from starlette.concurrency import run_in_threadpool

from nest import ModuleHost
from nest_chat import acts, service, view
from nest_chat.models import ChatBlock, ChatMessage, ChatSign
from nest_chat.policy import Access, SitePolicy, access, judges, register
from nest_chat.service import ChatError, Limits
from nest_chat.web import (
    SIGN_WORDS,
    admin,
    judge_message,
    lift_mute,
    mute_author,
    router,
    tell_changed,
    tell_gone,
)

__all__ = [
    "SIGN_WORDS",
    "Access",
    "ChatBlock",
    "ChatError",
    "ChatMessage",
    "ChatSign",
    "Limits",
    "SitePolicy",
    "access",
    "acts",
    "judge_message",
    "lift_mute",
    "mute_author",
    "register",
    "service",
    "tell_changed",
    "tell_gone",
    "view",
]

ACTS: dict[str, Any] = {  # what the moderators did, in the audit log's words
    "chat.hide": ("Chat message hidden", in_words()),
    "chat.keep": ("Reported chat message kept", in_words()),
    "chat.mute": ("Kept from writing in the chat", lambda s, before, after: (before, s._("for {n} h", n=after) if after else "")),
    "chat.unmute": "Let write in the chat again",
}


def _names(text: Any) -> tuple[str, ...]:
    """The signs written in a setting ("like thanks"): short plain names, each once."""
    return tuple(dict.fromkeys(x for x in str(text or "").replace(",", " ").split() if re.fullmatch(r"[a-z0-9-]{1,20}", x)))


def setup(host: ModuleHost) -> None:
    db = host.bound("nest.db")
    base = "" if host.route in (None, "/") else host.route
    max_length, per_minute = host.live("max_length", int), host.live("per_minute", int)
    keep_days, shown = host.live("keep_days", int), host.live("history", int)
    timezone, mute_hours = host.live("timezone", str), host.live("mute_hours", str)
    replies, signs, first_signs = host.live("replies", bool), host.live("signs", str), host.live("first_signs", str)
    signs_per_minute, edit_minutes = host.live("signs_per_minute", int), host.live("edit_minutes", int)
    delete_own = host.live("delete_own", bool)

    def limits() -> Limits:
        return Limits(
            max_length=max_length.read(),
            per_minute=per_minute.read(),
            keep_days=keep_days.read(),
            history=shown.read(),
            timezone=timezone.read() or "UTC",
            replies=replies.read(),
            signs=_names(signs.read()),
            first_signs=_names(first_signs.read()),
            signs_per_minute=signs_per_minute.read(),
            edit_minutes=edit_minutes.read(),
            delete_own=delete_own.read(),
        )

    def names(request: Any, ids: list[int]) -> dict[int, str]:
        from nest_auth import known_as  # noqa: PLC0415

        found = known_as(request.app.state.nest, db, ids)  # the names shown; never an email
        return {i: (getattr(u, "name", "") or f"#{i}") for i, u in found.items()}

    register("site.", SitePolicy(names))

    def may_follow_room(request: Any, name: str) -> bool:
        return access(request, name[len("chat.room.") :]) is not None

    def may_follow_inbox(request: Any, name: str) -> bool:  # a talk's member: their own
        speaker = name[len("chat.inbox.") :]
        if not speaker.startswith("u"):
            return False
        from nest_auth import current_user  # noqa: PLC0415

        user = current_user(request)
        return user is not None and speaker == f"u{user.id}"

    host.realtime.topic("chat.room.*", authorize=may_follow_room)
    host.realtime.topic("chat.inbox.*", authorize=may_follow_inbox)
    host.state.update(
        base=base,
        realtime=host.realtime,
        limits=limits,
        mute_hours=lambda: service.hour_choices(mute_hours.read()),
    )

    def waiting(request: Any) -> dict[str, int] | None:  # reported messages, for this moderator
        if host.answered("reports.open"):  # the application counts all its reports itself
            return None
        n = service.waiting(db, lambda room: judges(request, room))
        return {"chat": n} if n else None

    def signs_changed(under: dict[str, list[int]]) -> None:
        for room, ids in under.items():
            host.gather("chat.changed", {"room": room, "ids": ids, "what": "signs"})

    def join(ask: dict[str, Any]) -> Any:
        """account.join: see service.join; the open pages then hear whose words they no longer show."""
        under = service.signed(ask["s"], ask["old"])  # (of two signs under one message one stays)
        blocks = service.join(ask["s"], ask["old"], ask["new"], ask["name"])

        def tell() -> None:
            for user_id, speaker in blocks:
                host.gather("chat.blocked", {"user_id": user_id, "speaker": speaker, "on": True})
            signs_changed(under)

        return tell

    def forget(user_id: Any) -> bool:
        signs_changed(service.forget(db, int(user_id)))
        return True

    @host.background(single=True)
    async def _daily() -> None:
        """The mutes that ended go with their reasons, also where nobody asks after them; the words reported long ago too."""
        await asyncio.sleep(60)
        while True:
            try:
                await run_in_threadpool(service.no_longer_kept, db)
            except Exception:  # noqa: BLE001 - tried again later
                host.log.exception("chat: the ended mutes and the old copies were not deleted")
            await asyncio.sleep(24 * 3600)

    host.answer("account.forget", forget)
    host.answer("account.join", join)
    host.answer("account.export", lambda uid: service.export(db, int(uid)))
    if host.settings.get("tell_blocked"):  # (nobody answering is not the same as an empty answer: the forum then asks nothing)
        host.answer("people.blocked", lambda uid: service.accounts_blocked(db, int(uid)))
    host.answer("admin.waiting", waiting)
    host.answer("reports.waiting", lambda uid: service.waiting_about(db, int(uid)))
    host.answer("audit.acts", lambda _key=None: ACTS)
    host.answer("audit.names", numbered("chat", {"chat.message": "Chat message {n}"}))
    host.answer("chat.limits", lambda _key=None: limits())  # for an application's own routes
    host.answer("chat.mute_hours", lambda _key=None: service.hour_choices(mute_hours.read()))
    if host.route is not None:  # another module may show the rooms on pages of its own
        host.mount(router)
    host.admin(admin)
