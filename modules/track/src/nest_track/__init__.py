"""The life of what people propose or report, for the modules that show it (see module.yml, service).

In their templates: ``track/_life.html`` (with ``life``: service.life) draws the steps, and
``track/_support.html`` the button (``action``, ``support``: {n, mine, may}, ``words``: {on, off, n})."""

from __future__ import annotations

from typing import Any

from nest import ModuleHost
from nest_track import service

__all__ = ["service", "setup"]


def setup(host: ModuleHost) -> None:
    def forget(user_id: Any) -> bool:
        service.forget_member(host.bound("nest.db"), int(user_id))
        return True

    host.answer("account.forget", forget)
    host.answer("account.export", lambda uid: service.export(host.bound("nest.db"), int(uid)))
    host.answer("account.join", lambda ask: service.join_members(ask["s"], ask["old"], ask["new"]))
