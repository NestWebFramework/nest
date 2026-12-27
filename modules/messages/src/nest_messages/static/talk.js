// Conversations of two, live: what is new is asked for as it comes, one's own words go without leaving the
// page. Without it every link and form works as it is. The live channel says only that something is new.
(() => {
  const talk = document.querySelector("[data-talk]"), talks = document.querySelector("[data-talks]");
  if (!talk && !talks) return;
  const topic = talk ? talk.dataset.topic : talks.dataset.talks;
  if (talk && "older" in talk.dataset) return; // a page of older messages stays as it is
  const of = (html) => new DOMParser().parseFromString(html, "text/html"); // the server's own page, escaped there
  const get = (url) => fetch(url, { headers: { Accept: "text/html" } }).then((r) => {
    if (!r.ok || r.redirected) throw new Error(r.status);
    return r.text();
  });

  const changed = () => document.dispatchEvent(new CustomEvent("nest:messages")); // for a site's own mark of what is unread
  let news = () => {};
  if (talks) {
    news = async () => {
      const now = of(await get(location.href)).querySelector(".talk-list");
      if (now) talks.querySelector(".talk-list").replaceWith(now);
    };
  } else {
    const at = talk.dataset.talk, $ = (q) => talk.querySelector(q), list = $(".talk-lines"), form = $(".talk-say");
    const post = (url, data) => fetch(url, { method: "POST", body: data, headers: { "X-CSRF-Token": talk.dataset.csrf, Accept: "application/json" } });
    const last = () => Number([...list.querySelectorAll("[data-id]")].at(-1)?.dataset.id || 0);
    const low = () => document.documentElement.scrollHeight - scrollY - innerHeight < 120;
    const down = () => scrollTo(0, document.documentElement.scrollHeight);
    let told = last(), turn = Promise.resolve(), pressed = Promise.resolve();

    const look = () => { // the last message is on the screen
      if (document.hidden || last() <= told || !low()) return;
      told = last();
      const data = new FormData();
      data.set("upto", told);
      post(`${at}/read`, data).then(changed).catch(() => {});
    };
    // --- with answers (the setting `replies`) ---
    const answers = "answers" in talk.dataset, strip = answers && $(".talk-answering"), to = strip && form.elements.reply_to;
    // the message one answers (null: none), its first words above the writing box
    const answer = (li) => {
      to.value = li ? li.dataset.id : "";
      strip.hidden = !li;
      if (!li) { if (location.search) history.replaceState(null, "", location.pathname); return; } // (?answer= in the address)
      strip.classList.toggle("talk-answering-mine", li.classList.contains("talk-mine"));
      $(".talk-answering-words").textContent = short(li.querySelector(".talk-body").innerText);
    };
    const short = (said, most = 90) => { // as the server cuts them (nest.text's clip): no emoji cut in two
      const text = said.replace(/\s+/g, " ").trim();
      if ([...text].length <= most) return text;
      let out = "", n = 0;
      const signs = window.Intl?.Segmenter ? Array.from(new Intl.Segmenter().segment(text), (x) => x.segment) : [...text];
      for (const x of signs) { if ((n += [...x].length) > most) break; out += x; }
      return `${out.trimEnd()}…`;
    };
    // --- with messages in groups, by days (the setting `grouped`) ---
    // A line keeps its whole head: whether that is seen, and whether a day begins over it, comes from the line before it, as
    // grouping.py says of a whole page. Asked again after each one that comes or goes.
    const grouped = "today" in talk.dataset, late = grouped ? Date.parse(talk.dataset.now) - Date.now() : 0; // (a clock that is wrong)
    let days = null, today = "";
    const day = () => { // "2026-12-24", in the site's zone
      if (!days) {
        const form = { year: "numeric", month: "2-digit", day: "2-digit" };
        try { days = new Intl.DateTimeFormat("en", { ...form, timeZone: talk.dataset.zone }); } catch { days = new Intl.DateTimeFormat("en", { ...form, timeZone: "UTC" }); }
      }
      const parts = Object.fromEntries(days.formatToParts(Date.now() + late).map((x) => [x.type, x.value]));
      return `${parts.year}-${parts.month}-${parts.day}`;
    };
    const group = () => {
      if (!grouped) return;
      today = day();
      const yesterday = new Date(Date.parse(today) - 864e5).toISOString().slice(0, 10), names = { [today]: talk.dataset.today, [yesterday]: talk.dataset.yesterday };
      const when = (li) => Date.parse(li.querySelector("time").dateTime), mine = (li) => li.classList.contains("talk-mine");
      let before = null, between = [];
      const tidy = (keep) => { for (const x of between) if (x.matches(".talk-day") && x !== keep) x.remove(); };
      for (const li of [...list.children]) {
        if (!li.dataset.id) { between.push(li); continue; }
        const mark = between.find((x) => x.matches(".talk-new")), begins = before?.dataset.day !== li.dataset.day;
        let over = begins ? between.find((x) => x.matches(".talk-day")) : null;
        tidy(over);
        if (begins) {
          if (!over) { over = document.createElement("li"); over.className = "talk-day"; over.append(document.createElement("span")); }
          if (over.nextElementSibling !== (mark || li)) (mark || li).before(over);
          const said = names[li.dataset.day] || li.dataset.date;
          if (over.textContent !== said) over.firstElementChild.textContent = said;
        }
        const follows = !begins && !mark && mine(before) === mine(li) && Math.abs(when(li) - when(before)) <= 3e5;
        li.classList.toggle("talk-follows", follows);
        before?.classList.toggle("talk-followed", follows);
        before = li;
        between = [];
      }
      before?.classList.remove("talk-followed");
      tidy();
    };
    const midnight = () => { if (grouped && !document.hidden && day() !== today) group(); }; // what was "Today" is "Yesterday"
    if (grouped) { today = day(); setInterval(midnight, 60000); document.addEventListener("visibilitychange", midnight); }

    const latest = () => { // the last message of the other's says in words that it may be answered
      const theirs = [...list.querySelectorAll(".talk-line:not(.talk-mine)")].filter((li) => li.querySelector(".talk-answer")).at(-1);
      for (const li of list.querySelectorAll(".talk-latest")) if (li !== theirs) li.classList.remove("talk-latest");
      theirs?.classList.add("talk-latest");
    };
    const dropped = new Set(); // deleted since the last lines were asked for: the answer on its way may still have them
    const gone = (id) => { // one's own copy has it no more, nor does what quotes it show it
      dropped.add(Number(id));
      const li = document.getElementById(`m-${id}`);
      if (li?.contains(document.activeElement)) {
        const lines = [...list.querySelectorAll("[data-id]")], n = lines.indexOf(li);
        (lines[n + 1] || lines[n - 1])?.querySelector("summary")?.focus();
      }
      li?.remove();
      if (list.lastElementChild?.matches(".talk-new")) list.lastElementChild.remove(); // over none
      for (const a of list.querySelectorAll(`.talk-quote[data-of="${Number(id)}"]`)) {
        const p = document.createElement("p"), said = document.createElement("span");
        p.className = "talk-quote talk-quote-gone";
        said.textContent = talk.dataset.gone;
        p.append(said);
        a.replaceWith(p);
      }
      if (to && to.value === String(id)) answer(null);
      told = Math.min(told, last());
      latest();
      group();
    };
    const held = ".talk-answer, .talk-answering, .talk-quote, .talk-tools, .talk-say button";
    if (answers) {
      // what is pressed does not take the focus from the writing box: else a phone's keyboard begins to close under the finger, the
      // page moves, and the tap falls beside
      talk.addEventListener("mousedown", (e) => { if (e.target.closest(held)) e.preventDefault(); });
      // ...nor does what comes meanwhile move the page between the press and its release
      let release = () => {};
      addEventListener("pointerdown", () => { release(); pressed = new Promise((ok) => { release = ok; setTimeout(ok, 2000); }); });
      for (const end of ["pointerup", "pointercancel"]) addEventListener(end, () => setTimeout(release, 50));
      if (strip && !strip.hidden) form.elements.body.focus({ preventScroll: true });

      talk.addEventListener("click", (e) => {
        if (e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        const a = e.target.closest(".talk-answer, .talk-answering-off, a.talk-quote");
        if (!a) return;
        if (a.matches(".talk-quote")) { // on the page already: there, without another one
          const there = document.getElementById(`m-${a.dataset.of}`);
          if (there) { e.preventDefault(); location.hash = there.id; }
          return;
        }
        if (!strip) return;
        e.preventDefault();
        const stay = low(), menu = a.closest(".talk-more");
        if (menu) menu.open = false;
        answer(a.matches(".talk-answer") ? a.closest("[data-id]") : null);
        form.elements.body.focus({ preventScroll: true });
        if (stay) down();
      });
      talk.addEventListener("toggle", (e) => { // a message's menu opens over it, or under it where there is no room
        const menu = e.target;
        if (!menu.matches(".talk-more") || !menu.open) return;
        menu.classList.remove("talk-more-under");
        menu.classList.toggle("talk-more-under", menu.lastElementChild.getBoundingClientRect().top < $(".talk-head").getBoundingClientRect().bottom);
      }, true);
      talk.addEventListener("submit", async (e) => {
        const drop = e.target;
        if (!drop.matches(".talk-drop")) return;
        e.preventDefault();
        const button = drop.querySelector("button");
        if (button.disabled) return;
        if (document.activeElement === button) drop.closest(".sure").firstElementChild.focus(); // (one that is disabled loses it)
        button.disabled = true;
        drop.querySelector(".talk-undone")?.remove();
        const r = await post(drop.action, new FormData(drop)).catch(() => null), got = await r?.json().catch(() => ({}));
        if (r?.ok && got.id || r?.status === 404) return void gone(drop.closest("[data-id]").dataset.id);
        const p = document.createElement("p");
        Object.assign(p, { className: "talk-undone", textContent: talk.dataset.undone });
        p.setAttribute("role", "alert");
        drop.append(p);
        button.disabled = false;
      });
    }

    const fresh = async () => {
      dropped.clear(); // (a number may be given again)
      const text = await get(`${at}/lines?after=${last()}`);
      await pressed;
      const stay = low(), lines = of(`<ol>${text}</ol>`).querySelectorAll("li[data-id]");
      if (lines.length >= 50) return location.reload(); // away for long: there may be others between
      for (const li of lines) if (!document.getElementById(li.id)) list.append(li);
      if (!lines.length) return;
      for (const id of dropped) if ([...lines].some((li) => li.matches(`#m-${id}`) || li.querySelector(`.talk-quote[data-of="${id}"]`))) gone(id);
      if (answers) {
        if (!strip) for (const a of list.querySelectorAll(".talk-answer")) a.remove(); // one may not write to them now
        latest();
      }
      group();
      $(".talk-empty")?.remove();
      const upto = $("[name=upto]");
      if (upto) upto.value = last();
      if (stay) down();
      look();
    };
    news = (what) => {
      if (what && what.with !== Number(talk.dataset.with)) return undefined;
      if (what?.gone) return pressed.then(() => gone(what.gone));
      if (what?.again && !form?.elements.body.value) return location.reload();
      return (turn = turn.then(fresh, fresh)); // one after another: none is put in twice
    };

    const first = $(".talk-new"), aim = answers && /^#m-\d+$/.test(location.hash) && document.getElementById(location.hash.slice(1));
    if (aim) aim.scrollIntoView({ block: "center" });
    else first ? first.scrollIntoView({ block: "center" }) : down();
    addEventListener("scroll", look, { passive: true });
    document.addEventListener("visibilitychange", look);

    if (form) {
      const box = form.elements.body, error = $(".talk-error"), unsent = $(".talk-unsent"), button = form.querySelector("button:not([type=button])"); // (not the emoji's)
      const clear = (number) => { if (to && to.value === String(number)) answer(null); }; // (else another was chosen meanwhile)
      box.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && to?.value) return answer(null);
        if (e.key !== "Enter" || e.shiftKey || e.isComposing || matchMedia("(pointer: coarse)").matches) return;
        e.preventDefault();
        if (!button.disabled) form.requestSubmit();
      });
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (button.disabled || !box.value.trim()) return;
        button.disabled = true;
        error.hidden = unsent.hidden = true;
        if (strip?.hidden) to.value = ""; // never an answer that is not seen
        const data = new FormData(form);
        try {
          const r = await post(form.action, data), got = await r.json().catch(() => ({}));
          if (r.ok && got.id) {
            if (box.value === data.get("body")) box.value = ""; // (else more was written meanwhile)
            if (data.get("reply_to")) clear(data.get("reply_to"));
            await news().catch(() => {});
            down();
          } else if (got.error) { error.textContent = got.error; error.hidden = false; if (got.gone) clear(got.gone); down(); }
          else if (r.ok || r.status >= 500) throw new Error(r.status); // not the site's answer, or it is starting again
          else { form.submit(); return; } // signed out meanwhile, say: the page itself tells it
        } catch { unsent.hidden = false; down(); }
        button.disabled = false;
        box.focus();
      });
    }
  }

  addEventListener("click", (e) => { // what was opened closes at a press elsewhere
    for (const open of document.querySelectorAll(".talk-acts[open], .talk-more[open]")) if (!open.contains(e.target)) open.open = false;
  });

  const again = (what) => Promise.resolve(news(what)).then(changed).catch(() => {});
  const events = new EventSource(`/_nest/events?topic=${encodeURIComponent(topic)}`);
  events.addEventListener("ready", () => again()); // what was missed until now, or while away
  events.addEventListener("talk", (e) => again(JSON.parse(e.data)));
  events.addEventListener("closed", async () => { // signed out, elsewhere perhaps: nothing stays on the screen
    events.close();
    const r = await fetch(location.href, { headers: { Accept: "text/html" }, redirect: "manual" }).catch(() => null);
    if (r && !r.ok) location.reload();
  });
  addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });
  addEventListener("online", () => again());
})();
