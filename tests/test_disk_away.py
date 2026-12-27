"""The disk with the scans goes away while the editor is open, and comes back: what the person made is still there, the holder comes out,
and what is said names the disk and not a want of room. The disk is a folder that is renamed. Local addition (Film-scanner, 2026-12-27),
not upstream."""

import errno
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_driver135i as unit135i
import test_scanner
import test_server
from test_scanner import wait
import dust  # the tests above set the path to app/
import jsonfile
import openscan
import rolls
import rollstart
import scanner
import server
from clearing import No
from optiscan import driver


class Disk:
    """A folder that can be taken away and put back."""

    def __init__(self, folder: Path):
        self.folder, self.aside = Path(folder), Path(folder).with_name(Path(folder).name + "-away")

    def out(self):
        self.folder.rename(self.aside)

    def back(self):
        self.aside.rename(self.folder)


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scans = Path(tmp.name) / "scans"
        self.strip = self.scans / "20260101-000000"
        (self.strip / "dust-marks").mkdir(parents=True)
        self.disk = Disk(self.scans)
        p = mock.patch.object(scanner, "SCANS", self.scans)
        p.start()
        self.addCleanup(p.stop)
        self.assertFalse(scanner.away(self.scans))

    def put(self, name, doc):
        path = self.strip / name
        path.write_text(json.dumps(doc))
        return path

    def test_a_file_that_is_not_there_is_empty_and_one_out_of_reach_is_not(self):
        path = self.put("edit.json", {"a": 1})
        self.assertIsNone(jsonfile.text(self.strip / "none.json"))
        self.assertEqual(jsonfile.kept(self.strip / "none.json"), {})
        self.disk.out()
        for read in (jsonfile.text, jsonfile.look, jsonfile.kept):
            self.assertRaises(OSError, read, path)
        self.assertRaises(OSError, jsonfile.change, path, b=2)
        self.assertFalse(self.scans.exists())
        self.disk.back()
        jsonfile.change(path, b=2)
        self.assertEqual(json.loads(path.read_text()), {"a": 1, "b": 2})

    def test_a_file_that_is_held_is_not_written_over(self):
        path, read = self.put("scan.json", {"a": 1}), Path.read_text

        def held(p, *a, **k):
            if p == path:
                raise PermissionError(errno.EACCES, "in use", str(p))
            return read(p, *a, **k)
        with mock.patch.object(jsonfile.atomic, "WAITS", ()), mock.patch.object(Path, "read_text", held):
            self.assertRaises(PermissionError, jsonfile.change, path, b=2)
        self.assertEqual(json.loads(path.read_text()), {"a": 1})

    def test_a_damaged_file_is_put_aside_before_a_change(self):
        for said in ("{half", "[1]", ""):
            with self.subTest(said):
                path = self.strip / "scan.json"
                path.write_text(said)
                jsonfile.change(path, b=2)
                aside = list(self.strip.glob("scan-unreadable-*.json"))
                self.assertEqual(([p.read_text() for p in aside], json.loads(path.read_text())), ([said], {"b": 2}))
                aside[0].unlink()

    def scan(self):
        return SimpleNamespace(dir=self.strip, windows=[(0, 10, 0, 10)], labels=[1], ready=True, dpi=3600, width=5184)

    def test_the_marks_first_read_while_the_disk_is_away_are_still_there(self):
        marks = {"frames": {"1": {"window": [0, 10, 0, 10], "marks": [{"kind": "dust", "r": 5, "points": [[3, 3]]}]}}}
        path = self.put("dust-marks/marks.json", marks)
        scan = self.scan()
        with mock.patch.object(dust.mouldwork, "follow", return_value=False):
            self.disk.out()
            self.assertRaises(OSError, dust.marks_of, scan)
            self.disk.back()
            kept = dust.marks_of(scan)
            self.addCleanup(dust.forget, self.strip.resolve())
            self.assertEqual(kept.data["frames"]["1"]["marks"], marks["frames"]["1"]["marks"])
            kept.data["frames"]["2"] = {"marks": []}
            self.disk.out()
            self.assertRaises(OSError, kept.save)  # what is in memory stays
            self.disk.back()
            kept.save()
        self.assertEqual(sorted(json.loads(path.read_text())["frames"]), ["1", "2"])

    def test_damaged_marks_that_cannot_be_put_aside_are_left(self):
        path = self.strip / "dust-marks" / "marks.json"
        path.write_text("{half")
        with mock.patch.object(dust.atomic, "replace", side_effect=PermissionError(errno.EACCES, "in use")):
            self.assertRaises(OSError, dust.Marks, self.scan())
        self.assertEqual(path.read_text(), "{half")

    def test_a_strip_opened_while_the_disk_is_away_is_not_opened_empty(self):
        """The disk is back before the opening gets to the pass: the settings it did not see must not be taken for none."""
        path = self.put("edit.json", {"frames": {"1": {"cmy": [1, 2, 3]}}})
        self.disk.out()
        scan = openscan.Scan(self.strip, False)
        self.disk.back()
        self.assertEqual(scan.edits, {})
        with mock.patch.object(scan, "_load") as load, mock.patch("traceback.print_exc"):
            scan.load()
        load.assert_not_called()
        self.assertTrue(scan.error)
        # nor does the roll give it another start on that ground
        with mock.patch.object(rollstart, "opened", lambda folder: scan), mock.patch.object(rollstart, "anew"):
            seen = []
            rollstart._change(self.strip, lambda doc, edits: seen.append(edits))
        self.assertEqual(seen, [{"1": {"cmy": [1, 2, 3]}}])
        self.assertIsNone(openscan.Scan(self.strip, False).unread)
        self.assertEqual(json.loads(path.read_text())["frames"], {"1": {"cmy": [1, 2, 3]}})

    def test_a_strip_opened_while_the_disk_is_away_says_why(self):
        self.disk.out()
        scan = openscan.Scan(self.strip, False)
        with mock.patch("traceback.print_exc"):
            scan.load()
        self.disk.back()
        self.assertEqual(scan.error, scanner.GONE)

    def test_no_roll_is_made_in_a_folder_that_is_gone(self):
        self.disk.out()
        with self.assertRaises(No) as e:
            rolls.new(self.scans)
        self.assertEqual(str(e.exception), scanner.GONE)
        self.assertFalse(self.scans.exists())
        self.disk.back()
        self.assertTrue(rolls.new(self.scans))


