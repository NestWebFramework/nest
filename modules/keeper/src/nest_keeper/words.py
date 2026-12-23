"""What the keeper's code says in plain English (a refusal, a server that does not answer), in the
reader's language: such a text is kept as it was said, and turned when it is shown.

    phrases = Phrases(PATTERNS, "keeper")
    phrases.told(request, "no answer: timed out")  ->  "niciun răspuns: n-a răspuns la timp"

Each text the code says is one of the patterns; its translation is the pattern's, in the module's
locales. A pattern's parts are turned the same way (a reason inside a refusal). What is not known
(a server's own output) stays as it is.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from functools import cached_property
from typing import Any

from markupsafe import Markup, escape

from nest import translator


LONG = 600  # a text longer than this is a server's own output: left as it is


class Phrases:
    def __init__(self, patterns: Iterable[str], package: str) -> None:
        self.patterns = tuple(patterns)
        self.package = package

    @cached_property
    def _shapes(self) -> tuple[tuple[str, re.Pattern[str]], ...]:
        out = []
        for p in self.patterns:
            parts = re.split(r"\{(\w+)\}", p)
            text = "".join(re.escape(x) if i % 2 == 0 else f"(?P<{x}>.*?)" for i, x in enumerate(parts))
            out.append((sum(len(x) for x in parts[::2]), p, re.compile(text, re.DOTALL)))
        out.sort(key=lambda x: -x[0])  # the most said in words first: "the world does not answer" before "{name} does not answer"
        return tuple((p, shape) for _n, p, shape in out)

    def say(self, _: Callable[..., str], text: Any, depth: int = 0) -> str:
        """``text`` in the language ``_`` speaks."""
        text = str(text or "").strip()
        if not text or depth > 4 or len(text) > LONG:
            return text
        for pattern, shape in self._shapes:
            m = shape.fullmatch(text)
            if m:
                return _(pattern, **{k: self.say(_, v, depth + 1) for k, v in m.groupdict().items()})
        for between in ("; ", ", "):  # several said together
            parts = text.split(between)
            if len(parts) > 1:
                turned = [self.say(_, x, depth + 1) for x in parts]
                if turned != parts:
                    return between.join(turned)
        turned_ = _(text) if len(text) < 300 else text
        if turned_ == text and ": " in text:  # a text turned when it was kept, its reason as the code said it
            head, _sep, why = text.partition(": ")
            turned_ = f"{head}: {self.say(_, why, depth + 1)}"
        return turned_

    def told(self, request: Any, text: Any) -> str:
        return self.say(translator(request).scoped(self.package)[0], text)


def tell(text: str, **parts: Any) -> Markup:
    """A translated text with markup among its parts (a time): {t} takes it as it is, all else escaped."""
    return escape(text).format(**parts)


# what a server's nest-host refuses with (deploy/site/nest-host), as its answer carries it
HELPER = (
    "HTTP {code}: {why}",  # the reason alone: its number says nothing more
    "{site} has a job running",
    "a job is running: try again when it ends",
    "{repo} is busy",
    "{repo} is being pulled already",
    "'{action}' is not allowed here (ALLOW: {list})",
    "no site '{name}' here",
    "no such job",
    "no archive '{name}'",
    "no archive '{name}' in {folder}",
    "the newest archive stays: a site keeps at least one backup",
    "{site} runs an image built from its sources",
    "{site} exists already",
    "a site into itself?",
    "this server has no database server (db.conf)",
    "a valid token is needed",
    "too many bad tokens; wait a minute",
    "set KEEPER_URL in host.conf to restore the keeper's copies",
    "the packet did not go: {why}",
)

# what this keeper's own code says (sites.py, host.py, copies.py, groups.py)
PATTERNS = (
    *HELPER,
    "no answer", "timed out", "The read operation timed out", "no answer: {why}", "<urlopen error {why}>",
    "[Errno 111] Connection refused", "[Errno 113] No route to host", "[Errno 104] Connection reset by peer",
    "[Errno -2] Name or service not known", "[Errno -3] Temporary failure in name resolution",
    "Remote end closed connection without response", "it has not answered in time",
    "asleep (its server sleeps when idle)", "it answers, but not as an agent",
    "no readable token: give it again in the site's settings", "no readable token", "no readable token for this site",
    "its token cannot be read: give it again", "no action '{name}'", "no such site", "no such server", "no such group",
    "address", "checked address", "helper's address",
    # a site's form
    "a site needs a name, of at most 120 characters", "{what}: an http(s) address is needed",
    "{what}: no user, query or fragment in the address", "{what}: at most 300 characters",
    "agent: https is needed (the token would cross the network in clear)",
    "the agent's token starts with na_ (nest agent token APP)", "a new agent address needs its token given again",
    "the name on the server is nest-site's: lowercase letters, digits, dashes",
    # a server's form
    "a server needs a name, of at most 120 characters", "the helper's token starts with nh_ (nest-host token)",
    "the helper's token is needed (nest-host token, on that server)", "a new address needs the helper's token given again",
    "host_url: plain http only on this machine or a private network (the Docker bridge)",
    "Cloudflare Access: the client ID is letters, digits, dots, dashes",
    "Cloudflare Access: both the client ID and its secret, or neither", "Cloudflare Access: its client secret is needed too",
    "a Cloudflare tunnel's id is a UUID (Zero Trust, Networks, Tunnels)",
    "a server cannot wake itself: choose another on its network", "no such server to wake it",
    "its name in that server's WAKE (ai-box): letters, digits, dashes",
    # its helper
    "no host helper for this site (its server, its name there)", "the host helper did not start it", "not started",
    "this server does not sleep: nothing to wake", "the server that wakes it has no readable token",
    "it sleeps, and waking it failed: {why}", "it was woken but did not answer in {n} s",
    "the keeper has no copy of the scripts", "an older nest-host: update it by hand once", "not woken", "not updated",
    # backups
    "choose an archive", "the keeper has no such copy", "type the site's name on the server to confirm", "not deleted",
    "no server's helper for it", "the keeper keeps no copies (backup_dir), or this is a web check", "failed: {why}",
    "longer than it was said to be", "its SHA-256 is not the one it was said to have",
    # groups
    "a group needs a name, of at most 80 characters", "no such group to put it in",
    "a group cannot go inside itself or one of its own groups", "its place is a number", "a token needs a name, of at most 120 characters",
)
phrases = Phrases(PATTERNS, "keeper")
told = phrases.told
