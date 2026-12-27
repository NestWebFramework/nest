// A post one sent comes back with the reply itself (out of band), so it shows at once even when
// the live stream is down; the stream brings the same post too, before it or after it. Whichever
// comes second is not added.
document.addEventListener("htmx:sseBeforeMessage", (e) => {
  const m = /id="(post-\d+)"/.exec((e.detail && e.detail.data) || "");
  if (m && document.getElementById(m[1])) e.preventDefault();
});
document.addEventListener("htmx:oobBeforeSwap", (e) => {
  const post = e.detail?.target?.id === "posts" && e.detail.fragment?.querySelector?.('[id^="post-"]');
  if (post && document.getElementById(post.id)) e.detail.shouldSwap = false;
});

// Quote: a post's words (those selected in it, else the whole of it, without the quotes it
// holds) go into the reply, under its author's name and a link back to it. With the editor,
// as a quote block; without, as lines starting with "> ". Shown only where one may reply.
(() => {
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const MAX = 600;
  function wordsOf(post) {
    const body = post.querySelector(".post-body");
    if (!body) return "";
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed && body.contains(sel.anchorNode) && body.contains(sel.focusNode)) return sel.toString().trim();
    const copy = body.cloneNode(true);
    copy.querySelectorAll("blockquote").forEach((q) => q.remove());  // never a quote of a quote
    return (copy.innerText || copy.textContent || "").trim();
  }
  function show(root) {
    const reply = document.getElementById("reply-body");
    (root || document).querySelectorAll(".forum-quote").forEach((b) => { b.hidden = !reply; });
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest?.(".forum-quote");
    if (!b) return;
    const post = b.closest(".post");
    const ta = document.getElementById("reply-body");
    if (!post || !ta) return;
    let text = wordsOf(post);
    if (text.length > MAX) text = text.slice(0, MAX).replace(/\s+\S*$/, "") + " …";
    const who = post.querySelector(".post-author")?.textContent.trim() || "";
    const wrote = document.getElementById("posts")?.dataset.wrote || "wrote";
    const href = b.dataset.href || "";
    if (ta.dataset.richOn) {
      const paras = text.split(/\n\s*\n/).filter(Boolean).map((p) => `<p>${esc(p).replace(/\n/g, "<br>")}</p>`).join("");
      const html = `<blockquote><p><a href="${esc(href)}">${esc(who)}</a> ${esc(wrote)}:</p>${paras}</blockquote><p><br></p>`;
      ta.dispatchEvent(new CustomEvent("nest:insert", { detail: html }));
    } else {
      const lines = [`${who} ${wrote}:`, ...text.split("\n")].map((l) => `> ${l}`).join("\n");
      ta.value = `${ta.value ? ta.value.replace(/\s*$/, "\n\n") : ""}${lines}\n\n`;
      ta.focus();
    }
    document.getElementById("reply")?.scrollIntoView({ block: "center", behavior: "smooth" });
  });
  const start = () => show(document);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
  document.addEventListener("nest:embedded", (e) => show(e.detail || document));  // in an application's book
  document.addEventListener("htmx:afterSwap", () => show(document));
  document.addEventListener("htmx:sseMessage", () => show(document));  // a post arriving live
})();

