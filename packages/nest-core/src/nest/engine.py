"""The engine role: a module that keeps its state in one process (a game's worlds, say), served by
that process while gunicorn's workers serve the rest of the application.

``nest serve`` with such a module and several workers starts one more process, the
engine (``NEST_ROLE=engine``): the whole application, with the worlds open and ticking,
listening on a Unix socket in the workspace (``run/engine.sock``) or at the address
``NEST_ENGINE_URL`` names. The workers (``NEST_ROLE=web``) make the same application
without opening the worlds, and pass to the engine, streamed both ways, every request for:

* the routes of the one-process modules and of the packages that are part of them or
  depend on them (``/joc``, ``/api/joc``),
* their pages in the admin panel (``/admin/<engine>``...),
* an event stream following one of their topics (``/_nest/events?topic=<engine>...``),
* what is sent (never a page read) to an address its own module named with ``host.by_engine``: a
  module that asks the others for something only the engine's state can answer (an account's data to
  download, an account's end).

The engine answers only requests a worker signed (a token made from the application's
secret key), and believes the visitor's address and scheme the worker sends with them.
Everything else (the site, the forum, letters, accounts, assets) is served by the workers.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import time
from typing import Any
from urllib.parse import parse_qsl

from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("nest.engine")

ROLES = ("", "engine", "web")
TOKEN = b"x-nest-engine"
CLIENT = b"x-nest-client"
SCHEME = b"x-nest-scheme"
SERVED_BY = b"x-nest-process"
USER = b"x-nest-user"  # who the visitor is, as the worker found it (auth.vouch): the engine reads no session
SEQ = b"x-nest-seq"  # the step the engine's owner stood at when it answered (its mirrors replay its steps)
AFTER = b"x-nest-after"  # a mirror answers once it has applied this step (a write just made shows)
INTERNAL = (TOKEN, CLIENT, SCHEME, USER, AFTER)
HOP_BY_HOP = {
    b"connection",
    b"keep-alive",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"te",
    b"trailer",
    b"trailers",
    b"transfer-encoding",
    b"upgrade",
}
MAX_BODY = 8 * 1024 * 1024  # a form or a JSON command; the game takes no uploads
IDLE = 4.0  # seconds a worker keeps an idle connection to the engine: less than the engine does (uvicorn's 5), which
# else may close it just as the next request is sent on it, and that visitor would be told the game is starting
OPEN_PATHS = ("/healthz", "/_nest/health")  # a probe asks the engine directly


def token(secret: str) -> str:
    """What a worker shows the engine: only processes that hold the secret key have it."""
    return hmac.new(secret.encode(), b"nest engine", hashlib.sha256).hexdigest()


def engine_units(plan: Any) -> set[str]:
    """The one-process modules, the packages that are part of them, and the modules that
    depend on them: what only the engine can serve."""
    hosts = {u.name for u in plan.units if getattr(u.entry.manifest, "one_process", False)}
    if not hosts:
        return set()
    out = set(hosts)
    for u in plan.units:
        m = u.entry.manifest
        if m.part_of in hosts or (u.entry.type == "module" and hosts & set(m.deps or {})):
            out.add(u.name)
    return out


def engine_paths(nest: Any) -> list[str]:
    """The path prefixes the engine serves: its modules' routes and admin pages."""
    units = engine_units(nest.plan)
    paths = []
    for u in nest.plan.units:
        route = u.instance.route if u.instance is not None else None
        if u.name in units and route:
            if route == "/":
                raise ValueError(
                    f"{u.name} is at /, so the engine would serve the whole site; give it a route"
                )
            paths.append(route.rstrip("/"))
    paths += [p.base for p in nest.admin_pages if p.module in units and p.base]
    return sorted(set(paths), key=len, reverse=True)


def _header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers", []):
        if key == name:
            return value.decode("latin-1")
    return ""


async def _plain(send: Send, status: int, text: str, extra: list | None = None) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"text/plain; charset=utf-8"), *(extra or [])],
        }
    )
    await send({"type": "http.response.body", "body": text.encode()})


def mirror_urls(url: str, n: int) -> list[str]:
    """The engine's mirrors' addresses, beside its own (unix:run/engine.sock →
    unix:run/engine-mirror-0.sock...)."""
    if n <= 0 or not url.startswith("unix:"):
        return []
    path = url[len("unix:") :]
    stem, dot, suffix = path.rpartition(".")
    base = stem if dot else path
    return [f"unix:{base}-mirror-{i}{dot}{suffix if dot else ''}" for i in range(n)]


