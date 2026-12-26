"""issues: members report what is wrong, from where they are; errors nobody reports are
caught; the keeper triages them. See module.yml."""

from __future__ import annotations

import logging
from typing import Any

from nest_auth import by_field, current_user, numbered

from nest import ModuleHost, admin_url
from nest_issues.web import admin, feed, keeper, router

STATES = {
    "new": "Sent",
    "seen": "Seen",
    "planned": "Being fixed",
    "fixed": "Fixed",
    "wontfix": "Will not be changed",
    "duplicate": "Already reported",
    "open": "Open",
    "ignored": "Ignored",
}
FIELDS = {"status": "Status", "fixed_in": "Fixed in (version)", "duplicate_of": "Duplicate of #", "github": "GitHub issue",
          "version": "Found in (version)", "reason": "Why it stays as it is"}
ACTS: dict[str, Any] = {  # what the administrators (and the keeper) did, in the audit log's words
    "issues.reply": "Report answered",
    "issues.note": "Internal note on a report",
    "issues.answer_all": "Everyone answered, on the board",
    "issues.publish": "Report published on the board",
    "issues.show": "Report shown to the other members, with its writer's yes",
    "issues.keep": "Report kept private, though its writer would show it",
    "issues.unpublish": "Report taken off the board",
    "issues.state": ("Report: its state changed", by_field(FIELDS, STATES)),
    "issues.delete": "Report deleted",
    "issues.error": ("Error: its state changed", by_field(FIELDS, STATES)),
}


def _opens(request: Any, kind: str, number: str) -> str | None:
    user = current_user(request)
    if kind != "issues.issue" or user is None or not user.can("issues.answer"):
        return None
    return f"{admin_url(request, 'issues')}/{number}"


def setup(host: ModuleHost) -> None:
    from nest_issues import errors, service, shown  # noqa: PLC0415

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
        n = service.waiting(db)[0] + shown.how_many(db, seen=True)
        return {"issues": n} if n else None

    def join(ask: dict) -> None:
        """account.join: the reports of an account made one with another are the other's, and what it added to them, under its name."""
        from sqlalchemy import select, update  # noqa: PLC0415

        from nest_issues.models import Issue, Note  # noqa: PLC0415

        s, name, its = ask["s"], ask["name"][:120], select(Issue.id).where(Issue.user_id == ask["old"])
        s.execute(update(Note).where(Note.staff.is_(False), Note.issue_id.in_(its)).values(name=name).execution_options(synchronize_session=False))
        s.execute(update(Issue).where(Issue.user_id == ask["old"]).values(user_id=ask["new"], user_name=name))

    host.answer("account.join", join)
    host.answer("audit.acts", lambda _key=None: ACTS)
    host.answer("audit.names", numbered("issues", {"issues.issue": "Report {n}", "issues.error": "Error {n}"}, _opens))
    host.answer("admin.waiting", waiting_count)  # the panel shows how many are new

    def add_report(item: dict) -> int | None:
        """issues.add: a report filed by another module for one of its members (a writing reported
        on a game's porch): kept like one sent from the form, by the site's limits (IssueError
        when refused). ``item``: kind, body, page, user_id, user_name, context."""
        from nest_issues.web import _int  # noqa: PLC0415

        settings = host.settings
        return service.add(
            db, kind=str(item.get("kind") or "other"), body=str(item.get("body") or ""),
            context=dict(item.get("context") or {}), page=str(item.get("page") or ""),
            user_id=item.get("user_id"), user_name=str(item.get("user_name") or ""), address=str(item.get("address") or ""),
            allowed_kinds=[k for k, _ in service.kinds(settings.get("kinds"))],
            max_length=_int(settings, "max_length", 4000), max_links=_int(settings, "max_links", 5),
            per_hour=_int(settings, "per_hour", 6),
        )

    host.answer("issues.add", add_report)  # (another module's report: the porch's)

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
        if to_show := shown.how_many(db, seen=True):
            out.append({"key": "issues.show", "label": "Reports their writers would show the others", "count": to_show,
                        "path": f"{root}/issues/?status=show"})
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
    host.answer("account.forget", lambda user_id: shown.forget(db, int(user_id)))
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
        host.mount(feed)
        host.mount(keeper, csrf=False)  # a bearer token on every request; no cookie is read
    host.admin(admin)
