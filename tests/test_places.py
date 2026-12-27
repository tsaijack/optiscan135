"""Where the scans are kept (app/places.py): one place at a time, a roll in one of them only, the settings that go along, and an editor that
opens without the disk of the scans. Every disk is a folder of the test; one that is away is renamed. Local addition (Film-scanner,
2026-12-27), not upstream."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_server  # it sets the path to app/
from test_disk_away import Disk
import desk
import places
import rolls
import scanner
import server

PREFS = scanner.PREFS_FILE
STRIP = "20260101-000000"


class Base(unittest.TestCase):
    ask = test_server.HttpTest.ask

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.home, self.d = self.dir / "home", self.dir / "D" / "scans"
        self.file, self.disk = self.dir / "scans-folder.txt", Disk(self.dir / "D")
        self.home.mkdir()
        self.d.mkdir(parents=True)
        self.station = scanner.Station(lambda report: None, self.d)
        for p in (mock.patch.multiple(places, FILE=None, LIST=None, _known=[], _sizes={}), mock.patch.object(scanner, "SCANS", self.d),
                  mock.patch.multiple(scanner, _seen=set(), _held=set()), mock.patch.object(Path, "home", return_value=self.home),
                  mock.patch.multiple(server, SETTINGS_FILE=None, DEFAULT_SCANS=None), mock.patch.object(server.rollstart, "late"),
                  mock.patch.multiple(server.Handler, station=self.station, scan=None, early=None, earlier=None, handed=None, create=True),
                  mock.patch.object(server.Handler, "desk", desk.Desk(lambda: server.Handler.scan))):
            p.start()
            self.addCleanup(p.stop)
        httpd = test_server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

    def start(self):
        """As server.py --scans-file does it."""
        scanner._seen, scanner._held = set(), set()  # another run of the program
        scanner.SCANS = places.begin(places.named(self.file), self.file, self.file)
        self.station.scans = scanner.SCANS

    def filled(self, folder, roll="Summer", **prefs):
        (folder / STRIP).mkdir(parents=True)
        (folder / STRIP / "pass.raw").write_bytes(bytes(10368 * 3))
        (folder / PREFS).write_text(json.dumps(prefs))
        return rolls.new(folder, roll, [STRIP])

    def go(self, body, expect=200):
        status, said = self.ask("POST", "/api/scans/folder", body=json.dumps(body).encode())
        said = json.loads(said)
        self.assertEqual(status, expect, said)
        return said

    def about(self):
        return json.loads(self.ask("GET", "/api/scans/folder")[1])

    def prefs(self, folder):
        return json.loads((folder / PREFS).read_text())


class AnotherPlace(Base):
    def setUp(self):
        super().setUp()
        self.roll = self.filled(self.d, step=5, film="bw", rolls={"into": "x"})
        self.file.write_text(self.d.as_posix())
        self.start()
        self.c = self.dir / "C" / "scans"

    def tree(self, folder):
        return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    def test_a_roll_stays_whole_where_it_is_and_the_next_strip_goes_into_the_new_place(self):
        before = self.tree(self.d)
        self.assertTrue(self.go({"path": str(self.c)})["kept"])
        self.assertEqual(self.tree(self.d), before)  # nothing moved, copied or changed
        self.assertEqual((scanner.SCANS, self.station.scans), (self.c, self.c))
        self.assertEqual(rolls.listed(self.c), [])
        self.assertEqual(self.station._new_folder().parent, self.c)
        self.assertEqual(places.named(self.file), self.c)  # for the next start
        self.assertEqual([(o["full"], o["there"], o["rolls"]) for o in self.about()["others"]], [(str(self.d), True, 1)])
        self.go({"place": str(self.d)})
        self.assertEqual([r["strips"] for r in rolls.listed(scanner.SCANS)], [[STRIP]])

    def test_the_settings_go_along_but_not_the_roll_of_the_next_strip(self):
        self.go({"path": str(self.c)})
        self.assertEqual(self.prefs(self.c), {"step": 5, "film": "bw"})
        (self.c / PREFS).write_text(json.dumps({"step": 20, "rolls": {"into": "y"}}))
        self.go({"place": str(self.d)})
        self.assertEqual(self.prefs(self.d), {"step": 20, "rolls": {"into": "x"}})
        self.assertEqual(json.loads((self.d / places.BEFORE).read_text())["film"], "bw")  # what was there is not lost
        self.go({"place": str(self.c)})
        self.assertEqual(self.prefs(self.c)["rolls"], {"into": "y"})

    def test_settings_that_cannot_be_read_there_are_left(self):
        self.go({"path": str(self.c)})
        (self.d / PREFS).write_text('{"step": 1}')
        with mock.patch.object(places.jsonfile, "kept", side_effect=PermissionError(13, "in use")), mock.patch("builtins.print"):
            self.assertEqual(self.go({"place": str(self.d)})["not_copied"], [PREFS])
        self.assertEqual(self.prefs(self.d), {"step": 1})

    def test_a_page_of_the_place_before_writes_nothing_into_the_new_one(self):
        page = self.ask("GET", "/")[1].decode()
        key = page.split('data-place="', 1)[1].split('"', 1)[0]
        self.assertEqual(self.ask("PUT", f"/api/prefs?place={key}", body=b'{"step": 7}')[0], 200)
        self.go({"path": str(self.c)})
        self.assertEqual(self.ask("PUT", f"/api/prefs?place={key}", body=b'{"step": 9}')[0], 409)
        self.assertEqual(self.prefs(self.c)["step"], 7)

    def test_not_while_something_works_on_a_strip(self):
        scan = mock.Mock(dir=self.d / STRIP, ready=False, error=None, dropped=False, dust_marks=None)
        server.Handler.desk.scans[scan.dir] = scan
        with mock.patch.object(server.Handler.desk, "tidy"):
            self.assertIn("A strip is being", self.go({"path": str(self.c)}, 409)["error"])
            self.assertFalse(self.c.exists())
            scan.ready, scan.export_lock = True, threading.Lock()
            self.go({"path": str(self.c)})
        self.assertEqual((scan.dropped, server.Handler.desk.scans), (True, {}))  # it lies in the place left behind
        with mock.patch.object(self.station, "snapshot", return_value={"busy": "scan"}):
            self.go({"place": str(self.d)}, 409)
        self.assertEqual(scanner.SCANS, self.c)

    def test_a_folder_with_other_things_gets_one_of_its_own(self):
        pictures = self.dir / "pictures"
        pictures.mkdir()
        self.assertEqual(places.picked(pictures, self.d), pictures)  # empty
        (pictures / "cat.jpg").write_bytes(b"")
        with mock.patch.object(server.desktop, "choose_folder", return_value=pictures):
            self.assertEqual(self.go({})["full"], str(pictures / places.INSIDE))
        for no in (self.d / STRIP, pictures / places.INSIDE / "x"):
            self.assertRaises(places.No, places.picked, no, pictures / places.INSIDE)
        self.assertEqual(places.picked(self.d, self.c), self.d)

    def test_the_archive_of_a_roll_is_no_place(self):
        archive = self.home / "archive" / "Summer"
        scans = archive / "scans"
        self.filled(scans, step=1)
        (archive / "darkroom").mkdir()
        (archive / "archive-v2.json").write_text("{")  # what it says does not matter
        places.now(scans, used=True)  # as it was taken before
        places.now(self.d)
        before = self.tree(archive)
        with mock.patch.object(server.desktop, "choose_folder") as chosen, mock.patch.object(server, "DEFAULT_SCANS", scans):
            for folder in (archive, scans, scans / "rolls", archive / "new"):
                chosen.return_value = folder
                for body in ({}, {"path": str(folder)}):
                    self.assertIn("Open archived roll", self.go(body, 400)["error"], (folder, body))
            self.go({"default": True}, 400)
            self.go({"place": str(scans)}, 409)
        self.assertEqual((self.about()["others"], places.this_computer(self.c)), ([], self.c))
        self.assertEqual((self.tree(archive), (archive / "new").exists(), scanner.SCANS), (before, False, self.d))
        # the folder that the archives lie in holds other things
        self.assertEqual(places.picked(archive.parent, self.d), archive.parent / places.INSIDE)

    def test_a_stop_in_the_middle_leaves_the_place_before(self):
        with mock.patch.object(places, "written", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            handler = SimpleNamespace(json=lambda *a: a, none_open=lambda: None)
            server.Handler.scans_folder(handler, {"path": str(self.c)})
        self.start()
        self.assertEqual((scanner.SCANS, self.prefs(self.d)["step"]), (self.d, 5))

    def test_room_for_strips(self):
        with mock.patch.object(places.shutil, "disk_usage", return_value=SimpleNamespace(free=int(places.SPARE + 10.5 * places.STRIP))):
            self.assertEqual(places.room(self.dir / "new"), 10)  # none there to measure
            with mock.patch.object(places, "_size", return_value=int(places.STRIP / 2)):
                self.assertEqual(places.room(self.d), 21)
                (self.d / STRIP / "scan.json").write_text('{"dpi": 300}')
                self.assertEqual(places.room(self.d), 10)  # a preview is no measure
        with mock.patch.object(places.shutil, "disk_usage", return_value=SimpleNamespace(free=100)):
            self.assertEqual(places.room(self.d), 0)


class WithoutTheDisk(Base):
    def setUp(self):
        super().setUp()
        self.filled(self.d, step=5)
        self.file.write_text(self.d.as_posix())
        self.start()
        self.ask("PUT", "/api/prefs", body=b'{"step": 6}')

    def test_the_editor_starts_and_says_so(self):
        self.disk.out()
        self.start()
        about = self.about()
        self.assertEqual((about["there"], about["full"], about["room"]), (False, str(self.d), None))
        self.assertTrue(about["here"])
        self.assertEqual(self.ask("GET", "/")[0], 200)
        self.assertEqual(self.ask("GET", "/api/rolls")[0], 200)
        self.assertEqual(self.ask("PUT", "/api/prefs", body=b'{"step": 1}')[0], 503)
        self.assertRaises(OSError, self.station._new_folder)
        self.assertFalse(self.d.exists())
        self.disk.back()
        self.assertTrue(json.loads(self.ask("GET", "/api/scans/there")[1])["there"])
        self.assertEqual(self.prefs(self.d), {"step": 6})

    def test_another_disk_with_the_same_folder_is_not_taken_for_it(self):
        self.disk.out()
        self.d.mkdir(parents=True)
        self.start()
        self.assertFalse(self.about()["there"])
        self.assertEqual(self.ask("PUT", "/api/prefs", body=b'{"step": 1}')[0], 503)
        self.assertEqual(list(self.d.iterdir()), [])

    def test_scan_to_this_computer_and_back(self):
        self.disk.out()
        self.start()
        here = self.home / "OptiScan"
        self.assertEqual(self.go({"here": True})["full"], str(here))
        self.assertEqual(self.prefs(here), {"step": 6})  # as they were last, though their own disk is away
        self.assertTrue(self.about()["there"])
        self.assertEqual([(o["full"], o["there"]) for o in self.about()["others"]], [] if scanner.WINDOWS and self.d.anchor == here.anchor else [(str(self.d), False)])
        with mock.patch.object(scanner, "WINDOWS", False):  # as with a disk of its own
            self.assertEqual([(o["full"], o["there"]) for o in self.about()["others"]], [(str(self.d), False)])
        self.go({"place": str(self.d)}, 409)
        self.ask("PUT", "/api/prefs", body=b'{"step": 7}')
        self.disk.back()
        self.go({"place": str(self.d)})
        self.assertEqual(self.prefs(self.d), {"step": 7})

    def test_the_settings_are_copied_at_the_start_too(self):
        places._copy().unlink()
        (self.d / PREFS).write_text('{"step": 8}')
        self.start()
        self.disk.out()
        self.go({"here": True})
        self.assertEqual(self.prefs(self.home / "OptiScan"), {"step": 8})

    def test_settings_begun_anew_do_not_take_the_place_of_those_that_could_not_be_read(self):
        self.disk.out()
        places._copy().unlink()
        self.start()
        self.go({"here": True})
        self.ask("PUT", "/api/prefs", body=b'{"film": "bw"}')
        self.disk.back()
        self.go({"place": str(self.d)})
        self.assertEqual(self.prefs(self.d), {"step": 6})

    def test_a_folder_named_that_was_never_there_is_not_made(self):
        self.file.write_text((self.dir / "E" / "scans").as_posix())
        self.start()
        self.assertFalse(self.about()["there"])
        self.go({"path": str(self.dir / "E" / "scans")}, 409)
        self.assertFalse((self.dir / "E").exists())

    def test_the_file_has_to_name_a_folder(self):
        for text in ("", "scans", f"{self.d}\n{self.d}"):
            with self.subTest(text), mock.patch("builtins.print") as told:
                self.file.write_text(text)
                self.assertEqual(server.main(["--scans-file", str(self.file)]), 2)
                self.assertIn("one whole path", told.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
