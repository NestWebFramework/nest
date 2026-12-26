"""A new message mailed to the address the site set (``forward_to``, or its subject's own), as well as kept.

The address is a setting no page of the site shows (the administrators' settings alone). The mail says what
the message is about, who wrote (as they said) and the message; its Reply-To is the writer's
email, when they left one, so an answer goes straight to them. Sent after the visitor has
their answer (a slow mail server keeps nobody waiting), and never more than once.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from nest import mail


def wanted(to: str, environ: Mapping[str, str]) -> bool:
    """Whether a message is to be mailed: an address set, and mail said in the environment."""
    return bool(to.strip()) and mail.configured(environ)


def subject(t: Any, site: str, label: str) -> str:
    return f"[{site}] {t('Contact')}: {label}" if label else f"[{site}] {t('Contact')}"


def text(t: Any, m: Any, label: str, link: str) -> str:
    """The mail's words, in the site's language: the message and what came with it, plain."""
    lines = [
        f"{t('From')}: {m.name or '-'}" + (f" <{m.email}>" if m.email else ""),
        f"{t('About')}: {label or m.topic or '-'}",
    ]
    if m.about:
        lines.append(f"{t('Page')}: {m.about}")
    lines += ["", m.body]
    if link:
        lines += ["", "--", f"{t('Kept in the admin panel:')} {link}"]
    return "\n".join(lines)


def send(environ: Mapping[str, str], to: str, m: Any, *, t: Any, site: str, label: str, link: str) -> bool:
    """Mail message ``m`` to ``to`` (in a thread: a background task); True when it went."""
    return mail.send(
        to.strip(),
        subject(t, site, t(label) if label else ""),
        text(t, m, t(label) if label else "", link),
        reply_to=m.email or None,
        environ=environ,
    )
