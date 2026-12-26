"""The team's uploaded HTML, the one thing here that could act as the site if it were served as a page of it.

It is somebody's file with scripts of its own, so it is never put in a page: it is an answer by itself, shown in a frame, and the
answer's own headers close it, however it is opened (the frame's ``sandbox`` attribute only says the same again):

* ``sandbox allow-scripts``, without allow-same-origin: an origin of nobody's. It reads no cookie, no storage and nothing of the
  site's pages; it opens no window, sends no form, asks nothing with a dialog, saves no file and cannot take the page around it elsewhere.
* ``default-src 'none'``: its styles, scripts, pictures and fonts are those inside it; it can ask no address for anything.
* ``frame-ancestors 'self'``: only a page of this site shows it. It could send its own frame to another address: the page's
  policy stops that (``frame-src 'self'``, which these pages say themselves, whatever else the site lets its pages frame). Opened by itself there is no such page, so there it is not shown at all: the
  browser is sent to the proposal (``Sec-Fetch-Dest``).
* never kept by a cache, read as what it is said to be, telling no address where it was opened from.

No browser has yet a rule of a page's policy for WebRTC, which asks any address over UDP whatever ``connect-src`` says. So the file
begins with a few lines of ours (``QUIET``) that take it away, and the frames where another would be found. A file made on
purpose to get around them could still learn a reader's network address, never anything of the site: the team alone puts files in."""

from __future__ import annotations

import re
from typing import Any

from fastapi.responses import Response

POLICY = "; ".join((
    "sandbox allow-scripts", "default-src 'none'", "script-src 'unsafe-inline'", "style-src 'unsafe-inline'", "img-src data:", "font-src data:",
    "media-src data:", "connect-src 'none'", "frame-src 'none'", "worker-src 'none'", "object-src 'none'", "form-action 'none'", "base-uri 'none'",
    "frame-ancestors 'self'",
))  # fmt: skip
HEADERS = {
    "content-security-policy": POLICY,
    "x-frame-options": "SAMEORIGIN",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cache-control": "private, no-store",
    "cross-origin-resource-policy": "same-origin",
    "x-dns-prefetch-control": "off",
    "x-robots-tag": "noindex",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), fullscreen=(), payment=(), usb=(), clipboard-read=(), clipboard-write=()",
}

QUIET = (
    '<script>(()=>{for(const k of["RTCPeerConnection","webkitRTCPeerConnection","mozRTCPeerConnection","RTCIceTransport","RTCIceGatherer"])'
    "try{Object.defineProperty(window,k,{value:undefined})}catch{}"
    'try{Object.defineProperty(Element.prototype,"attachShadow",{value:undefined})}catch{}'
    "new MutationObserver(l=>{for(const m of l)for(const n of m.addedNodes)if(n.nodeType==1)"
    'for(const f of[n,...n.querySelectorAll("iframe,frame,object,embed")])/^(iframe|frame|object|embed)$/i.test(f.localName)&&f.remove()})'
    ".observe(document,{childList:true,subtree:true})})()</script>"
)
_START = re.compile(r"\s*(?:<!--(?:(?!-->).)*-->\s*)*<!doctype[^>]*>", re.I | re.S)  # (before it, a page is drawn as those of old)


class NotADocument(ValueError):
    def __init__(self, message: str, **params: object):
        self.message, self.params = message, params
        super().__init__(message.format(**params))


def read(data: bytes, most_kb: int) -> str:
    """An uploaded file as text: UTF-8, HTML by the look of it, not larger than may be."""
    if len(data) > most_kb * 1024:
        raise NotADocument("The file has at most {n} KB.", n=most_kb)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise NotADocument("The file is not text in UTF-8.") from None
    if "\0" in text or "<" not in text or ">" not in text:
        raise NotADocument("That is not an HTML file.")
    return text


def in_a_frame(request: Any) -> bool:
    """Whether the browser asks for it to show in a frame (one too old to say is believed: the answer is closed all the same)."""
    return request.headers.get("sec-fetch-dest", "iframe") in ("iframe", "frame")


def answer(body: str) -> Response:
    at = m.end() if (m := _START.match(body)) else 0
    rest = re.sub("shadowrootmode", "data-mode", body[at:], flags=re.I)  # (a tree the lines above would not see into)
    return Response(f"{body[:at]}{QUIET}{rest}".encode(), media_type="text/html; charset=utf-8", headers=HEADERS)
