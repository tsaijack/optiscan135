"""The archive of a roll in a place of its own, with the original scans in it, and a roll opened again from there (app/scankeep.py, app/finish.py).
Film cannot be scanned again for ever: whatever goes wrong at whatever step, the source has to be whole after it, nothing half may pass
for whole in the archive, and the next try has to come to its end."""

import builtins
import contextlib
import errno
import json
import os
import shutil
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import test_finish as before  # it sets the path to app/
import dust
import filmkind
import finish
import jsonfile
import parcel
import rollfolder
import rolls
import scankeep
from clearing import No
from optiscan.picture import irmarks

A, B = before.A, before.B
S, T, P = "20200101-110000", "20200101-120000", "20200101-100000"  # two strips and the preview both were made from
NEWER = "20261225-100000"  # a preview made after it: the scanner goes on from the newest one
OLD_TIME = 1_798_305_273_123_456_700


def everything(folder: Path) -> dict:
    """{path: (its bytes, the checksum of a large file, and its time)} of all that lies in the folder."""
    of = lambda data: data if len(data) < 20000 else rollfolder.checksum(data)  # noqa: E731
    return {p.relative_to(folder).as_posix(): (of(p.read_bytes()), p.stat().st_mtime_ns) for p in sorted(folder.rglob("*")) if p.is_file()}


