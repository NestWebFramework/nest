"""Ideas and design documents, from proposed to released (see module.yml and the README).

In Python: ``erase(request, user_id)`` after nest_forum.erase, where a site erases all a member wrote; ``of_release(request,
shelf, version)`` the proposals a version brought, for its news; ``readable(request, shelf)`` whether anything on a shelf is
for this reader, for a menu. By lookup, from another module or its thread: ``proposals.take`` and ``proposals.withdraw``
(service.take, service.withdraw), ideas sent from another site."""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.concurrency import run_in_threadpool

from nest import ModuleHost
from nest.host import module_state

__all__ = ["erase", "of_release", "readable", "setup"]


def erase(request: Any, user_id: int) -> None:
    from nest_proposals import service  # noqa: PLC0415

    service.erase(module_state(request, "proposals")["host"], int(user_id))


def readable(request: Any, shelf: str) -> bool:
    from nest_proposals.web import look  # noqa: PLC0415

    return look(request, shelf) is not None


def of_release(request: Any, shelf: str, version: str) -> list[dict[str, Any]]:
    """The proposals a version brought, those this reader may open: {"title", "href", "name", "by"} (who proposed it and
    their account's number, for their icon; "" and 0 for the team's, or for one without a name here)."""
    from nest_forum import talk  # noqa: PLC0415

    from nest_proposals import service  # noqa: PLC0415
    from nest_proposals.web import look  # noqa: PLC0415

    a, state = look(request, shelf), module_state(request, "proposals")
    if a is None:
        return []
    rows = service.released_in(request.app.state.nest.bindings.get("nest.db"), a.shelf, version, everybody=a.everybody)
    names = talk.names(request, a.board, [p.author_id for p in rows]) if a.may.read else {}
    return [{"title": p.title, "href": state["url"](p.shelf, p.id), "name": names.get(p.author_id, ""), "by": p.author_id if p.author_id in names else 0} for p in rows]


def setup(host: ModuleHost) -> None:
    from nest.host import HostError  # noqa: PLC0415
    from nest_proposals import acts, service, shelves, web  # noqa: PLC0415

    db = host.bound("nest.db")
    under = str(host.settings.get("under") or "").strip("/")
    if under and not shelves._KEY.fullmatch(under):
        raise HostError("proposals: under is one word of an address (small letters, digits and -)")
    base = "" if host.route in (None, "/") else host.route.rstrip("/")

    def url(shelf: str, *parts: Any) -> str:
        end = "/".join(str(p) for p in parts)
        return f"{base}/{shelf}/" + (f"{under}/" if under else "") + (f"{end}/" if parts and isinstance(parts[-1], int) else end)

    host.state.update(
        host=host, base=base, url=url, boards={}, shelves=shelves.parse(host.sections("proposals")),
        document_kb=host.live("document_kb", int), ideas_per_day=host.live("ideas_per_day", int), tags_most=host.live("tags_most", int),
        per_page=host.live("per_page", int), settle=lambda: service.settle(host),
        adopt=lambda **more: sum(service.adopt(host, s, **more) for s in host.state["shelves"].values()),
    )  # fmt: skip
    if host.route is not None:
        from fastapi import APIRouter  # noqa: PLC0415

        pages = APIRouter()
        pages.include_router(web.router, prefix=f"/{{shelf}}{'/' + under if under else ''}")
        host.mount(pages)

    def home(ask: Any) -> str | None:
        """forum.home: a topic of a shelf's board is read on its proposal's page."""
        if not isinstance(ask, dict) or ask.get("owner") != "proposals":
            return None
        shelf = next((s for s in host.state["shelves"].values() if s.board == ask.get("board")), None)
        if shelf is None or host.route is None:
            return None
        p = service.by_topic(db, int(ask["topic"])) if ask.get("topic") else None
        return url(shelf.key, p.id) if p is not None else url(shelf.key)

    def urls(_key: Any = None) -> list[dict[str, Any]]:
        """seo.urls: the documents anyone may read, and nothing else."""
        if host.route is None:
            return []
        return [{"path": url(p.shelf, p.id), "title": p.title, "lastmod": p.published_at, "kind": "proposals"}
                for p in service.open_ones(db) if p.shelf in host.state["shelves"]]  # fmt: skip

    host.answer("forum.home", home)
    host.answer("seo.urls", urls)
    host.answer("audit.acts", lambda _key=None: acts.ACTS)
    host.answer("audit.names", acts.names)
    host.answer("proposals.take", lambda told: service.take(host, told))
    host.answer("proposals.withdraw", lambda told: service.withdraw(host, told))
    host.answer("account.forget", lambda uid: service.forget(host, int(uid)))
    host.answer("account.join", lambda ask: service.join_members(host, ask["s"], ask["old"], ask["new"]))
    host.answer("account.export", lambda uid: service.export(db, int(uid)))

    @host.background(single=True)
    async def look_after() -> None:
        """The boards put in place and what they had taken as ideas, at the start (looked at twice again: the application may bring topics
        there then); and each minute, what the releases brought."""
        looks = {0, 1, 15}
        turn = 0
        while True:
            try:
                if turn in looks:
                    await run_in_threadpool(host.state["adopt"])
                if host.answered("releases.of"):
                    await run_in_threadpool(host.state["settle"])
            except Exception:  # noqa: BLE001 - the database is away: again in a minute
                host.log.exception("the proposals could not be looked after")
            else:
                turn += 1
            await asyncio.sleep(60)
