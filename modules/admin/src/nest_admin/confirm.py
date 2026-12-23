"""A step before a risky action, on the server's side: it holds whatever the page did.

    if not confirmed(form, typed=site.slug):
        return ask(request, form, title=_("Delete {name}?", name=site.name),
                   facts=[_("12 people are on it now")], button=_("Delete it"), typed=site.slug)

``ask`` answers a page with the facts and the form again; its button sends the same values, confirmed.
A client that reads no page (a script, an API client) gets a 409 instead: nothing was done.
In a page, ``ui.confirm`` (admin/ui.html) asks before sending, and sends what ``confirmed`` looks for.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from nest import render
from nest_admin.notices import BACK, came_from

FIELD = "confirmed"  # "yes", or the name typed


def confirmed(form: Mapping[str, Any], typed: str | None = None) -> bool:
    """Whether the form was sent confirmed: pressed on, or (``typed``) with that very name typed."""
    said = str(form.get(FIELD) or "").strip()
    return said == typed.strip() if typed is not None else said == "yes"


def ask(
    request: Request,
    form: Any = None,
    *,
    title: str,
    button: str,
    facts: Iterable[str] = (),
    typed: str | None = None,
    danger: bool = True,
    back: str | None = None,
    action: str | None = None,
) -> Response:
    """The question as a page of its own. ``form``: the values to send again (files are not)."""
    if "text/html" not in request.headers.get("accept", "") and request.headers.get("hx-request") != "true":
        needs = typed if typed is not None else "yes"
        return JSONResponse({"detail": "confirmation needed", "asked": title, FIELD: needs}, status_code=409)
    pairs = form.multi_items() if hasattr(form, "multi_items") else list(dict(form or {}).items())
    return render(
        request,
        "admin/confirm.html",
        title=title,
        facts=list(facts),
        button=button,
        typed=typed,
        danger=danger,
        wrong=bool(form) and typed is not None and bool(form.get(FIELD)),
        action=action or request.url.path,
        values=[(k, v) for k, v in pairs if isinstance(v, str) and k not in (FIELD, BACK, "csrf_token")],
        back=back or came_from(request) or f"{request.app.state.nest.admin_root or ''}/",
    )
