"""The ``nest.ai`` interface: a job for a model, sent now, its result fetched later.

Kinds, and what their ``input`` and ``output`` hold:

- ``chat``: input ``{"messages": [{"role", "content"}], "system"?, "options"?}``,
  output ``{"text"}``;
- ``describe``: input ``{"image": base64, "prompt"}``, output ``{"text"}``;
- ``embed``: input ``{"texts": [...]}``, output ``{"vectors": [[...]]}``;
- ``image``: input ``{"workflow", "fields"}``, output ``{"images": [{"key"|"data", ...}]}``;
- ``train``: input as the provider says, output as the run says.

Calls block (a provider may reach a box on the network, and wake it first), so a handler
that uses them runs in a thread; a page never waits for a model: it sends a job, and
shows its result when it is done. The helpers below (``chat``, ``describe_image``,
``embed``, ``image``) send and wait, for tools and command lines only.
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

__all__ = ["AI", "KINDS", "STATUSES", "AIError", "Job", "chat", "describe_image", "embed", "image", "wait"]

KINDS = ("chat", "describe", "embed", "image", "train")
STATUSES = ("queued", "running", "done", "failed", "cancelled")


class AIError(RuntimeError):
    """A job not sent, or not done: the provider's words."""


@dataclass(frozen=True)
class Job:
    id: str
    kind: str
    status: str
    model: str = ""
    output: dict = field(default_factory=dict)
    error: str = ""
    tag: str = ""
    created: str = ""
    finished: str = ""

    @property
    def over(self) -> bool:
        return self.status in ("done", "failed", "cancelled")


@runtime_checkable
class AI(Protocol):
    def submit(
        self, kind: str, input: dict, *, model: str = "", tag: str = "", priority: int = 0
    ) -> Job:
        """A job queued (the box woken first, if it sleeps)."""
        ...

    def job(self, job_id: str) -> Job: ...

    def jobs(self, *, tag: str = "", status: str = "", limit: int = 50) -> list[Job]: ...

    def cancel(self, job_id: str) -> Job: ...

    def models(self) -> list[dict]:
        """What the provider can run: {"name", "kinds": [...], ...}."""
        ...

    def status(self) -> dict:
        """{"ready": bool, "queue": n, ...}; ready False when its box sleeps."""
        ...


def wait(ai: AI, job: Job, timeout: float = 900, every: float = 1.0) -> Job:
    """The job, once it is over (AIError when it failed, or after ``timeout`` seconds)."""
    deadline = time.monotonic() + timeout
    while not job.over:
        if time.monotonic() > deadline:
            raise AIError(f"job {job.id} not done after {timeout:.0f} s")
        time.sleep(every)
        job = ai.job(job.id)
    if job.status != "done":
        raise AIError(job.error or f"job {job.id} {job.status}")
    return job


def chat(
    ai: AI,
    prompt: str | list[dict],
    *,
    system: str = "",
    model: str = "",
    options: dict | None = None,
    tag: str = "",
    timeout: float = 900,
) -> str:
    """A model's answer to a prompt (or to a conversation's messages)."""
    messages = [{"role": "user", "content": prompt}] if isinstance(prompt, str) else prompt
    payload: dict[str, Any] = {"messages": messages}
    if system:
        payload["system"] = system
    if options:
        payload["options"] = options
    done = wait(ai, ai.submit("chat", payload, model=model, tag=tag), timeout)
    return str(done.output.get("text", ""))


def describe_image(
    ai: AI, data: bytes, prompt: str, *, model: str = "", tag: str = "", timeout: float = 900
) -> str:
    """What a model sees in a picture, asked in ``prompt``."""
    payload = {"image": base64.b64encode(data).decode(), "prompt": prompt}
    done = wait(ai, ai.submit("describe", payload, model=model, tag=tag), timeout)
    return str(done.output.get("text", ""))


def embed(
    ai: AI, texts: list[str], *, model: str = "", tag: str = "", timeout: float = 900
) -> list[list[float]]:
    """A vector for each text, in order."""
    done = wait(ai, ai.submit("embed", {"texts": list(texts)}, model=model, tag=tag), timeout)
    return [list(map(float, v)) for v in done.output.get("vectors", [])]


def image(
    ai: AI, workflow: str, fields: dict, *, tag: str = "", timeout: float = 1800
) -> list[dict]:
    """Pictures made by a workflow the provider knows, with these fields filled."""
    done = wait(ai, ai.submit("image", {"workflow": workflow, "fields": fields}, tag=tag), timeout)
    return list(done.output.get("images", []))
