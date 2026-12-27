"""The exports of a roll in a folder with its name (app/rollfolder.py), its parcel (app/parcel.py) and "Archive roll..." (app/finish.py):
nothing goes to the Recycle Bin when anything of the parcel or of the strips is not as it has to be. The Recycle Bin is a folder here. Here all is in one
place and the original scans are not kept; for those and for two places see test_archive_places.py."""

import contextlib
import errno
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import test_several_strips as several  # it sets the path to app/
import dust
import exports
import finish
import jsonfile
import parcel
import rollfolder
import rolls
import rollwork
import server
from optiscan import atomic, dng, recycle
from optiscan.picture import irjpeg, irtiff

bed = several.bed
A, B = several.OLD, several.NEW
JPEG = [{"format": "jpeg"}]


@contextlib.contextmanager
def out_of_reach(path: Path):
    """The file is there and cannot be read now, as when something holds it or its disk sleeps."""
    real = Path.read_text

    def read(p, *a, **k):
        if p == path:
            raise PermissionError(errno.EACCES, "in use", str(p))
        return real(p, *a, **k)
    with mock.patch.object(atomic, "WAITS", ()), mock.patch.object(Path, "read_text", read):
        yield


def junction(link: Path, to: Path) -> bool:
    return sys.platform == "win32" and subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(to)], capture_output=True).returncode == 0


class Names(unittest.TestCase):
    def test_a_name_windows_does_not_take(self):
        for name, folder in (("Holiday", "Holiday"), ('a/b\\c:d*e?"<>|', "a b c d e"), ("Oma...", "Oma"), ("CON", "Roll CON"), ("nul.txt", "Roll nul.txt"), ("...", "Roll"), ("測試 底片", "測試 底片"),
                             ("x" * 90, "x" * 60), ("Console", "Console")):
            self.assertEqual(rollfolder.folder_name(name), folder)

    def test_a_folder_a_cloud_copies(self):
        for path, said in (("C:/Users/x/OneDrive/Pictures", "OneDrive"), ("C:/Users/x/OneDrive - Firm/a", "OneDrive"), ("D:/Dropbox/b", "Dropbox"), ("G:/My Drive/b", "Google Drive"), ("C:/Users/x/Pictures", None)):
            with mock.patch.dict(os.environ, {"OneDrive": ""}):
                self.assertEqual(rollfolder.cloud(Path(path)), said)
        with mock.patch.dict(os.environ, {"OneDrive": str(Path("C:/Sync"))}):
            self.assertEqual(rollfolder.cloud(Path("C:/Sync/film")), "OneDrive")

    def test_the_usual_place_is_no_cloud(self):
        self.assertEqual(rollfolder.usual(Path("D:/film/scans")), Path("D:/film/scans exports"))
        self.assertEqual(rollfolder.usual(Path("C:/Users/x/OneDrive/scans")), Path.home() / "scans exports")

    def test_numbers_as_a_person_writes_them(self):
        self.assertEqual(finish.spoken([1, 2, 3, 5, 7, 8]), "1-3, 5, 7, 8")

    def test_the_infrared_comes_back_where_it_was(self):
        light = np.random.default_rng(1).uniform(0.5, 1.0, (41, 30)).astype(np.float32)
        for mirror in (False, True):
            for turn in (0, 90, 180, 270):
                data, size = irjpeg.write(light, 3600, mirror, turn)
                want = parcel.develop.orient(np.repeat(light, 2, 0)[:81].T, mirror, turn)  # an odd number of lines
                got, note = irjpeg.read(data, (want.shape[1], want.shape[0]))
                self.assertEqual((got.shape, size), (want.shape, (41, 30) if turn % 180 == 0 else (30, 41)))
                self.assertLess(float(np.abs(got - want).mean()), 0.03)
                self.assertGreater(np.corrcoef(got.ravel(), want.ravel())[0, 1], 0.95)


