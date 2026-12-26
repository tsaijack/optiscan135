"""Checking a repair on the Dust page (app/static/dust.html, rollwork.js): "Repaired", the whole repaired frame, frame after frame, and
the words of the two buttons that work on many frames. The scripts run in node with a page of dummies. Local addition (Film-scanner,
2026-12-24), not upstream."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tests"))
import dust  # noqa: E402
import test_dustexport as bed  # noqa: E402

STATIC = ROOT / "app" / "static"

DUMMIES = r"""
const store_ = {}, drawn_ = [];
globalThis.onkeydown = globalThis.onkeyup = globalThis.onresize = null;
const node = (kids = 0) => { const on = new Set(), e = { style: {}, dataset: {}, className: '', textContent: '', title: '', hidden: false, disabled: false, value: 0, children: [], attrs: {}, on,
  classList: { toggle(n, v) { v ? on.add(n) : on.delete(n); }, add: n => on.add(n), remove: n => on.delete(n), contains: n => on.has(n) }, blur() {}, after() {}, append() {}, addEventListener() {}, setPointerCapture() {}, closest: () => e,
  getAttribute: k => e.attrs[k], appendChild(k) { e.children.push(k); }, querySelector: q => ({ i: e.children[2], b: e.children[3] })[q], querySelectorAll: () => [],
  getBoundingClientRect: () => ({ width: 800, height: 600, left: 0, top: 0 }), getContext: () => pen,
  get firstChild() { return e.children[0]; }, get lastChild() { return e.children[e.children.length - 1]; } };
  for (let i = 0; i < kids; i++) e.children.push(node()); Object.defineProperty(e, 'innerHTML', { set(v) { if (!v) e.children = []; }, get: () => '' }); return e; };
const pen = new Proxy({}, { get: (_, k) => (k === 'drawImage' ? img => drawn_.push(img.src) : k === 'stroke' ? p => { if (p) drawn_.push('outline'); } : () => {}), set: () => true });
const ids = {}, by = id => (ids[id] ||= Object.assign(node(id === 'roll-work' ? 3 : 0), { parentNode: node() }));
const picks = { '[data-mode]': ['whole', 'mark', 'check', 'repaired'].map(m => Object.assign(node(), { dataset: { mode: m } })), '[data-kind]': [], '[data-ir]': [] };
globalThis.document = { getElementById: by, createElement: () => node(5), querySelector: () => node(), querySelectorAll: q => picks[q] || [], activeElement: null, body: node() };
globalThis.window = globalThis;
globalThis.sessionStorage = { getItem: k => store_[k] ?? null, setItem: (k, v) => { store_[k] = String(v); }, removeItem: k => { delete store_[k]; } };
globalThis.location = { hash: '#frame=1' };
globalThis.addEventListener = () => {};
globalThis.devicePixelRatio = 1;
globalThis.requestAnimationFrame = f => setTimeout(f, 0);
globalThis.Path2D = class { moveTo() {} lineTo() {} closePath() {} };
globalThis.Image = class { constructor() { this.width = this.naturalWidth = 3000; this.height = this.naturalHeight = 2000; } async decode() { if (/\/frame\/\d+\.jpg/.test(this.src)) await new Promise(f => setTimeout(f, slow_)); } };
globalThis.optiscanStrip = { id: 'A', url: u => u };
let slow_ = 0;
const mark_ = { kind: 'dust', r: 5, points: [[100, 100]] }, done_ = [1, 3], calls_ = [];
globalThis.fetch = async u => { calls_.push(u); const n = +(/marks\/(\d+)/.exec(u) || [])[1];
  const say = u.endsWith('info') ? { name: 'A', frames: 4, labels: [1, 2, 3, 4], marked: {}, checked: {}, repaired: done_, states: {}, infrared_read: {}, sizes: { 1: [3000, 2000], 2: [3000, 2000], 3: [3000, 2000], 4: [3000, 2000] }, keys: { 1: 'k', 2: 'k', 3: 'k', 4: 'k' }, infrared: false }
    : n ? { marks: [mark_], checked: [], review: [], repaired: done_.includes(n) ? { frame: 'k', marks: 1, pixels: 9 } : null } : u.includes('outline') ? { lines: [[1, 1, 5, 5]] } : { running: false, strips: [], done: [] };
  return { ok: true, json: async () => say }; };
