"""A roll chosen on the Rolls page is worked on whole: its frames in one row in the windows, "Repair all" and "Read all frames" over
all its strips (app/rollwork.py), Export with Stop, and the corrections of a frame for the whole roll. Nothing of one strip lands in
another, and a strip that is only looked at stays as it is to the byte. The scanner is the simulated one."""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import test_several_strips as several  # it sets the path to app/
import desk
import dust
import rollwork
import server

STATIC, bed = several.STATIC, several.bed
A, B, C = "20261222-170000", "20261222-180000", "20261222-190000"


class Roll(several.Several):
    """Three strips open, of one roll."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(rollwork, "work", rollwork.Work())
        p.start()
        self.addCleanup(p.stop)
        for name in (B, C):
            self.make(name)
            self.ask("POST", "/api/open", {"name": name, "beside": True})
        for name in (B, C):
            self.until(lambda: self.ask("GET", f"/api/scan?scan={name}")[1], lambda s: s.get("ready"))
        self.fills = []

        def fill(tile, hidden):
            self.fills.append(1)
            return self.fill(tile, hidden)
        for name in (A, B, C):
            dust.marks_of(self.held(name)).fill = fill

    def held(self, name):
        return server.Handler.desk.of(self.scans.resolve() / name)

    def begin(self, what="repair", strips=(A, B, C)):
        return self.ask("POST", "/api/rolls/work", {"what": what, "strips": list(strips)})

    def work(self):
        return self.ask("GET", "/api/rolls/work")[1]

    def over(self):
        return self.until(self.work, lambda w: not w["running"])

    def slow(self, name):
        """The fill of this strip waits until `go` is set."""
        self.go, self.began = threading.Event(), threading.Event()
        self.addCleanup(self.go.set)

        def fill(tile, hidden):
            self.began.set()
            self.go.wait(60)
            return self.fill(tile, hidden)
        dust.marks_of(self.held(name)).fill = fill

    def files(self, name):
        """What must not change by looking: every file of the strip but what the program may make again."""
        folder = self.scans / name
        return {str(p.relative_to(folder)): hashlib.sha1(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*"))
                if p.is_file() and p.relative_to(folder).parts[0] != "app-cache"}

    def repaired(self, name):
        return sorted(p.name for p in (self.scans / name).glob("dust-marks/repaired-*.jpg"))


class RepairRoll(Roll):
    def test_every_strip_is_repaired_where_it_is_marked_and_nowhere_else(self):
        self.mark(A, 1); self.mark(C, 2)
        before = self.files(B)
        self.assertEqual(self.begin()[0], 200)
        w = self.over()
        self.assertEqual([(d["strip"], d["error"], d["batch"]["repaired"]) for d in w["done"]], [(A, None, [1]), (B, None, []), (C, None, [2])])
        self.assertEqual([self.repaired(n) for n in (A, B, C)], [["repaired-1.jpg"], [], ["repaired-2.jpg"]])
        self.assertEqual(self.files(B), before)
        self.begin()  # again: what is repaired as it is marked now is passed over
        self.assertEqual([d["batch"]["already"] for d in self.over()["done"]], [[1], [], [2]])

    def test_the_corrections_and_marks_of_another_strip_are_taken_meanwhile(self):
        self.mark(A, 1); self.mark(B, 1)
        self.slow(A)
        self.begin()
        self.assertTrue(self.began.wait(30))
        self.assertEqual((self.work()["at"], self.work()["job"]["frame"]), (1, 1))
        self.assertEqual(self.begin()[0], 409)  # one roll at a time
        self.assertEqual(self.ask("PUT", f"/api/frame/3/settings?scan={C}", several.SETTINGS)[0], 200)
        self.assertEqual(self.mark(C, 3)[0], 200)
        self.go.set()
        self.assertEqual([d["batch"]["repaired"] for d in self.over()["done"]], [[1], [1], [3]])  # as it is marked when its turn comes
        self.assertEqual((self.kept(C)["frames"]["3"]["brightness"], self.kept(A), self.kept(B)), (0.25, None, None))

    def test_stop_ends_the_strip_in_work_and_begins_no_other(self):
        self.mark(B, 1)
        for n, stop in enumerate(("/api/rolls/work/stop", f"/api/dust/stop?scan={A}"), 1):  # the bar of the roll, and that of the strip itself
            self.mark(A, n)  # another frame each time: a stop at the last piece of a frame comes when it is repaired (0.3.0)
            self.slow(A)
            self.begin()
            self.assertTrue(self.began.wait(30))
            self.assertEqual(self.ask("POST", stop, {})[1], {"stopping": True})
            self.go.set()
            w = self.over()
            self.assertEqual((w["stopped"], [d["strip"] for d in w["done"]], self.repaired(B)), (True, [A], []))
        self.assertEqual(self.ask("POST", "/api/rolls/work/stop", {})[1], {"stopping": False})

    def test_one_that_is_gone_or_closed_does_not_end_the_work(self):
        self.mark(A, 1); self.mark(C, 1)
        server.Handler.desk.forget(self.scans.resolve() / C)  # let go by the program: opened again for it
        with mock.patch.object(dust, "lama", lambda: self.fill), mock.patch.object(dust, "model_file", lambda: Path(__file__)):
            self.begin(strips=[A, "gone", C])
            w = self.over()
        self.assertEqual([(d["strip"], d["error"]) for d in w["done"]], [(A, None), ("gone", "it is not there"), (C, None)])
        self.assertEqual((self.repaired(C), server.Handler.scan.id), (["repaired-1.jpg"], A))  # and the strip opened last stays that

    def test_a_repair_of_one_frame_that_runs_ends_first(self):
        self.mark(B, 1); self.mark(B, 2)
        self.slow(B)
        self.ask("POST", f"/api/dust/repair/1?scan={B}")
        self.assertTrue(self.began.wait(30))
        self.begin(strips=[A, B])
        self.until(self.work, lambda w: w["at"] == 2)
        self.go.set()
        self.assertEqual([(d["batch"]["already"], d["batch"]["repaired"]) for d in self.over()["done"]], [([], []), ([1], [2])])

    def test_reading_is_of_strips_with_an_infrared_picture(self):
        self.begin("read")
        self.assertEqual({d["error"] for d in self.over()["done"]}, {"it has no infrared picture"})
        read = []
        with mock.patch.object(dust.Marks, "has_infrared", lambda m: m.dir.name != B), mock.patch.object(dust.Marks, "infrared_done", lambda m, n: n > 2), \
                mock.patch.object(dust.Marks, "infrared_once", lambda m, n, asked=False: read.append((m.dir.name, n))):
            self.begin("read")
            w = self.over()
        self.assertEqual(read, [(A, 1), (A, 2), (C, 1), (C, 2)])
        self.assertEqual([d["error"] for d in w["done"]], [None, "it has no infrared picture", None])

    def test_what_is_asked_wrongly_is_refused(self):
        for body in ({"what": "erase", "strips": [A]}, {"what": "repair"}, {"what": "repair", "strips": []}, {"what": "repair", "strips": [1]}):
            self.assertEqual(self.ask("POST", "/api/rolls/work", body)[0], 400)
        self.assertEqual(self.ask("GET", "/api/rolls/work/x")[0], 404)


class LookedAt(Roll):
    def test_a_strip_that_is_only_looked_at_stays_the_same_to_the_byte(self):
        self.ask("PUT", f"/api/frame/1/settings?scan={B}", several.SETTINGS)
        self.mark(B, 2)
        before = {n: self.files(n) for n in (A, B, C)}
        self.assertIn("pass.raw", before[B])
        for name in (A, B, C, A):  # as the page does for a row, and for every strip that comes into it
            self.open_strip(name)
            self.ask("GET", f"/api/frames?strips={A},{B},{C}")
            for u in ("frame/1/settings", "frame/1/density?level=2", "frame/2/thumb.jpg?size=960", "cut", "strip.jpg?size=table", "dust/info", "dust/marks/2", "dust/states", "export", "export/preview?frame=1&format=jpeg&size=300"):
                self.assertEqual(self.ask("GET", f"/api/{u}{'&' if '?' in u else '?'}scan={name}")[0], 200, u)
        self.assertEqual({n: self.files(n) for n in (A, B, C)}, before)


class LongRoll(Roll):
    def test_no_strip_of_the_row_has_to_go_for_another(self):
        with mock.patch.object(desk, "KEEP", 2):
            self.ask("GET", f"/api/frames?strips={A},{B},{C}")
            for name in (A, B, C, A):
                self.ask("POST", "/api/open", {"name": name, "beside": True})
            self.assertEqual({s.id for s in server.Handler.desk.scans.values()}, {A, B, C})
            self.ask("GET", f"/api/frames?strips={A}")  # a short one again
            self.make("20261222-200000")
            with mock.patch.object(desk, "MOST", 2):
                self.ask("GET", f"/api/frames?strips={A},{B},{C}")
                self.ask("POST", "/api/open", {"name": "20261222-200000", "beside": True})
            self.assertEqual(len(server.Handler.desk.scans), 2)
        self.until(lambda: self.held("20261222-200000").ready, bool)  # its files are closed before the folder goes


class ExportStop(Roll):
    def test_stop_ends_the_export_after_the_frame_in_work(self):
        self.mark(A, 1)
        self.slow(A)
        said = []
        t = threading.Thread(target=lambda: said.append(self.ask("POST", f"/api/export?scan={A}", {"frames": [1, 2, 3], "targets": [{"format": "jpeg"}]})))
        self.assertEqual(self.ask("POST", f"/api/export/stop?scan={A}", {})[1], {"stopping": False})
        t.start()
        self.assertTrue(self.began.wait(30))
        self.assertEqual(self.ask("POST", f"/api/export/stop?scan={B}", {})[1], {"stopping": False})  # of the strip named
        self.assertEqual(self.ask("POST", f"/api/export/stop?scan={A}", {})[1], {"stopping": True})
        self.go.set()
        t.join(60)
        self.assertEqual((said[0][0], len(said[0][1]["results"][0]["files"])), (200, 1))
        status, again = self.ask("POST", f"/api/export?scan={A}", {"frames": [2, 3], "targets": [{"format": "jpeg"}]})  # the next one is whole
        self.assertEqual((status, len(again["results"][0]["files"])), (200, 2))


ROW = """
const store = new Map(), listeners = {}, calls = [];
globalThis.sessionStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
class El { constructor(tag) { Object.assign(this, { tag, kids: [], dataset: {}, style: {}, className: "", textContent: "" }); }
  set innerHTML(h) { this.kids = [new El("img"), new El("span")]; this.kids[1].textContent = />([^<]*)<\\/span>/.exec(h)?.[1] ?? ""; }
  get firstChild() { return this.kids[0]; }
  append(...k) { for (const x of k) { x.up = this; this.kids.push(x); } } remove() { if (this.up) this.up.kids = this.up.kids.filter((x) => x !== this); }
  querySelector(q) { return this.kids.find((k) => k.tag === q) || null; } addEventListener() {} get classList() { return { contains: (c) => this.className.split(" ").includes(c), toggle: (c, on) => { this.dataset[c] = on; } }; } }
