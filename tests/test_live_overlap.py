"""Local addition (Film-scanner, 2026-12-24): lines in the stretches of two frames in the picture of a scan while it runs.

The first strip whose last frame was made by passes forward only (scan 20261224-215127): the backward pass of frame 5 reached
396 lines over the start of frame 6, scanned before it, and was drawn over it some 126 lines out of place. The lines are the
later frame's, as in the finished scan (joins.join_frames), whichever pass runs last. No scanner."""

import itertools
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "tests")]
import framesjob  # noqa: E402
import livepicture  # noqa: E402
from optiscan import framescan, models, session  # noqa: E402
from test_forward_last import CUTS, END, frame  # noqa: E402

FIVE = {"frame": 5, "pass_of_frame": 0, "first_line": 30591, "lines": 5520, "at_line": 25071, "exposure": 3.7, "reverse": True}
SIX = {"frame": 6, "pass_of_frame": 0, "first_line": 30195, "lines": 5676, "at_line": 30195, "exposure": 4}
BACK = {"frame": 5, "pass_of_frame": -1, "first_line": 35871, "lines": 440, "at_line": 30591, "exposure": 1.5, "dpi": 300, "reverse": True, "crossing": True}
WIDTH = 8  # pixels of the made-up lines
CODE = {5: 20000, 6: 10000}  # a line of a pass holds this and its number in the pass's stretch


class Live(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def view(self, *passes):
        """The live picture of a strip's job of `passes`, their sensor files whole on the disk."""
        for n, p in enumerate(passes, 1):
            code = CODE[p["frame"]] + np.arange(p["lines"])
            code = code[::-1] if p.get("reverse") else code
            (self.dir / f"frame-{n}-sensor.raw").write_bytes(np.repeat(code, 2 * WIDTH * 3).astype("<u2").tobytes())
        chosen = [{"number": n, "window": [a, b, 872, 4294], "first_line": a, "lines": b - a, "exposure": 4, "sweep": [4]} for n, (a, b) in CUTS.items()]
        job = framesjob.FramesJob(self.dir, chosen, chosen, False, False, False, False, True, "", passes=list(passes))
        station = livepicture.LivePicture()
        station.scans, station._driver = self.dir, SimpleNamespace(io=SimpleNamespace(model=models.OF135I))
        view = framesjob.FramesView(station, job)
        view.line_bytes = 2 * WIDTH * 6
        view.starts = [0, *(view.line_bytes * e for e in itertools.accumulate(p["lines"] for p in passes))]
        view.open()
        station._raw["width"] = WIDTH
        return view

    def run_to(self, view, lines=None):
        """`lines` lines of the passes are in (all when not said)."""
        view.show_sensor_lines(view.starts[-1] if lines is None else lines * view.line_bytes)

    def strip(self, view, fine) -> dict:
        """What the strip shows: line of the scan -> code."""
        s, k = view.station, livepicture.fine_step(3600) if fine else livepicture.strip_step(3600)
        return {n * k: int(row[0, 1]) for n, row in enumerate(s._fine if fine else s._rows)}

    def expected(self, line: int) -> int:
        """As the finished scan has it: frame 6 from its first line on."""
        if 30195 <= line < 35871:
            return CODE[6] + line - 30195
        return CODE[5] + line - 25071 if 25071 <= line < 30195 else 0

    def check_whole(self, view):
        for fine in (False, True):
            for line, code in self.strip(view, fine).items():
                self.assertEqual(code, self.expected(line), f"line {line}, fine {fine}")
        rows, first, more, _ = view.station.raw_window(29900, 1000)
        self.assertEqual((first, len(rows), more), (29900, 1000, False))
        self.assertEqual(rows[:, 3, 1].tolist(), [self.expected(line) for line in range(29900, 30900)])

    def test_frame_5_after_frame_6(self):
        view = self.view(SIX, BACK, FIVE)
        self.run_to(view, SIX["lines"])
        for fine in (False, True):
            before = {line: code for line, code in self.strip(view, fine).items() if line >= 30195}
            self.run_to(view, SIX["lines"] + BACK["lines"] + 300 * (fine + 1))  # all of it still over frame 6, then past it
            now = self.strip(view, fine)
            self.assertEqual({line: now[line] for line in before}, before)
        self.run_to(view)
        self.check_whole(view)

    def test_the_other_order(self):
        view = self.view({**FIVE, "first_line": 25071, "reverse": False}, SIX)
        self.run_to(view)
        self.check_whole(view)

    def test_a_crop_of_frame_6_stays_whole_while_frame_5_comes(self):
        view = self.view(SIX, BACK, FIVE)
        self.run_to(view, SIX["lines"] + BACK["lines"] + 100)
        rows, first, more, _ = view.station.raw_window(30195, 600)
        self.assertEqual((first, len(rows), more), (30195, 600, False))
        self.assertEqual(rows[:, 0, 0].tolist(), [CODE[6] + n for n in range(600)])
        rows, first, more, _ = view.station.raw_window(30100, 600)  # its start and the end of frame 5, still to come
        self.assertEqual((first, len(rows), more), (30195, 505, True))

    def test_a_later_pass_of_frame_5_is_placed_on_its_first(self):
        """The rows held to find its place are compared with what the first pass read there, not with frame 6's."""
        view = self.view(SIX, BACK, FIVE, {**FIVE, "pass_of_frame": 1, "exposure": 5.1})
        self.run_to(view, SIX["lines"] + BACK["lines"] + FIVE["lines"])
        bases = []
        with mock.patch.object(livepicture, "place_shift", side_effect=lambda align, base: bases.append(base) or 0):
            self.run_to(view)
        kf = livepicture.fine_step(3600)
        self.assertEqual([int(bases[0][n][0, 1]) for n in range(3010, 3059)], [CODE[5] + n * kf - 25071 for n in range(3010, 3059)])
        self.assertEqual(len(bases), 1)
        self.check_whole(view)


class OnlyThere(unittest.TestCase):
    def test_which_plans_have_lines_of_two_frames(self):
        """Only those with the last frame by passes forward; every other pass is shown whole, as before."""
        met = 0
        for sweep, light, at in itertools.product(([4], [4, 6], [4, 6, 8]), (None, 1800), (None, 300, 9000, 20000, 26000, END)):
            frames = [frame(n, *sweep) for n in CUTS]
            for forward in (False, True):
                plan = framescan.from_where(frames, at, stay=True, infrared=light, forward_last=forward)
                until = {p["frame"]: livepicture.shown_until(plan, p) for p in plan if p["pass_of_frame"] >= 0}
                met += until[5] is not None
                self.assertEqual({f for f, line in until.items() if line is not None} - ({5} if forward else set()), set(), (sweep, light, at))
            for plan in ([] if at is None else [framescan.ultra_weave(frames, at, stay=True), framescan.preview_weave(frames, at, stay=True)]):
                self.assertEqual({livepicture.shown_until(plan, p) for p in plan}, {None})
        self.assertGreater(met, 0)

    def test_tonights_two(self):
        self.assertEqual((livepicture.shown_until([SIX, BACK, FIVE], FIVE), livepicture.shown_until([SIX, BACK, FIVE], SIX)), (30195, None))


if __name__ == "__main__":
    unittest.main()
