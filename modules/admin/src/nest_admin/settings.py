"""The panel's settings page: every module's settings, changed on the running application.

Each module declares its settings in its manifest (typed, with a label and a
description); this page shows the ones marked editable, a section per module, and
saves them in the application's settings store (its workspace), where they win over
the manifest's values. A value the environment sets is shown and cannot be changed
here; a secret is set here (kept encrypted), never shown again: left empty it stays. A module may judge its values before they are saved
(``host.check_settings``). Administrators reach every section; a module may let another
role change its own (admin: settings_role:, a game's masters its rules), as long as that role
also holds the permission ``panel.settings`` (it does, unless the application or the matrix says
otherwise). Each value changed is in the audit log first, a secret's without its value.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from nest_auth import (
    AccountError,
    CurrentUser,
    act,
    asks_why,
    not_theirs,
    require_role,
    require_user,
    why,
)

from nest import render, toast, translator
from nest.manifest import SettingSpec
from nest.modules import reload_app
from nest.settings import SettingsError, _coerce

router = APIRouter()
admin_only = require_role("admin")


PERMISSION = "panel.settings"
THEMES = "themes"  # the tab that holds every theme's settings, a tab each under it


def settings_roles(nest: Any) -> dict[str, str]:
    """Who may change each module's settings besides administrators (its manifest's admin:
    settings_role:, a game's masters its rules), by module; a page in the panel or not."""
    out = {}
    for u in nest.plan.units:
        role = ((u.entry.manifest.raw or {}).get("admin") or {}).get("settings_role")
        if role:
            out[u.name] = str(role)
    return out


def lets(user: Any, role: str | None) -> bool:
    """Whether ``user`` may change the settings of a module that lets ``role`` (none: nobody but
    the administrators), holding the right to change settings at all."""
    return user.has("admin") or (bool(role) and user.has(role) and user.can(PERMISSION))


def may_change(request: Request, user: Any, owner: str) -> bool:
    """An administrator may change every module's settings; another, those of the modules
    that let its role (admin: settings_role:)."""
    return lets(user, settings_roles(request.app.state.nest).get(owner))


def _same(spec: SettingSpec, typed: Any, now: Any, key: str) -> bool:
    """Whether what the form sent is the value there is: compared as the setting's own type, a text
    as its field shows it (one line, trimmed), and nothing typed or ticked where nothing is set."""
    value = _coerce(spec, typed, key)
    if now is None:
        return value == "" or value is False
    return value == ("".join(now.splitlines()).strip() if isinstance(now, str) else now)


def _sections(request: Request, user: Any = None) -> list[dict[str, Any]]:
    """Every package's settings, a section each: the modules' in the plan's order, then the
    installed themes' (``theme``: True), the one in use and those it is built on first."""
    nest = request.app.state.nest
    themes = getattr(nest, "installed_themes", {})
    chain = [t.name for t in nest.plan.themes]
    titles = {u.name: (u.entry.manifest.module.title or u.name) for u in nest.plan.units}
    titles.update(themes)
    order = [u.name for u in nest.plan.units if u.name not in themes]
    order += chain + sorted(n for n in themes if n not in chain)
    sections: dict[str, dict[str, Any]] = {}
    menu = {m: title for title, modules in getattr(nest, "admin_menu", []) for m in modules}
    raw_groups = {u.name: str(((u.entry.manifest.raw or {}).get("admin") or {}).get("group") or "") for u in nest.plan.units}
    for key, owner, name, spec in nest.settings.specs():
        if not spec.editable or owner not in titles:
            continue
        if user is not None and not may_change(request, user, owner):
            continue
        source = nest.settings.source(key)
        section = sections.setdefault(
            owner,
            {
                "owner": owner,
                "title": titles[owner],
                "items": [],
                "theme": owner in themes,
                "in_use": owner in chain,
                "group": menu.get(owner) or raw_groups.get(owner) or "",
            },
        )
        section["items"].append(
            {
                "key": key,
                "name": name,
                "spec": spec,
                "value": None if spec.secret else nest.settings.get(key),
                "source": source,
                "locked": source == "environment",
                "is_set": bool(nest.settings.get(key)) if spec.secret else None,
            }
        )
    for s in sections.values():  # a module's settings by their group (in the order each first comes), as declared within it
        first: dict[Any, int] = {}
        for n, it in enumerate(s["items"]):
            first.setdefault(it["spec"].group, n)
        s["items"].sort(key=lambda it: first[it["spec"].group])
    return sorted(sections.values(), key=lambda s: order.index(s["owner"]))


