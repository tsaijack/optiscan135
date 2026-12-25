"""The quicker ways of 2026-12-25 give the very bits of the plain ones, which are written out here: a picture gone through a few
rows at a time (threads.by_parts), the means of negative.binned and negative.window, a frame measured at the samples that are read
(develop.sampled), the streaks looked for on threads. Made-up data. Local addition (Film-scanner), not upstream."""

import re
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:
    np = None
else:
    from optiscan import frames, samepicture
    from optiscan.picture import develop, negative, stripes, threads

    NUMBERS = {"auto": True, "low": [1500.0, 1300.0, 4000.0], "high": [40000.0, 22000.0, 16000.0], "exposure": 3.0,
               "balance": develop.film_balance([1500, 1300, 4000], [40000, 22000, 16000]).tolist()}


def same(a, b):
    """The same values, laid in memory in the same order: a mean taken of them later is the same then too."""
    order = [np.argsort([-abs(s) for s in v.strides], kind="stable").tolist() for v in (a, b)]
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes() and order[0] == order[1]


def pictures(shape=(311, 603, 3), dtype=np.float32 if np else None):
    a = (np.random.default_rng(5).random(shape) ** 3 * 60000).astype(dtype)
    turned = np.random.default_rng(6).random((shape[1], shape[0], 3)).astype(dtype).swapaxes(0, 1) * dtype(60000)
    return {"plain": a, "mirrored": a[::-1], "a part": a[1:-1, 2:-1], "turned": turned, "turned and mirrored": turned[::-1], "by colours": np.asfortranarray(a)}


