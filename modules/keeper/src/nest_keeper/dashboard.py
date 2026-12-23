"""The keeper's dashboard: the deployed sites it watches through their agents.

/                       every site: up or down and since when, uptime over 24 hours
                        and 7 days, answer time, versions, pending migrations, last
                        backup (kept current by itself)
/sites/new              watch a site: its address, its agent's, the agent's token
/sites/{id}             one site: its status, last checks, recent events, `nest check`,
                        the actions its agent allows (the control token) and who ran which
/sites/{id}/edit        change it, pause it, give a new token; or stop watching it
/sites/{id}/fetch       copy its backups to the keeper now (backup_dir)
/sites/{id}/server/...  its server, through that server's host helper: restart, back up,
                        upgrade, roll back; restore an archive (the server's, or the keeper's
                        copy, which the helper downloads through a one-time link)
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from nest_admin.times import moment
from nest_auth import CurrentUser, require
from nest_db import Database

from nest import admin_url, bound, render
from nest.host import module_state
from nest_keeper import admin, copies, host, quick, sites, words
from nest_keeper.groups import tree as groups_tree
from nest_keeper.pages import done, failed, form_of, sure, text_of, wrong


def _seal(request: Request) -> str:
    return module_state(request, "keeper")["seal"]


def _base(request: Request) -> str:
    return admin_url(request, "keeper")


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "keeper")


def _copies(request: Request, site: sites.Site) -> dict[str, Any]:
    """The keeper's copies of the site's backups, and whether it keeps any."""
    base = _state(request).get("copies")
    return {
        "on": base is not None and site.kind == "agent",
        "kept": copies.local(base, site.backup_folder),
        "running": copies.running(site.id),
    }


def _server_id(raw: str) -> int | None:
    raw = raw.strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise sites.SiteError("no such server") from None


@admin.get("/")
def dashboard(
    request: Request, user: CurrentUser = Depends(require("servers.view")), db: Database = bound(Database)
):
    from nest_keeper import groups  # noqa: PLC0415

    found = sites.listing(db, _seal(request), recent=40)
    counts = {
        k: sum(1 for s in found if s.state == k)
        for k in ("up", "warn", "down", "asleep", "unknown", "paused")
    }
    q = " ".join(request.query_params.get("q", "").lower().split())[:80]
    only = request.query_params.get("problems") == "1"
    shown = [
        s for s in found
        if (not q or q in s.name.lower() or q in s.url.lower() or q in (s.host_site or "").lower())
        and (not only or s.state in ("down", "warn", "unknown") or s.problem)
    ]
    found_groups = groups.tree(db)
    return render(
        request,
        "keeper/sites.html",
        fragment="sites",
        sites=found,
        shown=shown,
        sections=groups.sections(found_groups, shown),
        troubled=[s for s in found if s.state in ("down", "warn")],
        grouped=bool(found_groups),
        q=q,
        only=only,
        counts=counts,
        base=_base(request),
    )


def _form(
    request: Request,
    *,
    site: Any = None,
    error: str | None = None,
    values: Any = None,
    status_code: int = 200,
):
    db = request.app.state.nest.bindings.get("nest.db")
    return render(
        request,
        "keeper/site_form.html",
        status_code=status_code,
        site=site,
        error=error,
        values=values or {},
        servers=host.servers(db, _seal(request)),
        groups=groups_tree(db),
        base=_base(request),
    )


@admin.get("/sites/new")
def site_new(request: Request, user: CurrentUser = Depends(require("servers.view"))):
    return _form(request)


@admin.post("/sites/new")
def site_create(
    request: Request,
    name: str = Form(""),
    url: str = Form(""),
    agent: str = Form(""),
    token: str = Form(""),
    host_site: str = Form(""),
    kind: str = Form("agent"),
    server_id: str = Form(""),
    group_id: str = Form(""),
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    seal = _seal(request)
    try:
        site_id = sites.add(
            db,
            seal,
            name=name,
            url=url,
            agent=agent,
            token=token,
            host_site=host_site,
            kind=kind,
            server_id=_server_id(server_id),
            group_id=group_id.strip() or None,
        )
    except sites.SiteError as e:
        # never the token, back in a page
        values = {
            "name": name,
            "url": url,
            "agent": agent,
            "host_site": host_site,
            "kind": kind,
            "server_id": server_id,
            "group_id": group_id,
        }
        return _form(request, error=words.told(request, e), values=values, status_code=400)
    quick.one(("check", site_id), lambda: sites.check(db, seal, site_id))  # its first check, at once
    return done(request, f"/sites/{site_id}", text_of(request)("{name} is watched now.", name=name.strip()))


def _site_or_404(db: Database, seal: str, site_id: int) -> sites.Site:
    found = sites.one(db, seal, site_id)
    if found is None:
        raise HTTPException(404)
    return found


@admin.get("/sites/{site_id:int}")
def site_detail(
    request: Request,
    site_id: int,
    user: CurrentUser = Depends(require("servers.view")),
    db: Database = bound(Database),
):
    seal = _seal(request)
    site = _site_or_404(db, seal, site_id)
    events, offered = [], {}
    problems: list[str] = []
    asks: dict[str, Any] = {}
    fragment = request.headers.get("HX-Request") == "true"  # its last checks alone, kept current: nothing is asked
    if site.enabled and site.kind == "agent" and not fragment:
        _s, token = sites.token_of(db, seal, site_id)
        if token:
            for what in ("events", "actions"):
                asks[what] = ((what, site_id, site.agent), lambda what=what: sites.call(site.agent, token, what))
    h = None if fragment or not site.host_site else _helper(request, db, site)
    if h is not None:
        asks["state"] = (("state", h.url, site.host_site), lambda: host.state(h, site.host_site))
    got = quick.ask(asks)  # side by side, a moment for all
    said = {k: g.value for k, g in got.items() if g.value is not None}
    if (e := said.get("events")) is not None:
        if e.code == 200 and isinstance(e.data, dict):
            events = list(reversed(e.data.get("events") or []))[:50]
        elif e.problem:
            problems.append(e.problem)
    if (a := said.get("actions")) is not None and a.code == 200 and isinstance(a.data, dict):
        offered = a.data
    return render(
        request,
        "keeper/site.html",
        fragment="live",
        site=site,
        events=events,
        offered=offered,
        problems=problems,
        server=None if fragment else _server(request, db, site, got.get("state")),
        late=any(g.late for g in got.values()),
        copies=_copies(request, site),
        log=sites.actions_log(db, site_id),
        result=None,
        findings=None,
        base=_base(request),
    )


@admin.post("/sites/{site_id:int}/check")
def site_check(
    request: Request,
    site_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    seal = _seal(request)
    _site_or_404(db, seal, site_id)
    _ = text_of(request)
    late = quick.one(("check", site_id), lambda: sites.check(db, seal, site_id)).late  # its answer is kept when it comes
    return done(request, f"/sites/{site_id}", _("It has not answered in a moment: its page says when it does.") if late else _("Checked."),
                "info" if late else "success")


@admin.get("/sites/{site_id:int}/findings")
def site_findings(
    request: Request,
    site_id: int,
    user: CurrentUser = Depends(require("servers.view")),
    db: Database = bound(Database),
):
    """What production needs, as the site sees it (its agent runs `nest check`)."""
    seal = _seal(request)
    site, token = sites.token_of(db, seal, site_id)
    if token is None:
        raise wrong(request, "no readable token for this site", 409)
    got = quick.one(("findings", site_id, site.agent), lambda: sites.call(site.agent, token, "check"))
    answer = got.value or sites.Answer(False, problem="it has not answered in time")
    findings = (
        answer.data
        if answer.code == 200 and isinstance(answer.data, dict)
        else {"error": answer.problem}
    )
    return render(
        request, "keeper/site_findings.html", site=site, findings=findings, base=_base(request)
    )


@admin.post("/sites/{site_id:int}/actions/{action}")
def site_action(
    request: Request,
    site_id: int,
    action: str,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    seal = _seal(request)
    site = _site_or_404(db, seal, site_id)
    who = user.email or f"user #{user.id}"
    answer = sites.run_action(db, seal, site.id, action, who)
    data = answer.data if isinstance(answer.data, dict) else {}
    result = {
        "action": action,
        "ok": answer.code == 200,
        "text": data.get("result") if answer.code == 200 else (data.get("error") or answer.problem),
        "seconds": data.get("seconds"),
    }
    return render(
        request,
        "keeper/site.html",
        status_code=200 if result["ok"] else 502,
        site=site,
        events=[],
        offered={},
        problems=[],
        server=None,
        late=False,
        copies=_copies(request, site),
        log=sites.actions_log(db, site_id),
        result=result,
        findings=None,
        base=_base(request),
    )


@admin.get("/sites/{site_id:int}/edit")
def site_edit_form(
    request: Request,
    site_id: int,
    user: CurrentUser = Depends(require("servers.view")),
    db: Database = bound(Database),
):
    site = _site_or_404(db, _seal(request), site_id)
    return _form(
        request,
        site=site,
        values={
            "name": site.name,
            "url": site.url,
            "agent": site.agent,
            "host_site": site.host_site,
            "server_id": "" if site.server_id is None else str(site.server_id),
            "group_id": "" if site.group_id is None else str(site.group_id),
            "upgrades": site.upgrades,
            "copy_backups": site.copy_backups,
            "copies_keep": site.copies_keep,
        },
    )


@admin.post("/sites/{site_id:int}/edit")
def site_edit(
    request: Request,
    site_id: int,
    name: str = Form(""),
    url: str = Form(""),
    agent: str = Form(""),
    token: str = Form(""),
    enabled: bool = Form(False),
    host_site: str = Form(""),
    server_id: str = Form(""),
    group_id: str = Form(""),
    upgrades: str = Form("hand"),
    copy_backups: bool = Form(False),
    copies_keep: str = Form("0"),
    copies_form: str = Form(""),  # the form showed them (an older form, or a script's post: left as they are)
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    seal = _seal(request)
    site = _site_or_404(db, seal, site_id)
    try:
        keep_n = max(0, min(365, int(copies_keep.strip() or 0)))
    except ValueError:
        keep_n = 0
    try:
        sites.edit(
            db,
            seal,
            site_id,
            name=name,
            url=url,
            agent=agent,
            token=token,
            enabled=enabled,
            host_site=host_site,
            server_id=_server_id(server_id),
            group_id=group_id.strip() or None,
            upgrades=upgrades,
            copy_backups=copy_backups if copies_form else ...,
            copies_keep=keep_n if copies_form else ...,
        )
    except sites.SiteError as e:
        values = {
            "name": name,
            "url": url,
            "agent": agent,
            "host_site": host_site,
            "server_id": server_id,
            "group_id": group_id,
            "upgrades": upgrades,
        }
        return _form(request, site=site, error=words.told(request, e), values=values, status_code=400)
    return done(request, f"/sites/{site_id}", text_of(request)("Saved."))


@admin.post("/sites/{site_id:int}/delete")
def site_delete(
    request: Request,
    site_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
    form: Any = Depends(form_of),
):
    site = _site_or_404(db, _seal(request), site_id)
    _ = text_of(request)
    asked = sure(request, form, title=_("Stop watching {name}?", name=site.name), button=_("Stop watching") + f" {site.name}",
                 facts=[_("Its checks and its actions' log go with it. The site itself is not touched.")], back=f"/sites/{site_id}/edit")
    if asked is not None:
        return asked
    sites.remove(db, site_id)
    return done(request, "/", _("{name} is not watched any more.", name=site.name))


# --- the server, through the host helper (nest-host) -------------------------------------


def _helper(request: Request, db: Database, site: sites.Site) -> host.Helper | None:
    return host.helper_for(db, _seal(request), _state(request)["settings"], site)


def _server(request: Request, db: Database, site: sites.Site, got: quick.Got | None) -> dict[str, Any] | None:
    """The site's container as its host helper sees it (None: no helper, or no name); ``got``: what it said."""
    if not site.host_site:
        return None
    h = _helper(request, db, site)
    if h is None and site.server_id is not None:  # its server is kept, its token unreadable
        found = host.server(db, _seal(request), site.server_id)
        return {
            "configured": True,
            "state": None,
            "problem": "",
            "token_lost": found,
        }
    if h is None:
        return {"configured": False, "state": None, "problem": ""}
    answer = got.value if got is not None and got.value is not None else sites.Answer(False, problem="it has not answered in time")
    ok = answer.code == 200 and isinstance(answer.data, dict)
    return {
        "configured": True,
        "state": answer.data if ok else None,
        "problem": "" if ok else answer.problem,
        "actions": host.ACTIONS,
        "said": host.SAID,
        "server": h.name,
    }