class Modules(unittest.TestCase):
    def python(self, code):
        done = subprocess.run([sys.executable, "-c", f"import sys; sys.path[:0] = ['.', 'app']; {code}"], cwd=bed.ROOT, capture_output=True, text=True)
        return done.returncode, done.stderr[-600:]

    def test_every_module_of_the_editor_can_be_the_first_one_loaded(self):
        names = sorted(p.stem for p in (bed.ROOT / "app").glob("*.py"))
        with ThreadPoolExecutor(4) as pool:
            for name, got in zip(names, pool.map(lambda n: self.python(f"import {n}"), names)):
                self.assertEqual(got[0], 0, (name, got[1]))

    def test_the_list_of_strips_loads_no_editor(self):
        """It is asked for with only the scans folder at hand; tools/dust.py has the name of app/dust.py, too."""
        code = "import strips, pathlib, tempfile; d = tempfile.TemporaryDirectory(); t = pathlib.Path(d.name); (t / 's').mkdir(); strips.listed(t, [{'name': 's'}]); assert not {'dust', 'openscan'} & set(sys.modules)"
        self.assertEqual(self.python(code), (0, ""))


class Roll(several.Several):
    """A roll of two strips, open in the editor over HTTP."""

    def setUp(self):
        super().setUp()
        self.top = self.scans.parent.resolve()
        self.bin, self.room = self.top / "bin", {"why": None, "crowded": False}
        self.bin.mkdir()
        self.trashed = []
        for target, name, value in ((finish, "finish", finish.Finish()), (rollwork, "work", rollwork.Work()), (recycle, "trash", self.trash), (recycle, "room", lambda folder, size: self.room)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.make(B)
        self.ask("POST", "/api/open", {"name": B, "beside": True})
        self.until(lambda: self.ask("GET", f"/api/scan?scan={B}")[1], lambda s: s.get("ready"))
        self.roll = self.ask("POST", "/api/rolls/new", {"name": "Holiday", "strips": [A, B]})[1]["id"]
        self.folder = self.top / "scans exports" / "Holiday"

    def trash(self, folder, seconds=10.0):
        self.trashed.append(folder.name)
        folder.rename(self.bin / folder.name)

    def held(self, name):
        return server.Handler.desk.of(self.scans.resolve() / name)

    def export(self, name, frames, targets=JPEG):
        status, said = self.ask("POST", f"/api/export?scan={name}", {"frames": frames, "targets": targets})
        self.assertEqual(status, 200, said)
        return [Path(f) for r in said["results"] for f in r["files"]]

    def does(self, what, roll=None, **more):
        self.assertEqual(self.ask("POST", "/api/rolls/finish", {"what": what, "id": roll or self.roll, **more}), (200, {"started": what}))
        return self.until(lambda: self.ask("GET", "/api/rolls/finish")[1], lambda s: not s["running"], 180)

    keep = False  # the original scans go into the archive too

    def files(self, folder=None):
        """The files of the archive but those that say how the strips were (darkroom/, archive.json)."""
        return sorted(name for p in (folder or self.folder).rglob("*") if p.is_file() and not (name := p.relative_to(folder or self.folder).as_posix()).startswith(("darkroom/", "archive", "scans")))

    def made(self, leave=None):
        """The parcel of frame 1 of each strip, the others left out."""
        s = self.does("make", leave=[[n, k] for n in (A, B) for k in range(2, 7)] if leave is None else leave, scans=self.keep)
        self.assertIsNone(s["error"])
        self.assertIsNotNone(s["parcel"])
        return s["parcel"]

    def stay(self, words, confirm=(A, B)):
        """The scans are asked away and nothing goes."""
        before = {str(p): p.stat().st_size for p in self.scans.rglob("*") if p.is_file() and "app-cache" not in p.parts}
        s = self.does("remove", confirm=list(confirm))
        self.assertIn(words, s["error"] or "")
        self.assertEqual((self.trashed, s["gone"]), ([], None))
        self.assertEqual({str(p): p.stat().st_size for p in self.scans.rglob("*") if p.is_file() and "app-cache" not in p.parts}, before)
        self.assertEqual(finish.GOING, set())
        self.assertTrue(self.ask("GET", "/api/rolls")[1]["rolls"])

    def states(self):
        return {(f["strip"], f["n"]): f["state"] for f in self.does("look")["look"]["frames"]}


class Exported(Roll):
    def test_into_the_folder_of_the_roll_and_never_over_another(self):
        one, two = self.export(A, [1])[0], self.export(B, [1])[0]
        self.assertEqual((one, two), (self.folder / "jpeg" / f"{A}-frame-1.jpg", self.folder / "jpeg" / f"{B}-frame-1.jpg"))
        kept = one.read_bytes()
        self.assertEqual(self.export(A, [1])[0].name, f"{A}-frame-1-v2.jpg")
        self.assertEqual(one.read_bytes(), kept)
        self.assertFalse((self.scans / A / "export").exists())

    def test_what_is_remembered_is_not_written_over_when_it_cannot_be_read(self):
        self.export(A, [1])
        path = self.scans.resolve() / A / "exports.json"
        was, frames = path.read_bytes(), lambda: [f["n"] for f in json.loads(path.read_text())["files"]]
        with out_of_reach(path):
            self.assertTrue(self.export(A, [2])[0].exists())  # the picture is written: it only counts as not exported
        self.assertEqual(path.read_bytes(), was)
        self.export(A, [3])
        self.assertEqual(frames(), [1, 3])
        path.write_text("{half")
        self.export(A, [4])
        self.assertEqual(([p.read_text() for p in path.parent.glob("exports-unreadable-*.json")], frames()), (["{half"], [4]))

    def test_no_other_place_when_the_choice_cannot_be_read(self):
        place = self.top / "pictures"
        place.mkdir()
        jsonfile.change(self.scans / "editor.json", **{rollfolder.PREF: {"folder": str(place)}})
        with out_of_reach(self.scans.resolve() / "editor.json"):
            self.assertNotEqual(self.ask("POST", f"/api/export?scan={A}", {"frames": [1], "targets": JPEG})[0], 200)
            look = self.does("look")["look"]
            self.assertEqual(("in use" in look["problem"], "in use" in look["archive"]["problem"]), (True, True))
            self.assertIn("in use", self.does("make", leave=[], scans=self.keep)["error"])
        self.assertFalse((self.top / "scans exports").exists())

    def test_a_strip_in_no_roll_as_before(self):
        self.ask("POST", "/api/rolls/move", {"strips": [A], "roll": None})
        self.assertEqual(self.export(A, [1]), [Path("export/jpeg/frame-1.jpg")])
        self.assertFalse((self.scans / A / "exports.json").exists())
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.ask("GET", f"/api/rolls/exports?strip={A}")[1], {"roll": None})

    def test_all_formats_of_an_export_have_one_name(self):
        self.export(A, [1])
        files = self.export(A, [1], [{"format": "jpeg"}, {"format": "dng"}])
        self.assertEqual([f.stem for f in files], [f"{A}-frame-1-v2"] * 2)

    def test_looking_makes_no_folder_and_says_the_place(self):
        said = self.ask("GET", f"/api/rolls/exports?strip={A}")[1]
        self.assertEqual((said["folder"], said["name"], said["chosen"], said["problem"]), (str(self.folder), "Holiday", False, None))
        self.assertFalse(self.folder.parent.exists())

    def test_two_rolls_of_one_name_and_one_that_is_named_anew(self):
        other = self.ask("POST", "/api/rolls/new", {"name": "holiday", "strips": [B]})[1]["id"]
        self.export(A, [1])
        self.assertEqual(self.export(B, [1])[0].parent.parent.name, "holiday (2)")
        self.ask("POST", "/api/rolls/change", {"id": self.roll, "name": "Summer"})  # its folder stays its own
        self.assertEqual(self.export(A, [2])[0].parent.parent, self.folder)
        self.ask("POST", "/api/rolls/change", {"id": other, "name": "Holiday"})
        self.assertEqual(self.export(B, [2])[0].parent.parent.name, "holiday (2)")

    def test_a_folder_that_was_there_is_not_taken(self):
        (self.folder / "jpeg").mkdir(parents=True)
        self.assertEqual(self.export(A, [1])[0].parent.parent.name, "Holiday (2)")

    def test_another_place_is_kept_and_one_in_the_scans_is_refused(self):
        place = self.top / "pictures"
        place.mkdir()
        self.assertEqual(self.ask("POST", "/api/rolls/exports/choose", {"path": str(place)})[0], 200)
        self.assertEqual(self.ask("POST", "/api/rolls/exports/choose", {"path": str(self.scans / A)})[0], 400)
        jsonfile.change(self.scans / "editor.json", **{rollfolder.PREF: {"folder": str(place)}})
        self.assertEqual(self.export(A, [1])[0].parent, place / "Holiday" / "jpeg")
        shutil.rmtree(place)
        status, said = self.ask("POST", f"/api/export?scan={A}", {"frames": [1], "targets": JPEG})
        self.assertEqual((status, "not there" in said["error"]), (400, True))

    def test_the_number_in_the_roll_goes_first_and_the_strip_stays_in_the_name(self):
        jsonfile.change(self.scans / "editor.json", **{rollfolder.PREF: {"numbers": "roll"}})
        self.assertEqual(self.export(B, [1])[0].name, f"07_{B}-frame-1.jpg")
        self.ask("POST", "/api/rolls/move", {"strips": [B], "roll": self.roll, "before": A})
        self.assertEqual(self.export(A, [1])[0].name, f"07_{A}-frame-1.jpg")  # the seventh now: two files, each says its strip

    def test_a_change_after_the_export_is_seen(self):
        self.export(A, [1, 2, 3])
        self.assertEqual({k for k, v in self.states().items() if v == "exported"}, {(A, 1), (A, 2), (A, 3)})
        self.ask("PUT", f"/api/frame/2/settings?scan={A}", several.SETTINGS)
        self.mark(A, 3)
        states = self.states()
        self.assertEqual([states[A, n] for n in (1, 2, 3, 4)], ["exported", "changed", "changed", "none"])
        self.ask("PUT", f"/api/frame/2/settings?scan={A}", {"brightness": 0})  # back as it was
        self.assertEqual(self.states()[A, 2], "exported")
        (self.folder / "jpeg" / f"{A}-frame-1.jpg").unlink()
        self.assertEqual(self.states()[A, 1], "none")

    def test_looking_changes_no_file(self):
        self.export(A, [1])
        files = lambda: {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.top.rglob("*") if p.is_file()}  # noqa: E731
        before = files()
        self.does("look")
        self.assertEqual(files(), before)


