/* check.js: the contact form's check, done by the browser itself (contact/_check.html). The work begins when a field is
   first touched, in a worker, so nothing waits for it; Send pressed before it is ready waits, says so, and then sends.
   Without this script, or when the work fails, the question under the message is asked instead. */
(function () {
  "use strict";
  var me = document.currentScript, form = me && me.closest && me.closest("form");
  if (!form || !window.Worker) return;
  var shown = Date.now(), wait = 1000 * (parseFloat(me.getAttribute("data-wait")) || 0);
  var asked = me.hasAttribute("data-ask"), begun = false, sending = false, failed = false, patience;
  function field(name) { return form.querySelector('[name="' + name + '"]'); }
  function say(words) { form.querySelector(".contact-wait").textContent = words; }
  function ask() { asked = true; form.classList.remove("contact-checks"); }
  if (!asked) form.classList.add("contact-checks");

  function answered() { var answer = field("answer"); return asked && answer && answer.value.trim(); }
  function ready() { return (field("work").value || answered()) && Date.now() - shown >= wait; }
  function send() {
    if (!sending) return;
    if (ready()) { HTMLFormElement.prototype.submit.call(form); return; }
    if (field("work").value || answered()) setTimeout(send, Math.max(50, shown + wait - Date.now()));
  }
  function fail() {
    failed = true; sending = false;
    ask(); say(me.getAttribute("data-failed"));
    if (field("answer")) field("answer").focus();
  }
  function begin() {
    if (begun) return;
    begun = true;
    if (field("work").value) return; /* done already: the form came back for something else */
    try {
      var worker = new Worker(me.getAttribute("data-worker"));
      worker.onmessage = function (e) { worker.terminate(); clearTimeout(patience); field("work").value = e.data; send(); };
      worker.onerror = function (e) { e.preventDefault(); worker.terminate(); clearTimeout(patience); if (sending) fail(); else { failed = true; ask(); } };
      worker.postMessage({ stamp: field("stamp").value, bits: +me.getAttribute("data-bits") });
    } catch (e) { failed = true; ask(); }
  }
  ["focusin", "input", "pointerdown"].forEach(function (what) { form.addEventListener(what, begin); });
  form.addEventListener("submit", function (e) {
    if (ready()) return;
    e.preventDefault();
    if (sending) return;
    begin();
    if (failed && !answered()) { fail(); return; }
    sending = true;
    say(me.getAttribute("data-checking"));
    send();
    if (field("answer") && !field("work").value && !answered()) patience = setTimeout(fail, 45000);
  });
  /* back from the next page: the form is there as it was left, no longer sending */
  window.addEventListener("pageshow", function (e) { if (e.persisted) { sending = false; say(""); } });
  /* a form sent back, or filled again by the browser, was touched before: it begins now */
  document.addEventListener("DOMContentLoaded", function () { var body = form.querySelector("textarea"); if (body && body.value) begin(); });
})();
