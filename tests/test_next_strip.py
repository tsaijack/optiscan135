"""After an Eject the next strip is a new one, unless the person says that it is the same again (app/nextstrip.py, static/nextstrip.js), and the
windows of the editing show the roll the strips go to (static/rolls.js). Local addition (Film-scanner, 2026-12-26), not upstream."""

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "tests")]
import rolls  # noqa: E402
import scanner  # noqa: E402
import test_scanner as bed  # noqa: E402
import test_several_strips as several  # noqa: E402

STATIC = ROOT / "app" / "static"
PREVIEW = {"dpi": 300, "exposure": 1, "mirror": False}
wait = bed.wait


class Strips(bed.Frames):
    """A simulated scanner whose previews are taken as they are on the disk: every strip has the three frames of the bed."""

    def setUp(self):
        super().setUp()
        self.clock = iter(range(10, 60))
        lines = scanner.session.pass_lines
        for target, name, value in ((scanner.Station, "_new_folder", self.folder),
                                    (scanner.session, "pass_lines", lambda dpi: lines(dpi) // 50)):  # a short holder: a whole pass is written for every scan
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def folder(self, base=None):
        return self.scans / f"20261226-1000{next(self.clock)}"

    def station(self):
        station = self.simulated(load=0.05)
        real = station.plan

        def plan(folder):  # the refusals are the program's own; the frames are those of the bed
            said = real(folder)
            fresh = (folder / "pass.raw").exists() and (folder / "pass.raw").stat().st_mtime >= station._loaded_at and station._holder is not False
            return {"name": folder.name, "frames": self.FRAMES} if fresh else said
        station.plan = plan
        station.prepare()
        self.assertTrue(wait(station)["holder"])
        station._driver.button = lambda ms=0: None  # the holder that was ejected goes in when the test says so (into), not by itself
        return station

    def preview(self, station):
        self.assertTrue(station.scan(PREVIEW))
        s = wait(station)
        self.assertIsNone(s["error"])
        return Path(s["last_scan"]).name

    def scan(self, station, name, frames=(1, 2, 3)):
        self.assertTrue(station.scan_frames({"name": name, "exposures": [2 if n in frames else 0 for n in (1, 2, 3)], "mirror": False}))
        s = wait(station)
        self.assertIsNone(s["error"])
        return Path(s["last_scan"])

    def out_and_in(self, station):
        station.eject()
        self.assertIs(wait(station)["holder"], False)
        self.into(station)

    def into(self, station):
        station.prepare()
        self.assertIs(wait(station)["holder"], True)

    def about(self, folder):
        doc = json.loads((folder / "scan.json").read_text())
        return doc["of"], [(f["number"], f.get("kept", False)) for f in doc["frames"]]

    def files(self, folder):
        """What is in it: the pass, which is large, by its size, its time and the lines of its first frame."""
        with open(folder / "pass.raw", "rb") as f:
            f.seek(100 * scanner.session.LINE_BYTES)
            lines = f.read(50 * scanner.session.LINE_BYTES)
        return [((p.name, s.st_size, s.st_mtime_ns), p.read_bytes() if s.st_size < 10 ** 6 else lines) for p in sorted(folder.iterdir()) for s in [p.stat()] if p.is_file()]

    def next(self, station):
        s = station.snapshot()
        return s["next_strip"], s["may_be_same"]


class NextStrip(Strips):
    def test_after_an_eject_the_next_strip_takes_the_place_of_none(self):
        station = self.station()
        self.assertEqual(self.next(station), ("new", False))  # nothing was made yet: there is nothing to choose
        one = self.preview(station)
        self.assertEqual(self.next(station), (None, False))
        first = self.scan(station, one)
        film, files = station.snapshot()["film"], self.files(first)
        self.out_and_in(station)
        self.assertEqual(self.next(station), ("new", True))
        self.assertEqual(station.snapshot()["scanned"], {"3600": [1, 2, 3]})  # nothing is forgotten before the preview
        two = self.preview(station)
        self.assertEqual((self.next(station), station.snapshot()["scanned"]), ((None, False), {}))
        self.assertNotEqual(station.snapshot()["film"], film)
        second = self.scan(station, two, (2,))
        self.assertEqual((self.about(first)[0], self.about(second)), (one, (two, [(2, False)])))
        self.assertEqual(self.files(first), files)

    def test_the_pass_of_the_job_before_is_told_apart_from_that_of_the_job_begun(self):
        station = self.station()
        one = self.preview(station)
        self.assertNotIn("before", station.snapshot()["pass"])  # it is over: that is what is shown
        passes, submit = [], station._submit

        def pressed(name, fn):
            def held():
                passes.append(station.snapshot()["pass"])
                fn()
                passes.append(station.snapshot()["pass"])
            return submit(name, held)
        with mock.patch.object(station, "_submit", pressed):
            self.scan(station, one)
        self.assertEqual([(p["dpi"], p.get("before")) for p in passes], [(300, True), (3600, None)])

    def test_the_same_strip_again_adds_to_it(self):
        station = self.station()
        one = self.preview(station)
        self.scan(station, one, (1, 2))
        self.out_and_in(station)
        self.assertTrue(station.same_strip(True))
        self.assertEqual(self.next(station), ("same", True))
        film = station.snapshot()["film"]
        again = self.preview(station)
        self.assertEqual((self.next(station), station.snapshot()["film"]), ((None, False), film))
        self.assertFalse(station.same_strip(False))  # too late: nothing is changed
        self.assertEqual(self.about(self.scan(station, again, (2, 3))), (one, [(1, True), (2, False), (3, False)]))

    def test_without_an_eject_it_goes_on(self):
        station = self.station()
        one = self.preview(station)
        self.scan(station, one, (1,))
        self.assertFalse(station.same_strip(True))
        again = self.preview(station)
        self.assertEqual(self.about(self.scan(station, again, (3,))), (one, [(1, True), (3, False)]))

    def test_the_person_may_change_their_mind(self):
        station = self.station()
        self.scan(station, self.preview(station))
        self.out_and_in(station)
        for same in (True, False):
            self.assertTrue(station.same_strip(same))
        self.assertEqual(self.next(station), ("new", True))

    def test_eject_twice(self):
        """Out already: what was said stays. In and out again since: it is asked anew."""
        station = self.station()
        self.scan(station, self.preview(station))
        station.eject(); wait(station)
        station.same_strip(True)
        station._drop_preview()  # as Eject does with the holder out (a 135i sees that it is)
        self.assertEqual(self.next(station), ("same", True))
        self.into(station)
        self.assertEqual(self.next(station), ("same", True))
        station.eject(); wait(station)
        self.assertEqual(self.next(station), ("new", True))

    def test_the_preview_that_does_not_come_to_its_end_leaves_the_choice(self):
        station = self.station()
        one = self.preview(station)
        first = self.scan(station, one)
        self.out_and_in(station)
        station._driver.seconds = 20
        station.scan(PREVIEW)
        end = time.time() + 20
        while not (station.snapshot()["pass"] or {}).get("got"):
            self.assertLess(time.time(), end)
            time.sleep(0.01)
        self.assertFalse(station.same_strip(True))  # not in the middle of it
        station.cancel()
        wait(station)
        self.assertEqual(self.next(station), ("new", True))
        self.assertEqual(station.snapshot()["last_scan"], str(first))
        station._driver.seconds = 0.05
        self.assertEqual(self.about(self.scan(station, self.preview(station)))[1], [(1, False), (2, False), (3, False)])

    def test_a_preview_that_is_whole_and_was_told_as_failed_is_not_laid_over_the_strip_before(self):
        station = self.station()
        one = self.preview(station)
        self.scan(station, one)
        self.out_and_in(station)
        with mock.patch.object(station._film_now, "begin"):
            two = self.preview(station)
        self.assertEqual(self.next(station), ("new", True))
        self.assertEqual(self.about(self.scan(station, two, (1,))), (two, [(1, False)]))

    def test_scan_without_a_preview_after_an_eject_is_refused(self):
        station = self.station()
        one = self.preview(station)
        first = self.scan(station, one)
        for step in (lambda: (station.eject(), wait(station)), lambda: self.into(station)):
            step()
            station.scan_frames({"name": one, "exposures": [2, 2, 2], "mirror": False})
            s = wait(station)
            self.assertEqual((s["error"]["kind"], s["last_scan"]), ("refused", str(first)))
            self.assertIn("press Preview", s["error"]["text"])
            self.assertEqual(self.next(station), ("new", True))


class Between(Strips):
    """What else can come between an Eject and the next Preview."""

    def test_eject_during_a_scan_keeps_its_frames_in_their_own_strip(self):
        """Pressed when the last pass is over it is refused: the holder comes out once the frames are put together, in the same job by
        itself or by the Eject pressed then."""
        for by_itself in (True, False):
            with self.subTest(by_itself=by_itself):
                station = self.station()
                station.comes_out = by_itself
                one = self.preview(station)
                join, said = station._put_together, []
                station._put_together = lambda job: said.append(station.cancel(eject=True)) or join(job)
                first = self.scan(station, one)
                station._put_together = join
                self.assertEqual((said, station.snapshot()["holder"]), ([False], not by_itself))
                if not by_itself:
                    station.eject()
                    wait(station)
                self.assertIs(station.snapshot()["holder"], False)
                self.assertEqual((self.next(station), station.snapshot()["strip"]), (("new", True), one))
                self.into(station)
                two = self.preview(station)
                self.assertEqual((self.about(first)[0], self.about(self.scan(station, two))[0]), (one, two))

    def test_the_eject_button_of_the_scanner_during_a_pass(self):
        station = self.station()
        self.scan(station, self.preview(station))
        self.out_and_in(station)
        self.preview(station)

        def pressed(*a, **more):
            station._driver.state, station._driver.strip_open = "scanned", False  # the chip has brought the holder home
            raise scanner.Stopped(scanner.EJECT_PRESSED, home=True, cancelled=True)
        with mock.patch.object(station._driver, "strip_preview", pressed):
            station.scan(PREVIEW)
            self.assertIs(wait(station)["holder"], False)
        self.assertEqual(self.next(station), ("new", True))

    def test_the_scanner_off_and_on_in_between(self):
        station = self.station()
        one = self.preview(station)
        self.scan(station, one)
        station.eject(); wait(station)
        for closed in (True, False):  # the connection lost while the holder is out; and a holder changed with the scanner off, no Eject pressed
            station._driver.close()
            station._stale = True
            self.into(station)
            self.assertEqual(self.next(station), ("new", True))
            if closed:
                self.preview(station)
                self.scan(station, station.snapshot()["last_scan"].replace("\\", "/").split("/")[-1])

    def test_the_program_started_anew(self):
        station = self.station()
        one = self.preview(station)
        first = self.scan(station, one)
        station.eject(); wait(station)
        anew = self.station()
        self.assertEqual(self.next(anew), ("new", False))  # it is said, and there is nothing to choose: as ever
        self.assertFalse(anew.same_strip(True))
        two = self.preview(anew)
        self.assertEqual(self.about(self.scan(anew, two)), (two, [(1, False), (2, False), (3, False)]))
        self.assertEqual(self.about(first)[0], one)

    def test_new_strip_does_what_it_did(self):
        station = self.station()
        self.scan(station, self.preview(station))
        station.eject(); wait(station)
        station.same_strip(True)
        self.assertTrue(station.new_strip())
        s = station.snapshot()
        self.assertEqual((s["next_strip"], s["may_be_same"], s["strip"], s["scanned"], s["folder"]), ("new", False, None, {}, None))

    def test_a_strip_that_was_only_previewed(self):
        station = self.station()
        self.preview(station)
        film = station.snapshot()["film"]
        self.out_and_in(station)
        self.assertEqual(self.next(station), ("new", True))
        station.same_strip(True)
        self.preview(station)
        self.assertEqual(station.snapshot()["film"], film)  # the frames ticked for it stay ticked (scanner.js)

    def test_a_scanner_fed_by_hand_has_no_part_in_it(self):
        station = self.station()
        self.scan(station, self.preview(station))
        station.eject(); wait(station)
        station._by_hand = True
        self.assertEqual(self.next(station), (None, False))

    def test_into_the_roll(self):
        """A new strip at its end; the same one scanned further in its own place."""
        station = self.station()
        R = rolls.new(self.scans, "R")
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"rolls": {"into": R}}))
        station.on_job_done = rolls.Joining(station)
        has = lambda: rolls.listed(self.scans)[0]["strips"]  # noqa: E731
        first = self.scan(station, self.preview(station)).name
        self.assertEqual(has(), [first])
        self.out_and_in(station)
        second = self.scan(station, self.preview(station)).name  # New strip was not pressed
        self.assertEqual(has(), [first, second])
        self.out_and_in(station)
        station.same_strip(True)
        again = self.scan(station, self.preview(station), (1,)).name
        self.assertEqual(has(), [first, again])


