"""contact: a contact form whose messages are kept for the site's admins. See module.yml."""

from __future__ import annotations

from typing import Any

from nest_auth import current_user, in_words, numbered

from nest import ModuleHost, admin_url
from nest_contact.web import admin, router

STATES = {"new": "contact::new", "read": "contact::read", "archived": "contact::archived", "spam": "Spam"}
ACTS = {  # what the administrators did, in the audit log's words
    "contact.status": ("Contact message: its state changed", in_words(STATES)),
    "contact.delete": ("Contact message deleted", in_words(STATES)),
    "contact.photo_publish": ("Visitor's photo published", lambda s, before, after: (s._("Contact message {n}", n=before[1:]), after)),
    "contact.photo_reject": ("Visitor's photo rejected, deleted", lambda s, before, after: (s._("Contact message {n}", n=before[1:]), after)),
}


def _opens(request: Any, kind: str, number: str) -> str | None:
    user = current_user(request)
    if kind != "contact.message" or user is None or not user.can("contact.manage"):
        return None
    return f"{admin_url(request, 'contact')}/{number}"


def setup(host: ModuleHost) -> None:
    host.state["settings"] = host.settings
    host.state["base"] = "" if host.route in (None, "/") else host.route.rstrip("/")
    db = host.bound("nest.db")
    host.state["storage"] = host.bound_if("nest.storage")  # where photos are kept, if any
    host.state["lookup"] = host.lookup
    host.state["galleries"] = lambda: host.has_module("gallery")

    def waiting_count(_key: object = None) -> dict[str, int] | None:
        from nest_contact import service  # noqa: PLC0415

        n, _oldest = service.waiting(db)
        return {"contact": n} if n else None

    host.answer("audit.acts", lambda _key=None: ACTS)
    host.answer("audit.names", numbered("contact", {"contact.message": "Contact message {n}", "contact.photo": "Photo {n}"}, _opens))
    host.answer("admin.waiting", waiting_count)  # the panel shows how many are new

    def attention(_key: object = None) -> list[dict]:
        """For the keeper (agent.attention): how many messages are new."""
        from nest_contact import (
            photos,  # noqa: PLC0415
            service,  # noqa: PLC0415
        )

        n, oldest = service.waiting(db)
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
    if host.route is not None:
        host.mount(router)
    host.admin(admin)
