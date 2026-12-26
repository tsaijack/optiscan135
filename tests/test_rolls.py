"""The rolls (app/rolls.py): their files, what moves between them, names from the page, a strip that is gone, and a finished scan
that joins its roll, with the simulated scanner. Local addition (Film-scanner, 2026-12-24), not upstream."""

import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "tests")]
import rolls  # noqa: E402
import scanner  # noqa: E402
import server  # noqa: E402
import simulated  # noqa: E402
import test_strips_delete as bed  # noqa: E402
from clearing import No  # noqa: E402

LINE = 5184 * 6


class Bed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scans = Path(tmp.name).resolve() / "scans"
        self.scans.mkdir()
        for name in "abcde":
            self.scan(name)

    def scan(self, name, lines=1, dpi=3600, **about):
        folder = self.scans / name
        folder.mkdir()
        (folder / "pass.raw").write_bytes(bytes(LINE * lines))
        (folder / "scan.json").write_text(json.dumps(about))
        (folder / "pass.json").write_text(json.dumps({"dpi": dpi, "line_pixels": 5184}))
        return folder

    def has(self):
        return {r["name"]: "".join(r["strips"]) for r in rolls.listed(self.scans)}

    def file(self, roll):
        return self.scans / "rolls" / f"{roll}.json"


class Files(Bed):
    def test_a_roll_is_one_small_file(self):
        roll = rolls.new(self.scans, "  Family   album 3 ", ["b", "a"])
        self.assertEqual(json.loads(self.file(roll).read_text()),
                         {"version": 1, "id": roll, "name": "Family album 3", "notes": "", "strips": ["b", "a"], "start": None, "order": 0})
        self.assertEqual([p.name for p in (self.scans / "rolls").iterdir()], [f"{roll}.json"])

    def test_empty_ones_get_names_of_their_own_and_stand_last(self):
        made = [rolls.new(self.scans) for _ in range(3)]
        self.assertEqual(len(set(made)), 3)
        self.assertEqual(list(self.has()), ["Roll 1", "Roll 2", "Roll 3"])
        rolls.undo(self.scans, made[1])
        rolls.new(self.scans)
        self.assertEqual(list(self.has()), ["Roll 1", "Roll 3", "Roll 2"])

    def test_what_is_not_known_is_kept(self):
        roll = rolls.new(self.scans, "R", ["a"])
        self.file(roll).write_text(json.dumps({**json.loads(self.file(roll).read_text()), "start": {"method": "Measured"}, "later": [1, 2]}))
        rolls.change(self.scans, roll, name="S", notes="Summer, 1994")
        rolls.move(self.scans, ["b"], roll)
        doc = json.loads(self.file(roll).read_text())
        self.assertEqual((doc["start"], doc["later"], doc["name"], doc["notes"], doc["strips"]), ({"method": "Measured"}, [1, 2], "S", "Summer, 1994", ["a", "b"]))

    def test_a_file_that_cannot_be_read_is_left_alone(self):
        rolls.new(self.scans, "R", ["a"])
        bad = self.scans / "rolls" / "bad.json"
        bad.write_text("{")
        self.assertEqual(self.has(), {"R": "a"})
        rolls.forget(self.scans, "a")
        self.assertEqual(bad.read_text(), "{")

    def test_a_file_of_someone_else_names_no_path_and_no_strip_twice(self):
        first, second = rolls.new(self.scans, "R", ["a"]), rolls.new(self.scans, "S")
        doc = json.loads(self.file(second).read_text())
        self.file(second).write_text(json.dumps({**doc, "id": "../x", "strips": ["../b", "a", 3, "c", "c", "C:\\d"], "order": "x"}))
        got = {r["id"]: r["strips"] for r in rolls.listed(self.scans)}
        self.assertEqual(sorted(got), sorted([first, second]))
        self.assertEqual(sorted(got[first] + got[second]), ["a", "c"])


