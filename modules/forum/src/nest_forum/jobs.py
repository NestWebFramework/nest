"""The forum's scheduled work: the daily mail of notices (to members who asked for it)."""

from __future__ import annotations

from typing import Any

from nest_forum import notify, places


def daily(ctx: Any) -> str:
    """Each member who asked for it: one mail with their notices not yet read nor mailed."""
    from nest_auth import users_by_ids  # noqa: PLC0415

    from nest import mail  # noqa: PLC0415

    host = ctx.host
    db = host.bound("nest.db")
    base = (host.state or {}).get("base", "")
    site = str(getattr(host, "site_url", "") or (host.lookup("seo.site_url", None) if host.answered("seo.site_url") else "") or "").rstrip("/")
    what = {"reply": "replied in", "topic": "began", "quote": "quoted you in", "mention": "named you in", "step": "changed the state of"}
    ro = {"replied in": "a răspuns în", "began": "a deschis", "quoted you in": "te-a citat în", "named you in": "te-a pomenit în", "changed the state of": "a schimbat starea la"}
    lang = str(host.settings.get("mail_language") or "ro")

    def emails(ids: list[int]) -> dict[int, str]:
        return {uid: u.email for uid, u in users_by_ids(db, ids).items() if getattr(u, "email", "")}

    def words(uid: int, rows: list[Any]) -> tuple[str, str]:
        names = {u.id: (u.name or "?") for u in users_by_ids(db, list({n.actor_id for n, _p, _t in rows})).values()}
        lines = []
        for n, p, t in rows[:40]:
            verb = what.get(n.kind, "")
            verb = ro.get(verb, verb) if lang == "ro" else verb
            who = names.get(n.actor_id) or ("Echipa" if lang == "ro" else "The team")
            lines.append(f"- {who} {verb} „{t.title}”: {site}{base}/p/{p.id}")
        if lang == "ro":
            subject = f"Forumul: {len(rows)} noutăți pentru tine"
            text = "Ce s-a întâmplat pe forum de când n-ai mai fost:\n\n" + "\n".join(lines) + \
                f"\n\nNu mai vrei acest mesaj? Alege din {site}{base}/settings"
        else:
            subject = f"The forum: {len(rows)} new for you"
            text = "What happened on the forum since you were last there:\n\n" + "\n".join(lines) + \
                f"\n\nNo more of these? Choose at {site}{base}/settings"
        return subject, text

    def without(uid: int) -> Any:
        from nest_auth import active_user  # noqa: PLC0415

        user = active_user(db, uid)
        user = (host.lookup("auth.rights", user) or user) if user is not None else None
        if user is not None and (host.state or {}).get("answers"):  # (what the notices' page and the bell leave out)
            return places.shut(host, db, user)
        return places.closed(host, db, user)

    sent = notify.daily(db, emails=emails, send=lambda to, subject, text: mail.send(to, subject, text), words=words,
                        without=without, blocked=lambda uid: places.blocked(host, uid))
    return f"{sent} mails"
