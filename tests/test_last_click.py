"""The frame clicked last is the one shown, and a correction is never lost, however the clicks fall into the exchange of strips: the
real functions of main.js (pick, show, openScan), strip.js and manystrips.js (go, missed) in node, against a program that answers late."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"

BEFORE = """
const store = new Map([["optiscan-tab", "edit"], ["optiscan-strip", JSON.stringify({ id: "a", preview: false, label: "a" })]]), listeners = {};
globalThis.sessionStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
globalThis.location = { pathname: "/", search: "", reload() { throw new Error("reload"); } };
const any = () => ({ textContent: "", hidden: false, dataset: {}, classList: { toggle() {}, contains: () => false }, addEventListener() {}, scrollIntoView() {} });
globalThis.document = { addEventListener() {}, getElementById: any, querySelector: (q) => (q.includes(".card.on") ? { dataset: { n: String(state.frame) } } : null) };
globalThis.window = globalThis;
globalThis.CustomEvent = class { constructor(type, o) { this.type = type; this.detail = o?.detail; } };
globalThis.addEventListener = (n, f) => (listeners[n] ||= []).push(f);
globalThis.removeEventListener = (n, f) => { listeners[n] = (listeners[n] || []).filter((g) => g !== f); };
globalThis.dispatchEvent = (e) => { for (const f of [...(listeners[e.type] || [])]) f(e); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms)), COUNT = { a: 6, b: 3, c: 4 }, saved = {};
let late = () => 1;  // ms an answer takes
globalThis.fetch = async (u, init) => {
  const on = /[?&]scan=([^&]*)/.exec(u)?.[1], doc = u.startsWith("/api/open") ? { id: JSON.parse(init.body).name, preview: false, label: "x" }
    : u.startsWith("/api/scan") ? { id: on, name: on, ready: true, frames: Array.from({ length: COUNT[on] }, (_, i) => ({ number: i + 1 })) } : { brightness: 0, rotation: 0 };
  await wait(late(u));
  if (init?.method === "PUT") (saved[on] ||= {})[/frame\\/(\\d+)/.exec(u)[1]] = JSON.parse(init.body).brightness;
  return new Response(JSON.stringify(doc), { status: 200 });
};
// what main.js has round the functions taken from it
const state = { scan: null, frame: 1, settings: {} }, textures = new Map(), known = {}, dirty = new Set(), fine = { serial: 0 };
let version = 0, between = false, undo = null, saveTimer = 0, film = "colour", bw = false, saving = Promise.resolve();
const $ = any, json = (u) => fetch(u).then((r) => r.json()), clean = (s) => ({ ...s }), filmOf = () => "colour", hidden = () => false, busy = () => {};
const showBw = () => {}, baseNote = () => {}, updateUi = () => {}, buildStrips = () => {}, loadFrame = async () => {}, bring = async () => {}, followTurn = () => {};
const DEFAULTS = {};  // ring.js: what the frames of the open scan come with
function apart(on) { between = on; }
window.optiscanSave = async () => {
  await saving;
  if (dirty.size && !between) { const on = state.scan.id, all = [...dirty]; dirty.clear(); saving = Promise.all(all.map((n) => fetch(`/api/frame/${n}/settings?scan=${on}`, { method: "PUT", body: JSON.stringify(state.settings[n]) }))); await saving; }
  return !dirty.size;
};
const inDust = false, page = window, stamp = {}, asked = ["a", "b", "c"];
const row = asked.flatMap((s) => Array.from({ length: COUNT[s] }, (_, i) => ({ strip: s, number: i + 1 })));
const list = { row, of: (s, n) => row.findIndex((p) => p.strip === s && p.number === +n) + 1, at: (n) => row[n - 1] || null }, active = () => true, here = () => window.optiscanShows();
"""

AFTER = """
window.optiscanMany = { go, missed, beyond: () => false };
await openScan();
const at = () => `${state.scan.id}${state.frame}`;
/** As the person clicks what the page shows: a card of the strip whose frames it has, else a frame of the others. */
const click = (s, n) => (state.scan.id === s ? pick(n) : go({ strip: s, number: n }));
const rest = async () => { for (let still = 0; still < 3; still++) { await wait(8); if (optiscanStrip.busy || between || state.scan.id !== optiscanStrip.id) still = 0; } };
const said = [];
"""


def function(src: str, begins: str) -> str:
    """The function (or the line) of a script that begins like this, up to the line that closes it."""
    at = src.index(begins)
    line = src[at:src.index("\n", at)]
    return line if re.search(r";\s*(//.*)?$", line) else src[at:src.index("\n}", at) + 2]


def page(static: Path = STATIC) -> str:
    main, many = ((static / n).read_text(encoding="utf-8") for n in ("main.js", "manystrips.js"))
    parts = [function(main, b) for b in ("const pick = ", "window.optiscanShows = ", "async function show(n) {", "async function openScan(", "let wanted = ", "let opening = 0;",
                                         'window.addEventListener("optiscan:opened"', 'window.addEventListener("optiscan:opening"')]
    order = [parts[4], parts[5], *parts[:4], *parts[6:]]
    return "\n".join([BEFORE, (static / "strip.js").read_text(encoding="utf-8"), *order, *(function(many, b) for b in ("async function go(p) {", "function missed(strip, n) {")), AFTER])


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class LastClick(unittest.TestCase):
    static = STATIC

    def run_page(self, does):
        with tempfile.TemporaryDirectory() as t:
            js = Path(t) / "page.mjs"
            js.write_text(page(self.static) + does + "\nconsole.log(JSON.stringify(said)); process.exit(0);", encoding="utf-8")
            r = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=100)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return json.loads(r.stdout)

    def test_a_card_of_the_strip_that_has_just_come_while_the_one_asked_for_before_is_on_its_way(self):
        """The strip is in the page with the first frame asked for, a second one of it is being brought: the click on a third counts."""
        said = self.run_page("""late = (u) => (u.startsWith("/api/open") ? 90 : 16);
            click("b", 3); await rest(); go({ strip: "a", number: 1 }); while (optiscanStrip.busy) await wait(1);
            go({ strip: "a", number: 6 }); while (state.scan.id !== "a" && optiscanStrip.busy) await wait(1);
            click("a", 5); await rest(); said.push(at());""")
        self.assertEqual(said, ["a5"])

    def test_two_clicks_on_the_strip_that_is_brought_back(self):
        said = self.run_page("""late = (u) => (u.startsWith("/api/open") ? 5 : 15);
            click("b", 1); await rest(); go({ strip: "a", number: 2 }); while (optiscanStrip.id !== "a") await wait(1);
            click("b", 3); while (optiscanStrip.id !== "b") await wait(1); said.push(state.scan.id, between); click("b", 1); await rest(); said.push(at());""")
        self.assertEqual(said, ["b", True, "b1"])

    def test_no_correction_is_taken_between_two_strips_and_lost(self):
        """A correction the page takes arrives at the program: as soon as it takes one again, while strips are exchanged."""
        said = self.run_page("""late = (u) => (u.startsWith("/api/open") ? 90 : 16);
            click("b", 3); await rest(); go({ strip: "a", number: 1 }); while (optiscanStrip.id !== "a") await wait(1);
            go({ strip: "a", number: 6 }); await wait(1); while (between) await wait(1);
            const n = state.frame, on = at(); state.settings[n] = { ...state.settings[n], brightness: 7 }; dirty.add(n);
            await rest(); await optiscanSave(); said.push(on, saved);""")
        self.assertEqual(said, ["a6", {"a": {"6": 7}}])

    def test_many_clicks_at_any_moment(self):
        said = self.run_page("""let seed = 11; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648; late = () => rnd() * 9; const wrong = [];
            for (let k = 0; k < 100; k++) { let p; const all = []; for (let i = 0; i < 2 + rnd() * 3; i++) { p = row[Math.floor(rnd() * row.length)]; all.push(p.strip + p.number); click(p.strip, p.number); await wait(rnd() * 14); }
              await rest(); if (at() !== p.strip + p.number) wrong.push([all, at()]); }
            said.push(wrong.length, wrong.slice(0, 3));""")
        self.assertEqual(said, [0, []])


if __name__ == "__main__":
    unittest.main()
