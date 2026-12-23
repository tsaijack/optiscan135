"""Strips taken away from the list (app/clearing.py, app/strips.py, optiscan/recycle.py): what may go, what stays, what is
refused, and one tiny folder really moved to the Recycle Bin and back out of it. Everything on made-up folders."""

import contextlib
import io
import json
import mmap
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app")]
import clearing  # noqa: E402
import dust  # noqa: E402
import exports  # noqa: E402
import scanner  # noqa: E402
import server  # noqa: E402
import strips  # noqa: E402
from optiscan import recycle  # noqa: E402

LINE = 5184 * 6
SIX = [{"number": n} for n in range(1, 7)]
IR, HAND = {"kind": "dust", "r": 4, "points": [[1, 1]], "ir": True}, {"kind": "dust", "r": 4, "points": [[1, 1]]}
STAY = ("pass.raw", "infrared.raw", "dark-lines.bin", "white-lines.bin", "white-line.bin", "scan.json", "pass.json", "passes.json", "infrared.json",
        "cut.json", "edit.json", "film-line.json", "turns.json", "drift.json", "drift-before.raw", "frame-1.json", "frame-1-sensor.raw",
        "passes-as-read/passes.json", "passes-as-read/frame-1.raw", "export/jpeg/frame-1.jpg", "export/tiff-srgb/frame-1.tif",
        "dust-marks/marks.json", "dust-marks/marks.json.bak", "dust-marks/patch-1.npz", "dust-marks/repaired-1.jpg", "dust-marks/infrared-1.jpg",
        "dust-marks/infrared-1.json", "dust-marks/infrared-1.npz", "dust-marks/carried-2.npy", "dust-marks/carried-2.json", "dust-marks/carried-patch-2.npz",
        "dust-marks/carried-repaired-2.tif", "dust-marks/repaired-3.tif", "dust-marks/fills-3.npz",  # frame 3 has no patch: only the model could make them
        "app-cache/strip-3-m-135iv1.jpg", "app-cache/table3-raw-m.jpg", "app-cache/table3-raw-m.top", "app-cache/gains-135iv1.npy",
        "app-cache/auto-crop-135iv1.json", "app-cache/noise-1-135iv1.json", "app-cache/sharpness-1.json", "notes of mine.txt", "preview-1-m.npy", "frame-1.npy")
GO = ("app-cache/meta-m-135iv1-w0a1b2c3d-own.json", "app-cache/preview-1-m-135iv1-w0a1b2c3d.npy", "app-cache/preview-2-m.npy",
      "dust-marks/frame-1.json", "dust-marks/frame-1.jpg", "dust-marks/frame-1.npy", "dust-marks/frame-12.npy", "dust-marks/repaired-1.tif", "dust-marks/fills-1.npz")


def put(path: Path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode() if isinstance(text, str) else text)
    return path


def junction(link: Path, to: Path) -> bool:
    return sys.platform == "win32" and subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(to)], capture_output=True).returncode == 0


