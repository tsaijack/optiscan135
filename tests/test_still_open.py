"""A file of a scan that something still has open when the scanner is done must not cost the scan. Windows removes and renames no
file that is open or mapped (the live picture's crops, a backup, a virus scanner); elsewhere it does, and these tests hold
there too, without a wait. The files are really held, for less and for longer than optiscan/atomic.py waits, and what is made is
compared to the byte with what is made undisturbed. No scanner."""

import contextlib
import hashlib
import io
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import framesjob  # noqa: E402
import joins  # noqa: E402
from optiscan import atomic, driver  # noqa: E402
from optiscan.picture import wide  # noqa: E402
from test_ahead import Run, files  # noqa: E402
from test_driver import WideFramesModel  # noqa: E402

SHORT, LONG = 0.6, 60.0  # seconds a file is held: let go within every wait of atomic.py, and not before the test is over
WIDTH, LINES = 5184, 700


@contextlib.contextmanager
def held(*paths, seconds: float = LONG, mapped: bool = True):
    """The files kept open by a thread of their own, mapped as the live picture maps them, or by a handle; let go after `seconds` or
    at the end of the block."""
    ready, over = threading.Event(), threading.Event()

    def hold() -> None:
        kept = [np.memmap(p, dtype="u1", mode="r") if mapped else open(p, "rb") for p in paths]
        ready.set()
        over.wait(seconds)
        for one in kept:
            if not mapped:
                one.close()
        kept.clear()
        del one

    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    assert ready.wait(10)
    try:
        yield
    finally:
        over.set()
        thread.join()


@contextlib.contextmanager
def quick():
    """The waits of atomic.py made short, so that a file held for longer than them takes no 5 s each."""
    with mock.patch.object(atomic.move, "__defaults__", (0.2,)), mock.patch.object(atomic.remove, "__defaults__", (0.2,)), \
            contextlib.redirect_stderr(io.StringIO()):
        yield


WAYS = (("a moment, mapped", SHORT, True, contextlib.nullcontext), ("a moment, open", SHORT, False, contextlib.nullcontext),
        ("on and on, mapped", LONG, True, quick), ("on and on, open", LONG, False, quick))  # (name, seconds, mapped, the waits)


