"""The export of a whole roll goes on past a strip that cannot be exported and says which it was (app/static/export.js). The script runs in node with a
page of dummies. Local addition (Film-scanner, 2026-12-27), not upstream."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"

PAGE = r"""
const ids = {}, asked = [], left = [];
class El { constructor(t) { Object.assign(this, { t, kids: [], hidden: false, textContent: "", title: "", disabled: false, checked: false, value: "", style: {}, dataset: {}, children: [], options: [] }); this.classList = { toggle() {}, add() {}, remove() {}, contains: () => false }; }
  append(...k) { this.kids.push(...k); } prepend() {} before() {} after() {} remove() {} replaceChildren() {} setAttribute() {} removeAttribute() {} getAttribute() { return null; } addEventListener() {} dispatchEvent() {} close() {} showModal() {} closest() { return new El("x"); }
  querySelector(q) { return (this.found ||= {})[q] ||= new El(q); } querySelectorAll() { return []; } cloneNode() { return new El(this.t); } get content() { return this; } get firstElementChild() { return new El("x"); } }
globalThis.document = { getElementById: (id) => (ids[id] ||= new El(id)), createElement: (t) => new El(t), querySelector: () => new El("x"), querySelectorAll: () => [], addEventListener() {}, body: new El("body"), documentElement: new El("html") };
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.dispatchEvent = () => {};
globalThis.Event = class { constructor(t) { this.type = t; } };
globalThis.MutationObserver = class { observe() {} };
globalThis.sessionStorage = { getItem: () => null, setItem: (k, v) => left.push(JSON.parse(v).map((p) => p.strip)), removeItem() {} };
globalThis.optiscanStrip = { id: "a", url: (u, on) => `${u}?scan=${on}` };
globalThis.optiscanMany = { active: true, strips: () => ["a", "b", "c", "d"], places: () => [], list: { strips: [], length: 0 } };
const answers = ANSWERS;
globalThis.fetch = async (u, o) => {
  const on = (/scan=(.*)/.exec(u) || [])[1];
  if (o?.method !== "POST" || !u.startsWith("/api/export?")) return { ok: true, status: 200, json: async () => ({}) };
  asked.push(on);
  const said = answers[on];
  if (said === "no answer") throw new TypeError("Failed to fetch");
  return { ok: !said, status: said ? 500 : 200, json: async () => (said ? { error: said } : { seconds: 1, results: [{ format: "jpeg", files: [`${on}-1.jpg`, `${on}-2.jpg`] }] }) };
};
"""


@unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
class GoesOn(unittest.TestCase):
    def export(self, answers: dict, places: str = "['a', 'b', 'c', 'd'].flatMap((strip) => [{ strip, own: 1 }, { strip, own: 2 }])") -> dict:
        with tempfile.TemporaryDirectory() as t:
            for name in ("export.js", "paths.js"):
                shutil.copy(STATIC / name, t)
            (Path(t) / "package.json").write_text('{"type": "module"}')
            (Path(t) / "prefs.js").write_text("export const pref = (k) => (k === 'export' ? { targets: [{ format: 'jpeg', on: true, folder: '' }] } : undefined); export const setPref = () => {}; export const forget = () => {};")
            (Path(t) / "rollplace.js").write_text("export const inPlace = (x) => x, look = async () => {}, place = () => null, reveal = async () => {};")
            (Path(t) / "do.js").write_text(PAGE.replace("ANSWERS", json.dumps(answers)) + f"await import('./export.js');\nawait optiscanExport(null, {places});\n"
                                           "console.log(JSON.stringify({ asked, note: ids['ex-note'].textContent, saved: ids.saved.textContent, left })); process.exit(0);", encoding="utf-8")
            r = subprocess.run(["node", str(Path(t) / "do.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_a_strip_that_fails_stops_no_other_and_is_named_with_its_reason(self):
        got = self.export({"b": "The scan is damaged."})
        self.assertEqual(got["asked"], ["a", "b", "c", "d"])
        self.assertEqual(got["left"][0], list("bbccdd"))  # what a page loaded anew goes on with
        self.assertEqual(got["saved"], "Exported: 6 files. FAILED: strip 2 (The scan is damaged)")
        self.assertIn("6 files in 3 s. FAILED: strip 2 (The scan is damaged). ", got["note"])

    def test_strips_with_the_same_reason_are_said_together(self):
        got = self.export({"a": "The disk is full", "b": "The scan is damaged.", "d": "The disk is full"})
        self.assertEqual(got["saved"], "Exported: 2 files. FAILED: strips 1, 4 (The disk is full); strip 2 (The scan is damaged)")

    def test_when_none_could_be_exported_nothing_is_called_exported(self):
        got = self.export(dict.fromkeys("abcd", "The disk is full"))
        self.assertEqual((got["asked"], got["saved"]), (list("abcd"), "Export failed: strips 1, 2, 3, 4 (The disk is full)"))

    def test_a_program_that_does_not_answer_is_not_asked_for_the_other_strips(self):
        got = self.export({"b": "no answer"})
        self.assertEqual(got["asked"], ["a", "b"])
        self.assertIn("Export failed: Failed to fetch. 2 files of the strips before it are written", got["saved"])

    def test_one_strip_alone_says_its_reason_as_before(self):
        got = self.export({"a": "The scan is damaged."}, "[{ strip: 'a', own: 1 }]")
        self.assertEqual(got["saved"], "Export failed: The scan is damaged.")


if __name__ == "__main__":
    unittest.main()