const rest_ = (ms = 30) => new Promise(f => setTimeout(f, ms));
const press_ = (key, code = '') => onkeydown({ key, code, preventDefault() {} }), letgo_ = (key, code = '') => onkeyup({ key, code });
const told_ = [], seen_ = () => { const shown = drawn_.filter(d => !d.startsWith('outline')).pop() || ''; return /repaired\//.test(shown) ? 'repaired' : /\/dust\/frame\//.test(shown) ? 'developed' : 'quick'; };
const redraw_ = () => { drawn_.length = 0; draw(); return [seen_(), drawn_.includes('outline')]; };
"""


@unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
class Repaired(unittest.TestCase):
    def run_page(self, does: str, before: str = "") -> list:
        page = re.search(r'<script type="module">(.*?)</script>', (STATIC / "dust.html").read_text(encoding="utf-8"), re.S).group(1).replace("import './icons.js';", "")
        return self.node(DUMMIES + before + page + "\nawait rest_(60);\n" + does + "\nconsole.log(JSON.stringify(told_)); process.exit(0);")

    def node(self, text: str) -> list:
        with tempfile.TemporaryDirectory() as t:
            js = Path(t) / "page.mjs"
            js.write_text(text, encoding="utf-8")
            shutil.copy(STATIC / "mould.js", t)  # what the page takes in
            r = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_whole_repaired_frame_the_marks_on_or_off_and_the_frame_before_while_held(self):
        got = self.run_page("""told_.push(redraw_()); press_('w'); await rest_(); told_.push(redraw_());
          press_('\\\\', 'Backslash'); told_.push([...redraw_(), $('badge').textContent]); letgo_('\\\\', 'Backslash'); told_.push(redraw_());
          press_('o'); told_.push(redraw_()); press_('o'); told_.push(redraw_()); press_('Escape'); told_.push(redraw_());""")
        self.assertEqual(got, [["developed", False], ["repaired", True], ["developed", True, "Frame 1 · BEFORE the repair"], ["repaired", True], ["repaired", False], ["repaired", True], ["developed", False]])

    def test_the_place_looked_at_stays_between_the_frame_and_its_repair_and_the_mouse_moves_it(self):
        got = self.run_page("""zoomAt(200, 150, 2); await rest_(); const at = () => [zoom, ox, oy].map(Math.round); const was = at(); press_('w'); told_.push(was.join() == at().join());
          c.onpointerdown({ button: 0, pointerId: 1, clientX: 10, clientY: 10 }); c.onpointermove({ clientX: 40, clientY: 30 }); c.onpointerup(); told_.push([at()[1] - was[1], at()[2] - was[2], marks.length]);
          const there = at().join(); press_('d'); told_.push([mode, there == at().join()]);
          c.onpointerdown({ button: 0, pointerId: 1, clientX: 10, clientY: 10 }); c.onpointerup(); told_.push(marks.length); press_('w'); press_('0'); told_.push(zoom < 1);""")
        self.assertEqual(got, [True, [30, 20, 1], ["whole", True], 2, True])

    def test_the_arrow_keys_go_through_the_frames_also_over_one_that_is_not_repaired(self):
        got = self.run_page("""press_('w'); for (let i = 0; i < 4; i++) { press_('ArrowRight'); await rest_(600); told_.push([frame, mode, ...redraw_(), $('badge').textContent]); } told_.push(note); press_('ArrowLeft'); await rest_(60); told_.push([frame, mode, $('piece').textContent]);""")
        self.assertEqual([g[:3] for g in got[:4]], [[2, "repaired", "developed"], [3, "repaired", "repaired"], [4, "repaired", "developed"], [4, "repaired", "developed"]])
        self.assertIn("not repaired yet", got[0][4])
        self.assertIn("AFTER the repair", got[1][4])
        self.assertEqual(got[4:], ["That was the last frame.", [3, "repaired", "3 of 4"]])

    def test_past_the_last_frame_the_next_strip_of_the_roll_comes_and_is_shown_in_the_same_view(self):
        roll = "window.optiscanMany = { active: true, list: { length: 9 }, row: n => n, missed: () => false, beyond: n => { told_.push(['beyond', n]); return true; } };\n"
        got = self.run_page("press_('w'); press_('ArrowLeft'); told_.push(store_['optiscan-dust-look'], $('piece').textContent);", roll)
        self.assertEqual(got, [["beyond", 0], "step", "1 of 9"])
        for kept, at, want in (("step", 2, "repaired"), ("on", 2, "whole"), ("on", 3, "repaired")):  # a click on a frame that is not repaired shows it to be marked
            got = self.run_page("told_.push(frame, mode, store_['optiscan-dust-look'] || '');", f"store_['optiscan-dust-look'] = '{kept}'; location.hash = '#frame={at}';\n")
            self.assertEqual(got, [at, want, "on" if want == "repaired" else ""])

    def test_the_repaired_frame_does_not_wait_for_the_one_before_it(self):
        got = self.run_page("told_.push(!!picture, redraw_()[0]); await rest_(1100); told_.push(!!picture, redraw_()[0]);", "slow_ = 400; store_['optiscan-dust-look'] = 'on';\n")
        self.assertEqual(got, [False, "repaired", True, "repaired"])

    def test_a_repaired_frame_still_on_its_way_is_not_called_unrepaired(self):
        got = self.run_page("told_.push($('badge').textContent); press_('w'); told_.push(mode, note); await rest_(400); told_.push($('badge').textContent, redraw_()[0]);",
                            "Image.prototype.decode = async function () { if (/repaired/.test(this.src)) await new Promise(f => setTimeout(f, 300)); }; store_['optiscan-dust-look'] = 'on';\n")
        self.assertEqual(got, ["Frame 1 · opening the repaired frame…", "repaired", "", "Frame 1 · AFTER the repair", "repaired"])

    def test_a_frame_that_is_only_passed_is_not_developed(self):
        """What is before the repair is asked for once the frame is looked at, or at once when it is held; not for a frame gone past."""
        asked = "const asked_ = () => Object.keys(tried_).sort(); told_.push(asked_());"
        got = self.run_page(asked + "for (const n of [2, 3]) { press_('ArrowRight'); await rest_(80); } told_.push(asked_()); await rest_(700); told_.push(asked_(), frame, !!picture);",
                            "const tried_ = {}; Image.prototype.decode = async function () { const n = /dust\\/frame\\/(\\d)/.exec(this.src); if (n) tried_[n[1]] = 1; }; store_['optiscan-dust-look'] = 'on';\n")
        self.assertEqual(got, [[], [], ["3"], 3, True])
        got = self.run_page("press_('\\\\', 'Backslash'); await rest_(100); told_.push(!!picture, redraw_()[0]);", "store_['optiscan-dust-look'] = 'on';\n")
        self.assertEqual(got, [True, "developed"])

    def test_a_repaired_picture_that_is_gone_is_not_waited_for(self):
        got = self.run_page("await rest_(700); told_.push($('badge').textContent, !!picture);",
                            "Image.prototype.decode = async function () { if (/repaired/.test(this.src)) throw new Error('404'); }; store_['optiscan-dust-look'] = 'on';\n")
        self.assertEqual(got, ["Frame 1 · not repaired yet", True])

    def test_marks_rubbed_out_after_a_repair_and_the_frame_repaired_again(self):
        """Erase from the repaired frame goes to the marks at the same place; then "Repair this frame" is the next step."""
        rub = "press_('e'); told_.push(mode); c.onpointerdown({ button: 0, pointerId: 1, clientX: (100 * zoom + ox), clientY: (100 * zoom + oy) }); c.onpointerup(); await rest_(60);"
        kept = ("by('bar').children = by('ir-bar').children = [node()]; const two_ = [{ kind: 'dust', r: 5, points: [[100, 100]] }, { kind: 'dust', r: 5, points: [[2000, 1500]] }]; let sent_ = null, state_ = 'current'; const old_ = fetch;\n"
                "globalThis.fetch = async (u, o) => { if (o?.method === 'PUT') { sent_ = JSON.parse(o.body).marks; state_ = sent_.length ? 'changed' : null; return { ok: true, json: async () => ({}) }; }\n"
                "  if (o?.method === 'POST') { calls_.push('POST ' + u); return { ok: true, json: async () => ({ started: 1 }) }; }\n"
                "  const r = await old_(u), d = await r.json(); return { ok: true, json: async () => (u.includes('marks/1') ? { ...d, marks: MARKS, repaired: { frame: 'k', marks: MARKS.length, pixels: 9 } } : u.endsWith('info') ? { ...d, states: { 1: state_ } } : d) }; };\n")
        got = self.run_page("press_('w'); told_.push($('repair').on.has('primary'));" + rub
                            + "told_.push(marks.length, sent_.length, $('repair').on.has('primary'), $('repair').disabled, $('repair-note').textContent); await repair(false); told_.push(calls_.filter(u => u.startsWith('POST')).length);", kept.replace("MARKS", "two_"))
        self.assertEqual(got, [False, "whole", 1, 1, True, False, "Repaired with 2 marks; since then 1 rubbed out: press Repair again.", 1])
        got = self.run_page("press_('w');" + rub + "press_('w'); told_.push(marks.length, ...redraw_(), $('badge').textContent);", kept.replace("MARKS", "two_.slice(0, 1)"))
        self.assertEqual(got, ["whole", 0, "developed", False, "Frame 1 · nothing is marked any more: not repaired"])

    def test_nothing_repaired_nothing_shown(self):
        got = self.run_page("press_('w'); told_.push(mode, note);", "location.hash = '#frame=2';\n")
        self.assertEqual(got, ["whole", "Nothing is repaired in this frame yet: press Repair."])

    def words(self, own, others=None, then="") -> dict:
        """What the two buttons say, and the small ones under them, on the page of strip A. `own`, `others` {strip}: (frames to repair,
        frames not read, frames repaired) of six each; None: the program does not say yet. `others` None: a strip alone."""
        def told(s):
            return None if s is None else {"frames": 6, "to_repair": s[0], "infrared_read": {n: n not in s[1] for n in range(1, 7)}, "states": {n: "current" if n in s[2] else None for n in range(1, 7)}}
        strips = ["A", *(others or {})]
        roll = "" if others is None else (f"window.optiscanMany = {{ active: true, name: 'Summer', strips: () => {json.dumps(strips)}, ready: Promise.resolve(),"
                                          f" list: {{ length: {6 * len(strips)}, strips: {json.dumps([{'id': s, 'missing': False} for s in strips])}, of: () => 0, text: n => n }} }};")
        text = (STATIC / "rollwork.js").read_text(encoding="utf-8")
        return self.node(DUMMIES + "document.createElement = () => { const b = node(3); b.children.forEach(k => k.children.push(node())); made_.push(b); return b; }; const made_ = [], begun_ = [];\n"
                         + f"const info_ = {json.dumps({s: told(v) for s, v in {'A': own, **(others or {})}.items()})};\n"
                         + "optiscanStrip.url = (u, s) => `${u}?scan=${s}`; globalThis.fetch = async (u, o) => { const s = /states.scan=(.*)/.exec(u); if (o?.method === 'POST') begun_.push(JSON.parse(o.body));\n"
                         + "  return { ok: s ? !!info_[s[1]] : true, json: async () => (s ? info_[s[1]] : { running: false, strips: [], done: [] }) }; };\n"
                         + f"window.optiscanDust = {{ info: () => info_.A, running: () => false, told() {{}}, say() {{}} }}; by('cards').children = [1, 2, 3, 4, 5, 6]; {roll}\n" + text
                         + "\nawait rest_(); const all_ = () => Object.fromEntries(Object.entries(own).map(([k, b]) => [k, { text: b.textContent, title: b.title, off: b.disabled, only: only[k].hidden ? '' : only[k].firstChild.textContent }]));\n"
                         + (then or "told_.push(all_());") + "\nconsole.log(JSON.stringify(told_)); process.exit(0);")

    def test_the_buttons_say_what_is_left_of_a_strip(self):
        got, = self.words([[2, 5], [6], [1]])
        self.assertEqual([(got[k]["text"], got[k]["off"], got[k]["only"]) for k in ("repair", "read")], [("Repair 2 frames", False, ""), ("Read 1 new frame", False, "")])
        self.assertIn("2 of the 6 frames of this strip are not read yet, marked and not repaired yet, or changed since the repair. The infrared is read first where nobody has", got["repair"]["title"])
        self.assertNotIn("roll", got["repair"]["title"] + got["read"]["title"])
        got, = self.words([[], [], [1, 2, 3]])
        self.assertEqual([(got[k]["text"], got[k]["off"]) for k in ("repair", "read")], [("All frames repaired", True), ("All frames read", True)])
        got, = self.words([[], [4, 5], [1, 2, 3]])  # two whose marks are of another cut: Repair leaves them
        self.assertEqual((got["repair"]["text"], got["repair"]["off"]), ("Nothing to repair", True))
        self.assertIn("The infrared of 2 frames has not been read: the marks there are of another cut", got["repair"]["title"])
        got, = self.words(None)
        self.assertEqual([(got[k]["text"], got[k]["off"]) for k in ("repair", "read")], [("Repair frames", False), ("Read new frames", False)])

    def test_the_buttons_say_what_is_left_of_a_roll_and_where(self):
        every, none = list(range(1, 7)), []
        got, = self.words([none, none, every], {"B": [none, none, every], "C": [[3], every, none]})  # a new strip beside two that are done
        self.assertEqual([(got[k]["text"], got[k]["only"]) for k in ("repair", "read")], [("Repair 1 frame", ""), ("Read 6 new frames", "")])
        self.assertIn('The infrared of 6 of the 18 frames of the roll "Summer" has not been read yet, on strip 3.', got["read"]["title"])
        got, = self.words([[1, 2], none, every], {"B": [none, none, every], "C": [every, every, none]})
        self.assertEqual([(got[k]["text"], got[k]["only"]) for k in ("repair", "read")], [("Repair 8 frames", "This strip only (2)"), ("Read 6 new frames", "")])  # to read: on one strip alone
        self.assertIn("on strips 1 and 3.", got["repair"]["title"])
        got, = self.words([none, none, every], {"B": [every, none, none], "C": [every, none, none]})
        self.assertEqual((got["repair"]["text"], got["repair"]["only"]), ("Repair 12 frames", ""))  # none of the strip shown

    def test_no_number_while_a_strip_is_not_known(self):
        got, = self.words([[1], [2], []], {"B": None})
        self.assertEqual([(got[k]["text"], got[k]["off"], got[k]["only"]) for k in ("repair", "read")], [("Repair frames", False, ""), ("Read new frames", False, "")])

    def test_after_a_read_the_number_to_repair_follows_and_this_strip_only_is_this_strip_only(self):
        got = self.words([[], [1, 2, 3], []], {"B": [[1], [], []]}, "told_.push(all_().repair.text); info_.A.to_repair = [1, 2]; info_.A.infrared_read = {}; optiscanRollWork.buttons(); told_.push(all_().repair.text, all_().repair.only);"
                         " only.repair.firstChild.onclick(); await rest_(); told_.push(begun_);")
        self.assertEqual(got, ["Repair 1 frame", "Repair 3 frames", "This strip only (2)", [{"what": "repair", "strips": ["A"]}]])


class Reason(unittest.TestCase):
    """Why a repair failed, as the page says it in its narrow panel."""

    def test_of_a_path_the_name_of_the_file_is_enough(self):
        for e, said in ((OSError(13, "Permission denied", r"C:\Users\some one\scans\20260101-101010\infrared.raw"), "Permission denied: infrared.raw"),
                        (FileNotFoundError(2, "No such file or directory", "/home/x/scans/a/pass.raw"), "No such file or directory: pass.raw"),
                        (ValueError(r"cannot read C:\scans\a b\pass.raw: too short"), "cannot read pass.raw: too short"),
                        (ValueError(r"\\server\share\scans\pass.raw is gone"), "pass.raw is gone"),
                        (dust.NotRepaired(r"no model at C:\Users\some one\scan (2)\local\lama.onnx (lama.onnx of huggingface.co/Carve/LaMa-ONNX)"), "no model at lama.onnx (lama.onnx of huggingface.co/Carve/LaMa-ONNX)"),
                        (dust.NotRepaired("no model at /home/x/local/lama.onnx (lama.onnx of huggingface.co/Carve/LaMa-ONNX)"), "no model at lama.onnx (lama.onnx of huggingface.co/Carve/LaMa-ONNX)"),
                        (ValueError("C:/Program Files (x86)/scan/a.raw, see https://example.org/a/b"), "a.raw, see https://example.org/a/b"),
                        (ValueError("dust and/or scratches at 1/2 of 3.5 px"), "dust and/or scratches at 1/2 of 3.5 px"),
                        (dust.NotRepaired("the frame was cut anew"), "the frame was cut anew"), (KeyError(), "KeyError")):
            self.assertEqual(dust.reason(e), said)


class ToRepair(bed.Bed):
    """The number on the button is of the frames "Repair all" then repairs."""

    def left(self) -> list:
        said = []
        for what in ("states", "info"):
            h = bed.Handler()
            dust.route(h, "GET", [what], self.scan)
            said.append(h.sent[1]["to_repair"])
        self.assertEqual(*said)
        return said[0]

    def test_marked_and_not_repaired_as_it_is_now(self):
        m = self.marks
        self.assertEqual(self.left(), [])  # nothing is marked
        for n in (1, 2, 3):
            m.put(n, {"marks": [bed.MARK]})
        self.assertEqual(self.left(), [1, 2, 3])
        m.repair(1)
        m.repair(2)
        self.assertEqual(self.left(), [3])
        self.scan.put_settings(2, {**self.scan.settings(2), "brightness": 7})  # "Repair again"
        self.assertEqual(self.left(), [2, 3])
        m.job.update({"running": True, "stopping": False, "batch": dict(dust.BATCH)})
        m._run("repair", 0)
        self.assertEqual((m.job["batch"]["repaired"], self.left()), ([2, 3], []))

    def test_a_mark_rubbed_out_is_gone_from_the_next_repair(self):
        m = self.marks
        m.put(1, {"marks": [bed.MARK, bed.FAR]})
        m.repair(1)
        both = len(m.patch(1, m.settings(1), lambda: m.words(1))["rows"])
        m.put(1, {"marks": [bed.MARK]})
        self.assertEqual(self.left(), [1])
        m.repair(1)
        self.assertEqual(self.left(), [])
        patch, (x, y) = m.patch(1, m.settings(1), lambda: m.words(1)), bed.FAR["points"][0]
        self.assertLess(len(patch["rows"]), both)
        self.assertFalse(((abs(patch["rows"] - y) < 5) & (abs(patch["cols"] - x) < 5)).any())  # the picture is as it was there

    def test_not_marks_of_another_cut(self):
        self.marks.put(1, {"marks": [bed.MARK]})
        self.assertEqual(self.left(), [1])
        record = self.marks.data["frames"]["1"]
        record["window"] = [record["window"][0] + 20, *record["window"][1:]]
        self.assertIn("cut anew", self.marks.kept(1)["misfit"])
        self.assertEqual(self.left(), [])  # the repair would only say that they do not fit


if __name__ == "__main__":
    unittest.main()
