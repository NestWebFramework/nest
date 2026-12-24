"""Accounts without email or password: a device's session, kept by a passkey or by the
account's key (a link that signs in any device, downloaded as a small file). See
module.yml.

A site's own first step (a game naming a character) makes the account through
``keys.starter`` (or ``nest_keys.start_account``). Modules holding a player's data answer
``account.forget`` (a user id) to remove it when an account goes, and ``account.export``
(a user id → a dict) to add theirs to what its owner downloads.
"""

from __future__ import annotations

from nest import ModuleHost
from nest_keys.web import Closed, TooMany, key_link, start_account

__all__ = ["Closed", "TooMany", "key_link", "start_account"]


def setup(host: ModuleHost) -> None:
    from nest_auth import make_throttle

    from nest_keys import service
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

    host.admin(admin)  # a new key for a player who lost theirs (the administrator's)

    def db():
        return host.bound("nest.db")

    # for the other modules (a game): make an account as a character is named, discard one
    # made in vain, say whether one can come back without this browser, where these pages are
    host.answer("keys.starter", lambda _key=None: starter)
    host.answer("keys.discard", lambda uid: service.discard(db(), int(uid)))
    host.answer("keys.protected", lambda uid: service.protected(db(), int(uid)))
    host.answer("auth.way_in", lambda uid: service.has_passkey(db(), int(uid)))  # (a way in beside the key)
    host.answer("keys.pages", lambda _key=None: host.state["base"] or "/")

    def invite_make(data: dict) -> dict:
        """keys.invite_make: an invitation made for another module (the game keeper's): its code and
        the path of its page, to show once. Raises service.InviteError."""
        allowed = service.roles_allowed(str(settings.get("invite_roles") or ""))
        days = int(data.get("days") or settings.get("invite_days") or 7)
        code = service.new_invite(db(), str(data.get("role") or ""), days, str(data.get("name") or ""),
                                  allowed=allowed, uses=int(data.get("uses") or 1))
        service.note_invite(db(), None, service.invite_id(code), reason="keys.invite_make",
                            role=data.get("role"), uses=int(data.get("uses") or 1), days=days)
        return {"code": code, "path": f"{(host.state['base'] or '').rstrip('/')}/invitatie", "days": days}

    host.answer("keys.invite_make", invite_make)
    host.answer("keys.invites", lambda _key=None: service.list_invites(db()))

    def invite_delete(data: dict) -> bool:
        gone = service.delete_invite(db(), str(data.get("id") or ""))
        if gone:
            service.note_invite(db(), None, str(data["id"]), reason="keys.invite_delete", taken="back")
        return gone

    def invite_extend(data: dict) -> dict | None:
        uses, days = int(data.get("uses") or 0), int(data.get("days") or 0)
        got = service.extend_invite(db(), str(data.get("id") or ""), uses=uses, days=days)
        if got is not None:
            service.note_invite(db(), None, str(data["id"]), reason="keys.invite_extend", uses=f"+{uses}", days=f"+{days}")
        return got

    host.answer("keys.invite_delete", invite_delete)
    host.answer("keys.invite_extend", invite_extend)
