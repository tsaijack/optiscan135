"""Local addition: a pass laid on another to a tenth of a line and of a pixel (tools/closer.py). On made-up passes whose place is known."""

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "app")]
import closer  # noqa: E402
import merge  # noqa: E402
from optiscan import frames  # noqa: E402
from optiscan.picture import drift  # noqa: E402

cv2 = drift._cv2()
LINES, WIDTH = 2400, frames.WIDTH
MIDDLE = (merge.bt.STRIP.start + merge.bt.STRIP.stop - 1) / 2


@unittest.skipIf(cv2 is None, "cv2 is not installed")
class Closer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(3)
        a = sum(much * cv2.resize(rng.normal(size=((LINES + 400) // cell + 2, WIDTH // cell + 2)).astype(np.float32), (WIDTH, LINES + 400), interpolation=cv2.INTER_CUBIC)
                for cell, much in ((3, 0.12), (12, 0.15), (90, 0.25)))
        cls.scene = 9000 * np.exp(a)
        y = np.arange(LINES)
        cls.along = 60 + 2.5 * np.sin(y / 70)  # to and fro within the length of two blocks
        cls.aside = 1.4 + 0.3 * np.sin(y / 400)
        cls.turn = np.full(LINES, 4e-4)
        cls.ref = cls.read(np.zeros(LINES), np.zeros(LINES), np.zeros(LINES), 1)
        cls.clean = cls.read(np.zeros(LINES), np.zeros(LINES), np.zeros(LINES), 0)
        # the other pass at the line j holds what the reference has at the line k with j = k + along[k]
        k = np.interp(y, y + cls.along, y)
        cls.other = cls.read(-np.interp(k, y, cls.along), -np.interp(k, y, cls.aside), -cls.turn, 2, 1.4)

    @classmethod
    def read(cls, along, aside, turn, seed, gain=1.0):
        x = np.arange(WIDTH, dtype=np.float32)[None]
        row = 200 + np.arange(LINES)[:, None] + along[:, None] + turn[:, None] * (x - MIDDLE)
        col = x + aside[:, None]
        a = cv2.remap(cls.scene, np.broadcast_to(col, row.shape).astype(np.float32), row.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE) * gain
        if seed:
            a = a + np.random.default_rng(seed).normal(0, 150, a.shape)
        return np.repeat(np.clip(a, 0, 65535).astype("<u2")[:, :, None], 3, axis=2)

    @staticmethod
    def differs(a, b):
        """How far two pictures are apart in their fine structure, inside the film."""
        a, b = (cv2.GaussianBlur(v[150:-150, 1100:4100, 1].astype(np.float32), (0, 0), 0.8) for v in (a, b))
        return float(np.sqrt(np.mean((np.diff(a, axis=0) - np.diff(b, axis=0)) ** 2)))

    def test_the_place_is_found_between_the_blocks(self):
        laid, valid, _, _ = merge.lay(self.ref, self.other)
        blocks = merge.turned_shifts(self.ref, self.other, LINES)
        before, _ = merge.resample(self.other, *blocks[:2], LINES, blocks[2])
        alone = self.differs(self.ref, self.clean)
        self.assertGreater(self.differs(before / 1.4, self.clean), 2 * alone)  # by the blocks alone it lies off
        self.assertLess(self.differs(laid / 1.4, self.clean), 1.15 * alone)
        self.assertTrue(valid[150:-150, 1100:4100].all())
        self.assertGreater(closer.share(self.ref, laid, valid)[150:-150].min(), 0.99)
        self.assertLess(self.differs((self.ref + laid / 1.4) / 2, self.clean), 0.85 * alone)

    def test_where_it_still_does_not_lie_it_does_not_count(self):
        laid, valid, _, _ = merge.lay(self.ref, self.other)
        laid[1000:1300, 1500:2500] = laid[1003:1303, 1500:2500].copy()
        counts = closer.share(self.ref, laid, valid)
        self.assertEqual(counts[1040:1260, 1560:2440].max(), 0)
        self.assertGreater(counts[1000:1300, 3200:4000].min(), 0.99)
        self.assertGreater(counts[1500:2100].min(), 0.99)
        self.assertLess(np.abs(np.diff(counts, axis=0)).max(), 0.05)  # no border
        self.assertLess(np.abs(np.diff(counts, axis=1)).max(), 0.05)

    def test_the_join_takes_the_first_there(self):
        recs = [{"number": i, "raw": a, "exposure": e, "backward": False, "frame": 1, "pass_of_frame": i - 1, "window": None}
                for i, (a, e) in enumerate(((self.ref, 1.0), (self.spoiled(), 1.4)), 1)]
        made, entry, _ = merge.join_group(1, recs, log=lambda text: None, whole=True)
        self.assertEqual(entry["dropped"], [])
        self.assertLess(entry["passes"][0]["counts"], 1)
        np.testing.assert_array_equal(made[1060:1240, 1560:2440], self.ref[1060:1240, 1560:2440])

    def spoiled(self):
        """The other pass, four lines off in one place."""
        a = self.other.copy()
        a[1060:1360, 1500:2500] = self.other[1064:1364, 1500:2500]
        return a

    def test_the_join_takes_the_pass_that_gives_the_lines_there(self):
        # the first is the one that was moved (lines_of): it is that one that lies wrong
        recs = [{"number": i, "raw": a, "exposure": e, "backward": False, "frame": 1, "pass_of_frame": i - 1, "window": None}
                for i, (a, e) in enumerate(((self.spoiled(), 1.0), (self.ref, 1.4)), 1)]
        made, entry, _ = merge.join_group(1, recs, log=lambda text: None, whole=True, lines_of=2)
        self.assertEqual((entry["dropped"], entry["reference"]["pass"], entry["reference"]["lines_of"]), ([], 1, 2))
        there = np.s_[1060:1240, 1560:2440, 1]
        ratio = made[there] / self.ref[there]
        self.assertAlmostEqual(float(np.median(ratio)), 1.4, delta=0.02)
        self.assertLess(np.percentile(np.abs(ratio / np.median(ratio) - 1), 99), 0.01)
        self.assertLess(entry["reference"]["counts"], 1)

    def test_but_not_where_that_one_is_cut_off(self):
        grid = np.clip(self.ref.astype(np.uint32) * 4, 0, 65535).astype("<u2")
        rec = {"number": 1, "raw": self.spoiled(), "exposure": 1.0, "backward": False}
        got, share = merge.on_lines_of(rec, grid, 5.6)
        laid, _, _, _ = merge.lay(grid, rec["raw"])
        cut = (share == 0) & (grid[..., 1] == 65535)
        self.assertGreater(cut.sum(), 1000)
        np.testing.assert_array_equal(got[cut][:, 1], np.rint(laid[cut][:, 1]))

    def test_a_picture_with_nothing_in_it_is_left_where_it_lies(self):
        rng = np.random.default_rng(8)
        a, b = (np.repeat(rng.normal(9000, 100, (800, WIDTH, 1)), 3, axis=2).astype("<u2") for _ in range(2))
        at = np.zeros(800)
        laid, valid = closer.closer(a, b, at, at, None)
        self.assertLess(np.abs(laid[40:-40, 40:-40].mean((0, 1), dtype=float) - 9000).max(), 5)


if __name__ == "__main__":
    unittest.main()
