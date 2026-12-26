"""Repair all and Stop of the Dust tab (app/dust.py `repair_all`, `stop`; app/static/dust.html): local addition
(Film-scanner, 2026-12-22), not upstream. Stop leaves the frame it was at as it was and keeps those before it; what is
repaired as it is marked now is passed over; a frame that fails does not end the others. On the made-up 300 dpi pass of
tests/test_dustexport.py, with a fill that is not the model."""

import json
import re
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dust  # noqa: E402
import test_dustexport as bed  # noqa: E402

WAIT = 20
MARKS = {"marks": [bed.MARK, bed.FAR]}  # two pieces: two runs of the fill


class Bed(bed.Bed):
    def ask(self, method, *parts, body=None):
        h = bed.Handler(body)
        dust.route(h, method, list(parts), self.scan)
        return h.sent

    def ended(self):
        until = time.time() + WAIT
        while self.marks.job["running"] and time.time() < until:
            time.sleep(0.01)
        self.assertFalse(self.marks.job["running"])
        return self.ask("GET", "repair")[1]

    def files(self):
        return {p.name: p.read_bytes() for p in self.marks.out.iterdir()}

    def stop_at(self, call):
        """The fill presses Stop in its run number `call`, as a person would while the model is at work."""
        def fill(tile, hidden):
            if self.calls + 1 == call:
                self.stopped = self.ask("POST", "stop")
            return self.fill(tile, hidden)
        self.marks.fill = fill


class All(Bed):
    def test_every_marked_frame_is_repaired_in_its_order(self):
        for n in (3, 1):
            self.marks.put(n, MARKS)
        order, repair = [], dust.Marks.repair
        with mock.patch.object(dust.Marks, "repair", lambda m, n: (order.append(n), repair(m, n))[1]):
            self.assertEqual(self.ask("POST", "repair"), (200, {"started": "all"}))
            job = self.ended()
        self.assertEqual(order, [1, 3])
        self.assertIsNone(job["error"])
        self.assertFalse(job["stopped"])
        self.assertEqual(job["batch"], {"of": 6, "at": 6, "read": [], "repaired": [1, 3], "already": [], "unmarked": [2, 4, 5, 6], "failed": []})
        self.assertEqual(self.ask("GET", "info")[1]["repaired"], [1, 3])
        json.dumps(job)

    def test_what_is_repaired_as_it_is_marked_now_is_passed_over(self):
        m = self.marks
        for n in (1, 2, 3):
            m.put(n, MARKS)
            m.repair(n)
        m.put(2, {"marks": [bed.MARK]})  # marked otherwise since
        self.scan.put_settings(3, {**self.scan.settings(3), "rotation": 90})  # developed otherwise since
        self.assertEqual([m.is_current(n) for n in (1, 2, 3, 4)], [True, False, False, False])
        self.calls = 0
        self.assertTrue(m.start_all())
        batch = self.ended()["batch"]
        self.assertEqual((batch["already"], batch["repaired"]), ([1], [2, 3]))
        self.assertTrue(all(m.is_current(n) for n in (1, 2, 3)))
        self.calls = 0
        m.start_all()
        self.assertEqual((self.ended()["batch"]["already"], self.calls), ([1, 2, 3], 0))

    def test_a_patch_the_export_made_of_other_marks_does_not_pass_for_the_repair_of_the_page(self):
        m = self.marks
        m.put(1, MARKS)
        m.repair(1)
        m.put(1, {"marks": [bed.MARK]})
        self.export()  # makes the patch of the marks of now; repaired-1.jpg still shows those before
        self.assertFalse(m.is_current(1))
        self.calls = 0
        m.repair(1)
        self.assertEqual(self.calls, 0)  # the patch is taken, the pictures are written from it
        self.assertTrue(m.is_current(1))

    def test_a_frame_that_fails_is_noted_and_the_next_one_is_repaired(self):
        for n in (1, 2, 3):
            self.marks.put(n, MARKS)
        repair = dust.Marks.repair

        def broken(m, n):
            if n == 2:
                raise ValueError("no such thing")
            repair(m, n)
        with mock.patch.object(dust.Marks, "repair", broken), mock.patch("traceback.print_exc"):
            self.marks.start_all()
            job = self.ended()
        self.assertIsNone(job["error"])
        self.assertEqual((job["batch"]["repaired"], job["batch"]["failed"]), ([1, 3], [{"frame": 2, "why": "no such thing"}]))

    def test_why_a_frame_failed_stays_in_its_record_until_it_is_repaired(self):
        self.marks.put(1, MARKS)
        self.marks.fill = mock.Mock(side_effect=OSError("the disk is full"))
        with self.assertRaises(OSError):
            self.marks.repair(1)
        noted = self.kept_file()["frames"]["1"]["repair_failed"]
        self.assertEqual(noted, {"why": "the disk is full", "of": self.marks.patch_key(1, self.marks.settings(1))[1]})
        self.marks.fill = self.fill
        self.marks.repair(1)
        self.assertNotIn("repair_failed", self.kept_file()["frames"]["1"])

    def test_the_infrared_is_never_read_by_it(self):
        self.marks.put(1, MARKS)
        with mock.patch.object(dust.Marks, "infrared_once", side_effect=AssertionError("read")):
            self.marks.start_all()
            batch = self.ended()["batch"]
        self.assertEqual((batch["repaired"], batch["failed"]), ([1], []))

    def test_without_the_model_it_is_said_once_and_nothing_is_developed(self):
        self.marks.put(1, MARKS)
        self.marks.fill = None
        self.lama.side_effect = dust.NotRepaired(r"no model at all, C:\some where\local\lama.onnx (of huggingface.co/Carve/LaMa)")
        with mock.patch("traceback.print_exc"):
            self.marks.start_all()
            job = self.ended()
        self.assertEqual(job["error"], "no model at all, lama.onnx (of huggingface.co/Carve/LaMa)")  # as the line of state has it
        self.assertFalse((self.marks.out / "frame-1.npy").exists())

    def test_one_job_at_a_time(self):
        self.marks.job["running"] = True
        self.assertEqual(self.ask("POST", "repair")[0], 409)


