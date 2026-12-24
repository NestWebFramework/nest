"""What the panel says back: a refusal beside the form it was sent from, what was done.

* A panel form refused (``HTTPException(400, "why")``, 409, 413, 422, 5xx) comes back to the page it was
  sent from, with the reason as a notice and the values typed kept (never a secret's). Only
  a browser's form: a script, htmx and an API client get the JSON answer they always did.
* Any other error inside the panel is a page of the panel, with its reason and a way back.
* An act the audit log wants a reason for (``nest_auth.act``), sent without one: the reason is asked on a
  page of its own, which sends the same form again with it.
* ``nest.toast()`` is shown as a notice atop the page when the application has no
  notifications module (with it, that module shows them, as everywhere).

They travel to the next page in a signed cookie of the panel's own path, read once. A text too long
for it is kept by panel.js in the tab; without script the page says it was not kept.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping
from http import HTTPStatus
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import RedirectResponse, Response
from nest_auth import ActRefused, current_user
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nest import ModuleHost, local_path, render, translator
from nest.toasts import LEVELS

COOKIE = "nest_admin_said"
BACK = "panel_back"
MAX_AGE = 120
MAX_TEXT = 500
MAX_VALUE = 1000  # a text longer than this is not carried in the cookie
MAX_COOKIE = 3600  # what a browser surely keeps
PAGES = (401, 403, 404, 405, 410)  # refusals with no form to come back to
# never carried: a secret, the form's own token, and a confirmation (given again each time)
NEVER = re.compile(r"pass|secret|token|csrf|key|pin$|^code$|^sure$|^confirm", re.IGNORECASE)

SECRET = re.compile(r"pass|secret|token(?<!csrf_token)|pin$|(^|[_.-])key$", re.IGNORECASE)


def _text(value: Any) -> str:
    return " ".join(str(value).split())[:MAX_TEXT]


def _clean(data: Any) -> dict[str, Any]:
    """The cookie's content, only as this module writes it."""
    data = data if isinstance(data, dict) else {}
    items = [
        {"text": _text(i["text"]), "level": i.get("level") if i.get("level") in LEVELS else "info"}
        for i in data.get("items") or []
        if isinstance(i, dict) and isinstance(i.get("text"), str)
    ][:5]
    values = data.get("values")
    return {"items": items, "action": str(data.get("action") or ""), "values": values if isinstance(values, dict) else {}, "lost": bool(data.get("lost"))}


def _too_long(form: Any) -> bool:
    """Whether some text of the form is too long for the cookie (panel.js keeps it, in the tab)."""
    pairs = form.multi_items() if hasattr(form, "multi_items") else list(dict(form or {}).items())
    return any(isinstance(v, str) and len(v) > MAX_VALUE and not NEVER.search(k) for k, v in pairs)


def kept_values(form: Any) -> dict[str, Any]:
    """What was typed in a form, to put back in it: text only, no secret, no long text."""
    if form is None:
        return {}
    pairs = form.multi_items() if hasattr(form, "multi_items") else list(dict(form).items())
    out: dict[str, Any] = {}
    for name, value in pairs:
        if not isinstance(value, str) or NEVER.search(name) or name == BACK or len(value) > MAX_VALUE:
            continue
        out[name] = [*(out[name] if isinstance(out[name], list) else [out[name]]), value] if name in out else value
    return out


def came_from(request: Request) -> str | None:
    """The page of this panel the request was sent from (its path and query), or None."""
    root = request.app.state.nest.admin_root
    asked = getattr(request, "_form", None)  # a confirmation's page (nest_admin.ask) says where it was asked from
    said = local_path(str(asked.get(BACK)), "") if asked is not None and asked.get(BACK) else ""
    url = urlsplit(said or request.headers.get("referer") or "")
    if root is None or (not said and url.netloc != request.headers.get("host", "")):
        return None
    if url.path != root and not url.path.startswith(root.rstrip("/") + "/"):
        return None
    return url.path + (f"?{url.query}" if url.query else "")


def refuse(request: Request, text: str, *, back: str | None = None, form: Mapping[str, Any] | None = None) -> Response:
    """Send the person back to the form (``back``, or the page it was sent from) with why it was
    refused; what was typed is put back in it. ``text`` is in their language already."""
    nest = request.app.state.nest
    form = form if form is not None else getattr(request, "_form", None)
    request.state.admin_out = {
        "items": [{"text": _text(text), "level": "error"}],
        "action": request.url.path,
        "values": kept_values(form),
        "lost": _too_long(form),
    }
    return RedirectResponse(back or came_from(request) or f"{nest.admin_root or ''}/", status_code=303)


def _reason(request: Request, status: int, detail: Any) -> str:
    """Why, in the reader's language: what the handler said, else what the status means."""
    t = translator(request)
    try:
        plain = HTTPStatus(status).phrase
    except ValueError:
        plain = ""
    if isinstance(detail, str) and detail.strip() and detail != plain:
        return _text(t(detail))
    return {
        403: t("Your account may not do this."),
        404: t("It may have been moved or deleted."),
        409: t("Something else changed it meanwhile. Look again, then try once more."),
        410: t("It is no longer here."),
        413: t("What you sent is too large."),
        422: t("Some of what you sent is missing or cannot be read."),
        429: t("Too many tries. Wait a little."),
    }.get(status, t("The server could not do it. Try again; if it goes on, look at its log."))