class Moves(Bed):
    def setUp(self):
        super().setUp()
        self.R, self.S = rolls.new(self.scans, "R", ["a", "b", "c"]), rolls.new(self.scans, "S", ["d"])

    def test_a_strip_is_in_one_roll_only(self):
        rolls.move(self.scans, ["b"], self.S)
        self.assertEqual(self.has(), {"R": "ac", "S": "db"})
        rolls.new(self.scans, "T", ["d", "a"])
        self.assertEqual(self.has(), {"R": "c", "S": "b", "T": "da"})

    def test_sorted_by_the_strip_it_goes_in_front_of(self):
        for names, before, after in ((["c"], "a", "cab"), (["c"], "c", "cab"), (["c", "a"], "b", "cab"), (["c"], None, "abc"), (["a", "b"], "c", "abc"), (["a"], "gone", "bca")):
            rolls.move(self.scans, names, self.R, before)
            self.assertEqual(self.has()["R"], after, (names, before))

    def test_out_of_any_and_undone(self):
        rolls.move(self.scans, ["a", "d"], None)
        self.assertEqual(self.has(), {"R": "bc", "S": ""})
        rolls.undo(self.scans, self.R)
        self.assertEqual(self.has(), {"S": ""})
        self.assertTrue(all((self.scans / n / "pass.raw").is_file() for n in "abcde"))

    def test_a_file_in_use_or_gone_already(self):
        with mock.patch.object(rolls.atomic, "remove", return_value=False), self.assertRaises(No):
            rolls.undo(self.scans, self.R)
        self.assertIn("R", self.has())
        rolls_now = rolls.listed(self.scans)
        self.file(self.R).unlink()
        with mock.patch.object(rolls, "listed", return_value=rolls_now):
            rolls.undo(self.scans, self.R)  # taken away by hand just now

    def test_rolls_are_sorted_too(self):
        T = rolls.new(self.scans, "T")
        for roll, before, after in ((T, self.R, "TRS"), (T, T, "TRS"), (T, None, "RST"), (self.S, self.R, "SRT")):
            rolls.order(self.scans, roll, before)
            self.assertEqual("".join(self.has()), after)

    def test_a_missing_strip_stays_named_and_can_be_taken_out(self):
        shutil.rmtree(self.scans / "b")
        rolls.change(self.scans, self.R, notes="x")
        self.assertEqual(self.has()["R"], "abc")
        rolls.move(self.scans, ["b"], None)
        self.assertEqual(self.has()["R"], "ac")
        with self.assertRaises(No):
            rolls.move(self.scans, ["b"], self.R)


class Route(Bed):
    def ask(self, method, *parts, query=None, **sent):
        said = []
        handler = SimpleNamespace(scan=None, body=lambda: sent, json=lambda doc, status=200: said.append((status, doc)), send=lambda body, kind, status=200, headers=None: said.append((status, body)))
        entries = lambda: [{"name": n, "label": n} for n in sorted((p.name for p in self.scans.iterdir() if (p / "pass.raw").is_file()), reverse=True)]  # noqa: E731
        rolls.route(handler, method, list(parts), query or {}, self.scans, entries)
        return said[-1]

    def test_the_page_makes_changes_and_lists(self):
        status, doc = self.ask("POST", "new", strips=["a"])
        roll = doc["id"]
        self.assertEqual((status, doc["rolls"][0]["strips"]), (200, ["a"]))
        self.assertEqual(self.ask("POST", "change", id=roll, name="R")[1]["rolls"][0]["name"], "R")
        self.assertEqual(self.ask("POST", "move", strips=["e", "b"], roll=roll, before="a")[1]["rolls"][0]["strips"], ["e", "b", "a"])
        status, doc = self.ask("GET")
        self.assertEqual((status, [s["name"] for s in doc["strips"]], doc["open"]), (200, list("edcba"), None))
        self.assertEqual(self.ask("POST", "undo", id=roll)[1], {"rolls": [], "begins": {}})

    def test_bad_names_are_refused_and_change_nothing(self):
        roll = self.ask("POST", "new", strips=["a"])[1]["id"]
        (self.scans / "no-scan").mkdir()
        before = self.file(roll).read_bytes()
        for name in ("..", "../x", "a/b", "a\\b", "", "none", "no-scan", "rolls", str(self.scans / "b")):
            self.assertIn(self.ask("POST", "move", strips=["b", name], roll=roll)[0], (400, 404), name)
            self.assertEqual(self.ask("GET", "frame.jpg", query={"name": name, "n": "1"})[0], 404, name)
        for what, sent in (("move", {"strips": "b", "roll": roll}), ("move", {"strips": [3], "roll": roll}), ("move", {"strips": ["b"], "roll": "../a"}), ("change", {"id": roll, "name": "  "}),
                           ("change", {"id": "a/../" + roll, "name": "x"}), ("undo", {"id": None}), ("order", {"id": roll, "before": "x"})):
            self.assertIn(self.ask("POST", what, **sent)[0], (400, 404), (what, sent))
        self.assertEqual(self.file(roll).read_bytes(), before)
        self.assertEqual([p.name for p in (self.scans / "rolls").iterdir()], [f"{roll}.json"])

    def test_where_the_frames_lie_in_the_picture_of_the_strip(self):
        for name, mirror, x in (("m", True, 0.1), ("p", False, 0.3)):
            folder = self.scan(name, lines=100, mirror=mirror)
            (folder / "cut.json").write_text(json.dumps({"windows": [[10, 40, 518, 3629]]}))
            (folder / "edit.json").write_text(json.dumps({"frames": {"1": {"rotation": 90}}}))
            at = next(s for s in self.ask("GET")[1]["strips"] if s["name"] == name)["places"][0]
            self.assertAlmostEqual(at["x"], x, 3)
            self.assertEqual((at["y"], at["h"], round(at["w"], 2), at["turn"], at["full"], at["n"], at["label"]), (0.1, 0.3, 0.6, 90, [30, 3111], 1, 1))

    def test_a_strip_never_opened_has_no_pictures(self):
        self.assertEqual(self.ask("GET", "frame.jpg", query={"name": "a", "n": "1"})[0], 404)
        self.assertFalse((self.scans / "a" / "app-cache").exists())


