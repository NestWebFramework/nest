/* keys.js: the keys pages' buttons, with the browser's own APIs (no library).
   - /cheie and /invitatie: the code after # (never sent to the server) fills the form and
     is sent once;
   - the key shown (data-key-panel: right after an account is made, or a new one made on the
     account's page): its link copied or sent, a QR code of it, a small file; kept (told to the
     server) once its player says so or has copied, sent or downloaded it; after a key that
     replaced another, the other devices signed out if its player presses so (data-key-others),
     the key staying on the page;
   - the account: "Make a new key" (a word first when a kept one would stop working) shows it;
   - passkeys: sign in (data-passkey-enter) or keep the account with this device
     (data-passkey-register); the box (data-passkeys) carries the module's address, the
     form token and the words to say. */
(function () {
  // inside a page that drives these buttons itself (the game's book): nothing to do here
  if (document.querySelector("[data-keys-own]")) return;
  // a social app's own browser (Facebook, Instagram…), as it names itself: its word shown, no file
  // offered (none downloads there), even when the server saw the page asked otherwise
  if (/FBAN\/|FBAV\/|FB_IAB|FBIOS|FB4A|Instagram|Messenger|musical_ly|TikTok|BytedanceWebview| Line\/|Snapchat|LinkedInApp|Pinterest\/|Twitter for/.test(navigator.userAgent || "")) {
    document.querySelectorAll("[data-in-app-note]").forEach(function (n) { n.hidden = false; });
    document.querySelectorAll("[data-key-download]").forEach(function (b) { b.parentNode.hidden = true; });
  }
  // the key's form, or an invitation's (/invitatie#code): the same way in
  var form = document.querySelector("[data-key-form], [data-invite-form]");
  function fromHash() {
    if (!form || location.hash.length <= 1) return;
    var code = decodeURIComponent(location.hash.slice(1));
    history.replaceState(null, "", location.pathname + location.search);
    form.querySelector("input[name=cod]").value = code;
    form.submit();
  }
  fromHash();
  // another link opened in this same tab changes only what follows # (no new page): sent too
  window.addEventListener("hashchange", fromHash);

  var box = document.querySelector("[data-passkeys]");
  var base = box ? box.dataset.base : "";
  var csrf = box ? box.dataset.csrf : "";
  var say = document.querySelector("[data-passkey-say]");

  function tell(key) {
    if (!say || !box) return;
    say.textContent = box.dataset["msg" + key.charAt(0).toUpperCase() + key.slice(1)] || box.dataset.msgRefused || "";
    say.hidden = !say.textContent;
  }
  function post(path, body) {
    return fetch(base + path, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body || {}),
    }).then(function (r) { return r.json(); });
  }
  function saveFile(name, text) {
    // the anchor in the page while it is clicked (some phones ignore a detached one); its
    // address freed later, never right away (that could cancel the download)
    var a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = name;
    a.rel = "noopener";
    a.hidden = true;
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 60000);
  }
  function done(button) {
    if (button.textContent.indexOf("✓") < 0) button.textContent += " ✓";
  }
  // the text copied: the clipboard, else the old way (the field selected, "copy"); false when
  // neither works (the field stays selected, to copy by hand)
  function copy(text, field) {
    function old() {
      if (!field) return false;
      field.focus({ preventScroll: true });
      field.select();
      field.setSelectionRange(0, text.length);
      try { return document.execCommand("copy"); } catch (e) { return false; }
    }
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, old);
    }
    return Promise.resolve(old());
  }

  // the key shown (just after an account is made, or a new key made on the account's page):
  // its link copied, sent, scanned as a QR code, downloaded; kept once its player says so or
  // has copied, sent or downloaded it
  var panel = document.querySelector("[data-key-panel]");
  function keptNow() {
    if (!panel || panel.dataset.keptSaid) return Promise.resolve();
    panel.dataset.keptSaid = "1";
    return fetch(panel.dataset.base + "/cheie/salvata.json", {
      method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": panel.dataset.csrf },
    }).catch(function () { panel.dataset.keptSaid = ""; });
  }
  if (panel) {
    var field = panel.querySelector("[data-key-url]");
    var said = panel.querySelector("[data-key-said]");
    var shown = function (text) { said.textContent = text; said.hidden = !text; };
    var link = function () { return field.value; };
    var share = panel.querySelector("[data-key-share]");
    if (share && navigator.share) share.hidden = false;
    field.addEventListener("focus", function () { field.select(); });
    panel.querySelector("[data-key-copy]").addEventListener("click", function (e) {
      var b = e.currentTarget;
      copy(link(), field).then(function (ok) {
        shown(ok ? panel.dataset.msgCopied : panel.dataset.msgSelect);
        if (ok) { done(b); keptNow(); }
      });
    });
    if (share) share.addEventListener("click", function () {
      navigator.share({ title: panel.dataset.title, text: panel.dataset.text, url: link() })
        .then(function () { done(share); keptNow(); }, function () { /* closed: nothing sent */ });
    });
    var down = panel.querySelector("[data-key-download]");
    if (down) down.addEventListener("click", function () {
      var code = panel.querySelector("[data-key-code]").textContent;
      saveFile(panel.dataset.file || "key.txt", panel.dataset.text + "\n\n" + link() + "\n\n" + code + "\n");
      done(down);
      shown(panel.dataset.msgSaved);
      keptNow();
    });
    var kept = panel.querySelector("[data-key-kept]");
    if (kept) kept.addEventListener("click", function () {
      kept.disabled = true;
      keptNow().then(function () { location.reload(); });
    });
  }

  // the other devices signed out, offered beside a new key; the key stays where it is
  var others = panel && panel.querySelector("[data-key-others]");
  if (others) others.querySelector("[data-key-out]").addEventListener("click", function (e) {
    var b = e.currentTarget, words = others.querySelector("[data-key-out-said]");
    b.disabled = true;
    words.textContent = "";
    post("/dispozitive/iesire-toate.json").then(function (r) {
      if (!r || !r.ok) throw new Error("refused");
      var on = r.passkeys.filter(function (n, i, all) { return n && all.indexOf(n) === i; }).join(", ");
      others.querySelector("[data-key-others-ask]").hidden = true;
      words.textContent = others.dataset.msgOut
        + (r.passkeys.length ? " " + others.dataset.msgPasskeys + (on ? " (" + on + ")" : "") + "." : "");
    }).catch(function () { b.disabled = false; words.textContent = others.dataset.msgFailed; });
  });

  // the account: a new key made (after a word that the kept one stops working), then shown
  var confirmBox = document.querySelector("[data-key-confirm]");
  function makeKey(b) {
    b.disabled = true;
    if (confirmBox) confirmBox.hidden = true;
    post("/cheie/noua.json").then(function (k) {
      if (!k || !k.code) throw new Error("refused"); // refused (signed out, an old page)
      panel.querySelector("[data-key-url]").value = k.link;
      panel.querySelector("[data-key-code]").textContent = k.code;
      panel.querySelector("[data-key-qr]").innerHTML = k.qr || ""; // the server's own SVG
      panel.dataset.keptSaid = "";
      if (others) others.hidden = !k.others;
      // (the page's own signing out opens the page again, without the key: gone while it is shown)
      var away = document.querySelector('form[action$="/dispozitive/iesire-toate"]');
      if (away) away.hidden = true;
      panel.hidden = false;
      b.hidden = true;
      panel.scrollIntoView({ block: "start", behavior: "smooth" });
    }).catch(function () { b.disabled = false; tell("refused"); });
  }
  document.querySelectorAll("[data-key-new]").forEach(function (b) {
    b.addEventListener("click", function () {
      if (b.hasAttribute("data-kept") && confirmBox) { confirmBox.hidden = false; return; }
      makeKey(b);
    });
    if (confirmBox) {
      confirmBox.querySelector("[data-key-sure]").addEventListener("click", function () { makeKey(b); });
      confirmBox.querySelector("[data-key-cancel]").addEventListener("click", function () { confirmBox.hidden = true; });
    }
  });

  // passkeys
  if (!box) return;
  var supported = !!(window.PublicKeyCredential && navigator.credentials);
  box.querySelectorAll("[data-passkey-enter], [data-passkey-register]").forEach(function (b) { b.hidden = !supported; });
  box.querySelectorAll("[data-passkey-none]").forEach(function (p) { p.hidden = supported; });
  if (!supported) return;

  function b64(buf) {
    var s = "", bytes = new Uint8Array(buf);
    for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function unb64(text) {
    var s = atob(text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4));
    var bytes = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) bytes[i] = s.charCodeAt(i);
    return bytes.buffer;
  }
  function common(cred) {
    return {
      id: cred.id, rawId: b64(cred.rawId), type: cred.type,
      authenticatorAttachment: cred.authenticatorAttachment || null,
      clientExtensionResults: cred.getClientExtensionResults ? cred.getClientExtensionResults() : {},
    };
  }
  box.querySelectorAll("[data-passkey-enter]").forEach(function (b) {
    var road = b.dataset.passkeyEnter || "/acces"; // the sign-in's, or the panel's step
    b.addEventListener("click", function () {
      post(road + "/optiuni").then(function (got) {
        var o = got.options;
        return navigator.credentials.get({ publicKey: {
          challenge: unb64(o.challenge), rpId: o.rpId, timeout: o.timeout,
          userVerification: o.userVerification,
          allowCredentials: (o.allowCredentials || []).map(function (c) { return { id: unb64(c.id), type: c.type }; }),
        } }).then(function (cred) {
          var c = common(cred);
          c.response = {
            clientDataJSON: b64(cred.response.clientDataJSON),
            authenticatorData: b64(cred.response.authenticatorData),
            signature: b64(cred.response.signature),
            userHandle: cred.response.userHandle ? b64(cred.response.userHandle) : null,
          };
          return post(road, { ticket: got.ticket, credential: c });
        });
      }).then(function (r) {
        if (r.ok) location.assign(b.dataset.next || r.go || "/");
        else tell(r.why || "refused");
      }).catch(function () { tell("cancelled"); });
    });
  });
  box.querySelectorAll("[data-passkey-register]").forEach(function (b) {
    b.addEventListener("click", function () {
      b.disabled = true;
      post("/acces/inregistrare/optiuni").then(function (got) {
        var o = got.options;
        return navigator.credentials.create({ publicKey: {
          challenge: unb64(o.challenge), rp: o.rp,
          user: { id: unb64(o.user.id), name: o.user.name, displayName: o.user.displayName },
          pubKeyCredParams: o.pubKeyCredParams, timeout: o.timeout, attestation: o.attestation,
          authenticatorSelection: o.authenticatorSelection,
          excludeCredentials: (o.excludeCredentials || []).map(function (c) { return { id: unb64(c.id), type: c.type }; }),
        } }).then(function (cred) {
          var c = common(cred);
          c.response = {
            clientDataJSON: b64(cred.response.clientDataJSON),
            attestationObject: b64(cred.response.attestationObject),
            transports: cred.response.getTransports ? cred.response.getTransports() : [],
          };
          return post("/acces/inregistrare", { ticket: got.ticket, credential: c });
        });
      }).then(function (r) {
        if (r.ok && b.dataset.next) location.assign(b.dataset.next); // offered on the way in: on to there
        else if (r.ok) location.reload();
        else { tell(r.why || "refused"); b.disabled = false; }
      }).catch(function () { tell("cancelled"); b.disabled = false; });
    });
  });
})();
