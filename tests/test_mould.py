"""Mould threads lifted instead of painted over (optiscan/mould.py, app/mouldwork.py, the switch of the Dust page). Local addition
(Film-scanner, 2026-12-25), not upstream. On a made-up piece of film at 3600 dpi with threads and specks in the colours and the infrared."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dust  # noqa: E402
import mouldwork  # noqa: E402
import openscan  # noqa: E402
import rollfolder  # noqa: E402
import test_dustexport as bed  # noqa: E402
import test_irmarks as made  # noqa: E402
from optiscan import frames, mould  # noqa: E402
from optiscan.picture import develop, irmarks  # noqa: E402

POWER = 1.3  # what the threads do to the colours against the infrared
HAND = {"kind": "dust", "r": 6.0, "points": [[700.0, 700.0]]}
_film = None


def threads(shape, count, seed=3):
    """The infrared the threads leave (log, 0: clean): curved lines some three pixels wide that hold back 7 to 20 %."""
    import cv2
    rng, out = np.random.default_rng(seed), np.zeros(shape, np.float32)
    for _ in range(count):
        y, x, a = rng.uniform(40, shape[0] - 40), rng.uniform(40, shape[1] - 40), rng.uniform(0, 2 * np.pi)
        points = []
        for _ in range(40):
            points.append((x, y))
            a += rng.normal(0, 0.12)
            x, y = x + 6 * np.cos(a), y + 6 * np.sin(a)
        one = np.zeros(shape, np.float32)
        cv2.polylines(one, [np.round(np.array(points) * 16).astype(np.int32)], False, 1.0, 2, cv2.LINE_AA, 4)
        out = np.maximum(out, one * rng.uniform(0.10, 0.28))
    return -cv2.GaussianBlur(out, (0, 0), 0.8)


def film():
    """(the pass, the infrared, the pass without its threads, the threads), made once."""
    global _film
    if _film is None:
        data, ir, _ = made.film(noise=0.006, specks=60)
        l0, l1, p0, p1 = made.WINDOW
        wave = np.exp(0.25 * np.sin(np.arange(p0, p1) / 90))[None, :, None]
        clean = data.astype(np.float32)
        clean[:, p0:p1] *= wave
        thread, dirty, seen = threads((l1 - l0, p1 - p0), 150), clean.copy(), ir.astype(np.float32)
        for c, d in enumerate(made.SHIFT):
            dirty[l0 + d:l1 + d, p0:p1, c] *= np.exp(POWER * thread)
        seen[l0:l1, p0:p1] *= np.exp(thread)
        _film = tuple(np.round(a).astype("<u2") for a in (dirty, seen, clean)) + (thread,)
    return _film


def window(data):
    l0, l1, p0, p1 = made.WINDOW
    return np.stack([data[l0 + d:l1 + d, p0:p1, c] for c, d in enumerate(made.SHIFT)], -1)


@unittest.skipUnless(mould.usable() and irmarks.usable(3600, made.WIDTH), "needs cv2")
class Lifting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data, ir, clean, cls.thread = film()
        cls.look = irmarks.look(data, ir, made.WINDOW, 3600, made.SHIFT, )
        cls.look["sharp"], cls.even = mould.seen(data, ir, made.WINDOW, 3600, made.SHIFT, cls.look["place"])
        cls.dirty, cls.clean = window(data), window(clean)
        cls.k = mould.strength(cls.dirty, cls.look["sharp"])
        cls.lift, cls.paint = mould.find(cls.dirty, cls.look["sharp"], cls.look["picture"], cls.k)

    def test_laid_again_the_infrared_is_what_it_was_when_it_was_read(self):
        np.testing.assert_allclose(self.even, self.look["picture"], atol=1e-4)

    def test_the_bend_is_taken_over_or_looked_for_and_both_are_the_same(self):
        self.assertIsNotNone(self.look["bent"])
        data, ir, _, _ = film()
        with mock.patch.object(irmarks, "specks", side_effect=AssertionError("looked for again")):
            got = mould.seen(data, ir, made.WINDOW, 3600, made.SHIFT, self.look["place"], self.look["bent"])
            mould.seen(data, ir, made.WINDOW, 3600, made.SHIFT, self.look["place"], np.zeros((0, 4), np.float32))  # there is none
        for a, b in zip(got, (self.look["sharp"], self.even)):
            np.testing.assert_array_equal(a, b)

    def test_the_strength_is_measured(self):
        self.assertAlmostEqual(self.k, POWER, delta=0.2)

    def test_the_threads_go_and_what_was_under_them_is_there(self):
        on = (self.thread < -0.08) & ~self.paint
        self.assertGreater(on.sum(), 5000)

        def off(a):
            return np.log(a.astype(np.float32) / self.clean).mean(-1)[on].mean()
        before, after = off(self.dirty), off(mould.restored(self.dirty, self.lift, 1.0))
        self.assertLess(before, -0.12)
        self.assertLess(abs(after), 0.2 * abs(before))
        self.assertLess(off(mould.restored(self.dirty, self.lift, 0.5)), 0.7 * after + 0.3 * before)

    def test_the_specks_are_for_the_model_and_the_threads_are_not(self):
        self.assertLess(self.paint[(self.thread < -0.05)].mean(), 0.25)
        _, _, at = made.film(noise=0.006, specks=60)
        found = [self.paint[y - made.WINDOW[0] - 1:y - made.WINDOW[0] + 2, x - made.WINDOW[2] - 1:x - made.WINDOW[2] + 2].all() for y, x in at]
        self.assertGreater(np.mean(found), 0.9)

    def test_clean_film_is_left_and_has_no_strength(self):
        import cv2
        far = cv2.dilate((self.thread < -0.005).astype(np.uint8), np.ones((21, 21))) == 0
        far &= cv2.dilate(self.paint.astype(np.uint8), np.ones((21, 21))) == 0
        self.assertLess(self.lift[far].mean(), 0.002)
        rng = np.random.default_rng(1)
        t = rng.normal(1, 0.006, self.thread.shape).astype(np.float32)
        self.assertIsNone(mould.strength(self.clean, t))


@unittest.skipUnless(mould.usable() and irmarks.usable(3600, made.WIDTH), "needs cv2")
class InTheRepair(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.folder = Path(cls.tmp.name) / "scans" / "film"
        cls.folder.mkdir(parents=True)
        data, ir, _, _ = film()
        data.tofile(cls.folder / "pass.raw")
        ir.tofile(cls.folder / "infrared.raw")
        (cls.folder / "scan.json").write_text(json.dumps({"dpi": 3600, "exposure": 1, "mirror": False, "sensor_speed": 1, "model": "135i"}))
        (cls.folder / "cut.json").write_text(json.dumps({"windows": [list(made.WINDOW)]}))
        for target, name, value in ((dust, "_open", None), (openscan, "AUTO_TURN", False), (openscan, "BACKGROUND", False),
                                    (dust, "lama", mock.Mock(side_effect=AssertionError("the model was asked for")))):
            p = mock.patch.object(target, name, value)
            p.start()
            cls.addClassCleanup(p.stop)
        cls.scan = openscan.Scan(cls.folder, False)
        cls.scan.load()
        assert cls.scan.error is None, cls.scan.error
        cls.m = dust.marks_of(cls.scan)
        cls.m.fill = lambda tile, hidden: np.where(hidden[..., None], np.float32(0.2), tile)
        cls.found = mouldwork.look(cls.m, 1)
        cls.base = cls.m.words(1).copy()

    def setUp(self):
        self.scan.edits.clear()
        self.scan.mirror = False
        self.m.data["frames"].clear()
        for p in self.m.out.glob("patch-*"):
            p.unlink()

    def put(self, on=True, strength=100, spared=(), marks=(HAND,)):
        self.m.put(1, {"marks": list(marks), "mould": {"on": on, "strength": strength}, "spared": list(spared)})

    def patch(self):
        return self.m.patch(1, self.m.settings(1), lambda: self.m.words(1))

    def repaired(self):
        out, p = self.base.copy(), self.patch()
        out[p["rows"], p["cols"]] = p["words"]
        with np.load(self.m.out / "patch-1.npz") as kept:
            painted = np.zeros(out.shape[:2], bool)
            painted[kept["rows"], kept["cols"]] = kept["painted"] if "painted" in kept else True
        return out, painted

    def test_with_the_switch_off_nothing_is_other_than_it_was(self):
        self.m.put(1, {"marks": [HAND]})
        key, of = self.m.patch_key(1, self.m.settings(1)), rollfolder.key(self.scan, 1)
        self.put(on=False)
        self.assertNotIn("mould", self.m.entry(1))  # a switch nobody touched is not written
        self.assertNotIn("spared", self.m.entry(1))
        self.assertEqual((self.m.patch_key(1, self.m.settings(1)), rollfolder.key(self.scan, 1)), (key, of))
        self.assertEqual(self.m.infrared_way(1), [])
        self.patch()
        with np.load(self.m.out / "patch-1.npz") as kept:
            self.assertNotIn("painted", kept)

    def test_a_frame_repaired_before_stays_so_until_the_switch_is_moved(self):
        self.m.put(1, {"marks": [HAND]})
        self.m.repair(1)
        states = [self.m.repair_state(1)]
        for how in ({"on": False}, {}, {"strength": 60}):
            self.put(**how)
            states.append(self.m.repair_state(1))
        self.m.repair(1)
        states.append(self.m.repair_state(1))
        self.put(strength=70)
        states.append(self.m.repair_state(1))
        self.put(on=False)
        states.append(self.m.repair_state(1))
        self.assertEqual(states, ["current", "current", "changed", "changed", "current", "changed", "changed"])

    def test_switched_on_and_off_again_it_is_still_repaired_also_with_a_mark_at_minus_zero(self):
        self.m.put(1, {"marks": [HAND]})
        self.m.entry(1)["marks"][0]["points"] = [[700.0, -0.0], [700.0, 9.0]]  # as the infrared finds one at the edge; the page sends it back as 0
        self.m.repair(1)
        for on, state in ((True, "changed"), (False, "current")):
            self.put(on, marks=[{**HAND, "points": [[700, 0], [700, 9]]}])
            self.assertEqual(self.m.repair_state(1), state)

    def test_nothing_of_it_is_in_the_key_a_developed_frame_is_kept_under(self):
        self.assertEqual(list((ROOT / "optiscan" / "picture").glob("*mould*")), [])  # most of that folder is in develop.code()
        for path in (ROOT / "optiscan" / "picture").glob("*.py"):
            self.assertNotIn("mould.py", path.read_text(encoding="utf-8"), path.name)

    def test_the_repair_lifts_the_threads_and_paints_the_rest(self):
        self.put()
        out, painted = self.repaired()
        paint = np.ascontiguousarray(mouldwork._turned(self.m, 1, self.found["paint"]))
        self.assertTrue(painted[paint].all())
        self.assertTrue(painted[700, 700] or not dust.defects(self.base.astype(np.float32) / 65535, [HAND])[700, 700])
        self.assertLess(painted.mean(), 0.1)
        lifted = np.ascontiguousarray(mouldwork._turned(self.m, 1, self.found["lift"])) * mouldwork.STEP
        thread = (lifted > 0.1) & ~painted
        self.assertGreater(thread.sum(), 3000)
        self.assertLess(out[thread].mean(), 0.97 * self.base[thread].mean())  # a thread is light in the positive
        np.testing.assert_array_equal(out[(lifted == 0) & ~painted], self.base[(lifted == 0) & ~painted])

    def test_the_export_lays_in_the_same(self):
        self.put()
        out, _ = self.repaired()
        words = self.base.copy()
        self.assertTrue(self.m.mend(1, self.m.settings(1), words, None, lambda: self.fail("made again")))
        np.testing.assert_array_equal(words, out)

    def test_strength_and_spared_places_make_another_repair(self):
        keys = set()
        for how in ({}, {"strength": 50}, {"spared": [{"r": 9, "points": [[500, 500]]}]}, {"spared": [{"r": 9, "points": [[500, 500]], "all": True}]}):
            self.put(**how)
            keys.add(self.m.patch_key(1, self.m.settings(1))[1])
        self.assertEqual(len(keys), 4)
        self.put(strength=0)
        out, painted = self.repaired()
        np.testing.assert_array_equal(out[~painted], self.base[~painted])

    def test_erased_once_nothing_is_painted_twice_nothing_is_changed(self):
        paint = np.ascontiguousarray(mouldwork._turned(self.m, 1, self.found["paint"]))
        ys, xs = np.nonzero(paint[100:-100, 100:-100])
        y, x = int(ys[0]) + 100, int(xs[0]) + 100
        yy, xx = np.mgrid[:paint.shape[0], :paint.shape[1]]
        here = np.hypot(yy - y, xx - x) < 25
        stroke = {"r": 30, "points": [[x + 0.5, y + 0.5]]}
        self.put(spared=[stroke])
        out, painted = self.repaired()
        self.assertFalse(painted[here].any())
        self.assertFalse(np.array_equal(out[here], self.base[here]))  # what light is given back stays given
        self.put(spared=[stroke, {**stroke, "all": True}])
        out, painted = self.repaired()
        np.testing.assert_array_equal(out[here], self.base[here])

    def test_a_mark_made_by_hand_is_painted_over_a_spared_place(self):
        yy, xx = np.mgrid[:self.base.shape[0], :self.base.shape[1]]
        ys, xs = np.nonzero(np.ascontiguousarray(mouldwork._turned(self.m, 1, self.found["paint"]))[200:-200, 200:-200])
        at = [float(xs[0]) + 200.5, float(ys[0]) + 200.5]
        self.put(marks=[{"kind": "dust", "r": 12, "points": [at]}], spared=[{"r": 40, "points": [at], "all": True}])
        _, painted = self.repaired()
        self.assertTrue(painted[np.hypot(yy - at[1], xx - at[0]) < 30].any())

    def test_too_few_threads_is_the_repair_as_ever(self):
        few = {**self.found, "strength": None, "lift": None, "paint": None}
        self.m.put(1, {"marks": [HAND]})
        self.patch()
        with np.load(self.m.out / "patch-1.npz") as kept:
            want = {k: kept[k] for k in ("rows", "cols", "words")}
        self.put()
        with mock.patch.object(mouldwork, "look", return_value=few), mock.patch.object(mouldwork, "kept", return_value=few):
            self.assertTrue(mouldwork.about(self.m, 1)["few"])
            got = self.patch()
            self.assertFalse(got["mould"])
        for k, v in want.items():
            np.testing.assert_array_equal(got[k], v)

    def test_too_few_threads_records_grow_not_mould_in_repaired(self):
        ir_mark = {"kind": "dust", "r": 5.0, "points": [[700.0, 700.0]], "ir": True, "d": 12.0}
        few = {**self.found, "strength": None, "lift": None, "paint": None}
        self.put(marks=[ir_mark])
        with mock.patch.object(mouldwork, "look", return_value=few), mock.patch.object(mouldwork, "kept", return_value=few):
            self.m.repair(1)
            repaired = self.m.entry(1)["repaired"]
            self.assertNotIn("mould", repaired)
            self.assertIn("grow", repaired)
            self.m.repair(1)  # cache hit path
            repaired_again = self.m.entry(1)["repaired"]
            self.assertNotIn("mould", repaired_again)
            self.assertIn("grow", repaired_again)

    def test_infrared_mask_skips_npz_when_no_ir_marks(self):
        self.put(marks=[HAND])
        with mock.patch.object(self.m, "infrared_look", side_effect=AssertionError("should not read infrared")):
            self.assertIsNone(self.m.infrared_mask(1))

    def test_corrupt_infrared_npz_returns_none_and_regenerates(self):
        path = self.m.out / "infrared-1.npz"
        was = path.read_bytes()
        self.addCleanup(path.write_bytes, was)
        path.write_bytes(b"not a zip")
        self.assertIsNone(self.m.infrared_bent(1))
        kept = self.m.infrared_look(1)
        self.assertIn("marks", kept)
        with np.load(path) as good:
            self.assertIn("depth", good)

    def test_places_only_interpolates_dead_sensor_columns_like_whole(self):
        s = self.m.settings(1)
        lift = mouldwork._share(self.found, 100, None)
        lifted_cols = np.flatnonzero((lift > 0.1).any(axis=0))
        bad_col = int(lifted_cols[len(lifted_cols) // 2])
        gains = np.ones((made.WIDTH, 3), np.float32)
        gains[made.WINDOW[2] + bad_col, 1] = np.nan
        old = self.scan.gains
        self.scan.gains = gains
        try:
            base = mouldwork._developed(self.m, 1, s, self.scan.with_pass(lambda _, d: mouldwork._colours(self.m, 1, d)), mouldwork._gains(self.m, 1))
            some = mouldwork._places_only(self.m, 1, s, lift, base)
            whole = mouldwork._whole(self.m, 1, s, lift)
        finally:
            self.scan.gains = old
        self.assertLess(np.abs(some.astype(int) - whole).max(), 80)

    def test_every_turn_and_side_lies_as_the_frame_does(self):
        rng = np.random.default_rng(0)
        l0, l1, p0, p1 = made.WINDOW
        a = rng.integers(0, 255, (l1 - l0, p1 - p0), dtype=np.uint8)
        for turn in (0, 90, 180, 270):
            for mirror in (False, True):
                with mock.patch.object(self.m, "geometry", return_value={"mirror": mirror, "rotation": turn}):
                    there = mouldwork._turned(self.m, 1, a)
                    np.testing.assert_array_equal(there, develop.orient(a.T, mirror, turn))
                    np.testing.assert_array_equal(mouldwork._back(self.m, 1, there), a)

    def test_the_quick_picture_is_the_part_of_the_repair_it_stands_for(self):
        import io
        from PIL import Image
        for turn in (0, 90):
            self.scan.edits["1"] = {"rotation": turn}
            self.put()
            words, _ = mouldwork.laid(self.m, 1, self.m.settings(1), self.m.words(1))
            part = np.asarray(Image.open(io.BytesIO(mouldwork.picture(self.m, 1, 100, 1, (240, 120, 640, 420))))).astype(int)
            self.assertEqual(part.shape, (300, 400, 3))
            self.assertLess(np.abs(part - (words[120:420, 240:640] >> 8).astype(int)).mean(), 4)
            small = Image.open(io.BytesIO(mouldwork.picture(self.m, 1, 50, 4, (0, 0, 9999, 9999))))
            self.assertEqual(small.size, tuple(v // 4 for v in self.m.geometry(1)["size"]))

    def test_only_the_lifted_pixels_are_developed_again_and_come_out_as_with_the_whole_frame(self):
        for turn in (0, 270):
            self.scan.edits["1"] = {"rotation": turn}
            s = self.m.settings(1)
            lift = mouldwork._share(self.found, 100, None)
            some, whole = mouldwork._places_only(self.m, 1, s, lift, self.m.words(1)), mouldwork._whole(self.m, 1, s, lift)
            self.assertLess(np.abs(some.astype(int) - whole).max(), 80)  # of 65535: the samples are not rounded in between
            clean = np.ascontiguousarray(mouldwork._turned(self.m, 1, lift, s)) == 0
            np.testing.assert_array_equal(some[clean], self.m.words(1)[clean])

    def test_the_spared_places_turn_with_the_frame(self):
        self.put(spared=[{"r": 9, "points": [[500, 300]]}])
        self.scan.edits["1"] = {"rotation": 90}
        self.m.fit(1)
        w = self.m.geometry(1)["size"][0]
        self.assertEqual(self.m.entry(1)["spared"][0]["points"], [[w - 300, 500]])
        self.assertEqual(self.m.kept(1)["mould"], {"on": True, "strength": 100, "by": "person"})

    def test_cut_anew_the_switch_and_the_spared_places_go_along(self):
        self.put(strength=80, spared=[{"r": 9, "points": [[500, 300]], "all": True}])
        old = self.scan.windows
        l0, l1, p0, p1 = made.WINDOW
        self.scan.windows = [(l0 + 100, l1, p0, p1)]
        try:
            self.m.rehome()
            e = self.m.entry(1)
            self.assertEqual((e["window"][0], e["mould"]), (l0 + 100, {"on": True, "strength": 80}))
            self.assertEqual(e["spared"], [{"r": 9, "all": True, "points": [[400, 300]]}])
        finally:
            self.scan.windows = old

    def test_use_for_all_leaves_what_was_set_and_what_was_not_read(self):
        self.put()
        with mock.patch.object(self.m, "count", 5), mock.patch.object(self.m, "infrared_read", lambda n, s=None: n != 4):
            self.m.data["frames"].update({"2": {"marks": []}, "3": {"mould": {"on": False, "strength": 70}}, "4": {"marks": []}})
            self.assertEqual(mouldwork.for_all(self.m, 1, True), [2])
            self.assertEqual(mouldwork.for_all(self.m, None, True), [])
            self.assertEqual(self.m.data["frames"]["2"]["mould"], {"on": True, "strength": 100, "roll": True})
            self.assertEqual(self.m.data["frames"]["3"]["mould"], {"on": False, "strength": 70})

    def test_switched_off_for_all_it_stays_off_when_the_frame_is_cut_long_again(self):
        w, h = self.m.geometry(1)["size"]
        old, (l0, l1, p0, p1) = self.scan.windows, made.WINDOW
        self.addCleanup(self.m.data.pop, "aside", None)
        for strength, short in ((100, (l0, l1 - (l1 - l0) // 4, p0, p1)), (100, (l0 + (l1 - l0) // 4, l1, p0, p1)), (70, (l0, l1 - (l1 - l0) // 4, p0, p1))):
            with self.subTest(strength=strength, short=short):
                self.m.data.pop("aside", None)
                self.put(strength=strength, marks=[{"kind": "dust", "r": 4, "points": [[x, y]]} for x in (20, w - 20) for y in (20, h - 20)])
                try:
                    self.scan.windows = [short]
                    self.m.rehome()
                    self.assertTrue(any(e.get("mould", {}).get("on") for e in self.m.data["aside"]))  # what lies outside waits, with the switch as it was
                    self.assertEqual(mouldwork.off_all(self.m, None), [1])
                finally:
                    self.scan.windows = old
                    self.m.rehome()
                self.assertEqual(len(self.m.entry(1)["marks"]), 4)
                self.assertFalse(mouldwork.on(self.m, 1))

    def test_the_requests_of_the_page(self):
        def ask(method, *parts, body=None):
            h = bed.Handler(body)
            dust.route(h, method, list(parts), self.scan)
            return h.sent
        self.put(on=False)
        kept = ask("GET", "marks", "1")[1]
        self.assertEqual((kept["mould_can"], kept["mould"], kept["spared"]), (True, {"on": False, "strength": 100, "by": "none"}, []))
        self.assertEqual(ask("GET", "mould", "1")[1], {"ready": True, "few": False, "measured": round(self.found["strength"], 2)})
        self.assertEqual(ask("GET", "mould-places", "1.png")[0], 200)
        self.assertEqual(ask("GET", "mould-picture", "1.100.2.0.0.400.400.jpg")[0], 200)
        self.assertEqual(ask("GET", "mould-picture", "1.100.jpg")[0], 404)
        h = bed.Handler()
        for sent, frames in (({"on": True, "every": False}, []), ({"on": True, "every": True}, [1])):  # another strip of the roll: its frame 1 too
            self.m.data["frames"]["1"].pop("mould", None)
            h.body = mock.Mock(side_effect=[sent, AssertionError("read twice: the real one would wait for ever")])
            with mock.patch.object(self.m, "infrared_read", lambda n, s=None: True):
                dust.route(h, "POST", ["mould-all", "1"], self.scan)
            self.assertEqual(h.sent, (200, {"frames": frames}))
        for name in ("bw", "positive"):  # silver is dark in infrared, and slides were not tried
            with mock.patch.object(type(self.scan), name, True):
                self.assertFalse(ask("GET", "marks", "1")[1]["mould_can"])
                self.assertEqual(ask("GET", "mould", "1")[0], 404)
        # unread count reported when turning on; force off switches off active frames
        with mock.patch.object(self.m, "count", 3), mock.patch.object(self.m, "infrared_read", lambda n, s=None: n != 3):
            self.m.data["frames"].update({"1": {"marks": []}, "2": {"mould": {"on": True, "strength": 80}}, "3": {"marks": []}})
            h = bed.Handler({"on": True, "every": False})
            dust.route(h, "POST", ["mould-all", "1"], self.scan)
            self.assertEqual(h.sent, (200, {"frames": [], "unread": 1}))
            h = bed.Handler({"on": False, "every": True, "force": True})
            dust.route(h, "POST", ["mould-all", "1"], self.scan)
            self.assertEqual(h.sent, (200, {"frames": [2]}))
            self.assertEqual(self.m.data["frames"]["2"]["mould"], {"on": False, "strength": 80, "roll": True})

    def test_switched_off_for_all_it_can_be_switched_on_for_all_again(self):
        self.put(on=False)
        with mock.patch.object(self.m, "count", 3), mock.patch.object(self.m, "infrared_read", lambda n, s=None: True):
            self.m.data["frames"].update({"1": {"marks": []}, "2": {"marks": []}, "3": {"mould": {"on": True, "strength": 70}}})
            self.assertEqual(mouldwork.for_all(self.m, None, True), [1, 2])
            self.assertEqual(mouldwork.off_all(self.m, None), [1, 2, 3])
            self.assertEqual([mouldwork.on(self.m, n) for n in (1, 2, 3)], [False] * 3)
            self.assertEqual(self.m.data["frames"]["3"]["mould"], {"on": False, "strength": 70, "roll": True})
            self.assertEqual(mouldwork.for_all(self.m, None, True), [1, 2, 3])  # it was the button for all that switched it off, not the person here
            self.assertEqual(mouldwork.setting(self.m, 3), {"on": True, "strength": 70})

    def test_an_infrared_read_before_its_bend_was_kept_still_counts(self):
        path = self.m.out / "infrared-1.npz"
        was = path.read_bytes()
        self.addCleanup(path.write_bytes, was)
        with np.load(path) as kept:
            self.assertEqual(kept["bent"].shape[1], 4)
            depth = kept["depth"]
        np.savez_compressed(path, depth=depth)
        self.m.shared.pop("mould", None)
        (self.m.out / "mould-1.npz").unlink()
        with mock.patch.object(irmarks, "look", side_effect=AssertionError("read again")):
            self.assertIsNone(self.m.infrared_bent(1))
            got = mouldwork.look(self.m, 1)
        np.testing.assert_array_equal(got["lift"], self.found["lift"])
        np.testing.assert_array_equal(got["paint"], self.found["paint"])

    def test_what_was_found_is_kept_for_its_pass_and_its_cut(self):
        self.m.shared.pop("mould", None)
        with mock.patch.object(mould, "seen", side_effect=AssertionError("looked for again")):
            got = mouldwork.look(self.m, 1)
        np.testing.assert_array_equal(got["lift"], self.found["lift"])
        self.m.shared.pop("mould", None)
        with mock.patch.object(mould, "VERSION", mould.VERSION + 1):
            self.assertIsNone(mouldwork.kept(self.m, 1))


class Page(unittest.TestCase):
    def test_the_switch_is_there_and_off_the_page_is_as_before(self):
        page, part = ((ROOT / "app" / "static" / name).read_text(encoding="utf-8") for name in ("dust.html", "mould.js"))
        for name in ("mould", "mould-on", "mould-all", "mould-off-all", "mould-all-row", "mould-row", "mould-strength", "mould-share", "mould-auto", "mould-note", "mould-stop-row", "mould-stop"):
            self.assertEqual(page.count(f'id="{name}"'), 1, name)
            if name not in ("mould-all-row", "mould-stop-row", "mould-stop"):
                self.assertIn(f"$('{name}')", part)
        self.assertIn('<div id="mould" hidden>', page)
        self.assertIn('<div class="row" id="mould-stop-row" hidden>', page)
        self.assertIn("Finding the mould threads…", page)
        self.assertIn(": repairedInfo.mould != null ?", page)
        self.assertNotIn("mould.on() || repairedInfo.mould != null", page)
        self.assertIn("Erase once (dashed white): lift only; erase again (dark): leave film as it is.", part)
        self.assertIn('min="0" max="150"', page)
        self.assertEqual(mouldwork.MOST, 150)

    def test_ui_polish_hooks_in_rollstart_and_finish(self):
        rs = (ROOT / "app" / "static" / "rollstart.js").read_text(encoding="utf-8")
        css = (ROOT / "app" / "static" / "strip.css").read_text(encoding="utf-8")
        fin = (ROOT / "app" / "static" / "finish.js").read_text(encoding="utf-8")
        self.assertIn("roll-start-banner", rs)
        self.assertIn("banner.hidden = !out;", rs)
        self.assertIn("#roll-start-banner", css)
        self.assertIn('look = looks(p.folder, p.archive, "primary")', fin)
        self.assertIn('["Move to Recycle Bin", () => step("remove", `Archiving ${p.name}`, { confirm: p.strips, previews: p.going }, false)], ...look, ["Keep the scans", () => ask.close()]', fin)

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_the_switch_of_the_whole_roll_is_one_question_to_the_program_and_says_what_comes(self):
        import test_dust_check as page
        before = """const plain_ = fetch, hits_ = []; let released_ = false, says_ = {};
          window.optiscanMany = { active: true, row: n => n, missed: () => false, ready: new Promise(r => setTimeout(() => { released_ = true; r(); }, 40)),
            list: { strips: [{ id: 'A', missing: false }, { id: 'M', missing: true }, { id: 'B', missing: false }] }, strips: () => ['A', 'M', 'B'] };
          globalThis.fetch = async (u, o) => {
            if (u.includes('mould-all')) hits_.push('one strip only');
            if (u === '/api/rolls/mould') { hits_.push([JSON.parse(o.body), released_]); return { ok: true, status: 200, json: async () => says_ }; }
            return plain_(u, o); }; """
        does = """says_ = { frames: 2, later: 6, not: 1, wrong: [[3, 'it is gone']] }; $('mould-all').onclick(); $('mould-all').onclick(); await rest_(120); told_.push([...hits_], note);
          says_ = { frames: 0, later: 1, not: 0, wrong: [] }; await rest_(); told_.push(hits_.length, $('mould-all').disabled);
          says_ = { frames: 3, later: 0, not: 0, wrong: [] }; $('mould-off-all').onclick(); await rest_(); told_.push(hits_.pop(), note);
          job = { running: true, what: 'mould', frame: 1, stopping: false }; tick(); draw();
          told_.push($('mould-stop-row').hidden, $('repair-note').textContent);"""
        got = page.Repaired().run_page(does, before)
        self.assertEqual(got[0], [[{"strip": "A", "on": True}, True]])  # once, however often it is pressed, and only when the roll is known
        for words in ("switched on for 2 frames", "6 more frames get it when their infrared is read", "It is not for 1 strip of the roll", "Strip 3: it is gone"):
            self.assertIn(words, got[1])
        self.assertEqual(got[2:4], [1, True])  # it is on for the roll already: nothing is left for the button to do
        self.assertEqual(got[4], [{"strip": "A", "on": False}, True])
        self.assertIn("Turned Repair mould off for 3 frames", got[5])
        self.assertEqual(got[6:], [False, "Finding the mould threads\u2026"])

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_repaired_js_retries_only_failing_strip_with_cap(self):
        import subprocess
        script = r"""
          const counts = {};
          const mk = (extra = {}) => ({ style: {}, dataset: {}, className: '', textContent: '', title: '', hidden: false,
            classList: { contains: c => c === 'tab-edit', add() {}, remove() {}, toggle() {} },
            querySelector: () => null, querySelectorAll: () => [], append() {}, ...extra });
          const app = mk();
          const row = mk({ querySelectorAll: () => [{ dataset: { strip: 'A', own: '1', n: '1' }, querySelector: () => null, append() {} }, { dataset: { strip: 'B', own: '1', n: '2' }, querySelector: () => null, append() {} }] });
          const ex = mk({ querySelectorAll: () => [] });
          globalThis.document = { getElementById: id => ({ app, filmstrip: row, 'ex-frames': ex, 'ex-unread': mk() })[id] || mk() };
          globalThis.window = globalThis;
          globalThis.optiscanShows = () => 'A';
          globalThis.optiscanStrip = { id: 'A', url: (u, s) => `${u}?scan=${s}` };
          globalThis.MutationObserver = class { observe() {} };
          globalThis.addEventListener = () => {};
          let seq = 0; const timers = [];
          globalThis.setTimeout = (f) => { timers.push(f); return ++seq; };
          globalThis.clearTimeout = () => {};
          globalThis.fetch = async (u) => {
            const s = /scan=(.*)/.exec(u)[1]; counts[s] = (counts[s] || 0) + 1;
            return s === 'B' ? { ok: false, status: 500 } : { ok: true, status: 200, json: async () => ({ states: {}, infrared_read: {}, running: false }) };
          };
          const code = require('fs').readFileSync(process.argv[1], 'utf8');
          eval(code);
          (async () => {
            for (let i = 0; i < 10 && timers.length; i++) {
              const fn = timers.shift();
              await fn();
              await new Promise(r => setImmediate(r));
            }
            console.log(JSON.stringify(counts));
          })();
        """
        r = subprocess.run(["node", "-e", script, str(ROOT / "app" / "static" / "repaired.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        counts = json.loads(r.stdout)
        self.assertEqual(counts, {"A": 1, "B": 4})

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_a_strip_that_is_waited_for_does_not_keep_a_correction_of_the_strip_shown_from_being_seen(self):
        import subprocess
        script = r"""
          const mk = (extra = {}) => ({ style: {}, dataset: {}, className: '', textContent: '', title: '', hidden: false,
            classList: { contains: c => c === 'tab-edit', add() {}, remove() {}, toggle() {} }, querySelector: () => null, querySelectorAll: () => [], append() {}, ...extra });
          const app = mk(), row = mk({ querySelectorAll: () => ['A', 'B', 'C'].map((s, i) => ({ dataset: { strip: s, own: '1', n: String(i + 1) }, querySelector: () => null, append() {} })) });
          globalThis.document = { getElementById: id => ({ app, filmstrip: row })[id] || mk() }; globalThis.window = globalThis;
          globalThis.optiscanShows = () => 'A'; globalThis.optiscanStrip = { id: 'A', url: (u, s) => `${u}?scan=${s}` };
          globalThis.MutationObserver = class { observe() {} };
          const on = {}; globalThis.addEventListener = (k, f) => { on[k] = f; };
          let timer = null, hits = ''; globalThis.setTimeout = f => { timer = f; return 1; }; globalThis.clearTimeout = () => { timer = null; };
          globalThis.fetch = async u => { const s = /scan=(.*)/.exec(u)[1]; hits += s; return { ok: true, status: 200, json: async () => ({ states: {}, infrared_read: {}, running: s === 'B' }) }; };
          eval(require('fs').readFileSync(process.argv[1], 'utf8'));
          const next = async () => { const f = timer; timer = null; hits = ''; if (f) await f(); return hits; };
          (async () => { const got = [await next(), await next()]; on['optiscan:frame'](); got.push(await next(), await next()); on['optiscan:opened'](); got.push(await next(), await next()); console.log(JSON.stringify(got)); })();
        """
        r = subprocess.run(["node", "-e", script, str(ROOT / "app" / "static" / "repaired.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["ABC", "B", "AB", "B", "ABC", "B"])

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_a_correction_saved_while_the_answer_about_the_one_before_is_on_its_way_is_asked_for_too(self):
        import subprocess
        script = r"""
          const mk = (extra = {}) => ({ style: {}, dataset: {}, className: '', textContent: '', title: '', hidden: false,
            classList: { contains: c => c === 'tab-edit', add() {}, remove() {}, toggle() {} }, querySelector: () => null, querySelectorAll: () => [], append() {}, ...extra });
          let sign = null; const card = { dataset: { strip: 'A', own: '1', n: '1' }, querySelector: () => sign, append: e => { sign = e; e.remove = () => { sign = null; }; } };
          const app = mk(), row = mk({ querySelectorAll: () => [card] });
          globalThis.document = { getElementById: id => ({ app, filmstrip: row })[id] || mk(), createElement: () => ({}) }; globalThis.window = globalThis;
          globalThis.optiscanShows = () => 'A'; globalThis.optiscanStrip = { id: 'A', url: (u, s) => `${u}?scan=${s}` };
          globalThis.MutationObserver = class { observe() {} };
          const on = {}; globalThis.addEventListener = (k, f) => { on[k] = f; };
          let timer = null, state = 'current', answer = null; globalThis.setTimeout = f => { timer = f; return 1; }; globalThis.clearTimeout = () => { timer = null; };
          globalThis.fetch = () => { const s = state; return new Promise(done => { answer = () => done({ ok: true, status: 200, json: async () => ({ states: { 1: s }, infrared_read: {}, running: false }) }); }); };
          const rest = () => new Promise(r => setImmediate(r)), begin = () => { const f = timer; timer = null; f?.(); return !!f; }, told = async () => { answer?.(); answer = null; await rest(); };
          eval(require('fs').readFileSync(process.argv[1], 'utf8'));
          (async () => { const got = []; begin(); await told(); got.push(sign.textContent);
            on['optiscan:frame'](); begin(); state = 'changed'; on['optiscan:frame'](); await told(); got.push(begin()); await told(); got.push(sign.textContent);  // answered before the next is asked
            state = 'current'; on['optiscan:frame'](); begin(); const late = answer; state = 'changed'; on['optiscan:frame'](); begin(); late(); await rest(); await told(); got.push(sign.textContent, timer === null);  // overtaken by the next
            console.log(JSON.stringify(got)); })();
        """
        r = subprocess.run(["node", "-e", script, str(ROOT / "app" / "static" / "repaired.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual((got[1], got[4]), (True, True))
        self.assertNotIn("again", got[0])
        self.assertIn("again", got[2])
        self.assertIn("again", got[3])

    ONE = """const plain_ = fetch, sent_ = []; let kept_ = { on: false, strength: 100, by: 'none' }, ready_ = true, end_ = { running: false, what: 'mould', stopped: true };
          const says_ = () => sent_.splice(0).map(b => [b.mould.on, b.mould.strength, b.mould_set]);
          globalThis.fetch = async (u, o) => { const say = v => ({ ok: true, status: 200, json: async () => v });
            if (o?.method == 'PUT') { const b = JSON.parse(o.body); sent_.push(b); if (b.mould_set) kept_ = { ...b.mould, on: b.mould_set == 'strength' ? kept_.on : b.mould.on }; return say({}); }
            if (u.includes('infrared-places')) return say({ least: 3, level: 7, noise: 1, grow: 4, most_grow: 12, shown: [.7, 1], marks: [], place: {} });
            if (u.includes('mould-all')) { kept_ = { ...kept_, on: false, by: 'none' }; return say({ frames: [1] }); }
            if (/marks\\/1/.test(u)) return say({ marks: [], checked: [], review: [], repaired: null, infrared_read: true, mould: { ...kept_ }, spared: [], mould_can: true });
            if (/mould\\/1/.test(u)) return say(o ? { started: 1 } : { ready: ready_, few: false, measured: 1.2 });
            if (/dust\\/repair/.test(u) && !ready_) return say(end_);
            return plain_(u, o); };
          const make_ = document.createElement, flat_ = { drawImage() {}, putImageData() {}, getImageData: () => ({ data: new Uint8ClampedArray(16) }) };
          document.createElement = () => Object.assign(make_(), { getContext: () => flat_ });
          const strong_ = async n => { $('mould-strength').value = n; $('mould-strength').onchange(); await rest_(80); }, click_ = async id => { $(id).onclick(); await rest_(120); }, undo_ = async () => { press_('z'); await rest_(80); }; """

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_undo_brings_back_whose_the_switch_was_and_says_nothing_where_that_is_as_it_is(self):
        import test_dust_check as page
        got = page.Repaired().run_page("""await rest_(900); await click_('mould-on'); await undo_(); told_.push(says_(), mould.on());
          await click_('mould-on'); await click_('mould-off-all'); says_(); await undo_(); told_.push(says_(), mould.on());
          kept_ = { on: true, strength: 100, by: 'roll' }; await mould.anew(); await strong_(70); told_.push(says_());
          await click_('mould-off-all'); await undo_(); told_.push(says_(), mould.on());""", self.ONE)
        self.assertEqual(got, [[[True, 100, True], [False, 100, "none"]], False, [[False, 100, False]], False, [[True, 70, "strength"]], [[False, 100, "strength"]], False])

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_shown_again_it_has_the_switch_as_it_is_by_now(self):
        import test_dust_check as page
        got = page.Repaired().run_page("""await rest_(900); told_.push(mould.on()); kept_ = { on: true, strength: 100, by: 'roll' }; await window.dustShown(1); await rest_(80); told_.push(mould.on());
          kept_ = { on: false, strength: 100, by: 'none' }; await strong_(60); await rest_(80); told_.push(says_(), kept_.on, mould.on());""", self.ONE)
        self.assertEqual(got, [False, True, [[True, 60, "strength"]], False, False])

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_a_search_that_is_stopped_is_no_word_of_the_person(self):
        import test_dust_check as page
        got = page.Repaired().run_page("""await rest_(900); ready_ = false; kept_ = { on: true, strength: 100, by: 'roll' }; await mould.anew(); await rest_(600);
          told_.push(says_(), mould.on(), note); kept_ = { on: false, strength: 100, by: 'none' }; await mould.anew(); $('mould-on').onclick(); await rest_(700); told_.push(says_(), mould.on(), note);""", self.ONE)
        self.assertEqual(got[:2], [[], True])  # only looked at
        self.assertIn("Repair looks for them itself", got[2])
        self.assertEqual((got[3][-1], got[4]), ([False, 100, "none"], False))
        self.assertIn("as it was before", got[5])

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_what_was_done_while_a_search_ran_that_was_stopped_does_not_switch_it_on_again(self):
        import test_dust_check as page
        does = """await rest_(900); ready_ = false; end_ = { running: true, what: 'mould' }; $('mould-on').onclick(); await rest_(500);
          told_.push(mould.on()); await strong_(130); change(marks.concat([mark_])); await rest_(80); END await rest_(700); told_.push(says_().at(-1), mould.on());
          await undo_(); await undo_(); told_.push(says_().map(s => s[0]), mould.on(), mould.now()[0].strength); await undo_(); press_('z'); redo(); redo(); redo(); await rest_(80); told_.push(mould.on(), mould.now()[0].strength, marks.length);"""
        got = page.Repaired().run_page(does.replace("END", "end_ = { running: false, what: 'mould', stopped: true };"), self.ONE)
        self.assertEqual(got, [True, [False, 130, "none"], False, [False, False], False, 100, False, 130, 1])
        few = self.ONE.replace("{ ready: ready_, few: false, measured: 1.2 }", "{ ready: ready_, few: ready_, measured: 1.2 }")
        got = page.Repaired().run_page(does.replace("END", "ready_ = true; end_ = { running: false, what: 'mould' };"), few)  # too few of them: off as well
        self.assertEqual((got[1][0], got[2:5], got[6]), (False, [False, [False, False], False], False))

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_redo_brings_back_what_the_person_had_set_though_the_roll_took_the_switch_meanwhile(self):
        import test_dust_check as page
        roll = self.ONE.replace("on: b.mould_set == 'strength' ? kept_.on : b.mould.on };", "on: b.mould_set == 'strength' ? kept_.on : b.mould.on, ...(roll_ && b.mould_set == 'none' ? { on: true, by: 'roll' } : {}) };")
        self.assertNotEqual(roll, self.ONE)
        got = page.Repaired().run_page("""await rest_(900); await click_('mould-on'); roll_ = true; await click_('mould-on'); await undo_(); await undo_(); await rest_(80); told_.push(mould.now()[0]);
          redo(); await rest_(80); redo(); await rest_(80); told_.push(mould.now()[0], kept_); await undo_(); await undo_(); told_.push(mould.now()[0]);""", "let roll_ = false;" + roll)
        of_roll, by_hand = {"on": True, "strength": 100, "by": "roll"}, {"on": False, "strength": 100, "by": "person"}
        self.assertEqual(got, [of_roll, by_hand, by_hand, of_roll])

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_a_strip_that_came_into_a_roll_while_it_was_repaired_shows_the_switch_as_it_has_followed(self):
        import test_dust_check as page
        batch = "{ at: 1, of: 1, read: [], repaired: [4], already: [], unmarked: [], failed: [] }"
        got = page.Repaired().run_page("""await rest_(900); by('bar').children = by('ir-bar').children = [node()]; job = end_ = { running: true, what: 'repair', frame: 4, batch: BATCH };
          follow(false); await rest_(500); told_.push(mould.on()); kept_ = { on: true, strength: 100, by: 'roll' };
          const asked = calls_.length; end_ = { ...end_, running: false }; await rest_(900); told_.push(mould.on(), calls_.slice(asked).some(u => u.endsWith('info')));""".replace("BATCH", batch),
                                       self.ONE.replace("&& !ready_) return say(end_)", "&& (!ready_ || end_.batch)) return say(end_)"))
        self.assertEqual(got, [False, True, True])  # and what is left to repair is asked for anew

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_the_two_buttons_for_all_cannot_be_pressed_while_frames_are_read_or_repaired(self):
        import test_dust_check as page
        got = page.Repaired().run_page("""await rest_(900); const both = () => ['mould-all', 'mould-off-all'].map(id => [$(id).disabled, $(id).title.startsWith('Not while frames are')]);
          const does = what => { job = { running: true, what, frame: 1 }; return window.optiscanDust.working(); };
          told_.push(both()); window.optiscanMould.busy(true); told_.push(both()); window.optiscanMould.busy(false); told_.push(both(), ['repair', 'read', 'mould'].map(does));""", self.ONE)
        self.assertEqual(got, [[[False, False]] * 2, [[True, True]] * 2, [[False, False]] * 2, [True, True, False]])
        self.assertIn("window.optiscanMould?.busy(", (ROOT / "app" / "static" / "rollwork.js").read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_on_the_page_shows_it_and_erase_spares_a_place_first_from_the_model_then_altogether(self):
        import test_dust_check as page
        before = """const plain_ = fetch, sent_ = []; let ready_ = false;
          globalThis.fetch = async (u, o) => { calls_.push(u); if (o?.method == 'PUT') sent_.push(JSON.parse(o.body));
            const say = v => ({ ok: true, json: async () => v });
            if (u.endsWith('/marks/1')) return say({ marks: [{ ...mark_, ir: true, d: 9 }], checked: [], review: [], repaired: null, infrared_read: true, mould: { on: true, strength: 100 }, spared: [], mould_can: true });
            if (u.includes('infrared-places')) return say({ least: 3, level: 7, noise: 1, grow: 4, most_grow: 12, shown: [.7, 1], marks: [], place: {} });
            if (/mould\\/1/.test(u)) { if (o?.method == 'POST') ready_ = true; return say(o ? { started: 1 } : { ready: ready_, few: false, measured: 1.2 }); }
            return plain_(u, o); };
          const make_ = document.createElement, flat_ = { drawImage() {}, putImageData() {}, getImageData: () => ({ data: new Uint8ClampedArray(16) }) };
          document.createElement = () => Object.assign(make_(), { getContext: () => flat_ }); """
        does = """await rest_(1200); told_.push(calls_.some(u => u.includes('mould/1?')), mould.works(), $('mould').hidden);
          drawn_.length = 0; draw(); told_.push(drawn_.some(s => s?.includes('mould-picture/1.100.')));
          const click = async (x, y) => { const e = { pointerId: 1, button: 0, clientX: x, clientY: y }; $('c').onpointerdown(e); $('c').onpointerup(); await rest_(60); };
          press_('e'); await click(400, 300); await click(400, 300); await click(100, 300);
          told_.push(sent_.map(b => b.spared.map(s => s.all === true)), sent_[2].marks.length, sent_[2].mould);
          press_('z'); await rest_(60); told_.push(sent_.at(-1).spared.length);
          $('mould-on').onclick(); await rest_(60); told_.push(sent_.at(-1).mould.on, mould.works());"""
        got = page.Repaired().run_page(does, before)
        self.assertEqual(got, [True, True, False, True, [[False], [False, True], [False, True, False]], 1, {"on": True, "strength": 100}, 2, False, False])


if __name__ == "__main__":
    unittest.main()
