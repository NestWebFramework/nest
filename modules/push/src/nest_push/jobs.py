"""The push module's scheduled work: sending what is due (every 30 seconds), tidying (daily)."""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select

from nest_push import store, webpush
from nest_push.models import Job, Subscription

log = logging.getLogger("nest.push")

BATCH = 200
TRIES = 5
WORKERS = 8  # sent at once: one address that does not answer holds up no other
BUDGET = 20.0  # seconds a run goes on starting to send; the rest, at the next (30 seconds on)


def contact(host: Any) -> str:
    value = str(host.settings.get("contact") or "").strip()
    if value.startswith(("mailto:", "https://")):
        return value
    site = str(getattr(host, "site_url", "") or "").strip()
    return site if site.startswith("https://") else "https://nest-framework.org"


def send(ctx: Any, post: Any = None) -> str:
    """Sends what is due. Before each, the module that scheduled it may look again (its
    recheck lookup, given the job's data): {"due": later} moves it, {"message": ...}
    changes what it says, {"drop": True} forgets it; no answer, it goes as scheduled.

    An address that does not answer is tried once a run; after TRIES it is forgotten, if its
    push service answered for others (else the service, or this server's network, is what is
    down: only the notification goes, and the browsers stay subscribed)."""
    host = ctx.host
    db = host.bound("nest.db")
    key = store.key_of(host)
    vkey = webpush.keys(host.workspace)
    who = contact(host)
    sent = moved = dropped = failed = 0
    with db.session() as s:
        due = list(
            s.execute(
                select(Job, Subscription.sealed)
                .join(Subscription, Subscription.id == Job.subscription_id)
                .where(Job.due <= store.now())
                .order_by(Job.due)
                .limit(BATCH)
            )
        )
        s.expunge_all()

    def post_one(one: tuple[Any, dict, dict, int]) -> int:
        _job, sub, message, ttl = one
        try:
            return webpush.send(vkey, sub, message, who, ttl=ttl, post=post)
        except ValueError:  # keys no message can be sealed with: it can never be told anything
            return 410
        except Exception:  # noqa: BLE001 - one message's failure is not the others'
            log.exception("a notification could not be sent")
            return 0

    silent: set[int] = set()  # the addresses that did not answer in this run
    answered: set[str] = set()  # the push services that answered
    lost: dict[int, str] = {}  # addresses never answering: their push service
    until = time.monotonic() + BUDGET
    with ThreadPoolExecutor(WORKERS, thread_name_prefix="nest-push") as pool:
        for at in range(0, len(due), WORKERS):
            if time.monotonic() > until:
                break
            ready = []
            for job, sealed_sub in due[at : at + WORKERS]:
                if job.subscription_id in silent:
                    _retry(db, job.id)
                    failed += 1
                    continue
                inside = store.unseal(key, job.sealed) or {}
                message, data = inside.get("message") or {}, inside.get("data") or {}
                if job.recheck:
                    try:
                        answer = host.lookup(
                            job.recheck, {"ref": job.ref, "data": data, "message": message}
                        )
                    except Exception:  # noqa: BLE001 - its module failed: sent as scheduled
                        answer = None
                    if isinstance(answer, dict):
                        if answer.get("drop"):
                            _forget(db, job.id)
                            dropped += 1
                            continue
                        later = answer.get("due")
                        if isinstance(later, datetime) and store.utc(
                            later
                        ) > store.now() + timedelta(seconds=20):
                            _move(db, key, job.id, later, answer.get("data", data), message)
                            moved += 1
                            continue
                        message = answer.get("message") or message
                sub = store.unseal(key, sealed_sub)
                if not sub:
                    _forget(db, job.id)
                    continue
                ready.append((job, sub, message, int(data.get("ttl", 1800))))
            for (job, sub, _message, _ttl), status in zip(
                ready, pool.map(post_one, ready), strict=True
            ):
                if status:
                    answered.add(store.service_of(sub["endpoint"]))
                if status in (200, 201, 202):
                    _forget(db, job.id)
                    sent += 1
                elif status in (404, 410):  # the browser's address is gone: all of it
                    _unsubscribe(db, job.subscription_id)
                    failed += 1
                else:
                    if not status:
                        silent.add(job.subscription_id)
                    if _retry(db, job.id) and not status:
                        lost[job.subscription_id] = store.service_of(sub["endpoint"])
                    failed += 1
    for subscription_id, service in lost.items():
        if service in answered:
            _unsubscribe(db, subscription_id)
    return f"{sent} sent, {moved} moved, {dropped} dropped, {failed} failed"


def _unsubscribe(db: Any, subscription_id: int) -> None:
    with db.session() as s, s.begin():
        s.execute(delete(Subscription).where(Subscription.id == subscription_id))


def _forget(db: Any, job_id: int) -> None:
    with db.session() as s, s.begin():
        s.execute(delete(Job).where(Job.id == job_id))


def _move(db: Any, key: bytes, job_id: int, due: datetime, data: dict, message: dict) -> None:
    with db.session() as s, s.begin():
        row = s.get(Job, job_id)
        if row is not None:
            row.due = store.utc(due)
            row.sealed = store.seal(key, {"message": message, "data": data})


def _retry(db: Any, job_id: int) -> bool:
    """A notification tried again a few minutes on; True when that was its last try."""
    with db.session() as s, s.begin():
        row = s.get(Job, job_id)
        if row is None:
            return False
        row.tries += 1
        if row.tries >= TRIES:
            s.delete(row)
            return True
        row.due = datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=row.tries)
        return False


def tidy(ctx: Any) -> str:
    late, gone = store.tidy(
        ctx.host.bound("nest.db"), int(ctx.host.settings.get("forget_days") or 30)
    )
    return f"{late} overdue notifications and {gone} unused addresses deleted"
