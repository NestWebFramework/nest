"""An icon for each member, by itself (see module.yml).

It answers ``people.icons``; the pages ask ``nest_auth.icons_of`` for all their members at once and draw each with
``auth/icon.html``. An application may say that a member keeps the one they have for now (kept from writing, they would
come back looking like another): answer ``avatars.stays`` (an account's number) with True, else None.
"""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.concurrency import run_in_threadpool

from nest import ModuleHost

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
    host.answer("account.forget", lambda uid: service.forget(db, int(uid), int(host.settings.get("hold_days"))))
    host.answer("account.export", lambda uid: {"icon": service.icons(db, [int(uid)]).get(int(uid))})
    host.answer("audit.acts", lambda _key=None: ACTS)

    @host.context
    def _avatars(request: Any) -> dict[str, Any]:
        """``avatars.mine()``: the reader's own, for a page of the application's (avatars/_mine.html draws it)."""
        return {"avatars": {"mine": lambda: web.mine(request)}}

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
