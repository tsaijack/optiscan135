"""Several small places to one run of the model (app/mend.py). Local addition."""

import json
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import mend  # noqa: E402


def film(h=1400, w=1800, seed=2):
    y, x = np.mgrid[:h, :w].astype(np.float32)
    plain = np.stack([0.3 + 0.2 * x / w, 0.4 + 0.2 * y / h, 0.5 - 0.1 * x / w], -1)
    return plain, (plain + np.random.default_rng(seed).normal(0, 0.02, plain.shape)).astype(np.float32)


def specks(h=1400, w=1800, many=300, seed=4):
    rng, mask = np.random.default_rng(seed), np.zeros((h, w), bool)
    for y, x in zip(rng.integers(0, h - 12, many), rng.integers(0, w - 12, many)):
        mask[y:y + rng.integers(3, 12), x:x + rng.integers(3, 12)] = True
    mask[0:6, 0:6] = mask[-5:, -5:] = True          # in the corners
    mask[700:706, 200:900] = True                   # a scratch longer than a cut-out
    mask[300:380, 1500:1506] = True                 # one for the larger cut-outs
    return mask


@unittest.skipUnless(mend.usable(), "needs cv2")
class Mend(unittest.TestCase):
    def test_every_pixel_is_filled_once_and_in_far_fewer_runs(self):
        import dust
        mask = specks()
        runs, seen = mend.plan(mask), np.zeros(mask.shape, int)
        for _, side, cells in runs:
            self.assertLessEqual(len(cells), (dust.SIDE // side) ** 2)
            for y, x, now in cells:
                self.assertEqual(now.shape, (side, side))
                seen[y:y + side, x:x + side] += now
        self.assertTrue(np.array_equal(seen, mask))
        self.assertLess(len(runs), sum(1 for _ in dust.pieces(mask)) * 0.7)

    def test_only_what_is_masked_changes_and_it_becomes_the_film_around_it(self):
        import cv2
        plain, now = film()
        mask = specks()
        now[mask] = 1.0
        was, asked = now.copy(), []

        def fill(tile, hidden):  # in place of the model: the film near by, without what is hidden
            asked.append(hidden.any())
            seen = (~hidden).astype(np.float32)
            return cv2.GaussianBlur(tile * seen[..., None], (0, 0), 6) / np.maximum(cv2.GaussianBlur(seen, (0, 0), 6), 1e-3)[..., None]
        said, told = [], []
        mend.repair(now, mask, fill, 3, lambda *a: said.append(a), lambda k, of, boxes, parts: told.append((k, of, boxes, parts)))
        self.assertTrue(np.array_equal(now[~mask], was[~mask]))
        self.assertLess(np.abs(now - plain)[mask].mean(), 0.04)
        self.assertGreater((now - plain)[mask].std(), 0.01)  # with grain
        self.assertEqual(said[-1], (int(mask.sum()), int(mask.sum())))
        self.assertEqual([t[0] for t in told], list(range(len(asked) + 1)))
        self.assertTrue(all(t[1] == len(asked) for t in told))
        json.dumps([t[2] for t in told])  # the page asks for them
        for _, _, boxes, parts in told[1:]:
            self.assertEqual(len(boxes), len(parts))
            for (x0, y0, x1, y1), part in zip(boxes, parts):
                self.assertEqual(part.shape, (y1 - y0, x1 - x0, 3))

    def test_nothing_masked_asks_nothing(self):
        _, now = film()
        mend.repair(now, np.zeros(now.shape[:2], bool), lambda *a: self.fail("asked"))


if __name__ == "__main__":
    unittest.main()