def ask_why(request: Request, exc: ActRefused) -> Response | None:
    """The reason asked for on a page of its own, the form's values beside it; None where they cannot be
    sent again (a file, a secret: never written into a page)."""
    form = getattr(request, "_form", None)
    pairs = form.multi_items() if hasattr(form, "multi_items") else []
    if any(not isinstance(v, str) or (v and SECRET.search(k)) for k, v in pairs):
        return None
    t = translator(request)
    typed = str(form.get("why") or "") if form is not None else ""
    return render(
        request, "admin/why.html", status_code=exc.status_code, action=request.url.path, typed=typed[:MAX_TEXT],
        said=t(exc.message, **exc.params) if typed.strip() else "",
        values=[(k, v) for k, v in pairs if k not in ("why", "csrf_token", BACK)],
        back=came_from(request) or f"{request.app.state.nest.admin_root or ''}/",
    )  # fmt: skip


def answer_error(key: tuple[Request, Any]) -> Response | None:
    """The panel's answer to a refused request (``admin.error``: the request, the exception)."""
    request, exc = key
    if current_user(request) is None:
        return None  # the site's own page: a stranger is told nothing of the panel
    status = exc.status_code
    if isinstance(exc, ActRefused):
        if exc.needs_why and request.method == "POST" and (page := ask_why(request, exc)) is not None:
            return page
        why = _text(translator(request)(exc.message, **exc.params))
    else:
        why = _reason(request, status, exc.detail)
    back = came_from(request)
    if request.method == "POST" and status not in PAGES and back:
        return refuse(request, why, back=back)
    here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return render(
        request, "admin/error.html", status_code=status, headers=getattr(exc, "headers", None) or {},
        status=status, why=why, back=back if back != here else None,
    )  # fmt: skip


class NoticeMiddleware:
    """Pure ASGI: reads the cookie in, writes out what the next page is to say."""

    def __init__(self, app: ASGIApp, *, host: ModuleHost) -> None:
        self.app = app
        self.host = host

    def _read(self, scope: Scope) -> tuple[bool, dict[str, Any]]:
        for name, value in scope.get("headers", []):
            if name != b"cookie" or COOKIE.encode() not in value:
                continue
            jar = SimpleCookie()
            try:
                jar.load(value.decode("latin-1"))
                raw = self.host.unsign(jar[COOKIE].value) if COOKIE in jar else None
                return True, _clean(json.loads(base64.urlsafe_b64decode(raw.encode())) if raw else {})
            except Exception:  # noqa: BLE001 - a cookie we cannot read says nothing
                return True, _clean({})
        return False, _clean({})

    def _cookie(self, value: str, max_age: int, root: str) -> str:
        parts = [f"{COOKIE}={value}", f"Path={root or '/'}", f"Max-Age={max_age}", "HttpOnly", "SameSite=Lax"]
        return "; ".join([*parts, "Secure"] if self.host.production else parts)

    def _pack(self, data: dict[str, Any]) -> str:
        def signed(d: dict[str, Any]) -> str:
            return self.host.sign(base64.urlsafe_b64encode(json.dumps(d).encode()).decode())

        packed = signed(data)
        values = dict(data.get("values") or {})
        while len(packed) > MAX_COOKIE and values:  # the reason before the values, the short ones before the long
            del values[max(values, key=lambda k: len(json.dumps(values[k])))]
            packed = signed({**data, "values": values, "lost": True})
        return packed if len(packed) <= MAX_COOKIE else signed({"items": data["items"][:2], "action": data.get("action") or "", "lost": True})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        nest = scope["app"].state.nest if scope["type"] == "http" and "app" in scope else None
        root = (nest.admin_root or "") if nest is not None else ""
        path = scope.get("path", "")
        if not root or (path != root and not path.startswith(root.rstrip("/") + "/")):
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        had, incoming = self._read(scope)
        state["admin_said"] = incoming
        toasts = nest.plan.unit("notifications") is None  # else that module carries them
        htmx = any(n == b"hx-request" and v == b"true" for n, v in scope.get("headers", []))

        async def send_with_notices(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                out = state.get("admin_out") or {}
                items = list(out.get("items") or [])
                if toasts:
                    items += _clean({"items": state.get("toasts_out")})["items"]
                shown = state.get("admin_shown", False)
                if items and htmx and "hx-redirect" not in headers and not 300 <= message["status"] < 400:
                    headers.append("HX-Trigger", json.dumps({"nest:toast": {"items": items}}, ensure_ascii=True))
                elif items:
                    before = [] if shown else incoming["items"]
                    packed = self._pack({**out, "items": (before + items)[-5:]})
                    headers.append("set-cookie", self._cookie(packed, MAX_AGE, root))
                elif shown and had:  # read by this page: gone
                    headers.append("set-cookie", self._cookie("", 0, root))
            await send(message)

        await self.app(scope, receive, send_with_notices)


def context(request: Request) -> dict[str, Any]:
    """For the frame's templates: ``admin_said()``, what waits to be said here (once), and
    ``admin_kept``, what was typed in the form that was refused."""
    state = request.scope.setdefault("state", {})
    said = state.get("admin_said") or _clean({})

    def admin_said() -> list[dict[str, str]]:
        if not state.get("in_admin"):
            return []
        state["admin_shown"] = True
        mine: list[dict[str, str]] = []
        if request.app.state.nest.plan.unit("notifications") is None:  # said while making this very page
            mine = _clean({"items": state.get("toasts_out")})["items"]
            state["toasts_out"] = []
        return (said["items"] + mine)[:5]

    return {"admin_said": admin_said, "admin_kept": said["values"], "admin_kept_action": said["action"], "admin_kept_lost": said["lost"]}
