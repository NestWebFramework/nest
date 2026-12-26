"""What is new in a product: told by the application itself, read by every site that shows it
(see module.yml and the README).

In a template: ``releases.latest(3)``, ``releases.latest(3, "My Game")``, ``releases.all("my-game")``,
``releases.names()``, ``releases.page``, ``releases.feed``, and the partial ``releases/_list.html``
(with ``shown``). In Python, the same from ``of(request)``; outside a request, from the lookup
``releases.of`` (a language → Releases).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from nest import ModuleHost
from nest_releases import form
from nest_releases.view import Picture, Release, Releases

__all__ = ["Picture", "Release", "Releases", "of", "setup"]

LOOK = 2.0  # seconds between two looks at whether it is time to read


def of(request: Any) -> Releases:
    """The releases, in the language of the request."""
    from nest.host import module_state  # noqa: PLC0415

    return module_state(request, "releases")["of"](request)


def setup(host: ModuleHost) -> None:
    from nest.i18n import translator  # noqa: PLC0415
    from nest_releases import web  # noqa: PLC0415
    from nest_releases.own import Own  # noqa: PLC0415
    from nest_releases.reader import Reader, sources  # noqa: PLC0415
    from nest_releases.view import News  # noqa: PLC0415

    get = host.settings.get

    def listed() -> list[Any]:
        return sources(str(get("sources") or ""))[0]

    def origins() -> set[tuple[str, str, int]]:
        given = str(get("picture_origins") or "").replace("\n", ";").split(";")
        return {form.origin(o.strip()) for o in given if form.web(o.strip())}

    def problems(values: dict[str, Any]) -> list[str]:
        t = host.translator()
        wrong = [t.gettext(words, **params) for words, params in sources(str(values.get("sources") or ""))[1]]
        address = str(values.get("address") or "")
        if address and not form.web(address):
            wrong.append(t.gettext("'{text}' is not a web address.", text=address[:80]))
        return wrong

    host.check_settings(problems)
    for words, params in sources(str(get("sources") or ""))[1]:  # the site starts all the same
        host.log.warning("sources: %s", words.format(**params))

    file, folder = str(get("file")), str(get("pictures"))
    module, colon, inside = folder.partition(":")
    where = host.app_root / folder
    if colon:  # in a module's static files
        found = next((m for m in host.packages() if m.name == module), None)
        static = found.folder(found.static, "static") if found else None
        where = static / inside if static else None
        if where is None:
            host.log.warning("pictures: the application has no module '%s' with static files", module)
    own = Own(host.app_root / file, where, language=host.default_language, log=host.log,
              wanted=file != "releases.yml" or not listed())
    reader = Reader(
        host.workspace / "data" / "releases", version=host.version, language=host.default_language, listed=listed,
        origins=origins, private=lambda: bool(get("private_networks")), log=host.log,
    )
    news = News(own, reader, listed=listed, name=lambda: form.line(str(get("name") or host.app_title), form.NAME_MAX),
                last=lambda: get("own") == "last")
    own.read()  # what does not hold in the file is said at the start

    base = "" if host.route in (None, "/") else host.route.rstrip("/")
    page = f"{base}/" if host.route is not None else None
    feed = "/releases.json" if get("publish") else None

    def in_language(locale: str | None = None) -> Releases:
        return Releases(news, str(locale or host.default_language), host.default_language, page=page, feed=feed)

    host.state.update(
        base=base, news=news, feed=feed, every=host.live("every_minutes", int),
        of=lambda request: in_language(translator(request).locale),
        address=host.live("address", lambda v: str(v or "").rstrip("/")),
        wrong=lambda: sources(str(get("sources") or ""))[1],
    )
    if feed:
        host.serve_at_root(web.feed)
    host.serve_at_root(web.pictures)
    if host.route is not None:
        host.mount(web.router)
    host.admin(web.admin)

    @host.context
    def _releases(request: Any) -> dict[str, Any]:
        return {"releases": host.state["of"](request)}

    @host.shortcode("releases")
    def _shortcode(attrs: dict[str, str], ctx: Any) -> str:
        request = getattr(ctx, "request", ctx)
        if request is None:
            return ""
        count = attrs.get("count", "")
        shown = of(request).latest(min(int(count), 50) if count.isdigit() else 3, attrs.get("name", ""))
        nest = request.app.state.nest
        template = nest.templates.get_template("releases/_list.html")
        return template.render(**nest.template_context(request), shown=shown)

    host.answer("releases.of", in_language)
    host.answer("audit.acts", lambda _key=None: {"releases.read": "Releases read now"})
    host.on_shutdown(reader.stopping.set)

    @host.background(single=True)
    async def read_sources() -> None:
        """At the start, then every few minutes; at once when it is asked, or the sources change."""
        reader.stopping.clear()
        at, known = 0.0, None
        while True:
            try:
                now, wanted = time.monotonic(), (listed(), origins())
                if known is None:  # a worker made again, not the site: read a moment ago, so not now
                    ago = time.time() - min((reader.held(s).tried for s in wanted[0]), default=0.0)
                    known, at = (wanted, now - ago) if 0 <= ago < 60 else (None, 0.0)
                due = wanted != known or now - at >= 60 * max(1, int(get("every_minutes") or 10))
                if reader.asked(take=True) or due:
                    at, known = now, wanted
                    if wanted[0] or reader.folder.exists():
                        threads = reader.begin()
                        while any(t.is_alive() for t in threads):
                            await asyncio.sleep(0.2)
                        await asyncio.to_thread(reader.tidy)
            except Exception:  # a full disk, say: what is kept is shown, and the next round tries again
                host.log.exception("the sources could not be read")
                await asyncio.sleep(60)
            await asyncio.sleep(LOOK)
