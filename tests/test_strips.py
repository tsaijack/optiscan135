"""The list of the strips scanned before (app/strips.py) and the straightening of a swung frame (optiscan/picture/drift.py):
what is written, kept and put back. How well a real frame is straightened was looked at on a 135i's scan of 2026-12-22."""

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app")]
import strips  # noqa: E402
from optiscan.picture import drift  # noqa: E402

LINES = 300


def scan(scans, name, about, dpi=3600, lines=0):
    d = scans / name
    d.mkdir()
    (d / "scan.json").write_text(json.dumps(about))
    (d / "pass.json").write_text(json.dumps({"line_pixels": drift.WIDTH, "dpi": dpi}))
    rng = np.random.default_rng(1)
    rng.integers(2000, 60000, (lines, drift.WIDTH, 3), dtype="<u2").tofile(d / "pass.raw")
    return d


class Listed(unittest.TestCase):
    def test_the_newest_scan_of_each_strip_comes_first(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            six = [{"number": n} for n in range(1, 7)]
            scan(t, "e", {"dpi": 300}, 300)                       # a preview nothing was scanned from yet
            scan(t, "d", {"of": "b", "frames": six})
            scan(t, "c", {"of": "b", "frames": six[:1]})          # the same strip, one frame of it
            scan(t, "b", {"dpi": 300}, 300)
            scan(t, "a", {})                                      # a whole strip, with no preview
            got = {e["name"]: e for e in strips.listed(t, [{"name": n} for n in "edcba"])}
        self.assertEqual([n for n in "edcba" if got[n]["first"]], ["e", "d", "a"])
        self.assertEqual(got["d"]["frames"], [1, 2, 3, 4, 5, 6])
        self.assertTrue(got["e"]["preview"] and got["b"]["preview"] and not got["a"]["preview"])

    def test_no_picture_from_outside_the_scans(self):
        said = []
        handler = mock.Mock(json=lambda doc, status=200: said.append(status))
        with tempfile.TemporaryDirectory() as t:
            for name in ("..", "../x", "a/b", "a\\b", "", "none"):
                strips.route(handler, "GET", ["picture.jpg"], {"name": name}, None, Path(t), list, None)
        self.assertEqual(said, [404] * 6)


@unittest.skipIf(drift._cv2() is None, "cv2 is not installed")
class Straightened(unittest.TestCase):
    def swing(self, n=100):
        p = -20.0 * np.hanning(n)
        return [{"number": 6, "first": 120, "last": 120 + n, "across": p, "along": 0.5 * p, "turn": 1e-4 * p, "matched": 3}]

    def test_only_its_lines_change_and_undo_gives_them_back(self):
        with tempfile.TemporaryDirectory() as t:
            d = scan(Path(t), "s", {}, lines=LINES)
            before = (d / "pass.raw").read_bytes()
            with mock.patch.object(drift, "measure", return_value=self.swing()):
                self.assertEqual(strips.straightened(d), "Straightened: frame 6.")
                self.assertEqual(strips.straightened(d), "")  # not twice
            after, size = (d / "pass.raw").read_bytes(), drift.WIDTH * 6
            self.assertEqual(len(after), len(before))
            self.assertEqual(after[:120 * size], before[:120 * size])
            self.assertEqual(after[220 * size:], before[220 * size:])
            self.assertNotEqual(after, before)
            self.assertEqual([f["number"] for f in drift.state(d)], [6])
            drift.undo(d)
            self.assertEqual((d / "pass.raw").read_bytes(), before)
            self.assertEqual((drift.state(d), drift.undo(d)), ([], []))

    def test_the_pictures_of_the_whole_pass_are_made_anew(self):
        """The names openscan gives them have a number that goes up (table2, then table3): strips.CACHED has to know the one in use."""
        made = set(re.findall(r'f"((?:table|strip-)\d)', (ROOT / "app/openscan.py").read_text(encoding="utf-8")))
        self.assertTrue(made)
        for name in made:
            self.assertTrue(strips.CACHED.match(f"{name}-raw-p.jpg"), name)

    def test_a_record_that_does_not_fit_changes_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            d = scan(Path(t), "s", {}, lines=LINES)
            with mock.patch.object(drift, "measure", return_value=self.swing()):
                drift.straighten(d)
            now = (d / "pass.raw").read_bytes()
            (d / drift.KEPT).write_bytes(b"short")
            with self.assertRaises(ValueError):
                drift.undo(d)
            self.assertEqual((d / "pass.raw").read_bytes(), now)

    def test_nothing_without_a_forward_preview(self):
        with tempfile.TemporaryDirectory() as t:
            frames = [{"number": 6, "window": [0, 200, 900, 4200]}]
            for name, of in (("a", None), ("b", "gone"), ("c", "../x")):
                self.assertEqual(drift.measure(scan(Path(t), name, {"of": of, "frames": frames}, lines=LINES)), [])

    def test_without_cv2_nothing_is_done(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(drift, "_cv2", return_value=None):
            d = scan(Path(t), "s", {}, lines=LINES)
            self.assertEqual(drift.straighten(d), [])


if __name__ == "__main__":
    unittest.main()
