/* link.js: the link that sets a password. On its page the code after # (sent to no server by the
   browser itself) fills the form's field and leaves the address bar; in the panel, the link shown is copied. */
(function () {
  var form = document.querySelector("[data-password-link]");
  function fromHash() {
    if (location.hash.length <= 1) return;
    var code = location.hash.slice(1), field = form.querySelector("input[name=code]");
    history.replaceState(null, "", location.pathname + location.search);
    field.value = code;
    field.parentNode.hidden = true;
    form.querySelector("input[name=new]").focus();
  }
  if (form) {
    fromHash();
    window.addEventListener("hashchange", fromHash); // another link opened in the same tab
  }

  var link = document.querySelector("[data-link]"), button = document.querySelector("[data-link-copy]");
  if (!link || !button) return;
  button.hidden = false;
  link.addEventListener("focus", function () { link.select(); });
  button.addEventListener("click", function () {
    function old() { link.focus(); link.select(); try { return document.execCommand("copy"); } catch (e) { return false; } }
    var went = navigator.clipboard && window.isSecureContext
      ? navigator.clipboard.writeText(link.value).then(function () { return true; }, old) : Promise.resolve(old());
    went.then(function (ok) { if (ok) button.textContent = button.dataset.done + " ✓"; });
  });
})();
