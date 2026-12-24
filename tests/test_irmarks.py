"""The infrared laid on the colour picture and judged by its own noise (optiscan/picture/irmarks.py). Local addition."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import dust  # noqa: E402
from optiscan import frames  # noqa: E402
from optiscan.picture import irmarks  # noqa: E402

WIDTH = 5184
WINDOW = (150, 1550, 800, 2300)
SHIFT = frames.shift(3600)


def film(off=(0, 0), noise=0.01, specks=60, seed=5, extra=()):
    """A pass and its infrared with `specks` in both, the infrared's `off` (lines, pixels) from the colour's: (data, ir, places)."""
    rng = np.random.default_rng(seed)
    lines = 1750
    data = np.full((lines, WIDTH, 3), 20000, np.float32)
    ir = np.full((lines, WIDTH), 48000, np.float32)
    at = np.column_stack([rng.integers(WINDOW[0] + 30, WINDOW[1] - 30, specks), rng.integers(WINDOW[2] + 30, WINDOW[3] - 30, specks)])
    for y, x in at:
        for c, s in enumerate(SHIFT):
            data[y + s - 2:y + s + 3, x - 2:x + 3, c] *= 0.6
        ir[y + off[0] - 2:y + off[0] + 3, x + off[1] - 2:x + off[1] + 3] *= 0.6
    for y, x, share in extra:  # seen by the infrared only
        ir[y + off[0] - 2:y + off[0] + 3, x + off[1] - 2:x + off[1] + 3] *= share
    part = slice(WINDOW[2] - 150, WINDOW[3] + 150)  # noise where it is read
    wide = part.stop - part.start
    data[:, part] *= rng.normal(1, 0.01, (lines, wide, 1)).astype(np.float32)
    ir[:, part] *= rng.normal(1, noise, (lines, wide)).astype(np.float32)
    return data.astype("<u2"), ir.astype("<u2"), at


@unittest.skipUnless(irmarks.usable(3600, WIDTH), "needs cv2")
class Look(unittest.TestCase):
    def test_an_infrared_that_lies_off_is_laid_on_the_colour_and_the_specks_are_found_there(self):
        data, ir, at = film(off=(19, -7), noise=0.019)
        got = irmarks.look(data, ir, WINDOW, 3600, SHIFT)
        self.assertAlmostEqual(got["place"]["dy"][0], 19, delta=0.7)
        self.assertAlmostEqual(got["place"]["dx"][0], -7, delta=0.7)
        found = np.array([s["points"][0] for s in got["places"] if s["d"] >= got["level"]])
        for y, x in at:
            self.assertLess(np.hypot(found[:, 0] - (x - WINDOW[2]), found[:, 1] - (y - WINDOW[0])).min(), 3)
        self.assertLess(len(found), len(at) * 1.1)  # and hardly anything else, at 1.9 % of noise

    def test_an_infrared_that_wanders_further_than_the_specks_are_looked_for_is_followed(self):
        """Local addition (2026-12-24): 11 lines at the end of the frame, as after a swing. One look finds those that lie within
        NEAR, and leaves the rest beside the dust."""
        data, ir, at = film(specks=260)
        y = np.arange(len(ir))
        late = np.rint(np.interp(y, (0, 900, 1300, len(ir)), (0, 0, 11, 11))).astype(int)
        ir = ir[np.clip(y - late, 0, None)]
        beside = {}
        for again in (0, irmarks.AGAIN):
            with mock.patch.object(irmarks, "AGAIN", again):
                got = irmarks.look(data, ir, WINDOW, 3600, SHIFT)
            found = np.array([s["points"][0] for s in got["places"] if s["d"] >= got["level"]])
            off = [np.hypot(found[:, 0] - (x - WINDOW[2]), found[:, 1] - (y - WINDOW[0])).min() for y, x in at if y > 1000]
            beside[again] = np.mean(np.array(off) > 3)
        self.assertGreater(beside[0], 0.5)
        self.assertLess(beside[irmarks.AGAIN], 0.2)

    def test_noise_alone_gives_no_place_to_lie_and_next_to_no_marks(self):
        data, ir, _ = film(specks=0, noise=0.019)
        got = irmarks.look(data, ir, WINDOW, 3600, SHIFT)
        self.assertIsNone(got["place"])
        self.assertLess(sum(s["d"] >= got["level"] for s in got["places"]), 3)

    def test_d_says_how_dark_a_place_is(self):
        data, ir, _ = film(noise=0.004, extra=((400, 1000, 0.85), (900, 1500, 0.3)))
        got = irmarks.look(data, ir, WINDOW, 3600, SHIFT)

        def d(y, x):
            return min(got["places"], key=lambda s: np.hypot(s["points"][0][0] - (x - 800), s["points"][0][1] - (y - 150)))["d"]
        self.assertLess(d(400, 1000), d(900, 1500))
        self.assertGreater(d(900, 1500), 40)


@unittest.skipUnless(irmarks.usable(3600, WIDTH), "needs cv2")
def read(m, n=1):
    """"Read this frame" pressed, and what the page has then; "infrared": how many marks were put in."""
    put = m.infrared_once(n)
    return {**m.kept(n), **({} if put is None else {"infrared": put})}


class InTheRecord(unittest.TestCase):
    class Scan:
        def __init__(self, folder):
            self.dir, self.windows, self.dpi, self.width, self.mirror, self.labels = folder, [WINDOW], 3600, WIDTH, True, [2]

        def settings(self, n):
            return {"rotation": 0}

        def look(self, s):
            return s

        def frame_key(self, n, s):
            return "key"

        def final_size(self, n, rotation):
            return (WINDOW[1] - WINDOW[0], WINDOW[3] - WINDOW[2])

        def with_pass(self, work):
            raw = np.fromfile(self.dir / "pass.raw", "<u2").reshape(-1, WIDTH, 3)
            return work(None, raw)

    def marks(self, t):
        folder = Path(t) / "scan"
        folder.mkdir()
        data, ir, at = film(off=(12, 3))
        data.tofile(folder / "pass.raw")
        ir.tofile(folder / "infrared.raw")
        return dust.Marks(self.Scan(folder)), at

    def test_marks_of_before_that_nobody_touched_are_found_anew_and_touched_ones_stay(self):
        with tempfile.TemporaryDirectory() as t:
            m, at = self.marks(t)
            now = m.geometry(1)
            old = [{"kind": "dust", "r": 5, "points": [[k, k]], "ir": True} for k in range(1, 5)]
            m.data["frames"]["1"] = {**now, "marks": old[:3], "infrared": {"places": 4, "window": now["window"]}}
            self.assertEqual(len(read(m)["marks"]), 3)  # one was rubbed out: the person's now
            m.data["frames"]["1"]["marks"] = old
            got = read(m)
            self.assertGreaterEqual(len(got["marks"]), len(at) - 3)  # specks that touch are one
            self.assertTrue(all("d" in k for k in got["marks"]))
            self.assertNotIn("infrared", read(m))  # and only once
            self.assertFalse(read(m)["infrared_old"])
            m.data["frames"]["1"]["infrared_version"] = irmarks.VERSION - 1  # found by the version before: anew as well
            self.assertTrue(m.infrared_old(1))
            self.assertIn("infrared", read(m))
            m.data["frames"]["1"].update({"infrared_version": irmarks.VERSION - 1, "repaired": {"frame": "x"}})
            self.assertNotIn("infrared", read(m))  # but not under a repair: the page says to press Redo
            self.assertTrue(read(m)["infrared_old"])
            m.put(1, {"marks": got["marks"], "anew": True})
            self.assertFalse(read(m)["infrared_old"])

    def test_the_picture_and_the_marks_lie_as_the_frame_does(self):
        with tempfile.TemporaryDirectory() as t:
            m, _ = self.marks(t)
            look = m.infrared_look(1)
            from PIL import Image
            with Image.open(m.out / "infrared-1.jpg") as picture:
                self.assertEqual(picture.size, tuple(m.geometry(1)["size"]))
                grey = np.asarray(picture)
            dark = [grey[int(k["points"][0][1]), int(k["points"][0][0])] for k in look["marks"] if k["d"] > 20 and len(k["points"]) == 1]
            self.assertGreater(len(dark), 40)
            self.assertLess(np.median(dark), np.median(grey) - 80)

    def test_the_level_the_person_sets_is_kept_and_used_by_redo(self):
        with tempfile.TemporaryDirectory() as t:
            m, _ = self.marks(t)
            first = read(m)
            self.assertIsNone(first["infrared_level"])
            m.put(1, {"marks": first["marks"][:2], "level": 90})
            again = json.loads(json.dumps(read(m)))
            self.assertEqual((len(again["marks"]), again["infrared_level"]), (2, 90.0))
            self.assertEqual(again["marks"][0]["d"], first["marks"][0]["d"])
            self.assertEqual(m.infrared_found(1), [])
            m.put(1, {"marks": [], "level": None})
            self.assertIsNone(read(m)["infrared_level"])

    def test_the_repair_takes_the_pixels_of_the_infrared_and_only_under_the_marks_that_are_left(self):
        with tempfile.TemporaryDirectory() as t:
            m, _ = self.marks(t)
            marks = read(m)["marks"]
            whole = m.infrared_mask(1)
            self.assertEqual(whole.shape, (WINDOW[3] - WINDOW[2], WINDOW[1] - WINDOW[0]))
            first = m.patch_key(1, m.settings(1))[1]
            for k in marks:
                x, y = k["points"][0]
                self.assertTrue(whole[int(y), int(x)])
            gone = next(k for k in marks if all(k is o or np.hypot(k["points"][0][0] - o["points"][0][0], k["points"][0][1] - o["points"][0][1]) > 60 for o in marks))
            m.put(1, {"marks": [k for k in marks if k is not gone]})
            x, y = (int(v) for v in gone["points"][0])
            self.assertFalse(m.infrared_mask(1)[y - 8:y + 9, x - 8:x + 9].any())
            m.put(1, {"marks": marks, "grow": 0})
            self.assertLess(m.infrared_mask(1).sum(), whole.sum() / 2)
            self.assertNotEqual(m.patch_key(1, m.settings(1))[1], first)  # another repair
            m.put(1, {"marks": marks, "grow": None})
            self.assertEqual(m.patch_key(1, m.settings(1))[1], first)
            m.put(1, {"marks": [{"kind": "dust", "r": 4, "points": [[50, 50]]}]})
            self.assertIsNone(m.infrared_mask(1))  # marks of the hand are repaired as ever
            self.assertEqual(m.infrared_way(1), [])

    def test_a_new_cut_takes_the_marks_along_as_the_person_left_them(self):
        """Upstream carries the marks to the new cut (dust.Marks.follow); what our reading keeps with them goes along too."""
        with tempfile.TemporaryDirectory() as t:
            m, _ = self.marks(t)
            first = read(m)["marks"]
            left = [k for k in first if k["points"][0][0] > 200 and k["points"][0][0] < 1200][:20]
            m.put(1, {"marks": left, "level": 11, "grow": 7})  # the others are rubbed out
            scan = self.Scan(m.dir)
            scan.windows = [(WINDOW[0] + 50, WINDOW[1] - 50, *WINDOW[2:])]
            with mock.patch.object(dust.Marks, "infrared_found", side_effect=AssertionError("looked again")):
                m = dust.Marks(scan)
                got = read(m)
            self.assertEqual((len(got["marks"]), got["infrared_level"], got["infrared_grow"], got["infrared_old"], got["infrared_read"]), (20, 11.0, 7, False, True))
            self.assertAlmostEqual(got["marks"][0]["points"][0][0], left[0]["points"][0][0] - 50, delta=0.2)
            self.assertGreater(m.infrared_mask(1).sum(), 20 * 25)
            m.put(1, {"marks": got["marks"], "level": 12})
            self.assertEqual(m.kept(1)["infrared_level"], 12.0)
            m.infrared_unread([1])  # the picture was moved under them (strips.py): nothing counts as read, and the old marks go
            self.assertFalse(m.kept(1)["infrared_read"])
            again = read(m)
            self.assertGreater(len(again["marks"]), 30)
            self.assertEqual((again["infrared_level"], again["infrared_grow"]), (12.0, 7))

    def test_marks_of_an_earlier_way_of_looking_are_still_told_apart_after_a_new_cut(self):
        with tempfile.TemporaryDirectory() as t:
            m, _ = self.marks(t)
            read(m)
            m.entry(1)["infrared_version"] = irmarks.VERSION - 1
            scan = self.Scan(m.dir)
            scan.windows = [(WINDOW[0] - 20, WINDOW[1] + 20, *WINDOW[2:])]
            m = dust.Marks(scan, m)
            self.assertTrue(m.kept(1)["infrared_old"])
            read(m)  # all of them anew, not only those of the new ends
            self.assertFalse(m.kept(1)["infrared_old"])
            self.assertTrue(all("d" in k for k in m.kept(1)["marks"]))

    def test_what_the_patch_holds_is_what_the_mask_says(self):
        with tempfile.TemporaryDirectory() as t:
            m, _ = self.marks(t)
            read(m)
            m.fill = lambda tile, hidden: np.where(hidden[..., None], 0.5, tile)
            words = np.full((WINDOW[3] - WINDOW[2], WINDOW[1] - WINDOW[0], 3), 30000, "<u2")
            patch = m.patch(1, m.settings(1), lambda: words)
            mask = np.zeros(words.shape[:2], bool)
            mask[patch["rows"], patch["cols"]] = True
            np.testing.assert_array_equal(mask, m.infrared_mask(1))
            self.assertIsNotNone(m.kept_patch(1, m.settings(1)))


@unittest.skipUnless(irmarks.usable(3600, WIDTH), "needs cv2")
class Uneven(unittest.TestCase):
    def test_a_motor_that_runs_to_and_fro_is_followed_line_by_line(self):
        rng = np.random.default_rng(2)
        size = (3000, 1500)
        y, x = rng.uniform(0, size[0], 200), rng.uniform(0, size[1], 200)
        off = 4 * np.sin(2 * np.pi * y / 800)
        found = np.column_stack([y, x, off, np.zeros(200), np.ones(200)])
        found[::20, 2] = 7  # some that were taken for another
        got = irmarks.bend(found, size)
        lines = np.arange(200, 2800)
        self.assertLess(np.abs(got[lines, 0] + 4 * np.sin(2 * np.pi * lines / 800)).mean(), 0.7)
        self.assertLess(np.abs(got[lines, 1]).max(), 0.3)
        self.assertIsNone(irmarks.bend(found[:5], size))


if __name__ == "__main__":
    unittest.main()