def _server_site(request: Request, db: Database, site_id: int) -> tuple[sites.Site, host.Helper]:
    site = _site_or_404(db, _seal(request), site_id)
    h = _helper(request, db, site)
    if h is None or not site.host_site:
        raise wrong(request, "no host helper for this site (its server, its name there)", 409)
    return site, h


# (before /server/{action}, which would take /server/restore)
@admin.get("/sites/{site_id:int}/server/restore")
def server_restore_form(
    request: Request,
    site_id: int,
    user: CurrentUser = Depends(require("servers.view")),
    db: Database = bound(Database),
):
    site, h = _server_site(request, db, site_id)
    return _restore_page(request, site, h)


def _restore_page(
    request: Request, site: sites.Site, h: host.Helper, *, error: str = "", chosen: str = "", status_code: int = 200
):
    state, listed = _state_and_backups(h, site)
    allow = (state.data or {}).get("allow", []) if isinstance(state.data, dict) else []
    on_server = (
        listed.data.get("backups", [])
        if listed.code == 200 and isinstance(listed.data, dict)
        else []
    )
    return render(
        request,
        "keeper/server_restore.html",
        status_code=status_code,
        site=site,
        allowed=host.RESTORE in allow,
        problem=words.told(request, state.problem or ("" if listed.code == 200 else listed.problem)),
        on_server=on_server,
        at_keeper=_copies(request, site)["kept"],
        error=words.told(request, error),
        chosen=chosen,
        base=_base(request),
    )


