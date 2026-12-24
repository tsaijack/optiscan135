"""Checking a repair on the Dust page (app/static/dust.html, rollwork.js): "Repaired", the whole repaired frame, frame after frame, and
the words of the two buttons that work on many frames. The scripts run in node with a page of dummies. Local addition (Film-scanner,
2026-12-24), not upstream."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"

DUMMIES = r"""
const store_ = {}, drawn_ = [];
globalThis.onkeydown = globalThis.onkeyup = globalThis.onresize = null;
const node = (kids = 0) => { const on = new Set(), e = { style: {}, dataset: {}, className: '', textContent: '', title: '', hidden: false, disabled: false, value: 0, children: [], attrs: {}, on,
  classList: { toggle(n, v) { v ? on.add(n) : on.delete(n); }, add: n => on.add(n), remove: n => on.delete(n), contains: n => on.has(n) }, blur() {}, after() {}, append() {}, addEventListener() {}, setPointerCapture() {},
  getAttribute: k => e.attrs[k], appendChild(k) { e.children.push(k); }, querySelector: q => ({ i: e.children[2], b: e.children[3] })[q], querySelectorAll: () => [],
  getBoundingClientRect: () => ({ width: 800, height: 600, left: 0, top: 0 }), getContext: () => pen,
  get firstChild() { return e.children[0]; }, get lastChild() { return e.children[e.children.length - 1]; } };
  for (let i = 0; i < kids; i++) e.children.push(node()); Object.defineProperty(e, 'innerHTML', { set(v) { if (!v) e.children = []; }, get: () => '' }); return e; };
const pen = new Proxy({}, { get: (_, k) => (k === 'drawImage' ? img => drawn_.push(img.src) : k === 'stroke' ? p => { if (p) drawn_.push('outline'); } : () => {}), set: () => true });
const ids = {}, by = id => (ids[id] ||= Object.assign(node(id === 'roll-work' ? 3 : 0), { parentNode: node() }));
const picks = { '[data-mode]': ['whole', 'mark', 'check', 'repaired'].map(m => Object.assign(node(), { dataset: { mode: m } })), '[data-kind]': [], '[data-ir]': [] };
globalThis.document = { getElementById: by, createElement: () => node(5), querySelectorAll: q => picks[q] || [], activeElement: null, body: node() };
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

    def test_nothing_repaired_nothing_shown(self):
        got = self.run_page("press_('w'); told_.push(mode, note);", "location.hash = '#frame=2';\n")
        self.assertEqual(got, ["whole", "Nothing is repaired in this frame yet: press Repair."])

    def words(self, roll: str) -> list:
        text = (STATIC / "rollwork.js").read_text(encoding="utf-8")
        return self.node(DUMMIES + "document.createElement = () => { const b = node(3); b.children.forEach(k => k.children.push(node())); return b; };\n"
                         + f"by('cards').children = [1, 2, 3, 4]; {roll}\n" + text + "\nawait rest_(); optiscanRollWork.buttons(); for (const k of ['repair-all', 'ir-read-all']) told_.push(by(k).textContent, by(k).title); console.log(JSON.stringify(told_)); process.exit(0);")

    def test_the_buttons_have_the_same_words_with_a_strip_and_with_a_roll(self):
        strip = self.words("")
        roll = self.words("window.optiscanMany = { active: true, name: 'Summer', strips: () => ['A', 'B'], list: { length: 9, of: () => 0, text: n => n }, ready: Promise.resolve() };")
        self.assertEqual((strip[0], strip[2]), ("Repair all (4)", "Read all frames (4)"))
        self.assertEqual((roll[0], roll[2]), ("Repair all (9)", "Read all frames (9)"))
        self.assertIn("every frame of this strip, 4 frames, one after the other", strip[1])
        for hint in (roll[1], roll[3]):
            self.assertIn('every frame of the roll "Summer", 9 frames on 2 strips', hint)
        self.assertNotIn("the roll", strip[1] + strip[3])


if __name__ == "__main__":
    unittest.main()
