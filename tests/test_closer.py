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


def one_line(long, k, dy, dx, turn, cols, between):
    """A line of the grid as it was made at first, by itself: what drawn has to give to the bit."""
    h, w = long.shape[:2]
    x = np.arange(cols.start - 2, cols.stop + 3)
    aside = int(np.floor(dx))
    src = np.clip(np.clip(x, 0, w - 1) + aside, 0, w - 1)
    p = k + dy + turn * (x - MIDDLE)
    i0 = np.floor(p).astype(int)
    wts = closer.TABLE[((p - i0) * 1000).astype(int)]
    line = np.zeros((len(x), 3), np.float32)
    for t, tap in enumerate(closer.TAPS):
        line += long[np.clip(i0 + tap, 0, h - 1), src] * wts[:, t, None]
    across, n = closer.TABLE[int((dx - aside) * 1000)], cols.stop - cols.start
    inside = (x + aside >= 0) & (x + aside < w) & (i0 - 2 >= 0) & (i0 + 3 < h)
    return sum(across[t] * line[t : t + n] for t in range(6)) if between else line[2 : 2 + n], inside[2 : 2 + n]


def plain_feature(v, per):
    """_feature as it was written at first."""
    v = np.log2(np.maximum(v, 64.0, dtype=np.float32))
    if per > 1:
        h, w = v.shape[0] // per, v.shape[1] // per
        v = v[: h * per, : w * per].reshape(h, per, w, per).mean(axis=(1, 3))
    v = v - v.mean()
    for _ in range(3):
        v = (v[:-2] + 2 * v[1:-1] + v[2:]) / 4
        v = (v[:, :-2] + 2 * v[:, 1:-1] + v[:, 2:]) / 4
    r = closer.EDGE - 3
    c = np.cumsum(np.pad(v, ((1, 0), (0, 0))), axis=0, dtype=np.float64)
    slow = (c[2 * r + 1 :] - c[: -2 * r - 1]) / (2 * r + 1)
    c = np.cumsum(np.pad(slow, ((0, 0), (1, 0))), axis=1)
    slow = (c[:, 2 * r + 1 :] - c[:, : -2 * r - 1]) / (2 * r + 1)
    return v[r:-r, r:-r] - slow.astype(np.float32)


class SameBits(unittest.TestCase):
    """The quick ways give what the plain ones gave: a frame joined again is the same file."""

    @classmethod
    def setUpClass(cls):
        cls.long = np.random.default_rng(5).integers(0, 65536, (300, WIDTH, 3)).astype("<u2")

    def test_lines_drawn_together_are_those_drawn_one_by_one(self):
        y = np.arange(300)
        places = ((4 + 2 * np.sin(y / 20), 0.4 + y / 900, np.full(300, 4e-4)), (y / 50 - 30, y / 40 - 7.3, np.full(300, -2.4e-3)),
                  (y * 0.0 + 20, y * 0.0 + 9000, y * 0.0))  # as usual, over the ends and sides, beside the pass
        for number, (dy, dx, turn) in enumerate(places):
            for cols, between in ((closer.LOOK, True), (slice(0, WIDTH), True), (slice(0, WIDTH), False)):
                for first, last in ((0, 41), (260, 300)):
                    with self.subTest(place=number, cols=cols, between=between, first=first):
                        got, valid = closer.drawn(self.long, first, last, dy, dx, turn, cols, slice(0, 3), between=between)
                        for k in range(first, last, 4):
                            line, inside = one_line(self.long, k, dy[k], dx[k], turn[k], cols, between)
                            np.testing.assert_array_equal(got[k - first], line)
                            np.testing.assert_array_equal(valid[k - first], inside)

    def test_the_fine_structure(self):
        for v in (self.long[:160, closer.LOOK, 1], self.long[:97, 1000:1501, 1] * np.float32(0.7)):
            for per in (1, 2):
                np.testing.assert_array_equal(closer._feature(v, per), plain_feature(v, per))

    def test_nothing_is_kept_after_a_pass(self):
        at = np.zeros(300)
        laid, valid = closer.closer(self.long, self.long, at, at, None)
        closer.share(self.long, laid, valid)
        self.assertEqual(closer._own.__dict__, {})


if __name__ == "__main__":
    unittest.main()
