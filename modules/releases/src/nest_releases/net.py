"""One careful GET: http(s) only, a redirect is not followed, at most so many bytes in so many
seconds however slowly they come, and never to a private network unless the operator says so. The
address looked at is the one connected to, so a name cannot answer twice in two ways."""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import socket
import ssl
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from nest_releases.form import web

STEP = 10.0  # seconds: to connect, and between two pieces of an answer


class Refused(Exception):
    """Why there is no answer: words to translate, with what fills them. ``lasting``: the same
    would come of asking again soon."""

    def __init__(self, message: str, *, lasting: bool = False, **params: Any):
        self.message, self.params, self.lasting = message, params, lasting
        super().__init__(message.format(**params))


@dataclass(frozen=True)
class Answer:
    status: int
    etag: str
    body: bytes


def public(address: str) -> bool:
    """Whether an IP address is of the open internet (what an IPv6 one carries inside too)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour
        if inner is None and any(ip in ipaddress.ip_network(n) for n in ("64:ff9b::/96", "::/96")):
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return public(str(inner))
        if ip.is_site_local:  # (is_global says yes to these old private ones)
            return False
    return ip.is_global and not ip.is_multicast


class _Connection(http.client.HTTPConnection):
    def __init__(self, address: str, *, private: bool):
        parts = urlsplit(address)
        self.secure, self.private = parts.scheme == "https", private
        self.default_port = 443 if self.secure else 80
        self.late = False
        self.line: Any = None  # the socket (http.client forgets its own once the answer begins)
        super().__init__(parts.hostname or "", parts.port or self.default_port, timeout=STEP)

    def connect(self) -> None:
        try:
            found = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        except (OSError, ValueError):
            raise Refused("Its name is not known.") from None
        allowed = [f for f in found if self.private or public(str(f[4][0]))]
        if not allowed:
            raise Refused("It is on a private network.", lasting=True)
        if self.late:  # its name took all the time there was
            raise Refused("It is too slow.")
        for family, kind, proto, _name, where in allowed:
            self.sock = socket.socket(family, kind, proto)
            self.sock.settimeout(STEP)
            self.line = self.sock
            try:
                self.sock.connect(where)
                break
            except OSError:
                self.sock.close()
                if self.late:
                    break
        else:
            self.sock = None
            raise Refused("It does not answer.")
        if self.secure:
            context = ssl.create_default_context()
            self.sock = context.wrap_socket(self.sock, server_hostname=self.host, do_handshake_on_connect=False)
            self.line = self.sock
            self.sock.do_handshake()
        if self.late:
            raise Refused("It is too slow.")

    def cut(self) -> None:
        self.late = True
        with contextlib.suppress(OSError, AttributeError):
            self.line.shutdown(socket.SHUT_RDWR)


def get(address: str, *, most: int, seconds: float, private: bool = False, etag: str = "", accept: str = "*/*",
        also: Mapping[str, str] | None = None) -> Answer:
    """The answer to a GET of ``address`` (``also``: more headers sent with it): 200 with its body, or 304 to the
    ``etag``; else Refused."""
    if not web(address):
        raise Refused("It is not a web address.", lasting=True)
    parts = urlsplit(address)
    connection = _Connection(address, private=private)
    clock = threading.Timer(seconds, connection.cut)
    clock.daemon = True
    clock.start()
    try:
        headers = {"User-Agent": "nest-releases", "Accept": accept, "Accept-Encoding": "identity", "Connection": "close", **(also or {})}
        if etag:
            headers["If-None-Match"] = etag
        connection.request("GET", (parts.path or "/") + (f"?{parts.query}" if parts.query else ""), headers=headers)
        r = connection.getresponse()
        if r.status == 304 and etag:
            return Answer(304, etag, b"")
        if 300 <= r.status < 400:
            raise Refused("It leads to another address: write that one.", lasting=True)
        if r.status != 200:
            raise Refused("It answered {status}.", lasting=r.status < 500 and r.status != 429, status=r.status)
        if (r.getheader("Content-Encoding") or "identity").lower() != "identity":
            raise Refused("It answered in a way that was not asked for.", lasting=True)
        if (r.length or 0) > most:
            raise Refused("It is too large.", lasting=True)
        body = bytearray()
        while piece := r.read(min(65536, most + 1 - len(body))):
            body += piece
            if len(body) > most:
                raise Refused("It is too large.", lasting=True)
        if connection.late:
            raise Refused("It is too slow.")
        if r.length:
            raise Refused("Its answer broke off.")
        said = r.getheader("ETag") or ""
        return Answer(200, said if len(said) <= 200 and said.isascii() and said.isprintable() else "", bytes(body))
    except (OSError, http.client.HTTPException, ValueError) as e:
        if connection.late or isinstance(e, TimeoutError):
            raise Refused("It is too slow.") from None
        if isinstance(e, ssl.SSLError):
            raise Refused("Its certificate does not hold.") from None
        raise Refused("It does not answer.") from None
    finally:
        clock.cancel()
        connection.close()
