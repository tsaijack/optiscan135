"""Where the scans are kept (app/places.py): one place at a time, a roll in one of them only, the settings that go along, and an editor that
opens without the disk of the scans. Every disk is a folder of the test; one that is away is renamed. Local addition (Film-scanner,
2026-12-27), not upstream."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

import test_server  # it sets the path to app/
from test_disk_away import Disk
import desk
import places
import rolls
import rollwork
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

    def at_probe(self, then):
        """What happens at the very moment a change of the folder tries whether it can write there, so after its first looks."""
        real = Path.write_bytes

        def write(path, data):
            if path.name == ".optiscan-write-test":
                then()
            return real(path, data)
        p = mock.patch.object(Path, "write_bytes", write)
        p.start()
        self.addCleanup(p.stop)
        return p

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


class NotTaken(Base):
    """A change that is refused leaves everything as it was, also that the folder was used and is away."""

    def setUp(self):
        super().setUp()
        self.filled(self.d, step=5)
        self.file.write_text(self.d.as_posix())
        self.start()
        self.c = self.dir / "C" / "scans"
        self.go({"path": str(self.c)})
        self.disk.out()
        self.d.mkdir(parents=True)  # another disk under the same letter, with an empty folder

    def known(self):
        return json.dumps(places._known), set(scanner._seen), set(scanner._held), scanner.SCANS, self.station.scans, self.file.read_text(), self.prefs(self.c)

    def test_every_refusal_leaves_what_is_known(self):
        before, new = self.known(), self.dir / "E" / "new" / "scans"
        self.assertTrue(places.was_used(self.d) and scanner.away(self.d))
        job = lambda: mock.patch.object(server.finish.finish, "state", {**server.finish.IDLE, "running": True})  # noqa: E731
        for why, begun, status, words in (
                ("not writable", lambda: mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "Permission denied")), 400, "Cannot write into"),
                ("at work", lambda: mock.patch.object(server, "at_work", return_value="A strip is being opened"), 409, "A strip is being"),
                ("archiving", job, 409, "being archived"),
                ("scanner busy", lambda: mock.patch.object(self.station, "_busy", "scan"), 409, "The scanner is busy"),
                ("scanner held", lambda: mock.patch.object(self.station, "_held", True), 409, "The scanner is busy")):
            for folder in (self.d, new):
                places._known[:], scanner._seen, scanner._held = json.loads(before[0]), set(before[1]), set(before[2])  # each reason by itself
                patch, now = begun(), []
                probe = self.at_probe(lambda: now or now.append(patch.start()))
                with self.subTest(why, folder=folder.name):
                    try:
                        said = self.go({"path": str(folder)}, status)
                    finally:
                        probe.stop()
                        patch.stop()
                    self.assertIn(words, said["error"])
                    self.assertEqual(self.known(), before)
                    self.assertTrue(places.was_used(self.d) and scanner.away(self.d))
                    if why != "not writable":  # there the file of the probe cannot be taken away
                        self.assertFalse((self.dir / "E").exists())
                (folder / ".optiscan-write-test").unlink(missing_ok=True)
                if folder == new and new.is_dir():
                    for made in (new, new.parent, new.parent.parent):
                        made.rmdir()
        self.go({"path": str(self.d)})  # and when nothing is in the way it is taken as it is
        self.assertEqual((scanner.SCANS, scanner.away(self.d), self.prefs(self.d)), (self.d, False, {"step": 5}))

    def test_a_folder_that_cannot_be_made_is_not_left_half_made(self):
        (self.dir / "file").write_bytes(b"")
        before = self.known()
        self.assertIn("Cannot write into", self.go({"path": str(self.dir / "file" / "scans")}, 400)["error"])
        self.assertEqual(self.known(), before)


class TwoWindows(Base):
    """Two that change the place at the same moment: one after the other, each from where the one before left it."""

    def setUp(self):
        super().setUp()
        self.filled(self.d, step=5)
        self.file.write_text(self.d.as_posix())
        self.start()
        self.c, self.e = self.dir / "C" / "scans", self.dir / "E" / "scans"

    def one_state(self):
        self.assertEqual((self.station.scans, places.named(self.file), Path(places._known[0]["path"])), (scanner.SCANS,) * 3)

    def together(self, *works):
        threads = [threading.Thread(target=w, daemon=True) for w in works]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertFalse(any(t.is_alive() for t in threads), "they stand still")

    def test_the_next_start_is_where_the_last_one_went(self):
        real, second, asked = places.written, threading.Event(), []

        def written(folder):
            asked.append(folder)
            if len(asked) == 1:
                second.wait(1)  # the other one would come to its end meanwhile
            out = real(folder)
            if len(asked) == 2:
                second.set()
            return out
        with mock.patch.object(places, "written", written):
            self.together(lambda: self.go({"path": str(self.c)}), lambda: self.go({"path": str(self.e)}))
        self.assertEqual(sorted(asked), [self.c, self.e])
        self.one_state()

    def test_a_dialog_goes_on_from_where_the_other_window_went(self):
        def picks(folder):
            def dialog(title):  # open in one window while the other changes the place
                self.go({"path": str(self.c)})
                self.ask("PUT", "/api/prefs", body=b'{"step": 9}')
                return folder
            return mock.patch.object(server.desktop, "choose_folder", dialog)
        self.e.mkdir(parents=True)
        with picks(self.e):
            self.go({})
        self.assertEqual((scanner.SCANS, self.prefs(self.e)), (self.e, {"step": 9}))  # not those of the place before
        self.one_state()
        (self.c / "inside").mkdir()
        with picks(self.c / "inside"):
            self.assertIn("inside the scans folder in use", self.go({}, 400)["error"])
        self.assertEqual(scanner.SCANS, self.c)

    def test_a_path_given_is_looked_at_as_one_picked(self):
        (self.dir / "C").mkdir()
        (self.d / "new").mkdir()
        round_about = self.dir / "C" / ".." / "D" / "scans" / "new"
        for folder, words in ((self.d / STRIP, "one strip"), (self.d / "new", "inside the scans folder"), (round_about, "inside the scans folder")):
            with self.subTest(folder), mock.patch.object(server.desktop, "choose_folder", return_value=folder):
                for body in ({"path": str(folder)}, {}):
                    self.assertIn(words, self.go(body, 400)["error"])
        self.assertEqual(scanner.SCANS, self.d)
        self.one_state()

    def test_both_go_to_the_same_place(self):
        self.go({"path": str(self.c)})
        for _ in range(2):
            self.assertEqual(self.go({"place": str(self.d)})["full"], str(self.d))
        self.one_state()

    def test_a_strip_opened_in_the_new_place_stays_open(self):
        real, new = server.Handler.none_open, mock.Mock(dir=self.c / STRIP, ready=True, dropped=False)

        def none_open():
            opens = threading.Thread(target=server.Handler.desk.hold, args=(new,), daemon=True)
            opens.start()
            opens.join(0.3)
            real()
        with mock.patch.object(server.Handler, "none_open", staticmethod(none_open)):
            self.go({"path": str(self.c)})
        end = time.monotonic() + 5
        while not server.Handler.desk.scans and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual((server.Handler.desk.scans, new.dropped), ({new.dir: new}, False))

    def test_nothing_stands_still(self):
        """Changes, a roll being archived, strips opened and one read for another program, each with locks of its own."""
        finish, stop, codes = server.finish.finish, threading.Event(), []

        def changes(folder):
            for _ in range(6):
                codes.append(self.ask("POST", "/api/scans/folder", body=json.dumps({"path": str(folder)}).encode())[0])

        def until(work):
            def run():
                while not stop.wait(0.002):
                    work()
            return threading.Thread(target=run, daemon=True)

        def handed():
            with server.Handler.handed_lock, server.Handler.desk.lock:  # as handed_scan, which reads the strip
                pass
        others = [until(lambda: finish.start("look", None, lambda: finish.say(text="x"))), until(handed), until(lambda: server.Handler.desk.of(self.d)),
                  until(self.station.snapshot)]
        for t in others:
            t.start()
        try:
            self.together(*(lambda f=f: changes(f) for f in (self.c, self.e, self.d)))
        finally:
            stop.set()
            for t in others:
                t.join(10)
        self.assertFalse(any(t.is_alive() for t in others))
        self.assertLessEqual(set(codes), {200, 409})
        self.one_state()


class StripInAnArchive(Base):
    """A strip in the archive of a roll is not opened, for what is done to it would be written there."""

    def setUp(self):
        super().setUp()
        self.filled(self.d)
        self.archive = self.dir / "archive" / "Summer"
        self.strip = self.archive / "scans" / STRIP
        self.filled(self.archive / "scans")
        (self.strip / "scan.json").write_text('{"mirror": false}')
        (self.archive / "darkroom").mkdir()
        (self.archive / "archive.json").write_text("{}")
        self.before = self.state()

    def state(self):
        return {str(p.relative_to(self.archive)): (p.stat().st_mtime_ns, p.is_file() and p.read_bytes()) for p in sorted(self.archive.rglob("*"))}

    def untouched(self):
        self.assertEqual((server.Handler.scan, server.Handler.desk.scans), (None, {}))
        self.assertEqual(self.state(), self.before)

    def refused(self, path, body):
        status, said = self.ask("POST", path, body=json.dumps(body).encode())
        self.assertEqual(status, 409, said)
        self.assertIn("Open archived roll", json.loads(said)["error"])
        self.untouched()

    def test_by_the_dialog_and_by_its_path(self):
        with mock.patch.object(server.desktop, "choose_folder", return_value=self.strip):
            self.refused("/api/open-folder", {"earlier": True})
        for more in ({}, {"earlier": True}, {"beside": True}, {"mirror": True}):  # the last one would write into scan.json
            self.refused("/api/open", {"path": str(self.strip), **more})
            self.refused("/api/open-folder", {"path": str(self.strip), **more})
        self.refused("/api/open", {"path": str(self.archive / "scans" / "x" / ".." / STRIP)} if not scanner.WINDOWS else {"path": str(self.strip).upper()})

    def test_a_page_that_remembers_it(self):
        status, said = self.ask("GET", "/api/scan?scan=" + quote(str(self.strip), safe=""))
        self.assertEqual((status, json.loads(said)["closed"]), (409, str(self.strip)))  # strip.js then opens it again by its path
        self.refused("/api/open", {"path": str(self.strip)})

    def test_by_its_name_when_the_archive_is_the_scans_folder(self):
        with mock.patch.object(scanner, "SCANS", self.archive / "scans"):  # taken before that was refused
            self.refused("/api/open", {"name": STRIP})

    def test_the_repair_of_a_whole_roll(self):
        for what in ("repair", "read"):
            self.assertEqual(self.ask("POST", "/api/rolls/work", body=json.dumps({"what": what, "strips": [str(self.strip)]}).encode())[0], 200)
            end = time.monotonic() + 20
            while rollwork.work.state["running"] and time.monotonic() < end:
                time.sleep(0.01)
            self.assertIn("Open archived roll", rollwork.work.state["done"][0]["error"])
            self.untouched()

    def test_at_the_start_of_the_program(self):
        self.file.write_text((self.archive / "scans").as_posix())
        for argv in ([str(self.strip)], ["--scans", str(self.archive / "scans")], ["--scans", str(self.archive / "new")], ["--scans-file", str(self.file)]):
            with self.subTest(argv[0]), mock.patch.object(server, "editor", side_effect=AssertionError("it starts")), mock.patch("builtins.print") as told:
                self.assertEqual(server.main(argv), 2)
                self.assertIn("Open archived roll", told.call_args[0][0])
                self.assertEqual(scanner.SCANS, self.d)
                self.untouched()

    def test_any_other_folder_opens_as_before(self):
        elsewhere = self.dir / "darkroom" / STRIP  # outside the scans folder; the name alone makes no archive
        elsewhere.mkdir(parents=True)
        (elsewhere / "pass.raw").write_bytes(bytes(10368 * 3))
        with mock.patch.object(server.Scan, "load"):  # there is no picture in it
            for body in ({"path": str(elsewhere)}, {"name": STRIP}):
                status, said = self.ask("POST", "/api/open", body=json.dumps(body).encode())
                self.assertEqual(status, 200, said)
        self.assertEqual(set(server.Handler.desk.scans), {elsewhere, self.d / STRIP})


if __name__ == "__main__":
    unittest.main()
