// The editor: a form's <textarea data-rich> becomes a small toolbar over an editable area (bold,
// italic, underline, struck, a heading, lists, a quote, a link); what it holds goes back into the
// textarea as HTML, which the server cleans. Without this script the textarea stays as it is.
// Another script puts HTML in through a "nest:insert" event on the textarea (a forum's quote).
// It starts on the page, on what htmx puts in, and on a page an application embeds
// (the "nest:embedded" event, its root given).
(() => {
  if (window.nestEditor) return;
  const WORDS = {
    ro: { b: "Îngroșat", i: "Cursiv", u: "Subliniat", s: "Tăiat", h: "Titlu", ul: "Listă", ol: "Listă numerotată",
          q: "Citat", a: "Legătură", x: "Fără podoabe", url: "Adresa legăturii (https://…)", empty: "Scrie ceva mai întâi." },
    en: { b: "Bold", i: "Italic", u: "Underline", s: "Strike", h: "Heading", ul: "List", ol: "Numbered list",
          q: "Quote", a: "Link", x: "Plain", url: "The link's address (https://…)", empty: "Write something first." },
  };
  const words = () => WORDS[(document.documentElement.lang || "ro").slice(0, 2)] || WORDS.ro;
  const BUTTONS = [
    ["b", "<b>B</b>", () => document.execCommand("bold")],
    ["i", "<i>I</i>", () => document.execCommand("italic")],
    ["u", "<u>U</u>", () => document.execCommand("underline")],
    ["s", "<s>S</s>", () => document.execCommand("strikeThrough")],
    ["h", "H", (area) => document.execCommand("formatBlock", false, blockOf(area) === "H3" ? "p" : "h3")],
    ["ul", "•", () => document.execCommand("insertUnorderedList")],
    ["ol", "1.", () => document.execCommand("insertOrderedList")],
    ["q", "“”", (area) => document.execCommand("formatBlock", false, blockOf(area) === "BLOCKQUOTE" ? "p" : "blockquote")],
    ["a", "↗", () => {
      const url = window.prompt(words().url, "https://");
      if (url && /^(https?:|mailto:|\/)/i.test(url.trim())) document.execCommand("createLink", false, url.trim());
    }],
    ["x", "⌫", () => { document.execCommand("removeFormat"); document.execCommand("formatBlock", false, "p"); }],
  ];
  function blockOf(area) {
    let n = window.getSelection()?.anchorNode;
    while (n && n !== area) {
      if (n.nodeType === 1 && /^(H3|BLOCKQUOTE|P|LI)$/.test(n.nodeName)) return n.nodeName;
      n = n.parentNode;
    }
    return "";
  }
  const escape = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const isHtml = (s) => /^\s*<(p|br|strong|b|em|i|u|s|h3|ul|ol|li|blockquote|a|div)\b/i.test(s || "");
  const fromPlain = (s) => (s || "").trim().split(/\n\s*\n/).filter(Boolean).map((p) => `<p>${escape(p).replace(/\n/g, "<br>")}</p>`).join("");

  function attach(ta) {
    if (ta.dataset.richOn) return;
    ta.dataset.richOn = "1";
    const w = words();
    const box = document.createElement("div");
    box.className = "rich";
    const bar = document.createElement("div");
    bar.className = "rich-bar";
    bar.setAttribute("role", "toolbar");
    const area = document.createElement("div");
    area.className = "rich-area";
    area.contentEditable = "true";
    area.setAttribute("role", "textbox");
    area.setAttribute("aria-multiline", "true");
    const label = ta.id && document.querySelector(`label[for="${CSS.escape(ta.id)}"]`);
    if (label) {
      if (!label.id) label.id = `${ta.id}-label`;
      area.setAttribute("aria-labelledby", label.id);
    }
    if (ta.placeholder) area.dataset.placeholder = ta.placeholder;
    area.style.minHeight = `${Math.max(3, Number(ta.rows) || 4) * 1.5}em`;
    area.innerHTML = isHtml(ta.value) ? ta.value : fromPlain(ta.value);
    for (const [key, face, act] of BUTTONS) {
      const b = document.createElement("button");
      b.type = "button";
      b.innerHTML = face;
      b.title = w[key];
      b.setAttribute("aria-label", w[key]);
      b.addEventListener("mousedown", (e) => e.preventDefault()); // the selection stays in the area
      b.addEventListener("click", () => { area.focus(); act(area); sync(); });
      bar.append(b);
    }
    // what goes back to the textarea: always in blocks (a line typed into an empty area is bare text
    // in some browsers; the server tells the editor's HTML from plain text by its first tag)
    const sync = () => {
      if (!area.textContent.trim()) { ta.value = ""; return; }
      const html = area.innerHTML.trim();
      ta.value = isHtml(html) ? html : `<p>${html}</p>`;
    };
    area.addEventListener("focus", () => { try { document.execCommand("defaultParagraphSeparator", false, "p"); } catch { /* an old browser */ } });
    area.addEventListener("input", sync);
    area.addEventListener("blur", sync);
    area.addEventListener("paste", (e) => {  // pasted as plain words (the page's styles never come along)
      e.preventDefault();
      document.execCommand("insertText", false, (e.clipboardData || window.clipboardData).getData("text/plain"));
    });
    const required = ta.required;
    ta.required = false;
    ta.hidden = true;
    ta.form?.addEventListener("submit", (e) => {
      sync();
      if (required && !ta.value) {
        e.preventDefault();
        e.stopImmediatePropagation();
        area.focus();
        area.dataset.empty = w.empty;
      }
    }, true);
    ta.form?.addEventListener("htmx:afterRequest", () => { if (!ta.value) area.innerHTML = ""; });
    // what another script puts in (a forum's quote): at the end, the caret after it
    ta.addEventListener("nest:insert", (e) => {
      area.insertAdjacentHTML("beforeend", String(e.detail || ""));
      area.focus();
      const r = document.createRange();
      r.selectNodeContents(area);
      r.collapse(false);
      const sel = window.getSelection();
      sel?.removeAllRanges();
      sel?.addRange(r);
      sync();
    });
    box.append(bar, area);
    ta.after(box);
  }

  window.nestEditor = (root) => (root || document).querySelectorAll("textarea[data-rich]").forEach(attach);
  const start = () => window.nestEditor(document);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
  document.addEventListener("nest:embedded", (e) => window.nestEditor(e.detail || document));
  document.addEventListener("htmx:afterSwap", (e) => window.nestEditor(e.target || document));
})();
