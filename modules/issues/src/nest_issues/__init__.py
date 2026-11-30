"""issues: members report what is wrong, from where they are; errors nobody reports are
caught; the keeper triages them. See module.yml."""

from __future__ import annotations

import logging

from nest import ModuleHost
from nest_issues.web import admin, keeper, router


def setup(host: ModuleHost) -> None:
    from nest_issues import errors, service  # noqa: PLC0415

    db = host.bound("nest.db")
    app = getattr(
        getattr(host, "_nest", None), "manifest", None
    )  # the application's version, not the module's
    version = str(getattr(getattr(app, "module", None), "version", "") or "")
    catcher = errors.Catcher(lambda **item: service.record_error(db, **item), version=version)
    host.state.update(
        settings=host.settings,
        base="" if host.route in (None, "/") else host.route.rstrip("/"),
        storage=host.bound_if("nest.storage"),  # where screenshots are kept, if any
        version=version,
        catcher=catcher,
        limit=errors.Limit(),
    )

    def waiting_count(_key: object = None) -> dict[str, int] | None:
        n, _oldest = service.waiting(db)
        return {"issues": n} if n else None

    host.answer("admin.waiting", waiting_count)  # the panel shows how many are new

    def attention(_key: object = None) -> list[dict]:
        """For the keeper (agent.attention): new reports, and errors seen in the last day."""
        n, oldest = service.waiting(db)
        root = host.admin_root or "/admin"
        out = [
            {
                "key": "issues.new",
                "label": "New reports",
                "count": n,
                "oldest": oldest,
                "path": f"{root}/issues/",
            }
        ]
        fresh = service.new_errors(db)
        if fresh:
            out.append(
                {
                    "key": "issues.errors",
                    "label": "Errors seen in the last day",
                    "count": fresh,
                    "path": f"{root}/issues/errors",
                }
            )
        return out

    host.answer("agent.attention", attention)

    def unread(user_id: object = None) -> int:
        """For a site's own pages: how many of a member's reports have an answer unseen."""
        return service.unread(db, int(user_id)) if isinstance(user_id, int) else 0

    host.answer("issues.unread", unread)
    root = logging.getLogger()

    @host.on_startup
    def listen() -> None:
        root.addHandler(catcher)
        catcher.start()

    @host.on_shutdown
    def stop() -> None:
        root.removeHandler(catcher)
        catcher.stop()

    if host.route is not None:
        host.mount(router)
        host.mount(keeper, csrf=False)  # a bearer token on every request; no cookie is read
    host.admin(admin)