@admin.post("/sites/{site_id:int}/server/restore")
def server_restore(
    request: Request,
    site_id: int,
    source: str = Form(""),
    confirm: str = Form(""),
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    """Put an archive back on the site: one on its server, or the keeper's copy (the helper
    downloads it through a one-time link and checks its SHA-256 first). The helper backs the
    site up before replacing anything."""
    site, h = _server_site(request, db, site_id)
    where, _, name = source.partition(":")
    if confirm.strip() != site.host_site:
        return _restore_page(
            request, site, h, error="type the site's name on the server to confirm", chosen=source, status_code=400
        )
    if not copies.ARCHIVE.match(name) or where not in ("server", "keeper"):
        return _restore_page(request, site, h, error="choose an archive", status_code=400)
    body = {"archive": name}
    if where == "keeper":
        base = _state(request).get("copies")
        found = copies.find(base, site.backup_folder, name)
        if base is None or found is None:
            return _restore_page(
                request, site, h, error="the keeper has no such copy", status_code=400
            )
        path = copies.path_of(base, site.backup_folder, name)
        digest = found.sha256 or copies.sha256_of(path)
        body.update(ticket=copies.ticket(path, digest), sha256=digest)
    who = user.email or f"user #{user.id}"
    asleep = host.awake(db, _seal(request), site.server_id, who)
    if asleep:
        return _restore_page(request, site, h, error=asleep, status_code=502)
    answer = host.restore(h, site.host_site, who, body)
    data = answer.data if isinstance(answer.data, dict) else {}
    started = answer.code == 202 and data.get("id")
    note = f"{where}:{name}, " + (
        f"job {data['id']}" if started else (data.get("error") or answer.problem)
    )
    sites.note_action(db, site.id, "server.restore", who, bool(started), note)
    if started:
        return RedirectResponse(
            f"{_base(request)}/sites/{site_id}/server/jobs/{data['id']}", status_code=303
        )
    return _restore_page(
        request,
        site,
        h,
        error=data.get("error") or answer.problem or "not started",
        status_code=502,
    )


@admin.post("/sites/{site_id:int}/server/{action}")
def server_action(
    request: Request,
    site_id: int,
    action: str,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
    form: Any = Depends(form_of),
):
    """Ask the host helper to restart (back up, upgrade, roll back...) the site's container."""
    if action not in host.ACTIONS:
        raise HTTPException(404)
    site, h = _server_site(request, db, site_id)
    asked = _sure_of(request, form, site, action)
    if asked is not None:
        return asked
    who = user.email or f"user #{user.id}"
    asleep = host.awake(db, _seal(request), site.server_id, who)
    if asleep:  # a server that sleeps is woken first; this one did not come
        sites.note_action(db, site.id, f"server.{action}", who, False, asleep)
        return failed(request, f"/sites/{site_id}", asleep)
    answer = host.start(h, site.host_site, action, who)
    data = answer.data if isinstance(answer.data, dict) else {}
    started = answer.code == 202 and data.get("id")
    note = f"job {data['id']}" if started else (data.get("error") or answer.problem)
    sites.note_action(db, site.id, f"server.{action}", who, bool(started), note)
    if started:
        return RedirectResponse(
            f"{_base(request)}/sites/{site_id}/server/jobs/{data['id']}", status_code=303
        )
    if answer.code == 409 and data.get("job"):  # one is running: show it
        return RedirectResponse(
            f"{_base(request)}/sites/{site_id}/server/jobs/{data['job']}", status_code=303
        )
    return failed(request, f"/sites/{site_id}", note or "the host helper did not start it")


RISKS = {  # asked before they are done; the facts are the page's own
    "restart": ("Restart {name}?", "It does not answer for a few seconds."),
    "upgrade": ("Upgrade {name}?", "Pull the sources, build, back up, restart; if it is not healthy, roll back by itself."),
    "rollback": ("Roll {name} back?", "The image before, and the data as they were before the last upgrade."),
    "stop": ("Stop {name}?", "The site stops answering until it is started again."),
}


def _sure_of(request: Request, form: Any, site: sites.Site, action: str) -> Any:
    if action not in RISKS:
        return None
    _ = text_of(request)
    title, fact = RISKS[action]
    return sure(request, form, title=_(title, name=site.name), facts=[_(fact)], button=_(host.ACTIONS[action]) + f" {site.name}",
                back=f"/sites/{site.id}")


def _took(job: dict[str, Any] | None) -> int | None:
    """How long a job has run, in seconds."""
    began = moment((job or {}).get("started_at"))
    if began is None:
        return None
    return max(0, int(((moment(job.get("finished_at")) or datetime.now(UTC)) - began).total_seconds()))


@admin.get("/sites/{site_id:int}/server/jobs/{job_id}")
def server_job(
    request: Request,
    site_id: int,
    job_id: str,
    user: CurrentUser = Depends(require("servers.view")),
    db: Database = bound(Database),
):
    site, h = _server_site(request, db, site_id)
    got = quick.one(("job", h.url, job_id), lambda: host.job(h, job_id))
    answer = got.value or sites.Answer(False, problem="it has not answered in time")
    found = answer.data if answer.code == 200 and isinstance(answer.data, dict) else None
    if found is not None and found.get("site") != site.host_site:
        raise HTTPException(404)
    return render(
        request,
        "keeper/server_job.html",
        fragment="job",
        site=site,
        job=found,
        job_id=job_id,
        late=got.late,
        took=_took(found),
        server_actions=host.SAID,
        problem=words.told(request, "it has not answered in time" if got.late else "" if found else answer.problem),
        base=_base(request),
    )


@admin.get("/sites/{site_id:int}/server/logs")
def server_logs(
    request: Request,
    site_id: int,
    lines: int = 200,
    user: CurrentUser = Depends(require("servers.view")),
    db: Database = bound(Database),
):
    site, h = _server_site(request, db, site_id)
    got = quick.one(("logs", h.url, site.host_site, lines), lambda: host.logs(h, site.host_site, max(20, min(1000, lines))))
    answer = got.value if got.value is not None and not got.late else sites.Answer(False, problem="it has not answered in time")
    data = answer.data if isinstance(answer.data, dict) else {}
    return render(
        request,
        "keeper/server_logs.html",
        site=site,
        text=data.get("lines") or "",
        problem="" if answer.code == 200 else words.told(request, answer.problem),
        lines=lines,
        base=_base(request),
    )


# --- its backups, copied to the keeper, and put back ------------------------------------------


@admin.get("/sites/{site_id:int}/backups")
def site_backups(
    request: Request,
    site_id: int,
    user: CurrentUser = Depends(require("servers.view")),
    db: Database = bound(Database),
):
    """Its backups: the archives on its server (through its helper) and the keeper's copies, each one
    deletable (never the server's newest)."""
    return _backups_page(request, db, site_id)


def _state_and_backups(h: host.Helper, site: sites.Site) -> tuple[sites.Answer, sites.Answer]:
    got = quick.ask({"state": (("state", h.url, site.host_site), lambda: host.state(h, site.host_site)),
                     "backups": (("backups", h.url, site.host_site), lambda: host.backups(h, site.host_site))})
    late = sites.Answer(False, problem="it has not answered in time")
    return tuple(late if g.late or g.value is None else g.value for g in got.values())


def _backups_page(request: Request, db: Database, site_id: int):
    site = _site_or_404(db, _seal(request), site_id)
    h = _helper(request, db, site) if site.host_site else None
    on_server, allow, problem = [], [], ""
    if h is not None:
        state, listed = _state_and_backups(h, site)
        allow = (state.data or {}).get("allow", []) if isinstance(state.data, dict) else []
        if listed.code == 200 and isinstance(listed.data, dict):
            on_server = listed.data.get("backups", [])
        else:
            problem = state.problem or listed.problem
    newest = max(on_server, key=lambda b: (b.get("made", ""), b.get("name", "")))["name"] if on_server else ""
    return render(
        request, "keeper/site_backups.html", site=site, on_server=on_server,
        newest=newest, may_drop="drop" in allow, may_restore=host.RESTORE in allow, problem=words.told(request, problem), copies=_copies(request, site),
        base=_base(request),
    )


@admin.post("/sites/{site_id:int}/backups/delete")
def site_backup_delete(
    request: Request,
    site_id: int,
    source: str = Form(""),
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
    form: Any = Depends(form_of),
):
    """One backup deleted: the keeper's copy (not copied again), or an old archive on its server."""
    site = _site_or_404(db, _seal(request), site_id)
    where, _, name = source.partition(":")
    if not copies.ARCHIVE.match(name) or where not in ("server", "keeper"):
        raise wrong(request, "choose an archive")
    _ = text_of(request)
    here = f"/sites/{site_id}/backups"
    asked = sure(request, form, title=_("Delete this archive?"), facts=[name, _("It cannot be brought back.")], button=_("Delete"), back=here)
    if asked is not None:
        return asked
    who = user.email or f"user #{user.id}"
    if where == "keeper":
        freed = copies.delete(_state(request).get("copies"), site.backup_folder, name)
        sites.note_action(db, site.id, "keeper.delete", who, bool(freed), name)
        if not freed:
            return failed(request, here, "the keeper has no such copy")
        return done(request, here, _("{name} deleted: {n} MB freed at the keeper.", name=name, n=round(freed / 2**20)))
    h = _helper(request, db, site) if site.host_site else None
    if h is None:
        return failed(request, here, "no server's helper for it")
    answer = host.drop(h, site.host_site, who, name)
    data = answer.data if isinstance(answer.data, dict) else {}
    ok = answer.code == 200 and data.get("dropped") == name
    sites.note_action(db, site.id, "server.drop", who, ok, name if ok else (data.get("error") or answer.problem))
    if not ok:
        return failed(request, here, data.get("error") or answer.problem or "not deleted")
    return done(request, here, _("{name} deleted: {n} MB freed on its server.", name=name, n=round(int(data.get("freed") or 0) / 2**20)))


@admin.post("/sites/{site_id:int}/fetch")
def site_fetch(
    request: Request,
    site_id: int,
    user: CurrentUser = Depends(require("servers.manage")),
    db: Database = bound(Database),
):
    """Copy the site's backups to the keeper now, in the background (the page shows it)."""
    seal = _seal(request)
    site = _site_or_404(db, seal, site_id)
    base = _state(request).get("copies")
    if base is None or site.kind != "agent":
        raise wrong(request, "the keeper keeps no copies (backup_dir), or this is a web check", 409)
    keep = max(1, int(_state(request)["settings"].get("backup_keep") or 30))
    copies.start(db, seal, site.id, base, keep)
    who = user.email or f"user #{user.id}"
    sites.note_action(db, site.id, "keeper.fetch", who, True, "started")
    return done(request, f"/sites/{site_id}", text_of(request)("Copying begun: the page says when it is there."))
