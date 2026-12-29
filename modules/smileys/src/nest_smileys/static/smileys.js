// Typed faces in a <textarea data-smileys>: ":)" becomes 🙂 at the space after it, or as the form is sent; Backspace right
// after gives back what was typed. Beside the box, a button with the usual emoji (their names are the server's, in this
// script's own tag). Over a <textarea data-marks>, buttons that mark the words chosen *bold*, _slanted_, ~struck~, or make a list.
// For other scripts: nestSmileys.smileys(text), .onlyEmoji(text), .marked(text), .drawn(text), .attach(root). Nothing is fetched or kept.
(() => {
  if (window.nestSmileys) return;
  const { label = "Emoji", rows = "[]", marks = "[]" } = document.currentScript?.dataset ?? {};

  // --- as nest.text does it (one is not changed without the other: tests/smileys_cases.json) ---
  const SMILEYS = {
    ":)": "🙂", ":-)": "🙂", ":D": "😄", ":-D": "😄", ";)": "😉", ";-)": "😉", ":(": "🙁", ":-(": "🙁",
    ":'(": "😢", ":’(": "😢", ":P": "😛", ":p": "😛", ":O": "😮", ":o": "😮", "<3": "❤\ufe0f", XD: "😆", xD: "😆",
    ":))": "😂", ":-))": "😂", ":((": "😢", ":-((": "😢",
  };
  const FACE = /[:;]-?\)|:[-'’]?\(|:-?D|:[PpOo]|<3|[Xx]D/;
  const SIGN = /[:;][-'’]?\(+|[:;]-?\)+|:-?D+|:[PpOo]|<3|[Xx]D+|[()]/g;
  const WORD = /[^ \t\n\r\f\v\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\r\n]/g;
  const ADDRESS = /:\/\/|^[("'<\[]*www\.[^.]/, DECIMAL = /^[.,][0-9]/, NOT_BEFORE = "\"#$%&'()*+-/:;<=>@[\\]^_`{|}~";

  function emojiOf(face) { // of ":)))" as of ":))", of "XDDD" as of "XD"
    const last = face.at(-1);
    let n = face.length;
    while (n && face[n - 1] === last) n--;
    const once = face.slice(0, n) + last;
    return (face.length > once.length && SMILEYS[once + last]) || SMILEYS[once];
  }

  function faces(text) {
    const found = [];
    if (!FACE.test(text)) return found;
    let opened = 0; // brackets open on this line: the one that closes them is no smile
    for (const { 0: word, index: from } of text.matchAll(WORD)) {
      if (word === "\n" || word === "\r") { opened = 0; continue; }
      const address = ADDRESS.test(word);
      for (const { 0: face, index: start } of word.matchAll(SIGN)) {
        const end = start + face.length, side = face.at(-1), next = word[end];
        const ends = next === undefined || (".,!?…".includes(next) && !DECIMAL.test(word.slice(end, end + 2)));
        const closes = side === ")" ? Math.min(opened, face.split(")").length - 1) : 0; // "(thanks :))": a smile, then the bracket's end
        const emoji = face.length > closes ? emojiOf(face.slice(0, face.length - closes)) : undefined;
        if (emoji && !address
          && (start === 0 || ("()".includes(side) && !NOT_BEFORE.includes(word[start - 1])))
          && ends) { found.push({ start: from + start, end: from + end - closes, emoji }); opened -= closes; }
        else if (side === "(") { if (face[0] === "(" || !ends) opened += face.split("(").length - 1; } // ":((" is sad too, and opens nothing
        else if (side === ")") opened -= closes;
      }
    }
    return found;
  }

  function smileys(text) {
    let out = "", at = 0;
    for (const f of faces(text)) { out += text.slice(at, f.start) + f.emoji; at = f.end; }
    return out + text.slice(at);
  }

  const EMOJI = "(?:[\\u{1f000}-\\u{1f1e5}\\u{1f200}-\\u{1f3fa}\\u{1f400}-\\u{1faff}\\u231a\\u231b\\u23e9-\\u23f3\\u23f8-\\u23fa\\u2600-\\u27bf"
    + "\\u2b05-\\u2b07\\u2b1b\\u2b1c\\u2b50\\u2b55]|[\\u00a9\\u00ae\\u203c\\u2049\\u2122\\u2139\\u2190-\\u21ff\\u25a0-\\u25ff\\u2934\\u2935\\u3030\\u303d"
    + "\\u3297\\u3299](?=\\ufe0f))[\\ufe0f\\u{1f3fb}-\\u{1f3ff}]{0,2}[\\u{e0020}-\\u{e007f}]{0,8}";
  const ONE = `(?:${EMOJI}(?:\\u200d${EMOJI}){0,9}|[\\u{1f1e6}-\\u{1f1ff}]{2}|[0-9#*]\\ufe0f?\\u20e3)`;
  const ONLY = new RegExp(`^[ \\t\\r\\n]*(?:${ONE}[ \\t\\r\\n]*){1,3}$`, "u");
  const onlyEmoji = (text) => ONLY.test(text);

  // --- words marked bold, slanted, struck: as nest.text.marked does it (tests/marks_cases.json) ---
  const STYLES = { "*": "b", _: "i", "~": "s" }, TAGS = { b: "strong", i: "em", s: "s" }, LETTER = /[\p{L}\p{N}]/u;
  function marked(text) { // [start, end, style], in order
    if (!/[*_~]/.test(text)) return text ? [[0, text.length, ""]] : [];
    const hidden = text.replace(/https?:\/\/[^\s<>"'`]+/gi, (url) => { const own = url.replace(/[.,;:!?…)\]}»”’*_~]+$/, "").length; return "x".repeat(own) + url.slice(own); });
    let opened = {}, pos = 0;
    const turns = [], out = [], on = new Set();
    const before = (at) => (/[\udc00-\udfff]/.test(hidden[at - 1] ?? "") ? hidden.slice(at - 2, at) : hidden[at - 1] ?? "");
    const after = (at) => (at < hidden.length ? String.fromCodePoint(hidden.codePointAt(at)) : "");
    for (const { 0: mark, index: start } of hidden.matchAll(/\*+|_+|~+|\n/g)) {
      if (mark === "\n") opened = {};
      if (mark === "\n" || mark.length > 2) continue;
      const kind = mark[0], end = start + mark.length, was = before(start), next = after(end), at = opened[kind];
      if (at && at[1] - at[0] === mark.length && !/\s/.test(was) && !LETTER.test(next)) {
        opened = Object.fromEntries(Object.entries(opened).filter(([, x]) => x[0] < at[0]));
        turns.push([...at, STYLES[kind]], [start, end, STYLES[kind]]);
      } else if (next && !/\s/.test(next) && !LETTER.test(was)) opened[kind] = [start, end];
    }
    for (const [start, end, style] of turns.sort((a, b) => a[0] - b[0])) {
      if (start > pos) out.push([pos, start, [...on].sort().join("")]);
      if (!on.delete(style)) on.add(style);
      pos = end;
    }
    if (pos < text.length) out.push([pos, text.length, [...on].sort().join("")]);
    return out;
  }
  function drawn(text) { // to be put in a page: elements and text, never HTML
    const all = document.createDocumentFragment();
    for (const [start, end, style] of marked(text)) {
      let node = document.createTextNode(text.slice(start, end));
      for (const s of [...style].reverse()) { const el = document.createElement(TAGS[s]); el.append(node); node = el; }
      all.append(node);
    }
    return all;
  }

  // --- the box ---
  const BOX = "textarea[data-smileys]:not([data-rich])"; // (what the editor writes is not in its textarea)
  const TYPED = ["insertText", "insertCompositionText", "insertLineBreak", "insertParagraph"];
  const been = new WeakSet(); // the boxes one was in: their caret is where it was left
  const carets = new WeakMap(); // of each box: its last texts just before and after a change, and the caret in each
  let busy = false, last = null; // the change just made, for Backspace

  function remember(box, value, caret) {
    const known = carets.get(box) ?? new Map();
    carets.set(box, known.set(value, caret));
    if (known.size > 40) known.delete(known.keys().next().value);
  }

  // through the browser's own editing where it can be, so that its undo knows of it
  function put(box, start, end, text, caret = start + text.length) {
    const was = box.value;
    busy = true;
    try {
      if (document.activeElement === box) {
        box.setSelectionRange(start, end);
        document.execCommand("insertText", false, text);
      }
      if (box.value === was) {
        box.setRangeText(text, start, end, "end");
        box.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
      }
      box.setSelectionRange(caret, caret);
    } finally { busy = false; }
  }

  // the face typed just before `at`, with nothing but the sentence's end between
  function faceBefore(value, at) {
    const line = value.lastIndexOf("\n", at - 1) + 1, text = at ? value.slice(line, at) : "", f = faces(text).at(-1);
    return f && !/[^.,!?…)]/.test(text.slice(f.end)) ? { start: line + f.start, end: line + f.end, emoji: f.emoji } : null;
  }

  function changed(box) {
    const { value, selectionStart: caret } = box, f = /[ \u00a0\n]/.test(value[caret - 1]) && caret === box.selectionEnd && faceBefore(value, caret - 1);
    if (!f) return;
    const now = caret - (f.end - f.start) + f.emoji.length;
    remember(box, value, caret);
    put(box, f.start, f.end, f.emoji, now);
    remember(box, box.value, now);
    last = { box, start: f.start, typed: value.slice(f.start, caret), left: box.value.slice(0, now - 1) + box.value.slice(now), caret: now - 1 };
  }

  document.addEventListener("input", (e) => {
    const box = e.target;
    if (busy || !box.matches?.(BOX)) return;
    const l = last;
    last = null;
    if (e.isComposing) return;
    if (e.inputType?.startsWith("history")) { // the browser's undo leaves the face selected: the next letter would erase it
      const at = carets.get(box)?.get(box.value);
      if (at !== undefined) box.setSelectionRange(at, at);
    } else if (l?.box === box && e.inputType === "deleteContentBackward" && box.value === l.left) {
      remember(box, l.left, l.caret);
      put(box, l.start, l.caret, l.typed);
    }
    else if (TYPED.includes(e.inputType)) changed(box);
  });
  // a keyboard that composes the space along with the word
  document.addEventListener("compositionend", (e) => {
    if (e.target.matches?.(BOX) && /[ \u00a0\n]$/.test(e.data)) setTimeout(changed, 0, e.target);
  });
  document.addEventListener("submit", (e) => { // before the page's own scripts read it
    close();
    for (const box of document.querySelectorAll(BOX)) {
      const f = box.form === e.target && faceBefore(box.value, box.value.length); // (one with form="…" may stand outside it)
      if (!f) continue;
      box.setRangeText(f.emoji, f.start, f.end, "end");
      box.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertReplacementText", data: f.emoji }));
    }
  }, true);

  // --- the button and its panel (one, that goes beside the button pressed) ---
  const boxes = new WeakMap(), popover = "popover" in HTMLElement.prototype;
  let panel = null, button = null; // the button whose panel is open

  const make = (tag, more) => {
    const { data = {}, ...attributes } = more, el = Object.assign(document.createElement(tag), data);
    for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value);
    return el;
  };

  function draw() {
    panel = make("div", { class: "smileys-panel", id: "smileys-panel", role: "toolbar", "aria-label": label, ...(popover ? { popover: "manual" } : { hidden: "" }) });
    for (const [title, row] of JSON.parse(rows)) {
      const group = make("div", { class: "smileys-row", role: "group", "aria-label": title });
      group.append(...row.map(([emoji, name]) => make("button", { type: "button", tabindex: "-1", title: name, "aria-label": name, data: { textContent: emoji } })));
      panel.append(group);
    }
    panel.querySelector("button").tabIndex = 0;
    panel.addEventListener("pointerdown", keep);
    panel.addEventListener("mousedown", keep);
    panel.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) insert(boxes.get(button), b.textContent); });
    panel.addEventListener("keydown", walk);
  }

  // the box keeps the focus: a phone's keyboard stays as it is, and the page does not move under the finger
  const keep = (e) => e.preventDefault();

  function insert(box, emoji) {
    if (box.disabled || box.readOnly) return;
    const [start, end] = been.has(box) ? [box.selectionStart, box.selectionEnd] : [box.value.length, box.value.length];
    if (box.maxLength >= 0 && box.value.length - (end - start) + emoji.length > box.maxLength) return;
    been.add(box);
    last = null;
    put(box, start, end, emoji);
  }

  function open(b, byKey) {
    close();
    if (!panel) draw();
    button = b;
    b.after(panel);
    b.setAttribute("aria-expanded", "true");
    b.setAttribute("aria-controls", panel.id);
    if (popover) panel.showPopover(); else panel.hidden = false;
    place();
    const box = boxes.get(b);
    if (byKey) panel.querySelector("[tabindex='0']").focus({ preventScroll: true });
    else if (document.activeElement !== box && !matchMedia("(pointer: coarse)").matches) { // (a phone's keyboard is not called)
      if (!been.has(box)) box.setSelectionRange(box.value.length, box.value.length);
      box.focus({ preventScroll: true });
    }
  }

  function close() {
    if (!button) return;
    const inside = panel.contains(document.activeElement) || document.activeElement === button, box = boxes.get(button);
    button.setAttribute("aria-expanded", "false");
    button = null;
    if (!popover) panel.hidden = true;
    else if (panel.matches(":popover-open")) panel.hidePopover();
    return inside && box;
  }

  // above the box, or under it where there is more room; within what a phone's keyboard leaves of the screen
  function place() {
    if (!button) return;
    const v = window.visualViewport, gap = 8, r = button.getBoundingClientRect(), box = boxes.get(button).getBoundingClientRect();
    const left = v?.offsetLeft ?? 0, top = v?.offsetTop ?? 0, width = v?.width ?? innerWidth, height = v?.height ?? innerHeight;
    const over = Math.min(r.top, box.top), under = Math.max(r.bottom, box.bottom); // what is written stays in sight
    const above = over - top - 2 * gap, below = top + height - under - 2 * gap, wide = Math.min(376, width - 2 * gap);
    panel.style.width = `${wide}px`;
    panel.style.maxHeight = "none";
    const up = above >= panel.offsetHeight || above >= below;
    panel.style.maxHeight = `${Math.min(height - 2 * gap, Math.max(100, up ? above : below))}px`;
    const high = panel.offsetHeight, within = (x, from, room) => Math.max(from + gap, Math.min(x, from + room - gap));
    panel.style.left = `${within(r.right - wide, left, width - wide)}px`;
    panel.style.top = `${within(up ? over - gap - high : under + gap, top, height - high)}px`;
  }

  function walk(e) {
    const all = [...panel.querySelectorAll("button")], at = all.indexOf(document.activeElement);
    if (at < 0 || e.ctrlKey || e.metaKey || e.altKey) return;
    let to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: all.length - 1 }[e.key];
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { // the nearest in the next line
      const down = e.key === "ArrowDown" ? 1 : -1, r = all[at].getBoundingClientRect();
      const far = all.map((b) => b.getBoundingClientRect()).map((x) => ((x.top - r.top) * down > 4 ? Math.abs(x.top - r.top) * 1000 + Math.abs(x.left - r.left) : Infinity));
      to = far.indexOf(Math.min(...far));
      if (far[to] === Infinity) to = at;
    }
    if (to === undefined) return;
    e.preventDefault();
    if (!all[to]) return;
    all[at].tabIndex = -1;
    all[to].tabIndex = 0;
    all[to].focus();
  }

  // --- the buttons that mark words, over the box ---
  const MARKED = "textarea[data-marks]:not([data-rich])", bars = new WeakSet(), ITEM = "• ";

  function change(box, start, end, text, from, to) {
    if (box.maxLength >= 0 && box.value.length - (end - start) + text.length > box.maxLength) return;
    been.add(box);
    last = null;
    put(box, start, end, text);
    box.setSelectionRange(from, to);
  }

  // the words chosen (none: the one the caret is in), each line by itself; pressed again, the marks go
  function markWords(box, sign) {
    const { value } = box, letter = (at) => LETTER.test(value[at] ?? "");
    let [start, end] = been.has(box) ? [box.selectionStart, box.selectionEnd] : [value.length, value.length];
    if (start === end && letter(start - 1) && letter(end)) { while (letter(start - 1)) start--; while (letter(end)) end++; }
    while (start < end && /\s/.test(value[start])) start++;
    while (start < end && /\s/.test(value[end - 1])) end--;
    if (start === end) { change(box, start, end, sign + sign, start + 1, start + 1); return; }
    const said = value.slice(start, end), wrapped = (t) => t.length > 2 && t[0] === sign && t.at(-1) === sign;
    if (value[start - 1] === sign && value[end] === sign) return change(box, start - 1, end + 1, said, start - 1, end - 1);
    const all = said.split("\n"), off = all.every((l) => !l.trim() || wrapped(l.trim()));
    const text = all.map((l) => l.replace(/^(\s*(?:• )?)(.*?)(\s*)$/, (_, a, words, b) => (words ? a + (off ? words.slice(1, -1) : sign + words + sign) + b : l))).join("\n");
    change(box, start, end, text, start, start + text.length);
  }

  function listLines(box) {
    const { value } = box, [a, b] = been.has(box) ? [box.selectionStart, box.selectionEnd] : [value.length, value.length];
    const start = value.lastIndexOf("\n", a - 1) + 1, stop = value.indexOf("\n", b), end = stop < 0 ? value.length : stop;
    const all = value.slice(start, end).split("\n"), off = all.every((l) => l.startsWith(ITEM));
    const text = all.map((l) => (off ? l.slice(ITEM.length) : l.startsWith(ITEM) || (!l.trim() && all.length > 1) ? l : ITEM + l)).join("\n");
    change(box, start, end, text, a === b ? start + text.length : start, start + text.length);
  }

  const press = (box, sign) => { if (!box.disabled && !box.readOnly) (sign === ITEM.trim() ? listLines : markWords)(box, sign); };

  function bar(box) {
    const all = JSON.parse(marks);
    if (!all.length) return;
    bars.add(box);
    if (document.activeElement === box) been.add(box);
    const row = make("div", { class: "marks-bar", role: "group", "aria-label": all[0][1] });
    row.append(...all.slice(1).map(([sign, name, letter, key]) => {
      const b = make("button", { type: "button", class: "marks-button", title: key ? `${name} (Ctrl+${key.toUpperCase()})` : name, "aria-label": name, "data-mark": sign, data: { textContent: letter } });
      b.addEventListener("pointerdown", keep);
      b.addEventListener("mousedown", keep);
      b.addEventListener("click", () => press(box, sign));
      return b;
    }));
    box.before(row);
    box.addEventListener("keydown", (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.isComposing) return;
      const one = all.slice(1).find(([, , , key]) => key && key === e.key.toLowerCase());
      if (one) { e.preventDefault(); press(box, one[0]); }
    });
  }

  const outside = (target) => button && !panel.contains(target) && !button.contains(target);
  document.addEventListener("pointerdown", (e) => { if (outside(e.target)) close(); }, true);
  document.addEventListener("focusin", (e) => {
    if (e.target.matches?.(`${BOX}, ${MARKED}`)) been.add(e.target);
    if (outside(e.target) && e.target !== boxes.get(button)) close();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !button || e.isComposing) return;
    e.preventDefault();
    e.stopPropagation(); // the panel's alone, not a dialog's around it
    (close() || null)?.focus({ preventScroll: true });
  }, true);
  addEventListener("resize", place);
  addEventListener("scroll", (e) => { if (e.target !== panel) place(); }, { capture: true, passive: true });
  window.visualViewport?.addEventListener("resize", place);
  window.visualViewport?.addEventListener("scroll", place);

  // the button of each box, once
  function attach(root = document) {
    for (const box of root.querySelectorAll(MARKED)) if (!bars.has(box)) bar(box);
    if (rows === "[]") return;
    for (const box of root.querySelectorAll(BOX)) {
      if (boxes.has(box)) continue;
      const b = make("button", { type: "button", class: "smileys-button", title: label, "aria-label": label, "aria-expanded": "false", data: { textContent: "🙂" } });
      boxes.set(box, b);
      boxes.set(b, box);
      if (document.activeElement === box) been.add(box);
      b.addEventListener("pointerdown", keep);
      b.addEventListener("mousedown", keep);
      b.addEventListener("click", (e) => { if (button === b) close(); else open(b, e.detail === 0); });
      box.after(b);
    }
  }

  window.nestSmileys = { smileys, onlyEmoji, marked, drawn, attach };
  // after the page's other scripts: one that looks for a form's first button finds its own
  if (document.readyState === "complete") attach();
  else { document.addEventListener("DOMContentLoaded", () => attach()); addEventListener("load", () => attach()); }
  document.addEventListener("nest:embedded", (e) => attach(e.detail || document));
  document.addEventListener("htmx:afterSwap", (e) => attach(e.target || document));
})();
