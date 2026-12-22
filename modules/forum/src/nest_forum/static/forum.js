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
