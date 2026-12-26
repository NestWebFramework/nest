"""Accounts without email or password: a device's session, kept by a passkey or by the
account's key (a link that signs in any device, downloaded as a small file). See
module.yml.

A site's own first step (a game naming a character) makes the account through
``keys.starter`` (or ``nest_keys.start_account``). Modules holding a player's data answer
``account.forget`` (a user id) to remove it when an account goes, and ``account.export``
(a user id → a dict) to add theirs to what its owner downloads.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool

from nest import ModuleHost, translator
from nest_keys.web import Closed, TooMany, key_link, start_account

__all__ = ["Closed", "TooMany", "key_link", "start_account"]


def setup(host: ModuleHost) -> None:
    from nest_auth import make_throttle

    from nest_keys import passkeys, service
    from nest_keys.web import router, starter

    settings = host.settings
    cache = host.bound_if("nest.cache", shared=True)
    host.state.update(
        host=host,
        base="" if host.route in (None, "/") else host.route,
        play=host.live("play", str),
        after=host.live("after", str),
        device_days=host.live("device_days", int),
        # keys and passkeys tried from one address: 10 in 15 minutes
        tries=make_throttle(host.bound("nest.db"), cache, 10, 15 * 60),
        new_accounts=make_throttle(  # a limit of 0 is "none": refused before it is counted
            host.bound("nest.db"), cache, max(1, int(settings.get("new_accounts_per_day") or 0)), 86400
        ),
        accounts_open=host.live("new_accounts", bool),
        panel_only=bool(settings.get("panel_only")),
        per_day=host.live("new_accounts_per_day", int),
        # one's data downloaded, one's account deleted (or a wrong word typed): so many an hour
        account_actions=make_throttle(
            host.bound("nest.db"), cache, int(settings.get("account_actions_per_hour") or 10), 3600
        ),
        after_delete=host.live("after_delete", str),
        key_with_email=host.live("key_with_email", bool),
        invite_roles=host.live("invite_roles", str),
        adult_age=host.live("adult_age", int),
        invite_days=host.live("invite_days", int),
        export=lambda uid: host.gather_named("account.export", uid),
        forget=lambda uid: host.gather("account.forget", uid),
    )
    host.mount(router)
    # these ask every module for an account's data, or to let it go: a game's worlds answer in the
    # engine's process alone
    host.by_engine("/cont/date", "/cont/sterge")
    from nest_keys.admin import admin  # noqa: PLC0415

    if not host.state["panel_only"]:  # (else no account here has a key)
        host.admin(admin)  # a new key for a player who lost theirs (the administrator's)
    # the panel's own step by a passkey (nest_auth.step): the part of its page this module gives
    host.answer("keys.panel", lambda _key=None: host.state["base"])

    def db():
        return host.bound("nest.db")

    # for the other modules (a game): make an account as a character is named, discard one
    # made in vain, say whether one can come back without this browser, where these pages are
    host.answer("keys.starter", lambda _key=None: starter)
    host.answer("keys.discard", lambda uid: service.discard(db(), int(uid)))
    host.answer("account.join", lambda ask: service.join(ask["s"], ask["old"], ask["new"]))
    host.answer("account.forget", lambda uid: service.forget_ways_in(db(), int(uid)) or True)
    host.answer("account.export", lambda uid: service.ways_in(db(), int(uid)))

    @host.background(single=True)
    async def _daily() -> None:
        """The passkey ceremonies nobody finished, also where no other is begun."""
        await asyncio.sleep(60)
        while True:
            try:
                await run_in_threadpool(service.drop_ended, db())
            except Exception:  # noqa: BLE001 - tried again later
                host.log.exception("keys: the ended ceremonies were not deleted")
            await asyncio.sleep(24 * 3600)

    host.answer("keys.protected", lambda uid: service.protected(db(), int(uid)))
    host.answer("auth.way_in", lambda uid: service.has_passkey(db(), int(uid)))  # (a way in beside the key)
    host.answer("auth.passkeys", lambda uid: passkeys.told(db(), int(uid)))  # (each, and whether it opens the panel)
    host.answer("auth.passkey_end", lambda said: passkeys.end(db(), int(said["user"]), str(said["id"])))
    host.answer("auth.ways_in_end", lambda uid: service.end_passkeys(db(), int(uid)))  # (a new password by a link)
    # where a member comes in by a passkey or the key (none where passkeys only open the panel)
    host.answer("keys.sign_in", lambda _key=None: None if host.state["panel_only"] else host.state["base"])
    host.answer("keys.pages", lambda _key=None: host.state["base"] or "/")
    # a staff account's first sign-in with its password: a passkey offered, then on to where it went
    host.answer("auth.first_sign_in", lambda said: None if service.has_passkey(db(), int(said["user"]))
                else f"{host.state['base']}/acces?next={quote(str(said.get('next') or '/'), safe='/')}")

    def asker(data: dict) -> str:
        """Who the audit log names for what another module asks: ``by``, as it says itself."""
        return str(data.get("by") or "another module")

    def invite_make(data: dict) -> dict:
        """keys.invite_make: an invitation made for another module (the game keeper's): its code and
        the path of its page, to show once. Raises service.InviteError. ``by`` and ``why`` go to the log."""
        allowed = service.roles_allowed(str(settings.get("invite_roles") or ""))
        days = int(data.get("days") or settings.get("invite_days") or 7)
        code = service.new_invite(db(), str(data.get("role") or ""), days, str(data.get("name") or ""),
                                  allowed=allowed, uses=int(data.get("uses") or 1))
        service.note_invite(db(), asker(data), service.invite_id(code), reason=str(data.get("why") or ""),
                            role=data.get("role"), uses=int(data.get("uses") or 1), days=days)
        return {"code": code, "path": f"{(host.state['base'] or '').rstrip('/')}/invitatie", "days": days}

    host.answer("keys.invite_make", invite_make)
    host.answer("keys.invites", lambda _key=None: service.list_invites(db()))

    def invite_delete(data: dict) -> bool:
        gone = service.delete_invite(db(), str(data.get("id") or ""))
        if gone:
            service.note_invite(db(), asker(data), str(data["id"]), action="keys.invite_end", reason=str(data.get("why") or ""))
        return gone

    def invite_extend(data: dict) -> dict | None:
        uses, days = int(data.get("uses") or 0), int(data.get("days") or 0)
        got = service.extend_invite(db(), str(data.get("id") or ""), uses=uses, days=days)
        if got is not None:
            service.note_invite(db(), asker(data), str(data["id"]), action="keys.invite_more", reason=str(data.get("why") or ""),
                                uses=f"+{uses}", days=f"+{days}")
        return got

    def invite_words(s: Any, before: str, after: str) -> tuple[str, str]:
        """"role: tester, uses: 1, days: 7" in words."""
        parts = [part.partition(": ") for part in after.split(", ") if part]
        return before, ", ".join(f"{s._(k)}: {s._(v) if k == 'role' else v}" for k, _sep, v in parts)

    host.answer("audit.acts", lambda _key=None: {
        "keys.invite": ("Invitation made", invite_words), "keys.invite_more": ("Invitation made longer", invite_words),
        "keys.invite_end": "Invitation taken back", "keys.new_key": "A new key made", "keys.stop": "Key stopped"})
    host.answer("audit.names", lambda asked: {
        (t, scope): {"name": translator(asked[0]).scoped("keys")[0]("an invitation")} for t, scope in asked[1]
        if t.partition(":")[0] == "invitation"})
    host.answer("keys.invite_delete", invite_delete)
    host.answer("keys.invite_extend", invite_extend)
