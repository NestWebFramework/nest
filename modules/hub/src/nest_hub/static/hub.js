// The hub's live side: messages as they come, unread counts, who is here, older messages, a
// message's menu over the room. Without it every link and form of the page works as it is.
// What others wrote is put in the page with textContent only.
(() => {
  const hub = document.querySelector("[data-hub]");
  if (!hub) return;
  const at = hub.dataset.hub, csrf = hub.dataset.csrf, most = Number(hub.dataset.most);
  const $ = (q) => hub.querySelector(q);
  const list = $(".hub-lines"), scroll = $(".hub-scroll"), form = $(".hub-say"), dialog = $(".hub-dialog"), below = $(".hub-down");
  const live = !("older" in hub.dataset); // a page of older messages stays as it is

  const made = (what) => $(`template[data-of="${what}"]`).content.firstElementChild.cloneNode(true);
  const post = (url, data, more = {}) =>
    fetch(url, { method: "POST", body: data, headers: { "X-CSRF-Token": csrf, Accept: "application/json", ...more.headers }, keepalive: more.keepalive });

  function face(el, who) {
    const f = el.querySelector(".hub-face");
    f.className = who.icon ? "hub-face" : `hub-face hub-tone-${who.tone}`;
    f.replaceChildren(who.icon ? icon(who.icon) : who.letter);
    el.querySelector(".hub-name").textContent = who.name;
    return el;
  }

  function icon(i) {
    const svg = made("icon"), ground = svg.firstElementChild, box = i.box.split(" ");
    svg.setAttribute("viewBox", i.box);
    ["x", "y", "width", "height"].forEach((side, n) => ground.setAttribute(side, box[n]));
    ground.setAttribute("fill", i.colour);
    svg.lastElementChild.setAttribute("d", i.path);
    return svg;
  }

  // a mark's text: one string, or one for each language
  function mark(k) {
    const el = made("mark"), text = typeof k.text === "string" ? k.text : k.text[document.documentElement.lang] || Object.values(k.text)[0];
    el.className = `hub-mark hub-c-${k.colour}`;
    el.title = text;
    el.setAttribute("aria-label", text);
    return el;
  }

  function build(m) {
    const li = face(made("line"), m), time = li.querySelector(".hub-time"), menu = li.querySelector(".hub-more");
    li.id = `m-${m.id}`;
    li.dataset.id = m.id;
    li.classList.toggle("hub-mine", !!m.mine);
    li.querySelector(".hub-team").hidden = !m.staff;
    li.querySelector(".hub-marks").append(...m.marks.map(mark));
    time.dateTime = m.at;
    time.textContent = m.time;
    if (menu && m.mine) menu.remove();
    else if (menu) menu.href = `${at}/m/${m.id}`;
    const name = li.querySelector("a.hub-name"); // where members may write to each other
    if (name && !m.mine) name.href = `${at}/m/${m.id}`;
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

  const lines = () => (list ? [...list.querySelectorAll(".hub-line:not(.hub-sending)")] : []); // the list of rooms has none
  const last = () => Number(lines().at(-1)?.dataset.id || 0);
  const low = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
  const down = () => { scroll.scrollTop = scroll.scrollHeight; };
  // a message came: the end stays in sight; one who reads further up is told of it instead
  const came = (stay, m) => { if (stay) down(); else if (!m || !m.mine) below.hidden = false; };
  const empty = () => { $(".hub-empty").hidden = !!$(".hub-line"); };

  // a message in its place, by its number, once
  function put(m) {
    if (document.getElementById(`m-${m.id}`)) return;
    const li = build(m), next = lines().find((x) => Number(x.dataset.id) > m.id);
    if (!next && !m.mine && document.hidden && !list.querySelector(".hub-new")) list.append(made("new"));
    const after = next || $(".hub-sending"); // one's own, not yet there, stay last
    after ? after.before(li) : list.append(li);
    empty();
  }

  let sending = 0; // one's own messages on their way
  const held = []; // ...and those of them the live connection told first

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
    if (list && low()) below.hidden = true;
    if (list && !document.hidden && low()) timer ||= setTimeout(tellRead, 8000);
  }

  // what the room holds now: what was missed comes, what is gone goes. The answer is as old as the question: what came to
  // the page meanwhile, one's own message above all, is not in it and stays
  async function again() {
    const had = new Set(lines());
    const r = await fetch(`${at}/lines`, { headers: { Accept: "application/json" } });
    if (!r.ok) return;
    const got = await r.json(), now = got.lines, stay = low(), ids = new Set(now.map((m) => m.id));
    const first = now.length ? now[0].id : 0, was = last(), older = $(".hub-older");
    // away so long that there may be others between: begun again from here
    if (got.older && first > Number(lines()[0]?.dataset.id || 0) && !document.getElementById(`m-${first}`)) {
      for (const li of lines()) if (Number(li.dataset.id) < first) li.remove();
      list.querySelector(".hub-new")?.remove();
      older.href = `${at}?before=${first}`;
      older.hidden = false;
    }
    for (const li of had) if (Number(li.dataset.id) >= first && !ids.has(Number(li.dataset.id))) li.remove();
    now.forEach(put);
    empty();
    if (stay || last() > was) came(stay);
    looked();
  }

  // the rooms' own page: the last word in each, as it is now
  let asked = 0;
  function lately() {
    const ul = $(".hub-latest ul");
    if (!ul?.offsetParent) return; // (a phone shows the rooms alone)
    asked ||= setTimeout(async () => {
      asked = 0;
      const r = await fetch(location.href, { headers: { Accept: "text/html" } }).catch(() => null);
      const now = r?.ok && new DOMParser().parseFromString(await r.text(), "text/html").querySelector(".hub-latest ul");
      if (now) ul.replaceWith(now);
    }, 1500);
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
    on("said", (data) => {
      const m = JSON.parse(data), stay = low();
      if (m.mine && sending) { held.push(m); return; } // its own answer is on the way
      put(m);
      came(stay, m);
      looked();
    });
    on("gone", (data) => { for (const id of JSON.parse(data)) document.getElementById(`m-${id}`)?.remove(); empty(); });
    on("new", (room) => {
      lately();
      const a = hub.querySelector(`a[data-room="${CSS.escape(room)}"]`), n = a?.querySelector(".hub-count");
      if (!n) return;
      const count = n.textContent.endsWith("+") ? most + 1 : (n.hidden ? 0 : Number(n.textContent)) + 1;
      n.textContent = count > most ? `${most}+` : count;
      n.hidden = false;
      a.classList.add("hub-unread");
    });
    // a phone woken, or on another network: the connection may be dead without knowing it
    let slept = 0;
    const woken = () => { if (list) again().catch(() => {}); else lately(); };
    addEventListener("online", woken);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) slept = Date.now();
      else if (Date.now() - slept > 30000) woken();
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
    const rooms = $(".hub-rooms"), here = rooms.querySelector("[aria-current]"); // in sight in a long list
    if (here) rooms.scrollTop = here.offsetTop + here.offsetHeight + 12 - rooms.offsetTop - rooms.clientHeight;
    const first = list.querySelector(".hub-new");
    if (live) first ? first.scrollIntoView({ block: "center" }) : down();
    let end = low(); // the last message stays in sight when a phone's keyboard opens
    scroll.addEventListener("scroll", () => { end = low(); looked(); }, { passive: true });
    new ResizeObserver(() => { if (end) down(); }).observe(scroll);
    document.addEventListener("visibilitychange", () => (document.hidden ? tellRead(true) : looked()));
    addEventListener("pagehide", () => tellRead(true));

    below.addEventListener("click", () => { down(); looked(); });

    $(".hub-older").addEventListener("click", async (e) => {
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
    const box = form.elements.body, error = $(".hub-error");
    const say = (text) => { error.textContent = text; error.hidden = !text; };
    box.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.shiftKey || e.isComposing || matchMedia("(pointer: coarse)").matches) return;
      e.preventDefault();
      form.requestSubmit();
    });
    // the writing box keeps the focus as Send is pressed: else a phone's keyboard begins to close under the finger, the page
    // moves, and the tap falls beside the button (nothing was sent, until the second one)
    form.querySelector("button").addEventListener("mousedown", (e) => e.preventDefault());
    // shown at once, faint until it is there; one that did not go says so and may be sent again
    async function send(body, li) {
      li.classList.remove("hub-unsent");
      li.querySelector(".hub-failed")?.remove();
      try {
        const data = new FormData();
        data.set("body", body);
        const r = await post(form.action, data);
        const got = await r.json().catch(() => ({}));
        if (r.ok && got.id) { li.remove(); put(got); say(""); }
        else if (got.error) { li.remove(); say(got.error); box.value ||= body; } // the text stays
        else if (r.ok || r.status >= 500) throw new Error(r.status); // not the site's answer, or it is starting again
        else { box.value = body; form.submit(); } // signed out meanwhile, say: the page itself tells it
      } catch {
        const failed = made("failed");
        failed.querySelector("button").addEventListener("click", () => queue(body, li));
        li.classList.add("hub-unsent");
        li.querySelector(".hub-said").append(failed);
      }
      if (!--sending) held.splice(0).forEach(put);
      empty();
      down();
      looked();
    }
    let turn = Promise.resolve(); // one after another, as they were written
    const queue = (body, li) => { sending++; turn = turn.then(() => send(body, li)); };
    form.addEventListener("submit", (e) => {
      if (!live) return; // from the older messages: sent as a form, back to the latest
      e.preventDefault();
      const body = box.value.trim(), li = made("mine");
      box.value = "";
      box.focus();
      if (!body) return;
      li.querySelector(".hub-body").textContent = body;
      list.append(li);
      empty();
      down();
      queue(body, li);
    });
  }

  // --- a message's menu: its page's content over the room ---
  async function show(r) {
    if (!r.headers.get("content-type")?.startsWith("text/html")) throw new Error(r.status);
    dialog.innerHTML = await r.text(); // the server's own page, escaped there
    if (!dialog.open) dialog.showModal();
    dialog.querySelector("[autofocus]")?.focus(); // not its first box: a phone's keyboard would cover it
  }
  hub.addEventListener("click", async (e) => {
    const more = e.target.closest(".hub-more, a.hub-name[href]");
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
