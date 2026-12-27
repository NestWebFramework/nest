"""The next meeting: its day, hour and place on the site, and who comes (see module.yml and the README).

    from nest_meetings import coming_up, next_of
    next_of(request)                     # the one on now, or the next, that this reader may see; None
    coming_up(request, most=3)

Without importing: ``host.lookup("meetings.next", request)``; in a template ``meetings.next()``, drawn by
``meetings/_next.html``. It answers the bell (``bell.rows``, ``bell.count``, ``bell.seen``)."""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.concurrency import run_in_threadpool

from nest import ModuleHost

__all__ = ["coming_up", "next_of", "service", "setup"]

from nest_meetings import service

FIELDS = {"name": "Its name", "when": "The day and the hour", "minutes": "Minutes", "place": "The place", "for": "Who may see it"}


def next_of(request: Any, *, audience: str = "") -> dict[str, Any] | None:
    """The meeting on now, or else the next one, that this reader may see (of one audience, if it is said)."""
    from nest_meetings import web  # noqa: PLC0415

    return web.next_of(request, audience=audience)


def coming_up(request: Any, *, audience: str = "", most: int = 10) -> list[dict[str, Any]]:
    """Those on now and those ahead, the nearest first, without the ones called off."""
    from nest_meetings import web  # noqa: PLC0415

    return web.coming_up(request, audience=audience, most=most)


def parts(sentence: str, **said: tuple[str, str]) -> list[dict[str, str]]:
    """A translated sentence with {places} as the bell's parts: ``parts("{who} came", who=("Ana", "who"))``."""
    from string import Formatter  # noqa: PLC0415

    out = []
    for words, place, _spec, _conv in Formatter().parse(sentence):
        if words:
            out.append({"text": words, "as": ""})
        if place in said:
            out.append({"text": said[place][0], "as": said[place][1]})
    return out


def setup(host: ModuleHost) -> None:
    from nest_auth import active_user, by_field  # noqa: PLC0415

    from nest_meetings import web  # noqa: PLC0415

    db = host.bound("nest.db")
    host.state.update(base="" if host.route in (None, "/") else host.route.rstrip("/"))

    # --- the bell ---------------------------------------------------------------------------

    def rows(ask: dict[str, Any]) -> list[dict[str, Any]]:
        language = ask.get("language") or host.default_language
        _ = host.translator(language).scoped("meetings")[0]
        began, off = _("It has begun: {title}"), _("It is no longer held: {title}")
        told = [(m.starts_at, "start", began, m, new) for m, new in service.begun(host, db, ask["user"], ask.get("memo"))]
        told += [(m.cancelled_at, "off", off, m, new) for m, new in service.called_off(host, db, ask["user"], ask.get("memo"))]
        return [
            {"at": at, "kind": f"meetings.{kind}", "parts": parts(sentence, title=(service.said(m.titles, language), "title")),
             "href": f"{host.state['base']}/{m.id}", "new": new, "where": "", "by": None, "quiet": False}
            for at, kind, sentence, m, new in sorted(told, key=lambda t: t[0], reverse=True)[: ask.get("limit") or None]
        ]  # fmt: skip

    def count(ask: dict[str, Any]) -> int:
        return sum(new for some in (service.begun, service.called_off) for _m, new in some(host, db, ask["user"], ask.get("memo")))

    host.answer("bell.rows", rows)
    host.answer("bell.count", count)
    host.answer("bell.seen", lambda ask: service.seen(db, ask["user"].id, ask["at"]))

    # --- an account -----------------------------------------------------------------------------

    def with_rights(user_id: int) -> Any:
        user = active_user(db, user_id)
        return user and (host.lookup("auth.rights", user) or user)

    host.answer("place.changed", lambda user_id: service.reads_less(host, db, with_rights, user_id))
    host.answer("account.forget", lambda uid: service.forget(db, int(uid)))
    host.answer("account.join", lambda ask: service.join_members(ask["s"], ask["old"], ask["new"]))
    host.answer("account.export", lambda uid: service.export(db, int(uid), host.default_language))

    # --- for the other modules ----------------------------------------------------------------------

    host.answer("meetings.next", web.next_of)
    host.answer("audit.names", web.names)
    host.answer("audit.acts", lambda _key=None: {
        "meetings.make": ("Meeting made", by_field(FIELDS)),
        "meetings.change": ("Meeting changed", by_field(FIELDS)),
        "meetings.cancel": "Meeting called off",
        "meetings.restore": "Meeting held after all",
    })  # fmt: skip

    @host.context
    def _meetings(request: Any) -> dict[str, Any]:
        return {"meetings": {"next": lambda audience="": web.next_of(request, audience=audience),
                             "coming_up": lambda audience="", most=10: web.coming_up(request, audience=audience, most=most)}}  # fmt: skip

    @host.background(single=True)
    async def _tidy() -> None:
        await asyncio.sleep(120)
        while True:
            try:
                await run_in_threadpool(service.tidy, db)
            except Exception:  # noqa: BLE001 - tried again in an hour
                host.log.exception("meetings: who came to those that are over was not deleted")
            await asyncio.sleep(3600)

    if host.route is not None:
        host.mount(web.router)