class Settings(unittest.TestCase):
    ask = test_server.HttpTest.ask

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scans = Path(tmp.name) / "scans"
        self.disk = Disk(self.scans)
        for p in (mock.patch.object(scanner, "SCANS", self.scans), mock.patch.object(server.Handler, "scan", None)):
            p.start()
            self.addCleanup(p.stop)
        httpd = test_server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

    def inside(self):
        page = self.ask("GET", "/")[1].decode()
        return json.loads(page.split('id="prefs">', 1)[1].split("</script>", 1)[0])

    def put(self, doc):
        status, said = self.ask("PUT", "/api/prefs", body=json.dumps(doc).encode())
        return status, json.loads(said)

    def test_the_page_is_told_that_the_choices_cannot_be_read(self):
        self.assertEqual(self.inside(), {})  # a folder that never was there: nothing was chosen yet
        self.assertEqual(self.put({"film": "bw"})[0], 200)
        self.assertEqual(self.inside(), {"film": "bw"})
        self.disk.out()
        self.assertIsNone(self.inside())
        self.assertEqual(self.put({"step": 5}), (503, {"error": scanner.GONE}))
        self.assertEqual(self.ask("GET", "/api/prefs")[0], 503)
        self.assertFalse(self.scans.exists())
        self.disk.back()
        self.assertEqual(self.inside(), {"film": "bw"})

    def test_damaged_choices_are_put_aside(self):
        self.scans.mkdir()
        (self.scans / scanner.PREFS_FILE).write_text("{half")
        self.assertEqual(self.inside(), {})
        self.assertEqual(self.put({"step": 5})[0], 200)
        self.assertEqual([p.read_text() for p in self.scans.glob("editor-unreadable-*.json")], ["{half"])


class WithoutALog(unittest.TestCase):
    """The driver of a 135i, whose every step has its log in the scans folder."""

    allow, connected, load = (getattr(unit135i.OnAWholeUnit, name) for name in ("allow", "connected", "load"))

    @unit135i.locked
    def test_the_holder_comes_out_though_its_log_cannot_be_written(self):
        for how in ("gone", "refused"):
            with self.subTest(how), tempfile.TemporaryDirectory() as folder, mock.patch.object(tempfile, "tempdir", str(Path(folder) / "tmp")):
                (Path(folder) / "tmp").mkdir()
                self.folder = Path(folder) / "scans"
                self.folder.mkdir()
                self.allow(unit135i.ALL)
                io, d = self.connected()
                self.assertTrue(any((self.folder / "logs").rglob("*.log")))
                if how == "gone":
                    Disk(self.folder).out()
                    d.eject()
                    self.assertFalse(self.folder.exists())  # not made anew: it would lie on another disk
                else:
                    make = Path.mkdir

                    def mkdir(p, *a, **k):
                        if self.folder in p.parents:
                            raise OSError(errno.ENOSPC, "No space left on device", str(p))
                        return make(p, *a, **k)
                    with mock.patch.object(Path, "mkdir", mkdir):
                        d.eject()
                self.assertEqual(d.stage()["why"]["135i"], "started, holder")  # out as after any eject
                self.assertTrue(any((Path(folder) / "tmp" / "optiscan-135i").rglob("*eject*")))
                d.close()


class OnTheWay(test_scanner.Frames):
    """A scan whose disk goes away."""

    def lost(self, station, error):
        sim = station._driver

        def frames_(out, passes, **more):
            Disk(station.scans).out()
            stopped = driver.Stopped(str(driver.unwritable(error)), cancelled=True)
            stopped.home = True
            stopped.__cause__ = driver.unwritable(error)
            stopped.__cause__.__cause__ = error
            sim.strip_open, sim.state = False, "scanned"
            raise stopped
        return mock.patch.object(sim, "strip_frames", frames_)

    def test_the_message_names_the_disk_and_eject_still_works(self):
        station = self.previewed()
        with self.lost(station, OSError(errno.EINVAL, "The device is not connected")):
            self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False}))
            s = wait(station)
        text = s["error"]["text"]
        self.assertTrue(text.startswith(scanner.GONE), text)
        self.assertIn("the holder is back inside", text)
        self.assertNotIn("full", text)
        self.assertNotIn(scanner.ROOM, text)
        self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False}))
        self.assertEqual(wait(station)["error"], {"kind": "disk", "text": scanner.GONE})
        self.assertFalse(station.scans.exists())  # not made anew
        station.eject()
        s = wait(station)
        self.assertEqual((s["error"], s["holder"]), (None, False))
        Disk(station.scans).back()

    def test_full_and_lost_are_told_apart(self):
        full, lost = driver.unwritable(OSError(errno.ENOSPC, "No space")), driver.unwritable(OSError(errno.EINVAL, "gone"))
        self.assertEqual([(isinstance(e, driver.DiskLost), scanner.disk_full(e), "disk is full" in str(e)) for e in (full, lost)],
                         [(False, True, True), (True, False, False)])


if __name__ == "__main__":
    unittest.main()
