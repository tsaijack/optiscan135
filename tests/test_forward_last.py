"""Local addition (Film-scanner, 2026-12-24): the last frame of a strip on a 135i by passes forward only (framescan.from_where,
`forward_last`; framesjob.FramesJob.last_forward says when). Plans, and one run of them with the made-up scanner. A real one made
it on three strips that evening: the six frames at one exposure, with infrared. At several exposures none has."""

import itertools
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "tests")]
import framesjob  # noqa: E402
from optiscan import driver, framescan, models, session  # noqa: E402

END = session.pass_lines(3600)
CUTS = {1: (3565, 8677), 2: (8953, 14053), 3: (14329, 19417), 4: (19705, 24781), 5: (25069, 30145), 6: (30433, 35497)}  # 2026-12-23


def frame(number, *sweep) -> dict:
    a, b = CUTS[number]
    return {"number": number, "first_line": a - 200, "lines": b - a + 400, "sweep": list(sweep), "cut": [a, b, 872, 4294],
            "window": [a - 97, b - 97, 872, 4294], "pixels": [852, 4314]}


def kinds(plan) -> list:
    return [(p["frame"], "infrared" if p.get("infrared") else "crossing" if p.get("crossing") else p["exposure"], "back" if p.get("reverse") else "on")
            for p in plan]


