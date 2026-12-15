/* charts.js — the admin panel's line charts by hand: a crosshair that snaps to the nearest x, one
   tooltip with every series' value there (values first, names as text: never innerHTML), the
   arrow keys on a focused chart. The chart and its table view stand without it. */
(function () {
  "use strict";

  function setup(fig) {
    var data;
    try { data = JSON.parse(fig.getAttribute("data-chart")); } catch (e) { return; }
    var svg = fig.querySelector("svg");
    var cross = svg && svg.querySelector(".cross");
    var tip = fig.querySelector(".chart-tip");
    if (!svg || !cross || !tip || !data.px || !data.px.length) return;
    var at = -1;
    var rings = [];

    function nearest(svgX) {
      var best = 0, gap = Infinity;
      for (var i = 0; i < data.px.length; i++) {
        var g = Math.abs(data.px[i] - svgX);
        if (g < gap) { gap = g; best = i; }
      }
      return best;
    }

    function clearRings() { rings.forEach(function (r) { r.remove(); }); rings = []; }

    function show(i) {
      at = i;
      var px = data.px[i];
      cross.setAttribute("x1", px); cross.setAttribute("x2", px);
      cross.setAttribute("visibility", "visible");
      clearRings();
      while (tip.firstChild) tip.removeChild(tip.firstChild);
      var when = document.createElement("div");
      when.className = "tip-when";
      when.textContent = data.xl[i];
      tip.appendChild(when);
      data.s.forEach(function (s) {
        var v = s.v[i];
        var row = document.createElement("div");
        row.className = "tip-row";
        var key = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        key.setAttribute("viewBox", "0 0 14 4"); key.setAttribute("class", "key"); key.setAttribute("aria-hidden", "true");
        var ln = document.createElementNS("http://www.w3.org/2000/svg", "line");
        ln.setAttribute("x1", "0"); ln.setAttribute("x2", "14"); ln.setAttribute("y1", "2"); ln.setAttribute("y2", "2");
        ln.setAttribute("class", "series-" + s.i);
        key.appendChild(ln);
        var val = document.createElement("strong");
        val.textContent = v === null || v === undefined ? "—" : format(v) + (data.unit ? " " + data.unit : "");
        var name = document.createElement("span");
        name.textContent = s.n;
        row.appendChild(key); row.appendChild(val); row.appendChild(name);
        tip.appendChild(row);
        if (s.py[i] !== null && s.py[i] !== undefined) {  // the point lifts: a ring at the series' value
          var c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
          c.setAttribute("cx", px); c.setAttribute("cy", s.py[i]); c.setAttribute("r", "4");
          c.setAttribute("class", "dot hover series-" + s.i);
          svg.insertBefore(c, cross);
          rings.push(c);
        }
      });
      tip.hidden = false;
      var box = svg.getBoundingClientRect(), figBox = fig.getBoundingClientRect();
      var left = (px / data.w) * box.width + (box.left - figBox.left);
      var wide = tip.offsetWidth || 160;
      tip.style.left = Math.max(0, Math.min(left + 12, figBox.width - wide)) + "px";
      tip.style.top = (box.top - figBox.top + 8) + "px";
    }

    function hide() { cross.setAttribute("visibility", "hidden"); tip.hidden = true; clearRings(); }

    function svgX(evt) {
      var box = svg.getBoundingClientRect();
      return ((evt.clientX - box.left) / box.width) * data.w;
    }

    function scale() {  // the chart's words keep their size however wide it is drawn
      var w = svg.getBoundingClientRect().width;
      if (w > 0) fig.style.setProperty("--chart-k", String(w / data.w));
    }
    scale();
    if (window.ResizeObserver) new ResizeObserver(scale).observe(svg); else window.addEventListener("resize", scale);

    svg.addEventListener("pointermove", function (e) { show(nearest(svgX(e))); });
    svg.addEventListener("pointerdown", function (e) { show(nearest(svgX(e))); });
    svg.addEventListener("pointerleave", hide);
    svg.addEventListener("focus", function () { show(at >= 0 ? at : data.px.length - 1); });
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", function (e) {
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        var next = (at < 0 ? data.px.length - 1 : at) + (e.key === "ArrowRight" ? 1 : -1);
        show(Math.max(0, Math.min(data.px.length - 1, next)));
      } else if (e.key === "Escape") { hide(); }
    });
  }

  function format(v) {
    var a = Math.abs(v);
    if (a >= 1e6) return (v / 1e6).toFixed(1) + "M";
    if (a >= 1e4) return Math.round(v / 1e3) + "k";
    if (a >= 1e3) return (v / 1e3).toFixed(1) + "k";
    if (a >= 100 || v === Math.round(v)) return String(Math.round(v));
    return String(Math.round(v * 100) / 100);
  }

  function start() { document.querySelectorAll("figure.line-chart[data-chart]").forEach(setup); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
