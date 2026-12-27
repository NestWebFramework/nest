// The list of rooms with their last words (the setting last_words), live: over the page's one connection, which hub.js opens and hands
// over (hub:live). What others wrote goes in with textContent only. Nothing is asked of the server for a message; only where the last
// words of a room were deleted, or the connection was away, the list is asked for again, once.
(() => {
  const hub = document.querySelector("[data-hub]"), nav = () => hub.querySelector(".hub-lasts");
  if (!hub || !nav()) return;
  const words = JSON.parse(nav().dataset.ago), late = Date.parse(nav().dataset.now) - Date.now(); // (a clock that is wrong)
  const parts = new Intl.DateTimeFormat("en-GB", { timeZone: words.zone, year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

  // when, in few words: as the server says it (listing.ago)
  function ago(at, now) {
    const minutes = Math.floor((now - at) / 60000);
    if (minutes < 60) return minutes > 0 ? words.minutes.replace("{n}", minutes) : words.now;
    const [then, today] = [at, now].map((ms) => Object.fromEntries(parts.formatToParts(ms).map((p) => [p.type, p.value])));
    const day = (x) => Date.UTC(x.year, x.month - 1, x.day), days = (day(today) - day(then)) / 86400000;
    if (days === 0) return `${then.hour}:${then.minute}`;
    if (days < 7) return days === 1 ? words.yesterday : words.days[(new Date(day(then)).getUTCDay() + 6) % 7];
    const said = { day: Number(then.day), month: words.months[then.month - 1], year: then.year };
    return (then.year === today.year ? words.form : words.with_year).replace(/\{(\w+)\}/g, (_, k) => said[k]);
  }
  function tell() {
    const now = Date.now() + late;
    for (const t of nav().querySelectorAll(".hub-when[datetime]")) {
      const said = ago(Date.parse(t.dateTime), now);
      if (t.textContent !== said) t.textContent = said;
    }
  }
  setInterval(tell, 30000);

  // while a finger is down nothing moves under it
  let pressed = 0;
  const waiting = [], calm = (fn) => { if (pressed) waiting.push(fn); else fn(); };
  const released = () => { clearTimeout(pressed); pressed = 0; waiting.splice(0).forEach((fn) => fn()); };
  hub.addEventListener("pointerdown", (e) => { if (!e.target.closest(".hub-lasts")) return; clearTimeout(pressed); pressed = setTimeout(released, 2000); });
  for (const end of ["pointerup", "pointercancel"]) addEventListener(end, () => setTimeout(released, 50), true);

  const row = (room) => nav().querySelector(`a[data-room="${CSS.escape(room)}"]`);

  // a quiet room comes back to its place among those of its space
  function out(li) {
    const fold = li.closest(".hub-quiet");
    if (!fold) return;
    const [title, ul] = nav().querySelectorAll(`[data-of-space="${li.dataset.space}"]`), focus = li.contains(document.activeElement);
    const next = [...ul.children].find((x) => Number(x.dataset.n) > Number(li.dataset.n));
    ul.insertBefore(li, next || null);
    title.hidden = ul.hidden = false;
    const left = fold.querySelectorAll("li").length;
    fold.hidden = !left;
    fold.querySelector("summary > span").textContent = left;
    if (focus) li.querySelector("a").focus({ preventScroll: true });
  }

  function said(w) {
    const a = row(w.room), last = Number(a?.dataset.last || 0);
    if (!a) return; // (one of another space apart, or made since: the next page has it)
    if (w.gone) { if (w.gone.includes(last)) ask(); return; }
    if (w.again ? last !== w.id : last >= w.id) return;
    a.dataset.last = w.id;
    const when = a.querySelector(".hub-when"), who = document.createElement("b"), what = document.createElement("span");
    when.dateTime = w.at;
    when.textContent = ago(Date.parse(w.at), Date.now() + late);
    who.dir = what.dir = "auto";
    who.textContent = `${w.name}:`;
    what.textContent = w.text;
    a.querySelector(".hub-last").replaceChildren(who, " ", what);
    if (!w.again) out(a.parentElement);
  }

  // the list as it is now, whole
  let asked = 0, heard = false;
  function ask() {
    asked ||= setTimeout(async () => {
      heard = false;
      const r = await fetch(nav().dataset.list, { headers: { Accept: "text/html" } }).catch(() => null);
      const now = r?.ok && !r.redirected && new DOMParser().parseFromString(await r.text(), "text/html").querySelector(".hub-lasts");
      asked = 0;
      if (!now) return;
      calm(() => {
        const was = nav(), top = was.scrollTop, on = document.activeElement?.dataset.room;
        now.querySelector(".hub-quiet").open = was.querySelector(".hub-quiet").open;
        const focus = on && was.contains(document.activeElement);
        was.replaceWith(now);
        now.scrollTop = top;
        if (focus) row(on)?.focus({ preventScroll: true });
        tell();
      });
      if (heard) ask(); // said while the answer was on its way: it may be without it
    }, 300 + Math.random() * 1200); // (not all the open pages in the same moment)
  }

  document.addEventListener("hub:live", (e) => {
    const on = (name, fn) => e.detail.addEventListener(name, (x) => { heard = true; fn(x.data); });
    let ready = false;
    on("word", (data) => { const w = JSON.parse(data); calm(() => said(w)); });
    on("new", (room) => calm(() => { const a = row(room); if (a) out(a.parentElement); }));
    e.detail.addEventListener("ready", () => { if (ready) ask(); ready = true; }); // it was away
    on("again", ask); // somebody blocked, or let back
    e.detail.addEventListener("here", (x) => {
      const p = nav().querySelector(".hub-alive"), { here } = JSON.parse(x.data);
      p.hidden = !here;
      p.querySelector("span").textContent = here || "";
    });
    let slept = 0;
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) slept = Date.now();
      else { tell(); if (Date.now() - slept > 30000) ask(); }
    });
    addEventListener("online", ask);
  });
})();
