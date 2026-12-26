"""Mail sent out: a few plain words to an address (a contact form's message forwarded).

The server is said in the environment, never in a module's settings:

    NEST_SMTP_URL=smtp://user:password@smtp.example.org:587    STARTTLS on the port given (587)
    NEST_SMTP_URL=smtps://user:password@smtp.example.org:465   TLS from the first byte (465)
    NEST_MAIL_FROM=Site <site@example.org>                     who the mail is from
    NEST_SMTP_TIMEOUT=20                                       seconds the server may take to answer

A user name or password holding ``@`` or ``:`` is written percent-encoded (``%40``, ``%3A``).
Unset, nothing is sent: ``send`` logs that it was not and answers False. It never raises: a
mail that does not leave is said in the log, and whoever asked goes on (a message kept is
kept, mailed or not). From async code, ``send_async`` sends it in a thread, off the loop.
"""

from __future__ import annotations

import contextlib
import logging
import re
import smtplib
import ssl
from collections.abc import Mapping
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from urllib.parse import unquote, urlsplit

from starlette.concurrency import run_in_threadpool

log = logging.getLogger("nest.mail")

TIMEOUT = 20.0  # seconds a mail server may take to answer (NEST_SMTP_TIMEOUT), then it is given up
PORTS = {"smtp": 587, "smtps": 465}
ADDRESS = re.compile(r"[^\s'\"<>(){}\[\],;:]+@[^\s'\"<>(){}\[\],;:]+")  # what a server says back names whom it refused: not for the log


def _environ(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    if environ is None:
        import os  # noqa: PLC0415

        return os.environ
    return environ


def _settings(environ: Mapping[str, str] | None) -> tuple[str, str]:
    env = _environ(environ)
    return str(env.get("NEST_SMTP_URL") or "").strip(), str(env.get("NEST_MAIL_FROM") or "").strip()


def _timeout(environ: Mapping[str, str] | None) -> float:
    try:
        return float(_environ(environ).get("NEST_SMTP_TIMEOUT") or TIMEOUT)
    except ValueError:
        return TIMEOUT


def configured(environ: Mapping[str, str] | None = None) -> bool:
    """Whether mail can be sent: a server and a sender are both said."""
    url, sender = _settings(environ)
    return bool(url and sender)


def _message(sender: str, to: str, subject: str, text: str, reply_to: str | None) -> EmailMessage:
    m = EmailMessage()
    m["From"] = sender
    m["To"] = to
    m["Subject"] = " ".join((subject or "").split())[:200]  # one line: no header slipped in
    m["Date"] = formatdate(localtime=False)
    m["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2].strip("> ") or None)
    if reply_to and "\n" not in reply_to and "\r" not in reply_to:
        m["Reply-To"] = reply_to.strip()
    m.set_content(text or "")
    return m


def _connect(url: str, timeout: float) -> smtplib.SMTP:
    """The server the URL names, connected (and its TLS begun); logged in when it says who."""
    parts = urlsplit(url)
    if parts.scheme not in PORTS or not parts.hostname:
        raise ValueError(f"NEST_SMTP_URL: smtp:// or smtps:// and a host, not {parts.scheme!r}")
    port = parts.port or PORTS[parts.scheme]
    context = ssl.create_default_context()
    if parts.scheme == "smtps":
        server: smtplib.SMTP = smtplib.SMTP_SSL(parts.hostname, port, timeout=timeout, context=context)
    else:
        server = smtplib.SMTP(parts.hostname, port, timeout=timeout)
        server.starttls(context=context)
    if parts.username:
        server.login(unquote(parts.username), unquote(parts.password or ""))
    return server


def send(
    to: str,
    subject: str,
    text: str,
    reply_to: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Mail ``text`` to ``to``; True when the server took it. ``environ``: where the settings
    are read (the application's, its workspace .env included), else the process's."""
    url, sender = _settings(environ)
    if not (url and sender):
        log.info("mail not sent (NEST_SMTP_URL or NEST_MAIL_FROM unset): %s", subject)
        return False
    if not to or "\n" in to or "\r" in to:
        log.warning("mail not sent: no address to send it to")
        return False
    try:
        server = _connect(url, _timeout(environ))
        try:
            server.send_message(_message(sender, to, subject, text, reply_to))
        finally:
            with contextlib.suppress(smtplib.SMTPException, OSError):
                server.quit()
    except (smtplib.SMTPException, OSError, ValueError) as e:
        log.warning("mail not sent: %s (%s: %s)", subject, type(e).__name__, ADDRESS.sub("(address)", str(e)))
        return False
    log.info("mail sent: %s", subject)
    return True


async def send_async(
    to: str,
    subject: str,
    text: str,
    reply_to: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """``send`` from async code: in a thread, so a slow mail server holds up no request."""
    return await run_in_threadpool(lambda: send(to, subject, text, reply_to, environ=environ))
