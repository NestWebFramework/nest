/* charts.js — the admin panel's line charts by hand. The server's picture (nest_admin.charts)
   stands without it; here it is drawn again at its box's real width and can be read (the pointer,
   a finger, the arrow keys: the values in the line above it, never over it), zoomed where the
   page asks for it, and given new points:

     nestCharts.add("players", {points: {alfa: [[x, value], ...]}, keep: 86400})
     nestCharts.zoom("players", from, to)      nestCharts.zoom("players")  // the whole again
     nestCharts.setup(element)                 // charts put in the page later

   Names are written as text, never as markup. No library. */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg", DAY = 86400;
  var STEPS = [60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, DAY, 2 * DAY, 7 * DAY, 14 * DAY,
    30 * DAY, 60 * DAY, 90 * DAY, 180 * DAY, 365 * DAY];
  var charts = [];

  // -- numbers and words (as charts.py writes them) ------------------------------------------
  function written(v, decimals, lang) {
    var parts = Math.abs(v).toFixed(decimals).split(".");
    var whole = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, lang === "ro" ? "." : ",");
    var rest = (parts[1] || "").replace(/0+$/, "");
    var said = whole + (rest ? (lang === "ro" ? "," : ".") + rest : "");
    return (v < 0 && /[1-9]/.test(said) ? "-" : "") + said;
  }
  function exact(v, lang) {
    var a = Math.abs(v);
    return written(v, a >= 1000 || v === Math.round(v) ? 0 : a >= 100 ? 1 : a >= 1 ? 2 : 4, lang);
  }
  function axisWords(ticks, lang) {
    var top = Math.max.apply(null, ticks.map(Math.abs));
    var by = top >= 1e6 ? 1e6 : top >= 1e4 ? 1e3 : 1, unit = top >= 1e6 ? "M" : top >= 1e4 ? "k" : "";
    var step = ticks.length > 1 ? (ticks[1] - ticks[0]) / by : 1, decimals = 0;
    while (decimals < 9 && Math.abs(Number(step.toFixed(decimals)) - step) >= step * 1e-6) decimals++;
    return ticks.map(function (t) { return written(t / by, decimals, lang) + (t ? unit : ""); });
  }
  function nice(lo, hi, n, whole) {
    var raw = ((hi - lo) || 1) / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var by = [1, 2, 2.5, 5, 10].filter(function (m) { return m * mag >= raw * 0.999999; })[0] || 10;
    var step = by * mag;
    if (whole && step < 1) step = 1; else if (whole && step === 2.5) step = 5;
    var first = Math.floor(lo / step + 1e-9), last = Math.max(Math.ceil(hi / step - 1e-9), first + 1), out = [];
    for (var i = first; i <= last; i++) out.push(Number((i * step).toFixed(10)));
    return out;
  }

  // -- points -------------------------------------------------------------------------------
  function from(list, x) {  // the first index at x or after it
    var a = 0, b = list.length;
    while (a < b) { var m = (a + b) >> 1; if (list[m] < x) a = m + 1; else b = m; }
    return a;
  }
  function nearest(list, x) {
    var i = from(list, x);
    if (i >= list.length) return list.length - 1;
    return i > 0 && x - list[i - 1] <= list[i] - x ? i - 1 : i;
  }
  function thin(s, a, b, most) {  // indexes a..b-1: each stretch's lowest, highest and gap
    var out = [], i;
    if (b - a <= Math.max(most, 8)) { for (i = a; i < b; i++) out.push(i); return out; }
    var stretches = Math.max(1, Math.floor((most - 2) / 3)), x0 = s.x[a];
    var width = ((s.x[b - 1] - x0) / stretches) || 1, at = 0, lo = -1, hi = -1, none = -1;
    function close() {
      [lo, hi, none].filter(function (k, j, all) { return k >= 0 && all.indexOf(k) === j; })
        .sort(function (p, q) { return p - q; }).forEach(function (k) { out.push(k); });
      lo = hi = none = -1;
    }
    out.push(a);
    for (i = a + 1; i < b - 1; i++) {
      var k = Math.floor((s.x[i] - x0) / width), v = s.v[i];
      if (k !== at) { close(); at = k; }
      if (v === null) { if (none < 0) none = i; }
      else { if (lo < 0 || v < s.v[lo]) lo = i; if (hi < 0 || v > s.v[hi]) hi = i; }
    }
    close();
    out.push(b - 1);
    return out;
  }
  function usual(list) {  // the usual distance between two points
    var d = [];
    for (var i = 1; i < list.length; i++) if (list[i] > list[i - 1]) d.push(list[i] - list[i - 1]);
    d.sort(function (p, q) { return p - q; });
    return d.length ? d[d.length >> 1] : 1;
  }
  function lastOf(s) { for (var i = s.v.length - 1; i >= 0; i--) if (s.v[i] !== null) return i; return -1; }

  function make(tag, attrs, parent, text) {
    var e = document.createElementNS(NS, tag);
    Object.keys(attrs).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (text !== undefined) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }
  function span(cls, text, parent) {
    var e = document.createElement("span");
    e.className = cls; e.textContent = text; parent.appendChild(e);
    return e;
  }

  function Chart(fig, data) {
    var svg = fig.querySelector(".chart-svg"), read = fig.querySelector(".chart-read");
    var when = fig.querySelector(".read-x"), about = fig.querySelector(".read-said"), values = fig.querySelector(".read-values");
    var note = fig.querySelector("[data-axis]"), tools = fig.querySelector(".chart-tools"), title = svg.querySelector("title");
    var W = 0, words = data.words, lang = data.lang, months = words.months.split(" ");
    var marks = data.marks || [], spans = data.spans || [], dates = data.dates || null;
    var clock = data.times ? new Intl.DateTimeFormat("en-GB", { timeZone: data.times, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric" }) : null;
    var series = data.s.map(function (s) {
      return { k: s.k, n: s.n, i: s.i, v: s.v, x: (s.x || data.s[0].x).map(function (d) { return d + data.x0; }) };
    });
    var xs, whole, view, step, at = null, onlyMarks = null, plotted = null, cross, rings, brush;

    function gather() {  // what is known of all the points together
      var all = [];
      series.forEach(function (s) { all = all.concat(s.x); s.near = usual(s.x) / 2; });
      all.sort(function (p, q) { return p - q; });
      xs = all.filter(function (x, i) { return !i || x !== all[i - 1]; });
      step = usual(xs);
      whole = [xs[0], xs.length > 1 ? xs[xs.length - 1] : xs[0] + 1];
    }
    function zoomed() { return view[0] > whole[0] || view[1] < whole[1]; }
    function X(d) { return (d - view[0]) / (view[1] - view[0]) * W; }
    function D(px) { return view[0] + px / W * (view[1] - view[0]); }

    // -- what an x is called
    function local(t) {
      var p = {};
      clock.formatToParts(new Date(t * 1000)).forEach(function (q) { p[q.type] = Number(q.value); });
      p.off = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000 - Math.floor(t);
      return p;
    }
    function two(n) { return (n < 10 ? "0" : "") + n; }
    function day(p, year) { return p.day + " " + months[p.month - 1] + (year ? " " + p.year : ""); }
    function said(x) {
      if (clock) { var p = local(x); return day(p, whole[1] - whole[0] > 300 * DAY) + ", " + two(p.hour) + ":" + two(p.minute); }
      var d = dates && dates[Math.trunc(x)];
      return d || words.day.toLowerCase() + " " + exact(x, lang);
    }
    function across() {
      var a = view[0], b = view[1], out = [], i;
      if (clock) {
        var n = Math.max(2, Math.min(9, Math.floor(W / 64)));
        var s = STEPS.filter(function (q) { return (b - a) / q <= n; })[0] || STEPS[STEPS.length - 1];
        for (var k = Math.ceil((a + local(a).off) / s); out.length < 14; k++) {
          var t = k * s - local(k * s).off;
          if (t > b) break;
          var p = local(t);
          out.push([t, s >= DAY || (!p.hour && !p.minute) ? day(p, s >= 180 * DAY) : two(p.hour) + ":" + two(p.minute)]);
        }
        return out;
      }
      if (dates) {
        var longest = 0, seen = {};
        Object.keys(dates).slice(0, 50).forEach(function (q) { longest = Math.max(longest, dates[q].length); });
        var many = Math.max(2, Math.min(7, Math.floor(W / (longest * 7 + 28))));
        var i0 = from(xs, a), i1 = Math.max(i0, from(xs, b + 1e-9) - 1);
        for (i = 0; i < many && i0 < xs.length; i++) {
          var x = xs[Math.max(i0, Math.min(i1, nearest(xs, a + (b - a) * i / (many - 1))))];
          if (!seen[x]) { seen[x] = 1; out.push([x, dates[Math.trunc(x)] || exact(x, lang)]); }
        }
        return out;
      }
      if (xs.length < 3) return xs.map(function (q) { return [q, exact(q, lang)]; });
      return nice(a, b, Math.max(2, Math.min(9, Math.floor(W / 60))), xs.every(function (q) { return q === Math.round(q); }))
        .filter(function (q) { return q >= a && q <= b; }).map(function (q) { return [q, exact(q, lang)]; });
    }

    // -- the picture
    function draw() {
      W = svg.clientWidth || svg.getBoundingClientRect().width;
      if (!W) return;  // in a closed place: drawn when it opens
      var g = document.createElementNS(NS, "g"), lo = data.zero ? 0 : Infinity, hi = data.zero ? 0 : -Infinity, ints = true;
      if (data.limit !== undefined) { lo = Math.min(lo, data.limit); hi = Math.max(hi, data.limit); }
      var parts = series.map(function (s) {
        var a = Math.max(0, from(s.x, view[0]) - 1), b = Math.min(s.x.length, from(s.x, view[1] + 1e-9) + 1);
        for (var i = a; i < b; i++) {
          var v = s.v[i];
          if (v === null) continue;
          if (v < lo) lo = v;
          if (v > hi) hi = v;
          if (v !== Math.round(v)) ints = false;
        }
        return [a, b];
      });
      if (lo > hi) { lo = 0; hi = 1; }
      var ticks = nice(lo, hi === lo ? lo + 1 : hi, 4, ints);
      lo = ticks[0]; hi = ticks[ticks.length - 1];
      var Y = function (v) { return data.top + (data.bottom - data.top) * (1 - (v - lo) / (hi - lo)); };
      plotted = Y;
      note.hidden = !(lo > 0);
      if (lo > 0) note.textContent = words.axis.replace("{v}", exact(lo, lang));

      var named = [];  // the stretches' names, where they have room: written over the lines
      spans.forEach(function (s) {
        var a = Math.max(s.a, view[0]), b = Math.min(s.b, view[1]);
        if (b < a) return;
        var wide = Math.max(X(b) - X(a), 2);
        make("rect", { "class": "span " + s.kind, x: X(a), y: data.top, width: wide, height: data.bottom - data.top }, g);
        if (wide > s.said.length * 7 + 8) named.push([X(a) + 4, s.said]);
      });
      var said = axisWords(ticks, lang);
      ticks.forEach(function (t, i) {
        make("line", { "class": "grid", x1: 0, x2: W, y1: Y(t), y2: Y(t) }, g);
        make("text", { "class": "axis", x: -8, y: Y(t) + 4, "text-anchor": "end" }, g, said[i]);
      });
      across().forEach(function (t) {
        var px = X(t[0]);
        make("text", { "class": "axis", x: px, y: data.h - 6, "text-anchor": px < 24 ? "start" : px > W - 24 ? "end" : "middle" }, g, t[1]);
      });
      var before = -99;
      marks.slice().sort(function (p, q) { return p.x - q.x; }).forEach(function (m) {
        if (m.x < view[0] || m.x > view[1]) return;
        var px = X(m.x), close = px - before < 11;  // flags that would cover each other: one of them, every line
        make("line", { "class": "mark " + m.kind, x1: px, x2: px, y1: data.top - (close ? 0 : 14), y2: data.bottom }, g);
        if (close) return;
        before = px;
        make("path", { "class": "flag " + m.kind, d: "M" + px + " " + (data.top - 14) + "h10l-3 4 3 4h-10z" }, g);
      });
      if (data.limit !== undefined) {
        make("line", { "class": "limit", x1: 0, x2: W, y1: Y(data.limit), y2: Y(data.limit) }, g);
        make("text", { "class": "limit-said", x: 4, y: Y(data.limit) - 5 }, g, (data.limit_said || words.limit) + " " + exact(data.limit, lang) + (data.unit ? " " + data.unit : ""));
      }
      var lines = make("svg", { "class": "chart-lines", width: W, height: data.h, overflow: zoomed() ? "hidden" : "visible" }, g);
      var ends = [];
      series.forEach(function (s, n) {
        var run = [], cls = "line series-" + s.i;
        function close() {
          if (run.length > 1) make("polyline", { "class": cls, points: run.join(" ") }, lines);
          else if (run.length) make("circle", { "class": "alone series-" + s.i, cx: run[0].split(",")[0], cy: run[0].split(",")[1], r: 2 }, lines);
          run = [];
        }
        thin(s, parts[n][0], parts[n][1], Math.max(200, W * 2)).forEach(function (i) {
          if (s.v[i] === null) close(); else run.push(X(s.x[i]).toFixed(1) + "," + Y(s.v[i]).toFixed(1));
        });
        close();
        var e = lastOf(s);
        if (e >= 0 && s.x[e] >= view[0] && s.x[e] <= view[1]) {
          make("circle", { "class": "dot series-" + s.i, cx: X(s.x[e]), cy: Y(s.v[e]), r: 4 }, g);
          ends.push([Y(s.v[e]), X(s.x[e]), s.n]);
        }
      });
      if (data.named) {
        ends.sort(function (p, q) { return p[0] - q[0]; });
        ends.forEach(function (e, i) {
          if (i) e[0] = Math.max(e[0], ends[i - 1][0] + 15);
          make("text", { "class": "end", x: e[1] + 9, y: e[0] + 4 }, g, e[2].slice(0, 16));
        });
      }
      named.forEach(function (n) { make("text", { "class": "span-said", x: n[0], y: data.top + 14 }, g, n[1]); });
      cross = make("line", { "class": "cross", x1: 0, x2: 0, y1: data.top, y2: data.bottom, visibility: "hidden" }, g);
      rings = make("g", {}, g);
      brush = make("rect", { "class": "brush", x: 0, y: data.top, width: 0, height: data.bottom - data.top, visibility: "hidden" }, g);
      while (svg.lastChild && svg.lastChild !== title) svg.removeChild(svg.lastChild);
      svg.appendChild(g);
      if (tools) {
        tools.querySelector('[data-zoom="out"]').setAttribute("aria-disabled", String(!zoomed()));
        tools.querySelector('[data-zoom="all"]').setAttribute("aria-disabled", String(!zoomed()));
        tools.querySelector('[data-zoom="in"]').setAttribute("aria-disabled", String(view[1] - view[0] <= least() * 1.001));
      }
      if (at === null) rest(); else show(at, onlyMarks);
    }

    // -- the read-out: one fixed line above, the legend's own
    function fill(list) {  // the values, in places as wide as their longest: nothing jumps
      while (values.firstChild) values.removeChild(values.firstChild);
      series.forEach(function (s, n) {
        var item = span("read-item", "", values);
        if (series.length > 1) {
          var key = make("svg", { "class": "key", viewBox: "0 0 16 4", "aria-hidden": "true" }, item);
          make("line", { "class": "series-" + s.i, x1: 0, x2: 16, y1: 2, y2: 2 }, key);
        }
        var value = span("read-value", "", item), v = document.createElement("strong");
        v.textContent = list[n] === null ? "—" : exact(list[n], lang);
        value.style.minWidth = (s.wide + (data.unit ? data.unit.length + 1 : 0)) + "ch";
        value.appendChild(v);
        if (data.unit) value.appendChild(document.createTextNode(" " + data.unit));
        if (series.length > 1) { item.appendChild(document.createTextNode(" ")); span("read-name", s.n, item); }
      });
    }
    function measure() {
      series.forEach(function (s) {
        var most = 1;
        for (var i = 0; i < s.v.length; i++) if (s.v[i] !== null) most = Math.max(most, exact(s.v[i], lang).length);
        s.wide = most;
      });
    }
    function rest() {
      var ends = series.map(lastOf), last = xs[xs.length - 1];
      var one = series.length === 1 && ends[0] >= 0 && series[0].x[ends[0]] === last;
      var edge = function (x) { return said(clock ? x : Math.round(x)); };
      when.textContent = zoomed() ? edge(view[0]) + " – " + edge(view[1]) : series.length > 1 ? words.lasts : words.last + (one ? ", " + said(last) : "");
      if (zoomed()) {  // the last of what is seen
        ends = series.map(function (s) {
          var i = from(s.x, view[1] + 1e-9) - 1;
          while (i >= 0 && s.v[i] === null) i--;
          return i >= 0 && s.x[i] >= view[0] ? i : -1;
        });
      }
      var n = marks.filter(function (m) { return m.x >= view[0] && m.x <= view[1]; }).length;
      var told = n ? ["⚑ " + (n === 1 ? words.mark : words.marks.replace("{n}", n))] : [], names = [];
      spans.forEach(function (s) { if (s.said && names.indexOf(s.said) < 0 && s.b >= view[0] && s.a <= view[1]) names.push(s.said); });
      if (names.length) told.push(words.shaded + ": " + names.slice(0, 2).join(", "));
      about.textContent = told.join(" · ");
      fill(ends.map(function (i, n) { return i < 0 ? null : series[n].v[i]; }));
    }
    function show(x, only) {
      if (!cross) return;
      at = x; onlyMarks = only || null;
      cross.setAttribute("x1", X(x)); cross.setAttribute("x2", X(x));
      cross.setAttribute("visibility", "visible");
      while (rings.firstChild) rings.removeChild(rings.firstChild);
      var list = series.map(function (s) {
        var i = nearest(s.x, x);
        if (Math.abs(s.x[i] - x) > s.near * 1.001 || s.v[i] === null) return null;
        if (s.x[i] >= view[0] && s.x[i] <= view[1]) make("circle", { "class": "dot hover series-" + s.i, cx: X(s.x[i]), cy: plotted(s.v[i]), r: 4 }, rings);
        return s.v[i];
      });
      var told = [];
      spans.forEach(function (s) { if (s.said && x >= s.a && x <= s.b) told.push(s.said); });
      var close = only || marks.filter(function (m) { return Math.abs(X(m.x) - X(x)) <= 5; });
      close.slice(0, 2).forEach(function (m) { told.push("⚑ " + m.said); });
      if (close.length > 2) told.push("+" + (close.length - 2));
      when.textContent = said(x);
      about.textContent = told.join(" · ");
      fill(list);
    }
    function hide() {
      at = null; onlyMarks = null;
      if (cross) { cross.setAttribute("visibility", "hidden"); while (rings.firstChild) rings.removeChild(rings.firstChild); rest(); }
    }
    function markAt(px, py) {  // the flag under a finger
      if (py > data.top + 12) return null;
      var best = null, gap = 22;
      marks.forEach(function (m) { var g = Math.abs(X(m.x) + 4 - px); if (m.x >= view[0] && m.x <= view[1] && g < gap) { gap = g; best = m; } });
      return best && marks.filter(function (m) { return Math.abs(X(m.x) - X(best.x)) < 11; })
        .sort(function (p, q) { return Math.abs(p.x - best.x) - Math.abs(q.x - best.x); });
    }
    function point(px, py) {
      var hit = markAt(px, py);
      if (hit) { show(hit[0].x, hit); return; }
      var x = xs[nearest(xs, D(Math.max(0, Math.min(W, px))))];
      if (x < view[0]) x = xs[from(xs, view[0])];
      if (x > view[1]) x = xs[Math.max(0, from(xs, view[1] + 1e-9) - 1)];
      if (x >= view[0] && x <= view[1]) show(x); else hide();  // (nothing measured in what is seen)
    }

    // -- the zoom
    function least() { return Math.min(step * 4, whole[1] - whole[0]); }
    function zoom(a, b) {
      if (a === undefined) { a = whole[0]; b = whole[1]; }
      if (b < a) { var t = a; a = b; b = t; }
      var wide = Math.max(least(), Math.min(b - a, whole[1] - whole[0])), mid = (a + b) / 2;
      a = Math.max(whole[0], Math.min(mid - wide / 2, whole[1] - wide));
      view = wide >= whole[1] - whole[0] ? whole.slice() : [a, a + wide];
      if (at !== null && (at < view[0] || at > view[1])) at = null;
      later();
    }
    function by(k) {  // around what is read, else the middle
      var mid = at !== null ? at : (view[0] + view[1]) / 2, wide = view[1] - view[0], share = (mid - view[0]) / wide;
      zoom(mid - wide * k * share, mid + wide * k * (1 - share));
    }
    var asked = 0;
    function later() { if (!asked) asked = requestAnimationFrame(function () { asked = 0; draw(); }); }
    function now() { if (asked) { cancelAnimationFrame(asked); asked = 0; } draw(); }

    // -- the pointer: one finger or the mouse reads; with the zoom, the mouse draws a stretch, two fingers pinch
    var fingers = {}, pinch = null, start = null;
    function place(e) { var box = svg.getBoundingClientRect(); return [e.clientX - box.left, e.clientY - box.top]; }
    svg.addEventListener("pointerdown", function (e) {
      var p = place(e);
      if (e.pointerType === "mouse") {
        if (e.button) return;
        if (data.zoom) { start = p[0]; try { svg.setPointerCapture(e.pointerId); } catch (err) { /* gone already */ } }
        return;
      }
      fingers[e.pointerId] = p[0];
      var ids = Object.keys(fingers);
      if (data.zoom && ids.length === 2) {
        var l = Math.min(fingers[ids[0]], fingers[ids[1]]), r = Math.max(fingers[ids[0]], fingers[ids[1]]);
        pinch = { a: D(l), b: D(r) };
        hide();
      } else if (ids.length === 1) point(p[0], p[1]);
    });
    svg.addEventListener("pointermove", function (e) {
      var p = place(e);
      if (e.pointerType !== "mouse") {
        if (!(e.pointerId in fingers)) return;
        fingers[e.pointerId] = p[0];
        var ids = Object.keys(fingers);
        if (pinch && ids.length === 2) {  // what was under each finger stays under it
          var l = Math.min(fingers[ids[0]], fingers[ids[1]]), r = Math.max(fingers[ids[0]], fingers[ids[1]]);
          var per = (pinch.b - pinch.a) / Math.max(r - l, 12), a = (pinch.a + pinch.b) / 2 - (l + r) / 2 * per;
          zoom(a, a + W * per);
        } else if (!pinch) point(p[0], p[1]);
        return;
      }
      if (start !== null && Math.abs(p[0] - start) > 6) {
        var from0 = Math.max(0, Math.min(start, p[0])), to = Math.min(W, Math.max(start, p[0]));
        brush.setAttribute("x", from0); brush.setAttribute("width", Math.max(0, to - from0)); brush.setAttribute("visibility", "visible");
      }
      point(p[0], p[1]);
    });
    function lift(e) {
      if (e.pointerType !== "mouse") {
        delete fingers[e.pointerId];
        if (!Object.keys(fingers).length) pinch = null;
        if (e.type === "pointercancel") hide();  // the page scrolls: it was no reading
        return;
      }
      if (start === null) return;
      var p = place(e), from0 = start;
      start = null;
      brush.setAttribute("visibility", "hidden");
      if (e.type === "pointerup" && Math.abs(p[0] - from0) > 6) { hide(); zoom(D(Math.max(0, Math.min(from0, p[0]))), D(Math.min(W, Math.max(from0, p[0])))); }
    }
    svg.addEventListener("pointerup", lift);
    svg.addEventListener("pointercancel", lift);
    svg.addEventListener("pointerleave", function (e) { if (e.pointerType === "mouse" && start === null) hide(); });
    document.addEventListener("pointerdown", function (e) { if (at !== null && !fig.contains(e.target)) hide(); });

    // -- the keys
    svg.addEventListener("focus", function () {
      var keys = true;
      try { keys = svg.matches(":focus-visible"); } catch (e) { /* an old browser: as keys */ }
      if (keys && at === null) point(W, data.bottom);
    });
    svg.addEventListener("blur", function () { read.removeAttribute("aria-live"); hide(); });
    svg.addEventListener("keydown", function (e) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      var i = at === null ? from(xs, view[1] + 1e-9) : nearest(xs, at), page = Math.max(1, Math.round((from(xs, view[1]) - from(xs, view[0])) / 10));
      var to = { ArrowLeft: i - 1, ArrowRight: i + 1, PageUp: i - page, PageDown: i + page, Home: 0, End: xs.length - 1 }[e.key];
      if (to !== undefined) {
        e.preventDefault();
        read.setAttribute("aria-live", "polite");  // said aloud only when asked by hand
        var x = xs[Math.max(0, Math.min(xs.length - 1, to))], wide = view[1] - view[0];
        if (x < view[0] || x > view[1]) {  // the view follows
          var a = Math.max(whole[0], Math.min(whole[1] - wide, x < view[0] ? x - wide * 0.1 : x - wide * 0.9));
          view = [a, a + wide]; at = x; now();
        }
        show(x);
      } else if (e.key === "Escape") hide();
      else if (data.zoom && (e.key === "+" || e.key === "=")) { e.preventDefault(); by(0.5); }
      else if (data.zoom && e.key === "-") { e.preventDefault(); by(2); }
      else if (data.zoom && e.key === "0") { e.preventDefault(); zoom(); }
    });
    if (tools && data.zoom) {
      tools.hidden = false;
      fig.setAttribute("data-zooms", "");  // (the two fingers are the chart's, not the page's)
      tools.addEventListener("click", function (e) {
        var b = e.target.closest("[data-zoom]");
        if (!b || b.getAttribute("aria-disabled") === "true") return;
        var what = b.getAttribute("data-zoom");
        if (what === "all") zoom(); else by(what === "in" ? 0.5 : 2);
      });
    }

    // -- new points: at the end of each line; the table gets their rows
    function add(more) {
      var follow = !zoomed(), points = more.points || {}, fresh = {};
      if (more.dates) { dates = dates || {}; Object.keys(more.dates).forEach(function (d) { dates[d] = String(more.dates[d]); }); }
      (more.marks || []).forEach(function (m) {
        marks.push({ x: m.x === undefined ? m.day : m.x, said: String(m.said || ""), kind: "mark-" + String(m.kind || "").replace(/[^\w -]/g, "") });
      });
      series.forEach(function (s) {
        (points[s.k] || []).forEach(function (p) {
          var x = Number(p[0]), v = p[1] === null || !isFinite(p[1]) ? null : Number(p[1]), n = s.x.length;
          if (!isFinite(x) || x < s.x[n - 1]) return;
          if (x === s.x[n - 1]) { s.v[n - 1] = v; return; }
          if (data.gap && x - s.x[n - 1] > data.gap && v !== null && s.v[n - 1] !== null) { s.x.push((x + s.x[n - 1]) / 2); s.v.push(null); }
          s.x.push(x); s.v.push(v);
          if (v !== null) { (fresh[x] = fresh[x] || {})[s.k] = v; s.wide = Math.max(s.wide, exact(v, lang).length); }
        });
      });
      if (more.keep) {
        var newest = Math.max.apply(null, series.map(function (s) { return s.x[s.x.length - 1]; }));
        series.forEach(function (s) { var i = Math.min(from(s.x, newest - more.keep), s.x.length - 1); s.x.splice(0, i); s.v.splice(0, i); });
        marks = marks.filter(function (m) { return m.x >= newest - more.keep; });
      }
      gather();
      if (at !== null && at < whole[0]) at = null;
      if (follow) { view = whole.slice(); later(); } else zoom(view[0], view[1]);
      var body = fig.querySelector(".chart-table tbody");
      if (body) Object.keys(fresh).map(Number).sort(function (p, q) { return p - q; }).forEach(function (x) {
        var tr = document.createElement("tr"), th = document.createElement("th");
        th.scope = "row"; th.textContent = said(x); tr.appendChild(th);
        series.forEach(function (s) {
          var td = document.createElement("td"), v = fresh[x][s.k];
          td.textContent = v === undefined ? "—" : exact(v, lang); tr.appendChild(td);
        });
        body.appendChild(tr);
      });
    }

    gather(); measure();
    view = whole.slice();
    draw();
    if (window.ResizeObserver) new ResizeObserver(function () { if (svg.clientWidth !== W) later(); }).observe(svg);
    else window.addEventListener("resize", later);
    return { fig: fig, add: add, zoom: zoom, view: function () { return view.slice(); } };
  }

  function setup(within) {
    var figs = within && within.matches && within.matches("figure.line-chart[data-chart]") ? [within]
      : (within || document).querySelectorAll("figure.line-chart[data-chart]");
    Array.prototype.forEach.call(figs, function (fig) {
      if (fig.nestChart) return;
      try { fig.nestChart = Chart(fig, JSON.parse(fig.getAttribute("data-chart"))); } catch (e) { return; }  // the server's picture stays
      charts.push(fig.nestChart);
    });
  }
  function find(id) {
    charts = charts.filter(function (c) { return document.contains(c.fig); });
    return charts.filter(function (c) { return c.fig.id === id; })[0] || null;
  }

  window.nestCharts = {
    setup: setup,
    add: function (id, more) { var c = find(id); if (c) c.add(more || {}); return !!c; },
    zoom: function (id, a, b) { var c = find(id); if (c) c.zoom(a, b); return !!c; },
    view: function (id) { var c = find(id); return c && c.view(); }
  };
  function start() {
    setup(document);
    document.addEventListener("htmx:load", function (e) { setup(e.target); });  // the parts of a page that come later
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
