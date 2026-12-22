"""The infrared of a scan is read when the person asks for it (app/dust.py `start_read`, `read_all`; the Dust page's "Read this
frame" and "Read all frames"): local addition (Film-scanner, 2026-12-22), not upstream. Opening a frame reads nothing; what was
read, and what the person set, is left alone; the pictures and the Export window say where it was not read."""

import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dust  # noqa: E402
import test_dustexport as bed  # noqa: E402

WAIT = 20
HAND = {"kind": "dust", "r": 4.0, "points": [[60.0, 60.0]]}
FOUND = {"kind": "dust", "r": 5.0, "points": [[280.5, 102.5]], "ir": True}


class Bed(bed.Bed):
    """The made-up pass of six frames with an infrared picture beside it; what is found in it is given here."""

    def setUp(self):
        super().setUp()
        np.zeros((self.folder / "pass.raw").stat().st_size // 6, "<u2").tofile(self.folder / "infrared.raw")
        self.looked = []
        p = mock.patch.object(dust.Marks, "infrared_found", lambda m, n, s=None: (self.looked.append(n), self.while_looking(n), [dict(FOUND)])[2])
        p.start()
        self.addCleanup(p.stop)

    def while_looking(self, n):
        pass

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

    def read(self):
        return [self.ask("GET", "states")[1]["infrared_read"][n] for n in range(1, 7)]


class Opening(Bed):
    def test_nothing_is_read_put_in_or_begun_ahead(self):
        before = threading.active_count()
        for n in ("1", "4"):
            code, kept = self.ask("GET", "marks", n)
            self.assertEqual((code, kept["marks"], kept["infrared_read"]), (200, [], False))
        self.assertEqual((self.looked, threading.active_count()), ([], before))
        self.assertEqual(self.ask("GET", "frame", "1.jpg")[0], 200)
        self.assertEqual(self.looked, [])
        self.assertFalse(self.marks.file.exists())
        self.assertEqual(self.read(), [False] * 6)
        self.assertEqual(self.ask("GET", "info")[1]["infrared_read"], {n: False for n in range(1, 7)})

    def test_there_is_nothing_to_read_without_infrared_or_on_black_and_white_film(self):
        with mock.patch.object(type(self.scan), "bw", True):
            self.assertEqual(self.read(), [None] * 6)
            self.assertEqual(self.ask("POST", "read", "1")[0], 404)
            self.ask("POST", "read")
            self.assertEqual((self.ended()["batch"]["of"], self.looked), (0, []))
        (self.folder / "infrared.raw").unlink()
        self.assertEqual(self.read(), [None] * 6)
        self.assertEqual((self.ask("POST", "read")[0], self.ask("POST", "read", "1")[0]), (404, 404))


class Reading(Bed):
    def test_this_frame(self):
        self.marks.put(2, {"marks": [HAND], "read": False})
        self.assertEqual(self.ask("POST", "read", "2"), (200, {"started": 2}))
        job = self.ended()
        self.assertEqual((job["what"], job["error"], job["batch"]), ("read", None, None))
        self.assertEqual(self.ask("GET", "marks", "2")[1]["marks"], [HAND, FOUND])  # beside the hand mark
        self.assertEqual(self.read(), [False, True, False, False, False, False])
        self.ask("POST", "read", "2")
        self.ended()
        self.assertEqual(self.looked, [2])  # once

    def test_all_frames_but_those_read_which_stay_as_the_person_left_them(self):
        m = self.marks
        m.infrared_once(3)
        m.put(3, {"marks": [HAND], "level": 12, "grow": 6, "read": True})  # the infrared mark rubbed out, a level set
        was = json.dumps(m.entry(3))
        self.assertEqual(self.ask("POST", "read"), (200, {"started": "all"}))
        job = self.ended()
        self.assertEqual(job["batch"], {"of": 5, "at": 5, "read": [1, 2, 4, 5, 6], "repaired": [], "already": [3], "unmarked": [], "failed": []})
        self.assertEqual(json.dumps(m.entry(3)), was)
        self.assertEqual((self.read(), self.looked), ([True] * 6, [3, 1, 2, 4, 5, 6]))
        json.dumps(job)

    def test_it_is_read_on_request_when_infrared_is_switched_off_for_the_next_scan(self):
        (self.scans / "editor.json").write_text(json.dumps({"infrared": False}))
        self.assertIsNone(self.marks.infrared_once(1))  # by itself: not
        self.ask("POST", "read", "1")
        self.ended()
        self.assertEqual(self.looked, [1])

    def test_stop_keeps_the_frame_it_was_at_and_reads_no_other(self):
        self.while_looking = lambda n: self.ask("POST", "stop") if n == 2 else None
        self.marks.start_read()
        job = self.ended()
        self.assertEqual((job["stopped"], job["batch"]["read"]), (True, [1, 2]))
        self.assertEqual(self.read(), [True, True, False, False, False, False])

    def test_a_frame_that_cannot_be_read_does_not_end_the_others(self):
        def broken(n):
            if n == 2:
                raise ValueError("no such thing")
        self.while_looking = broken
        with mock.patch("traceback.print_exc"):
            self.marks.start_read()
            batch = self.ended()["batch"]
        self.assertEqual((batch["read"], batch["failed"]), ([1, 3, 4, 5, 6], [{"frame": 2, "why": "no such thing"}]))
        self.assertIs(self.marks.infrared_read(2), False)

    def test_a_stroke_on_a_page_that_has_not_heard_of_it_does_not_drop_the_marks(self):
        self.marks.infrared_once(1)
        self.ask("PUT", "marks", "1", body={"marks": [HAND], "read": False})
        self.assertEqual(self.marks.entry(1)["marks"], [HAND, FOUND])
        self.ask("PUT", "marks", "1", body={"marks": [HAND], "read": True})  # rubbed out by the person
        self.assertEqual(self.marks.entry(1)["marks"], [HAND])


class RepairAll(Bed):
    def test_it_reads_nothing_and_repairs_only_what_is_marked(self):
        m = self.marks
        m.infrared_once(2)
        m.put(3, {"marks": [HAND], "read": False})
        m.put(4, {"marks": [HAND], "read": False})
        m.repair(3)  # by hand only
        self.looked.clear()
        m.start_all()
        batch = self.ended()["batch"]
        self.assertEqual((batch["read"], batch["repaired"], batch["already"], batch["unmarked"], self.looked), ([], [2, 4], [3], [1, 5, 6], []))
        self.assertEqual((m.entry(3)["marks"], m.entry(4)["marks"]), ([HAND], [HAND]))
        self.assertEqual(self.read(), [False, True, False, False, False, False])

    def test_hand_marks_of_a_frame_that_was_cut_anew_are_not_put_aside_by_it(self):
        m = self.marks
        m.put(2, {"marks": [HAND], "read": False})
        was = json.dumps(m.entry(2))
        now = m.geometry
        with mock.patch.object(dust.Marks, "geometry", lambda m, n, s=None: {**now(n, s), "window": [v + 40 for v in now(n, s)["window"]]}):
            m.start_all()
            batch = self.ended()["batch"]
        self.assertEqual(([f["frame"] for f in batch["failed"]], self.looked), ([2], []))
        self.assertIn("cut anew", batch["failed"][0]["why"])
        self.assertEqual(json.dumps(m.entry(2)), was)


class Page(unittest.TestCase):
    def test_the_words_are_there(self):
        read = lambda name: (ROOT / "app" / "static" / name).read_text(encoding="utf-8")  # noqa: E731
        page = read("dust.html")
        for word in ('id="ir-read"', 'id="ir-read-all"', 'id="ir-stop"', "'IR ✓' : 'IR not read'", "has not been read: only what you marked", "read: irRead"):
            self.assertIn(word, page)
        self.assertIn('id="ex-unread"', read("index.html"))
        self.assertIn("Infrared not read in frame", read("repaired.js"))


if __name__ == "__main__":
    unittest.main()