@unittest.skipIf(np is None, "numpy is not installed")
class TheSameBits(unittest.TestCase):
    def test_a_picture_gone_through_in_parts(self):
        works = {"density": (develop.density, lambda p: (p, {**NUMBERS, "frames": [{"shift": -0.03}]}, 1)),
                 "slide": (develop.density, lambda p: (p, {"positive": True, "high": [60000.0] * 3})),
                 "sRGB": (develop.burn, lambda p: (p / np.float32(40000) - np.float32(0.2), "srgb")),
                 "ProPhoto": (develop.burn, lambda p: (p / np.float32(40000) - np.float32(0.2), "prophoto"))}
        for name, p in pictures().items():
            for work, (fn, args) in works.items():
                with self.subTest(picture=name, work=work):
                    new, plain = fn(*args(p)), fn.__wrapped__(*args(p))
                    self.assertTrue(same(new, plain) if name != "by colours" else new.tobytes() == plain.tobytes())

    def test_what_is_no_large_picture_goes_through_whole(self):
        seen = []
        work = threads.by_parts(lambda p: seen.append(p.shape) or p)
        with mock.patch.object(threads, "PART", 4000):
            for shape in ((3,), (90, 3), (100, 40, 3)):
                work(np.zeros(shape))
            self.assertEqual(seen, [(3,), (90, 3), (100, 40, 3)])
            self.assertEqual(work(np.zeros((101, 40, 3))).shape, (101, 40, 3))
            self.assertEqual(seen[3:], [(100, 40, 3), (1, 40, 3)])

    def test_the_mean_of_neighbours(self):
        for dtype in (np.float32, np.float64):
            for shape in ((311, 603, 3), (8, 7, 3)):
                for name, p in pictures(shape, dtype).items():
                    for n in (2, 3, 4):
                        h, w = p.shape[0] // n * n, p.shape[1] // n * n
                        with self.subTest(dtype=dtype, shape=shape, picture=name, n=n):
                            self.assertEqual(negative.binned(p, n).tobytes(), p[:h, :w].reshape(h // n, n, w // n, n, 3).mean(axis=(1, 3)).tobytes())
        whole = np.arange(108, dtype=np.uint16).reshape(6, 6, 3)
        self.assertEqual(negative.binned(whole, 2).dtype, np.float64)

    def test_a_frame_measured_at_the_samples_that_are_read(self):
        for shape in ((583, 830, 3), (300, 451, 3)):
            pics = [negative.film_only(p.astype(np.float32) + 900) for p in list(pictures(shape).values())[:4]]
            for strip in (None, NUMBERS):
                new = develop.measure(pics, strip, auto=True)
                with mock.patch.object(develop, "sampled", lambda work, p: work(p)):
                    self.assertEqual(new, develop.measure(pics, strip, auto=True))

    def test_the_streaks(self):
        data = (np.random.default_rng(7).normal(20000, 900, ((stripes.LEAST_BLOCKS + 3) * stripes.BLOCK, 5184, 3))).astype("<u2")
        data[300:560] = 0  # a bar of the holder
        new = stripes.streaks(data)
        self.assertIsNotNone(new)
        with mock.patch.object(stripes, "in_order", lambda work, items: map(work, items)):
            self.assertTrue(same(new, stripes.streaks(data)))


@unittest.skipIf(np is None, "numpy is not installed")
class Stamp(unittest.TestCase):
    """develop.code() of sources that changed no picture (samepicture.SAME)."""

    def code(self, change=None) -> str:
        """The stamp of a copy of the sources, `change`d (a file, what is written at its end)."""
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(shutil.copytree(Path(develop.__file__).parent, Path(tmp) / "picture", ignore=shutil.ignore_patterns("__pycache__")))
            other = Path(shutil.copy(frames.__file__, tmp))
            if change:
                with open(package / change[0] if change[0] != "frames.py" else other, "ab") as fh:
                    fh.write(change[1])
            with mock.patch.object(develop, "_code", None), mock.patch.object(develop, "__file__", str(package / "develop.py")), \
                 mock.patch.object(frames, "__file__", str(other)):
                return develop.code()

    def test_only_these_very_sources_have_the_stamp_of_those_before(self):
        with mock.patch.object(samepicture, "SAME", {}):
            own = self.code()
        with mock.patch.object(samepicture, "SAME", {own: "before"}):
            self.assertEqual(self.code(), "before")
            for change in [(p.name, b"\n# x") for p in develop._sources()]:
                with self.subTest(change=change):
                    self.assertNotIn(self.code(change), ("before", own))

    def test_a_file_that_develops_nothing_does_not_count(self):
        own = self.code()
        for name in ("irmarks.py", "irjpeg.py", "infrared.py", "drift.py", "another.py"):
            with self.subTest(name=name):
                self.assertEqual(self.code((name, b"\n# x")), own)

    def test_a_new_file_counts_as_soon_as_it_is_imported(self):
        for line in ("from . import another", "from .another import a", "from optiscan.picture import (chain,\n    another)", "def f():\n    from .another import a",
                     "from optiscan.picture.another import a", "import optiscan.picture.another as b", "from ..picture import another"):
            with self.subTest(line=line), tempfile.TemporaryDirectory() as tmp:
                package = Path(shutil.copytree(Path(develop.__file__).parent, Path(tmp) / "picture", ignore=shutil.ignore_patterns("__pycache__")))
                (package / "another.py").write_text("a = 1\n")
                with open(package / "threads.py", "a") as fh:  # which develop.py imports
                    fh.write(f"\n{line}\n")
                with mock.patch.object(develop, "__file__", str(package / "develop.py")):
                    self.assertIn("another.py", [p.name for p in develop._sources()])

    def test_every_file_a_frame_is_developed_with_counts(self):
        """Not by the imports: by what runs while a strip is measured and frames are developed, on every thread."""
        package, ran = Path(develop.__file__).resolve().parent, set()

        def seen(frame, event, arg):
            if event == "call":
                ran.add(frame.f_code.co_filename)
        data = (np.random.default_rng(8).random((400, 5184, 3)) ** 2 * 50000 + 900).astype("<u2")
        sys.setprofile(seen)
        threading.setprofile(seen)
        try:
            gains = stripes.gains(data, 3600)
            for positive in (False, True):
                numbers = develop.measure([negative.binned(negative.window(data, 20, 360, 900, 1500, 3600, False, gains), 3)] * 2, None, positive, auto=True)
                for settings in ({}, {"sharpen": 1.0, "grain": -0.5, "clarity": 0.5, "saturation": 1.3, "rotation": 90}):
                    for space in ("srgb", "prophoto"):
                        s = develop.chain.clean(settings)
                        develop.developed(data, [20, 360, 900, 1500], 3600, False, gains, numbers, 1, s, develop.detail.measure_grain(
                            np.random.default_rng(9).random((300, 300, 3)).astype(np.float32), 1.0), space=space)
        finally:
            sys.setprofile(None)
            threading.setprofile(None)
        ran = {Path(f).resolve() for f in ran if not f.startswith("<")}
        counted = {p.resolve() for p in develop._sources()}
        ours = {p for p in ran if package.parent in p.parents}
        self.assertLessEqual({"develop.py", "chain.py", "colour.py", "detail.py", "negative.py", "stripes.py", "threads.py", "frames.py"}, {p.name for p in ours})
        self.assertEqual(ours - counted, set())

    def test_the_table_is_of_stamps_and_leads_nowhere_twice(self):
        for new, before in samepicture.SAME.items():
            self.assertTrue(re.fullmatch("[0-9a-f]{12}", new) and re.fullmatch("[0-9a-f]{12}", before))
            self.assertNotIn(before, samepicture.SAME)


if __name__ == "__main__":
    unittest.main()