class Deleted(bed.Folders):
    def test_a_deleted_strip_leaves_its_roll_and_a_roll_holds_none_back(self):
        roll = rolls.new(self.scans, "R", [self.S.name, self.newest.name])
        self.assertIsNone(self.ask("GET", "delete", {"name": self.S.name})[1]["refused"])
        self.assertEqual(self.ask("POST", "delete", confirm=self.S.name)[0], 200)
        self.assertEqual(rolls.listed(self.scans)[0]["strips"], [self.newest.name])
        self.assertEqual(rolls.listed(self.scans)[0]["id"], roll)

    def test_one_that_could_not_go_stays_in_it(self):
        rolls.new(self.scans, "R", [self.S.name])

        def refuses(folder, seconds=10.0):
            raise bed.recycle.Refused("in use")
        self.trash = refuses
        self.assertEqual(self.ask("POST", "delete", confirm=self.S.name)[0], 409)
        self.assertEqual(rolls.listed(self.scans)[0]["strips"], [self.S.name])


class Joined(Bed):
    def into(self, roll):
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"rolls": {"into": roll}}))

    def test_into_the_roll_chosen(self):
        self.assertIsNone(rolls.join(self.scans, "a"))
        R = rolls.new(self.scans, "R", ["b"])
        for into in (None, "gone", 3, ["x"]):
            self.into(into)
            self.assertIsNone(rolls.join(self.scans, "a"))
        self.into(R)
        self.assertEqual(rolls.join(self.scans, "a"), R)
        self.assertEqual(self.has(), {"R": "ba"})

    def test_a_preview_is_no_strip(self):
        self.into(rolls.new(self.scans, "R"))
        self.scan("p", dpi=300)
        self.assertIsNone(rolls.join(self.scans, "p"))

    def test_a_strip_scanned_further_takes_its_own_place(self):
        self.scan("x", of="p")
        self.scan("y", of="p")
        self.scan("z", of="p", dpi=1800)
        rolls.new(self.scans, "R", ["a", "x", "b"])
        self.into(rolls.new(self.scans, "S"))
        rolls.join(self.scans, "y")
        self.assertEqual(self.has(), {"R": "ayb", "S": ""})
        rolls.join(self.scans, "z")  # at another resolution it is a scan of its own
        self.assertEqual(self.has(), {"R": "ayb", "S": "z"})

    def test_one_taken_out_again_stays_out(self):
        R = rolls.new(self.scans, "R")
        self.into(R)
        station = SimpleNamespace(scans=self.scans, _last_scan=str(self.scans / "a"))
        done = rolls.Joining(station)
        done()
        self.assertEqual(self.has(), {"R": "a"})
        rolls.move(self.scans, ["a"], None)
        done()  # the eject after it
        self.assertEqual(self.has(), {"R": ""})
        with mock.patch.object(rolls, "join", side_effect=OSError("full")), mock.patch("sys.stderr"):
            station._last_scan = str(self.scans / "b")
            done()  # the scanner's thread goes on


