"""Comments on anything: a page embeds {{ comments("module.kind:id") }}.

The subject is a name, not a foreign key, so any module's records can be
commented without the comments module knowing them; the form carries the
subject signed, so nobody can post to one a page did not offer. Comments are
plain text. Guests (when allowed) wait for a moderator; robots meet a
honeypot, a minimum time and a limit per address.
"""

from __future__ import annotations

from nest_auth import in_words, numbered

from nest import ModuleHost
from nest.text import render_plain
from nest_comments.service import Node, forget_module, thread
from nest_comments.web import admin, router, thread_html

__all__ = ["Node", "thread", "thread_html"]

STATES = {"pending": "Waiting", "approved": "comments::Published", "spam": "Spam", "deleted": "comments::Deleted"}


ACTS = {  # what the moderators did, in the audit log's words
    "comments.approved": ("Comment published", in_words(STATES)),
    "comments.spam": ("Comment marked as spam", in_words(STATES)),
    "comments.deleted": ("Comment deleted", in_words(STATES)),
    "comments.pending": ("Comment put back to wait", in_words(STATES)),
    "comments.change": "Comment changed",
}


def setup(host: ModuleHost) -> None:
    base = "" if host.route in (None, "/") else host.route
    host.state.update(
        action=base,
        allow_guests=host.live("allow_guests", bool),
        moderation=host.live("moderation"),
        max_depth=host.live("max_depth", int),
        min_seconds=host.live("min_seconds", float),
        per_hour=host.live("per_hour", int),
        members_per_hour=host.live("members_per_hour", int),
        login="/",
    )

    host.template_filter("plain", render_plain)
    # a module uninstalled from the application: the threads on its records go too
    db = host.bound("nest.db")
    host.answer("module.removed", lambda name: forget_module(db, str(name)))

    def waiting(_key: object) -> dict[str, int] | None:
        from sqlalchemy import func, select

        from nest_comments.models import Comment

        with db.session() as s:
            n = s.scalar(
                select(func.count()).select_from(Comment).where(Comment.status == "pending")
            )
        return {"comments": n} if n else None

    def join(ask: dict) -> None:
        """account.join: the comments of an account made one with another are the other's, under its name."""
        from sqlalchemy import update

        from nest_comments.models import Comment

        ask["s"].execute(update(Comment).where(Comment.user_id == ask["old"])
                         .values(user_id=ask["new"], author_name=ask["name"][:120], author_email=""))

    host.answer("account.join", join)
    host.answer("audit.acts", lambda _key=None: ACTS)
    host.answer("audit.names", numbered("comments", {"comments.comment": "Comment {n}"}))
    host.answer("admin.waiting", waiting)  # the panel shows how many wait for a moderator

    @host.context
    def _comments(request):
        return {"comments": lambda subject: thread_html(request, subject)}

    host.mount(router)
    host.admin(admin)  # moderation, in the admin panel

    def waiting(_key: object = None) -> list[dict]:
        """For the keeper (agent.attention): how many comments wait for a moderator."""
        from sqlalchemy import func, select  # noqa: PLC0415

        from nest_comments.models import Comment  # noqa: PLC0415

        with host.bound("nest.db").session() as s:
            count, oldest = s.execute(
                select(func.count(Comment.id), func.min(Comment.created_at)).where(
                    Comment.status == "pending"
                )
            ).one()
        root = host.admin_root or "/admin"
        return [
            {
                "key": "comments.pending",
                "label": "Comments awaiting approval",
                "count": count,
                "oldest": oldest,
                "path": f"{root}/comments/",
            }
        ]

    host.answer("agent.attention", waiting)
