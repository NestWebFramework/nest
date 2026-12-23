"""Times as people read them: "3 min ago", the exact hour on hover, in the reader's language and
the site's time zone (``application.timezone``). A time without a zone is UTC, as the database keeps it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from fastapi import Request
from markupsafe import Markup, escape

from nest import translator

WEEK = 7 * 86400  # older than this, "ago" says the date


def moment(value: Any) -> datetime | None:
    """``value`` as an aware UTC time: a datetime, ISO text or a count of seconds; None when it is none."""
    if isinstance(value, datetime):
        when = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, str) and len(value.strip()) > 10:  # (a day alone has no hour to tell)
        try:
            when = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    else:
        return None
    try:
        return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)
    except OverflowError:
        return None


def lasted(request: Request, seconds: float, parts: int = 2) -> str:
    """A length of time in at most ``parts`` units: "1 day 21 h", "5 min", "12 s"."""
    t = translator(request)
    left = max(0, int(seconds))
    if left < 60:
        return t("{n} s", n=left)
    days, rest = divmod(left, 86400)
    hours, minutes = rest // 3600, rest % 3600 // 60
    said = []
    if days:
        said.append(t.ngettext("{n} day", "{n} days", days))
    if hours:
        said.append(t("{n} h", n=hours))
    if minutes and not days:
        said.append(t("{n} min", n=minutes))
    return " ".join(said[:parts])


def ago(request: Request, when: datetime, now: datetime | None = None) -> str:
    """How long ago (or in how long) ``when`` is, in one unit."""
    t = translator(request)
    seconds = ((now or datetime.now(UTC)) - when).total_seconds()
    if abs(seconds) < 5:
        return t("now")
    said = lasted(request, abs(seconds), 1)
    return t("{t} ago", t=said) if seconds > 0 else t("in {t}", t=said)


def when(request: Request, value: Any, mode: str = "ago") -> Markup:
    """A ``<time>``: ``ago`` ("3 min ago", the date once a week old), ``since`` (how long since: "1 day
    21 h") or ``exact`` (the hour itself). The other reading is on hover; the script keeps it current."""
    if value is None or value == "":
        return Markup("—")
    at = moment(value)
    if at is None:  # a day, or words: as they are
        return Markup(escape(value.strftime("%d.%m.%Y") if isinstance(value, date) else value))
    here = at.astimezone(request.app.state.nest.timezone)
    exact = here.strftime("%d.%m.%Y %H:%M") + f" {here.tzname()}"
    now = datetime.now(UTC)
    age = (now - at).total_seconds()
    if mode == "since":
        text, title = lasted(request, age), exact
    elif mode == "exact":
        text, title = here.strftime("%d.%m.%Y %H:%M"), f"{exact} · {ago(request, at, now)}"
    elif abs(age) >= WEEK:
        text, title, mode = here.strftime("%d.%m.%Y"), exact, "date"
    else:
        text, title = ago(request, at, now), exact
    return Markup('<time class="when" datetime="{}" title="{}" data-when="{}">{}</time>').format(
        at.strftime("%Y-%m-%dT%H:%M:%SZ"), title, mode, text
    )


def words(request: Request) -> dict[str, Any]:
    """The same words for the script that keeps the times current."""
    t = translator(request)
    return {
        "now": t("now"), "ago": t("{t} ago", t="{t}"), "in": t("in {t}", t="{t}"),
        "s": t("{n} s", n="{n}"), "min": t("{n} min", n="{n}"), "h": t("{n} h", n="{n}"),
        "days": [t.ngettext("{n} day", "{n} days", k).replace(str(k), "{n}") for k in (1, 2, 20)],
    }  # fmt: skip
