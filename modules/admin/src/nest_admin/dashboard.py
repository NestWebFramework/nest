"""The admin panel's home: a dashboard. Each module may give it a panel (it answers
``admin.dashboard`` with the request): what is worth seeing at a glance, as

    {"title": "...", "role": "editor", "order": 10,
     "facts": [{"label": "...", "value": 12, "href": "...", "note": "..."}],
     "head": ["...", ...], "rows": [{"cells": [...], "href": "..."}],
     "links": [{"label": "...", "href": "..."}], "empty": "...", "wide": False, "first": False}

(every key but the title may be left out; a list of such panels is taken too). Small panels
stand three to a row; a ``wide`` one (a table) takes the whole width, after them; one that is
``first`` (what is wrong now) stands before all, whatever its width. A panel is
shown to whoever has its role (an administrator sees every panel). The application's own
panel (its version, Nest's, its modules, its data) is the administrators'.
"""

from __future__ import annotations

import platform
import time
from pathlib import Path
from typing import Any

from fastapi import Request

from nest_admin.times import lasted

STARTED = time.time()


def panels(request: Request, user: Any) -> list[dict[str, Any]]:
    """The panels this user sees, in their order."""
    nest = request.app.state.nest
    found: list[dict[str, Any]] = []
    for answer in nest.gather("admin.dashboard", request):
        for p in answer if isinstance(answer, list) else [answer]:
            if isinstance(p, dict) and p.get("title"):
                role, permission = p.get("role"), p.get("permission")
                if permission:  # a permission's holders (anywhere: a world's or a game's too)
                    held = getattr(user, "can_anywhere", None) or getattr(user, "can", None)
                    if held is not None and held(permission):
                        found.append(p)
                elif not role or user.has("admin") or user.has(role):
                    found.append(p)
    if user.has("admin"):
        found.append(application(request))
    return sorted(
        found, key=lambda p: (not p.get("first"), bool(p.get("wide")), int(p.get("order", 50)), str(p["title"]))
    )


def _size(path: Path) -> int:
    total = 0
    for f in path.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            continue
    return total


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def application(request: Request) -> dict[str, Any]:
    """The application itself: its version and Nest's, its modules, its data, how long up."""
    from importlib import metadata  # noqa: PLC0415

    from nest.i18n import translator  # noqa: PLC0415

    _ = translator(request).scoped("admin")[0]
    nest = request.app.state.nest
    app_manifest = nest.manifest.module
    try:
        nest_version = metadata.version("nest-core")
    except metadata.PackageNotFoundError:
        nest_version = "?"
    data = Path(nest.workspace) / "data"
    return {
        "title": _("This application"),
        "order": 90,
        "facts": [
            {"label": app_manifest.title or app_manifest.name, "value": app_manifest.version},
            {"label": "Nest", "value": nest_version},
            {"label": _("Modules"), "value": len(nest.plan.units), "href": f"{nest.admin_root}/modules"},
            {"label": _("Its data"), "value": _human(_size(data)) if data.exists() else "—"},
            {"label": _("Up for"), "value": lasted(request, time.time() - STARTED)},
        ],
        "note": f"Python {platform.python_version()}",
    }