class Carry(unittest.TestCase):
    def test_a_file_still_read_gets_its_new_name_all_the_same(self):
        for way, seconds, mapped, waits in WAYS:
            with self.subTest(held=way), tempfile.TemporaryDirectory() as d:
                src, dst = Path(d) / "frame-1.raw", Path(d) / "part-1.raw"
                src.write_bytes(b"lines" * 1000)
                with waits(), held(src, seconds=seconds, mapped=mapped):
                    atomic.carry(src, dst)
                    self.assertEqual(dst.read_bytes(), b"lines" * 1000)
                self.assertLessEqual({p.name for p in Path(d).iterdir()}, {"frame-1.raw", "part-1.raw"})

    @unittest.skipUnless(sys.platform == "win32", "elsewhere an open file is replaced")
    def test_a_file_in_the_way_that_is_in_use_is_refused_as_before(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "a", Path(d) / "b"
            src.write_text("new")
            dst.write_text("old")
            with quick(), held(dst), self.assertRaises(PermissionError):
                atomic.carry(src, dst)
            self.assertEqual((src.read_text(), dst.read_text(), len(list(Path(d).iterdir()))), ("new", "old", 2))

    def test_a_new_file_read_by_another_program_before_it_has_its_name_is_not_lost(self):
        """pass.raw, the last step of a scan: a virus scanner looks into the file of a gigabyte that was just written."""
        for way, seconds, mapped, waits in WAYS:
            with self.subTest(held=way), tempfile.TemporaryDirectory() as d, contextlib.ExitStack() as after, waits():
                with atomic.writing(Path(d) / "pass.raw") as f:
                    f.write(b"lines" * 1000)
                    f.flush()
                    after.enter_context(held(Path(f.name), seconds=seconds, mapped=mapped))
                self.assertEqual((Path(d) / "pass.raw").read_bytes(), b"lines" * 1000)


class Joined(unittest.TestCase):
    """app/joins.py join_passes: one frame of a single pass forward, one of a single pass backward, one of two, a crossing and an
    infrared pass (a crossing to the join)."""

    PASSES = [{"frame": 1, "pass_of_frame": 0, "exposure": 2.0, "lines": LINES},
              {"frame": 2, "pass_of_frame": -1, "crossing": True, "exposure": 1, "lines": 50},
              {"frame": 2, "pass_of_frame": 0, "exposure": 2.0, "lines": LINES, "reverse": True},
              {"frame": 3, "pass_of_frame": 0, "exposure": 2.0, "lines": LINES},
              {"frame": 3, "pass_of_frame": 1, "exposure": 4.0, "lines": LINES, "reverse": True},
              {"frame": 3, "pass_of_frame": -1, "crossing": True, "infrared": True, "dpi": 1800, "exposure": 1, "lines": LINES // 2}]

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.dir = Path(cls.tmp.name)
        cls.source = cls.dir / "source"
        cls.source.mkdir()
        rng = np.random.default_rng(5)
        for n, p in enumerate(cls.PASSES, 1):
            film = np.random.default_rng(p["frame"]).uniform(500, 9000, (LINES // 4, WIDTH // 4, 3)).repeat(4, axis=0).repeat(4, axis=1)[: p["lines"]]
            lines = (film * p["exposure"] + rng.normal(0, 30, film.shape)).clip(0, 65535).astype("<u2")
            np.ascontiguousarray(lines[::-1] if p.get("reverse") else lines).tofile(cls.source / f"frame-{n}.raw")
            if p.get("crossing"):
                (cls.source / f"frame-{n}-sensor.raw").write_bytes(b"\0" * 600)
        (cls.source / "passes.json").write_text(json.dumps({"passes": cls.PASSES}))
        cls.said, cls.parts = cls.join("plain", (), 0, False)

    @classmethod
    def join(cls, name: str, open_ones, seconds: float, mapped: bool) -> tuple:
        out = cls.dir / name
        shutil.copytree(cls.source, out)
        try:
            with held(*(out / n for n in open_ones), seconds=seconds, mapped=mapped) if open_ones else contextlib.nullcontext():
                said = joins.join_passes(out, cls.PASSES, 3)
                return said, {k: v for k, v in files(out).items() if k.startswith("part-")}
        finally:
            shutil.rmtree(out)

    def same(self, *open_ones) -> None:
        for way, seconds, mapped, waits in WAYS:
            with self.subTest(held=way), waits():
                self.assertEqual(self.join("held", open_ones, seconds, mapped), (self.said, self.parts))

    def test_undisturbed(self):
        self.assertEqual(sorted(self.parts), ["part-1.raw", "part-2.raw", "part-3.raw"])
        self.assertEqual([s.get("joined") for s in self.said], [None, None, 2])

    def test_a_crossing_and_an_infrared_pass_still_open(self):
        self.same("frame-2.raw", "frame-2-sensor.raw", "frame-6.raw", "frame-6-sensor.raw")

    def test_the_only_pass_of_a_frame_still_open(self):
        self.same("frame-1.raw")

    def test_the_passes_of_the_other_frames_still_open(self):
        self.same("frame-3.raw", "frame-4.raw", "frame-5.raw")


class KeptAfterAStop(unittest.TestCase):
    """app/joins.py whole_frames, and the join that follows it: the frames read whole before a Stop."""

    PASSES = [{"frame": 2, "pass_of_frame": -1, "crossing": True, "lines": 2, "exposure": 1, "at_line": 0},
              {"frame": 2, "pass_of_frame": 0, "lines": 3, "exposure": 2, "at_line": 40},
              {"frame": 1, "pass_of_frame": 0, "lines": 3, "exposure": 2, "at_line": 10},
              {"frame": 3, "pass_of_frame": 0, "lines": 3, "exposure": 2, "at_line": 70, "reverse": True},
              {"frame": 2, "pass_of_frame": 1, "lines": 3, "exposure": 4, "at_line": 40}]
    CHOSEN = [{"number": 4}, {"number": 5}, {"number": 6}]

    def folder(self, directory) -> Path:
        out = Path(directory)
        for n, p in enumerate(self.PASSES, 1):
            np.full((p["lines"], WIDTH, 3), 100 * n + np.arange(p["lines"])[:, None, None], "<u2").tofile(out / f"frame-{n}.raw")
            (out / f"frame-{n}.json").write_text(str(n))
        (out / "passes.json").write_text(json.dumps({"dpi": 3600, "passes": self.PASSES, "whole": [1, 2, 3, 4], "stopped": True, "sensor_speed": 1}))
        return out

    def kept(self, open_ones=(), seconds: float = 0, mapped: bool = False) -> tuple:
        with tempfile.TemporaryDirectory() as d:
            out = self.folder(d)
            with held(*(out / n for n in open_ones), seconds=seconds, mapped=mapped) if open_ones else contextlib.nullcontext():
                passes, chosen = joins.whole_frames(out, self.PASSES, self.CHOSEN)
                self.assertEqual(json.loads((out / "passes.json").read_text())["passes"], passes)
                said = joins.join_passes(out, passes, len(chosen))
                return chosen, said, {k: v for k, v in files(out).items() if k.startswith("part-")}

    def test_whichever_file_is_still_open(self):
        plain = self.kept()
        self.assertEqual((plain[0], sorted(plain[2])), ([{"number": 4}, {"number": 6}], ["part-1.raw", "part-2.raw"]))
        for open_ones in (["frame-1.raw"], ["frame-2.raw", "frame-5.raw"], ["frame-3.raw"], ["frame-4.raw"], ["frame-1.json", "frame-3.json"],
                          [f"frame-{n}.raw" for n in range(1, 6)]):
            for way, seconds, mapped, waits in WAYS:
                with self.subTest(files=open_ones, held=way), waits():
                    self.assertEqual(self.kept(open_ones, seconds, mapped), plain)

    def test_the_sensor_files_of_the_other_passes(self):
        """What the page's crops are read from while the scanner runs (LivePicture.raw_window); the passes kept are made from theirs."""
        def made(open_ones=(), seconds: float = 0, mapped: bool = False) -> tuple:
            with tempfile.TemporaryDirectory() as d:
                out = self.folder(d)
                about = json.loads((out / "passes.json").read_text())
                (out / "passes.json").write_text(json.dumps({**about, "widened": True}))  # a 135i's
                for n in range(1, 6):
                    lines = np.fromfile(out / f"frame-{n}.raw", "<u2").reshape(-1, WIDTH, 3)
                    np.repeat(lines, 2, axis=1).tofile(out / f"frame-{n}-sensor.raw")
                    (out / f"frame-{n}.raw").unlink()
                with held(*(out / n for n in open_ones), seconds=seconds, mapped=mapped) if open_ones else contextlib.nullcontext():
                    passes, chosen = joins.whole_frames(out, self.PASSES, self.CHOSEN)
                    joins.join_passes(out, passes, len(chosen))
                    return chosen, {k: v for k, v in files(out).items() if k.startswith("part-")}

        plain = made()
        self.assertEqual(len(plain[1]), 2)
        for open_ones in (["frame-1-sensor.raw", "frame-2-sensor.raw", "frame-5-sensor.raw"], ["frame-3-sensor.raw", "frame-4-sensor.raw"]):
            for way, seconds, mapped, waits in WAYS:
                with self.subTest(files=open_ones, held=way), waits():
                    self.assertEqual(made(open_ones, seconds, mapped), plain)


class MadeAhead(unittest.TestCase):
    """app/ahead.py take: the frames made while the scanner read the next, their sensor files or the frame itself still open."""

    def test_the_sensor_files_and_the_frame_still_open(self):
        with tempfile.TemporaryDirectory() as d:
            scans = Path(d)

            def made(name: str, open_ones=(), seconds: float = 0, mapped: bool = False) -> str:
                import ahead
                r = Run(scans, name)
                r.known(r.out)
                r.read()
                a = r.job.ahead = ahead.Ahead(r.job, scans)
                a.began(r.known)
                a.whole(7 * LINES, [n * LINES for n in range(8)])
                r.develop()
                self.assertEqual(sorted(a.made), [1, 2, 3])
                with held(*(r.out / n for n in open_ones), seconds=seconds, mapped=mapped) if open_ones else contextlib.nullcontext():
                    framesjob.put_together(r.job, scans)
                    return hashlib.sha256((r.out / "pass.raw").read_bytes()).hexdigest()

            plain = made("plain")
            for i, (way, seconds, mapped, waits) in enumerate(WAYS):
                with self.subTest(held=way), waits():
                    self.assertEqual(made(f"sensor-{i}", ["frame-1-sensor.raw", "frame-4-sensor.raw"], seconds, mapped), plain)
                    self.assertEqual(made(f"part-{i}", ["ahead/2/part-1.raw"], seconds, mapped), plain)


class Halved(unittest.TestCase):
    """optiscan/picture/wide.py halve: the frame at half resolution takes the place of the whole one."""

    def test_the_frame_still_open_for_a_moment(self):
        with tempfile.TemporaryDirectory() as d:
            lines = np.random.default_rng(2).integers(0, 65536, (40, 64, 3), "<u2")
            path = Path(d) / "part-1.raw"
            lines.tofile(path)
            wide.halve(path, 64)
            plain = path.read_bytes()
            for mapped in (True, False):
                lines.tofile(path)
                with self.subTest(mapped=mapped), held(path, seconds=SHORT, mapped=mapped):
                    wide.halve(path, 64)
                    self.assertEqual(path.read_bytes(), plain)
            self.assertEqual([p.name for p in Path(d).iterdir()], ["part-1.raw"])


class InfraredParts(unittest.TestCase):
    """The infrared part of a frame, written anew in its place: moved across onto the picture, and at half resolution."""

    def test_the_part_still_open_for_a_moment(self):
        def made(way: str, seconds: float = 0, mapped: bool = False) -> str:
            with tempfile.TemporaryDirectory() as d:
                out, rng = Path(d), np.random.default_rng(4)
                path = out / (joins.INFRARED_PART % 1)
                rng.integers(0, 65536, (200, 64), "<u2").tofile(path)
                rng.integers(0, 65536, (200, 64, 3), "<u2").tofile(out / "part-1.raw")
                with held(path, seconds=seconds, mapped=mapped) if seconds else contextlib.nullcontext():
                    if way == "across":
                        with mock.patch.object(joins.infrared, "across_shifts", lambda one, part: [3, 3]), \
                                mock.patch.object(joins.infrared, "moved_across", lambda one, shifts: one[:, ::-1]):
                            joins.infrared_across(out, 1, 64, {1: 0})
                    else:
                        framesjob.halve_infrared(out, 1, 64, {1: 0})
                    self.assertEqual(sorted(p.name for p in out.iterdir() if p.suffix != ".json"), [path.name, "part-1.raw"])
                    return hashlib.sha256(path.read_bytes()).hexdigest()

        for way in ("across", "halved"):
            plain = made(way)
            for mapped in (True, False):
                with self.subTest(way=way, mapped=mapped):
                    self.assertEqual(made(way, SHORT, mapped), plain)


class TheDriver(unittest.TestCase):
    """The sensor files still open when the driver is done with them (optiscan/driver.py): the scanner is sent the same, in the same
    order, and the frames are the same."""

    PASSES = [{"first_line": 3338, "lines": 40, "exposure": 3}, {"first_line": 8714, "lines": 30, "exposure": 2}]

    def run_it(self, hold: bool) -> tuple:
        model = WideFramesModel()
        with tempfile.TemporaryDirectory() as d, contextlib.ExitStack() as after:
            out = Path(d)

            def report(e) -> None:
                if hold and e["event"] == "develop":  # the passes are over, their rows are joined next
                    after.enter_context(held(*out.glob("frame-*-sensor.raw")))

            driver.Driver.over(model, sleep=model.sleep, clock=model.clock, report=report).scan_frames(out, self.PASSES, sensor_speed=1)
            return model.sent, {k: v for k, v in files(out).items() if "sensor.raw" not in k}

    def test_the_scanner_is_sent_the_same(self):
        with quick():
            self.assertEqual(self.run_it(True), self.run_it(False))


if __name__ == "__main__":
    unittest.main()