class Asked(several.Jobs):
    test_a_repair_goes_on_in_its_own_strip_while_the_next_is_scanned = test_a_strip_opened_again_is_the_one_its_repair_and_export_run_on = None  # not again

    def test_the_strip_being_edited_and_its_repair_know_nothing_of_it(self):
        """Eject, and the preview that begins another strip, while a frame of the one before is being repaired and another is corrected."""
        self.slow()
        self.mark(several.OLD)
        for step, body in (("connect", None), ("start", None), ("load", None), ("scan", PREVIEW)):
            self.scanner_does(step, body)
        with self.station._lock:  # OLD is the strip in the scanner, scanned from a preview
            self.station._strip_root = several.OLD
        strip = self.ask("GET", f"/api/scan?scan={several.OLD}")[1]
        self.assertEqual(self.ask("POST", f"/api/dust/repair?scan={several.OLD}")[0], 200)
        self.assertTrue(self.began.wait(30))
        self.scanner_does("eject")
        self.assertEqual(self.ask("GET", "/api/scanner")[1]["next_strip"], "new")
        self.assertEqual(self.ask("PUT", f"/api/frame/2/settings?scan={several.OLD}", several.SETTINGS)[0], 200)
        self.until(lambda: self.ask("GET", "/api/scanner")[1], lambda s: s["holder"] and not s["busy"])  # pushed in, loaded by itself
        self.scanner_does("scan", PREVIEW)
        self.assertIsNone(self.ask("GET", "/api/scanner")[1]["strip"])
        self.assertTrue(self.job(several.OLD)["running"])
        self.assertEqual(self.ask("GET", f"/api/scan?scan={several.OLD}")[1]["frames"], strip["frames"])
        self.go.set()
        self.until(lambda: self.job(several.OLD), lambda j: not j["running"])
        self.assertEqual((self.job(several.OLD)["error"], self.job(several.OLD)["batch"]["repaired"]), (None, [1]))
        self.assertEqual(self.kept(several.OLD)["frames"]["2"]["brightness"], 0.25)
        self.shown()

    def shown(self):
        """The preview made ready behind the scanner is opened, so that nothing reads it when the folder goes."""
        self.open_strip(Path(self.ask("GET", "/api/scanner")[1]["last_scan"]).name)

    def test_the_page_says_it_and_every_page_is_told(self):
        for step, body in (("connect", None), ("start", None), ("load", None), ("scan", PREVIEW)):
            self.scanner_does(step, body)
        self.assertEqual(self.ask("POST", "/api/scanner/same-strip", {"same": True})[0], 409)
        self.scanner_does("eject")
        status, s = self.ask("POST", "/api/scanner/same-strip", {"same": True})
        self.assertEqual((status, s["next_strip"]), (200, "same"))
        self.assertEqual(self.ask("GET", "/api/scanner")[1]["next_strip"], "same")
        self.assertEqual(self.ask("POST", "/api/scanner/same-strip", {"same": False})[1]["next_strip"], "new")
        self.assertEqual(self.ask("GET", f"/api/scan?scan={several.OLD}")[0], 200)  # the strip being edited is open as before
        self.shown()


