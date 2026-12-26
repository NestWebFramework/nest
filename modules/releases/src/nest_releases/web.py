"""The feed, the pictures, a small page of the releases, and the admin panel's page."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from nest_auth import CurrentUser, act, require_role

from nest import admin_url, render
from nest.host import module_state
from nest_releases.own import KINDS
from nest_releases.reader import KEPT
from nest_releases.view import PICTURES

PER_PAGE = 20
YEAR = "public, max-age=31536000, immutable"
feed, pictures, router, admin = APIRouter(), APIRouter(), APIRouter(), APIRouter()
administrator = require_role("admin")


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "releases")


@feed.api_route("/releases.json", methods=["GET", "HEAD"], include_in_schema=False)
def releases_json(request: Request) -> Response:
    state = _state(request)
    if not state["news"].ready():  # not the whole yet: who follows keeps what it has
        return Response(status_code=503, headers={"Retry-After": "60", "Cache-Control": "no-store"})
    body, etag = state["news"].feed(state["address"] or str(request.base_url).rstrip("/"))
    headers = {"ETag": etag, "Cache-Control": "public, max-age=300"}
    asked = {e.strip().removeprefix("W/") for e in request.headers.get("if-none-match", "").split(",")}
    if etag in asked or "*" in asked:
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@pictures.api_route(PICTURES + "{name:path}", methods=["GET", "HEAD"], include_in_schema=False)
def picture(request: Request, name: str) -> Response:
    """One of this site's own pictures (those its file names, and no other), or a copy of a source's."""
    state = _state(request)
    if name.startswith("own/"):
        path, kind = state["news"].own.read().files.get(name, (None, ""))
        kept = YEAR if "v" in request.query_params else "public, max-age=3600"
    else:
        path = state["news"].reader.pictures / name if KEPT.fullmatch(name) else None
        kind, kept = KINDS["." + name.rpartition(".")[2]] if path else "", YEAR
    if path is None or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type=kind, headers={"Cache-Control": kept, "X-Content-Type-Options": "nosniff"})


@router.get("/")
def index(request: Request, name: str = "", page: int = 1) -> Response:
    of = _state(request)["of"](request)
    names = of.names()
    if name and name not in names:
        raise HTTPException(404)
    page = max(1, min(page, 10_000))
    shown, total = of.some((page - 1) * PER_PAGE, PER_PAGE, name)
    if page > 1 and not shown:
        raise HTTPException(404)
    return render(request, "releases/index.html", shown=shown, names=names, name=name, page=page,
                  more=page * PER_PAGE < total, base=_state(request)["base"])


def _when(at: float) -> datetime | None:
    return datetime.fromtimestamp(at, UTC) if at else None


@admin.get("/")
def panel(request: Request, user: CurrentUser = Depends(administrator)) -> Response:
    state = _state(request)
    news = state["news"]
    rows = []
    for source in news.listed():
        held = news.reader.held(source)
        rows.append({"source": source, "held": held, "name": source.name or held.name, "missing": held.missing(),
                     "well": _when(held.well), "tried": _when(held.tried)})
    own = news.own.read()
    return render(request, "releases/admin.html", rows=rows, own=own, file=news.own.path.name, wrong=state["wrong"](),
                  asked=news.reader.asked(), feed=state["feed"], every=state["every"], base=admin_url(request, "releases"))


@admin.post("/read")
def read_now(request: Request, user: CurrentUser = Depends(administrator)) -> Response:
    """Asked of the worker that reads, which hears it in a moment: two never read at once."""
    with act(request, user, "releases.read", ask_why=False):
        _state(request)["news"].reader.ask()
    return RedirectResponse(admin_url(request, "releases") + "/", status_code=303)
