"""Ratings: stars, useful-or-not and up/down votes on any module's records. See module.yml.

{{ rating("coaches.operator:flixbus", "stars", name="FlixBus", item="Organization") }}
host.lookup("rating.summary", "coaches.operator:flixbus")   -> {"average": 4.2, "count": 37, ...}
host.lookup("rating.summaries", [subject, ...])               -> {subject: {...}}
"""

from __future__ import annotations

from typing import Any

from nest import ModuleHost

__all__: list[str] = []


def _votes(s: Any, before: str, after: str) -> tuple[str, str]:
    return tuple(s._("{n} votes", n=v) if v else "" for v in (before, after))  # type: ignore[return-value]


ACTS = {  # what the administrators did, in the audit log's words (a subject is named by its own module)
    "rating.close": "Voting closed",
    "rating.open": "Voting open again",
    "rating.reset": ("Votes deleted, counted anew", _votes),
    "rating.forget": ("One visitor's votes deleted", _votes),
}


def names(asked: tuple[Any, set[tuple[str, str]]]) -> dict[tuple[str, str], dict[str, Any]]:
    from nest import translator

    said = translator(asked[0]).scoped("rating")[0]("a visitor")
    return {(target, scope): {"name": said, "href": None} for target, scope in asked[1] if target == "rating:visitor"}


def setup(host: ModuleHost) -> None:
    from nest_rating import service
    from nest_rating.web import admin, router, widget

    host.state.update(host=host, base="" if host.route in (None, "/") else host.route)

    def db() -> Any:
        return host.bound("nest.db")

    @host.context
    def _rating(request: Any) -> dict[str, Any]:
        return {"rating": lambda subject, kind="stars", **kw: widget(request, subject, kind, **kw)}

    host.answer(
        "rating.summary",
        lambda subject: service.summary(db(), str(subject)).as_dict() if subject else None,
    )
    host.answer(
        "rating.summaries",
        lambda subjects: (
            {k: v.as_dict() for k, v in service.summaries(db(), list(subjects)).items()}
            if isinstance(subjects, (list, tuple, set))
            else None
        ),
    )

    def voted_by(key: object = None) -> dict[str, int] | None:
        """For another module: what a member voted on, (user id, subject prefix) -> {subject: value}."""
        if not isinstance(key, tuple) or len(key) != 2 or not isinstance(key[0], int):
            return None
        return service.voted_by(db(), key[0], str(key[1] or ""))

    host.answer("rating.voted_by", voted_by)

    def cookies(_key: object = None) -> list[dict]:
        """The voter's cookie, for the consent module: necessary (set only when the visitor
        votes, so the same visitor counts once)."""
        return [
            {
                "name": service.COOKIE,
                "purpose": "necessary",
                "service": "rating",
                "provider": "",
                "owner": "rating",
                "duration": "1 year",
                "description": "Set when you vote (stars, useful or not): counts your vote once, and lets you change it.",
            }
        ]

    host.answer("consent.cookies", cookies)

    def waiting(_key: object = None) -> list[dict]:
        """For the keeper (agent.attention): visitors who voted on many subjects in a day."""
        found = service.bursts(db())
        root = host.admin_root or "/admin"
        return [
            {
                "key": "rating.bursts",
                "label": "Visitors with suspiciously many votes",
                "count": len(found),
                "oldest": None,
                "path": f"{root}/rating/",
            }
        ]

    host.answer("agent.attention", waiting)
    host.answer("audit.acts", lambda _key=None: ACTS)
    host.answer("audit.names", names)
    host.mount(router)
    host.admin(admin)
