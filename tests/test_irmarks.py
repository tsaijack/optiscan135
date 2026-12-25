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
from optiscan.picture import infrared, irmarks  # noqa: E402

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
            m.put(1, {"marks": got["marks"], "redone": True})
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


@unittest.skipUnless(irmarks.usable(3600, WIDTH), "needs cv2")
class TheSameBits(unittest.TestCase):
    """The quicker ways of 2026-12-25 against the plain ones, which are written out here or are those of infrared.py."""

    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(11)
        t = rng.normal(1, 0.02, (1009, 1203)).astype(np.float32)
        for y, x, r, share in zip(rng.integers(0, 1009, 300), rng.integers(0, 1203, 300), rng.integers(1, 7, 300), rng.uniform(0.2, 0.95, 300)):
            t[max(0, y - r):y + r, max(0, x - r):x + r // 2 + 1] *= np.float32(share)
        for k in range(900):  # a hair
            t[60 + k, 300 + int(80 * np.sin(k / 90)):][:3] *= np.float32(0.7)
        t[500:760, 700:900] *= np.float32(0.3)  # wider than the boxes
        inside = np.ones(t.shape, bool)
        inside[:, :41] = inside[:30] = inside[-7:, 500:] = inside[560:600, 760:800] = False
        cls.t, cls.inside = np.where(inside, t, np.float32(1)), inside
        cls.cv2 = irmarks._cv2()

    def same(self, a, b):
        self.assertEqual((a.dtype, a.shape), (b.dtype, b.shape))
        np.testing.assert_array_equal(a, b)

    def test_the_levels(self):
        for n in (31, 127):
            for a in (self.t, self.inside):
                self.same(irmarks._boxed(self.cv2, a, n), infrared._box(infrared._box(a, n, 0), n, 1))
        nowhere = np.zeros_like(self.inside)
        nowhere[:200] = True  # and film so dark that nothing beside it is clean
        for t, inside in ((self.t, self.inside), (np.where(nowhere, self.t, np.float32(1)), nowhere), (np.ones_like(self.t), ~nowhere)):
            self.same(irmarks._local_level(self.cv2, t, inside, 31, 127), infrared._local_level(t, inside))
        level = infrared._local_level(self.t, self.inside)
        self.same(irmarks._even(self.cv2, self.t, self.inside), np.where(self.inside, self.t / np.maximum(level, np.float32(1e-6)), np.float32(1)))

    def test_the_film(self):
        raw = np.where(self.inside, self.t * 40000, np.float32(800))
        area = irmarks._film_area(self.cv2, raw)
        self.same(area, infrared.film_area(raw))
        self.assertTrue(area[580, 780] and not area[580, 20])  # a hole is film
        for on in (area, self.inside, np.ones_like(area), np.zeros_like(area), np.zeros_like(area) | (np.arange(area.shape[1]) > 300)):
            self.same(irmarks._clear_level(raw, on), infrared.clear_level(raw, area=on))
        self.same(irmarks._around(self.cv2, raw, -300, 900, 700, 1300), raw[np.clip(np.arange(-300, 900), 0, 1008)][:, np.clip(np.arange(700, 1300), 0, 1202)])

    def test_what_is_darker_than_its_surroundings(self):
        a = np.log(np.maximum(self.t, 1e-3))
        a = self.cv2.GaussianBlur(a, (0, 0), 1.0) - self.cv2.GaussianBlur(a, (0, 0), 7.0)
        self.same(irmarks._spots(irmarks._darker(self.cv2, self.t), 0.06), np.clip(-a, 0.06, 0.6) - np.float32(0.06))

    def test_the_specks_and_the_bend(self):
        cv2, near, half = self.cv2, irmarks.NEAR, irmarks.HALF
        other = np.roll(self.t, (3, -2), (0, 1))
        a, b = (irmarks._spots(irmarks._darker(cv2, v), least) for v, least in ((other, 0.06), (self.t, 0.03)))
        _, _, about, middle = cv2.connectedComponentsWithStats((b > 0.02).astype(np.uint8), connectivity=8)
        big = np.flatnonzero((about[:, 4] >= 6) & (about[:, 2] < 60) & (about[:, 3] < 60))
        big = big[big > 0]
        found = []
        for x, y in middle[big[np.argsort(-about[big, 4], kind="stable")]]:
            x, y, r = int(round(x)), int(round(y)), half + near
            if not (r + 1 <= y < b.shape[0] - r - 1 and r + 1 <= x < b.shape[1] - r - 1):
                continue
            m = cv2.matchTemplate(a[y - r:y + r + 1, x - r:x + r + 1], b[y - half:y + half + 1, x - half:x + half + 1], cv2.TM_CCOEFF_NORMED)
            i, j = np.unravel_index(int(m.argmax()), m.shape)
            if not np.isfinite(m[i, j]) or m[i, j] < 0.7 or not (0 < i < 2 * near and 0 < j < 2 * near):
                continue

            def top(p, q, n):
                return 0.5 * (p - n) / (p - 2 * q + n) if p - 2 * q + n else 0.0
            found.append((y, x, i - near + top(m[i - 1, j], m[i, j], m[i + 1, j]), j - near + top(m[i, j - 1], m[i, j], m[i, j + 1]), m[i, j]))
        found = np.array(found, np.float64)
        self.assertGreater(len(found), 60)
        self.same(irmarks.specks(self.t, irmarks._darker(cv2, other)), found)

        h, w = self.t.shape
        y, u, off = found[:, 0], found[:, 1] / (w / 2) - 1, -found[:, 2:4]
        plane, at, trust = np.column_stack([np.ones(len(y)), u]), np.arange(0, h + 15, 15.0), np.ones(len(y))
        for _ in range(4):
            slow, fast = np.zeros((len(at), 2, 2)), np.zeros((len(at), 2))
            for k, l in enumerate(at):
                v = trust * np.exp(-0.5 * ((y - l) / irmarks.WIDE) ** 2)
                slow[k] = np.linalg.solve((plane * v[:, None]).T @ plane + np.diag([0.3, 2.0]), (plane * v[:, None]).T @ off)
            here = np.stack([np.interp(y, at, slow[:, 0, c]) + u * np.interp(y, at, slow[:, 1, c]) for c in range(2)], 1)
            for k, l in enumerate(at):
                v = trust * np.exp(-0.5 * ((y - l) / irmarks.FINE) ** 2)
                fast[k] = (v[:, None] * (off - here)).sum(0) / (v.sum() + 0.3)
            here += np.stack([np.interp(y, at, fast[:, c]) for c in range(2)], 1)
            trust = 1 / (1 + (np.abs(off - here).max(1) / 1.5) ** 2)
        slow[:, 0] += fast
        self.same(irmarks.bend(found, (h, w)), np.stack([np.interp(np.arange(h), at, slow[:, p, c]) for p in range(2) for c in range(2)], 1).astype(np.float32))

    def test_the_places(self):
        places, depth = irmarks._places(self.cv2, self.t, 7.0, 3.0)
        held = 100 * (1 - self.t)
        lab = self.cv2.connectedComponents((held > 3.0).astype(np.uint8), connectivity=8)[1]
        inner = np.isin(lab, np.setdiff1d(lab[held >= 7.0], 0))
        count, lab = self.cv2.connectedComponents(self.cv2.dilate(inner.astype(np.uint8), np.ones((3, 3), np.uint8)), connectivity=8)
        plain, deep = [], np.zeros(self.t.shape, np.uint16)
        for number in range(1, count):
            (y, x), had = np.nonzero(lab == number), len(plain)
            infrared._brush(x.astype(np.float64), y.astype(np.float64), 3.0, 3, plain)
            d = round(float(held[y, x].max()), 1)
            deep[(lab == number) & inner] = round(10 * d)
            for s in plain[had:]:
                s["d"] = d
        self.assertGreater(len({len(s["points"]) for s in places}), 1)  # specks and hairs
        self.assertEqual(repr(places), repr(plain))
        self.same(depth, deep)
        self.assertEqual(irmarks._places(self.cv2, np.ones((40, 50), np.float32), 7.0, 3.0)[0], [])


if __name__ == "__main__":
    unittest.main()
