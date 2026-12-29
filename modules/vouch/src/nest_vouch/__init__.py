"""Signing in to one site with the account a person has on another (see module.yml).

An application restyles the pages by its own ``templates/vouch/*.html`` and rewords them in its
catalogs (``"vouch::Yes, go": "…"``). It may refuse to vouch for a member it has barred in its own
way: answer ``vouch.refused`` (an account's id) with True, else None; no role of theirs is told either. (Where the application
runs in several processes, a member's yes is asked in the engine's; what role they have now, which another site's server asks,
in any: an answer about one who has such a role must not need what only the engine knows.) ``vouch.stays``
(an account's id) True: its links are not taken off now (it is kept from writing, say, and the
site taken off would open a new account that is not); it may still be made one with another account of the
same person, for what holds it goes with it (nest_auth.joining).

What a helper is trusted with on one site may be told to another (nest_vouch.roles): ``vouch.roles`` says who has a role
so, for a page that lists them.
"""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.concurrency import run_in_threadpool

from nest import ModuleHost
from nest.host import HostError
from nest_vouch import notes, roles, service, sites, waits
from nest_vouch.models import Identity
from nest_vouch.service import identities

LOOK = 20.0  # seconds between two looks at whom to ask about

__all__ = ["Identity", "identities", "setup", "waiting"]


def waiting(request: Any) -> dict[str, str] | None:
    """The other site a member was on the way to when sent to sign in here: {"title", "url"} for a
    way on from wherever signing in led them; None when there is none."""
    from nest_vouch.web import waiting as found  # noqa: PLC0415

    return found(request)


