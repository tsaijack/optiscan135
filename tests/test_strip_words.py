"""The word on the label of a strip in the row of a roll: "new" in Edit on one nobody has looked at yet (app/rolls.py unseen, static/manystrips.js), and what is
left to repair in Dust, by the numbers of the button (static/rollwork.js). Local addition (Film-scanner, 2026-12-28), not upstream: docs/several-strips.md."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_roll_windows as windows  # it sets the path to app/
import test_rolls
import rolls
import scanner
import server
from clearing import No

STATIC, A, B, C = windows.STATIC, windows.A, windows.B, windows.C


class Unseen(test_rolls.Bed):
    def files(self):
        return {str(p.relative_to(self.scans)): p.read_bytes() for p in self.scans.rglob("*") if p.is_file()}

    def test_only_a_strip_scanned_from_now_on_is_new(self):
        roll = rolls.new(self.scans, "R", ["a", "b"])
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"rolls": {"into": roll}}))
        self.scan("p", dpi=300)
        rolls.join(self.scans, "p")  # a preview
        rolls.move(self.scans, ["c"], roll)  # an old one put into the roll by hand
        self.assertEqual((rolls.unseen(self.scans), (self.scans / rolls.UNSEEN).exists()), ([], False))
        rolls.join(self.scans, "d")
        rolls.join(self.scans, "e")
        self.assertEqual((rolls.unseen(self.scans), self.has()), (["d", "e"], {"R": "abcde"}))

    def test_looking_takes_the_word_away_for_good_and_changes_no_scan_and_no_roll(self):
        roll = rolls.new(self.scans, "R", ["a", "b"])
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"rolls": {"into": roll}}))
        rolls.join(self.scans, "c")
        rolls.join(self.scans, "d")
        before = self.files()
        for name in ("a", "gone", None, ["c"], "../x"):  # not new: nothing is written
            rolls.looked(self.scans, name)
        self.assertEqual(self.files(), before)
        rolls.looked(self.scans, "c")
        after = self.files()
        self.assertEqual({k for k in after if after[k] != before.get(k)}, {rolls.UNSEEN})  # so an archive that waits stays right
        self.assertEqual(rolls.unseen(self.scans), ["d"])  # from the file: the same after a start of the program
        shutil.rmtree(self.scans / "d")
        rolls.join(self.scans, "e")
        self.assertEqual(rolls.unseen(self.scans), ["e"])  # a scan that is gone does not stay in it

    def test_with_the_disk_away_nothing_is_written(self):
        rolls.join(self.scans, "a")
        self.assertFalse(scanner.away(self.scans))
        aside = self.scans.with_name("aside")
        self.scans.rename(aside)
        with self.assertRaises(No) as e:
            rolls.looked(self.scans, "a")
        self.assertEqual((e.exception.status, rolls.unseen(self.scans)), (503, []))
        with mock.patch("sys.stderr"):
            rolls._made(self.scans, "b")
        self.assertFalse(self.scans.exists())
        aside.rename(self.scans)
        self.assertEqual(rolls.unseen(self.scans), ["a"])

    def test_a_file_that_cannot_be_read_now_is_not_written_over(self):
        rolls.join(self.scans, "a")
        before = self.files()
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("held")), mock.patch("sys.stderr"):
            with self.assertRaises(OSError):
                rolls.looked(self.scans, "a")
            rolls._made(self.scans, "b")
        self.assertEqual(self.files(), before)


class Asked(windows.Roll):
    def test_the_page_is_told_and_tells(self):
        new = lambda: [s["id"] for s in self.ask("GET", f"/api/frames?strips={A},{B},{C}")[1]["strips"] if s.get("new")]  # noqa: E731
        self.assertEqual(new(), [])
        rolls._made(self.scans, B)
        rolls._made(self.scans, C)
        before = {n: self.files(n) for n in (A, B, C)}
        self.assertEqual(new(), [B, C])
        for _ in range(2):  # two windows
            self.assertEqual(self.ask("POST", f"/api/rolls/looked?scan={B}", {"strip": B})[0], 200)
        self.assertEqual(new(), [C])
        self.assertEqual({n: self.files(n) for n in (A, B, C)}, before)


EDIT = windows.ROW + """
const heard = [], posts = [], sent = [];
let refuse = false;
globalThis.BroadcastChannel = class { constructor() { heard.push(this); } postMessage(m) { sent.push(m); } };
const plain = globalThis.fetch, fresh = new Set(JSON.parse(process.argv[3])), all = document.querySelectorAll;
globalThis.fetch = async (u, o) => {
  if (o?.method === "POST") { posts.push(JSON.parse(o.body).strip); if (!refuse) fresh.delete(posts.at(-1)); return { ok: !refuse }; }
  const r = await plain(u), doc = await r.json();
  return { ok: true, json: async () => ({ strips: doc.strips.map((s) => ({ ...s, new: fresh.has(s.id) })) }) };
};
document.querySelectorAll = (q) => (q === ".strip-edge" ? strip.kids.filter((k) => k.className === q.slice(1)) : all(q));
const words = () => laid().filter((k) => k.className === "strip-edge").map((k) => k.textContent + (k.querySelector("b")?.textContent || "")).join(",");
const show = (s) => { optiscanStrip.id = s; cards(s); dispatchEvent(new Event("optiscan:frame")); };
"""


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class InEdit(unittest.TestCase):
    def run_page(self, does, new=("b", "c")):
        with tempfile.TemporaryDirectory() as t:
            js = Path(t) / "page.mjs"
            js.write_text(EDIT + f"""app.className = "tab-edit"; cards("a");
                const {{ setRow }} = await import({json.dumps((STATIC / 'manystrips.js').as_uri())}); const said = [];
                setRow(["a", "b", "c"], "R"); await optiscanMany.ready;\n{does}\nconsole.log(JSON.stringify(said));""", encoding="utf-8")
            r = subprocess.run(["node", str(js), json.dumps({"a": [1, 2], "b": [1], "c": [1]}), json.dumps(list(new))], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_it_goes_when_a_frame_is_shown_and_stays_away(self):
        said = self.run_page("""said.push(words()); show("b"); said.push(words()); show("a"); await wait(); dispatchEvent(new Event("optiscan:opened")); await wait();
            said.push(words(), posts, sent, [...fresh]);""")
        self.assertEqual(said, ["1,2 new,3 new", "1,2,3 new", "1,2,3 new", ["b", "a"], ["b", "a"], ["c"]])

    def test_the_scan_that_comes_by_itself_in_scan_is_not_looked_at(self):
        said = self.run_page("""for (const c of ["tab-scan", "tab-export", "tab-rolls"]) { app.className = c; show("b"); } show("a"); said.push(posts, words());
            app.className = "tab-rolls rolls-frame"; show("b"); said.push(posts, words());""")
        self.assertEqual(said, [["b"], "1,2 new,3 new", ["b"], "1,2,3 new"])  # `posts` is one list, read at the end

    def test_another_window_and_a_program_that_does_not_take_it(self):
        said = self.run_page("""heard[0].onmessage({ data: "c" }); said.push(words()); refuse = true; show("b"); await wait(); said.push(words(), [...fresh], sent.length);
            refuse = false; dispatchEvent(new Event("optiscan:frame")); await wait(); said.push([...fresh], posts);""")
        self.assertEqual(said, ["1,2 new,3", "1,2,3", ["b", "c"], 0, ["c"], ["b", "b"]])

    def test_old_strips_and_a_strip_alone_have_no_word(self):
        self.assertEqual(self.run_page('said.push(words()); setRow(["a"]); await optiscanMany.ready; said.push(words());', new=()), ["1,2,3", ""])


DUST = """
class El { constructor(tag = "div") { Object.assign(this, { tag, children: [], dataset: {}, style: {}, className: "", textContent: "", hidden: false, title: "" }); }
  set innerHTML(h) { this.children = []; let at = this; for (const [, end, tag] of h.matchAll(/<(\\/?)(\\w+)[^>]*>/g)) if (end) at = at.parentNode; else { const e = new El(tag); at.append(e); at = e; } }
  get firstChild() { return this.children[0]; }
  append(...k) { for (const x of k) { x.parentNode = this; this.children.push(x); } } after(x) { x.parentNode = this.parentNode; }
  remove() { this.parentNode.children = this.parentNode.children.filter((x) => x !== this); }
  querySelector(q) { return this.children.find((k) => k.tag === q) || null; } addEventListener() {} get classList() { return { toggle() {} }; } }