class Folders(unittest.TestCase):
    """A scans folder with a preview P, the scan S made from it, old previews and the newest one."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.scans = self.top / "scans"
        self.scans.mkdir()
        self.P, self.S = self.scan("20260101-100000", {"dpi": 300}), self.scan("20260101-100500", {"dpi": 3600, "of": "20260101-100000", "frames": SIX})
        self.newest = self.scan("20260301-100000", {"dpi": 300})
        self.station = scanner.Station(make_driver=lambda report: None, scans=self.scans)
        self.handler = SimpleNamespace(scan=None, early=None, handed=None, station=self.station, cut_lock=threading.Lock(), body=lambda: self.sent)
        self.handler.json = lambda doc, status=200: self.answers.append((status, doc))
        self.handler.put_away = self.put_away
        self.answers, self.opened, self.binned = [], [], []
        self.addCleanup(setattr, scanner, "SCANS", scanner.SCANS)
        scanner.SCANS = self.scans

    def scan(self, name, about):
        folder = self.scans / name
        put(folder / "pass.raw", bytes(LINE))
        made = time.mktime(time.strptime(name, "%Y%m%d-%H%M%S"))
        os.utime(folder / "pass.raw", (made, made))
        put(folder / "scan.json", json.dumps(about))
        put(folder / "pass.json", json.dumps({"dpi": about["dpi"], "line_pixels": 5184}))
        return folder

    def put_away(self, folder):
        self.closed = folder
        if self.handler.scan is not None and self.handler.scan.dir == folder:
            self.handler.scan = None

    def open(self, folder, **more):
        scan = SimpleNamespace(dir=folder, ready=True, error=None, export_lock=threading.Lock(), settled=lambda: None, kept=threading.Event(), **more)
        scan.kept.set()
        self.handler.scan = scan
        return scan

    def ask(self, method, what, query=None, **sent):
        """The answer of the route: (status, document). The bin is a list here (test_recycle has the real one)."""
        def trash(folder, seconds=10.0):
            self.assertFalse(self.handler.scan is not None and self.handler.scan.dir == folder, "still open")
            self.binned.append(folder.name)
            folder.rename(self.top / folder.name)
        self.sent = sent
        entries = lambda: [{"name": n, "label": n} for n in sorted(os.listdir(self.scans), reverse=True) if (self.scans / n / "pass.raw").is_file()]  # noqa: E731
        with mock.patch.object(recycle, "trash", getattr(self, "trash", trash)), mock.patch.object(recycle, "room", return_value={"why": getattr(self, "no_room", None), "crowded": False}):
            strips.route(self.handler, method, [what], query or {}, self.handler.scan, self.scans, entries, self.opened.append)
        return self.answers[-1]

    def refused(self, words, status, what="delete", **sent):
        before = {p: p.stat().st_size for p in self.scans.rglob("*")}
        got = self.ask("POST", what, **sent)
        self.assertEqual(got[0], status, got)
        self.assertIn(words, got[1]["error"])
        self.assertEqual(({p: p.stat().st_size for p in self.scans.rglob("*")}, self.binned), (before, []))


class Deleted(Folders):
    def test_a_strip_goes_whole_and_nothing_else(self):
        status, got = self.ask("POST", "delete", confirm=self.S.name)
        self.assertEqual((status, got), (200, {"deleted": [self.S.name], "open": False, "problem": None}))
        self.assertEqual(sorted(os.listdir(self.scans)), [self.P.name, self.newest.name])

    def test_its_preview_goes_too_when_ticked(self):
        said = self.ask("GET", "delete", {"name": self.S.name})[1]
        self.assertEqual((said["with"]["name"], said["with"]["work"], said["with"]["bytes"] > LINE), (self.P.name, False, True))
        self.assertEqual(self.ask("POST", "delete", confirm=self.S.name, preview=self.P.name)[1]["deleted"], [self.S.name, self.P.name])

    def test_a_preview_another_scan_needs_is_not_offered_and_does_not_go(self):
        self.scan("20260101-110000", {"dpi": 3600, "of": self.P.name, "frames": SIX[:1]})
        self.assertIn("another scan", self.ask("GET", "delete", {"name": self.S.name})[1]["with"]["stays"])
        self.refused("another scan", 409, confirm=self.S.name, preview=self.P.name)
        self.refused("it is not of this strip", 409, confirm=self.S.name, preview=self.newest.name)

    def test_a_preview_in_use_stays(self):
        self.assertIn("needed by the scan", self.ask("GET", "delete", {"name": self.P.name})[1]["refused"])
        self.refused("needed by the scan", 409, confirm=self.P.name)

    def test_the_preview_of_the_strip_in_the_scanner_stays(self):
        self.station._previewed = {(self.P.name, 3600, 5184): self.S}
        self.station._strip_root, self.station._scanned = self.P.name, {3600: [1, 2]}
        self.assertIn("scanner", self.ask("GET", "delete", {"name": self.S.name})[1]["with"]["stays"])
        self.assertEqual(self.ask("POST", "delete", confirm=self.S.name)[0], 200)
        self.assertEqual((self.station._previewed, self.station._scanned), ({}, {}))  # the next frames are laid over nothing that is gone
        self.binned.clear()
        self.refused("The scanner still works from this preview", 409, confirm=self.P.name)
        self.station.new_strip()
        self.assertEqual(self.ask("POST", "delete", confirm=self.P.name)[0], 200)

    def test_a_preview_only_looked_at_is_not_held_by_the_scanner(self):
        self.station._plan = ((str(self.newest), 0, "auto", 8), {"name": self.newest.name, "frames": []})
        self.assertEqual(self.station.built_on(), set())
        self.station._holder = True
        self.assertEqual(self.station.built_on(), {self.newest.name})

    def test_exports_inside_are_said_and_go_only_when_that_was_agreed(self):
        put(self.S / "export" / "jpeg" / "frame-1.jpg", "12345")
        self.assertEqual(self.ask("GET", "delete", {"name": self.S.name})[1]["exports"], {"files": 1, "bytes": 5, "inside": True})
        for sent in ({}, {"exports": False}, {"exports": "yes"}):
            self.refused("Exported files lie inside", 409, confirm=self.S.name, **sent)
        self.assertEqual(self.ask("POST", "delete", confirm=self.S.name, exports=True)[0], 200)

    def test_a_folder_chosen_for_exports_inside_counts_as_exports(self):
        put(self.scans / "editor.json", json.dumps({"export": {"targets": [{"folder": str(self.S / "mine")}]}}))
        self.assertTrue(self.ask("GET", "delete", {"name": self.S.name})[1]["exports"]["inside"])
        self.refused("Exported files lie inside", 409, confirm=self.S.name)

    def test_what_the_person_made_is_said(self):
        put(self.S / "edit.json", json.dumps({"frames": {"1": {"brightness": 0.5}}}))
        put(self.S / "dust-marks" / "marks.json", json.dumps({"frames": {"1": {"marks": [IR, IR, HAND]}, "2": {"marks": []}}}))
        said = self.ask("GET", "delete", {"name": self.S.name})[1]
        self.assertEqual((said["edited"], said["marks"]), (True, {"marks": 3, "by_hand": 1, "frames": 1, "aside": False}))
        put(self.S / "edit.json", json.dumps({"frames": {"1": {"rotation": 90}}}))  # turned upright by the program, or by the person
        self.assertTrue(clearing.edited(self.S))
        put(self.S / "turns.json", json.dumps({"1": "auto"}))
        self.assertFalse(clearing.edited(self.S))
        put(self.S / "edit.json", "{")
        self.assertTrue(clearing.edited(self.S))

    def test_only_a_name_there_is(self):
        put(self.top / "outside" / "pass.raw")
        put(self.scans / "calibration" / "x" / "pass.raw")
        for name in ("", ".", "..", "../outside", "..\\outside", str(self.top / "outside"), "calibration/x", self.S.name + ".", self.S.name + "/", self.S.name + " ", self.S.name + "::$DATA", None, 7, ["x"]):
            self.refused("", 404, confirm=name)
        self.refused("no scan", 404, confirm="calibration")

    def test_links_are_left_alone(self):
        outside = put(self.top / "outside" / "pass.raw").parent
        made = []
        with contextlib.suppress(OSError, NotImplementedError):  # Windows lets not everybody make one
            os.symlink(outside, self.scans / "link", target_is_directory=True)
            made.append("link")
        if junction(self.scans / "junction", outside):
            made.append("junction")
        for name in made:
            self.refused("link to another place", 400, confirm=name)
            self.refused("link to another place", 400, "clear", confirm=name)
        if junction(self.S / "dust-marks", outside):
            made.append("inside")
            self.refused("holds a link (dust-marks)", 400, confirm=self.S.name)
            self.refused("holds a link (dust-marks)", 400, "clear", confirm=self.S.name)
        if not made:
            self.skipTest("no link can be made here")
        self.assertTrue((outside / "pass.raw").exists())

    def test_refused_while_something_works_on_it(self):
        name = self.S.name
        self.station._busy = "scan"
        for what in ("delete", "clear"):
            self.refused("scanner is busy", 409, what, confirm=name)
        self.station._busy = None
        with self.handler.cut_lock:
            self.refused("cut", 409, confirm=name)
        with strips._busy:
            self.refused("Already at work", 409, confirm=name)
        scan = self.open(self.S)
        with scan.export_lock:
            self.refused("export", 409, confirm=name)
            self.refused("export", 409, "clear", confirm=name)
        scan.ready = False
        self.refused("still being opened", 409, confirm=name)
        self.handler.scan = None
        with mock.patch.object(exports, "AT_WORK", [self.S]):  # an export of a strip that is not open any more
            self.refused("export", 409, confirm=name)
        for job, locked in ((True, False), (False, True)):
            marks = SimpleNamespace(job={"running": job}, mending=mock.Mock(locked=lambda locked=locked: locked))
            with mock.patch.object(dust, "_open", {self.S: marks}):
                self.refused("dust repair", 409, confirm=name)
                self.refused("dust repair", 409, "clear", confirm=name)
        self.assertEqual(self.ask("POST", "delete", confirm=name)[0], 200)  # and every lock was let go

    def test_no_job_of_the_scanner_begins_meanwhile(self):
        def trash(folder, seconds=10.0):
            self.assertEqual((self.station.connect(), self.station.new_strip(), self.station.set_scans(self.top)), (False,) * 3)
            self.binned.append(folder.name)
        self.trash = trash
        self.assertEqual(self.ask("POST", "delete", confirm=self.S.name)[0], 200)
        self.assertTrue(self.binned and self.station.new_strip())

    def test_the_strip_open_is_closed_first_and_opened_again_when_it_cannot_go(self):
        scan = self.open(self.S)

        def refuses(folder, seconds=10.0):
            self.assertIsNone(self.handler.scan)
            raise recycle.Refused("Nothing was deleted: a file is still open.")
        self.trash = refuses
        self.assertEqual(self.ask("POST", "delete", confirm=self.S.name)[0], 409)
        self.assertEqual((self.opened, scan.straightening, scan.export_lock.locked()), ([scan], False, False))
        del self.trash
        self.open(self.S)
        self.assertTrue(self.ask("POST", "delete", confirm=self.S.name)[1]["open"])
        self.assertEqual(self.closed, self.S)

    def test_what_the_bin_does_not_take_is_refused(self):
        self.no_room = "This is larger than the Recycle Bin of its disk may hold."
        self.assertIn("larger", self.ask("GET", "delete", {"name": self.S.name})[1]["refused"])
        self.refused("larger", 409, confirm=self.S.name)
        self.scan("20260102-100000", {"dpi": 300})
        self.refused("larger", 409, "previews", confirm=["20260102-100000"])

    def test_a_preview_that_does_not_follow_is_said(self):
        def trash(folder, seconds=10.0):
            if folder == self.P:
                raise recycle.Refused("Nothing was deleted: a file is still open.")
            self.binned.append(folder.name)
        self.trash = trash
        got = self.ask("POST", "delete", confirm=self.S.name, preview=self.P.name)
        self.assertEqual((got[0], got[1]["deleted"]), (200, [self.S.name]))
        self.assertIn("its preview is not", got[1]["problem"])


class Cleared(Folders):
    def fill(self):
        for name in (*STAY, *GO):
            if name not in ("pass.raw", "scan.json", "pass.json"):
                put(self.S / name)
        put(self.S / "cut.json", '{"windows": []}')
        later = time.time() + 5
        for p in (self.S / "app-cache").iterdir():
            os.utime(p, (later, later))

    def there(self):
        return {str(p.relative_to(self.S)).replace("\\", "/") for p in self.S.rglob("*") if p.is_file()}

    def test_exactly_these_go_and_these_stay(self):
        self.fill()
        self.assertEqual(self.there(), set(STAY) | set(GO))
        said = self.ask("GET", "clear", {"name": self.S.name})[1]
        self.assertEqual((said["files"], said["bytes"]), (len(GO), len(GO)))
        self.assertEqual(self.there(), set(STAY) | set(GO))  # asked, nothing done
        got = self.ask("POST", "clear", confirm=self.S.name)
        self.assertEqual(got, (200, {"bytes": len(GO), "files": len(GO), "left": []}))
        self.assertEqual(self.there(), set(STAY))
        self.assertEqual(self.ask("GET", "clear", {"name": self.S.name})[1]["files"], 0)

    def test_the_pictures_stay_when_they_would_come_out_otherwise(self):
        views = {n for n in GO if n.startswith("app-cache")}
        for how in ("gone", "changed"):
            self.fill()
            if how == "gone":
                self.P.rename(self.top / "P")
            else:
                (self.top / "P").rename(self.P)
                later = time.time() + 60
                put(self.P / "cut.json", "{}")
                os.utime(self.P / "cut.json", (later, later))
            self.assertTrue(self.ask("GET", "clear", {"name": self.S.name})[1]["views_stay"], how)
            self.ask("POST", "clear", confirm=self.S.name)
            self.assertEqual(self.there(), set(STAY) | views, how)

    def test_without_a_cut_the_pictures_stay_where_marks_hang_on_them(self):
        whole = self.scan("20260102-120000", {"dpi": 3600})
        put(whole / "app-cache" / "meta-m.json"), put(whole / "app-cache" / "preview-1-m.npy")
        self.assertEqual(self.ask("GET", "clear", {"name": whole.name})[1]["files"], 2)
        put(whole / "dust-marks" / "marks.json", json.dumps({"frames": {"1": {"marks": [HAND]}}}))
        self.assertEqual(self.ask("GET", "clear", {"name": whole.name})[1]["files"], 0)

    def test_a_file_with_two_names_counts_once_and_only_when_both_go(self):
        a = put(self.S / "app-cache" / "preview-1-m.npy", "12345")
        os.link(a, self.S / "app-cache" / "preview-1-m-w0a1b2c3d.npy")
        b = put(self.S / "dust-marks" / "frame-1.npy", "1234567")
        os.link(b, self.P / "carried-1.npy")
        self.assertEqual(clearing.freed([a, self.S / "app-cache" / "preview-1-m-w0a1b2c3d.npy", b]), 5)

    @unittest.skipUnless(sys.platform == "win32", "only Windows keeps an open file from being removed")
    def test_a_file_in_use_stays_and_is_said(self):
        self.fill()
        with open(self.S / "dust-marks" / "frame-1.json", "rb"), mock.patch.object(clearing.atomic, "remove", lambda p, does=clearing.atomic.remove, **_: does(p, missing_ok=True, seconds=0)), \
                contextlib.redirect_stderr(io.StringIO()):
            got = self.ask("POST", "clear", confirm=self.S.name)[1]
        self.assertEqual(got["left"], ["frame-1.json", "frame-1.jpg", "frame-1.npy"])  # the picture is not left with a key and without itself
        self.assertEqual((got["files"], got["bytes"]), (len(GO) - 3, len(GO) - 3))


class Previews(Folders):
    def test_only_those_nothing_needs(self):
        free, open_ = self.scan("20260102-100000", {"dpi": 300}), self.scan("20260103-100000", {"dpi": 300})
        edited, cut = self.scan("20260104-100000", {"dpi": 300}), self.scan("20260105-100000", {"dpi": 300})
        put(edited / "edit.json", json.dumps({"frames": {"1": {"brightness": 1}}}))
        put(cut / "cut.json", "{}")
        self.scan("20260106-100000", {"dpi": 300, "of": self.P.name, "frames": SIX})  # frames previewed again are no preview of the whole strip
        self.open(open_)
        got = self.ask("GET", "previews")[1]
        self.assertEqual([p["name"] for p in got["go"]], [free.name])
        self.assertEqual(got["stay"], {"needed": 1, "scanner": 1, "open": 1, "work": 2})
        status, done = self.ask("POST", "previews", confirm=[free.name, self.P.name, self.newest.name, edited.name])
        self.assertEqual((status, done["deleted"], done["kept"], self.binned), (200, [free.name], 3, [free.name]))

    def test_the_newest_by_its_file_stays_too(self):
        copied = self.scan("20250101-100000", {"dpi": 300})  # an old name, the file made last
        later = time.time() + 60
        os.utime(copied / "pass.raw", (later, later))
        self.assertEqual(self.ask("GET", "previews")[1], {"go": [], "stay": {"scanner": 2, "needed": 1}, "refused": None, "crowded": False})

    def test_all_stay_while_a_scan_does_not_say_which_it_needs(self):
        old = self.scan("20260102-100000", {"dpi": 300})
        put(self.S / "scan.json", '{"of": "2026')
        self.assertEqual(self.ask("GET", "previews")[1]["stay"], {"unknown": 3})
        self.refused("cannot be read", 409, confirm=old.name)

    def test_nothing_named_is_refused(self):
        for names in (None, [], "20260301-100000", [7]):
            self.refused("Which previews", 400, "previews", confirm=names)
        self.refused("no such strip", 404, "previews", confirm=["../x"])


class PutAway(unittest.TestCase):
    def test_the_editor_lets_go_of_the_folder_wherever_it_has_it(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.multiple(server.Handler, scan=None, early=None, handed=None):
            gone, other = Path(t).resolve() / "a", Path(t).resolve() / "b"
            server.Handler.scan, server.Handler.early = first, stays = SimpleNamespace(dir=gone), SimpleNamespace(dir=other)
            server.Handler.handed = ("key", SimpleNamespace(dir=gone))
            server.Handler.put_away(gone)
            self.assertEqual((server.Handler.scan, server.Handler.early, server.Handler.handed, first.dropped), (None, stays, None, True))


def in_the_bin(folder: Path) -> list:
    """The items of the Recycle Bin that came from exactly `folder`: ($I file, $R folder) of this user's part of the bin."""
    out = []
    for own in Path(folder.anchor, "$Recycle.Bin").glob("S-*"):
        try:
            records = list(own.glob("$I*"))
        except OSError:
            continue  # another user's
        for record in records:
            with contextlib.suppress(OSError, struct.error, UnicodeDecodeError):
                data = record.read_bytes()
                if struct.unpack_from("<q", data)[0] == 2 and data[28:].decode("utf-16-le").rstrip("\0") == str(folder):
                    out.append((record, record.with_name("$R" + record.name[2:])))
    return out


