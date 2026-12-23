/* panel.js — what the panel's pieces gain from a script (each works without it): tabs that slide with
   the current one in view, a table's labels on its cards, a question in a dialog, a refused form's
   values put back, times kept current, the menu from the keyboard, no form sent twice. No library. */
(function () {
  "use strict";
  var me = document.currentScript;
  var words = {};
  try { words = JSON.parse((me && me.getAttribute("data-words")) || "{}"); } catch (e) { /* the server's words stay */ }
  function all(root, what) { return Array.prototype.slice.call(root.querySelectorAll(what)); }

  /* --- times: the server's words, kept current ---------------------------------------------------- */
  function fill(text, n) { return text.replace("{n}", n); }
  function days(n) {
    var kind = "other";
    try { kind = new Intl.PluralRules(document.documentElement.lang || "en").select(n); } catch (e) { /* "other" */ }
    return fill(words.days[kind === "one" ? 0 : kind === "few" ? 1 : 2], n);
  }
  function lasted(seconds, parts) {
    var s = Math.max(0, Math.floor(seconds));
    if (s < 60) return fill(words.s, s);
    var d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60), said = [];
    if (d) said.push(days(d));
    if (h) said.push(fill(words.h, h));
    if (m && !d) said.push(fill(words.min, m));
    return said.slice(0, parts).join(" ");
  }
  function tell(el) {
    var at = Date.parse(el.getAttribute("datetime")), mode = el.getAttribute("data-when");
    if (isNaN(at) || !words.days || el.hasAttribute("data-swapped")) return;
    var age = (Date.now() - at) / 1000, said;
    if (mode === "since") said = lasted(age, 2);
    else if (mode === "ago" && Math.abs(age) < 7 * 86400) {
      said = Math.abs(age) < 5 ? words.now : (age > 0 ? words.ago : words["in"]).replace("{t}", lasted(Math.abs(age), 1));
    } else return;
    if (el.textContent !== said) el.textContent = said;
  }
  setInterval(function () { if (!document.hidden) all(document, "time.when").forEach(tell); }, 10000);
  document.addEventListener("click", function (e) {  // a finger has no hover: a tap tells the other reading
    var el = e.target.closest && e.target.closest("time.when[title]");
    if (!el || el.closest("a, button, summary, label")) return;
    var shown = el.textContent;
    el.textContent = el.title;
    el.title = shown;
    if (el.hasAttribute("data-swapped")) el.removeAttribute("data-swapped"); else el.setAttribute("data-swapped", "");
  });

  /* --- tabs ----------------------------------------------------------------------------------------- */
  function arrow(nav, side) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "tabs-more " + side;
    b.textContent = side === "left" ? "‹" : "›";
    b.tabIndex = -1;  // the tabs themselves are reached with Tab, and slide into view
    b.setAttribute("aria-hidden", "true");
    b.addEventListener("click", function () { nav.scrollLeft += (side === "left" ? -0.7 : 0.7) * nav.clientWidth; });
    return b;
  }
  function edges(nav) {
    var most = nav.scrollWidth - nav.clientWidth, slides = most > 2 && getComputedStyle(nav).overflowX !== "visible";
    if (slides && !nav.parentNode.classList.contains("tabs-row")) {
      var row = document.createElement("div");
      row.className = "tabs-row";
      nav.parentNode.insertBefore(row, nav);
      row.appendChild(nav);
      row.appendChild(arrow(nav, "left"));
      row.appendChild(arrow(nav, "right"));
    }
    var left = slides && nav.scrollLeft > 4, right = slides && nav.scrollLeft < most - 4;
    nav.classList.toggle("slides", slides);
    nav.classList.toggle("more-left", left);
    nav.classList.toggle("more-right", right);
    if (nav.parentNode.classList.contains("tabs-row")) {
      nav.parentNode.querySelector(".tabs-more.left").hidden = !left;
      nav.parentNode.querySelector(".tabs-more.right").hidden = !right;
    }
  }
  function tabs(nav) {
    if (nav.hasAttribute("data-tabs")) return;
    nav.setAttribute("data-tabs", "");
    edges(nav);  // (its row is made first: a list that is moved forgets where it was)
    var here = nav.querySelector('[aria-current="page"]');
    if (here) nav.scrollLeft += here.getBoundingClientRect().left - nav.getBoundingClientRect().left - (nav.clientWidth - here.offsetWidth) / 2;
    edges(nav);
    nav.addEventListener("scroll", function () { edges(nav); }, { passive: true });
  }
  var later;
  window.addEventListener("resize", function () {
    clearTimeout(later);
    later = setTimeout(function () { all(document, ".tabs[data-tabs]").forEach(edges); }, 120);
  });

  /* --- tables: a card's labels are its columns' headings; a table too wide slides in its own box --- */
  function table(t) {
    if (t.closest(".cards-on-phone")) {
      var heads = t.tHead && t.tHead.rows.length ? Array.prototype.slice.call(t.tHead.rows[t.tHead.rows.length - 1].cells) : [];
      if (!heads.length || heads.some(function (h) { return h.colSpan > 1; })) return;
      Array.prototype.forEach.call(t.tBodies, function (body) {
        Array.prototype.forEach.call(body.rows, function (row) {
          if (row.cells.length !== heads.length) return;
          Array.prototype.forEach.call(row.cells, function (cell, i) {
            if (!cell.hasAttribute("data-label")) cell.setAttribute("data-label", heads[i].textContent.trim());
          });
        });
      });
      return;
    }
    var box = t.parentElement;
    if (box && !t.closest(".table-wrap, .table-scroll") && getComputedStyle(t).display === "table" && t.offsetWidth > box.clientWidth + 1) {
      var wrap = document.createElement("div");
      wrap.className = "table-wrap";
      box.insertBefore(wrap, t);
      wrap.appendChild(t);
    }
  }

  /* --- a question: the form in the page, asked in a dialog --------------------------------------------- */
  function question(details) {
    var box = details.querySelector(".confirm-box"), summary = details.querySelector("summary");
    if (!box || !summary || !window.HTMLDialogElement || details.hasAttribute("data-asks")) return;
    details.setAttribute("data-asks", "");
    summary.setAttribute("aria-haspopup", "dialog");
    var typed = box.querySelector("[data-typed]"), go = box.querySelector(".confirm-acts button:not([data-confirm-close])");
    var cancel = box.querySelector("[data-confirm-close]"), title = box.querySelector(".confirm-title");
    if (typed && go) {
      var match = function () { go.disabled = typed.value.trim() !== typed.getAttribute("data-typed"); };
      typed.addEventListener("input", match);
      match();
    }
    summary.addEventListener("click", function (e) {
      e.preventDefault();
      var dialog = document.createElement("dialog");
      dialog.className = "panel-dialog";
      if (title) { title.id = title.id || "q" + Math.random().toString(36).slice(2); dialog.setAttribute("aria-labelledby", title.id); }
      details.parentNode.insertBefore(dialog, details.nextSibling);  // (a style of its place keeps to it)
      dialog.appendChild(box);
      if (cancel) { cancel.hidden = false; cancel.onclick = function () { dialog.close(); }; }
      dialog.addEventListener("click", function (ev) { if (ev.target === dialog) dialog.close(); });
      dialog.addEventListener("close", function () { details.appendChild(box); dialog.remove(); summary.focus(); });
      dialog.showModal();
      (typed || cancel || go).focus();
    });
  }

  /* --- a refused form: what was typed, back in it ------------------------------------------------------- */
  var STASH = "panel-texts";  // a sent form's long texts, in this tab alone, until the next page has opened
  function stash(form) {
    var texts = {};
    all(form, "textarea[name]").forEach(function (t) { if (t.value && !/pass|secret|token|key/i.test(t.name)) texts[t.name] = t.value; });
    try {
      if (Object.keys(texts).length) sessionStorage.setItem(STASH, JSON.stringify(texts)); else sessionStorage.removeItem(STASH);
    } catch (e) { /* no storage: the page says the text was not kept */ }
  }
  function stashed() {
    try {
      var texts = JSON.parse(sessionStorage.getItem(STASH) || "{}");
      sessionStorage.removeItem(STASH);
      return texts || {};
    } catch (e) { return {}; }
  }
  function putBack() {
    var texts = stashed();
    var from = document.getElementById("panel-notices"), action = from && from.getAttribute("data-kept-action"), kept;
    if (!action) return;
    try { kept = JSON.parse(from.getAttribute("data-kept") || "{}"); } catch (e) { return; }
    var lost = from.querySelector("[data-kept-lost]");
    if (lost) Object.keys(texts).forEach(function (k) { if (!(k in kept)) kept[k] = texts[k]; });
    var path = function (url) { try { return new URL(url, location.href).pathname; } catch (e) { return ""; } };
    var names = Object.keys(kept);
    var forms = all(document, "form").filter(function (f) {
      return (f.getAttribute("method") || "").toLowerCase() === "post" && (path(f.getAttribute("action") || location.href) === action ||
        all(f, "[formaction]").some(function (b) { return path(b.getAttribute("formaction")) === action; }));
    });
    // several forms to one address: the one with the most of the fields sent, and its hidden ones the same
    var score = function (f) {
      return names.reduce(function (n, k) {
        var el = f.elements[k];
        if (!el) return n;
        return n + (el.type === "hidden" ? (el.value === String(kept[k]) ? 2 : -5) : 1);
      }, 0);
    };
    forms.sort(function (a, b) { return score(b) - score(a); });
    var form = forms[0];
    if (!form || !names.length) return;
    Array.prototype.forEach.call(form.elements, function (el) {
      if (!el.name || /^(hidden|password|file|submit|button)$/.test(el.type) || el.type === "submit") return;
      var said = kept[el.name], many = Array.isArray(said) ? said : said === undefined ? [] : [said];
      if (el.type === "checkbox" || el.type === "radio") {
        if (/^(sure|confirm)/.test(el.name)) return;
        el.checked = many.indexOf(el.value) >= 0;
      } else if (el.type === "select-multiple") {
        Array.prototype.forEach.call(el.options, function (o) { o.selected = many.indexOf(o.value) >= 0; });
      } else if (many.length === 1) el.value = many[0];
    });
    if (lost && Object.keys(texts).some(function (k) { return form.elements[k] && form.elements[k].value === texts[k]; })) lost.remove();
    for (var up = form.parentElement; up; up = up.parentElement) {
      if (up.tagName === "DETAILS" && !up.classList.contains("confirm")) up.open = true;
    }
  }

  /* --- a form sent once: a second press within 3 seconds is the same press ------------------------------- */
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (e.defaultPrevented || (f.method || "").toLowerCase() !== "post" || f.hasAttribute("hx-post")) return;
    if (f.hasAttribute("data-sent")) { e.preventDefault(); return; }
    f.setAttribute("data-sent", "");
    stash(f);
    f.setAttribute("aria-busy", "true");
    setTimeout(function () { f.removeAttribute("data-sent"); f.removeAttribute("aria-busy"); }, 3000);
  });

  /* --- the menu's sheet: Escape closes it, the page behind it waits --------------------------------------- */
  function menu() {
    var box = document.querySelector(".panel-shell > .admin-menu-toggle"), body = document.querySelector(".panel-body");
    if (!box || !body) return;
    var narrow = window.matchMedia("(max-width: 64rem)");
    function set() { body.inert = box.checked && narrow.matches; }
    box.addEventListener("change", function () {
      set();
      var first = box.checked && document.querySelector(".panel-rail .admin-nav a");
      if (first) setTimeout(function () { first.focus({ preventScroll: true }); }, 30);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && box.checked && narrow.matches && !document.querySelector("dialog[open]")) { box.checked = false; set(); box.focus(); }
    });
    window.addEventListener("resize", set);
    window.addEventListener("pageshow", function (e) { if (e.persisted) { box.checked = false; set(); } });
    set();
  }

  /* --- a word said by an answer that stays on the page (without the notifications module) ------------------ */
  document.addEventListener("nest:toast", function (e) {
    var to = document.getElementById("panel-notices");
    if (!to || document.getElementById("toasts")) return;
    ((e.detail && e.detail.items) || []).forEach(function (i) {
      var p = document.createElement("p");
      p.className = "notice " + ({ success: "ok", error: "danger", warning: "warn" }[i.level] || "info");
      p.setAttribute("role", i.level === "error" ? "alert" : "status");
      p.textContent = i.text;  // text, never markup
      to.appendChild(p);
      while (to.children.length > 5) to.removeChild(to.firstElementChild);
    });
  });

  function enhance(root) {
    all(root, ".admin-main .tabs, .admin-main.tabs").forEach(tabs);
    all(root, ".admin-main table").forEach(table);
    all(root, "details.confirm").forEach(question);
    all(root, "time.when").forEach(tell);
  }
  function start() {
    enhance(document);
    putBack();
    menu();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  document.addEventListener("htmx:load", function () { enhance(document); });  // what an answer brought in
})();