const byId = new Map(), el = (id) => { if (!byId.has(id)) { const e = new El(); e.parentNode = new El(); byId.set(id, e); } return byId.get(id); };
const { strips, own } = JSON.parse(process.argv[2]), ids = Object.keys(strips), h2 = new El();
const edges = ids.map((s, i) => { const e = new El(); e.className = "strip-edge"; e.dataset.strip = s; e.textContent = `Strip ${i + 1}`; return e; });
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.document = { getElementById: el, createElement: (t) => new El(t), body: new El(), querySelector: () => h2, querySelectorAll: (q) => (q === ".strip-edge" ? edges : []) };
globalThis.optiscanStrip = { id: own, url: (u, s) => `${u}?${s}` };
globalThis.optiscanMany = { active: true, name: "R", ready: Promise.resolve(), strips: () => ids, list: { length: 9, strips: ids.map((id) => ({ id, missing: strips[id] === "missing" })), of: () => 1, text: String } };
globalThis.optiscanDust = { info: () => strips[own], running: () => false, working: () => false, told() {}, say() {} };
globalThis.setTimeout = () => 0;  // a strip that is not open yet is asked for again: not here
globalThis.fetch = async (u) => ({ ok: typeof strips[u.split("?")[1]] === "object" || u.endsWith("/work"), json: async () => strips[u.split("?")[1]] || { running: false, strips: [], done: [] } });
"""


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class InDust(unittest.TestCase):
    """rollwork.js in node: the words of the strips and the number on the button."""

    def words(self, then="", **strips):
        with tempfile.TemporaryDirectory() as t:
            js = Path(t) / "page.mjs"
            js.write_text(DUST + f"""await import({json.dumps((STATIC / 'rollwork.js').as_uri())}); await optiscanRollWork.signs(); {then}
                console.log(JSON.stringify([el("repair-all").textContent, ...edges.map((e) => e.querySelector("b")?.textContent.replace(" \\u00b7 ", "") ?? "")]));""", encoding="utf-8")
            r = subprocess.run(["node", str(js), json.dumps({"strips": strips, "own": next(iter(strips))})], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    @staticmethod
    def strip(left=(), states=("current", None), read=(True, True)):
        return {"to_repair": list(left), "states": dict(enumerate(states, 1)), "infrared_read": dict(enumerate(read, 1))}

    def test_the_numbers_are_those_of_the_button(self):
        self.assertEqual(self.words(a=self.strip([1, 2]), b=self.strip(), c=self.strip([1])), ["Repair 3 frames", "2 to repair", "\u2713", "1 to repair"])

    def test_no_tick_where_nobody_has_looked_for_dust(self):
        unread = self.strip(read=(True, False))  # not in the number of the button: its marks are of another cut
        none = self.strip(states=(None, None), read=(None, None))  # without an infrared picture
        clean, by_hand = self.strip(states=(None, None)), self.strip(read=(None, None))
        self.assertEqual(self.words(a=unread, b=none, c=clean, d=by_hand), ["Nothing to repair", "", "", "\u2713", "\u2713"])

    def test_no_word_for_a_strip_that_is_not_known(self):
        self.assertEqual(self.words(a=self.strip([1]), b="closed", c="missing"), ["Repair frames", "1 to repair", "", ""])

    def test_it_goes_along_with_what_is_repaired_and_what_is_outdated(self):
        a = self.strip([1])
        self.assertEqual(self.words("strips.a.to_repair = []; optiscanRollWork.buttons();", a=a, b=self.strip())[1:], ["\u2713", "\u2713"])
        self.assertEqual(self.words("strips.b.to_repair = [1, 2]; await optiscanRollWork.signs();", a=a, b=self.strip()), ["Repair 3 frames", "1 to repair", "2 to repair"])


if __name__ == "__main__":
    unittest.main()
