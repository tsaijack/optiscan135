"""Local additions of 2026-12-22: the holder's window where it is (frames.film_place), an old film's own grey line (develop.own_line)
and the choice kept with a scan (server.Scan.set_own_line)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import openscan  # noqa: E402
import server  # noqa: E402
from optiscan import frames, models, session  # noqa: E402
from optiscan.picture import develop  # noqa: E402

BASE = np.array([44000.0, 19000.0, 15000.0])


def picture(red: float, blue: float, seed: int = 1, top: float = 1.0) -> np.ndarray:
    g = np.linspace(0, top, 300)[None, :, None] * np.ones((200, 1, 1))
    d = np.concatenate([red * g, g, blue * g], axis=2) + np.random.default_rng(seed).normal(0, 0.01, (200, 300, 3))
    return (BASE * 10 ** -d).astype(np.float32)


class Window(unittest.TestCase):
    def pass_at(self, left: int, right: int, dark=()):
        data = np.full((session.pass_lines(300), frames.WIDTH, 3), 60, "<u2")
        for i, (a, b) in enumerate(frames._windows(300)):
            data[a:b, left:right] = 900 if i in dark else 9000
        return data

    def test_the_window_of_a_135i_is_found_where_it_is(self):
        found = frames.find_windows(frames.words(self.pass_at(875, 4297).tobytes()), 300, film=models.OF135I.profile.across)
        self.assertEqual({w[2:] for w in found}, {(875, 4297)})

    def test_a_dark_frame_takes_the_edges_of_the_others(self):
        found = frames.find_windows(frames.words(self.pass_at(875, 4297, dark=(2,)).tobytes()), 300, film=models.OF135I.profile.across)
        self.assertEqual({w[2:] for w in found}, {(875, 4297)})

    def test_the_window_of_a_135_stays_as_it_was(self):
        self.assertEqual({w[2:] for w in frames.find_windows(frames.words(self.pass_at(*frames.ACROSS).tobytes()), 300)}, {frames.ACROSS})
        self.assertEqual({w[2:] for w in frames.find_windows(frames.words(self.pass_at(950, 4425).tobytes()), 300)}, {(950, 4425)})


class Line(unittest.TestCase):
    def grey(self, n, pic):
        d = develop.auto_density(pic, n)
        return np.abs(d - d[..., 1:2])[:, 60:280].mean((0, 1))

    def test_a_film_whose_blue_has_faded_starts_grey(self):
        pics = [picture(1.0, 0.45, k) for k in range(3)]
        was, now = develop.measure_auto(pics), develop.measure_auto(pics, own=True)
        self.assertGreater(self.grey(was, pics[0])[2], 0.2)
        self.assertLess(self.grey(now, pics[0])[2], 0.03)

    def test_a_film_as_it_should_be_keeps_its_numbers_to_the_last_digit(self):
        pics = [picture(0.89, 1.19, k) for k in range(3)]
        self.assertEqual(develop.measure_auto(pics), develop.measure_auto(pics, own=True))

    def test_a_strip_with_hardly_a_tone_says_nothing(self):
        pics = [picture(1.0, 0.45, top=0.1)]
        self.assertEqual(develop.own_line(pics, BASE / 2, BASE), develop.AUTO_LINE)

    def test_the_editor_measures_frame_by_frame_what_measure_says_at_once(self):
        pics = [picture(1.1, 0.45, k) for k in range(3)]
        whole, head = develop.measure(pics, None, False, auto=True, own=True), openscan.film_head(pics, None, False, own=True)
        for k in ("low", "high", "balance", "exposure"):
            self.assertEqual(head[k], whole[k])


class Kept(unittest.TestCase):
    def scan(self, t, edits=None):
        folder = Path(t) / "scan"
        folder.mkdir(exist_ok=True)
        (folder / "pass.raw").write_bytes(b"")
        if edits is not None:
            (folder / "edit.json").write_text(json.dumps({"frames": edits}))
        return server.Scan(folder, False)

    def test_a_scan_corrected_by_hand_before_keeps_its_picture_and_a_new_one_does_not_need_to(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertTrue(self.scan(t).own)
            self.assertTrue(self.scan(t, {"1": {"cmy": [0, 0, 0], "rotation": 90}}).own)
            self.assertFalse(self.scan(t, {"1": {"cmy": [0, 20, 80]}}).own)

    def test_the_filters_go_with_the_start_they_were_set_on(self):
        with tempfile.TemporaryDirectory() as t:
            s = self.scan(t, {"1": {"cmy": [0, 20, 80], "contrast": 2.0}})
            self.assertTrue(s.set_own_line(True))
            s = self.scan(t)
            self.assertTrue(s.own)
            self.assertEqual((s.settings(1)["cmy"], s.settings(1)["contrast"]), ([0.0, 0.0, 0.0], 2.0))
            s.put_settings(1, {**s.settings(1), "cmy": [5, 0, 0]})
            s.set_own_line(False)
            s = self.scan(t)
            self.assertFalse(s.own)
            self.assertEqual(s.settings(1)["cmy"], [0.0, 20.0, 80.0])
            s.set_own_line(True)
            self.assertEqual(self.scan(t).settings(1)["cmy"], [5.0, 0.0, 0.0])

    def test_a_correction_made_on_the_measured_start_stays_on_it(self):
        with tempfile.TemporaryDirectory() as t:
            s = self.scan(t)
            s.put_settings(1, {"cmy": [0, 10, 0]})
            self.assertTrue(self.scan(t).own)


if __name__ == "__main__":
    unittest.main()
