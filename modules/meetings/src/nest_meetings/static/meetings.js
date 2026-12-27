// meetings.js: "I am coming too" answered in its place, without loading the page again. The server draws the answer
// (meetings/_coming.html); where the answer is not the site's (a check put before it), the form is sent as it is.
(() => {
  if (window.nestMeetings) return;  // (its tag stands once for each meeting of a page)
  window.nestMeetings = true;
  document.addEventListener("submit", async (event) => {
    const form = event.target.closest?.("form.meet-come"), box = form?.closest(".meet-coming");
    if (!box || event.defaultPrevented) return;
    event.preventDefault();
    if (box.dataset.busy) return;
    box.dataset.busy = "1";
    const pressed = event.submitter ?? form.querySelector("button[name=on]"), data = new FormData(form);
    data.set("on", pressed.value);
    const tell = (words) => box.append(Object.assign(document.createElement("p"), { className: "meet-error", textContent: words }));
    box.querySelector(".meet-error")?.remove();
    try {
      const answer = await fetch(form.action, { method: "POST", body: data, headers: { Accept: "application/json" } }).catch(() => null);
      if (!answer) return tell(box.dataset.away || "");  // no network: the page stays as it is
      if (!(answer.headers.get("content-type") || "").includes("application/json")) throw new Error("not the site's answer");
      const said = await answer.json();
      if (typeof said.html !== "string") throw new Error("refused");
      const drawn = new DOMParser().parseFromString(said.html, "text/html").querySelector(".meet-coming");
      const held = document.activeElement === pressed || document.activeElement === document.body;
      box.replaceChildren(...(drawn ? drawn.childNodes : []));
      if (said.error) tell(said.error);
      if (held) box.querySelector("button")?.focus({ preventScroll: true });
      box.dispatchEvent(new CustomEvent("meet:answered", { bubbles: true, detail: { coming: said.coming, n: said.n } }));
    } catch {
      form.append(Object.assign(document.createElement("input"), { type: "hidden", name: "on", value: pressed.value }));
      form.submit();
    } finally {
      delete box.dataset.busy;
    }
  });
})();