@router.get("/settings")
def settings_home(request: Request, user: CurrentUser = Depends(require_user)):
    """The first section's tab (of those this user may change)."""
    sections = _sections(request, user)
    if not user.has("admin") and not sections:
        raise not_theirs(request)
    nest = request.app.state.nest
    if not sections:
        return render(request, "admin/settings.html", **_tabs(sections, None), errors={})
    first = next((s for s in sections if not s["theme"]), sections[0])
    return RedirectResponse(f"{nest.admin_root}/settings/{first['owner']}", status_code=303)


GROUP_TABS_FROM = 12  # a module with more settings than this, in groups: a tab for each group


def _tabs(sections: list[dict[str, Any]], current: dict[str, Any] | None, group: str = "") -> dict[str, Any]:
    """The tabs: a module's section each, and one for the themes, whose own tabs are under
    it when it is open (the theme in use first); a long module's own groups a row of tabs under
    it, the one chosen shown (``group``; none: the first)."""
    groups: list[str] = []
    shown = current
    if current is not None:
        names = list(dict.fromkeys((i["spec"].group or "") for i in current["items"]))
        if len(current["items"]) > GROUP_TABS_FROM and len(names) > 1:
            groups = names
            group = group if group in names else names[0]
            shown = current | {"items": [i for i in current["items"] if (i["spec"].group or "") == group]}
    modules = [s for s in sections if not s["theme"]]
    # many modules, in the panel's groups: a row of the groups, the chosen group's modules under it
    kinds = list(dict.fromkeys(s["group"] for s in modules))
    kind = (current or {}).get("group", kinds[0] if kinds else "") if current is None or not current.get("theme") else ""
    if len(modules) > GROUP_TABS_FROM and len(kinds) > 1 and not (current or {}).get("theme"):
        firsts = {k: next(s["owner"] for s in modules if s["group"] == k) for k in kinds}
        modules = [s for s in modules if s["group"] == kind]
    else:
        kinds, firsts = [], {}
    return {
        "sections": modules,
        "themes": [s for s in sections if s["theme"]],
        "current": shown,
        "groups": groups,
        "group": group if groups else "",
        "kinds": kinds,
        "kind": kind,
        "firsts": firsts,
    }


@router.get("/settings/themes")
def settings_themes(request: Request, user: CurrentUser = Depends(admin_only)):
    """The themes' tab: the theme in use's settings (or the first theme's that has any)."""
    themes = [s for s in _sections(request) if s["theme"]]
    if not themes:
        raise HTTPException(404)
    return RedirectResponse(
        f"{request.app.state.nest.admin_root}/settings/{themes[0]['owner']}", status_code=303
    )


@router.get("/settings/{owner}")
def settings_page(request: Request, owner: str, group: str = "", user: CurrentUser = Depends(require_user)):
    """One module's (or theme's) settings, the others (those this user may change) a tab
    away; a long module's, one group at a time."""
    if not may_change(request, user, owner):
        raise not_theirs(request)
    sections = _sections(request, user)
    current = next((s for s in sections if s["owner"] == owner), None)
    if current is None:
        raise HTTPException(404)
    return render(request, "admin/settings.html", **_tabs(sections, current, group), errors={})


