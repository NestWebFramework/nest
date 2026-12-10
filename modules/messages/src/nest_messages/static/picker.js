// The "To" field's choices: as one types the first letters of a name, the people the site
// knows by it (its /people answer: name, a note, a picture), several names separated by
// commas. Works on the module's own page and in a page an application embeds: it starts on
// the document, and again on what is put in later (a "nest:embedded" event with the root).
(() => {
  if (window.nestPeoplePicker) return;
  const strip = (s) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

  function attach(input) {
    if (input.dataset.pickerOn) return;
    input.dataset.pickerOn = "1";
    const list = document.getElementById(input.getAttribute("aria-controls"));
    if (!list) return;
    let found = [], active = -1, timer = 0, asked = "";
    const parts = () => input.value.split(",");
    const current = () => parts().pop().trim();
    const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); active = -1; };
    function choose(i) {
      const p = found[i];
      if (!p) return;
      const kept = parts().slice(0, -1).map((x) => x.trim()).filter(Boolean);
      input.value = [...kept, p.name].join(", ") + ", ";
      close();
      input.focus();
    }
    function draw() {
      list.innerHTML = "";
      if (!found.length) {
        const li = document.createElement("li");
        li.className = "none";
        li.textContent = input.dataset.none || "";
        list.append(li);
      }
      found.forEach((p, i) => {
        const li = document.createElement("li");
        li.id = `${list.id}-${i}`;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", String(i === active));
        if (p.picture) {
          const img = document.createElement("img");
          img.src = p.picture; img.alt = ""; img.loading = "lazy";
          li.append(img);
        }
        const text = document.createElement("span");
        const b = document.createElement("b");
        b.textContent = p.name;
        text.append(b);
        if (p.note) {
          const small = document.createElement("small");
          small.textContent = p.note;
          text.append(small);
        }
        li.append(text);
        li.addEventListener("mousedown", (e) => { e.preventDefault(); choose(i); });
        list.append(li);
      });
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      input.setAttribute("aria-activedescendant", active >= 0 ? `${list.id}-${active}` : "");
    }
    async function ask() {
      const q = current();
      if (q.length < 2) { close(); return; }
      if (q === asked) { draw(); return; }
      asked = q;
      try {
        const r = await fetch(`${input.dataset.people}?q=${encodeURIComponent(q)}`, { credentials: "same-origin" });
        found = r.ok ? await r.json() : [];
      } catch { found = []; }
      if (strip(current()) !== strip(q)) return; // typed on meanwhile
      active = found.length ? 0 : -1;
      draw();
    }
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(ask, 180); });
    input.addEventListener("keydown", (e) => {
      if (list.hidden) return;
      if (e.key === "ArrowDown") { active = Math.min(found.length - 1, active + 1); draw(); e.preventDefault(); }
      else if (e.key === "ArrowUp") { active = Math.max(0, active - 1); draw(); e.preventDefault(); }
      else if ((e.key === "Enter" || e.key === "Tab") && active >= 0 && found.length) { choose(active); e.preventDefault(); }
      else if (e.key === "Escape") close();
    });
    input.addEventListener("blur", () => setTimeout(close, 120));
  }

  window.nestPeoplePicker = (root) => (root || document).querySelectorAll("input[data-people]").forEach(attach);
  const start = () => window.nestPeoplePicker(document);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
  document.addEventListener("nest:embedded", (e) => window.nestPeoplePicker(e.detail || document));
})();