class Page(unittest.TestCase):
    """What the page's files say of the Rolls window; its handling was tried in a browser."""

    def text(self, name):
        return (ROOT / "app" / "static" / name).read_text(encoding="utf-8")

    def test_the_strip_chosen_is_opened_before_a_window_that_works_on_it(self):
        tabs, js = self.text("tabs.js"), self.text("rolls.js")
        self.assertIn("await window.optiscanEnter?.(tab);\n  if (mine !== asked || !(await optiscanStrip.turn(tab, now)) || mine !== asked) return;\n  show(tab);", tabs)
        open_ = js[js.index("async function openStrip("):]
        open_ = open_[:open_.index("\n}\n")]
        self.assertIn("await optiscanStrip.swap(name, frame, aside)", open_)  # it saves first, and stays when that fails (test_several_strips.py)
        self.assertNotIn("/api/open", open_)
        self.assertIn("else if (rows.has(open)) choose({ strip: open }, false);", open_)  # the bar names the strip that is worked on, not the one refused

    def test_a_finished_scan_takes_nobody_away_and_waits_for_the_scan_window(self):
        self.assertIn('window.optiscanAway = () => rolls.length > 0 && !app.classList.contains("tab-scan");', self.text("rolls.js"))  # without a roll all is as it was
        js = self.text("scanner.js")
        self.assertIn("waiting = fresh && !!window.optiscanAway?.();\n  const opening = fresh && !waiting;", js)
        self.assertIn("if (waiting && optiscanStrip.made(", js)  # while a strip is edited the bar at the top tells of it (strip.js)

    def test_there_is_one_place_that_says_what_the_windows_work_on(self):
        js = self.text("rolls.js")
        self.assertEqual((js.count("setRow("), js.count("function worksOn()")), (1, 1))
        self.assertIn("setRow(roll ? roll.strips : [], roll?.name);", js)  # a strip alone, or no roll: no row (manystrips.js)

    def test_the_large_views_are_those_of_cut_and_scan(self):
        self.assertIn('app.matches(".tab-cut, .tab-rolls.rolls-frame")', self.text("cutview.js"))
        self.assertIn('app.matches(".tab-scan, .tab-rolls.rolls-raw")', self.text("scanview.js"))

    def test_every_strip_says_whether_it_is_a_preview_or_a_scan(self):
        js = self.text("rolls.js")
        self.assertIn('const kind = s.preview ? "Preview" : "Scan"', js)
        self.assertIn('className: `film-kind${s.preview ? " preview" : ""}`, textContent: kind', js)

    def test_frame_and_negative_never_show_the_strip_before(self):
        js = self.text("rolls.js")
        self.assertIn("  covered();\n  if (view !== \"sheet\")", js)  # at every change of what is chosen or how it is shown
        self.assertIn("if (optiscanStrip.busy || optiscanStrip.id !== name || window.optiscanShows?.() !== name) return false;", js)

    def test_a_picture_that_was_not_there_is_asked_for_again(self):
        js = self.text("rolls.js")
        self.assertIn('window.addEventListener("optiscan:held", (e) => again640(e.detail));', js)
        self.assertIn('new CustomEvent("optiscan:held", { detail: id })', self.text("strip.js"))

    def test_the_words_a_person_reads(self):
        said = "".join(self.text(n) for n in ("rolls.js", "strips.js", "rollplace.js", "strip.js", "rollcopy.js"))
        for old in ("Show the folder", "Show in folder", "Undo the roll", "Finish roll", "Go on editing", "whole roll\"", "Strips list"):
            self.assertNotIn(old, said)
        code = re.sub(r"(?m)^\s*//.*$", "", self.text("finish.js"))
        self.assertNotRegex(code, r"(?i)the parcel|finish(ing|ed)? (the|\$)|is finished")

    def test_names_are_never_written_as_markup(self):
        self.assertNotIn("innerHTML", self.text("rolls.js"))
        self.assertNotIn("innerHTML", self.text("strips.js"))

    def test_the_list_of_strips_is_no_side_tab_any_more(self):
        self.assertNotIn("side-tabs", self.text("strips.js"))
        self.assertIn('<script type="module" src="rolls.js"></script>', self.text("index.html"))


class Scanned(unittest.TestCase):
    def test_a_scan_of_the_simulated_scanner_joins_its_roll(self):
        """Through the editor as main() sets it up: a whole pass at 1200 dpi of a stored one."""
        with tempfile.TemporaryDirectory() as t:
            scans = Path(t).resolve() / "scans"
            scans.mkdir()
            lines = scanner.session.pass_lines(1200)
            stored = Path(t) / "stored.raw"
            stored.write_bytes(bytes(lines * LINE))
            station = scanner.Station(lambda report: simulated.SimulatedDriver(stored, report=report, seconds=0.2, load_seconds=0.1), scans)
            with mock.patch.object(scanner, "SCANS", scans), mock.patch.object(server, "lines_in", lambda out: None):
                served = server.editor(station)
                self.addCleanup(served.server_close)
                R = rolls.new(scans, "R")
                (scans / scanner.PREFS_FILE).write_text(json.dumps({"rolls": {"into": R}}))
                self.does(station, station.prepare)
                self.does(station, lambda: station.scan({"dpi": 1200, "exposure": 1, "mirror": False}))
                last = station.snapshot()["last_scan"]
                self.assertIsNotNone(last, station.snapshot()["error"])
                self.assertEqual(rolls.listed(scans)[0]["strips"], [Path(last).name])

    def does(self, station, job, seconds=90):
        self.assertTrue(job())
        until = time.monotonic() + seconds
        while station.snapshot()["busy"]:
            self.assertLess(time.monotonic(), until, "the job did not end")
            time.sleep(0.05)


if __name__ == "__main__":
    unittest.main()
