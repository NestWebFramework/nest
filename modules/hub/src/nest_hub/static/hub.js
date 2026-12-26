// The hub's live side: messages as they come, unread counts, who is here, older messages, a
// message's menu over the room. Without it every link and form of the page works as it is.
// What others wrote is put in the page with textContent only.
(() => {
  const hub = document.querySelector("[data-hub]");
  if (!hub) return;
  const at = hub.dataset.hub, csrf = hub.dataset.csrf, most = Number(hub.dataset.most);
  const $ = (q) => hub.querySelector(q);
  const list = $(".hub-lines"), scroll = $(".hub-scroll"), form = $(".hub-say"), dialog = $(".hub-dialog");
  const live = !("older" in hub.dataset); // a page of older messages stays as it is

  const made = (what) => $(`template[data-of="${what}"]`).content.firstElementChild.cloneNode(true);
  const post = (url, data, more = {}) =>
    fetch(url, { method: "POST", body: data, headers: { "X-CSRF-Token": csrf, Accept: "application/json", ...more.headers }, keepalive: more.keepalive });

  function face(el, who) {
    const f = el.querySelector(".hub-face");
    f.className = `hub-face hub-tone-${who.tone}`;
    f.textContent = who.letter;
    el.querySelector(".hub-name").textContent = who.name;
    return el;
  }

  function build(m) {
    const li = face(made("line"), m), time = li.querySelector(".hub-time"), menu = li.querySelector(".hub-more");
    li.id = `m-${m.id}`;
    li.dataset.id = m.id;
    li.classList.toggle("hub-mine", !!m.mine);
    li.querySelector(".hub-team").hidden = !m.staff;
    time.dateTime = m.at;
    time.textContent = m.time;
    if (menu && m.mine) menu.remove();
    else if (menu) menu.href = `${at}/m/${m.id}`;
    const body = li.querySelector(".hub-body");
    for (const p of m.parts) {
      if (!p.href) { body.append(p.text); continue; }
      const a = document.createElement("a");
      Object.assign(a, { href: p.href, textContent: p.text, rel: "nofollow ugc noopener", target: "_blank" });
      body.append(a);
    }
    for (const c of m.cards) {
      const a = made("card");
      a.className = `hub-card hub-c-${c.colour}`;
      a.href = c.href;
      a.querySelector("b").textContent = c.title;
      a.querySelector("small").textContent = c.note;
      body.after(a);
    }
    return li;
  }

  const lines = () => (list ? [...list.querySelectorAll(".hub-line")] : []); // the list of rooms has none
  const last = () => Number(lines().at(-1)?.dataset.id || 0);
  const low = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
  const down = () => { scroll.scrollTop = scroll.scrollHeight; };
  const empty = () => { $(".hub-empty").hidden = lines().length > 0; };

  // a message in its place, by its number, once
  function put(m) {
    if (document.getElementById(`m-${m.id}`)) return;
    const li = build(m), next = lines().find((x) => Number(x.dataset.id) > m.id);
    if (!next && !m.mine && document.hidden && !list.querySelector(".hub-new")) list.append(made("new"));
    next ? next.before(li) : list.append(li);
    empty();
  }

  // --- read marks: said now and then, and as the page is left ---
  let told = last(), timer = 0;
  function tellRead(leaving) {
    clearTimeout(timer);
    timer = 0;
    if (!csrf || !live || !list || last() <= told) return;
    told = last();
    const data = new FormData();
    data.set("upto", told);
    post(`${at}/read`, data, { keepalive: leaving }).catch(() => {});
  }
  function looked() { // the end of the room is on the screen
    if (list && !document.hidden && low()) timer ||= setTimeout(tellRead, 8000);
  }

  // what the room holds now: what was missed comes, what is gone goes
  async function again() {
    const r = await fetch(`${at}/lines`, { headers: { Accept: "application/json" } });
    if (!r.ok) return;
    const now = (await r.json()).lines, stay = low(), ids = new Set(now.map((m) => m.id));
    const first = now.length ? now[0].id : 0;
    for (const li of lines()) if (Number(li.dataset.id) >= first && !ids.has(Number(li.dataset.id))) li.remove();
    now.forEach(put);
    empty();
    if (stay) down();
    looked();
  }

  // --- the live connection ---
  const events = live && new EventSource(`/_nest/events?topic=${hub.dataset.topic}`);
  if (events) {
    const on = (name, fn) => events.addEventListener(name, (e) => fn(e.data));
    const lost = $(".hub-offline");
    let trouble = 0;
    on("ready", () => { clearTimeout(trouble); trouble = 0; lost.hidden = true; if (list) again().catch(() => {}); });
    events.onerror = () => { trouble ||= setTimeout(() => { lost.hidden = false; }, 5000); }; // not at every blink
    addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); }); // back to a page kept asleep
    on("closed", () => { events.close(); location.reload(); }); // the account may read no more
    on("again", () => { if (list) again().catch(() => {}); });
    on("said", (data) => { const stay = low(); put(JSON.parse(data)); if (stay) down(); looked(); });
    on("gone", (data) => { for (const id of JSON.parse(data)) document.getElementById(`m-${id}`)?.remove(); empty(); });
    on("new", (room) => {
      const a = hub.querySelector(`a[data-room="${CSS.escape(room)}"]`), n = a?.querySelector(".hub-count");
      if (!n) return;
      const count = n.textContent.endsWith("+") ? most + 1 : (n.hidden ? 0 : Number(n.textContent)) + 1;
      n.textContent = count > most ? `${most}+` : count;
      n.hidden = false;
      a.classList.add("hub-unread");
    });
    on("here", (data) => {
      const { people, more } = JSON.parse(data), aside = $(".hub-here");
      if (!aside) return;
      aside.querySelector("ul").replaceChildren(...people.map((p) => face(made("face"), p)));
      const rest = aside.querySelector(".hub-rest");
      rest.hidden = !more;
      rest.querySelector("span").textContent = more;
    });
  }

  // --- a room ---
  if (list) {
    const first = list.querySelector(".hub-new");
    if (live) first ? first.scrollIntoView({ block: "center" }) : down();
    scroll.addEventListener("scroll", looked, { passive: true });
    document.addEventListener("visibilitychange", () => (document.hidden ? tellRead(true) : looked()));
    addEventListener("pagehide", () => tellRead(true));

    $(".hub-older")?.addEventListener("click", async (e) => {
      e.preventDefault();
      const link = e.currentTarget, top = lines()[0], from = scroll.scrollHeight - scroll.scrollTop;
      if (link.dataset.busy || !top) return;
      link.dataset.busy = "1";
      try {
        const r = await fetch(`${at}/lines?before=${top.dataset.id}`, { headers: { Accept: "application/json" } });
        if (!r.ok) throw new Error(r.status);
        const got = await r.json();
        list.prepend(...got.lines.map(build));
        link.hidden = !got.older;
        if (got.lines.length) link.href = `${at}?before=${got.lines[0].id}`;
        scroll.scrollTop = scroll.scrollHeight - from; // what was read stays where it was
      } catch { location.href = link.href; }
      delete link.dataset.busy;
    });
  }

  if (form) {
    const box = form.elements.body, error = $(".hub-error"), button = form.querySelector("button");
    const say = (text) => { error.textContent = text; error.hidden = !text; };
    box.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.shiftKey || e.isComposing || matchMedia("(pointer: coarse)").matches) return;
      e.preventDefault();
      form.requestSubmit();
    });
    form.addEventListener("submit", async (e) => {
      if (!live) return; // from the older messages: sent as a form, back to the latest
      e.preventDefault();
      if (button.disabled) return;
      button.disabled = true;
      try {
        const r = await post(form.action, new FormData(form));
        const got = await r.json().catch(() => ({}));
        if (r.ok) { box.value = ""; say(""); put(got); down(); looked(); }
        else if (got.error) say(got.error); // the text stays
        else form.submit(); // signed out meanwhile, say: the page itself tells it
      } catch { $(".hub-offline").hidden = false; }
      button.disabled = false;
      box.focus();
    });
  }

  // --- a message's menu: its page's content over the room ---
  async function show(r) {
    if (!r.headers.get("content-type")?.startsWith("text/html")) throw new Error(r.status);
    dialog.innerHTML = await r.text(); // the server's own page, escaped there
    if (!dialog.open) dialog.showModal();
  }
  hub.addEventListener("click", async (e) => {
    const more = e.target.closest(".hub-more");
    if (e.target === dialog || e.target.closest(".hub-dialog .hub-close")) { e.preventDefault(); dialog.close(); }
    if (!more || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    try { await show(await fetch(more.href, { headers: { "X-Nest-Embed": "content", Accept: "text/html" } })); }
    catch { location.href = more.href; }
  });
  dialog?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = new FormData(e.target, e.submitter);
    try { await show(await post(e.target.action, data, { headers: { "X-Nest-Embed": "content", Accept: "text/html" } })); }
    catch { dialog.close(); $(".hub-offline").hidden = false; }
  });
})();