class EngineProxy:
    """In a worker: the engine's requests go to the engine, the rest to the application.

    With mirrors (NEST_ENGINE_MIRRORS=N: copies of the engine's state that replay its steps), a
    visitor's reading requests (GET, their live stream) go to their mirror (by who they are: the
    same one each time), their writes to the engine itself; a mirror that does not answer: the
    engine answers. The engine says the step it stood at (x-nest-seq); a mirror asked next
    answers once it stands there too, so a write just made shows."""

    def __init__(self, app: ASGIApp, *, nest: Any, url: str):
        self.app, self.nest, self.url = app, nest, url
        self.secret = token(nest.secret)
        self._paths: list[str] | None = None
        self._admin: list[str] = []
        self._asked: set[str] = set()  # the addresses other modules gave the engine (host.by_engine)
        self._home: set[str] = set()  # the admin panel's home: the engine's (its worlds at a glance)
        self._units: set[str] = set()
        self._client: Any = None
        try:
            n = int(os.environ.get("NEST_ENGINE_MIRRORS", "0") or 0)
        except ValueError:
            n = 0
        self.mirrors = mirror_urls(url, n)
        self._mirror_clients: dict[str, Any] = {}
        self._down: dict[str, float] = {}  # a mirror that did not answer: left alone a few seconds
        self._seq = 0

    def _mine(self, scope: Scope) -> bool:
        if self._paths is None:
            self._paths, self._units = engine_paths(self.nest), engine_units(self.nest.plan)
            self._admin = [p.base for p in self.nest.admin_pages if p.module in self._units and p.base]
            self._asked = set(self.nest.engine_asks) if self._units else set()
            root = self.nest.admin_root
            if root and self._units:  # the panel's home: its overview counts the engine's worlds, which only it holds
                self._home = {root, root + "/"}
        path = scope["path"]
        if path in self._home:
            return True
        if self._asked and scope["method"] not in ("GET", "HEAD") and self._plain_path(path) in self._asked:
            return True
        if path == "/_nest/events":
            query = scope.get("query_string", b"").decode("latin-1")
            for key, name in parse_qsl(query):
                topic = self.nest.broker.find(name) if key == "topic" else None
                if topic is not None and topic.owner in self._units:
                    return True
            return False
        return any(path == p or path.startswith(p + "/") for p in self._paths)

    def _plain_path(self, path: str) -> str:
        """The address without its language (/en/account/data -> /account/data)."""
        first, _, rest = path.lstrip("/").partition("/")
        return f"/{rest}" if rest and first in self.nest.site_languages else path

    def _mirror_for(self, scope: Scope, who: str | None) -> str | None:
        """The visitor's mirror for a reading request (None: the engine itself)."""
        if not self.mirrors or not who or scope["method"] not in ("GET", "HEAD"):
            return None
        path = scope["path"]
        if path in self._home or any(path == a or path.startswith(a + "/") for a in self._admin):
            return None  # the game master's pages, the panel's home: the engine's own state, as it stands
        url = self.mirrors[int(hashlib.sha1(who.encode()).hexdigest(), 16) % len(self.mirrors)]
        if time.monotonic() < self._down.get(url, 0.0):
            return None
        return url

    def _http(self, url: str | None = None) -> Any:
        if url is not None and url != self.url:
            client = self._mirror_clients.get(url)
            if client is None:
                import httpx  # noqa: PLC0415

                timeout = httpx.Timeout(30.0, read=None)
                limits = httpx.Limits(max_connections=None, max_keepalive_connections=200, keepalive_expiry=IDLE)
                transport = httpx.AsyncHTTPTransport(uds=url[len("unix:") :], limits=limits)
                client = self._mirror_clients[url] = httpx.AsyncClient(
                    transport=transport, base_url="http://engine", timeout=timeout
                )
            return client
        if self._client is None:
            import httpx  # noqa: PLC0415 - only a worker with an engine needs it

            timeout = httpx.Timeout(30.0, read=None)  # an event stream reads for hours
            # no cap on connections to the engine: each visitor's event stream holds one for as
            # long as the page is open, and httpx's default (100 a client) ran out at ~250 players
            # (three workers), every other request then waiting for a free one (load test 2026-12-04)
            limits = httpx.Limits(max_connections=None, max_keepalive_connections=200, keepalive_expiry=IDLE)
            if self.url.startswith("unix:"):
                transport = httpx.AsyncHTTPTransport(uds=self.url[len("unix:") :], limits=limits)
                self._client = httpx.AsyncClient(
                    transport=transport, base_url="http://engine", timeout=timeout
                )
            else:
                self._client = httpx.AsyncClient(base_url=self.url, timeout=timeout, limits=limits)
        return self._client

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._mine(scope):
            await self.app(scope, receive, send)
            return
        await self._forward(scope, receive, send)

    async def _forward(self, scope: Scope, receive: Receive, send: Send) -> None:
        import httpx  # noqa: PLC0415

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            if len(body) > MAX_BODY:
                await _plain(send, 413, "Too large.")
                return
            if not message.get("more_body"):
                break
        headers = [
            (k, v)
            for k, v in scope["headers"]
            if k.lower() not in HOP_BY_HOP and k.lower() not in INTERNAL
        ]
        client = scope.get("client")
        headers += [
            (TOKEN, self.secret.encode()),
            (CLIENT, (client[0] if client else "").encode("latin-1")),
            (SCHEME, scope.get("scheme", "http").encode()),
        ]
        vouch = self.nest.lookup("auth.vouch", None)
        who: str | None = None
        if vouch is not None:  # who the visitor is, found here (on this worker's core), said with the token
            try:
                who = await vouch(scope)
            except Exception:  # noqa: BLE001 - not vouched: the engine reads the session itself
                log.warning("the visitor could not be vouched for", exc_info=True)
            else:
                headers.append((USER, (who or "").encode("utf-8")))
        target = scope.get("raw_path") or scope["path"].encode()
        if scope.get("query_string"):
            target += b"?" + scope["query_string"]
        mirror = self._mirror_for(scope, who)
        response = None
        if mirror is not None:  # the visitor's mirror, once it stands at the step last seen here
            try:
                request = self._http(mirror).build_request(
                    scope["method"], target.decode("latin-1"),
                    headers=[*headers, (AFTER, str(self._seq).encode())], content=bytes(body),
                )
                response = await self._http(mirror).send(request, stream=True)
            except httpx.TransportError:
                self._down[mirror] = time.monotonic() + 5.0  # the engine answers meanwhile
                response = None
        if response is None:
            http = self._http()
            request = http.build_request(
                scope["method"], target.decode("latin-1"), headers=headers, content=bytes(body)
            )
            try:
                response = await http.send(request, stream=True)
            except httpx.TransportError as e:
                log.warning("the engine did not answer %s %s (%s)", scope["method"], scope["path"], type(e).__name__)
                await _plain(
                    send, 503, "The game is starting; try again in a moment.", [(b"retry-after", b"5")]
                )
                return
            step = response.headers.get(SEQ.decode())
            if step and step.isdigit() and int(step) > self._seq:
                self._seq = int(step)
        try:
            await send(
                {
                    "type": "http.response.start",
                    "status": response.status_code,
                    "headers": [
                        (k.lower(), v)
                        for k, v in response.headers.raw
                        if k.lower() not in HOP_BY_HOP
                    ],
                }
            )
            await self._stream(response, receive, send)
        finally:
            await response.aclose()

    async def _stream(self, response: Any, receive: Receive, send: Send) -> None:
        """The engine's answer as it comes, until it ends or the visitor leaves."""

        async def pump() -> None:
            async for chunk in response.aiter_raw():
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})

        async def gone() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        tasks = [asyncio.ensure_future(pump()), asyncio.ensure_future(gone())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        error = results[0]
        if isinstance(error, Exception) and not isinstance(
            error, (OSError, asyncio.CancelledError)
        ):
            log.warning("the engine's answer broke off: %s", error)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()


class EngineGate:
    """In the engine: only a worker's requests, with the visitor's address and scheme."""

    def __init__(self, app: ASGIApp, *, secret: str, nest: Any = None):
        self.app, self.secret, self.nest = app, token(secret), nest

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] not in OPEN_PATHS:
            if not hmac.compare_digest(_header(scope, TOKEN), self.secret):
                await _plain(send, 403, "The engine answers its workers only.")
                return
            client = _header(scope, CLIENT)
            scope["client"] = (client, 0) if client else None
            scope["scheme"] = _header(scope, SCHEME) or scope.get("scheme", "http")
            if any(k == USER for k, _ in scope["headers"]):  # the worker vouched for the visitor (or for no one)
                scope["nest.vouched"] = next(v for k, v in scope["headers"] if k == USER).decode("utf-8")
            after = _header(scope, AFTER)
            scope["headers"] = [(k, v) for k, v in scope["headers"] if k not in INTERNAL]
            if after.isdigit() and int(after) > 0:  # a mirror: the write just made, shown first
                reached = self.nest.lookup("engine.reached", None) if self.nest is not None else None
                if reached is not None:
                    await reached(int(after))

        seq_of = self.nest.lookup("engine.seq", None) if self.nest is not None else None

        async def marked(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                extra = [(SERVED_BY, b"engine")]
                if seq_of is not None:
                    step = seq_of()
                    if step:
                        extra.append((SEQ, str(step).encode()))
                message["headers"] = [*message["headers"], *extra]
            await send(message)

        await self.app(scope, receive, marked)