// Answers beside the posts (the setting `answers`). Answer opens the box where one reads, at the bottom of the window (the
// stylesheet's .forum-near), with the post's name and first words over it; the server puts the words in when it is sent. What
// one typed stays whatever post is chosen. Without this script the link does the same by a page.
(() => {
  const box = () => document.querySelector("form.forum-reply");
  const near = ".forum-answer, .forum-answering-off, .forum-sign, .forum-sign-add > summary, .forum-reply button";
  let picked = null; // what was selected as the press began: the press itself may undo it
  const selection = () => {
    const sel = window.getSelection(), at = sel && !sel.isCollapsed && sel.anchorNode?.parentElement?.closest(".forum-p");
    const words = at && at.querySelector(".post-body");
    picked = words && words.contains(sel.anchorNode) && words.contains(sel.focusNode) ? { id: at.id, text: sel.toString().trim().slice(0, 600) } : null;
  };
  document.addEventListener("pointerdown", selection, true);
  // a button near the box does not take the focus from it: the keyboard would go, and the page would move under the finger
  document.addEventListener("mousedown", (e) => {
    if (document.activeElement?.closest?.("form.forum-reply") && e.target.closest?.(near)) e.preventDefault();
  });
  const begins = (post) => {
    const words = post.querySelector(".post-body").cloneNode(true);
    words.querySelectorAll("blockquote").forEach((q) => q.remove());
    for (const br of words.querySelectorAll("br, p + p")) br.before(" ");
    const text = words.textContent.replace(/\s+/g, " ").trim();
    return text.length > 90 ? text.slice(0, 90).replace(/\s+\S*$/, "") + "…" : text;
  };
  // what a post and the strip have of whose they are: a class with a number, and the colour of their icon (for a stylesheet)
  const toned = (el) => [...el.classList].find((c) => c.startsWith("forum-tone-"));
  const asked = (post) => {
    for (const p of document.querySelectorAll(".forum-p-asked")) p.classList.remove("forum-p-asked");
    post?.classList.add("forum-p-asked");
  };
  const fill = (form, id, who, words, chosen, post) => {
    const strip = form.querySelector(".forum-answering"), had = toned(strip);
    if (had) strip.classList.remove(had);
    if (post && toned(post)) strip.classList.add(toned(post));
    if (post?.dataset.ink) strip.dataset.ink = post.dataset.ink; else delete strip.dataset.ink;
    asked(post);
    strip.hidden = !id;
    form.querySelector(".forum-answering-who").textContent = who;
    form.querySelector(".forum-answering-words").textContent = chosen || words;
    form.elements.quote.value = id;
    form.elements.quoted.value = chosen;
    if (id) form.elements.body.setAttribute("aria-describedby", "reply-for"); else form.elements.body.removeAttribute("aria-describedby");
  };
  document.addEventListener("click", (e) => {
    for (const d of document.querySelectorAll(".forum-more[open]")) if (!d.contains(e.target)) d.open = false;
    const link = e.target.closest?.(".forum-answer, .forum-answering-off, .forum-copy, .forum-sent a");
    if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
    const form = box();
    if (link.matches(".forum-copy")) {
      if (!navigator.clipboard) return;
      e.preventDefault();
      navigator.clipboard.writeText(link.href).then(() => { link.textContent = link.dataset.copied; }, () => { location.href = link.href; });
    } else if (link.matches(".forum-sent a")) {
      const post = document.getElementById(`post-${link.dataset.post}`);
      if (!post) return;
      e.preventDefault();
      post.scrollIntoView({ block: "center" });
      link.parentElement.textContent = "";
    } else if (form && link.matches(".forum-answering-off")) {
      e.preventDefault();
      fill(form, "", "", "", "");
      form.classList.remove("forum-near");
    } else if (form) {
      const post = link.closest(".forum-p");
      e.preventDefault();
      document.getElementById("forum-sent")?.replaceChildren();
      if (post) fill(form, link.dataset.post, post.querySelector(".post-author").textContent.trim(), begins(post), picked?.id === post.id ? picked.text : "", post);
      form.classList.add("forum-near");
      const ta = document.getElementById("reply-body");
      if (!ta.dataset.richOn) ta.focus({ preventScroll: true });
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const open = document.querySelector(".forum-more[open]");
    if (open) { open.open = false; open.querySelector("summary").focus(); }
    else if (document.activeElement?.closest?.("form.forum-near")) box().classList.remove("forum-near");
  });
  // the box comes back from the server: one refused stays where it was, to be sent again
  // what was typed since it was sent is put back: all of it over a refusal, else without what went
  let was = false, sent = null, typed = null;
  document.addEventListener("htmx:beforeRequest", (e) => { if (e.detail.elt === box()) sent = e.detail.elt.elements.body.value; });
  document.addEventListener("htmx:beforeSwap", (e) => {
    if (e.detail.target?.id !== "reply") return;
    const form = box(), ta = form?.elements.body;
    was = !!form?.classList.contains("forum-near");
    typed = ta && sent !== null && !ta.dataset.richOn && ta.value !== sent ? ta.value : null;
  });
  document.addEventListener("htmx:afterSettle", (e) => {
    // the signs were drawn anew after a press: who goes by keyboard goes on from there (and never away from the box)
    const id = e.detail.target?.id || "";
    if (id.startsWith("signs-") && document.activeElement === document.body) document.getElementById(`sign-${id.slice(6)}-add`)?.focus({ preventScroll: true });
    if (id !== "reply") return; // (a post that comes live settles too, also between these two)
    const form = box(), refused = form?.querySelector("[role=alert]");
    if (!form?.elements.quote?.value) asked(null); // sent
    if (form && typed !== null) {
      form.elements.body.value = !refused && typed.startsWith(sent) ? typed.slice(sent.length).trimStart() : typed;
      if (was) form.classList.add("forum-near");
    }
    typed = null;
    if (was && refused) {
      form.classList.add("forum-near");
      document.getElementById("reply-body").focus({ preventScroll: true });
    }
    was = false;
  });
  // a post that came live and is not for this reader any more (hidden meanwhile): its place goes too
  document.addEventListener("htmx:beforeOnLoad", (e) => {
    if (e.detail.elt?.matches?.(".forum-coming") && e.detail.xhr.status === 404) { e.preventDefault(); e.detail.elt.remove(); }
  });
})();

// Notices on this device (the forum's settings): the browser subscribed with the push module
// (its service worker shows them), its address given to the forum for this member.
(() => {
  const box = document.querySelector(".forum-push");
  if (!box || !("serviceWorker" in navigator) || !("PushManager" in window)) return;
  box.hidden = false;
  const on = box.querySelector(".forum-push-on"), off = box.querySelector(".forum-push-off"), said = box.querySelector(".forum-push-said");
  const csrf = document.cookie.split("; ").find((c) => c.startsWith("nest_csrf="))?.split("=")[1] || "";
  const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify(body), credentials: "same-origin" });
  const key = (b64) => { const s = atob((b64 + "===".slice((b64.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/")); return Uint8Array.from(s, (c) => c.charCodeAt(0)); };
  const show = (sub) => { on.hidden = !!sub; off.hidden = !sub; };
  navigator.serviceWorker.getRegistration().then((reg) => reg?.pushManager.getSubscription()).then((sub) => show(sub && box.dataset.on ? sub : null)).catch(() => {});
  on.addEventListener("click", async () => {
    try {
      const reg = await navigator.serviceWorker.ready;
      if ((await Notification.requestPermission()) !== "granted") { said.textContent = "✕"; return; }
      const k = await (await fetch(`${box.dataset.push}/cheie`)).json();
      const sub = (await reg.pushManager.getSubscription()) || (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key(k.key) }));
      await post(`${box.dataset.push}/abonare`, sub.toJSON());
      await post(`${box.dataset.forum}/push`, { endpoint: sub.endpoint });
      show(sub); said.textContent = "✓";
    } catch (e) { said.textContent = String(e).slice(0, 120); }
  });
  off.addEventListener("click", async () => {
    const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription();
    if (sub) await post(`${box.dataset.forum}/push`, { endpoint: sub.endpoint, off: true });
    show(null); said.textContent = "✓";
  });
})();