class Parcel(Roll):
    def test_a_parcel_is_whole_and_then_the_scans_go(self):
        self.export(A, [1])
        self.ask("PUT", f"/api/frame/1/settings?scan={A}", {"brightness": 0.25, "rotation": 90})
        self.made()  # the change is exported again beside the older file
        names = self.files()
        self.assertEqual(names, ["contact-sheet.jpg", "darkroom-notes.txt", f"dng/{A}-frame-1-v2.dng", f"dng/{B}-frame-1.dng", f"jpeg/{A}-frame-1-v2.jpg", f"jpeg/{A}-frame-1.jpg", f"jpeg/{B}-frame-1.jpg"])
        p = self.made()  # again: all of it is taken as it is
        self.assertEqual(self.files(), names)
        self.assertEqual((p["frames"], p["left"], p["strips"], p["refused"], p["without_infrared"]), (2, [2, 3, 4, 5, 6, 8, 9, 10, 11, 12], [A, B], None, [1, 7]))
        text = (self.folder / "darkroom-notes.txt").read_text("utf-8-sig")
        for words in ("Holiday", "Left out: 2, 3", "brightness 0.25", "turned 90", "Measured", "exposure: ", f"Frame 7 (frame 1 of the strip): {B}-frame-1"):
            self.assertIn(words, text)
        self.assertEqual(self.trashed, [])
        s = self.does("remove", confirm=[A, B])
        self.assertEqual((s["error"], s["gone"]["strips"], self.trashed), (None, [A, B], [A, B]))
        self.assertEqual(self.ask("GET", "/api/rolls")[1]["rolls"], [])
        for name in names:
            if name.endswith(".jpg"):
                Image.open(self.folder / name).load()
        self.assertEqual(json.loads(dng.read_notes(self.folder / f"dng/{A}-frame-1-v2.dng"))["settings"]["rotation"], 90)
        self.assertEqual(self.ask("GET", "/api/scan")[0], 503)  # nothing is open any more

    def test_the_infrared_lies_on_the_negative(self):
        size = (self.scans / A / "pass.raw").stat().st_size // (5184 * 6)
        ir = np.full((size, 5184), 40000, "<u2")
        x0, x1, y0, y1 = self.held(A).windows[0]
        ir[x0 + 30:x0 + 40, y0 + 100:y0 + 300] = 4000
        ir.tofile(self.scans / A / "infrared.raw")
        self.ask("PUT", f"/api/frame/1/settings?scan={A}", {"rotation": 90})
        self.made()
        data = (self.folder / "infrared" / f"{A}-frame-1.tif").read_bytes()
        with Image.open(self.folder / "jpeg" / f"{A}-frame-1.jpg") as p:
            width, height = p.size
        got, note = irtiff.read(data)
        l, p = note["first"]
        np.testing.assert_array_equal(got, ir[l:l + got.shape[0], p:p + got.shape[1]])  # to the bit, as it was scanned
        self.assertEqual((note["window"], note["rotation"], note["mirror"], note["of"], note["scan"], note["frame"]), ([x0, x1, y0, y1], 90, False, f"{A}-frame-1", A, 1))
        self.assertTrue(l <= x0 and p <= y0 and l + got.shape[0] >= x1 and p + got.shape[1] >= y1)
        light = parcel.develop.orient(parcel.laid(data).T, note["mirror"], note["rotation"])
        rows, cols = np.nonzero(light < 20000)
        self.assertEqual(light.shape, (x1 - x0, y1 - y0))
        self.assertEqual((height, width), (light.shape[0], light.shape[1] // 12))  # the lines as in the pass, all pixels across
        self.assertEqual((rows.min(), rows.max()), (30, 39))
        self.assertEqual((y1 - y0 - 1 - cols.max(), y1 - y0 - 1 - cols.min()), (100, 299))

    def test_exports_inside_the_strips_are_copied(self):
        old = self.scans / A / "export" / "jpeg" / "frame-1.jpg"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"a picture of before")
        self.assertEqual(self.does("look")["look"]["earlier"], {"files": 1, "bytes": 19})
        self.made()
        self.assertEqual((self.folder / "earlier exports" / A / "jpeg" / "frame-1.jpg").read_bytes(), old.read_bytes())
        (old.parent / "frame-2.jpg").write_bytes(b"another, made since")
        self.stay("a file was exported into the strip")

    def test_a_file_changed_or_broken_before_is_made_again_beside_it(self):
        self.made()
        for kind, ext in (("jpeg", "jpg"), ("dng", "dng")):
            path = self.folder / kind / f"{A}-frame-1.{ext}"
            data = bytearray(path.read_bytes())
            data[len(data) // 2] ^= 0xFF
            path.write_bytes(data)
        self.made()
        self.assertTrue((self.folder / "jpeg" / f"{A}-frame-1-v2.jpg").exists() and (self.folder / "dng" / f"{A}-frame-1-v2.dng").exists())

    def test_dust_that_could_not_be_repaired_is_said_and_made_good_later(self):
        def none(tile, hidden):
            raise RuntimeError("no model here")
        self.mark(A, 1)
        marks = dust.marks_of(self.held(A))
        marks.fill = none
        self.assertEqual(self.made()["unrepaired"], [[1, "no model here"]])
        self.assertIn("NOT repaired in the picture: no model here", (self.folder / "darkroom-notes.txt").read_text("utf-8-sig"))
        self.assertEqual(self.states()[A, 1], "exported")
        marks.fill = self.fill
        self.ask("POST", f"/api/dust/repair/1?scan={A}")
        self.until(lambda: self.job(A), lambda j: not j["running"])
        self.assertEqual(self.states()[A, 1], "changed")
        self.assertEqual(self.made()["unrepaired"], [])
        self.assertTrue((self.folder / "jpeg" / f"{A}-frame-1-v2.jpg").exists())

    def test_stop_and_the_end_of_the_program(self):
        real = exports.Exports.export_many

        def slowly(scan, *a, **k):
            finish.finish.stop()
            return real(scan, *a, **k)
        with mock.patch.object(exports.Exports, "export_many", slowly):
            s = self.does("make", leave=[], scans=self.keep)
        self.assertEqual((s["stopped"], s["parcel"], len(list(self.folder.glob("jpeg/*")))), (True, None, 1))
        self.assertEqual(exports.AT_WORK, [])
        self.stay("has to be created first")
        self.made()
        with mock.patch.object(finish, "finish", finish.Finish()):  # the program was started anew: what it knew is gone
            self.stay("has to be created first")

    def test_a_full_disk_says_so_and_leaves_no_half_file(self):
        with mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=1000)):
            self.assertIn("not enough room", self.does("make", leave=[], scans=self.keep)["error"])
        self.assertFalse((self.folder / "jpeg").exists())
        real, at = atomic.writing, []

        def full(path, mode="wb"):
            at.append(Path(path).name)
            if Path(path).suffix == ".dng":
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(path, mode)
        with mock.patch.object(dng.atomic, "writing", full):
            s = self.does("make", leave=[], scans=self.keep)
        self.assertIn("The disk is full", s["error"])
        self.assertEqual((s["parcel"], [p for p in self.folder.rglob("*.tmp")], self.trashed), (None, [], []))
        self.stay("has to be created first")