const strip = new El("div"), app = new El("div"), img = new El("img");
const card = (n, label) => { const c = new El("div"); c.className = "card"; c.dataset.n = String(n); const s = new El("span"); s.textContent = String(label); c.append(s); return c; };
const every = () => strip.kids;
globalThis.document = { getElementById: (id) => ({ filmstrip: strip, app, "strip-img": img })[id] ?? null, createElement: (t) => new El(t),
  querySelectorAll: (q) => every().filter((e) => (q.includes(".mate") ? /^mate/.test(e.className) || (q.includes(".strip-edge") && e.className === "strip-edge") : e.className === "card")), querySelector: () => null };
globalThis.location = { pathname: "/", search: "" };
globalThis.window = globalThis;
globalThis.Event = class { constructor(t) { this.type = t; } };
globalThis.BroadcastChannel = class { postMessage() {} };  // the one of node keeps the program from ending
globalThis.addEventListener = (n, f) => (listeners[n] ||= []).push(f);
globalThis.dispatchEvent = (e) => { for (const f of listeners[e.type] || []) f(e); };
const watched = [];
globalThis.MutationObserver = class { constructor(f) { this.f = f; } observe(e, o) { if (o.childList) watched.push(this.f); } };
const frames = JSON.parse(process.argv[2]);
let slow = 0;
globalThis.fetch = async (u) => { calls.push(u); const names = decodeURIComponent(u.split("strips=")[1]).split(","); const said = names.map((id) => ({ id, label: id, frames: frames[id] ?? null, missing: id === "gone" })).map((s) => (s.missing ? { ...s, frames: [] } : s)); if (slow) await new Promise((r) => setTimeout(r, slow)); return { ok: true, json: async () => ({ strips: said }) }; };
let shows = "a"; const swaps = [];
globalThis.optiscanShows = () => shows;
globalThis.optiscanStrip = { id: "a", busy: false, settling: null, url: (u, s) => `${u}@${s}`, hold: async (s) => { if (s === "bad") return false; frames[s] ??= [1, 2, 3]; return true; }, swap: async (s, n) => { swaps.push([s, n]); return true; } };
const cards = (s) => { shows = s; strip.kids = strip.kids.filter((k) => k.className !== "card"); for (const [i, l] of (frames[s] || []).entries()) strip.append(card(i + 1, l)); watched[0]?.([{ addedNodes: strip.kids, removedNodes: [] }]); };
const laid = () => [...strip.kids].sort((x, y) => (x.style.order || 0) - (y.style.order || 0));
const row = () => laid().filter((k) => k.className !== "strip-edge").map((k) => (k.className === "mate-gone" ? k.textContent : `${k.dataset.strip || shows}${k.dataset.own || k.dataset.n}=${k.querySelector("span").textContent}`)).join(" ");
const wait = (ms = 5) => new Promise((r) => setTimeout(r, ms));
"""


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class RowOfFrames(unittest.TestCase):
    """manystrips.js in node: at every moment each picture of the row has the number of its own frame, or none."""

    def run_row(self, does, **frames):
        with tempfile.TemporaryDirectory() as t:
            js = Path(t) / "row.mjs"
            js.write_text(ROW + f"cards('a');\nconst {{ setRow }} = await import({json.dumps((STATIC / 'manystrips.js').as_uri())});\nconst said = [];\n{does}\nconsole.log(JSON.stringify(said));", encoding="utf-8")
            r = subprocess.run(["node", str(js), json.dumps(frames)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_row_comes_and_goes(self):
        said = self.run_row("""said.push(row(), typeof optiscanMany);
            setRow(["b", "a", "gone"], "R"); await optiscanMany.ready; said.push(row(), optiscanMany.name, optiscanMany.places().length);
            setRow([]); said.push(row(), typeof optiscanMany, store.size);""", a=[2, 3], b=[1])
        self.assertEqual(said, ["a1=2 a2=3", "undefined", "b1=1 a1=2 a2=3 Strip gone is missing", "R", 3, "a1=2 a2=3", "undefined", 0])

    def test_no_number_is_shown_that_is_not_sure(self):
        said = self.run_row("""setRow(["b", "new", "a"]); said.push(row()); await wait(0); await wait(0); said.push(row()); await optiscanMany.ready; said.push(row());
            setRow(["bad", "a"]); await optiscanMany.ready; said.push(row());""", a=[1, 2], b=[1])
        self.assertEqual((said[0], said[2]), ("a1=\u2026 a2=\u2026", "b1=1 new1=2 new2=3 new3=4 a1=5 a2=6"))
        self.assertIn(said[1], ("b1=1 a1=\u2026 a2=\u2026", said[2]))
        self.assertEqual(said[3], "Strip bad is missing a1=1 a2=2")  # one that cannot be opened leaves the others their numbers

    def test_every_strip_begins_with_its_number(self):
        look = 'said.push(laid().map((k) => (k.className === "strip-edge" ? `|${k.textContent}` : k.dataset.own || k.dataset.n || "gone")).join(" "), strip.dataset["of-roll"]);'
        said = self.run_row(f"""setRow(["b", "gone", "a", "c"], "R"); await optiscanMany.ready; {look} setRow(["a"], "R"); await optiscanMany.ready; {look}""", a=[1, 2], b=[1], c=[1])
        self.assertEqual(said, ["|1 1 |2 gone |3 1 2 |4 1", True, "1 2", False])

    def test_a_strip_that_leaves_is_gone_at_once_and_a_late_answer_does_not_bring_it_back(self):
        said = self.run_row("""setRow(["a", "b", "c"]); await optiscanMany.ready; slow = 30; dispatchEvent(new Event("optiscan:opened")); await wait(2);
            slow = 5; setRow(["a", "c"]); said.push(row()); await wait(60); said.push(row());
            setRow(["c", "a"]); said.push(row());""", a=[1, 2], b=[1], c=[1])
        self.assertEqual(said, ["a1=1 a2=2 c1=3", "a1=1 a2=2 c1=3", "c1=1 a1=2 a2=3"])

    def test_the_frames_keep_their_numbers_until_those_of_the_other_strip_are_there(self):
        said = self.run_row("""setRow(["a", "b"]); await optiscanMany.ready;
            optiscanStrip.id = "b"; dispatchEvent(new Event("optiscan:opened")); await wait(); said.push(row(), optiscanMany.row(1));
            cards("b"); said.push(row(), optiscanMany.row(1));""", a=[1, 2], b=[1, 2])
        self.assertEqual(said, ["a1=1 a2=2 b1=3 b2=4", "1", "a1=1 a2=2 b1=3 b2=4", "3"])

    def test_a_click_while_another_strip_comes_is_of_the_strip_whose_frame_it_was(self):
        said = self.run_row("""setRow(["a", "b"]); await optiscanMany.ready;
            said.push(optiscanMany.missed("a", 2)); optiscanStrip.busy = true; said.push(optiscanMany.missed("a", 2)); optiscanStrip.busy = false;
            optiscanStrip.id = "b"; said.push(optiscanMany.missed("a", 1), optiscanMany.missed("a", 9)); optiscanStrip.id = "a"; said.push(optiscanMany.beyond(3), optiscanMany.beyond(0), swaps);""", a=[1, 2], b=[1, 2])
        self.assertEqual(said, [False, True, True, False, True, False, [["a", 2], ["a", 1], ["b", 1]]])

    def test_a_strip_that_joins_leaves_the_frame_worked_on(self):
        said = self.run_row("""setRow(["a", "b"]); await optiscanMany.ready; setRow(["a", "b", "c"]); await optiscanMany.ready; said.push(row(), swaps, optiscanStrip.id);""", a=[1], b=[1], c=[1, 2])
        self.assertEqual(said, ["a1=1 b1=2 c1=3 c2=4", [], "a"])


class Files(unittest.TestCase):
    """What the page's files say; the handling was tried in a browser."""

    def text(self, name):
        return (STATIC / name).read_text(encoding="utf-8")

    def test_pictures_and_answers_are_asked_for_under_the_strip_they_are_shown_as(self):
        main = self.text("main.js")
        for name in ("main.js", "detail.js", "cutview.js"):
            for line in self.text(name).splitlines():
                if re.search(r"fetch\(`/api/frame/\$\{n\}/(density|detail)", line):
                    self.fail(f"{name}: {line.strip()[:100]}")
        self.assertIn("if (mine !== opening || !state.settings[n]) return;", main)  # a turn of the strip before is not taken for this one
        self.assertIn("if (kept == null || state.scan?.id !== open.id) return;", main)

    def test_no_boxes_of_the_strip_before_lie_over_the_pass_of_another(self):
        cut = self.text("cut.js")
        self.assertIn('else if (!$("app").classList.contains("switching")) start();', cut)
        self.assertIn("if (mine !== turn || (window.optiscanShows?.() ?? scan.id) !== scan.id) { setTimeout(watch, 100); return; }", cut)
        self.assertIn('window.addEventListener("optiscan:opening", () => { turn += 1; stop(); });', cut)

    def test_copy_to_all_frames_stays_of_one_strip_and_the_roll_is_asked_for(self):
        main, copy = self.text("main.js"), self.text("rollcopy.js")
        self.assertIn("for (let n = 1; n <= state.scan.frames.length; n++) {", main)
        self.assertNotIn("rollcopy", main)
        self.assertIn("optiscanStrip.url(`/api/frame/${p.number}/settings`, p.strip)", copy)
        self.assertEqual(copy.count("method: \"PUT\""), 1)
        self.assertIn("patch: before.patch, rotation: before.rotation", copy)

    def test_the_start_of_the_colours_the_film_and_auto_crop_know_no_roll(self):
        self.assertNotIn("optiscanMany", self.text("cut.js"))
        self.assertNotRegex(self.text("main.js"), r"optiscanMany[^\n]*(film|own)")


if __name__ == "__main__":
    unittest.main()
