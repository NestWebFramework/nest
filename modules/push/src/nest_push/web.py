"""The push module over HTTP (scripts send JSON, with the page's CSRF token as a header):

    GET  <route>/cheie        the site's public key, for PushManager.subscribe()
    POST <route>/abonare      a browser's subscription (PushSubscription.toJSON())
    POST <route>/dezabonare   {endpoint}: forget it, and all that waits for it
    POST <route>/alerte       {endpoint}: what waits for it
    POST <route>/anulare      {endpoint, ref}: forget one
The endpoint travels in the body, never in an address (it would land in logs).
"""

from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from nest_db import Database

from nest import bound, translator
from nest.host import module_state
from nest_push import store, webpush

router = APIRouter()
# an address: when it subscribed new browsers (this worker, the last hour)
_new: dict[str, list[float]] = {}
_new_lock = threading.Lock()


def _too_many(request: Request, most: int) -> bool:
    """Whether this address subscribed ``most`` new browsers in the last hour (0: no limit);
    counted when not."""
    if most <= 0:
        return False
    who = request.client.host if request.client else "-"
    now = time.monotonic()
    with _new_lock:
        for k in [k for k, v in _new.items() if now - v[-1] > 3600]:
            del _new[k]
        hits = [t for t in _new.get(who, []) if now - t <= 3600]
        if len(hits) >= most:
            return True
        _new[who] = [*hits, now]
    return False


def _host(request: Request) -> Any:
    return module_state(request, "push")["host"]


async def _body(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(400) from None
    if not isinstance(data, dict):
        raise HTTPException(400)
    return data


@router.get("/cheie")
def public_key(request: Request):
    return JSONResponse(
        {"key": webpush.public(webpush.keys(_host(request).workspace))},
        headers={"cache-control": "public, max-age=3600"},
    )


@router.post("/abonare")
async def subscribe(request: Request, db: Database = bound(Database)):
    sub = store.valid(await _body(request))
    if sub is None:
        raise HTTPException(400, "not a push subscription of a known push service")
    host = _host(request)
    # one known already renews its keys as often as it likes: only new ones are counted
    if store.find(db, sub["endpoint"]) is None and _too_many(
        request, int(host.settings.get("new_per_hour") or 0)
    ):
        raise HTTPException(
            429, translator(request)("Too many devices were added from here; try again in an hour.")
        )
    store.subscribe(db, store.key_of(host), sub)
    return JSONResponse({"ok": True}, headers={"cache-control": "no-store"})


@router.post("/dezabonare")
async def unsubscribe(request: Request, db: Database = bound(Database)):
    store.unsubscribe(db, str((await _body(request)).get("endpoint") or ""))
    return JSONResponse({"ok": True}, headers={"cache-control": "no-store"})


@router.post("/alerte")
async def waiting(request: Request, db: Database = bound(Database)):
    endpoint = str((await _body(request)).get("endpoint") or "")
    items = store.waiting(db, store.key_of(_host(request)), endpoint)
    return JSONResponse(
        {
            "alerts": [
                {
                    "ref": x["ref"],
                    "due": x["due"].isoformat(),
                    "title": (x.get("message") or {}).get("title", ""),
                    "body": (x.get("message") or {}).get("body", ""),
                    "data": x.get("data") or {},
                }
                for x in items
            ]
        },
        headers={"cache-control": "no-store"},
    )


@router.post("/anulare")
async def cancel(request: Request, db: Database = bound(Database)):
    data = await _body(request)
    done = store.cancel(db, str(data.get("endpoint") or ""), str(data.get("ref") or ""))
    return JSONResponse({"ok": done}, headers={"cache-control": "no-store"})
