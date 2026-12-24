"""Five small things of the way from the scan to the repaired frame (Film-scanner, 2026-12-22), not upstream: the frames are put
together without writing them value by value, infrared is switched beside Scan too, "Trim the edges" says what Auto crop did to
this scan and nobody is asked about frames set by hand who set none, Check shows where a frame was
repaired, and the small pictures say which frames are."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dust  # noqa: E402
import joins  # noqa: E402
import openscan  # noqa: E402
import scanner  # noqa: E402
import server  # noqa: E402
import test_dustexport as bed  # noqa: E402

STATIC = ROOT / "app" / "static"


def text(name):
    return (STATIC / name).read_text(encoding="utf-8")


class Join(unittest.TestCase):
    def test_the_only_pass_of_a_frame_run_backwards_is_turned_round(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            lines = np.random.default_rng(1).integers(0, 65536, (40, 300), dtype="<u2")
            lines.tofile(out / "frame-1.raw")
            said = joins._join_passes(out, [{"frame": 1, "lines": 40}], 1, None, [{"number": 1, "path": out / "frame-1.raw", "backward": True}], {})
            self.assertEqual(said, [{}])
            self.assertTrue(np.array_equal(np.fromfile(out / "part-1.raw", "<u2").reshape(40, 300), lines[::-1]))
            self.assertFalse((out / "frame-1.raw").exists())

    def test_nothing_turned_round_or_moved_is_written_value_by_value(self):
        for line in (ROOT / "app" / "scanner.py").read_text(encoding="utf-8").splitlines():
            if ".tofile(" in line and ("[::-1]" in line or "moved_across" in line):
                self.assertIn("np.ascontiguousarray(", line)


class InfraredMissed(unittest.TestCase):
    def test_a_preview_made_with_infrared_off_is_told_once_it_is_on(self):
        with tempfile.TemporaryDirectory() as t:
            driver = types.SimpleNamespace(infrared_separate=False, strip_open=True, strip_infrared=False)
            station = types.SimpleNamespace(_driver=driver, scans=Path(t), _status={"usb": {"model": "OpticFilm 135i"}},
                                            _strip_open=lambda: driver.strip_open)
            missed = lambda **kept: ((Path(t) / "editor.json").write_text(json.dumps(kept)), scanner.Station._infrared_missed(station))[1]  # noqa: E731
            self.assertTrue(missed(infrared=True, infrared_mode="separate"))
            self.assertFalse(missed(infrared=False, infrared_mode="separate"))
            self.assertFalse(missed(infrared=True, infrared_mode="toggle"))
            driver.strip_infrared = True
            self.assertFalse(missed(infrared=True, infrared_mode="separate"))
            driver.strip_infrared, driver.strip_open = False, False  # the next scan opens a run of its own
            self.assertFalse(missed(infrared=True, infrared_mode="separate"))
            station._driver = object()
            self.assertFalse(missed(infrared=True, infrared_mode="separate"))

    def test_one_choice_shown_in_two_places(self):
        page, js = text("index.html"), text("settings.js")
        self.assertLess(page.index('id="sc-infrared"'), page.index('id="sc-frames-go"'))
        self.assertGreater(page.index('id="sc-infrared"'), page.index('id="sc-frames"'))
        self.assertIn('id="sc-infrared-row" class="field" hidden', page)
        self.assertIn('$("sc-infrared-row").hidden = infrared.offered !== true', js)
        self.assertIn('for (const id of ["set-infrared", "sc-infrared"]) $(id).onchange = () => setInfrared($(id).checked);', js)
        self.assertEqual(js.count('setPref("infrared",'), 1)


class Made(bed.Bed):
    def about(self, windows, **more):
        (self.folder / "scan.json").write_text(json.dumps({"mirror": False, "frames": [{"number": n, "window": list(w), **more} for n, w in enumerate(windows, 1)]}))

    def cut(self, windows):
        (self.folder / "cut.json").write_text(json.dumps({"windows": [list(w) for w in windows]}))
        self.scan = self.open()
        return self.scan.cut_info()

    def test_the_windows_the_scan_came_with_are_nobodys_hand_work(self):
        own = [list(map(int, w)) for w in self.scan.windows]
        self.assertIsNone(self.scan.cut_info()["made"])  # no cut at all
        self.about(own)
        info = self.cut(own)
        self.assertEqual((info["custom"], info["made"]), (False, {"by": "scan"}))
        moved = [[own[0][0] + 1, *own[0][1:]], *own[1:]]
        self.assertIsNone(self.cut(moved)["made"])
        self.assertIsNone(self.cut(own[:-1])["made"])

    def test_a_scan_that_frames_were_added_to_may_hold_windows_set_by_hand(self):
        own = [list(map(int, w)) for w in self.scan.windows]
        self.about(own, kept=True)
        self.assertIsNone(self.cut(own)["made"])

    def test_auto_crop_is_known_by_its_trim_after_the_editor_is_started_again(self):
        for trim in (1, 0, 5):
            self.scan.auto_cut(trim)
            self.scan = self.open()
            self.assertEqual(self.scan.cut_info()["made"], {"by": "auto", "trim": trim})
        w = [list(x) for x in self.scan.windows]
        w[0][1] -= 3
        self.scan.put_cut(w)
        self.scan = self.open()
        self.assertIsNone(self.scan.cut_info()["made"])

    def test_the_page_offers_the_trims_the_server_knows_and_says_when_none_was_applied(self):
        options = re.findall(r'<option value="(\d*)"', re.search(r'<select id="cut-trim".*?</select>', text("index.html")).group(0))
        self.assertEqual(options, ["", *map(str, openscan.TRIMS)])
        js = text("cut.js")
        self.assertIn("if (c.made || marked) c.custom = false;", js)
        self.assertNotIn('$("cut-trim").value = pref(', js)  # the choice of before is not what this scan has


class Outline(bed.Bed):
    def test_no_line_lies_on_what_was_replaced_and_every_place_has_one(self):
        rng, shape = np.random.default_rng(3), (700, 900)
        mask = np.zeros(shape, bool)
        for x, y, r in zip(rng.integers(0, 900, 60), rng.integers(0, 700, 60), rng.integers(1, 9, 60)):
            mask[max(0, y - r):y + r, max(0, x - r):x + r] = True
        rows, cols = np.nonzero(mask)
        counts = []
        for gap in dust.OUTLINES:
            lines = dust.outline(rows, cols, shape, gap)
            counts.append(len(lines))
            drawn = Image.new("L", shape[::-1])
            for c in lines:
                points = list(zip(c[::2], c[1::2]))
                ImageDraw.Draw(drawn).line(points + points[:1], fill=255, width=1)
            self.assertTrue(lines)
            on = np.asarray(drawn) > 0
            self.assertFalse((dust.grow(mask, max(0, gap // 2 - 1)) & on).any(), gap)
        self.assertEqual(counts, sorted(counts, reverse=True))  # further off, more places share a line

    def test_the_page_gets_the_lines_of_the_picture_it_shows(self):
        def ask(name):
            h = bed.Handler()
            dust.route(h, "GET", ["outline", name], self.scan)
            return h.sent
        m = self.marks
        m.put(1, {"marks": [bed.MARK, bed.FAR]})
        self.assertEqual(ask("1.4.json")[0], 404)
        m.repair(1)
        code, got = ask("1.4.json")
        self.assertEqual((code, len(got["lines"])), (200, 2))
        json.dumps(got)
        self.assertEqual([ask(n)[0] for n in ("1.5.json", "1.json", "1.x.json", "2.4.json")], [404] * 4)
        m.put(1, {"marks": [bed.MARK]})
        self.assertEqual(len(ask("1.4.json")[1]["lines"]), 2)  # the picture shown is still that of both
        self.export()  # makes the patch of the one mark: no longer that of the picture
        self.assertEqual(ask("1.4.json")[0], 404)

    def test_the_page_draws_them_in_check_and_can_leave_them_out(self):
        page = text("dust.html")
        self.assertIn("if ((mode == 'check' || look) && repaired && lined && !inIr) outline();", page)
        self.assertIn("let lined = true", page)
        self.assertEqual([int(v) for v in re.search(r"GAPS = \[(.*?)\]", page).group(1).split(",")], list(dust.OUTLINES))


class Signs(bed.Bed):
    """Which frames are repaired, on their small pictures: by the very question "Repair all" asks."""

    def states(self):
        h = bed.Handler()
        dust.route(h, "GET", ["states"], self.scan)
        info = bed.Handler()
        dust.route(info, "GET", ["info"], self.scan)
        self.assertEqual(h.sent[1]["states"], info.sent[1]["states"])
        passed = [n for n, s in h.sent[1]["states"].items() if s == "current"]
        self.assertEqual(passed, [n for n in range(1, self.marks.count + 1) if self.marks.is_current(n)])
        return [h.sent[1]["states"][n] for n in (1, 2, 3)]

    def test_three_states_through_repair_marks_settings_and_opening_again(self):
        m = self.marks
        self.assertEqual(self.states(), [None] * 3)
        for n in (1, 2):
            m.put(n, {"marks": [bed.MARK, bed.FAR]})
        self.assertEqual(self.states(), [None] * 3)
        for n in (1, 2):
            m.repair(n)
        self.assertEqual(self.states(), ["current", "current", None])
        m.put(1, {"marks": [bed.MARK]})
        self.assertEqual(self.states(), ["changed", "current", None])
        m.put(1, {"marks": [bed.MARK, bed.FAR]})  # undone: what was repaired is what is marked
        self.assertEqual(self.states(), ["current", "current", None])
        was = self.scan.settings(2)
        self.scan.put_settings(2, {**was, "brightness": 7})
        self.assertEqual(self.states(), ["current", "changed", None])
        self.scan = self.open()
        self.assertEqual(self.states(), ["current", "changed", None])
        dust._open = None  # and after the editor was started again
        self.scan = self.open()
        self.assertEqual(self.states(), ["current", "changed", None])
        self.marks.put(1, {"marks": []})
        self.assertEqual(self.states(), [None, "changed", None])

    def test_after_a_stop_the_frame_it_was_at_says_what_it_said_before(self):
        m = self.marks
        for n in (1, 2, 3):
            m.put(n, {"marks": [bed.MARK]})
        m.repair(2)
        m.put(2, {"marks": [bed.MARK, bed.FAR]})
        calls = [0]

        def fill(tile, hidden):
            calls[0] += 1
            if calls[0] == 2:
                m.stop()
            return self.fill(tile, hidden)
        m.fill = fill
        m.job.update({"running": True, "stopping": False, "batch": dict(dust.BATCH)})
        m._run("repair", 0)
        self.assertTrue(m.job["stopped"])
        self.assertEqual(self.states(), ["current", "changed", None])

    def test_the_words_are_on_the_cards_of_the_three_windows(self):
        page, js = text("dust.html"), text("repaired.js")
        for word in ("✓ Repaired", "↻ Repair again"):
            self.assertIn(word, page)
            self.assertIn(word, js)
        self.assertIn("Not repaired", page)
        self.assertIn('src="repaired.js"', text("index.html"))

    @unittest.skipUnless(shutil.which("node"), "no node to read the scripts with")
    def test_the_scripts_changed_here_can_be_read(self):
        """A name declared twice leaves a page without any script, and no test of its words sees it."""
        with tempfile.TemporaryDirectory() as t:
            inside = Path(t) / "dust.mjs"
            inside.write_text(re.search(r'<script type="module">(.*?)</script>', text("dust.html"), re.S).group(1), encoding="utf-8")
            for name in ("cut.js", "settings.js", "repaired.js"):
                (Path(t) / name.replace(".js", ".mjs")).write_text(text(name), encoding="utf-8")
            for path in Path(t).glob("*.mjs"):
                got = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(got.returncode, 0, got.stderr)


if __name__ == "__main__":
    unittest.main()
