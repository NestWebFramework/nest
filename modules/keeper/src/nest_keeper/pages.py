"""What the keeper's pages share: a refusal and a word said in the reader's language, and the
question before a risky act, held on the server's side."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from nest_admin import ask, confirmed, refuse

from nest import admin_url, translator
from nest.toasts import toast
from nest_keeper import words


async def form_of(request: Request) -> Any:
    """The form, for a handler that is no coroutine: Depends(form_of)."""
    return await request.form()


def text_of(request: Request) -> Callable[..., str]:
    return translator(request).scoped("keeper")[0]


def wrong(request: Request, why: Any, status: int = 400) -> HTTPException:
    """A refusal: a browser's form comes back to its page with it, a script gets its status."""
    return HTTPException(status, words.told(request, why))


def base(request: Request) -> str:
    return admin_url(request, "keeper")


def done(request: Request, to: str, said: str = "", level: str = "success") -> RedirectResponse:
    """To a page of the keeper, with what was done."""
    if said:
        toast(request, said, level)
    return RedirectResponse(f"{base(request)}{to}", status_code=303)


def failed(request: Request, to: str, why: Any) -> Response:
    """Back to a page of the keeper, with why it was not done."""
    return refuse(request, words.told(request, why), back=f"{base(request)}{to}")


def sure(request: Request, form: Any, *, title: str, button: str, facts: Iterable[str] = (), back: str = "/") -> Response | None:
    """None when the act was confirmed, else the question as a page."""
    if confirmed(form):
        return None
    return ask(request, form, title=title, facts=[f for f in facts if f], button=button, back=f"{base(request)}{back}")
