/* live.js — the admin panel's live figures: every element with data-live-topic follows that
   topic (one event stream a topic, Nest's /_nest/events); a "tiles" event ({key: value}) sets
   the value of the tiles marked data-live="key" inside it. Paused while the tab is hidden; the
   stream's own reconnect asks for what it missed. No library. */
(function () {
  "use strict";
  var streams = {};

  function apply(topic, data) {
    var holders = document.querySelectorAll('[data-live-topic="' + topic + '"]');
    holders.forEach(function (holder) {
      Object.keys(data).forEach(function (key) {
        holder.querySelectorAll('[data-live="' + key + '"]').forEach(function (el) {
          var value = el.querySelector(".tile-value") || el;
          var said = String(data[key]);
          if (value.textContent !== said) {
            value.textContent = said;
            el.classList.add("live-changed");
            setTimeout(function () { el.classList.remove("live-changed"); }, 900);
          }
        });
      });
      holder.setAttribute("data-live-at", new Date().toISOString());
    });
  }

  function open(topic) {
    if (streams[topic]) return;
    var es = new EventSource("/_nest/events?topic=" + encodeURIComponent(topic));
    es.addEventListener("tiles", function (e) {
      try { apply(topic, JSON.parse(e.data)); } catch (err) { /* a malformed event: skipped */ }
    });
    streams[topic] = es;
  }

  function closeAll() {
    Object.keys(streams).forEach(function (t) { streams[t].close(); delete streams[t]; });
  }

  function start() {
    var topics = {};
    document.querySelectorAll("[data-live-topic]").forEach(function (el) { topics[el.getAttribute("data-live-topic")] = 1; });
    Object.keys(topics).forEach(open);
  }

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) closeAll(); else start();
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
