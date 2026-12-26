"""The keys module's scheduled job."""

from __future__ import annotations

from typing import Any


def cleanup(ctx: Any) -> str:
    from nest_keys import service

    host = ctx.host
    st = host.settings
    if st.get("panel_only"):
        return "no account here is kept by a key: none removed"

    def forget(user_id: int) -> None:
        host.gather("account.forget", user_id)

    unprotected, inactive = service.cleanup(
        host.bound("nest.db"),
        forget,
        unprotected_days=int(st.get("unprotected_days") or 14),
        inactive_days=int(st.get("inactive_days") or 365),
        spare=host.lookup("auth.entrusted"),
        kept=set().union(*host.gather("keys.kept")),  # those another module gives a way back in
    )
    return f"removed {unprotected} unprotected and {inactive} inactive accounts"
