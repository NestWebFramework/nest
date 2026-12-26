"""An icon for each member, by itself (see module.yml).

It answers ``people.icons``; the pages ask ``nest_auth.icons_of`` for all their members at once and draw each with
``auth/icon.html``. An application may say that a member keeps the one they have for now (kept from writing, they would
come back looking like another): answer ``avatars.stays`` (an account's number) with True, else None.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from starlette.concurrency import run_in_threadpool

from nest import ModuleHost

AGAIN = 60  # seconds after which an account that went is looked at once more
ACTS = {"avatars.change": "Given another icon"}


def setup(host: ModuleHost) -> None:
    from nest_avatars import service, web  # noqa: PLC0415
    from nest_avatars.admin import admin  # noqa: PLC0415

    db = host.bound("nest.db")
    host.state.update(
        base=None if host.route is None else "" if host.route == "/" else host.route.rstrip("/"),
        changes_a_day=host.live("changes_a_day", int),
        hold_days=host.live("hold_days", int),
    )
    host.answer("people.icons", lambda ids: service.icons(db, ids))
    went: dict[int, float] = {}  # accounts said to go, and when

    def forget(uid: int) -> None:
        went[int(uid)] = time.monotonic()
        service.forget(db, int(uid), int(host.settings.get("hold_days")))

    host.answer("account.forget", forget)
    host.answer("account.join", lambda ask: service.join(ask["s"], ask["old"], ask["new"], int(host.settings.get("hold_days"))))
    host.answer("account.export", lambda uid: {"icon": service.icons(db, [int(uid)]).get(int(uid))})
    host.answer("audit.acts", lambda _key=None: ACTS)

    @host.context
    def _avatars(request: Any) -> dict[str, Any]:
        """``avatars.mine()``: the reader's own, for a page of the application's (avatars/_mine.html draws it)."""
        return {"avatars": {"mine": lambda: web.mine(request)}}

    @host.background
    async def _again() -> None:
        """A page of theirs drawn between account.forget and the account's removal was given a new icon: it is
        nobody's too, now that the account is gone."""
        while True:
            await asyncio.sleep(AGAIN)
            due = [uid for uid, at in list(went.items()) if time.monotonic() - at >= AGAIN / 2]
            try:
                if due:
                    await run_in_threadpool(service.unlink, db, due, int(host.settings.get("hold_days")))
                for uid in due:
                    went.pop(uid, None)
            except Exception:  # noqa: BLE001 - tried again in a minute
                host.log.exception("avatars: the icon of an account that went was not let go")

    @host.background(single=True)
    async def _tidy() -> None:
        await asyncio.sleep(90)
        while True:
            try:
                await run_in_threadpool(service.tidy, db, int(host.settings.get("hold_days")))
            except Exception:  # noqa: BLE001 - tried again tomorrow
                host.log.exception("avatars: the motifs held long enough were not let go")
            await asyncio.sleep(86400)

    if host.route is not None:
        host.mount(web.router)
    host.admin(admin)
