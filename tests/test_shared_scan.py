"""What reads and what changes the scan that is open do not cross, and what a person did stays with the scan it was done on
(app/strips.py, Handler.film_line, the ?scan= of the Dust page, joins.carry_settings): local addition (Film-scanner,
2026-12-23), after a review of the merge with upstream b68ac64."""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "tests")]
import dust  # noqa: E402
import joins  # noqa: E402
import openscan  # noqa: E402
import server  # noqa: E402
import strips  # noqa: E402
import test_read_infrared as bed  # noqa: E402
from optiscan import atomic  # noqa: E402

HAND = {"kind": "dust", "r": 4.0, "points": [[60.0, 60.0]]}


class Straightening(bed.Bed):
    def setUp(self):
        super().setUp()
        self.scan.labels = [2, 4, 6]  # three frames of the strip: the places of the scan are 1, 2, 3
        self.opened, self.done = [], [{"number": 6, "first": 0, "last": 1}]
        for name in ("straighten", "undo"):
            p = mock.patch.object(strips.drift, name, lambda folder: self.work())
            p.start()
            self.addCleanup(p.stop)
        self.worked = 0

    def work(self):
        self.worked += 1
        self.assertTrue(self.scan.straightening and self.scan.export_lock.locked())
        return self.done

    def press(self, what="straighten", open_now=None):
        said = []
        h = SimpleNamespace(json=lambda doc, status=200: said.append((status, doc)), cut_lock=threading.Lock(), scan=open_now or self.scan,
                            station=SimpleNamespace(snapshot=lambda: {"busy": False}))
        strips.route(h, "POST", [what], {}, self.scan, self.folder.parent, list, self.opened.append)
        self.assertFalse(h.cut_lock.locked() or strips._busy.locked() or self.scan.straightening)
        return said[0]

    def test_not_while_dust_or_an_export_reads_the_pass(self):
        self.marks.job["running"] = True
        self.assertEqual(self.press()[0], 409)
        self.marks.job["running"] = False
        with self.marks.mending:
            self.assertEqual(self.press()[0], 409)
        with self.scan.export_lock:
            self.assertEqual(self.press("undo")[0], 409)
            self.assertTrue(self.scan.export_lock.locked())  # that of the export is not let go
        self.assertEqual(self.press(open_now=object())[0], 409)
        self.assertEqual((self.worked, self.opened), (0, []))
        self.assertEqual(self.press()[0], 200)
        self.assertEqual((self.worked, self.opened, self.scan.export_lock.locked()), (1, [self.scan], False))

    def test_the_infrared_of_the_moved_frame_is_to_be_read_again_and_its_marks_are_told_of(self):
        for n in (1, 3):
            self.ask("POST", "read", str(n))
            self.ended()
        self.assertEqual(self.read()[:3], [True, False, True])
        status, said = self.press("undo")
        self.assertEqual((status, said["frames"], said["marked"]), (200, [6], [6]))  # frame 6 lies third in this scan
        self.assertEqual(self.read()[:3], [True, False, False])


class OfTheScanOpen(bed.Bed):
    def send(self, method, path, body=None):
        said = []
        h = SimpleNamespace(path=path, scan=self.scan, body=lambda *a: body or {}, json=lambda doc, status=200: said.append((status, doc)))
        with mock.patch.object(server.Handler, "scan", self.scan), mock.patch.object(server.Handler, "recut", lambda *a: said.append("anew")):
            h.recut = lambda *a: said.append("anew")
            h.film_line = lambda query: server.Handler.film_line(h, query)
            if path.startswith("/api/film-line"):
                server.Handler.film_line(h, dict([path.split("?")[1].split("=")]) if "?" in path else {})
            else:
                server.Handler.route(h, method)
        return said

    def test_marks_of_the_scan_before_are_not_written_into_this_one(self):
        self.assertEqual(self.send("PUT", "/api/dust/marks/1?scan=another", {"marks": [HAND]})[0][0], 409)
        self.assertEqual(self.marks.entry(1).get("marks", []), [])
        self.assertEqual(self.send("PUT", f"/api/dust/marks/1?scan={self.folder.name}", {"marks": [HAND]})[0][0], 200)
        self.assertEqual(len(self.marks.entry(1)["marks"]), 1)

    def test_no_dust_job_begins_while_the_strip_is_straightened(self):
        self.scan.straightening = True
        self.assertEqual(self.send("POST", "/api/dust/read/1")[0][0], 409)
        self.assertEqual(self.looked, [])

    def test_the_start_of_the_colours_waits_for_dust_and_is_of_the_scan_named(self):
        own = self.scan.own
        self.marks.job["running"] = True
        self.assertEqual(self.send("POST", "/api/film-line", {"own": not own})[0][0], 409)
        self.marks.job["running"] = False
        self.assertEqual(self.send("POST", "/api/film-line?scan=another", {"own": not own})[0][0], 409)
        self.assertEqual(self.scan.own, own)
        self.assertEqual(self.send("POST", f"/api/film-line?scan={self.folder.name}", {"own": not own}), ["anew", (200, {"anew": True})])


class Colours(bed.Bed):
    def test_the_table_has_a_picture_for_each_start(self):
        was = self.scan.table_key()
        self.scan.own = not self.scan.own
        self.assertNotEqual(self.scan.table_key(), was)

    def test_the_previews_of_frames_that_stayed_are_read_back(self):
        self.assertTrue(self.scan.own)
        self.assertTrue(self.scan.kept.wait(20))
        lines = json.loads((self.scan.cache / f"meta-{self.scan.ktag()}.json").read_text())["lines"]
        self.assertEqual(set(self.scan._donors(self.scan.dpi, lines)), {tuple(w) for w in self.scan.windows})

    def test_the_filters_of_both_starts_follow_their_frames(self):
        with tempfile.TemporaryDirectory() as t:
            base, out = Path(t) / "a", Path(t) / "b"
            base.mkdir(), out.mkdir()
            (base / "film-line.json").write_text(json.dumps({"own": False, "cmy": {"1": [1, 0, 0], "2": [2, 0, 0]}}))
            joins.carry_settings(base, out, [4, 6], [2, 4, 6])
            self.assertEqual(json.loads((out / "film-line.json").read_text()), {"own": False, "cmy": {"2": [1, 0, 0], "3": [2, 0, 0]}})


class StillOpen(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "only Windows refuses")
    def test_a_file_in_use_is_left_and_one_that_is_gone_is_no_fault(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "frame-1.raw"
            p.write_bytes(b"x")
            with open(p, "rb"):
                self.assertFalse(atomic.remove(p, seconds=0.1))
            self.assertTrue(atomic.remove(p) and atomic.remove(p, missing_ok=True))


if __name__ == "__main__":
    unittest.main()