class Stop(Bed):
    def test_the_frame_it_is_at_stays_as_it_was_and_those_before_are_kept(self):
        for n in (1, 2, 3):
            self.marks.put(n, MARKS)
        self.stop_at(3)  # the first run for frame 2
        self.marks.start_all()
        job = self.ended()
        self.assertEqual(self.stopped, (200, {"stopping": True}))
        self.assertEqual(self.calls, 3)  # no run of the model after it
        self.assertEqual((job["stopped"], job["error"], job["batch"]["repaired"], job["batch"]["failed"]), (True, None, [1], []))
        self.assertEqual([self.marks.is_current(n) for n in (1, 2, 3)], [True, False, False])
        names = set(self.files())
        self.assertFalse({"patch-2.npz", "repaired-2.jpg", "repaired-2.tif", "fills-2.npz"} & names, names)
        self.assertFalse([n for n in names if n.endswith(".tmp")])
        self.assertNotIn("repaired", self.kept_file()["frames"]["2"])
        self.marks.fill = self.fill  # and it can be gone on with
        self.marks.start_all()
        batch = self.ended()["batch"]
        self.assertEqual((batch["already"], batch["repaired"]), ([1], [2, 3]))

    def test_a_repair_made_before_is_still_there_when_the_next_one_is_stopped(self):
        m = self.marks
        m.put(1, {"marks": [bed.MARK]})
        m.repair(1)
        m.put(1, MARKS)
        before = self.files()
        self.calls = 0
        self.stop_at(1)
        m.start_repair(1)
        job = self.ended()
        self.assertTrue(job["stopped"])
        self.assertIsNone(job["batch"])
        self.assertEqual(self.files(), before)  # byte for byte
        self.assertTrue(m.is_repaired(1))

    def test_a_frame_that_is_being_developed_is_given_up(self):
        self.marks.put(1, MARKS)
        real, asked = dust.develop.developed, []

        def developed(*args, **more):
            asked.append(self.ask("POST", "stop"))
            return real(*args, **more)
        with mock.patch.object(dust.develop, "developed", developed):
            self.marks.start_repair(1)
            self.assertTrue(self.ended()["stopped"])
        self.assertEqual((len(asked), self.calls), (1, 0))
        self.assertEqual(set(self.files()), {"marks.json"})
        self.assertTrue(self.marks.making(1).acquire(timeout=1))  # and its lock let go
        self.marks.making(1).release()

    def test_one_that_waits_for_the_export_stops_without_it_and_the_export_goes_on(self):
        m = self.marks
        m.put(1, MARKS)
        m.words(1)
        with m.mending:  # an export has it
            m.start_repair(1)
            until = time.time() + WAIT
            while m.job["step"] != "waiting" and time.time() < until:
                time.sleep(0.01)
            self.assertEqual(m.job["step"], "waiting")
            self.assertTrue(m.stop())
            self.assertTrue(self.ended()["stopped"])
        self.assertFalse(m.mending.locked())
        m.job["stopping"] = True  # whatever the page was told: an export asks nobody
        self.assertGreater(len(self.picture()), 0)
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})

    def test_there_is_nothing_to_stop_but_a_repair(self):
        self.assertEqual(self.ask("POST", "stop"), (200, {"stopping": False}))
        self.marks.job.update({"running": True, "what": "infrared"})
        self.assertEqual(self.ask("POST", "stop"), (200, {"stopping": False}))
        self.marks.job["running"] = False
        self.marks.put(1, MARKS)
        self.marks.start_repair(1)  # a Stop of before does not end the next repair
        self.assertFalse(self.ended()["stopped"])
        self.assertTrue(self.marks.is_current(1))