class Plans(unittest.TestCase):
    def test_a_strip_after_its_preview(self):
        """Back over frame 6, on over it once for each light, back over it, and the others as ever."""
        frames = [frame(n, 4) for n in CUTS]
        plan = framescan.from_where(frames, END, stay=True, infrared=1800, forward_last=True)
        self.assertEqual(kinds(plan)[:5], [(6, "crossing", "back"), (6, 4, "on"), (6, "crossing", "back"), (6, "infrared", "on"), (5, "crossing", "back")])
        self.assertEqual(kinds(plan)[5:], kinds(framescan.from_where(frames[:5], END, stay=True, infrared=1800))[1:])

    def test_optiscan_of_the_last_two(self):
        plan = framescan.from_where([frame(5, 5.7, 8), frame(6, 5.1, 6.8)], END, stay=True, infrared=1800, forward_last=True)
        self.assertEqual(kinds(plan), [(2, "crossing", "back"), (2, 5.1, "on"), (2, "crossing", "back"), (2, 6.8, "on"), (2, "crossing", "back"),
                                       (2, "infrared", "on"), (1, "crossing", "back"), (1, 5.7, "back"), (1, 8, "on"), (1, "infrared", "back")])
        lines = {(p["at_line"], p["lines"] * (3600 // p.get("dpi", 3600))) for p in plan if p["frame"] == 2 and not p.get("reverse")}
        self.assertEqual(len(lines), 1)

    def test_only_the_last_frame_of_a_strip_after_a_preview(self):
        plans = lambda *a, **more: [framescan.from_where(*a, stay=True, infrared=1800, forward_last=way, **more) for way in (False, True)]  # noqa: E731
        five = [frame(n, 4) for n in range(1, 6)]
        for made in (plans(five, END), plans([frame(6, 4)], None), plans([frame(6, 4)], END, before=[{"exposure": 1, "lines": 5500}])):
            self.assertEqual(*made)

    def test_every_plan_can_be_made(self):
        """From wherever the holder stands: each pass begins where the last stopped, the last frame has no pass back, every colour pass
        has the whole of its frame, and the holder goes nowhere it was not in the preview (`ahead_of`)."""
        made = 0
        for chosen, one, last, infra, at in itertools.product(((1, 2, 3, 4, 5, 6), (5, 6), (6,), (1, 6)), ((4,), (3, 5)), ((4,), (3, 5), (3, 5, 8), (2, 3, 4, 6, 8)),
                                                              (None, 1800), (END, 33000, 30200, 15000, 3300)):
            frames = [frame(n, *(last if n == 6 else one)) for n in chosen]
            plan = framescan.from_where(frames, at, stay=True, infrared=infra, forward_last=True)
            if plan == framescan.from_where(frames, at, stay=True, infrared=infra):
                continue  # it cannot be kept near enough to where it is sent, by so many passes
            made += 1
            run = framescan.FramePasses(mock.Mock(model=models.OF135I), None, [{"first_line": 0, "lines": 3019, "exposure": 1.5, "dpi": 300, "home": True, "stay": True}],
                                        open_end=True, infrared=True)
            run._checked([{**p, "exposure": 1.5} if p.get("dpi") == 300 else p for p in plan], run.passes[-1])  # as Driver135i sends a crossing
            for p, ahead in zip(plan, framescan.ahead_of(plan)):
                span = p["lines"] * (3600 // p.get("dpi", 3600))
                self.assertEqual((p["first_line"], p["at_line"]), (at, at - span if p.get("reverse") else at))
                at = p["at_line"] if p.get("reverse") else at + span
                self.assertLessEqual(p["at_line"] + span + ahead, framescan.far_end() + framescan.PREVIEW_AHEAD + framescan.TURN_SLACK)
                if p["pass_of_frame"] >= 0:
                    cut = frames[p["frame"] - 1]["cut"]
                    self.assertTrue(p["at_line"] + ahead < cut[0] < cut[1] < p["at_line"] + span + ahead)
                if p["frame"] == len(frames) and (p["pass_of_frame"] >= 0 or p.get("infrared")):
                    self.assertFalse(p.get("reverse"))
                    self.assertLessEqual(at + framescan.HOME_LINES, END)  # room for the short pass after a cancel
        self.assertGreater(made, 100)

    def planned(self, *sweep, five=(), steps="", swings=True, **switch):
        """The passes of a job of frame 6 at the exposures `sweep` (and frame 5 at `five`), as the editor plans them."""
        chosen = [*([frame(5, *five)] if five else []), frame(6, *sweep)]
        with mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: steps, **switch}):
            if not switch:
                os.environ.pop(framesjob.FORWARD_VARIABLE, None)
            job = framesjob.FramesJob(Path("x"), chosen, chosen, False, False, False, False, True, "p", swings=swings)
            job.plan(END, 1800, [])
        return kinds(job.passes)

    def test_at_one_exposure_it_is_the_usual_order(self):
        back, on = [(1, 4, "back"), (1, "infrared", "on")], [(1, "crossing", "back"), (1, 4, "on"), (1, "crossing", "back"), (1, "infrared", "on")]
        for steps in ("", "reload,again", "forward"):
            self.assertEqual(self.planned(4, steps=steps), on)
            self.assertEqual(self.planned(4, steps=steps, swings=False), back)  # a scanner of another model
            self.assertEqual(self.planned(4, steps=steps, **{framesjob.FORWARD_VARIABLE: "0"}), back)  # switched off for a run
        self.assertEqual(self.planned(4, five=(4, 6))[:4], [(2, *p[1:]) for p in on])  # by the last frame's own exposures

    def test_at_several_it_waits_for_its_step(self):
        usual = self.planned(4, 6)
        self.assertEqual(usual, [(1, 4, "back"), (1, 6, "on"), (1, "infrared", "back")])
        self.assertEqual(self.planned(4, 6, steps="reload,again"), usual)
        self.assertEqual(self.planned(4, 6, steps="forward", **{framesjob.FORWARD_VARIABLE: "0"}), usual)
        self.assertEqual(self.planned(4, 6, steps="forward"), [(1, "crossing", "back"), (1, 4, "on"), (1, "crossing", "back"), (1, 6, "on"),
                                                               (1, "crossing", "back"), (1, "infrared", "on")])
        self.assertEqual(self.planned(4, 6, five=(4,)), self.planned(4, 6, five=(4,), **{framesjob.FORWARD_VARIABLE: "0"}))


class Run(unittest.TestCase):
    """The driver with tests/test_driver135i.py's scanner, which answers as the recordings do."""

    def setUp(self):
        import test_driver135i as made_up
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: "out,again,reload,ultra,forward"})
        patch.start()
        self.addCleanup(patch.stop)
        self.io = io = made_up.Unit()
        self.d = d = driver.Driver(report=lambda e: None, open_io=lambda: io, app_running=lambda: False, sleep=io.sleep, clock=io.clock)
        d.connect()
        d.log_dir, d.eject_button, d.infrared_separate = self.folder / "logs", True, True
        d.start()
        io.push()
        d.load(5, signalled=True)
        d.strip_preview(self.folder / "preview")
        self.before = len(io.passes)

    def plan(self) -> list:
        return framescan.from_where([frame(5, 4), frame(6, 4, 6)], self.d.strip_position, stay=True, infrared=1800, before=self.d.strip_passes, forward_last=True)

    def test_the_whole_of_it(self):
        plan = self.plan()
        self.assertEqual(kinds(plan)[1], (2, 4, "on"))
        self.d.strip_frames(self.folder / "frames", plan)
        made = self.io.passes[self.before:]
        self.assertEqual([(p["reverse"], p["infrared"], p["home"]) for p in made], [(bool(p.get("reverse")), bool(p.get("infrared")), False) for p in plan])
        last = plan[-1]
        self.assertEqual(self.d.strip_position, last["at_line"] + (0 if last.get("reverse") else last["lines"] * 2))
        self.d.strip_home()
        self.assertTrue(self.io.status() & 0x08)

    def test_cancelled_in_a_pass_on_over_the_last_frame_it_comes_home(self):
        plan = self.plan()

        def press(io):
            if len(io.passes) - self.before == 2:  # the first pass on has begun
                self.d.cancel()
                io.at_pass = None
        self.io.at_pass = press
        with self.assertRaises(driver.Stopped) as e:
            self.d.strip_frames(self.folder / "frames", plan)
        self.assertTrue(e.exception.cancelled and e.exception.home)
        self.assertEqual(self.io.where(), 0)


if __name__ == "__main__":
    unittest.main()