LINE = """
const listeners = {}, posts = [];
class El { constructor(t) { Object.assign(this, { t, kids: [], hidden: false, textContent: "", disabled: false }); } append(...k) { this.kids.push(...k); } setAttribute() {} after(e) { globalThis.box = e; } }
const where = new El("div");
globalThis.document = { getElementById: () => where, createElement: (t) => new El(t) };
globalThis.window = globalThis;
globalThis.Event = class { constructor(t) { this.type = t; } };
globalThis.addEventListener = (n, f) => (listeners[n] ||= []).push(f);
globalThis.optiscanStrip = { id: "s1", paint() {} };
const rollsHas = { s1: 1, s2: 2 }, ofs = { p1: "s1", p2: "s2" };
let roll = "R", shown = true;
globalThis.optiscanInRoll = (name, of) => { const n = rollsHas[name || ofs[of]]; return roll === null || (name && !n) ? null : { number: n || 3, roll, shown }; };
const said = [], tell = (s) => { for (const f of listeners["optiscan:snapshot"]) f({ detail: { connected: true, holder: true, busy: null, error: null, next_strip: null, may_be_same: false, strip: null, last_scan: null, pass: null, activity: null, ...s } }); };
const line = (tab = "edit") => { const l = optiscanStrip.scanner.says(tab, null); return l && [l.text, l.name]; };
"""


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class Words(unittest.TestCase):
    """nextstrip.js in node: what is said before Preview, and in the bar at the top."""

    def run_line(self, does):
        with tempfile.TemporaryDirectory() as t:
            for name in ("nextstrip.js", "paths.js"):
                shutil.copy(STATIC / name, t)
            (Path(t) / "package.json").write_text('{"type": "module"}')
            (Path(t) / "scanner.js").write_text("export const press = (name, body) => globalThis.pressed(name, body);")
            (Path(t) / "do.js").write_text(LINE + "globalThis.pressed = (...a) => posts.push(a);\nawait import('./nextstrip.js');\n" + does + "\nconsole.log(JSON.stringify(said));", encoding="utf-8")
            r = subprocess.run(["node", str(Path(t) / "do.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_which_of_the_two_is_said_before_the_press_and_as_long_as_it_holds(self):
        said = self.run_line("""const at = () => said.push([box.hidden, box.kids[0].textContent, box.kids[1].hidden ? null : box.kids[1].textContent, box.kids[1].disabled]);
            tell({}); at(); tell({ next_strip: "new", may_be_same: true }); at(); box.kids[1].onclick();
            tell({ next_strip: "same", may_be_same: true }); at(); box.kids[1].onclick(); tell({ next_strip: "same", may_be_same: true, busy: "scan" }); at();
            globalThis.debug = { state: { scan: { id: "s1", preview: false } } }; tell({ next_strip: "new" }); at(); debug.state.scan.preview = true; tell({ next_strip: "new" }); at(); said.push(posts);""")
        new, same = "Next: a new strip", "Next: the same strip"
        self.assertTrue(said[0][0])
        self.assertEqual(said[1:5], [[False, new, "Same strip again", False], [False, same, "It is a new strip", False], [False, same, "It is a new strip", True], [False, new, None, False]])
        self.assertTrue(said[5][0])
        self.assertEqual(said[6], [["same-strip", {"same": True}], ["same-strip", {"same": False}]])

    def test_a_job_that_has_no_pass_of_its_own_yet_is_not_told_with_the_one_before(self):
        said = self.run_line("""const go = (pass, more) => { tell({ busy: "scan", strip: "p1", next_strip: "new", pass, ...more }); said.push(line()[0]); }, old = { dpi: 3600, frames_total: 6, got: 600, total: 600, before: true };
            go(old); go({ dpi: 300, got: 0 }); go({ dpi: 300, got: 9, before: true }, { next_strip: null }); go({ dpi: 3600, got: 0 }); go({ dpi: 3600, got: 5 }); go({ dpi: 3600, got: 0, total: 600, frames_total: 6 }); go(null);""")
        self.assertEqual(said, ["Scanner: strip 3, getting ready", "Scanner: strip 3, preview", "Scanner: strip 1, getting ready", "Scanner: strip 3, getting ready", "Scanner: strip 3, scanning",
                                "Scanner: strip 3, frame 1 of 6", "Scanner: strip 3, getting ready"])

    def test_what_the_scanner_does(self):
        said = self.run_line("""const pass = { id: 7, dpi: 3600, frames_total: 6, frame: 5 }, go = (s, tab) => { tell(s); said.push(line(tab)); };
            go({ busy: "scan", strip: "p1", next_strip: "new", may_be_same: true, pass: { id: 6, dpi: 300 } });
            go({ busy: "scan", strip: null, pass, activity: { stage: "pass", frame_index: 6, frames_total: 6 } });
            go({ busy: "scan", strip: null, pass: { ...pass, got: 350, total: 600 }, activity: { stage: "moving" } });
            go({ busy: "scan", strip: "p2", pass, activity: { stage: "joining" } });
            go({ strip: "p2", last_scan: "C:\\\\x\\\\s2", pass }); go({ strip: "p2", last_scan: "/x/s2", pass }, "scan");
            shown = false; go({ strip: "p2", last_scan: "/x/s2", pass }); shown = true;
            go({ holder: false, next_strip: "new", may_be_same: true, strip: "p2", last_scan: "/x/s2", pass });
            go({ next_strip: "new", may_be_same: true, strip: "p2", last_scan: "/x/s2", pass });
            go({ last_scan: "/x/p3", pass: { dpi: 300 } });
            go({ error: { text: "Scanner not found." }, strip: "p2", last_scan: "/x/s2", pass });
            go({ by_hand: true }); go({ connected: false });
            roll = null; go({ strip: "p2", last_scan: "/x/s2", pass }); go({ busy: "scan", pass }, "scan"); go({ busy: "scan", pass: { ...pass, id: 8 } });""")
        self.assertEqual(said, [["Scanner: strip 3, preview", "Scan"], ["Scanner: strip 3, frame 1 of 6", "Scan"], ["Scanner: strip 3, frame 4 of 6", "Scan"],
                                ["Scanner: strip 2, putting the frames together", "Scan"], ["Strip 2 is in the roll. Next: Eject", "Scan"], ["Strip 2 is in the roll. Next: Eject", ""],
                                ["Strip 2 is in R. Next: Eject", "Scan"], ["Strip 2 is in the roll. Holder out", "Scan"], ["Scanner: holder in. Next: Preview", "Scan"],
                                ["The preview of strip 3 is ready. Next: Scan", "Choose frames"], ["Scanner: Scanner not found.", "Scan"], None, None,
                                None, None, ["Scanner: frame 1 of 6", "Scan"]])  # with no roll: only that it works, and only away from Scan


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class Follows(unittest.TestCase):
    """What the windows work on: the real functions of rolls.js in node."""

    def choices(self, does, rolls_, into, chosen=None):
        js = (STATIC / "rolls.js").read_text(encoding="utf-8")
        part = lambda a, b: js[js.index(a):js.index(b, js.index(a))]  # noqa: E731
        code = (f"let rolls = {json.dumps(rolls_)}, into_ = {json.dumps(into)}, open = null, view = '', tab = 'tab-scan';\n"
                "const rows = new Map(rolls.flatMap((r) => r.strips).concat('loose').map((n) => [n, {}])); rows.set('p', { preview: true });\n"
                "const pref = () => ({ into: into_ }), keep = () => {}, mark = () => {}, right = () => {}, app = { classList: { contains: (c) => c === tab } };\n"
                f"let chosen = {{ strip: null, roll: null, of: {{}}, at: null, ...{json.dumps(chosen or {})} }};\n"
                + part("const rollOf =", "const when =") + part("function worksOn()", "/** The windows have the frames of the roll") + part("/** The strip shown is in the roll that new", "const shownStrip")
                + "const said = [], now = () => { const { roll, strip } = worksOn(); said.push([roll?.id ?? null, strip]); };\n" + does + "\nconsole.log(JSON.stringify(said));")
        r = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    X, Y = {"id": "X", "name": "X", "strips": ["x1", "x2"]}, {"id": "Y", "name": "Y", "strips": ["y1", "y2"]}

    def test_the_roll_new_strips_go_to_is_shown_whole(self):
        self.assertEqual(self.choices("shows('p'); now(); shows('y1'); now(); shows('p'); now();", [self.X, self.Y], "Y"), [[None, "p"], ["Y", "y1"], ["Y", "y1"]])
        self.assertEqual(self.choices("shows('y1'); now();", [self.X, self.Y], None), [[None, "y1"]])  # as before: a strip alone
        self.assertEqual(self.choices("shows('x1'); now(); shows('loose'); now();", [self.X, self.Y], "Y"), [[None, "x1"], [None, "loose"]])
        # the page heard of the scan before it heard that it joined the roll
        self.assertEqual(self.choices("rolls[0].strips = []; shows('y1'); now(); rolls[0].strips = ['y1']; follow(); now();", [self.Y], "Y"), [[None, "y1"], ["Y", "y1"]])

    def test_what_was_chosen_by_hand_stays(self):
        self.assertEqual(self.choices("choose({ roll: 'X' }); shows('y1'); follow(); now();", [self.X, self.Y], "Y"), [["X", "x1"]])
        # a strip alone, until another is shown; chosen on the page and not opened yet
        self.assertEqual(self.choices("open = 'y2'; choose({ strip: 'y1' }); follow(); now(); shows('y1'); follow(); now(); shows('y2'); now();", [self.X, self.Y], "Y"), [[None, "y1"], [None, "y1"], ["Y", "y2"]])
        # a roll with nothing in it holds nothing back once the page has gone on
        empty = {"id": "E", "name": "E", "strips": []}
        self.assertEqual(self.choices("tab = 'tab-rolls'; open = 'y1'; choose({ roll: 'E' }); follow(); now(); tab = 'tab-scan'; follow(); now();", [empty, self.Y], "Y"), [["E", None], ["Y", "y1"]])


if __name__ == "__main__":
    unittest.main()
