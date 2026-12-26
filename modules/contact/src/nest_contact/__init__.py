"""contact: a contact form whose messages are kept for the site's admins. See module.yml.

    from nest_contact import erase
    erase(request, user.id)      # the messages a member signed with their account, deleted

Without importing: ``host.lookup("contact.unmailed", request)``, the subjects whose messages are mailed to
nobody ([{"key", "label"}]; all of them where the environment says no mail), for a site that says they are.
"""

from __future__ import annotations

import asyncio
from typing import Any

from nest_auth import current_user, in_words, numbered
from starlette.concurrency import run_in_threadpool

from nest import ModuleHost, admin_url
from nest_contact import check, forward, service, subjects
from nest_contact.web import admin, router

__all__ = ["erase"]

DAY = 86400  # seconds between two looks for what is to be deleted

STATES = {"new": "contact::new", "read": "contact::read", "archived": "contact::archived", "spam": "Spam", "check": "contact::to check"}
ACTS = {  # what the administrators did, in the audit log's words
    "contact.status": ("Contact message: its state changed", in_words(STATES)),
    "contact.delete": ("Contact message deleted", in_words(STATES)),
    "contact.photo_publish": ("Visitor's photo published", lambda s, before, after: (s._("Contact message {n}", n=before[1:]), after)),
    "contact.photo_reject": ("Visitor's photo rejected, deleted", lambda s, before, after: (s._("Contact message {n}", n=before[1:]), after)),
}


def _opens(request: Any, kind: str, number: str) -> str | None:
    user = current_user(request)
    if kind != "contact.message" or user is None or not number.isdecimal():
        return None
    reach = subjects.reach(request.app.state.nest.module_state["contact"]["settings"], user)
    if reach != subjects.ALL and (not reach or service.one(request.app.state.nest.bindings.get("nest.db"), int(number), reach=reach) is None):
        return None
    return f"{admin_url(request, 'contact')}/{number}"


def erase(request: Any, user_id: int) -> int:
    """All a member sent signed with their account, deleted, photos too. How many messages. One sent
    without the name is nobody's here: it goes when its time has passed."""
    nest = request.app.state.nest
    return service.erase(nest.bindings.get("nest.db"), int(user_id), nest.module_state["contact"]["storage"])


def setup(host: ModuleHost) -> None:
    host.state["settings"] = host.settings
    host.state["base"] = "" if host.route in (None, "/") else host.route.rstrip("/")
    db = host.bound("nest.db")
    host.state["storage"] = host.bound_if("nest.storage")  # where photos are kept, if any
    host.state["lookup"] = host.lookup
    host.state["galleries"] = lambda: host.has_module("gallery")

    def problems(values: Any) -> list[tuple[str, dict[str, Any]]]:
        return subjects.problems(values) + check.problems(values)

    for words, params in problems(host.settings):  # the site starts all the same
        host.log.warning(words.format(**params))
    host.check_settings(lambda values: [host.translator().gettext(words, **params) for words, params in problems(values)])

    def waiting_count(request: Any = None) -> dict[str, int] | None:
        """How many are new or to be checked, of those this user reads."""
        user = current_user(request) if request is not None else None
        reach = subjects.reach(host.settings, user) if user is not None else subjects.ALL
        n, _oldest = service.waiting(db, reach) if reach else (0, None)
        return {"contact": n} if n else None

    host.answer("audit.acts", lambda _key=None: ACTS)
    host.answer("audit.names", numbered("contact", {"contact.message": "Contact message {n}", "contact.photo": "Photo {n}"}, _opens))
    host.answer("admin.waiting", waiting_count)  # the panel shows how many are new

    def attention(_key: object = None) -> list[dict]:
        """For the keeper (agent.attention): how many messages are new."""
        from nest_contact import photos  # noqa: PLC0415

        n, oldest = service.waiting(db, statuses=("new",))
        root = host.admin_root or "/admin"
        out = [
            {
                "key": "contact.new",
                "label": "New contact messages",
                "count": n,
                "oldest": oldest,
                "path": f"{root}/contact/",
            }
        ]
        n, oldest = service.waiting(db, statuses=("check",))
        if n:
            out.append({"key": "contact.check", "label": "Contact messages to check", "count": n, "oldest": oldest,
                        "path": f"{root}/contact/?status=check"})  # fmt: skip
        waiting_photos = photos.pending_count(db)
        if waiting_photos:
            out.append(
                {
                    "key": "contact.photos",
                    "label": "Visitors' photos waiting to be published or rejected",
                    "count": waiting_photos,
                    "path": f"{root}/contact/?status=photos",
                }
            )
        return out

    host.answer("agent.attention", attention)

    def page(_key: object = None) -> list[dict]:
        """For the sitemap: the contact page."""
        return [{"path": f"{host.state['base']}/", "title": "Contact", "kind": "contact", "subject": "contact.form"}]

    host.answer("seo.urls", page)

    def unmailed(request: Any) -> list[dict[str, str]]:
        environ = request.app.state.nest.environ
        return [{"key": key, "label": label} for key, label in service.topics(host.settings.get("topics"))
                if not forward.wanted(subjects.address_of(host.settings, key), environ)]  # fmt: skip

    host.answer("contact.unmailed", unmailed)

    # what a member signed with their account goes with it, and is in what they download
    host.answer("account.forget", lambda user_id: service.erase(db, int(user_id), host.state["storage"]))
    host.answer("account.join", lambda ask: service.join(ask["s"], ask["old"], ask["new"], ask["name"]))

    def export(user_id: Any) -> dict[str, Any] | None:
        rows = [{"at": m.created_at.isoformat(timespec="seconds") + "Z", "subject": m.topic, "name": m.name, "email": m.email,
                 "page": m.about, "message": m.body} for m in service.written_by(db, int(user_id))]  # fmt: skip
        return {"messages": rows} if rows else None

    host.answer("account.export", export)

    @host.background(single=True)
    async def forget_old() -> None:
        """What is older than keep_days deleted, once a day (also where nobody writes any more), and where the
        messages of the days before came from."""
        while True:
            try:
                await run_in_threadpool(service.forget_old, db, int(host.settings.get("keep_days") or 0), host.state["storage"])
                await run_in_threadpool(service.forget_addresses, db)
                await run_in_threadpool(check.forget_spent, db)
            except Exception:  # noqa: BLE001 - tomorrow again
                host.log.exception("the old messages could not be deleted")
            await asyncio.sleep(DAY)

    if host.route is not None:
        host.mount(router)
    host.admin(admin)