def setup(host: ModuleHost) -> None:
    from nest_auth import make_throttle, panel_asks  # noqa: PLC0415

    from nest_vouch import logs, web  # noqa: PLC0415

    https = host.production

    def problems(values: dict[str, Any]) -> list[str]:
        """What is wrong with the settings, in words that hold no key."""
        to, wrong_to = sites.parse(str(values.get("vouch_to") or ""), https=https)
        of, wrong_from = sites.parse(str(values.get("vouch_from") or ""), asked=True, https=https)
        wrong = [*(f"vouch_to: {w}" for w in wrong_to), *(f"vouch_from: {w}" for w in wrong_from)]
        slug, secret = str(values.get("slug") or ""), str(values.get("subject_secret") or "")
        if (to or of) and not sites.SLUG.fullmatch(slug):
            wrong.append("slug: this site needs its own short name (lower-case letters, digits, -)")
        if secret and len(secret) < sites.KEY_MIN:
            wrong.append(f"subject_secret: fewer than {sites.KEY_MIN} characters")
        return [*wrong, *sites.keys_of(str(values.get("keys") or ""))[1], *roles.problems(values, to, of), *waits.problems(values, to, of)]

    names = ("slug", "vouch_to", "vouch_from", "keys", "subject_secret", "roles_to", "roles_from", "role_ask_minutes", "role_idle_minutes", "role_hold_minutes",
             "waits_to", "waits_from")
    if wrong := problems({n: host.settings.get(n) for n in names}):
        raise HostError("vouch: " + "; ".join(wrong))
    host.check_settings(problems)

    def receivers() -> dict[str, sites.Site]:
        """The sites vouched to, by name: none without the secret the members are numbered with."""
        if not host.settings.get("subject_secret"):
            return {}
        return sites.parse(str(host.settings.get("vouch_to") or ""), str(host.settings.get("keys") or ""), https=https)[0]

    def issuers() -> dict[str, sites.Site]:
        """The sites whose word is taken, by name, in the order they are written."""
        return sites.parse(str(host.settings.get("vouch_from") or ""), str(host.settings.get("keys") or ""),
                           asked=True, https=https)[0]

    db, cache = host.bound("nest.db"), host.bound_if("nest.cache", shared=True)
    helpers = roles.Roles(host, db, issuers)
    waiting_there = waits.Waiting(host, receivers)
    base = "" if host.route in (None, "/") else host.route.rstrip("/")
    host.state.update(
        host=host,
        base=base,
        slug=host.live("slug", str),
        sign_in=host.live("sign_in", str),
        stay=host.live("stay", str),
        receivers=receivers,
        issuers=issuers,
        roles_to=lambda: roles.parse_to(str(host.settings.get("roles_to") or ""))[0],
        helpers=helpers,
        waits_to=lambda: tuple(s for s in waits.named(str(host.settings.get("waits_to") or "")) if s in issuers()),
        waiting_there=waiting_there,
        waits_asks=make_throttle(db, cache, 60, 60),
        waits_heard=set(),  # the sites whose server has come for the numbers
        # by address: sign-ins begun, notes refused, new accounts; by account: notes made; names tried
        starts=make_throttle(db, cache, 40, 15 * 60),
        refusals=make_throttle(db, cache, 10, 15 * 60),
        notes=make_throttle(db, cache, 20, 15 * 60),
        names=make_throttle(db, cache, 20, 15 * 60),
        role_asks=make_throttle(db, cache, max(1, int(host.settings.get("role_asks_per_minute"))), 60),
        new_accounts=make_throttle(db, cache, max(1, int(host.settings.get("new_accounts_per_day"))), 86400),
    )
    for which, found in (("vouch_to", sites.parse(str(host.settings.get("vouch_to") or ""), https=https)[0]),
                         ("vouch_from", issuers())):
        keyed = sites.keys_of(str(host.settings.get("keys") or ""))[0]
        for slug, site in found.items():
            if site.open and slug not in keyed:
                host.log.warning("%s: '%s' has no key (NEST_<APP>__VOUCH__KEYS), so it is off", which, slug)
        if which == "vouch_to" and found and not host.settings.get("subject_secret"):
            host.log.warning("vouch_to: no subject_secret is set, so nobody is vouched for")

    if host.route is not None:
        host.mount(web.router)
        logs.keep_out(base)
    host.by_engine("/ask")  # what another module knows of a barred member may be the engine's alone

    @host.context
    def _vouch(request: Any) -> dict[str, Any]:
        """``vouch``: the module's pages, the sites one may sign in from, and the one waiting."""
        return {"vouch": {
            "join": f"{base}/join" if web.joins(request) else "",
            "enter": f"{base}/", "name": f"{base}/name", "linked": f"{base}/linked", "waits_at": f"{base}/waits",
            "sites": lambda: web.shown(request), "waiting": lambda: web.waiting(request), "waits": lambda: web.waits_told(request)}}

    def call(ask: dict[str, Any]) -> dict[str, Any] | None:
        """vouch.call: {"site", "path"} → the address and the headers to ask one of the sites whose word is taken with."""
        site, path = issuers().get(str(ask.get("site"))), str(ask.get("path") or "")
        if site is None or not site.usable or not path.startswith("/") or path.startswith("//"):
            return None
        return {"title": site.title, "url": site.origin + path,
                "headers": {notes.HEADER: notes.call(site.key, by=str(host.settings.get("slug")), to=site.slug, path=path)}}

    def caller(request: Any, about: str = "") -> str | None:
        """vouch.caller: a request → the short name of the site vouched to whose server asks it, None for any other."""
        value = request.headers.get(notes.HEADER, "")
        known = sites.parse(str(host.settings.get("vouch_to") or ""), str(host.settings.get("keys") or ""), https=https)[0]
        site = known.get(notes.called_by(value))
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if site is None or not site.usable or not notes.called(site.key, value, to=str(host.settings.get("slug")), path=path, about=about):
            return None
        return site.slug

    host.state["caller"] = caller

    def titles(_key: Any = None) -> dict[str, str]:
        """vouch.to: the sites a member may go to with this account, by short name: their titles."""
        return {s.slug: s.title for s in receivers().values() if s.usable}

    host.answer("vouch.to", titles)
    host.answer("vouch.ways", web.ways_to)
    host.answer("vouch.way", web.way_to)
    host.answer("vouch.waiting", lambda uid: waiting_there.of(int(uid)))
    host.answer("vouch.call", call)
    host.answer("vouch.caller", lambda request: caller(request))
    host.answer("vouch.roles", helpers.state)
    host.answer("auth.roles_asked", helpers.opened)
    host.answer("vouch.sites", lambda _key=None: web.listed(base, issuers()))
    host.answer("vouch.identities", lambda uid: service.identities(db, int(uid)))
    host.answer("keys.kept", lambda _key=None: service.accounts_with(db, _open(issuers())))  # not left unprotected
    host.answer("account.forget", lambda uid: service.forget(db, int(uid)))
    host.answer("account.join", lambda ask: service.join(ask["s"], ask["old"], ask["new"]))
    host.answer("account.export", lambda uid: service.export(db, int(uid)))

    @host.background(single=True)
    async def _daily() -> None:
        """The notes used go after their day, also where no other comes."""
        await asyncio.sleep(60)
        while True:
            try:
                await run_in_threadpool(service.drop_used, db)
            except Exception:  # noqa: BLE001 - tried again later
                host.log.exception("vouch: the notes used were not deleted")
            await asyncio.sleep(24 * 3600)


    @host.background(single=True)
    async def _helpers() -> None:
        """The sites asked what those they told of are trusted with now (nest_vouch.roles)."""
        while True:
            await asyncio.sleep(LOOK)
            try:
                await run_in_threadpool(helpers.round)
            except Exception:  # noqa: BLE001 - tried again at the next look; meanwhile the roles hold until their time
                host.log.exception("vouch: the roles other sites told were not asked about")

    @host.on_startup
    def _step() -> None:
        if str(host.settings.get("roles_from") or "").strip() and not panel_asks(host._nest):
            host.log.warning("roles_from: the panel asks no step of its own here (auth's panel_step), so no role is taken from another site")


def _open(found: dict[str, sites.Site]) -> list[str]:
    return [s.slug for s in found.values() if s.usable]
