"""pwa: an app's name may carry the address it is installed from (a game's worlds, each its app)."""

from __future__ import annotations

import json
import shutil
import subprocess
from importlib.resources import files

import pytest
from nest_pwa import core


def test_a_name_takes_the_subdomain_it_is_installed_from():
    assert core.named("Voievodate · {subdomain}", "alfa.voievodate.ro") == "Voievodate · Alfa"
    assert core.named("Voievodate · {subdomain}", "voievodate.ro") == "Voievodate"  # the bare domain: no separator left
    assert core.named("Voievodate · {subdomain}", "www.voievodate.ro") == "Voievodate"
    assert core.named("{subdomain}", "beta.voievodate.ro:443") == "Beta"
    assert core.named("Transportul.ro", "app.transportul.ro") == "Transportul.ro"  # no placeholder: as it is


WORKER = """
const fs = require("fs"), vm = require("vm");
const kept = new Map();
const cache = { put: async (k, v) => kept.set(String(k), v), match: async (k) => kept.get(String(k)),
  delete: async (k) => kept.delete(String(k)), keys: async () => [...kept.keys()] };
const on = {}, U = "https://site.test/play/";
const g = { caches: { open: async () => cache, match: async () => undefined, keys: async () => [] },
  self: { addEventListener: (n, f) => (on[n] = f), location: { origin: "https://site.test" } },
  Response, Headers, URL, Promise, Date, console, encodeURIComponent, setTimeout: () => 0 };
let answer;
g.fetch = async () => { if (!answer) throw new Error("no network");
  const r = new Response("<title>t</title>" + answer.text, { headers: { "content-type": "text/html", ...answer.headers } });
  Object.defineProperty(r, "type", { value: "basic" }); r.clone = () => new Response("<title>t</title>" + answer.text, { headers: r.headers });
  return r; };
vm.runInNewContext(fs.readFileSync(0, "utf8"), g);
async function visit(a) { answer = a; const waits = []; let got;
  on.fetch({ request: { method: "GET", url: U, mode: "navigate" }, respondWith: (p) => (got = p), waitUntil: (p) => waits.push(p) });
  const r = await got; await Promise.all(waits); return r.status + " " + (await r.text()).replace("<title>t</title>", ""); }
(async () => {
  const out = [];
  out.push(await visit({ text: "for anyone", headers: {} }), await visit(null));
  out.push(await visit({ text: "mine", headers: { "cache-control": "private, no-cache" } }), await visit(null));
  console.log(JSON.stringify(out));
})();
"""


def test_a_copy_kept_before_signing_in_goes_once_the_page_is_private():
    """The copy read offline is of a page for anyone; signed in, the same address keeps none, not the old one either."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not here")
    script = (files("nest_pwa") / "worker.js").read_text(encoding="utf-8")
    config = {"precache": [], "never": [], "offline": "/offline", "pages": 5, "pagesCache": "p", "icon": ""}
    script = script.replace("__VERSION__", "v").replace("__CONFIG__", json.dumps(config))
    run = subprocess.run([node, "-e", WORKER], input=script, capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(run.stdout) == ["200 for anyone", "200 for anyone", "200 mine", "503 Offline"]
