"""contact: a contact form whose messages are kept for the site's admins. See module.yml."""

from __future__ import annotations

from nest import ModuleHost

from nest_contact.web import admin, router


def setup(host: ModuleHost) -> None:
    host.state["settings"] = host.settings
    host.state["base"] = "" if host.route in (None, "/") else host.route.rstrip("/")
    db = host.bound("nest.db")

    def waiting_count(_key: object = None) -> dict[str, int] | None:
        from nest_contact import service  # noqa: PLC0415

        n, _oldest = service.waiting(db)
        return {"contact": n} if n else None

    host.answer("admin.waiting", waiting_count)  # the panel shows how many are new

    def attention(_key: object = None) -> list[dict]:
        """For the keeper (agent.attention): how many messages are new."""
        from nest_contact import service  # noqa: PLC0415

        n, oldest = service.waiting(db)
        root = host.admin_root or "/admin"
        return [
            {
                "key": "contact.new",
                "label": "New contact messages",
                "count": n,
                "oldest": oldest,
                "path": f"{root}/contact/",
            }
        ]

    host.answer("agent.attention", attention)

    def page(_key: object = None) -> list[dict]:
        """For the sitemap: the contact page."""
        return [{"path": f"{host.state['base']}/", "title": "Contact", "kind": "contact", "subject": "contact.form"}]

    host.answer("seo.urls", page)
    if host.route is not None:
        host.mount(router)
    host.admin(admin)