class Folders(unittest.TestCase):
    """A scans folder and an archive with small files: only what is copied, proved and brought back."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scans, self.top = Path(tmp.name).resolve() / "scans", Path(tmp.name).resolve() / "archive" / "Holiday"
        self.top.mkdir(parents=True)
        random = np.random.default_rng(1)
        for name, of in ((P, None), (S, P), (T, P)):
            self.put(f"{name}/pass.raw", random.bytes(3 * 4096 + 77))
            self.put(f"{name}/scan.json", json.dumps({"dpi": 3600 if of else 300, "of": of}))
        self.put(f"{S}/infrared.raw", random.bytes(5000))
        self.put(f"{S}/edit.json", '{"frames": {"1": {"brightness": 0.25}}}')
        self.put(f"{S}/dust-marks/marks.json", '{"frames": {}}')
        self.put(f"{S}/dust-marks/patch-1.npz", b"a repair")
        self.put(f"{S}/dust-marks/repaired-1.tif", b"made again from it")
        self.put(f"{S}/dust-marks/infrared-1.json", b"{}")
        self.put(f"{S}/app-cache/strip-1.jpg", b"small")
        self.put(f"{S}/export/jpeg/frame-1.jpg", b"exported before")
        self.put(f"{S}/passes-as-read/one.raw", b"")
        self.put("editor.json", '{"sounds": false}')
        self.roll = rolls.new(self.scans, "Holiday", [S, T])
        self.folders = [self.scans / S, self.scans / T]
        self.wanted = finish.Finish()._wanted(self.scans, self.roll, self.folders, self.top)
        p = mock.patch.object(rollfolder, "CHUNK", 4096)  # so that a file is more than one piece
        p.start()
        self.addCleanup(p.stop)

    def put(self, name, data):
        path = self.scans / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        os.utime(path, ns=(OLD_TIME, OLD_TIME + len(name) * 100))
        return path

    def copy(self, go_on=lambda size: None):
        copy = scankeep.Copy(self.top, scankeep.SCANS, self.wanted, go_on)
        return (copy, *copy.write())

    def listed(self, folder, files):
        """The list of the archive, as Finish.make writes it."""
        kept = {"folder": folder.name, "strips": [S, T], "previews": [P] if (self.scans / P).exists() else [], "missing": [], "unknown": [], "files": files}
        return scankeep.note(self.top, {"version": 1, "roll": rolls.listed(self.scans)[0], "scans": kept}, "2026-12-27 05:00")

    def archived(self):
        _, folder, files = self.copy()
        self.listed(folder, files)
        return folder

    def away(self):
        """What the scans folder held, which is gone after it; the archive stays."""
        had = everything(self.scans)
        shutil.rmtree(self.scans)
        self.scans.mkdir()
        return had

    def right(self, folder):
        """The files of the scans in the archive are those of the source, with their times, and none is half there."""
        there, wanted = everything(folder), self.wanted()
        self.assertEqual(set(there), set(wanted))
        for rel, value in wanted.items():
            if isinstance(value, Path):
                self.assertEqual(there[rel], (value.read_bytes(), value.stat().st_mtime_ns), rel)


class Copied(Folders):
    def test_everything_but_what_is_made_again_and_the_exports(self):
        copy, folder, files = self.copy()
        self.assertEqual(folder, self.top / "scans")
        self.right(folder)
        names = set(files)
        for name in (f"{S}/pass.raw", f"{S}/infrared.raw", f"{S}/dust-marks/patch-1.npz", f"{S}/app-cache/strip-1.jpg", f"{S}/passes-as-read/one.raw", f"{P}/pass.raw", "editor.json", f"rolls/{self.roll}.json"):
            self.assertIn(name, names)
        self.assertFalse({n for n in names if "repaired" in n or "export" in n})
        self.assertEqual(json.loads((folder / "rolls" / f"{self.roll}.json").read_text())["archived"], {"folder": str(self.top)})
        self.assertEqual(copy.stamps, scankeep.stamps([*self.folders, self.scans / P]))

    def test_a_second_time_nothing_is_written(self):
        folder = self.archived()
        had = everything(self.top)
        with mock.patch.object(scankeep, "write", side_effect=AssertionError("written")):
            self.assertEqual(self.archived(), folder)
        self.assertEqual(everything(self.top), had)

    def test_a_preview_that_is_missing_is_said_and_one_that_cannot_be_told(self):
        shutil.rmtree(self.scans / P)
        self.assertEqual(scankeep.previews_for(self.scans, self.folders), ([], [P], []))
        self.put(f"{T}/scan.json", "{half")
        self.assertEqual(scankeep.previews_for(self.scans, self.folders), ([], [P], [T]))
        self.right(self.copy()[1])

    def test_a_file_that_is_another_one_is_never_written_over(self):
        self.archived()
        had = everything(self.top / "scans")
        self.put(f"{S}/edit.json", '{"frames": {"1": {"brightness": 0.75}}}')
        folder = self.archived()
        self.assertEqual(folder, self.top / "scans (2)")
        self.right(folder)
        self.assertEqual(everything(self.top / "scans"), had)
        self.assertTrue(os.path.samefile(folder / S / "pass.raw", self.top / "scans" / S / "pass.raw"))  # a second name, no second gigabyte
        self.assertEqual(scankeep.listed(self.top)[0][0].name, "archive-v2.json")
        self.assertEqual(scankeep._of(self.top)["folder"], folder)

    def test_no_second_name_where_the_disk_has_none(self):
        self.archived()
        self.put(f"{S}/edit.json", "{}")
        with mock.patch.object(os, "link", side_effect=OSError(errno.EPERM, "not here")):
            folder = self.archived()
        self.right(folder)
        self.assertFalse(os.path.samefile(folder / S / "pass.raw", self.top / "scans" / S / "pass.raw"))

    def test_a_copy_that_went_bad_on_the_disk_is_found_out_and_left(self):
        self.archived()
        path = self.top / "scans" / S / "pass.raw"
        data, at = bytearray(path.read_bytes()), path.stat().st_mtime_ns
        data[5000] ^= 1
        path.write_bytes(data)
        os.utime(path, ns=(at, at))  # its size and time say that it is right
        folder = self.archived()
        self.assertEqual((folder.name, path.read_bytes()), ("scans (2)", bytes(data)))
        self.right(folder)
        self.assertFalse(os.path.samefile(folder / S / "pass.raw", path))

    def test_something_more_in_the_folder_of_a_strip(self):
        self.archived()
        (self.top / "scans" / S / "cut.json").write_text("{}")  # the source has no cut: opened there, the strip would be another one
        self.assertEqual(self.archived().name, "scans (2)")

    def test_a_folder_of_something_else_with_that_name(self):
        (self.top / "scans" / S).mkdir(parents=True)
        (self.top / "scans" / S / "pass.raw").write_bytes(b"mine")
        self.right(self.archived())
        self.assertEqual((self.top / "scans" / S / "pass.raw").read_bytes(), b"mine")

    def test_the_pictures_of_the_frames_of_a_strip_without_its_preview(self):
        """clearing.remakeable keeps them, since they would come out otherwise: so they are copied, and another one in the archive or here is no small matter."""
        shutil.rmtree(self.scans / P)
        for name in (f"{S}/app-cache/meta-m1.json", f"{S}/app-cache/preview-1-m1.npy"):
            self.put(name, b"as it was")
        folder = self.archived()
        self.right(folder)
        self.assertEqual({n for n in scankeep.stamps(self.folders) if "app-cache" in n}, {f"{S}/app-cache/meta-m1.json", f"{S}/app-cache/preview-1-m1.npy"})  # and strip-1.jpg is none
        (folder / S / "app-cache" / "preview-1-m1.npy").write_bytes(b"as it was not")
        self.assertEqual(self.archived().name, "scans (2)")
        self.put(f"{S}/app-cache/preview-1-m1.npy", b"another")
        shutil.rmtree(self.scans / T)
        with self.assertRaisesRegex(No, f"The strip {S} is in the scans folder already and is not as it was archived"):
            scankeep.back(self.top, self.scans, lambda size: None)

    def test_a_link_in_a_strip(self):
        if not before.junction(self.scans / S / "way", self.top):
            self.skipTest("no junctions here")
        with self.assertRaisesRegex(No, "holds a link"):
            self.copy()
        os.rmdir(self.scans / S / "way")

    def test_a_disk_that_rounds_the_times(self):
        real = os.utime
        for step in (2_000_000_000, 10_000_000, 1_000):  # FAT, exFAT, and one that keeps microseconds
            with mock.patch.object(os, "utime", lambda path, ns: real(path, ns=tuple(v // step * step for v in ns))):
                self.assertFalse(scankeep.keeps_times(self.top))
                with self.assertRaisesRegex(No, "exact times"):
                    self.copy()
            self.assertEqual([p for p in self.top.rglob("*") if p.is_file()], [])
        self.assertTrue(scankeep.keeps_times(self.top))
        self.assertEqual([p for p in self.top.rglob("*") if p.is_file()], [])

    def test_a_copy_the_disk_took_badly(self):
        real = os.fsync

        def bad(fd):  # what was written is not what lies there
            if os.fstat(fd).st_size == 5000:
                os.lseek(fd, 9, 0)
                os.write(fd, b"\0\0\0")
            real(fd)
        had = everything(self.scans)
        with mock.patch.object(os, "fsync", bad), self.assertRaisesRegex(No, "infrared.raw in the archive is not like it"):
            self.copy()
        self.assertEqual(everything(self.scans), had)

    def test_a_source_that_cannot_be_read(self):
        real = rollfolder.pieces

        def sick(path):
            if Path(path) == self.scans / S / "infrared.raw":
                raise OSError(errno.EIO, "a sector cannot be read")
            return real(path)
        with mock.patch.object(rollfolder, "pieces", sick), self.assertRaisesRegex(OSError, "sector"):
            self.copy()


class Faults(Folders):
    """The n-th step fails, for every n there is."""

    STEPS = ((builtins, "open"), (os, "fsync"), (os, "utime"), (os, "rename"), (os, "link"), (os, "stat"), (os, "remove"), (Path, "mkdir"), (rollfolder, "pieces"))

    @contextlib.contextmanager
    def failing(self, target, name, n, error):
        """The n-th call of `target.name` that is about the archive or the folder in which a roll is put together raises `error`. Yields the calls."""
        real, calls, mine = getattr(target, name), [], (str(self.top), scankeep.COMING)

        def call(*a, **k):
            about = a[0] if a else ""
            text = str(about) if isinstance(about, (str, Path)) else mine[0]  # a number: a file this program has open
            if any(m in text for m in mine) and not (name == "open" and "r" in str((*a, "")[1])):  # a file that cannot be read is another test
                calls.append(text)
                if len(calls) == n:
                    raise error()
            return real(*a, **k)
        with mock.patch.object(target, name, call):
            yield calls

    def setUp(self):
        super().setUp()
        p = mock.patch.object(os, "fsync", lambda fd: None)  # hundreds of copies: only that it is called counts
        p.start()
        self.addCleanup(p.stop)

    def every(self, run, after):
        """`run` with a failure at every step of every kind, a full disk and one that is gone in turn; `after(what)` looks at what it left. How many there were."""
        count = 0
        for target, name in self.STEPS:
            for n in range(1, 10 ** 4, 5 if name == "stat" else 1):  # of those there are hundreds
                what, failed = f"{name} no. {n}", None
                with self.failing(target, name, n, self.FULL if n % 2 else self.GONE) as calls:
                    try:
                        run()
                    except (OSError, No) as e:
                        failed = e
                after(what, failed)
                if len(calls) < n:
                    self.assertIsNone(failed, what)
                    break
                count += 1
        return count

    FULL = staticmethod(lambda: OSError(errno.ENOSPC, "No space left on device"))
    GONE = staticmethod(lambda: OSError(errno.EINVAL, "The device is not ready", None, 21) if os.name == "nt" else OSError(errno.EIO, "gone"))

    def test_the_copy_stops_anywhere(self):
        had = everything(self.scans)

        def after(what, failed):
            self.assertEqual(everything(self.scans), had, what)
            wanted = self.wanted()
            for rel, (data, at) in everything(self.top).items():  # what has a name is whole
                if not rel.endswith(".tmp"):
                    value = wanted[rel.split("/", 1)[1]]
                    self.assertEqual(data, value if isinstance(value, bytes) else value.read_bytes(), (what, rel))
            if failed is None:
                self.right(self.top / "scans")
            else:
                self.assertIsInstance(failed, OSError, what)
                self.right(self.copy()[1])  # and then it comes to its end
                self.assertFalse((self.top / "scans (2)").exists(), what)
            shutil.rmtree(self.top)
            self.top.mkdir()
        self.assertGreater(self.every(self.copy, after), 60)

    def test_stop_at_every_piece(self):
        had, n = everything(self.scans), 0
        while True:
            n += 1
            at = []

            def go_on(size):
                at.append(size)
                if len(at) == n:
                    raise finish.Stopped()
            try:
                self.copy(go_on)
                break
            except finish.Stopped:
                self.assertEqual(everything(self.scans), had)
                self.assertFalse([p for p in self.top.rglob("*.tmp")])
        self.assertGreater(n, 5)
        self.right(self.top / "scans")

    def test_a_change_while_they_are_copied_is_copied_too(self):
        """Another edit, a file more, one less, a pass straightened, while the scans are copied: the archive has what the source has at the end."""
        def less():
            with contextlib.suppress(PermissionError):  # Windows removes no file that is being read
                (self.scans / S / "dust-marks" / "patch-1.npz").unlink(missing_ok=True)

        def now(name, data):
            (self.scans / name).write_bytes(data)
        changes = {"edit": lambda: now(f"{S}/edit.json", os.urandom(9)), "more": lambda: now(f"{T}/cut.json", os.urandom(9)), "less": less,
                   "pass": lambda: os.utime(self.scans / S / "pass.raw"), "name": lambda: rolls.change(self.scans, self.roll, name=f"Holiday {time.perf_counter_ns()}"),
                   "size": lambda: now(f"{T}/pass.raw", os.urandom(9000))}
        for k, (what, change) in enumerate(changes.items()):
            for n in range(1 + k % 3, 26, 3):  # about 25 pieces: each change at every third, others for each
                at = []

                def go_on(size):
                    at.append(size)
                    if len(at) == n:
                        change()
                copy, folder, _ = self.copy(go_on)
                with self.subTest(what=what, piece=n):
                    self.right(folder)
                    self.assertEqual(copy.stamps, scankeep.stamps([*self.folders, self.scans / P]))
                shutil.rmtree(self.top)
                self.top.mkdir()
                self.setUpAgain()

    def setUpAgain(self):
        self.put(f"{S}/dust-marks/patch-1.npz", b"a repair")
        self.put(f"{S}/edit.json", "{}")
        (self.scans / T / "cut.json").unlink(missing_ok=True)

    def test_a_file_that_is_longer_when_it_was_read(self):
        """Settings saved at that moment: what was read ends before the file does. That is a change, and no sick disk."""
        real, done, path = rollfolder.pieces, [], self.scans / S / "edit.json"

        def pieces(p):
            for piece in real(p):
                if Path(p) == path and not done:
                    done.append(1)
                    path.write_text(json.dumps({"frames": {"1": {"brightness": 0.5, "contrast": 0.25}}}))
                yield piece
        with mock.patch.object(rollfolder, "pieces", pieces):
            folder = self.copy()[1]
        self.assertEqual(done, [1])
        self.right(folder)

    def test_changed_again_and_again(self):
        with self.assertRaisesRegex(No, "being changed meanwhile"):
            self.copy(lambda size: (self.scans / S / "edit.json").write_bytes(os.urandom(9)))

    def test_a_strip_that_goes_meanwhile_is_no_shorter_list(self):
        at = []

        def go_on(size):
            at.append(1)
            if len(at) == 2:
                (self.scans / T).rename(self.scans.parent / "elsewhere")
        with self.assertRaises((OSError, No)):
            self.copy(go_on)

    def test_the_way_back_stops_anywhere(self):
        self.archived()
        had, archive = self.away(), everything(self.top)
        want = {rel: v for rel, v in had.items() if rel.split("/")[0] in (S, T, P) and "repaired" not in rel and "/export/" not in rel}

        def run():
            scankeep.back(self.top, self.scans, lambda size: None)

        def after(what, failed):
            self.assertEqual(everything(self.top), archive, what)
            there = everything(self.scans)
            for name in (S, T, P):  # a folder that is there is whole
                if (self.scans / name).exists():
                    self.assertEqual({r: v for r, v in there.items() if r.startswith(name)}, {r: v for r, v in want.items() if r.startswith(name)}, what)
            if failed is not None:
                self.assertIsInstance(failed, (OSError, No), what)
                run()
            now = everything(self.scans)
            self.assertEqual({r: v for r, v in now.items() if r.split("/")[0] in (S, T, P)}, want, what)
            self.assertEqual([(r["name"], r["strips"], bool(r.get("archived"))) for r in rolls.listed(self.scans)], [("Holiday", [S, T], True)], what)
            self.assertEqual([p.name for p in self.scans.iterdir() if p.name.startswith(".") and any(q.is_file() for q in p.rglob("*"))], [], what)
            shutil.rmtree(self.scans)
            self.scans.mkdir()
        self.assertGreater(self.every(run, after), 60)


class Back(Folders):
    def back(self, **k):
        return scankeep.back(self.top, self.scans, lambda size: None, **k)

    def refused(self, words):
        had = everything(self.scans)
        with self.assertRaisesRegex(No, words):
            self.back()
        self.assertEqual(everything(self.scans), had)

    def test_as_it_was(self):
        self.archived()
        had = self.away()
        got = self.back()
        self.assertEqual(got, {"roll": self.roll, "strips": [S, T], "name": "Holiday", "changed": []})
        for rel, v in everything(self.scans).items():
            if not rel.startswith("rolls/"):
                self.assertEqual(had[rel], v)
        r = rolls.listed(self.scans)[0]
        self.assertEqual((r["id"], r["strips"], r["archived"]), (self.roll, [S, T], {"folder": str(self.top), "made": "2026-12-27 05:00"}))
        self.assertFalse((self.scans / "editor.json").exists())  # the choices of now are not touched
        self.refused("in the scans folder already")

    def test_the_kind_of_film_of_each_strip(self):
        """What was chosen for the next scan, then or now, is of no strip that is there."""
        for name, film in ((S, "bw"), (T, "positive"), (P, None)):
            jsonfile.change(self.scans / name / "scan.json", **({"film": film} if film else {}))
        self.put("editor.json", '{"film": "positive"}')
        self.archived()
        self.assertEqual([filmkind.of(self.top / "scans" / n) for n in (S, T, P)], ["bw", "positive", "colour"])
        self.away()
        self.put("editor.json", '{"film": "bw"}')
        self.back()
        self.assertEqual([filmkind.of(self.scans / n) for n in (S, T, P)], ["bw", "positive", "colour"])
        self.assertEqual(json.loads((self.scans / "editor.json").read_text()), {"film": "bw"})

    def test_archived_again_after_it_nothing_is_written(self):
        folder = self.archived()
        self.away()
        self.back()
        had = everything(folder)
        self.assertEqual(self.copy()[1], folder)
        self.assertEqual(everything(folder), had)

    def test_a_list_that_cannot_be_read_now_is_not_passed_over(self):
        """The one before it is of an earlier time: the roll would come back as it was then, or that one would be taken for the newest."""
        self.archived()
        first = scankeep.listed(self.top)[0][1]
        self.put(f"{S}/edit.json", '{"frames": {"1": {"brightness": 0.75}}}')
        self.archived()
        last = scankeep.listed(self.top)[0][0]
        self.assertEqual(last.name, "archive-v2.json")
        had = self.away()
        with before.out_of_reach(last):
            self.assertRaises(OSError, self.back)
            self.assertRaises(OSError, scankeep.note, self.top, {k: v for k, v in first.items() if k != "made"}, "2026-12-28 05:00")
            self.assertEqual(scankeep.found(self.top.parent, self.scans), [])
        self.assertEqual((list(self.scans.iterdir()), len(scankeep.listed(self.top))), ([], 2))
        self.back()
        self.assertEqual((self.scans / S / "edit.json").read_bytes(), had[f"{S}/edit.json"][0])

    def test_a_roll_that_cannot_be_read_now(self):
        """It may have a strip in it, or be this very roll: nothing is taken out of it, and no second one is made."""
        self.archived()
        shutil.rmtree(self.scans / T)
        other = rolls.new(self.scans, "Best of", [S])
        for roll in (other, self.roll):
            had = everything(self.scans)
            with before.out_of_reach(self.scans / "rolls" / f"{roll}.json"):
                self.assertRaises(OSError, self.back)
            self.assertEqual(everything(self.scans), had)
            if roll == other:
                rolls.undo(self.scans, other)
                rolls.move(self.scans, [S], self.roll)
        self.back()
        self.assertEqual([(r["id"], r["strips"]) for r in rolls.listed(self.scans)], [(self.roll, [S, T])])

    def test_the_file_of_the_roll_cannot_be_read_when_its_strips_are_gone(self):
        path = self.scans / "rolls" / f"{self.roll}.json"
        made = {"roll": self.roll, "folders": self.folders, "with": [], "record": finish.Finish._said(rolls.listed(self.scans)[0])}
        with before.out_of_reach(path):
            self.assertIn("cannot be read", finish.Finish()._undone(self.scans, made))
        self.assertTrue(path.exists())
        self.assertIsNone(finish.Finish()._undone(self.scans, made))
        self.assertFalse(path.exists())

    def test_a_damaged_archive(self):
        folder = self.archived()
        self.away()
        for name in (f"{S}/pass.raw", f"{P}/pass.raw", f"{S}/edit.json", f"{T}/scan.json"):
            path = folder / name
            data, at = path.read_bytes(), path.stat().st_mtime_ns
            for bad, words in ((data[:-1], "not as it was written"), (b"", "not as it was written"), (data[:3] + b"\x01" + data[4:], "not as it was written"), (None, "is missing")):
                with self.subTest(name=name, bad=bad and len(bad)):
                    path.unlink()
                    if bad is not None:
                        path.write_bytes(bad)
                        os.utime(path, ns=(at, at))
                    self.refused(words)
                    path.write_bytes(data)
                    os.utime(path, ns=(at, at))
        os.utime(folder / S / "pass.raw")  # only the time was lost: the list has it
        self.back()
        self.assertEqual((self.scans / S / "pass.raw").stat().st_mtime_ns, scankeep._of(self.top)["files"][f"{S}/pass.raw"]["mtime_ns"])

    def test_a_list_that_leads_elsewhere(self):
        self.archived()
        self.away()
        path = self.top / "archive.json"
        whole = json.loads(path.read_text())
        entry = whole["scans"]["files"][f"{S}/pass.raw"]

        def files(**more):
            return {**whole["scans"], "files": {**whole["scans"]["files"], **more}}
        for scans in (files(**{f"{S}/../../out.txt": entry}), files(**{f"{S}/..": entry}), files(**{f"{S}//a": entry}), files(**{f"{S}/C:/a": entry}), files(**{f"{S}/a\\..\\..\\b": entry}), files(**{f"{S}/x": {**entry, "bytes": "1"}}),
                      files(**{f"{S}/x": {**entry, "sha256": "?"}}), {**whole["scans"], "folder": "../.."}, {**whole["scans"], "strips": ["..", S]}, {**whole["scans"], "strips": [f"{S}/x"]}, {**whole["scans"], "strips": []},
                      {**whole["scans"], "previews": None}, {**whole["scans"], "files": []}, {**whole["scans"], "strips": [S, T, "20200101-000000"]}):
            path.write_text(json.dumps({**whole, "scans": scans}))
            self.refused("cannot be understood")
        path.write_text(json.dumps({**whole, "scans": None}))
        self.refused("without its scans")
        path.write_text("{half")
        self.refused("no archive")

    def test_the_last_archive_without_scans_takes_none_away(self):
        self.archived()
        scankeep.note(self.top, {"version": 1, "roll": {}, "scans": None}, "2026-12-28 05:00")
        self.away()
        self.assertEqual(self.back()["strips"], [S, T])

    def test_the_preview_stayed(self):
        self.archived()
        keep = self.scans.parent / "keep"
        (self.scans / P).rename(keep)
        self.away()
        keep.rename(self.scans / P)
        self.assertEqual(self.back()["changed"], [])
        shutil.rmtree(self.scans / S)
        shutil.rmtree(self.scans / T)
        shutil.rmtree(self.scans / "rolls")
        self.put(f"{P}/cut.json", "{}")  # it was worked on: it stays as it is, and that is said
        self.assertEqual(self.back()["changed"], [P])
        self.assertEqual((self.scans / P / "cut.json").read_bytes(), b"{}")
        shutil.rmtree(self.scans / S)
        self.put(f"{P}/pass.raw", b"another")
        self.refused(f"The preview {P} is in the scans folder already and is another one")

    def test_a_strip_that_is_there(self):
        self.archived()
        shutil.rmtree(self.scans / T)
        self.assertEqual(self.back()["strips"], [S, T])  # S is the same: only T comes
        self.assertEqual([r["strips"] for r in rolls.listed(self.scans) if r["strips"]], [[S, T]])
        shutil.rmtree(self.scans / T)
        self.put(f"{S}/edit.json", '{"frames": {}}')
        self.refused(f"The strip {S} is in the scans folder already and is not as it was archived")

    def test_a_strip_that_is_in_another_roll_is_not_taken_out_of_it(self):
        self.archived()
        shutil.rmtree(self.scans / T)
        other = rolls.new(self.scans, "Best of", [S])
        had = {r["id"]: r["strips"] for r in rolls.listed(self.scans)}
        self.refused(f"The strip {S} is in the roll Best of now. Take it out of that roll first")
        self.assertEqual({r["id"]: r["strips"] for r in rolls.listed(self.scans)}, had)
        self.assertFalse((self.scans / T).exists())
        rolls.undo(self.scans, other)
        self.back()
        self.assertEqual([(r["name"], r["strips"]) for r in rolls.listed(self.scans)], [("Holiday", [S, T])])
        rolls.move(self.scans, [S, T], rolls.new(self.scans, "Best of"))
        self.refused("its strips are in the roll Best of")

    def test_a_strip_put_into_another_roll_while_the_rest_is_copied(self):
        self.archived()
        shutil.rmtree(self.scans / T)
        done = []

        def go_on(size):
            if not done:
                done.append(rolls.new(self.scans, "Best of", [S]))
        with self.assertRaisesRegex(No, "in the scans folder again, whole, but not yet as a roll: The strip .* is in the roll Best of now"):
            self.back(go_on=go_on)
        self.assertEqual({r["name"]: r["strips"] for r in rolls.listed(self.scans)}["Best of"], [S])
        self.assertFalse([p for p in self.scans.iterdir() if p.name.startswith(".")])
        rolls.undo(self.scans, done[0])
        self.assertEqual(self.back()["strips"], [S, T])

    def test_into_the_roll_that_is_there_still(self):
        """Only one of two strips had gone: the other comes back to it, and no second roll of the name is made."""
        self.archived()
        shutil.rmtree(self.scans / T)
        rolls.forget(self.scans, T)
        rolls.change(self.scans, self.roll, name="Summer", notes="written since")
        got = self.back()
        self.assertEqual((got["roll"], got["name"]), (self.roll, "Summer"))
        self.assertEqual([(r["id"], r["name"], r["notes"], r["strips"]) for r in rolls.listed(self.scans)], [(self.roll, "Summer", "written since", [S, T])])
        rolls.move(self.scans, [S, T])  # and an empty one, too
        self.back()
        self.assertEqual([(r["id"], r["strips"]) for r in rolls.listed(self.scans)], [(self.roll, [S, T])])

    def test_the_preview_that_stayed_is_held_and_looked_at_again(self):
        self.archived()
        self.away()
        self.back()
        for name in (S, T):
            shutil.rmtree(self.scans / name)
        held = []
        self.back(go_on=lambda size: held.append((self.scans / P) in before.exports.AT_WORK and (self.scans / S) in before.exports.AT_WORK))
        self.assertEqual((set(held), before.exports.AT_WORK), ({True}, []))
        for name in (S, T):
            shutil.rmtree(self.scans / name)
        at = []

        def go_on(size):  # by another program: this one refuses
            at.append(size)
            if len(at) == 9:
                shutil.rmtree(self.scans / P)
        with self.assertRaisesRegex(No, f"{P} went out of the scans folder meanwhile. Nothing was changed"):
            self.back(go_on=go_on)
        self.assertEqual((sorted(p.name for p in self.scans.iterdir()), before.exports.AT_WORK), (["rolls"], []))
        self.back()
        self.assertTrue((self.scans / P / "pass.raw").exists())

    def test_strips_that_are_there_and_in_no_roll_can_be_opened(self):
        self.archived()
        rolls.undo(self.scans, self.roll)
        self.assertFalse(scankeep.found(self.top.parent, self.scans)[0]["here"])  # else its button is locked, and nothing else makes the roll again
        self.back()
        self.assertTrue(scankeep.found(self.top.parent, self.scans)[0]["here"])
        self.assertEqual(rolls.listed(self.scans)[0]["strips"], [S, T])

    def test_no_room_and_a_disk_that_rounds(self):
        self.archived()
        self.away()

        def full(size):
            raise No(f"{size} bytes do not fit")
        with self.assertRaisesRegex(No, "do not fit"):
            scankeep.back(self.top, self.scans, full)
        real = os.utime
        with mock.patch.object(os, "utime", lambda path, ns: real(path, ns=tuple(v // 10 ** 7 * 10 ** 7 for v in ns))):
            self.refused("exact times")
        self.assertEqual(list(self.scans.iterdir()), [])

    def test_the_archives_that_are_found(self):
        self.archived()
        (self.top.parent / "Other").mkdir()
        (self.top.parent / "Other" / "archive.json").write_text("{}")
        found = scankeep.found(self.top.parent, self.scans)
        self.assertEqual([(a["name"], a["folder"], a["strips"], a["here"], a["made"]) for a in found], [("Holiday", str(self.top), 2, True, "2026-12-27 05:00")])
        self.away()
        self.assertFalse(scankeep.found(self.top.parent, self.scans)[0]["here"])
        self.assertEqual(scankeep.found(self.top.parent / "none", self.scans), [])


class Two(before.Roll):
    """The whole of it over HTTP: two places, the scans kept."""
    keep = True

    def setUp(self):
        super().setUp()
        self.place = self.top / "disk" / "archives"
        self.place.mkdir(parents=True)
        self.archive = self.place / "Holiday"
        jsonfile.change(self.scans / "editor.json", **{rollfolder.ARCHIVE: {"folder": str(self.place)}})
        (self.scans / P).mkdir()
        (self.scans / P / "pass.raw").write_bytes(bytes(6 * 648 * 40))
        (self.scans / P / "scan.json").write_text(json.dumps({"dpi": 300}))
        for name in (A, B):
            size = (self.scans / name / "pass.raw").stat().st_size // (5184 * 6)
            np.random.default_rng(3).integers(30000, 40000, (size, 5184), "<u2").tofile(self.scans / name / "infrared.raw")
            jsonfile.change(self.scans / name / "scan.json", of=P)
            dust.marks_of(self.held(name)).fill = self.fill

    def back(self, path=None):
        self.assertEqual(self.ask("POST", "/api/rolls/finish", {"what": "back", "path": str(path or self.archive)}), (200, {"started": "back"}))
        return self.until(lambda: self.ask("GET", "/api/rolls/finish")[1], lambda s: not s["running"], 180)

    def newer(self):
        """A preview made later: the scanner goes on from it, and P is one of before."""
        (self.scans / NEWER).mkdir()
        (self.scans / NEWER / "pass.raw").write_bytes(bytes(6 * 648 * 40))
        (self.scans / NEWER / "scan.json").write_text(json.dumps({"dpi": 300}))

    def gone(self, previews=()):
        s = self.does("remove", confirm=[A, B], previews=list(previews))
        self.assertEqual((s["error"], self.trashed), (None, [A, B, *previews]))
        return s["gone"]

    def test_each_file_in_its_place_and_the_roll_opened_again(self):
        self.ask("PUT", f"/api/frame/1/settings?scan={A}", {"brightness": 0.25})
        self.mark(A, 1)
        look = self.does("look")["look"]
        self.assertEqual((look["folder"], look["archive"]["folder"], look["archive"]["chosen"]), (str(self.folder), str(self.archive), True))
        self.assertEqual((look["scans"]["previews"], look["scans"]["refused"], look["scans"]["bytes"] > look["scans"]["more"] - 1), ([P], None, True))
        self.assertFalse(self.archive.exists() or self.folder.exists())
        p = self.made()
        self.assertEqual(self.files(), ["contact-sheet.jpg", f"jpeg/{A}-frame-1.jpg", f"jpeg/{B}-frame-1.jpg"])
        self.assertEqual(self.files(self.archive), ["contact-sheet.jpg", "darkroom-notes.txt", f"dng/{A}-frame-1.dng", f"dng/{B}-frame-1.dng", f"infrared/{A}-frame-1.tif", f"infrared/{B}-frame-1.tif"])
        self.assertEqual((p["folder"], p["archive"], p["kept"]["previews"], p["kept"]["folder"], p["refused"]), (str(self.folder), str(self.archive), [P], str(self.archive / "scans"), None))
        for name in ("edit.json", "scan.json", "dust-marks/marks.json"):
            self.assertEqual((self.archive / "darkroom" / A / name).read_bytes(), (self.scans / A / name).read_bytes())
        text = (self.archive / "darkroom-notes.txt").read_text("utf-8-sig")
        for words in (f"The finished pictures are in another folder: {self.folder}", "scans      the original scans with the previews they need", "every sample as it was scanned"):
            self.assertIn(words, text)
        doc = json.loads((self.archive / "archive.json").read_text())
        self.assertEqual({(f["in"], f["path"].split("/")[0]) for f in doc["files"]}, {("pictures", "jpeg"), ("pictures", "contact-sheet.jpg"), ("archive", "dng"), ("archive", "infrared"), ("archive", "darkroom"), ("archive", "darkroom-notes.txt"), ("archive", "contact-sheet.jpg")})
        self.assertEqual((self.archive / "contact-sheet.jpg").read_bytes(), (self.folder / "contact-sheet.jpg").read_bytes())
        self.assertEqual([scankeep.archive_of(f) for f in (self.archive, self.archive / "scans" / A, self.place, self.scans)], [self.archive, self.archive, None, None])  # app/places.py
        for f in doc["files"]:
            data = ((self.folder if f["in"] == "pictures" else self.archive) / f["path"]).read_bytes()
            self.assertEqual((len(data), rollfolder.checksum(data)), (f["bytes"], f["sha256"]))
        had = everything(self.top / "disk")
        self.made()  # again: nothing is written
        self.assertEqual(everything(self.top / "disk"), had)
        states, wanted = self.states(), {n: scankeep.files_of(self.scans / n) for n in (A, B)}
        source = {rel: v for rel, v in everything(self.scans).items() if any(rel in w for w in wanted.values())}
        self.assertEqual((p["going"], p["staying"]), ([], [[P, "the scanner may still scan from it"]]))
        self.assertEqual(self.gone(), {"strips": [A, B], "previews": [], "stayed": [], "folder": str(self.archive), "pictures": str(self.folder), "kept": True, "roll": None})
        found = self.ask("GET", "/api/rolls/finish/archived")[1]["archives"]
        self.assertEqual([(a["name"], a["folder"], a["here"]) for a in found], [("Holiday", str(self.archive), False)])
        s = self.back()
        self.assertEqual((s["error"], s["back"]["strips"], s["back"]["changed"]), (None, [A, B], []))
        now = everything(self.scans)
        for rel, v in source.items():
            if not scankeep.loose(rel):
                self.assertEqual(now[rel], v, rel)
        r = self.ask("GET", "/api/rolls")[1]["rolls"][0]
        self.assertEqual((r["id"], r["name"], r["strips"], r["archived"]["folder"]), (self.roll, "Holiday", [A, B], str(self.archive)))
        for name in (A, B):
            self.open_strip(name)
        self.assertEqual(self.states(), states)  # exported as before: nothing about a frame is another
        self.assertEqual(self.ask("GET", f"/api/frame/1/settings?scan={A}")[1]["brightness"], 0.25)
        self.assertEqual(everything(self.top / "disk"), had)
        self.assertIn("in the scans folder already", self.back()["error"])

    def test_a_strip_opened_again_is_of_the_film_it_was(self):
        self.assertEqual(self.ask("POST", f"/api/film?scan={A}", {"film": "bw"})[0], 200)
        self.made()
        text = (self.archive / "darkroom-notes.txt").read_text("utf-8-sig")
        self.assertIn("black and white negative", text)
        self.assertIn("colour negative", text)
        self.gone()
        jsonfile.change(self.scans / "editor.json", film="positive")  # for the next scan
        self.assertIsNone(self.back()["error"])
        for name, film in ((A, "bw"), (B, "colour")):
            self.open_strip(name)
            self.assertEqual((self.held(name).film, filmkind.of(self.scans / name)), (film, film))
        self.made()
        self.assertFalse((self.archive / "scans (2)").exists())  # nothing about them is another

    def test_the_previews_go_with_their_strips(self):
        self.newer()
        self.ask("POST", "/api/rolls/move", {"strips": [P], "roll": self.roll, "before": A})
        had = {rel: v for rel, v in everything(self.scans).items() if rel.startswith(P)}
        p = self.made()
        self.assertEqual((p["going"], p["staying"]), ([P], []))
        self.assertEqual(p["scans"], sum(q.stat().st_size for n in (A, B, P) for q in (self.scans / n).rglob("*") if q.is_file()))
        self.assertEqual(self.gone([P])["previews"], [P])
        self.assertEqual((sorted(q.name for q in self.scans.iterdir() if q.is_dir()), self.ask("GET", "/api/rolls")[1]["rolls"]), ([NEWER, "rolls"], []))
        self.assertIsNone(self.back()["error"])
        self.assertEqual({rel: v for rel, v in everything(self.scans).items() if rel.startswith(P)}, had)
        self.assertEqual(self.ask("GET", "/api/rolls")[1]["rolls"][0]["strips"], [P, A, B])

    def test_a_preview_that_has_to_stay(self):
        self.newer()
        other = self.scans / "20261224-120000"
        other.mkdir()
        (other / "pass.raw").write_bytes(b"1")
        (other / "scan.json").write_text(json.dumps({"dpi": 3600, "of": P}))
        self.assertEqual(self.made()["staying"], [[P, "another scan needs it"]])
        (other / "scan.json").write_text("{half")
        self.assertIn("cannot be read", self.made()["staying"][0][1])
        (other / "scan.json").write_text(json.dumps({"dpi": 3600}))
        with mock.patch.object(type(self.station), "built_on", lambda station: {P}):
            self.assertEqual(self.made()["staying"], [[P, "the scanner may still scan from it"]])
        (self.scans / P / "export" / "jpeg").mkdir(parents=True)
        (self.scans / P / "export" / "jpeg" / "a.jpg").write_bytes(b"a picture, which is in no archive")
        self.assertEqual(self.made()["staying"], [[P, "exported files lie in it"]])
        shutil.rmtree(self.scans / P / "export")
        roll = self.ask("POST", "/api/rolls/new", {"name": "Other", "strips": [P]})[1]["id"]
        self.assertEqual(self.made()["staying"], [[P, "it is in the roll Other"]])
        self.ask("POST", "/api/rolls/undo", {"id": roll})
        self.assertEqual(self.made()["going"], [P])
        with mock.patch.object(type(self.station), "built_on", lambda station: {P}):  # since the question
            g = self.does("remove", confirm=[A, B], previews=[P])["gone"]
        self.assertEqual((self.trashed, g["previews"], g["stayed"]), ([A, B], [], [[P, "the scanner may still scan from it"]]))
        self.assertTrue((self.scans / P / "pass.raw").exists())

    def test_a_preview_when_a_roll_cannot_be_read(self):
        self.newer()
        roll = self.ask("POST", "/api/rolls/new", {"name": "Other", "strips": [P]})[1]["id"]
        self.made()
        with before.out_of_reach(self.scans.resolve() / "rolls" / f"{roll}.json"):  # it may be in that one
            self.assertIn("in use", self.does("remove", confirm=[A, B], previews=[P])["error"])
        self.assertEqual(self.trashed, [])

    def test_a_preview_goes_only_as_it_was_copied_and_when_it_was_asked_about(self):
        self.newer()
        self.made()
        (self.scans / P / "cut.json").write_text("{}")
        s = self.does("remove", confirm=[A, B], previews=[P])
        self.assertIn(f"{P}/cut.json changed after", s["error"])
        self.made()
        path = max(self.archive.glob("scans*")) / P / "pass.raw"
        at = path.stat().st_mtime_ns
        path.write_bytes(b"\1" + path.read_bytes()[1:])
        os.utime(path, ns=(at, at))
        self.assertIn("is not as it was written", self.does("remove", confirm=[A, B], previews=[P])["error"])
        self.made()
        self.assertIn("not those in the archive", self.does("remove", confirm=[A, B], previews=[NEWER])["error"])
        self.assertEqual(self.trashed, [])
        self.made()
        self.assertEqual(self.gone()["previews"], [])  # nobody asked
        self.assertTrue((self.scans / P / "pass.raw").exists())

    def test_a_preview_that_windows_does_not_take(self):
        self.newer()
        self.made()

        def trash(folder, seconds=10.0):
            if folder.name == P:
                raise before.recycle.Refused("Windows did not take it.")
            self.trash(folder)
        with mock.patch.object(before.recycle, "trash", trash):
            g = self.does("remove", confirm=[A, B], previews=[P])["gone"]
        self.assertEqual((g["strips"], g["previews"], g["stayed"], g["roll"], finish.GOING), ([A, B], [], [[P, "Windows did not take it."]], None, set()))
        self.assertTrue((self.scans / P / "pass.raw").exists())

    def test_a_roll_that_is_changed_after_the_archive(self):
        for keep in (True, False):
            self.keep = keep
            for change in ({"name": f"Summer {keep}"}, {"notes": f"from Oma {keep}"}):
                with self.subTest(keep=keep, change=change):
                    self.made()
                    self.ask("POST", "/api/rolls/change", {"id": self.roll, **change})
                    self.stay("the name, the notes or a setting of the roll was changed")
        self.keep = True
        self.made()

        def trash(folder, seconds=10.0):  # and at the last moment
            self.trash(folder)
            rolls.change(self.scans, self.roll, notes="written while they went")
        with mock.patch.object(before.recycle, "trash", trash):
            g = self.gone()
        self.assertEqual(g["roll"], "it was changed while its strips went")
        r = self.ask("GET", "/api/rolls")[1]["rolls"][0]
        self.assertEqual((r["id"], r["notes"], r["strips"]), (self.roll, "written while they went", []))
        self.assertEqual(self.back()["error"], None)
        self.assertEqual([(r["id"], r["notes"], r["strips"]) for r in self.ask("GET", "/api/rolls")[1]["rolls"]], [(self.roll, "written while they went", [A, B])])

    def test_a_roll_that_is_changed_while_it_is_archived(self):
        real, done = scankeep.Copy.write, []

        def write(copy):
            got = real(copy)
            if len(done) < 1:
                done.append(1)
                rolls.change(self.scans, self.roll, notes="a word more")
            return got
        for keep in (False, True):
            self.keep, done[:] = keep, []
            rolls.change(self.scans, self.roll, notes="")
            with mock.patch.object(scankeep.Copy, "write", write):
                self.made()
            self.assertEqual(scankeep.listed(self.archive)[0][1]["roll"]["notes"], "a word more")
            self.assertIn("a word more", max(self.archive.glob("darkroom-notes*.txt"), key=lambda p: p.stat().st_mtime_ns).read_text("utf-8-sig"))
        self.gone()

    def test_work_of_the_person_after_an_archive_without_the_scans(self):
        """What no key of a frame says: the marks looked at, a repair, a repaired picture, a file of the person's own."""
        self.keep = False
        self.mark(A, 1)
        marks = self.scans / A / "dust-marks"

        def looked_at():
            doc = json.loads((marks / "marks.json").read_text())
            doc["frames"]["1"]["checked"] = True
            (marks / "marks.json").write_text(json.dumps(doc))
        for what, change, words in (("checked", looked_at, "marks.json changed"), ("a repair", lambda: (marks / "patch-2.npz").write_bytes(b"a repair"), "patch-2.npz changed"),
                                    ("its picture", lambda: (marks / "repaired-2.jpg").write_bytes(b"a picture"), "repaired-2.jpg changed"), ("less", lambda: (marks / "repaired-2.jpg").unlink(), "repaired-2.jpg changed")):
            with self.subTest(what=what):
                self.made()
                change()
                self.stay(words)

    def test_a_repair_made_while_it_is_archived_is_in_the_picture(self):
        self.mark(A, 1)
        marks = dust.marks_of(self.held(A))

        def none(tile, hidden):
            raise RuntimeError("no model here")
        marks.fill = none
        real, done = scankeep.Copy.write, []

        def write(copy):
            if not done:
                done.append(1)
                marks.fill = self.fill
                self.ask("POST", f"/api/dust/repair/1?scan={A}")
                self.until(lambda: self.job(A), lambda j: not j["running"])
            return real(copy)
        self.keep = False
        with mock.patch.object(scankeep.Copy, "write", write):
            self.assertEqual(self.made()["unrepaired"], [])
        self.assertTrue((self.folder / "jpeg" / f"{A}-frame-1-v2.jpg").exists())

    def test_no_other_scans_folder_meanwhile(self):
        real, said, other = scankeep.write, [], self.top / "other scans"

        def write(value, path, *a, **k):
            if path.name == "infrared.raw":
                said.append(self.ask("POST", "/api/scans/folder", {"path": str(other)}))
            return real(value, path, *a, **k)
        with mock.patch.object(scankeep, "write", write):
            self.made()
            self.gone()
            self.assertIsNone(self.back()["error"])
        self.assertEqual({(status, "being archived or brought back" in d["error"]) for status, d in said}, {(409, True)})
        self.assertEqual(before.server.scanner.SCANS.resolve(), self.scans.resolve())

    def test_what_is_copied_when_stop_is_pressed_is_known_to_the_page(self):
        real, seen = scankeep.write, []

        def write(value, path, *a, **k):
            if path.name == "infrared.raw":
                seen.append(finish.finish.state["copying"])
            return real(value, path, *a, **k)
        with mock.patch.object(scankeep, "write", write):
            self.made()
        self.assertEqual((set(seen), finish.finish.state["copying"]), ({True}, False))

    def test_without_the_scans(self):
        self.keep = False
        self.newer()
        p = self.made()
        self.assertEqual((p["kept"], p["going"], p["staying"]), (None, [], []))
        self.assertFalse((self.archive / "scans").exists())
        self.assertIn("The original scans were not kept", (self.archive / "darkroom-notes.txt").read_text("utf-8-sig"))
        self.gone()
        self.assertTrue((self.scans / P / "pass.raw").exists())  # it is in no archive
        self.assertIn("without its scans", self.back()["error"])

    def test_nothing_goes_when_anything_changed(self):
        def flip(path):
            data, at = bytearray(path.read_bytes()), path.stat().st_mtime_ns
            data[len(data) // 2] ^= 1
            path.write_bytes(data)
            os.utime(path, ns=(at, at))
        kept, mine = lambda: max(self.archive.glob("scans*")), self.scans  # the folder of the last time: one with a bad file is left as it is
        for what, change, words in (
                ("a pass of the archive", lambda: flip(kept() / A / "pass.raw"), "pass.raw of"), ("a preview of the archive", lambda: flip(kept() / P / "pass.raw"), "pass.raw of"),
                ("a file of the archive went", lambda: (kept() / B / "scan.json").unlink(), "cannot be read"), ("a time of the archive", lambda: os.utime(kept() / A / "pass.raw"), "the time of pass.raw"),
                ("the list", lambda: flip(scankeep.listed(self.archive)[0][0]), "archive"), ("the settings", lambda: flip(self.archive / "darkroom" / A / "scan.json"), "scan.json"),
                ("a time of a strip", lambda: os.utime(mine / A / "infrared.raw"), "infrared.raw changed after"), ("a file more", lambda: (mine / B / "mine.txt").write_text("a word"), "mine.txt changed after"),
                ("a file less", lambda: (mine / B / "mine.txt").unlink(), "mine.txt changed after"), ("the preview", lambda: (mine / P / "cut.json").write_text("{}"), f"{P}/cut.json changed after")):
            with self.subTest(what=what):
                self.made()
                change()
                self.stay(words)

    def test_the_disk_of_the_archive_is_gone(self):
        self.made()
        away = self.top / "taken out"
        (self.top / "disk").rename(away)
        self.stay("cannot be read (The folder")
        look = self.does("look")["look"]
        self.assertIn("not there", look["archive"]["problem"])
        self.assertIsNone(look["scans"])
        self.assertIn("not there", self.does("make", scans=True)["error"])
        self.assertFalse((self.top / "disk").exists())  # and no folder is made in its stead
        away.rename(self.top / "disk")
        self.made()
        self.gone()

    def test_the_disk_goes_while_the_scans_are_copied(self):
        real, had = scankeep.write, {rel: v for rel, v in everything(self.scans).items() if "app-cache" not in rel}

        def write(value, path, *a, **k):
            if path.name == "infrared.raw":
                shutil.rmtree(self.top / "disk")
                raise OSError(errno.EINVAL, "The device is not ready", None, 21)
            return real(value, path, *a, **k)
        with mock.patch.object(scankeep, "write", write):
            s = self.does("make", scans=True, leave=[[n, k] for n in (A, B) for k in range(2, 7)])
        self.assertIn("is not there any more: was its disk taken away? The scans are where they were.", s["error"])
        now = {rel: v for rel, v in everything(self.scans).items() if "app-cache" not in rel}
        self.assertEqual({rel: v for rel, v in now.items() if not rel.endswith("exports.json") and not rel.startswith("rolls/")}, {rel: v for rel, v in had.items() if not rel.startswith("rolls/")})
        self.stay("has to be created first")

    def test_stop_while_the_scans_are_copied(self):
        real = scankeep.write

        def write(value, path, *a, **k):
            if path.name == "infrared.raw":
                finish.finish.stop()
            return real(value, path, *a, **k)
        with mock.patch.object(scankeep, "write", write):
            s = self.does("make", scans=True, leave=[[n, k] for n in (A, B) for k in range(2, 7)])
        self.assertEqual((s["stopped"], s["parcel"], [p for p in self.place.rglob("*.tmp")], before.exports.AT_WORK), (True, None, [], []))
        self.assertFalse((self.archive / "archive.json").exists())  # nothing passes for an archive
        self.assertEqual(self.ask("GET", "/api/rolls/finish/archived")[1]["archives"], [])
        self.stay("has to be created first")
        self.assertEqual(Path(self.made()["kept"]["folder"]).name, "scans")

    def test_a_frame_changed_while_the_scans_are_copied(self):
        real, done = scankeep.write, []

        def write(value, path, *a, **k):
            if path.name == "infrared.raw" and not done:
                done.append(1)
                self.ask("PUT", f"/api/frame/1/settings?scan={A}", {"brightness": 0.3})
            return real(value, path, *a, **k)
        with mock.patch.object(scankeep, "write", write):
            self.made()
        self.assertTrue((self.folder / "jpeg" / f"{A}-frame-1-v2.jpg").exists())
        self.assertIn(b"0.3", max(self.archive.glob("scans*")).joinpath(A, "edit.json").read_bytes())
        self.gone()

    def test_the_room_on_each_disk(self):
        real = os.stat

        def disk(path):  # two disks, as far as anybody asks
            return mock.Mock(free=self.free["archive" if "disk" in Path(path).parts else "pictures"])

        def stat(path, *a, **k):
            s = real(path, *a, **k)
            return os.stat_result((*s[:2], 77, *s[3:])) if isinstance(path, Path) and path == self.archive else s
        for free, words in (({"archive": 10 ** 6, "pictures": 10 ** 12}, str(self.archive)), ({"archive": 10 ** 12, "pictures": 10 ** 6}, str(self.folder))):
            self.free = free
            with mock.patch.object(shutil, "disk_usage", disk), mock.patch.object(finish.os, "stat", stat):
                error = self.does("make", scans=True, leave=[])["error"]
            self.assertIn(f"not enough room on the disk of {words}", error)
            self.assertEqual((self.files(), self.files(self.archive)), ([], []))

    def test_a_disk_that_rounds_the_times(self):
        with mock.patch.object(scankeep, "keeps_times", return_value=False):
            self.assertIn("exact times", self.does("look")["look"]["scans"]["refused"])
            self.assertIn("exact times", self.does("make", scans=True, leave=[])["error"])
            self.assertEqual((self.files(), self.files(self.archive)), ([], []))
            self.keep = False
            self.made()  # without them it does

    def test_a_place_inside_the_scans(self):
        self.assertEqual(self.ask("POST", "/api/rolls/exports/choose", {"path": str(self.scans / A), "for": "archive"})[0], 400)
        jsonfile.change(self.scans / "editor.json", **{rollfolder.ARCHIVE: {"folder": str(self.scans / A)}})
        self.assertIn("scans folder", self.does("look")["look"]["archive"]["problem"])
        self.assertIn("scans folder", self.does("make", scans=True, leave=[])["error"])

    def test_one_place_for_both_is_one_folder(self):
        for kept in ({}, {"folder": str(self.folder.parent)}):
            self.folder.parent.mkdir(exist_ok=True)
            jsonfile.change(self.scans / "editor.json", **{rollfolder.ARCHIVE: kept, rollfolder.PREF: {"folder": str(self.folder.parent)}})
            p = self.made()
            self.assertEqual((p["folder"], p["archive"]), (str(self.folder), str(self.folder)))
        self.assertEqual([p.name for p in self.folder.parent.iterdir()], ["Holiday"])
        self.assertNotIn("another folder", (self.folder / "darkroom-notes.txt").read_text("utf-8-sig"))

    def test_a_preview_is_not_deleted_while_it_is_copied(self):
        real, said = scankeep.write, []

        def write(value, path, *a, **k):
            if path.name == "infrared.raw":
                said.append(self.ask("POST", "/api/strips/delete", {"confirm": P})[0])
            return real(value, path, *a, **k)
        with mock.patch.object(scankeep, "write", write):
            self.made()
        self.assertEqual(set(said), {409})
        self.assertTrue((self.scans / P / "pass.raw").exists())

    def test_the_scanner_goes_first(self):
        follow, busy = finish.Finish().follow, [True, True, False]
        this = follow.__self__
        this.station = mock.Mock(snapshot=lambda: {"busy": busy.pop(0) if busy else False})
        with mock.patch.object(finish.time, "sleep"):
            follow("Copying", 100)(50)
        self.assertEqual((busy, this.state["text"], this.state["part"]), ([], "Copying: 0.0 of 0.0 GB", 0.5))

    def test_no_folder_and_no_archive(self):
        self.assertEqual(self.ask("POST", "/api/rolls/finish", {"what": "back", "path": str(self.top / "none")})[0], 400)
        self.assertEqual(self.ask("POST", "/api/rolls/finish", {"what": "back", "path": "archive"})[0], 400)
        self.assertIn("no archive", self.back(self.top)["error"])


class Infrared(unittest.TestCase):
    def test_the_numbers_in_the_file_lay_it_on_the_colours(self):
        """As irmarks lays it, from the file alone: also at the edges of the pass, where there is less around the window."""
        cv2 = irmarks._cv2()
        if cv2 is None:
            self.skipTest("no cv2 here")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "20200101-110000"
        folder.mkdir()
        lines, width = 1500, 5184
        ir = cv2.GaussianBlur(np.random.default_rng(4).integers(20000, 50000, (lines, width), "<u2"), (0, 0), 2)
        where = {"dy": [40.3, 3.1, -1.2, 0.8], "dx": [-7.7, 0.4, 1.9, -0.3], "tiles": 3}
        for window in ((400, 900, 700, 1500), (0, 300, 0, 500), (1100, 1476, 4800, 5184)):
            region = max(0, window[0] - 64), min(lines - 24, window[1] + 64), max(0, window[2] - 64), min(width, window[3] + 64)
            size, (ry, rx) = (region[1] - region[0], region[3] - region[2]), irmarks.REACH
            at = np.arange(0, size[0] + 15, 15.0)
            bent = np.stack([np.interp(np.arange(size[0]), at, np.random.default_rng(c).uniform(-3, 3, len(at))) for c in range(4)], 1).astype(np.float32)
            scan = types.SimpleNamespace(windows=[window], dpi=3600, width=width, mirror=True, labels=["5"], dir=folder, pass_lines=lambda: lines, with_pass=lambda does: does(None, None))
            for how in (None, bent):
                with self.subTest(window=window, bent=how is not None), mock.patch.object(parcel.dust, "marks_of", lambda scan: types.SimpleNamespace(infrared_map=lambda: ir)), \
                        mock.patch.object(irmarks, "look", return_value={"place": where, "bent": how}), mock.patch.object(parcel.frames, "shift", return_value=(0, 12, 24)):
                    data = parcel.infrared_tiff(scan, 1, {"rotation": 0}, "a")
                    with before.out_of_reach(folder / "infrared.json"), self.assertRaises(OSError):  # how it was scanned is not left out without a word
                        parcel.infrared_tiff(scan, 1, {"rotation": 0}, "a")
                    parcel.check_infrared(data, parcel.infrared_samples(scan, 1)[0])
                    raw = irmarks._around(cv2, ir, region[0] - ry, region[1] + ry, region[2] - rx, region[3] + rx).astype(np.float32)
                    want = irmarks._laid(cv2, raw, where, size, irmarks.REACH, bent=how)[window[0] - region[0]:window[1] - region[0], window[2] - region[2]:window[3] - region[2]]
                    np.testing.assert_allclose(parcel.laid(data)[8:-8, 8:-8], want[8:-8, 8:-8], rtol=2e-3)


class Words(unittest.TestCase):
    def test_a_disk_that_went(self):
        with tempfile.TemporaryDirectory() as tmp:
            here, gone = Path(tmp), Path(tmp) / "usb" / "Holiday"
            self.assertEqual(scankeep.why(OSError(errno.ENOSPC, "No space"), here), "The disk is full")
            self.assertIn(f"The folder {gone} is not there any more", scankeep.why(FileNotFoundError(2, "No such file"), here, gone))
            self.assertEqual(scankeep.why(PermissionError(13, "Permission denied"), here), "Permission denied")
            if os.name == "nt":
                self.assertEqual(scankeep.why(OSError(errno.EINVAL, "?", None, 21), here), "The disk is not there any more")


if __name__ == "__main__":
    unittest.main()
