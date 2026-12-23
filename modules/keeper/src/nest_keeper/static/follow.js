/* follow.js — a part of the page kept current while something goes on. [data-follow="address"] is
   asked again every two seconds ([data-every="seconds"]: as seldom as that) and put in the place of the
   old one, until one comes without it (the thing ended). Slower when the keeper does not answer, still
   while the tab is hidden, and while someone writes or has a question open in it. Its clocks run
   by themselves meanwhile: [data-left="seconds"] counts down, [data-took="seconds"] up.
   Without script the page loads itself again (its <noscript>). No library. */
(function () {
  "use strict";
  var pause = 0, timer = null, began = Date.now();

  function clock(n) {
    n = Math.max(0, Math.round(n));
    var h = Math.floor(n / 3600), m = Math.floor(n % 3600 / 60), s = n % 60;
    return (h ? h + ":" + (m < 10 ? "0" : "") : "") + m + ":" + (s < 10 ? "0" : "") + s;
  }

  function every(part) { return 1000 * (Number(part.getAttribute("data-every")) || 2); }

  function busy(part) {  // not taken from under the hand
    var on = document.activeElement;
    return (part.contains(on) && /^(INPUT|SELECT|TEXTAREA)$/.test(on.tagName)) || !!part.querySelector("details.confirm[open], dialog[open]");
  }

  function tick() {
    var gone = (Date.now() - began) / 1000;
    document.querySelectorAll("[data-follow] [data-left]").forEach(function (el) {
      el.textContent = clock(Number(el.getAttribute("data-left")) - gone);
    });
    document.querySelectorAll("[data-follow] [data-took]").forEach(function (el) {
      el.textContent = clock(Number(el.getAttribute("data-took")) + gone);
    });
  }

  function said(part) {  // the news alone is read out, not the whole list again
    var to = document.querySelector("[data-follow-said]"), text = part.getAttribute("data-said") || "";
    if (to && text && to.textContent !== text) to.textContent = text;
  }

  function ask() {
    timer = null;
    var part = document.querySelector("[data-follow]");
    if (!part || document.hidden) return;
    if (busy(part) && part.hasAttribute("data-every")) { next(); return; }
    fetch(part.getAttribute("data-follow"), { headers: { "HX-Request": "true" }, credentials: "same-origin" })
      .then(function (r) { if (!r.ok || r.redirected) throw new Error(r.status); return r.text(); })
      .then(function (text) {
        var holder = document.createElement("template");
        holder.innerHTML = text;
        var fresh = holder.content.querySelector("[data-followed]");
        if (!fresh) throw new Error("another page");
        var log = part.querySelector("[data-follow-end]"), low = !log || log.scrollHeight - log.scrollTop - log.clientHeight < 40, top = log ? log.scrollTop : 0;
        part.replaceWith(fresh);
        began = Date.now(); pause = 0;
        log = fresh.querySelector("[data-follow-end]");
        if (log) log.scrollTop = low ? log.scrollHeight : top;
        fresh.dispatchEvent(new CustomEvent("htmx:load", { bubbles: true, detail: { elt: fresh } }));  // the panel's script sees to what came
        said(fresh); tick();
      })
      .catch(function () { pause = Math.min((pause || every(part)) * 2, Math.max(30000, every(part))); })
      .then(next);
  }

  function next() {
    var part = document.querySelector("[data-follow]");
    if (!timer && !document.hidden && part) timer = setTimeout(ask, pause || every(part));
  }

  function start() {
    if (!document.querySelector("[data-follow]")) return;
    var log = document.querySelector("[data-follow-end]");
    if (log) log.scrollTop = log.scrollHeight;
    setInterval(tick, 1000);
    next();
  }

  document.addEventListener("visibilitychange", function () { if (!document.hidden) { pause = 0; next(); } });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