class MarkedMeanwhile(Bed):
    def test_the_patch_is_of_the_marks_its_key_names(self):
        """With "Repair all" at work for minutes a frame may be marked just as its turn comes."""
        m = self.marks
        m.put(1, {"marks": [bed.MARK]})
        words = m.words(1)

        def frame():  # called between the first look at the marks and the mask
            m.put(1, MARKS)
            return words
        got = m.patch(1, m.settings(1), frame)
        self.assertEqual((got["marks"], self.calls), (2, 2))
        self.assertIsNotNone(m.kept_patch(1, m.settings(1)))


class OneRunAtATime(unittest.TestCase):
    def test_two_folders_do_not_ask_the_model_at_once(self):
        import numpy as np
        at, most = [0], [0]

        class Session:
            def get_providers(self):
                return ["DmlExecutionProvider"]

            def run(self, _, asked):
                at[0] += 1
                most[0] = max(most[0], at[0])
                time.sleep(0.02)
                at[0] -= 1
                return [asked["image"]]
        with mock.patch.object(dust, "_lama", Session()):
            fill = dust.lama()
            threads = [threading.Thread(target=fill, args=(np.zeros((8, 8, 3), np.float32), np.zeros((8, 8), bool))) for _ in range(4)]
            [t.start() for t in threads]
            [t.join(WAIT) for t in threads]
        self.assertEqual(most[0], 1)


class Page(unittest.TestCase):
    def test_the_page_has_both_buttons_and_follows_a_repair_that_ran_before_it_was_opened(self):
        page = (ROOT / "app" / "static" / "dust.html").read_text(encoding="utf-8")
        for word in ('id="repair-all"', 'id="stop"', 'id="all-note"', "$('repair-all').onclick = () => repair(true)", "$('stop').onclick = stop"):
            self.assertIn(word, page)
        start = page[page.index("(async () => { info = await get('info');"):]
        self.assertIn("job = await get('repair')", start)
        self.assertIn("if (running()) follow(false);", start)
        said = re.search(r"const STEPS = \{(.*?)\};", page).group(1)
        for step in re.findall(r'step\("(\w+)"\)', (ROOT / "app" / "dust.py").read_text(encoding="utf-8")):
            self.assertTrue(step == "mending" or f"{step}:" in said, step)  # every step has its words


if __name__ == "__main__":
    unittest.main()