@unittest.skipUnless(sys.platform == "win32", "the Recycle Bin of Windows")
class RecycleBin(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve() / f"optiscan-test-{os.getpid()}-{time.time_ns()}"
        put(self.folder / "pass.raw", "the scan"), put(self.folder / "dust-marks" / "marks.json", "{}")

    def back(self):
        """Out of the bin again, so that the test leaves nothing in it. The bin's record comes a moment after the folder."""
        end = time.monotonic() + 10
        while not (found := in_the_bin(self.folder)) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(len(found), 1)
        record, kept = found[0]
        kept.rename(self.folder)
        record.unlink()

    def all_there(self):
        return sorted(str(p.relative_to(self.folder)) for p in self.folder.rglob("*")) == ["dust-marks", os.path.join("dust-marks", "marks.json"), "pass.raw"]

    def test_a_folder_goes_there_whole_and_can_be_put_back(self):
        recycle.trash(self.folder)
        self.assertFalse(self.folder.exists())
        self.back()
        self.assertTrue(self.all_there())
        self.assertEqual((self.folder / "pass.raw").read_text(), "the scan")

    def test_a_file_still_open_keeps_the_whole_folder(self):
        for mapped in (False, True):
            with open(self.folder / "dust-marks" / "marks.json", "rb") as f:
                held = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) if mapped else open(f.name, "rb")
            with held, self.assertRaisesRegex(recycle.Refused, "still open"):
                recycle.trash(self.folder, 0.3)
            self.assertTrue(self.all_there())
        self.assertEqual(in_the_bin(self.folder), [])

    def test_a_file_let_go_in_time_is_waited_for(self):
        f = open(self.folder / "pass.raw", "rb")
        threading.Timer(0.6, f.close).start()
        recycle.trash(self.folder, 20)
        self.back()
        self.assertTrue(self.all_there())

    def test_what_windows_would_remove_for_good_is_stopped(self):
        there = Path("//localhost/" + self.folder.drive.replace(":", "$") + str(self.folder)[2:])  # by the network there is no bin
        if not there.is_dir():
            self.skipTest("this computer's disks cannot be reached by the network name")
        with self.assertRaisesRegex(recycle.NoBin, "removed it for good"):
            recycle.trash(there)
        self.assertTrue(self.all_there())

    def test_a_folder_that_is_not_there(self):
        with self.assertRaisesRegex(recycle.Refused, "not there any more"):
            recycle.trash(self.folder.with_name("none"))


