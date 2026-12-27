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
    let told = last(), turn = Promise.resolve();

    const look = () => { // the last message is on the screen
      if (document.hidden || last() <= told || !low()) return;
      told = last();
      const data = new FormData();
      data.set("upto", told);
      post(`${at}/read`, data).then(changed).catch(() => {});
    };
    const fresh = async () => {
      const stay = low(), lines = of(`<ol>${await get(`${at}/lines?after=${last()}`)}</ol>`).querySelectorAll("li[data-id]");
      if (lines.length >= 50) return location.reload(); // away for long: there may be others between
      for (const li of lines) if (!document.getElementById(li.id)) list.append(li);
      if (!lines.length) return;
      $(".talk-empty")?.remove();
      const upto = $("[name=upto]");
      if (upto) upto.value = last();
      if (stay) down();
      look();
    };
    news = (what) => {
      if (what && what.with !== Number(talk.dataset.with)) return undefined;
      if (what?.again && !form?.elements.body.value) return location.reload();
      return (turn = turn.then(fresh, fresh)); // one after another: none is put in twice
    };

    const first = $(".talk-new");
    first ? first.scrollIntoView({ block: "center" }) : down();
    addEventListener("scroll", look, { passive: true });
    document.addEventListener("visibilitychange", look);

    if (form) {
      const box = form.elements.body, error = $(".talk-error"), unsent = $(".talk-unsent"), button = form.querySelector("button");
      box.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" || e.shiftKey || e.isComposing || matchMedia("(pointer: coarse)").matches) return;
        e.preventDefault();
        if (!button.disabled) form.requestSubmit();
      });
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (button.disabled || !box.value.trim()) return;
        button.disabled = true;
        error.hidden = unsent.hidden = true;
        const data = new FormData(form);
        try {
          const r = await post(form.action, data), got = await r.json().catch(() => ({}));
          if (r.ok && got.id) {
            if (box.value === data.get("body")) box.value = ""; // (else more was written meanwhile)
            await news().catch(() => {});
            down();
          } else if (got.error) { error.textContent = got.error; error.hidden = false; down(); }
          else if (r.ok || r.status >= 500) throw new Error(r.status); // not the site's answer, or it is starting again
          else { form.submit(); return; } // signed out meanwhile, say: the page itself tells it
        } catch { unsent.hidden = false; down(); }
        button.disabled = false;
        box.focus();
      });
    }
  }

  addEventListener("click", (e) => { // what was opened closes at a press elsewhere
    const open = document.querySelector(".talk-acts[open]");
    if (open && !open.contains(e.target)) open.open = false;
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
