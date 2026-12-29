// The hub's live side: messages as they come, unread counts, who is here, older messages, a
// message's menu over the room. Without it every link and form of the page works as it is.
// What others wrote is put in the page with textContent only. Where messages may be answered, signed and corrected, each line has
// a "v", greater with each change, and a "key", another whenever it is shown otherwise (lines.told).
(() => {
  const hub = document.querySelector("[data-hub]");
  if (!hub) return;
  const at = hub.dataset.hub, csrf = hub.dataset.csrf, most = Number(hub.dataset.most);
  const $ = (q) => hub.querySelector(q);
  const list = $(".hub-lines"), scroll = $(".hub-scroll"), form = $(".hub-say"), dialog = $(".hub-dialog"), below = $(".hub-down");
  const live = !("older" in hub.dataset); // a page of older messages stays as it is
  const days = hub.dataset.days && JSON.parse(hub.dataset.days); // the words of a day, where messages are grouped
  const late = "now" in hub.dataset ? Date.parse(hub.dataset.now) - Date.now() : 0; // (a clock that is wrong)
  const byId = (id) => document.getElementById(`m-${id}`);

  const made = (what) => $(`template[data-of="${what}"]`).content.firstElementChild.cloneNode(true);
  const post = (url, data, more = {}) =>
    fetch(url, { method: "POST", body: data, headers: { "X-CSRF-Token": csrf, Accept: "application/json", ...more.headers }, keepalive: more.keepalive });

  function face(el, who) {
    const f = el.querySelector(".hub-face");
    f.className = who.icon ? "hub-face" : `hub-face hub-tone-${who.tone}`;
    f.replaceChildren(who.icon ? icon(who.icon) : who.letter);
    const name = el.querySelector(".hub-name");
    name.textContent = who.name;
    if (who.page) { // a member with a page of their own: its card is shown over the room
      const a = Object.assign(document.createElement("a"), { className: "hub-name", dir: "auto", href: who.page, textContent: who.name });
      a.dataset.card = "";
      name.replaceWith(a);
    }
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
    if (days) { li.dataset.day = m.day; li.dataset.by = `${m.tone} ${m.name}`; }
    li.querySelector(".hub-team").hidden = !m.staff;
    li.querySelector(".hub-marks").append(...m.marks.map(mark));
    time.dateTime = m.at;
    time.textContent = m.time;
    if (menu && m.mine && !m.key) menu.remove();
    else if (menu) menu.href = `${at}/m/${m.id}`;
    const name = li.querySelector("a.hub-name"); // where members may write to each other
    if (name && !m.mine && !m.page) name.href = `${at}/m/${m.id}`;
    const body = li.querySelector(".hub-body"), first = li.querySelector(".hub-first");
    if (first) first.hidden = !m.first;
    if (m.alone) body.classList.add("smileys-only");
    const say = (p, node) => { // a piece marked bold, slanted, struck
      for (const s of [...(p.style || "")].reverse()) { const el = document.createElement({ b: "strong", i: "em", s: "s" }[s]); el.append(node); node = el; }
      body.append(node);
    };
    for (const p of m.parts) {
      if (p.named) {
        const who = document.createElement("bdi");
        Object.assign(who, { className: p.named === "me" ? "hub-named hub-named-me" : "hub-named", textContent: p.text });
        say(p, who);
        continue;
      }
      if (!p.href) { say(p, p.text); continue; }
      const a = document.createElement("a");
      Object.assign(a, { href: p.href, textContent: p.text, rel: "nofollow ugc noopener", target: "_blank" });
      say(p, a);
    }
    for (const c of m.cards) {
      const a = made("card");
      a.className = `hub-card hub-c-${c.colour}`;
      a.href = c.href;
      a.querySelector("b").textContent = c.title;
      a.querySelector("small").textContent = c.note;
      body.after(a);
    }
    if (m.key) known(li, m, body);
    tappable(li);
    return li;
  }

  // a finger near a sign is taken by some browsers for one on it, unless the text it is on hears taps as well
  const tappable = (li) => li.querySelector(".hub-body").addEventListener("click", () => {});

  // --- where a message may be answered, signed, corrected ---
  function known(li, m, body) {
    const { signs, edit_until: until, reply } = m.may;
    Object.assign(li.dataset, { v: m.v, key: m.key, ...(signs.length && { signs: signs.join(" ") }), ...(until && { until }), ...(reply && { answer: "" }), ...(m.typed && { typed: m.typed }) });
    ink(li, m.icon?.colour);
    li.querySelector(".hub-edited").hidden = !m.edited;
    if (m.quote) body.before(quoted(m.quote));
    if (m.signs.length) li.querySelector(".hub-said").append(signed(m));
  }

  const ink = (el, colour) => { if (colour) el.dataset.ink = colour; else delete el.dataset.ink; };

  function quoted(q) {
    const el = made(`quote-${q.state}`);
    el.dataset.of = q.id;
    if (q.state !== "there") return el;
    el.href = `${at}?around=${q.id}#m-${q.id}`;
    el.classList.toggle("hub-quote-mine", q.mine);
    ink(el, q.ink);
    return quoting(el, q);
  }

  function quoting(el, q) {
    el.dataset.v = q.v;
    el.querySelector("b").textContent = q.name;
    el.querySelector(".hub-quote-words").textContent = q.text;
    el.querySelector(".hub-edited").hidden = !q.edited;
    return el;
  }

  function signed(m) {
    const el = made("signs"), who = el.querySelector(".hub-signers"); // (a visitor has numbers alone)
    const all = m.signs.map((s) => {
      const press = who && (s.mine || m.may.signs.includes(s.sign)), one = made(`${press ? "press" : "sign"}-${s.sign}`);
      one.classList.toggle("hub-sign-mine", s.mine);
      one.querySelector(".hub-sign-n").textContent = s.n;
      one.setAttribute("aria-label", `${one.title}, ${s.n}`);
      if (press) one.setAttribute("aria-pressed", s.mine);
      return one;
    });
    if (!who) { el.replaceChildren(...all); return el; }
    who.before(...all);
    who.href = `${at}/m/${m.id}/signs`;
    el.action = `${at}/m/${m.id}`;
    return el;
  }

  // a line drawn anew in its place: only what differs is touched, so that what one reads, selects or has the focus on stays
  function redo(li, m) {
    const fresh = build(m), was = li.querySelector(".hub-said"), now = fresh.querySelector(".hub-said"), on = document.activeElement;
    const focus = was.contains(on) && (on.value ? `.hub-sign[value="${CSS.escape(on.value)}"]` : on.classList[0] && `.${on.classList[0]}`);
    li.classList.toggle("hub-mine", fresh.classList.contains("hub-mine"));
    for (const k of ["v", "key", "signs", "until", "answer", "typed", "ink", "day", "by"]) if (k in fresh.dataset) li.dataset[k] = fresh.dataset[k]; else delete li.dataset[k];
    const [face, other] = [li, fresh].map((x) => x.querySelector(".hub-face"));
    if (!face.isEqualNode(other)) face.replaceWith(other);
    const a = [...was.children], b = [...now.children];
    let next = null;
    while (a.length && b.length && a[0].isEqualNode(b[0])) { a.shift(); b.shift(); }
    while (a.length && b.length && a.at(-1).isEqualNode(b.at(-1))) { next = a.pop(); b.pop(); }
    if (!next && a.length) next = a.at(-1).nextElementSibling;
    for (const x of a) x.remove();
    for (const x of b) was.insertBefore(x, next);
    if (focus && !was.contains(document.activeElement)) (was.querySelector(focus) || was.querySelector(".hub-more"))?.focus({ preventScroll: true });
    if (opened === li) dress();
  }

  // --- what the page knows, whatever comes later ---
  // Every question has the moment it was asked: an answer does not bring back what went since, nor older words than those heard
  let tick = 0;
  const went = new Map(), heard = new Map(); // of a message: when it went; what one that answers it quotes of it now
  function fits(m, since) {
    if ((went.get(m.id) || 0) > since) return null;
    const q = m.quote;
    if (q && q.state !== "gone" && (went.get(q.id) || 0) > since) return { ...m, quote: { id: q.id, state: "gone" } };
    const now = q?.state === "there" && heard.get(q.id);
    return now && now.v > q.v ? { ...m, quote: { ...q, ...now } } : m;
  }

  function short(text) { // as the server cuts it (nest_chat.view.cut): never within an emoji of several
    const all = [...text.replace(/\s+/g, " ").trim()], flag = (ch) => /^[\u{1f1e6}-\u{1f1ff}]$/u.test(ch);
    if (all.length <= 90) return all.join("");
    let end = 89, flags;
    while (end && (/^(?:\u200d|[\u{1f3fb}-\u{1f3ff}\u{e0020}-\u{e007f}]|\p{Mn}|\p{Me})$/u.test(all[end]) || all[end - 1] === "\u200d")) if (89 - --end > 80) break;
    if (89 - end > 80) end = 89;
    for (flags = end; flags && flag(all[flags - 1]);) flags--;
    if ((end - flags) % 2 && flag(all[end])) end--;
    return `${all.slice(0, end).join("").trimEnd()}…`;
  }

  // a message as told at a moment: put in its place (add), or drawn anew where it is
  function take(m, since, add) {
    if (!(m = fits(m, since))) return;
    const li = byId(m.id);
    if (!li) { if (add) put(m); }
    else if (m.key && m.v >= Number(li.dataset.v) && m.key !== li.dataset.key) redo(li, m);
    if (!m.key || (heard.get(m.id)?.v ?? -1) >= m.v) return;
    const now = { v: m.v, name: m.name, text: short(m.parts.map((p) => p.text).join("")), edited: m.edited };
    heard.set(m.id, now);
    for (const el of list.querySelectorAll(`a.hub-quote[data-of="${m.id}"]`)) if (Number(el.dataset.v) < m.v) quoting(el, now);
  }

  function leave(ids) {
    for (const id of ids) {
      went.set(id, ++tick);
      const li = byId(id);
      if (li && opened === li) offer(null);
      li?.remove();
      for (const el of list?.querySelectorAll(`.hub-quote[data-of="${id}"]`) || []) el.replaceWith(quoted({ id, state: "gone" }));
      lost(id);
    }
    settle();
  }

  const lines = () => (list ? [...list.querySelectorAll(".hub-line:not(.hub-sending)")] : []); // the list of rooms has none
  const last = () => Number(lines().at(-1)?.dataset.id || 0);
  const low = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
  const down = () => { scroll.scrollTop = scroll.scrollHeight; };
  const empty = () => { $(".hub-empty").hidden = !!$(".hub-line"); };

  // the page changed by fn: at its end the end stays in sight; further up, what one reads stays where it is. Whether it was at the end
  function still(fn) {
    const stay = low(), top = scroll.getBoundingClientRect().top;
    const seen = stay ? [] : lines().map((li) => [li, li.getBoundingClientRect()]).filter(([, r]) => r.bottom > top);
    fn();
    const kept = seen.find(([li]) => li.isConnected);
    if (stay) down();
    else if (kept) scroll.scrollTop += kept[0].getBoundingClientRect().top - kept[1].top;
    return stay;
  }

  // while something is pressed nothing moves under the finger: what comes meanwhile waits for the release
  let pressed = 0, finger = false;
  const waiting = [];
  const calm = (fn) => { if (pressed) waiting.push(fn); else fn(); };
  const released = () => { clearTimeout(pressed); pressed = 0; waiting.splice(0).forEach((fn) => fn()); };
  addEventListener("pointerdown", (e) => { finger = e.pointerType === "touch"; clearTimeout(pressed); pressed = setTimeout(released, 2000); }, true);
  for (const end of ["pointerup", "pointercancel"]) addEventListener(end, () => setTimeout(released, 50), true);

  // --- messages in groups, by days ---
  const dayOf = (ms) => {
    const said = Object.fromEntries(new Intl.DateTimeFormat("en", { timeZone: days.zone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(ms).map((p) => [p.type, p.value]));
    return `${said.year}-${said.month}-${said.day}`;
  };
  function dated(day, today) { // as the server says it (lines.date)
    const at = Date.parse(day), ago = (Date.parse(today) - at) / 86400000, d = new Date(at);
    if (ago === 0 || ago === 1) return ago ? days.yesterday : days.today;
    const said = { weekday: days.days[(d.getUTCDay() + 6) % 7], day: d.getUTCDate(), month: days.months[d.getUTCMonth()], year: d.getUTCFullYear() };
    return (day.slice(0, 4) === today.slice(0, 4) ? days.form : days.with_year).replace(/\{(\w+)\}/g, (_, k) => said[k]);
  }
  // each line keeps its whole head: whether that is seen, and whether a day begins over it, comes from the line before it (as lines.places)
  function arrange() {
    const today = dayOf(Date.now() + late), at = (li) => Date.parse(li.querySelector(".hub-time").dateTime);
    let was = null;
    for (const li of list.querySelectorAll(".hub-line")) {
      const between = [];
      for (let x = li.previousElementSibling; x && !x.matches(".hub-line"); x = x.previousElementSibling) between.push(x);
      const same = was?.dataset.day === li.dataset.day;
      let [day, ...others] = between.filter((x) => x.matches(".hub-day"));
      if (same) day?.remove();
      else {
        if (!day) (between.at(-1) || li).before(day = made("day"));
        const said = dated(li.dataset.day, today), text = day.firstElementChild;
        if (text.textContent !== said) text.textContent = said;
      }
      for (const x of others) x.remove();
      const follows = same && !between.some((x) => x.matches(".hub-new")) && was.dataset.by === li.dataset.by && Math.abs(at(li) - at(was)) <= 300000;
      li.classList.toggle("hub-follows", follows);
      was?.classList.toggle("hub-followed", follows);
      was = li;
    }
    was?.classList.remove("hub-followed");
    while (list.lastElementChild?.matches(".hub-day")) list.lastElementChild.remove();
  }

  // the last message of somebody else says that it may be answered
  function latest() {
    const li = live && lines().reverse().find((x) => "answer" in x.dataset && !x.matches(".hub-mine")), have = list.querySelector(".hub-reply");
    if (have?.parentElement === (li || null)) return;
    have?.remove();
    if (!li) return;
    const a = made("reply");
    a.href = `${at}?answer=${li.dataset.id}#hub-say`;
    li.append(a);
  }

  function settle() {
    if (!list) return;
    if (days) arrange();
    if (hub.querySelector('template[data-of="reply"]')) latest();
    empty();
  }

  // a message in its place, by its number, once
  function put(m) {
    if (byId(m.id)) return;
    const li = build(m), next = lines().find((x) => Number(x.dataset.id) > m.id);
    if (!next && !m.mine && document.hidden && !list.querySelector(".hub-new")) list.append(made("new"));
    let after = next || $(".hub-sending"); // one's own, not yet there, stay last
    if (next) while (after.previousElementSibling?.matches(".hub-day, .hub-new")) after = after.previousElementSibling;
    after ? after.before(li) : list.append(li);
  }

  let sending = 0; // one's own messages on their way
  const early = []; // ...and those of them the live connection told first, each with its moment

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

  // what the room holds now: what was missed comes, what is gone goes, what changed is drawn anew, the older messages on the page too.
  // The answer is as old as the question: what came to the page meanwhile, one's own message above all, is not in it and stays
  let asking = null;
  async function again() {
    asking?.abort(); // the older question would be answered with less
    const ask = asking = new AbortController(), since = ++tick, had = new Set(lines()), top = Number(lines()[0]?.dataset.id || 0);
    const page = async (before) => {
      const r = await fetch(`${at}/lines${before ? `?before=${before}` : ""}`, { headers: { Accept: "application/json" }, signal: ask.signal });
      return r.ok ? r.json() : null;
    };
    const got = await page();
    if (!got) return;
    let first = got.lines[0]?.id || 0; // from where on the answer is whole
    for (let n = 0; n < 4 && got.older && first > top && byId(first); n++) {
      const past = await page(first);
      if (!past) return;
      got.lines.unshift(...past.lines.filter((m) => m.id >= top));
      got.older = past.older;
      first = past.lines[0]?.id || 0;
    }
    calm(() => { if (asking === ask) caughtUp(got, got.older ? first : 0, had, since); });
  }
  function caughtUp(got, first, had, since) {
    const now = got.lines, ids = new Set(now.map((m) => m.id)), was = last(), older = $(".hub-older");
    const stay = still(() => {
      // away so long that there may be others between, or with more of the older ones than are asked for: begun again from here
      if (first > Number(lines()[0]?.dataset.id || 0)) {
        for (const li of lines()) if (Number(li.dataset.id) < first) li.remove();
        list.querySelector(".hub-new")?.remove();
        older.href = `${at}?before=${first}`;
        older.hidden = false;
      }
      for (const li of had) if (Number(li.dataset.id) >= first && !ids.has(Number(li.dataset.id))) { if (opened === li) offer(null); li.remove(); }
      for (const m of now) take(m, since, true);
      settle();
    });
    if (!stay && last() > was) below.hidden = false;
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
    document.dispatchEvent(new CustomEvent("hub:live", { detail: events })); // for the list of rooms (rooms.js)
    const on = (name, fn) => events.addEventListener(name, (e) => fn(e.data));
    const away = $(".hub-offline");
    let trouble = 0;
    on("ready", () => { clearTimeout(trouble); trouble = 0; away.hidden = true; if (list) again().catch(() => {}); });
    events.onerror = () => { trouble ||= setTimeout(() => { away.hidden = false; }, 5000); }; // not at every blink
    addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); }); // back to a page kept asleep
    on("closed", () => { events.close(); location.reload(); }); // the account may read no more
    on("again", () => { if (list) again().catch(() => {}); });
    on("said", (data) => {
      const m = JSON.parse(data), since = ++tick;
      if (m.mine && sending) { early.push([m, since]); return; } // its own answer is on the way
      calm(() => {
        const stay = still(() => { take(m, since, true); settle(); });
        if (!stay && !m.mine) below.hidden = false; // one who reads further up is told of it instead
        looked();
      });
    });
    on("changed", (data) => { const m = JSON.parse(data), since = ++tick; calm(() => still(() => { take(m, since); settle(); })); });
    on("gone", (data) => { const ids = JSON.parse(data); if (list) calm(() => still(() => leave(ids))); });
    on("bell", () => document.dispatchEvent(new CustomEvent("nest:bell"))); // something for this member: the application's bell looks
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
    lines().forEach(tappable);
    const first = list.querySelector(".hub-new"), aim = /^#m-\d+$/.test(location.hash) && byId(location.hash.slice(3));
    scroll.style.overflowAnchor = "none"; // (still() does it, the same in every browser)
    if (aim) aim.scrollIntoView({ block: "center" });
    else if (live) first ? first.scrollIntoView({ block: "center" }) : down();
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
      const since = ++tick;
      try {
        const r = await fetch(`${at}/lines?before=${top.dataset.id}`, { headers: { Accept: "application/json" } });
        if (!r.ok) throw new Error(r.status);
        const got = await r.json();
        list.prepend(...got.lines.map((m) => fits(m, since)).filter(Boolean).map(build));
        settle();
        link.hidden = !got.older;
        if (got.lines.length) link.href = `${at}?before=${got.lines[0].id}`;
        scroll.scrollTop = scroll.scrollHeight - from; // what was read stays where it was
      } catch { location.href = link.href; }
      delete link.dataset.busy;
    });
  }

  const error = $(".hub-error");
  const say = (text) => { error.textContent = text; error.hidden = !text; };

  // --- the row of what may be done to a message: at the pointer, at the keyboard's focus, at a tap ---
  const acts = $('template[data-of="acts"]') ? made("acts") : null;
  let opened = null;
  function dress() {
    const { signs = "", until, answer, id } = opened.dataset, mine = opened.querySelector(".hub-signs .hub-sign-mine")?.value;
    for (const b of acts.querySelectorAll("[data-sign]")) {
      b.hidden = !signs.split(" ").includes(b.dataset.sign);
      b.setAttribute("aria-pressed", b.dataset.sign === mine);
    }
    acts.querySelector('[data-do="edit"]').hidden = !strip || !until || Date.parse(until) <= Date.now() + late;
    acts.querySelector('[data-do="answer"]').hidden = !strip || answer === undefined;
    acts.querySelector(".hub-more").href = `${at}/m/${id}`;
    if (!acts.contains(document.activeElement) || document.activeElement.hidden) stop(steps()[0]);
  }
  // one stop for the keyboard; the arrows go from one of its buttons to the next
  const steps = () => [...acts.querySelectorAll(".hub-act")].filter((b) => !b.hidden);
  const stop = (on) => { for (const b of acts.querySelectorAll(".hub-act")) b.tabIndex = b === on ? 0 : -1; };
  function offer(li) {
    if (!acts || opened === li) return;
    const was = opened;
    opened = li;
    was?.classList.remove("hub-open");
    acts.remove();
    if (!li) return;
    dress();
    acts.classList.remove("hub-acts-under");
    acts.style.top = "";
    li.querySelector(".hub-said").after(acts);
    li.classList.add("hub-open");
    const seen = scroll.getBoundingClientRect();
    if (acts.getBoundingClientRect().top >= seen.top) return;
    acts.classList.add("hub-acts-under"); // no room over it; nor under it, where the message is taller than what is seen: on its last lines seen
    const row = acts.getBoundingClientRect();
    if (row.bottom > seen.bottom) acts.style.top = `${seen.bottom - row.height - 4 - li.getBoundingClientRect().top}px`;
  }

  // one of the acts on a message, its answer put in the page; what is wrong in words, "" when it is done
  async function act(id, data) {
    const since = ++tick, sent = new FormData();
    for (const [k, v] of Object.entries(data)) sent.set(k, v);
    try {
      const r = await post(`${at}/m/${id}`, sent), got = await r.json().catch(() => ({}));
      if (r.ok && got.id) calm(() => still(() => { if (got.line) take(got.line, since); else leave([Number(id)]); settle(); }));
      else if (!got.error && signedOut(r)) return "";
      else if (r.status === 404) { calm(() => still(() => leave([Number(id)]))); return `${made("quote-gone").textContent.trim()}.`; }
      else return got.error || hub.dataset.undone;
      return "";
    } catch { return hub.dataset.undone; }
  }
  const press = async (li, sign) => { // (sent with what is wanted: said twice, it is done once)
    const mine = li.querySelector(`.hub-sign-mine[value="${CSS.escape(sign)}"]`);
    say(await act(li.dataset.id, { do: "sign", sign, on: mine ? "0" : "1" }));
  };

  if (acts && list) {
    const lineOf = (e) => e.target.closest(".hub-line[data-id]");
    scroll.addEventListener("pointerover", (e) => { if (e.pointerType !== "touch" && !e.buttons && lineOf(e)) offer(lineOf(e)); });
    scroll.addEventListener("pointerleave", (e) => { if (e.pointerType !== "touch" && !acts.contains(document.activeElement)) offer(null); });
    list.addEventListener("focusin", (e) => { if (e.target.matches(":focus-visible") && lineOf(e)) offer(lineOf(e)); });
    list.addEventListener("focusout", (e) => { if (opened && e.relatedTarget && !opened.contains(e.relatedTarget) && !opened.matches(":hover")) offer(null); });
    acts.addEventListener("keydown", (e) => {
      const all = steps(), n = all.indexOf(document.activeElement), to = { ArrowRight: n + 1, ArrowLeft: n - 1 + all.length, Home: 0, End: all.length - 1 }[e.key];
      if (to === undefined || n < 0 || e.ctrlKey || e.altKey || e.metaKey) return;
      e.preventDefault();
      stop(all[to % all.length]);
      all[to % all.length].focus();
    });
    list.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !opened) return;
      if (acts.contains(document.activeElement)) opened.querySelector(".hub-more")?.focus();
      offer(null);
    });
    // a tap on a message (not on a link of it) opens the row, another closes it; while its text is selected, a tap ends that
    scroll.addEventListener("click", (e) => {
      if (!finger || e.target.closest("a, button, form")) return;
      if (!getSelection().isCollapsed) { getSelection().removeAllRanges(); return; }
      const li = lineOf(e);
      offer(li === opened ? null : li);
    });
    acts.addEventListener("click", (e) => {
      const b = e.target.closest("button"), li = opened;
      if (!b) return;
      if (finger) offer(null);
      if (b.dataset.sign) press(li, b.dataset.sign);
      else if (b.dataset.do === "edit") correct(li);
      else answer(what(li));
    });
    list.addEventListener("submit", (e) => { // a sign under a message
      if (!e.submitter?.value) return;
      e.preventDefault();
      press(lineOf(e), e.submitter.value);
    });
  }

  // --- what is written: a message, an answer, one's own corrected ---
  const box = form?.elements.body, strip = $(".hub-answering"), to = strip && form.elements.reply_to;
  let aim = null, fixing = null; // the message one answers; the one being corrected, with what the box held before
  let unnamed = () => {}; // the names offered after an @ (below) go: they were for what the box held
  const fill = (text) => { box.value = text; unnamed(); };
  const what = (li) => ({
    id: li.dataset.id, name: li.querySelector(".hub-name").textContent, text: short(li.querySelector(".hub-body").textContent),
    ink: li.dataset.ink, mine: li.matches(".hub-mine"),
  });
  // the focus to the box, its caret set anew: after a dialog closes, Chrome may show one that takes no letters
  let caret = null; // where it was as the dialog opened
  function write(end) {
    caret = null;
    const from = end ? box.value.length : box.selectionStart, to = end ? from : box.selectionEnd;
    box.focus({ preventScroll: true });
    box.setSelectionRange(from, to);
  }
  function above(o, how) { // the strip above the box
    strip.hidden = !o;
    if (o) box.setAttribute("aria-describedby", "hub-answering"); else box.removeAttribute("aria-describedby");
    strip.className = `hub-answering ${how}`.trim();
    if (!o) return;
    ink(strip, o.ink);
    strip.querySelector("b").textContent = o.name;
    strip.querySelector(".hub-answering-words").textContent = o.text;
  }
  function answer(o, focus = true) { // null: none
    if (fixing) fill(fixing.kept);
    fixing = null;
    aim = o;
    to.value = o ? o.id : "";
    above(o, o?.mine ? "hub-answering-mine" : "");
    if (!o && /[?&]answer=/.test(location.search)) history.replaceState(null, "", location.pathname);
    if (focus) write();
  }
  function correct(li) {
    if (fixing) answer(fixing.aim, false);
    fixing = { id: li.dataset.id, kept: box.value, aim };
    fill(li.dataset.typed ?? li.querySelector(".hub-body").textContent);
    above(what(li), "hub-correcting");
    write(true);
  }
  const giveUp = () => answer(fixing ? fixing.aim : null);
  async function mend() {
    const { id } = fixing, body = box.value.trim(), li = byId(id);
    if (!body) return;
    li?.classList.add("hub-mending");
    const bad = await act(id, { do: "edit", body });
    li?.classList.remove("hub-mending");
    if (fixing?.id !== id) return; // (given up meanwhile, or the message went)
    say(bad);
    if (!bad && box.value.trim() === body) giveUp(); // (what was typed on meanwhile stays, to be sent as well)
  }
  function lost(id) { // the message one answers, or corrects, is no longer there: the words stay in the box
    if (!strip || strip.hidden || Number(fixing ? fixing.id : to.value) !== id) return;
    if (fixing) { const { kept } = fixing; fixing.kept = kept || box.value; }
    say(fixing ? `${made("quote-gone").textContent.trim()}.` : hub.dataset.gone);
    answer(fixing ? fixing.aim : null, false);
  }
  if (strip && !strip.hidden) aim = { id: to.value, name: strip.querySelector("b").textContent, text: strip.querySelector(".hub-answering-words").textContent, ink: strip.dataset.ink, mine: strip.matches(".hub-answering-mine") };

  // what was written and not sent, kept in this tab for this room and this member, until the page is here again
  const own = box && csrf && made("mine"), kept = own && `hub:${at}:${own.querySelector(".hub-face").className}:${own.querySelector(".hub-name").textContent}`;
  let leaving = false;
  function keep() {
    if (!kept || leaving) return;
    try {
      if (box.value.trim()) sessionStorage.setItem(kept, JSON.stringify({ text: box.value, aim: fixing ? fixing.aim : aim, fixing: fixing && { id: fixing.id, kept: fixing.kept } }));
      else sessionStorage.removeItem(kept);
    } catch { /* no place to keep it */ }
  }
  const forget = () => { try { sessionStorage.removeItem(kept); } catch { /* there is none */ } };
  function putBack() {
    let had = null;
    try { had = JSON.parse(sessionStorage.getItem(kept)); } catch { /* there is none */ }
    // the words of the address (?say=) are in the box: once, a page loaded again does not begin with them anew
    const given = box.value, both = (text) => given && !text.includes(given) ? `${text.trimEnd()} ${given}`.trimStart() : text;
    if (/[?&]say=/.test(location.search)) {
      const now = new URL(location.href);
      now.searchParams.delete("say");
      history.replaceState(null, "", now);
    }
    if (!had) return;
    forget();
    if (strip && !aim && had.aim) answer(had.aim, false);
    const li = strip && had.fixing && byId(had.fixing.id);
    if (li?.dataset.until) { correct(li); fixing.kept = both(had.fixing.kept); }
    fill(fixing ? had.text : both(had.text));
  }
  function signedOut(r) { // meanwhile, or no more allowed: the page itself says it, and what was written waits for them
    if (r.status !== 401 && r.status !== 403) return false;
    keep();
    leaving = true;
    location.reload();
    return true;
  }
  if (kept) {
    putBack();
    addEventListener("pagehide", keep);
    document.addEventListener("visibilitychange", () => { if (document.hidden) keep(); });
  }

  // --- a member's name after an @: those on the page are offered ---
  const folded = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
  const names = box?.dataset.names && Object.assign(document.createElement("ul"), { id: "hub-names", className: "hub-names", role: "listbox", hidden: true });
  let asks = null; // where the name begins and ends, and which of the names is chosen
  if (names) {
    names.setAttribute("aria-label", box.dataset.names);
    box.setAttribute("aria-autocomplete", "list");
    form.append(names);
    const others = () => {
      const me = own?.querySelector(".hub-name").textContent, all = new Map();
      for (const el of [...lines().reverse().map((li) => li.querySelector(".hub-name")), ...hub.querySelectorAll(".hub-here li .hub-name")]) if (el.textContent !== me) all.set(folded(el.textContent), el.textContent);
      return all;
    };
    const shut = () => {
      asks = null;
      names.hidden = true;
      names.replaceChildren();
      for (const a of ["aria-controls", "aria-activedescendant"]) box.removeAttribute(a);
    };
    const mark = (n) => {
      asks.n = (n + names.children.length) % names.children.length;
      [...names.children].forEach((li, i) => li.setAttribute("aria-selected", i === asks.n));
      box.setAttribute("aria-activedescendant", `hub-name-${asks.n}`);
      names.children[asks.n].scrollIntoView({ block: "nearest" });
    };
    const choose = (li) => {
      const { from, to } = asks;
      shut();
      box.setRangeText(`@${li.textContent}${/^\s/.test(box.value.slice(to)) ? "" : " "}`, from, to, "end");
      write();
    };
    const look = () => {
      const upto = box.value.slice(0, box.selectionEnd), said = box.selectionStart === box.selectionEnd && /(?:^|[^\p{L}\p{N}_@.])@([^@\n]{0,40})$/u.exec(upto);
      const typed = said && folded(said[1]), all = said ? others() : new Map(), exact = said && all.has(typed.trim());
      const found = [...all].filter(([name]) => ` ${name}`.includes(` ${typed}`)).sort(([a], [b]) => (b === typed) - (a === typed)).slice(0, 6);
      if (!found.length || (exact && (found.length === 1 || typed !== typed.trim()))) return shut(); // (typed whole: nothing to offer)
      asks = { from: upto.length - said[1].length - 1, to: upto.length, n: 0 };
      names.replaceChildren(...found.map(([, name], n) => Object.assign(document.createElement("li"), { id: `hub-name-${n}`, role: "option", dir: "auto", textContent: name })));
      names.hidden = false;
      box.setAttribute("aria-controls", names.id);
      mark(0);
    };
    unnamed = shut;
    box.addEventListener("input", look);
    box.addEventListener("click", () => { if (asks) look(); });
    box.addEventListener("blur", shut);
    names.addEventListener("pointerdown", (e) => e.preventDefault());
    names.addEventListener("mousedown", (e) => e.preventDefault()); // (the box keeps the focus)
    names.addEventListener("click", (e) => { const li = e.target.closest("li"); if (li && asks) choose(li); });
    box.addEventListener("keydown", (e) => { // before what the box does with the same keys
      if (!asks || e.isComposing || e.shiftKey || e.ctrlKey || e.altKey || e.metaKey) return;
      const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (step) mark(asks.n + step);
      else if (e.key === "Enter" || e.key === "Tab") choose(names.children[asks.n]);
      else if (e.key === "Escape") shut();
      else return;
      e.preventDefault();
      e.stopImmediatePropagation();
    });
  }

  if (form) {
    box.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && strip && !strip.hidden && !e.isComposing) return giveUp();
      if (e.key !== "Enter" || e.shiftKey || e.isComposing || matchMedia("(pointer: coarse)").matches) return;
      e.preventDefault();
      form.requestSubmit();
    });
    // shown at once, faint until it is there; one that did not go says so and may be sent again
    async function send(body, answered, li) {
      const since = ++tick;
      li.classList.remove("hub-unsent");
      li.querySelector(".hub-failed")?.remove();
      try {
        const data = new FormData();
        data.set("body", body);
        if (answered) data.set("reply_to", answered.id);
        const r = await post(form.action, data);
        const got = await r.json().catch(() => ({}));
        if (r.ok && got.id) { li.remove(); if (!got.gone) take(got, since, true); say(""); $(".hub-beginning")?.remove(); }
        else if (got.error) {
          li.remove();
          say(got.error);
          if (!box.value) { // the text stays
            fill(body);
            if (answered && !aim && got.code !== "no_original") answer(answered, false);
          }
        } else if (r.ok || r.status >= 500) throw new Error(r.status); // not the site's answer, or it is starting again
        else { // the page itself tells it; signed out meanwhile, the text waits for them
          if (fixing) fixing.kept = body;
          else fill(box.value ? `${body}\n${box.value}` : body);
          if (answered && !aim && !fixing) answer(answered, false);
          if (signedOut(r)) return;
          if (fixing) giveUp();
          leaving = true;
          forget();
          form.submit();
        }
      } catch {
        const failed = made("failed");
        failed.querySelector("button").addEventListener("click", () => queue(body, answered, li));
        li.classList.add("hub-unsent");
        li.querySelector(".hub-said").append(failed);
      }
      if (!--sending) for (const [m, then] of early.splice(0)) take(m, then, true);
      settle();
      down();
      looked();
    }
    let turn = Promise.resolve(); // one after another, as they were written
    const queue = (...one) => { sending++; turn = turn.then(() => send(...one)); };
    form.addEventListener("submit", (e) => {
      unnamed();
      if (fixing) { e.preventDefault(); mend(); return; }
      if (!live) { leaving = true; forget(); return; } // from the older messages: sent as a form, back to the latest
      e.preventDefault();
      const body = box.value.trim(), li = made("mine"), answered = aim;
      fill("");
      box.focus();
      if (!body) return;
      const faces = "smileys" in box.dataset && window.nestSmileys, shown = faces ? faces.smileys(body) : body, text = li.querySelector(".hub-body");
      if ("marks" in box.dataset && window.nestSmileys) text.append(nestSmileys.drawn(shown)); else text.textContent = shown;
      if (faces && faces.onlyEmoji(shown)) text.classList.add("smileys-only");
      if (answered) {
        li.querySelector(".hub-body").before(quoted({ ...answered, state: "there", v: 0, edited: false }));
        answer(null, false);
      }
      if (days) { li.dataset.day = dayOf(Date.now() + late); li.querySelector(".hub-time").dateTime = new Date(Date.now() + late).toISOString(); }
      list.append(li);
      settle();
      down();
      queue(body, answered, li);
    });
  }
  // what is pressed near the writing box does not take the focus from it: else a phone's keyboard begins to close under the finger,
  // the page moves, and the tap falls beside the button (nothing was sent, until the second one)
  const near = ".hub-say button, .hub-answering, .hub-acts, .hub-reply, .hub-quote, .hub-signs, .hub-line .hub-more, .hub-down, .hub-beginning a";
  hub.addEventListener("mousedown", (e) => { if (e.target.closest(near) || (finger && acts && e.target.closest(".hub-line"))) e.preventDefault(); });

  // --- a message's menu: its page's content over the room ---
  async function show(r) {
    if (!r.headers.get("content-type")?.startsWith("text/html")) throw new Error(r.status);
    dialog.innerHTML = await r.text(); // the server's own page, escaped there
    dialog.classList.remove("hub-person");
    window.nestSmileys?.attach(dialog);
    if (navigator.clipboard) for (const a of dialog.querySelectorAll("[data-copy]")) a.textContent = a.dataset.copy;
    if (box && !dialog.open) caret = [box.selectionStart, box.selectionEnd];
    if (!dialog.open) dialog.showModal();
    dialog.querySelector("[autofocus]")?.focus(); // not its first box: a phone's keyboard would cover it
  }
  // what the menu's page does by its links and forms, done here; false: as the page does it
  function inPlace(el) {
    const li = byId(dialog.querySelector("[data-message]")?.dataset.message);
    if (el.dataset.do === "copy" && navigator.clipboard) {
      navigator.clipboard.writeText(el.href).then(() => { el.textContent = el.dataset.copied; }, () => { location.href = el.href; });
      return true;
    }
    if (el.dataset.do === "copy" || !li || !strip) return false;
    dialog.close();
    if (el.dataset.do === "edit") correct(li); else answer(what(li));
    return true;
  }
  // a member's card, as their page gives it to whoever asks for it alone
  async function meet(a) {
    const r = await fetch(a.href, { headers: { "X-Nest-Embed": "card", Accept: "text/html" } });
    if (!r.ok) throw new Error(r.status);
    await show(r);
    dialog.append(made("back"));
    dialog.classList.add("hub-person");
  }
  // an address of this room's with ?say=, near the box: its words are put there, and sent by whoever presses Send
  let begun = "";
  function begin(a) {
    const to = new URL(a.href), text = to.origin === location.origin && to.pathname === at ? to.searchParams.get("say") : null;
    if (!text || !box || !live) return false;
    if (fixing) giveUp();
    fill(box.value && box.value !== begun ? `${box.value.trimEnd()} ${text}` : text);
    begun = box.value;
    for (const x of hub.querySelectorAll(".hub-beginning a")) x.classList.toggle("hub-begun", x === a);
    write(true);
    return true;
  }
  if (box) dialog.addEventListener("close", () => {
    if (document.activeElement !== box) return;
    if (caret) box.setSelectionRange(...caret); else write();
  });
  function go(li) { // to a message that is on the page
    if (dialog.open) dialog.close();
    li.scrollIntoView({ block: "center" });
    li.classList.add("hub-found");
    setTimeout(() => li.classList.remove("hub-found"), 2000);
  }
  hub.addEventListener("click", async (e) => {
    const more = e.target.closest(".hub-more, a.hub-name[href], a.hub-signers");
    if (e.target === dialog || e.target.closest(".hub-dialog .hub-close")) { e.preventDefault(); dialog.close(); }
    if (e.ctrlKey || e.metaKey || e.shiftKey) return;
    const does = e.target.closest(".hub-dialog a[data-do], .hub-dialog [data-do] > summary"), quote = e.target.closest("a.hub-quote");
    if (does && inPlace(does.closest("[data-do]"))) { e.preventDefault(); return; }
    if (quote && byId(quote.dataset.of)) { e.preventDefault(); go(byId(quote.dataset.of)); return; }
    if (strip && e.target.closest(".hub-reply, .hub-answering-off")) {
      e.preventDefault();
      if (e.target.closest(".hub-reply")) answer(what(e.target.closest(".hub-line"))); else giveUp();
      return;
    }
    if (finger && opened && !e.target.closest(".hub-line")) offer(null); // a tap elsewhere
    const who = e.target.closest("a[data-card]"), beginning = e.target.closest(".hub-beginning a[href]");
    if (beginning && begin(beginning)) { e.preventDefault(); return; }
    if (who) {
      e.preventDefault();
      if (finger) offer(null);
      try { await meet(who); } catch { location.href = who.href; }
      return;
    }
    if (!more) return;
    e.preventDefault();
    if (finger) offer(null);
    try { await show(await fetch(more.href, { headers: { "X-Nest-Embed": "content", Accept: "text/html" } })); }
    catch { location.href = more.href; }
  });
  dialog?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = new FormData(e.target, e.submitter);
    if (["sign", "edit", "delete"].includes(data.get("do"))) { // the message changes on the page behind
      const bad = await act(dialog.querySelector("[data-message]").dataset.message, Object.fromEntries(data));
      if (!bad) return dialog.close();
      const p = dialog.querySelector(".hub-error") || Object.assign(document.createElement("p"), { className: "hub-error" });
      p.setAttribute("role", "alert");
      p.textContent = bad;
      dialog.querySelector("blockquote").after(p);
      return;
    }
    try { await show(await post(e.target.action, data, { headers: { "X-Nest-Embed": "content", Accept: "text/html" } })); }
    catch { dialog.close(); $(".hub-offline").hidden = false; }
  });
})();