class NothingGoes(Roll):
    def test_a_half_an_empty_and_a_missing_file(self):
        jpeg, negative = self.folder / "jpeg" / f"{A}-frame-1.jpg", self.folder / "dng" / f"{B}-frame-1.dng"
        for path, does in ((jpeg, lambda p, d: p.write_bytes(d[:len(d) // 2])), (negative, lambda p, d: p.write_bytes(d[:-10])), (jpeg, lambda p, d: p.write_bytes(b"")),
                           (negative, lambda p, d: p.unlink()), (self.folder / "contact-sheet.jpg", lambda p, d: p.unlink()), (negative, lambda p, d: p.write_bytes(d[:-10] + bytes(10)))):
            with self.subTest(path=path.name):
                self.made()
                path = max(path.parent.glob(f"{path.stem}*"), key=lambda p: p.stat().st_mtime_ns)
                does(path, path.read_bytes())
                self.stay("Nothing was moved")

    def test_the_checks_themselves(self):
        out = io.BytesIO()
        Image.fromarray(np.random.default_rng(1).integers(0, 255, (60, 90, 3), np.uint8)).save(out, "JPEG", quality=95)
        whole = out.getvalue()
        parcel.check_jpeg(whole, (90, 60))
        flat = io.BytesIO()
        Image.new("RGB", (90, 60), (9, 9, 9)).save(flat, "JPEG")
        for data, size, words in ((whole[:len(whole) // 2], (90, 60), "end"), (whole[:-2], (90, 60), "whole|end"), (b"", (90, 60), "empty"), (whole, (60, 90), "90 x 60"), (flat.getvalue(), (90, 60), "one colour")):
            with self.assertRaisesRegex(ValueError, words):
                parcel.check_jpeg(data, size)
        scan = self.held(A)
        path = self.export(A, [1], [{"format": "dng"}])[0]
        want, data = parcel.samples(scan, 1, scan.settings(1)), path.read_bytes()
        parcel.check_dng(data, want)
        for bad, words in ((data[:-1], "cut short"), (b"", "empty"), (data[:100], "whole|read"), (data[:-2] + b"\x01\x02", "not that of the scan")):
            with self.assertRaisesRegex(ValueError, words):
                parcel.check_dng(bad, want)

    def test_a_frame_changed_after_the_check(self):
        for n, words in ((1, "frame 7"), (4, "frame 10")):  # one that was left out counts as well
            self.made()
            self.ask("PUT", f"/api/frame/{n}/settings?scan={B}", {"brightness": 0.1 * n})
            self.stay(words)
        self.made()
        self.mark(A, 1)
        self.stay("changed after the archive was created")

    def test_a_frame_changed_while_the_parcel_is_made_is_made_again(self):
        one, done = finish.Finish._frame, []

        def frame(this, *a):
            got = one(this, *a)
            if not done:
                done.append(1)
                self.ask("PUT", f"/api/frame/1/settings?scan={A}", {"brightness": 0.3})
            return got
        with mock.patch.object(finish.Finish, "_frame", frame):
            self.made()
        self.assertIn("brightness 0.3", (self.folder / "darkroom-notes.txt").read_text("utf-8-sig"))
        self.assertTrue((self.folder / "jpeg" / f"{A}-frame-1-v2.jpg").exists())
        self.assertEqual(self.states()[A, 1], "exported")

    def test_a_strip_missing_or_moved_out(self):
        self.made()
        server.Handler.put_away(self.scans.resolve() / B)
        dust.forget(self.scans.resolve() / B)
        (self.scans / B).rename(self.top / "elsewhere")
        self.stay("missing")
        self.assertIn("missing", self.does("look")["error"])
        self.assertIn("missing", self.does("make", leave=[], scans=self.keep)["error"])
        (self.top / "elsewhere").rename(self.scans / B)
        self.made()
        self.ask("POST", "/api/rolls/move", {"strips": [B], "roll": None})
        self.stay("not those in the archive")

    def test_others_at_work(self):
        self.made()
        scan = self.held(A)
        with scan.export_lock:
            self.stay("Busy: when the export is done")
        self.made()
        exports.AT_WORK.append(self.scans.resolve() / B)
        self.stay("Busy: when the export is done")
        exports.AT_WORK.clear()
        self.made()
        with dust.marks_of(scan).mending:
            self.stay("Busy: when the dust repair is done")
        self.made()
        with self.station.holding():
            self.stay("The scanner is busy")
        self.made()
        rollwork.work.state = {**rollwork.IDLE, "running": True, "strips": [B]}
        self.stay("the dust repair of the roll")

    def test_an_export_under_way_ends_before_the_parcel_is_made(self):
        scan = self.held(A)
        scan.export_lock.acquire()
        threading.Timer(0.6, scan.export_lock.release).start()
        self.made()

    @unittest.skipUnless(sys.platform == "win32", "only Windows moves no folder with a file open in it")
    def test_a_file_open_in_another_program(self):
        self.made()
        with open(self.scans / B / "pass.raw", "rb"), mock.patch.object(finish._open_file, "__defaults__", (0.3,)):
            self.stay("pass.raw of the strip")
        self.until(lambda: self.ask("GET", f"/api/scan?scan={A}")[1], lambda s: s.get("ready"))  # and the strips are open again

    def test_the_bin_is_too_small_or_refuses(self):
        self.room = {"why": "This is larger than the Recycle Bin of its disk may hold.", "crowded": False}
        self.assertIn("larger", self.made()["refused"])
        self.stay("larger than the Recycle Bin")
        self.room = {"why": None, "crowded": False}
        self.made()

        def no(folder, seconds=10.0):
            raise recycle.NoBin("Windows would have removed it for good.")
        with mock.patch.object(recycle, "trash", no):
            self.stay("removed it for good")
        self.made()

        def second(folder, seconds=10.0):
            if folder.name == B:
                raise recycle.Refused("refused")
            self.trash(folder)
        with mock.patch.object(recycle, "trash", second):
            s = self.does("remove", confirm=[A, B])
        self.assertIn("1 of 2 strips are in the Recycle Bin", s["error"])
        self.assertEqual(([r["strips"] for r in self.ask("GET", "/api/rolls")[1]["rolls"]], (self.scans / B / "pass.raw").is_file()), ([[B]], True))

    def test_other_names_than_those_asked_about(self):
        self.made()
        self.stay("created first", confirm=[A])
        self.made()
        other = self.ask("POST", "/api/rolls/new", {"name": "Other"})[1]["id"]
        self.assertEqual(self.ask("POST", "/api/rolls/finish", {"what": "remove", "id": other, "confirm": [A, B]})[0], 409)

    def test_a_folder_in_the_scans_and_a_junction_back_into_them(self):
        jsonfile.change(self.scans / "editor.json", **{rollfolder.PREF: {"folder": str(self.scans / A)}})
        self.assertIn("scans folder", self.does("make", leave=[], scans=self.keep)["error"])
        jsonfile.change(self.scans / "editor.json", **{rollfolder.PREF: {}})
        link = self.top / "link"
        if not junction(link, self.scans / A):
            self.skipTest("no junctions here")
        jsonfile.change(self.scans / "editor.json", **{rollfolder.PREF: {"folder": str(link)}})
        self.assertIn("scans folder", self.does("make", leave=[], scans=self.keep)["error"])
        jsonfile.change(self.scans / "editor.json", **{rollfolder.PREF: {}})
        self.made()  # the folder of the pictures is exchanged for a junction into a strip afterwards
        (self.scans / B / "hidden").mkdir()
        shutil.copytree(self.folder / "jpeg", self.scans / B / "hidden", dirs_exist_ok=True)
        shutil.rmtree(self.folder / "jpeg")
        self.assertTrue(junction(self.folder / "jpeg", self.scans / B / "hidden"))
        self.stay("lies inside the strip")
        os.rmdir(self.folder / "jpeg")
        self.made()
        self.assertTrue(junction(self.scans / A / "way", self.top / "bin"))  # a link in what goes
        self.stay("holds a link")
        os.rmdir(self.scans / A / "way")

    def test_a_folder_chosen_for_a_format_inside_a_strip(self):
        old = self.scans / A / "export" / "jpeg" / "frame-1.jpg"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"a picture of before")
        (self.scans / A / "mine").mkdir()
        jsonfile.change(self.scans / "editor.json", export={"targets": [{"format": "jpeg", "folder": str(self.scans / A / "mine")}]})
        self.assertIn("chosen for exports lies inside", self.made()["refused"])
        self.stay("chosen for exports lies inside")

    def test_the_folders_chosen_for_exports_cannot_be_read(self):
        self.made()
        with out_of_reach(self.scans.resolve() / "editor.json"):
            self.stay("in use")  # one of them may lie in a strip

    def test_a_strip_on_its_way_is_not_opened(self):
        with mock.patch.object(finish, "GOING", {self.scans.resolve() / A}):
            self.assertEqual(self.ask("POST", "/api/open", {"name": A})[0], 409)


if __name__ == "__main__":
    unittest.main()