@router.post("/settings/{owner}")
async def save_settings(request: Request, owner: str, user: CurrentUser = Depends(require_user)):
    nest = request.app.state.nest
    t = translator(request)
    if not may_change(request, user, owner):
        raise not_theirs(request)
    section = next((s for s in _sections(request, user) if s["owner"] == owner), None)
    if section is None:
        raise HTTPException(404)
    form = await request.form()
    wanted: dict[str, Any] = {}
    reset: list[str] = []
    shown = {k for k in str(form.get("shown") or "").split(",") if k}  # a group's tab: only its settings
    group = str(form.get("group") or "")
    for item in section["items"]:
        if item["locked"] or (shown and item["key"] not in shown):
            continue
        key, spec = item["key"], item["spec"]
        if form.get(f"reset:{key}"):
            if nest.settings.source(key) == "store":
                reset.append(key)
            continue
        if spec.type == "bool":
            wanted[key] = bool(form.get(key))
        elif spec.secret:  # never shown: left empty keeps it, typed replaces it
            typed = str(form.get(key, "")).strip()
            if typed:
                wanted[key] = typed
        else:
            typed = str(form.get(key, "")).strip()
            if not typed and spec.type in ("int", "float"):  # a number left empty: back to its default
                if nest.settings.source(key) == "store":  # (none: the module's own rule)
                    reset.append(key)
                continue
            wanted[key] = typed
    problems: list[str] = []
    if asks_why(nest) or str(form.get("why") or "").strip():  # said here: a secret typed goes on no other page
        try:
            why(form.get("why"))
        except AccountError as e:
            problems.append(t(e.message, **e.params))
    check = nest.settings_checks.get(owner)
    if check is not None:
        values = {i["name"]: i["value"] for i in section["items"]}
        values.update({k.split(".", 1)[1]: v for k, v in wanted.items()})
        for k in reset:
            values[k.split(".", 1)[1]] = None  # back to its default; the module knows it
        for p in check(values) or []:  # a message, or (message, params), in English
            message, params = (p, {}) if isinstance(p, str) else p
            problems.append(t(message, **params))
    changed: list[str] = []
    specs = {i["key"]: i["spec"] for i in section["items"]}

    def change(key: str, after: Any, do: Any) -> None:
        """One value changed, in the audit log before it is: from what to what; a secret's, only that it
        changed. ``after`` None: back to its default, known once it is."""
        before = nest.settings.get(key)
        if specs[key].secret:
            before, after = "", "changed"
        with act(request, user, PERMISSION, f"setting:{key}", level="danger", before=before, after=after) as a:
            try:
                do()
            except SettingsError as e:
                a.refused("" if specs[key].secret else e)
                raise
            changed.append(key)
            if after is None:
                a.done(nest.settings.get(key))

    if not problems:
        try:
            # only what the form changes: a value written stays, whatever its default becomes later
            wanted = {k: v for k, v in wanted.items() if not _same(specs[k], v, nest.settings.get(k), k)}
            for key in reset:
                change(key, None, lambda key=key: nest.settings.reset(key))
            for key, value in wanted.items():
                change(key, _coerce(specs[key], value, key), lambda key=key, value=value: nest.settings.set(key, value))
        except SettingsError as e:
            problems = [str(e)]
    if problems:
        sections = _sections(request, user)
        return render(
            request,
            "admin/settings.html",
            **_tabs(sections, next(s for s in sections if s["owner"] == owner), group),
            errors={owner: problems},
            status_code=400,
        )
    toast(request, t("Settings saved: {section}.", section=t(section["title"])))
    if any(specs[k].restart for k in changed):  # its routes depend on it
        if reload_app(nest):
            toast(request, t("The site is reloading to apply it."))
        else:
            toast(request, t("It applies when the site is restarted."), "warning")
    from urllib.parse import quote  # noqa: PLC0415

    back = f"?group={quote(group)}" if group else ""
    return RedirectResponse(f"{nest.admin_root}/settings/{owner}{back}", status_code=303)