class Asked(unittest.TestCase):
    """What Windows answers is not taken for what happened; and what is known of the bin beforehand."""

    def moved(self, does, words):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(recycle, "available", return_value=True):
            folder = Path(t) / "s"
            put(folder / "a"), put(folder / "b")
            with mock.patch.object(recycle, "_move", side_effect=lambda f: does(f)), self.assertRaisesRegex(recycle.Refused, words):
                recycle.trash(folder, 0)

    def test_the_disk_is_looked_at(self):
        sink = lambda lost=False, *results: SimpleNamespace(lost=lost, results=list(results))  # noqa: E731
        self.moved(lambda f: (0, sink()), "refused to move")                                 # "done", and it is still there
        self.moved(lambda f: ((f / "a").unlink(), (0x80270028, sink()))[1], "1 of 2 files")  # half of it went
        self.moved(lambda f: (0x80004004, sink(True)), "removed it for good")
        self.moved(lambda f: (__import__("shutil").rmtree(f), (0, sink(False, (0x270008, False))))[1], "did not confirm")

    def test_what_is_known_of_the_bin(self):
        with mock.patch.object(recycle, "available", return_value=True):
            for now, size, why, crowded in (({"most": 100, "off": False, "holds": 50}, 50, None, False), ({"most": 100, "off": False, "holds": 51}, 50, None, True),
                                            ({"most": 100, "off": False, "holds": 0}, 101, "larger", False), ({"most": 100, "off": True, "holds": 0}, 1, "switched off", False),
                                            ({"most": None, "off": False, "holds": None}, 10**15, None, False)):
                with mock.patch.object(recycle, "_bin_of", return_value=now):
                    got = recycle.room(Path("x"), size)
                self.assertEqual(got["crowded"], crowded)
                self.assertTrue(got["why"] is None if why is None else why in got["why"], got)

    def test_other_systems(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(recycle, "available", return_value=False):
            self.assertIn("only made for Windows", recycle.room(Path(t), 1)["why"])
            with self.assertRaisesRegex(recycle.Refused, "only made for Windows"):
                recycle.trash(Path(t))
            self.assertTrue(Path(t).is_dir())


if __name__ == "__main__":
    unittest.main()
