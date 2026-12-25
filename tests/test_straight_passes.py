"""Local addition (Film-scanner, 2026-12-23): the passes of a frame straightened each on its own before they are joined
(optiscan/picture/drift.py: straighten_pass, app/joins.py: straight_passes), laid over their whole width (tools/merge.py:
turned_shifts, lies_apart), and what is kept and said of a pass that was left out. On a made-up strip; how well real
passes come out was measured on the 135i's scans of 2026-12-22 and 23."""

import gc
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "tools")]
import ahead  # noqa: E402
import framesjob  # noqa: E402
import joins  # noqa: E402
import merge  # noqa: E402
import strips  # noqa: E402
from optiscan import frames, session  # noqa: E402
from optiscan.picture import drift  # noqa: E402

cv2 = drift._cv2()
AT, LINES, WIDTH = 2400, 3600, frames.WIDTH   # where the frame begins in a whole pass, its lines and their pixels
EDGES = (870, 4297)


def film() -> np.ndarray:
    """Grain and shapes between the edges of the holder's window, dark beside them, LINES + 800 lines from AT - 400 on."""
    rng = np.random.default_rng(5)
    h, w = LINES + 800, WIDTH
    a = np.zeros((h, w), np.float32)
    for cell, much in ((2, 0.10), (12, 0.15), (90, 0.25)):
        a += much * cv2.resize(rng.normal(size=(h // cell + 2, w // cell + 2)).astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    a = 9000 * np.exp(a)
    x = np.arange(w, dtype=np.float32)
    window = np.clip(x - EDGES[0] + 0.5, 0, 1) * np.clip(EDGES[1] - x + 0.5, 0, 1)
    a = 300 + a * window
    return np.stack([a, 0.8 * a, 0.6 * a], axis=2)


def swing(n: int) -> np.ndarray:
    """Pixels the holder lies aside for `n` lines, the far end last: as on the real one, straight at first, then 48."""
    return 48.0 / (1 + np.exp(-(np.arange(n) - 0.55 * n) / (0.035 * n)))


def read(scene, across, gain=1.0, late=0.0, turn=0.0, seed=1, per=1) -> np.ndarray:
    """A pass along the holder over the scene, every `per`-th line of it, the holder `across` pixels aside line by line, lines
    along and turned with it as measured, `turn` besides."""
    n = len(across)
    y, x = np.arange(n, dtype=np.float32)[:, None] * per, np.arange(WIDTH, dtype=np.float32)[None]
    aside = np.asarray(across, np.float32)[:, None]
    row = 400 + y - late - drift.ALONG * aside - (drift.TURN * aside + turn) * (x - drift.MIDDLE)
    col = np.broadcast_to(x - aside, row.shape)
    out = np.empty((n, WIDTH, 3), "<u2")
    rng = np.random.default_rng(seed)
    for a in range(0, n, 512):
        part = cv2.remap(scene, col[a:a + 512].astype(np.float32), row[a:a + 512].astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        out[a:a + 512] = np.clip(part * gain + rng.normal(0, 60, part.shape).astype(np.float32), 0, 65535)
    return out


def apart(a, b, reach=60) -> list:
    """How far `b` lies from `a` at the left, in the middle and at the right of the lines the holder swung in: the larger of
    lines and pixels, each the middle one of several places."""
    out = []
    for x in (1000, 2500, 4000):
        off = []
        for y in range(2300, 3300, 200):
            t, area = (np.asarray(v, np.float32) for v in (a[y:y + 120, x:x + 160, 1], b[y - reach:y + 120 + reach, x - reach:x + 160 + reach, 1]))
            m = cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED)
            i, j = np.unravel_index(int(m.argmax()), m.shape)
            off.append(max(abs(i - reach), abs(j - reach)))
        out.append(float(np.median(off)))
    return out


@unittest.skipIf(cv2 is None, "cv2 is not installed")
class Passes(unittest.TestCase):
    """The last frame of a strip by two exposures and the infrared light: back from the far end, forward, back again."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.scans = Path(cls.tmp.name)
        cls.scene = film()
        cls.true = read(cls.scene, np.zeros(LINES), seed=2)
        cls.back = read(cls.scene, -swing(LINES))
        cls.ahead = read(cls.scene, np.full(LINES, 3.0), gain=1.4, late=40, turn=1e-3, seed=3)
        clear = np.where(cls.scene > 1000, 52000.0, 900.0).astype(np.float32)
        cls.light = read(clear, -swing(LINES)[::2], seed=4, per=2)
        preview = cls.scans / "before"
        preview.mkdir()
        whole = np.zeros((session.pass_lines(300), WIDTH, 3), "<u2")
        whole[AT // 12:(AT + LINES) // 12] = cls.true.reshape(LINES // 12, 12, WIDTH, 3).mean(1)
        whole.tofile(preview / "pass.raw")
        (preview / "pass.json").write_text(json.dumps({"dpi": 300, "line_pixels": WIDTH}))
        cls.seen = framesjob.preview_lines(cls.scans, "before")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls.seen, "_mmap"):  # read, not mapped, since 0.3.1
            cls.seen._mmap.close()
        cls.tmp.cleanup()

    CHOSEN = {"number": 6, "first_line": AT, "window": [AT + 100, AT + LINES - 100, 870, 4297], "exposure": 5, "sweep": [5, 7]}
    PASSES = [{"frame": 1, "pass_of_frame": 0, "exposure": 5, "lines": LINES, "first_line": AT + LINES, "at_line": AT, "reverse": True},
              {"frame": 1, "pass_of_frame": 1, "exposure": 7, "lines": LINES, "first_line": AT, "at_line": AT},
              {"frame": 1, "pass_of_frame": -1, "exposure": 1, "lines": LINES // 2, "first_line": AT + LINES, "at_line": AT, "reverse": True,
               "dpi": 1800, "infrared": True, "crossing": True}]

    def folder(self, *lines, passes=None) -> Path:
        """A run as the driver leaves it, of `lines` (as they lie along the holder)."""
        out = Path(tempfile.mkdtemp(dir=self.scans))
        passes = self.PASSES[:len(lines)] if passes is None else passes
        for n, (p, a) in enumerate(zip(passes, lines), 1):
            np.ascontiguousarray(a[::-1] if p.get("reverse") else a).tofile(out / f"frame-{n}.raw")
        (out / "passes.json").write_text(json.dumps({"dpi": 3600, "passes": passes}))
        return out

    def straight(self, out, passes) -> dict:
        return joins.straight_passes(out, passes, [self.CHOSEN], self.seen)

    def job(self, out, passes, **more):
        chosen = [dict(self.CHOSEN)]
        return framesjob.FramesJob(out, chosen, chosen, False, False, False, False, True, "before", name="before", passes=passes, **{"swings": True, **more})

    def test_a_swung_frame_of_two_exposures_and_infrared(self):
        """The whole way: one picture, straight, nothing double, the infrared on it, and what is said."""
        out = self.folder(self.back, self.ahead, self.light)
        job = self.job(out, self.PASSES)
        said = framesjob.put_together(job, self.scans)["frames"][0]
        self.assertEqual(said["joined"], 2)
        self.assertNotIn("dropped", said)
        self.assertAlmostEqual(said["straightened"], -48, delta=4)
        self.assertAlmostEqual(said["infrared_straightened"], -48, delta=4)
        self.assertEqual(job.notes, ["Straightened: frame 6."])
        made = np.fromfile(out / "pass.raw", "<u2").reshape(-1, WIDTH, 3)
        # on the lines of the pass forward, which came 40 late: it begins so much earlier, and the picture lies where it belongs
        self.assertLess(abs(int(np.flatnonzero(made[:, 2500, 0])[0]) - (AT - 40)), 6)
        made = made[AT:AT + LINES]
        self.assertLessEqual(max(apart(self.true, made)), 3)
        light = np.fromfile(out / "infrared.raw", "<u2").reshape(-1, WIDTH)[AT:AT + LINES]
        for y in range(200, LINES - 400, 400):
            for a, b in zip(*(drift._edges(v, y, y + 200, 200)[0][1:] for v in (light[:, :, None], made))):
                self.assertLess(abs(a - b), 3)

    def test_a_straight_pass_is_not_touched(self):
        out = self.folder(self.true, self.ahead)
        before = [(out / f"frame-{n}.raw").read_bytes() for n in (1, 2)]
        said = self.straight(out, self.PASSES[:2])
        self.assertEqual([said[n]["state"] for n in (1, 2)], ["straight"] * 2)
        self.assertEqual([(out / f"frame-{n}.raw").read_bytes() for n in (1, 2)], before)

    def test_the_only_pass_of_a_frame_is_left_for_later(self):
        """It is straightened in pass.raw, where that can be undone; its infrared pass is not."""
        passes = [self.PASSES[0], self.PASSES[2]]
        out = self.folder(self.back, self.light, passes=passes)
        before = (out / "frame-1.raw").read_bytes()
        said = self.straight(out, passes)
        self.assertEqual({n: s["state"] for n, s in said.items()}, {2: "straightened"})
        self.assertEqual((out / "frame-1.raw").read_bytes(), before)

    def test_a_pass_not_known_to_be_straight_is_left_out(self):
        """The edges of the window cannot be found in it: the forward pass alone, and the person is told."""
        blind = self.back.copy()
        blind[:, :EDGES[0] + 200] = blind[:, EDGES[1] - 200:] = 400
        out = self.folder(blind, self.ahead)
        job = self.job(out, self.PASSES[:2])
        said = framesjob.put_together(job, self.scans)["frames"][0]
        self.assertEqual((said["joined"], [(d["pass"], d["exposure"]) for d in said["dropped"]]), (1, [(1, 5)]))
        self.assertIn("not known to be straight", said["dropped"][0]["reason"])
        self.assertEqual(len(job.notes), 1)
        self.assertRegex(job.notes[0], "^Frame 6: the pass at exposure 5 was left out, because it could not be made sure")
        made = np.fromfile(out / "pass.raw", "<u2").reshape(-1, WIDTH, 3)
        first = int(np.flatnonzero(made[:, 2500, 0])[0])
        np.testing.assert_array_equal(made[first:first + LINES], self.ahead)

    def test_passes_that_do_not_lie_on_each_other_are_not_joined(self):
        """Nothing to straighten by: the middle strip matches where the holder ran true, and that was enough before."""
        out = self.folder(self.back, self.ahead)
        said = joins.join_passes(out, self.PASSES[:2], 1)[0]
        self.assertEqual((said["joined"], said["dropped"][0]["pass"]), (1, 1))
        self.assertIn("does not lie on the other pass", said["dropped"][0]["reason"])
        np.testing.assert_array_equal(np.fromfile(out / "part-1.raw", "<u2").reshape(LINES, WIDTH, 3), self.ahead)

    def test_a_fault_in_the_straightening_costs_no_scan(self):
        out = self.folder(self.back, self.ahead, self.light)
        job = self.job(out, self.PASSES)
        def full(*a):
            raise MemoryError("no room")
        with mock.patch.object(drift, "_straight", full), mock.patch.object(joins.traceback, "print_exc"):
            said = framesjob.put_together(job, self.scans)["frames"][0]
        self.assertEqual((said["joined"], said["dropped"][0]["reason"]), (1, "not known to be straight: MemoryError: no room"))
        self.assertNotIn("straightened", said)
        self.assertTrue((out / "infrared.raw").exists())

    def test_the_files_of_a_pass_left_out_are_let_go(self):
        """Nothing keeps them mapped after the join: Windows would not remove them, and they stayed on the disk."""
        other = np.random.default_rng(9).integers(1000, 9000, (LINES, WIDTH, 3), dtype="<u2")
        out = self.folder(self.true, other)
        gc.collect()
        gc.disable()
        self.addCleanup(gc.enable)
        with mock.patch.object(joins.atomic, "remove", lambda path, missing_ok=False, seconds=0: Path(path).unlink(missing_ok=missing_ok)):
            said = joins.join_passes(out, self.PASSES[:2], 1)[0]
        self.assertIn("blocks match", said["dropped"][0]["reason"])
        self.assertEqual(sorted(p.name for p in out.glob("*.raw")), ["part-1.raw"])

    def test_the_passes_as_read_are_kept_when_asked(self):
        out = self.folder(self.back, self.ahead, self.light)
        before = {f"frame-{n}.raw": (out / f"frame-{n}.raw").read_bytes() for n in (1, 2, 3)}
        with mock.patch.dict(os.environ, {joins.KEEP_VARIABLE: "1"}):
            framesjob.put_together(self.job(out, self.PASSES), self.scans)
        kept = out / joins.KEPT_PASSES
        self.assertEqual({p.name: p.read_bytes() for p in kept.glob("*.raw")}, before)
        self.assertEqual([r["exposure"] for r in merge.read_passes(kept)], [5, 7, 1])
        self.assertEqual(list(out.glob("frame-*.raw")), [])

    def test_nothing_is_kept_unasked_nor_of_a_frame_of_one_pass(self):
        passes = [self.PASSES[0], self.PASSES[2]]
        for value, of, lines in (("", self.PASSES, (self.back, self.ahead, self.light)), ("1", passes, (self.back, self.light))):
            with mock.patch.dict(os.environ, {joins.KEEP_VARIABLE: value}):
                out = self.folder(*lines, passes=of)
                self.straight(out, of)
            self.assertFalse((out / joins.KEPT_PASSES).exists())

    def test_the_frame_made_ahead_is_the_same(self):
        """app/ahead.py makes the frame in a process of its own: the same bytes, the same words."""
        plain = self.folder(self.back, self.ahead)
        joined = joins.join_passes(plain, self.PASSES[:2], 1, laid=self.straight(plain, self.PASSES[:2]))[0]
        out = self.folder()
        at = out / ahead.FOLDER
        at.mkdir()

        def develop(folder, report, sensor, out, exposure, **more):
            lines = self.back[::-1] if exposure == 5 else self.ahead
            np.ascontiguousarray(lines).tofile(Path(folder) / out)
        task = {"folder": str(at), "frame": 1, "scans": str(self.scans), "preview": "before", "width": WIDTH, "across": 1, "dpi": 3600, "swings": True,
                "passes": list(enumerate(self.PASSES[:2], 1)), "chosen": self.CHOSEN}
        with mock.patch.object(ahead.wide, "develop", develop):
            said = ahead.make(task)["said"]
        self.assertEqual(said, joined)
        self.assertEqual((at / "1" / "part-1.raw").read_bytes(), (plain / "part-1.raw").read_bytes())


def barred(scene) -> np.ndarray:
    """The scene with the cross bar of the holder's window at its far end, FAR lines into the frame."""
    out = scene.copy()
    out[400 + FAR:] = 40
    return out


FAR = LINES - 300


def turned(n: int) -> np.ndarray:
    """What the holder turns beyond the usual share of what it lies aside: nothing, then 16 lines from side to side at the end."""
    return -0.008 * np.clip((np.arange(n) - 0.7 * n) / (0.15 * n), 0, 1)[:, None]


@unittest.skipIf(cv2 is None, "cv2 is not installed")
class AskewAtTheEnd(unittest.TestCase):
    """Local addition (2026-12-24): frame 6 of the scan of 2026-12-23 23:32. Its pass back was turned otherwise at its far end than was
    measured: across it lay right, nothing looked at the turn, and the straight pass was laid on it."""

    @classmethod
    def setUpClass(cls):
        scene = barred(film())
        cls.true = read(scene, np.zeros(LINES), seed=2)
        cls.back = read(scene, -swing(LINES), turn=turned(LINES))
        cls.ahead = read(scene, np.full(LINES, 3.0), gain=1.4, late=40, seed=3)
        clear = np.where(scene > 1000, 52000.0, 200.0).astype(np.float32)
        cls.light = read(clear, -swing(LINES)[::2], turn=turned(LINES)[::2], seed=4, per=2)
        cls.seen = np.zeros((session.pass_lines(300), WIDTH, 3), "<u2")
        cls.seen[AT // 12:(AT + LINES) // 12] = cls.true.reshape(LINES // 12, 12, WIDTH, 3).mean(1)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)

    def straight(self, lines, at=AT, infra=False) -> tuple:
        """(what is said, the pass afterwards) of a pass back over the frame."""
        path = self.out / "frame-1.raw"
        np.ascontiguousarray(lines[::-1]).tofile(path)
        dpi = 1800 if infra else 3600
        said = drift.straighten_pass(path, lines.shape, True, lambda a: at * dpi // 3600, self.seen, dpi, lambda: drift.pass_gains([lines], dpi, infra), infra)
        return said, np.fromfile(path, "<u2").reshape(lines.shape)[::-1]

    def askew(self, lines, per=1) -> float:
        """Lines from side to side the edge of the bar lies otherwise than in the true picture."""
        ends = [drift._ends(v[:, :, 1], FAR // p, 12 // p, True) * p for v, p in ((lines, per), (self.true, 1))]
        return 2000 * drift._line_through(np.array(drift.BAR_PLACES, float), ends[0] - ends[1])[1]

    def test_what_the_holder_turned_by_itself_is_taken_out(self):
        self.assertGreater(abs(self.askew(self.back)), 20)
        said, made = self.straight(self.back)
        self.assertEqual(said["state"], "straightened")
        self.assertLess(said["left"]["turn"], 3)
        self.assertLess(abs(self.askew(made)), 2)
        self.assertLessEqual(max(apart(self.true, made)), 2)

    def test_a_pass_whose_turn_was_measured_wrong_is_refused_and_not_touched(self):
        found = drift._swing

        def wrong(*a, **more):
            m = found(*a, **more)
            m["turn"][-900:] -= 0.0085  # 17 lines from side to side, as on 2026-12-23
            return m
        with mock.patch.object(drift, "_swing", wrong):
            said, made = self.straight(self.back)
        self.assertEqual(said["state"], "unknown")
        self.assertRegex(said["why"], "did not come out straight: 1[0-9] lines off from side to side")
        np.testing.assert_array_equal(made, self.back)

    def test_an_infrared_pass_goes_by_the_bar(self):
        """There is no picture in it: the usual share alone left 16 lines."""
        said, made = self.straight(self.light, infra=True)
        self.assertEqual((said["state"], said["matched"]), ("straightened", 1))
        self.assertGreater(abs(self.askew(self.light, 2)), 20)
        self.assertLess(abs(self.askew(made, 2)), 3)

    def test_the_picture_lies_on_the_pass_that_needed_nothing(self):
        """The longer exposure: the light is reckoned from the shortest as ever."""
        passes = Passes.PASSES[:2]
        for n, a in enumerate((self.back[::-1], self.ahead), 1):
            np.ascontiguousarray(a).tofile(self.out / f"frame-{n}.raw")
        (self.out / "passes.json").write_text(json.dumps({"dpi": 3600, "passes": passes}))
        laid = joins.straight_passes(self.out, passes, [Passes.CHOSEN], self.seen)
        self.assertEqual([laid[n]["state"] for n in (1, 2)], ["straightened", "straight"])
        said = joins.join_passes(self.out, passes, 1, laid=laid)[0]
        self.assertEqual(said["joined"], 2)
        made = np.fromfile(self.out / "part-1.raw", "<u2").reshape(LINES, WIDTH, 3)
        self.assertLessEqual(max(apart(self.ahead, made)), 1)
        self.assertAlmostEqual(float(made[500:3000, 1500:3500].mean() / self.true[500:3000, 1500:3500].mean()), 1, delta=0.03)

    def test_the_place_is_told_in_the_lines_of_the_preview(self):
        """A frame's cut lies 97 lines after its window in the preview: that far the pass was held against other lines."""
        cut = [v + 97 * (n < 2) for n, v in enumerate(Passes.CHOSEN["window"])]
        path = self.out / "frame-1.raw"
        np.ascontiguousarray(self.back[::-1]).tofile(path)
        np.ascontiguousarray(self.ahead).tofile(self.out / "frame-2.raw")
        asked = []
        with mock.patch.object(drift, "straighten_pass", lambda path, shape, backward, at, *a: asked.append(at(self.true)) or {"state": "straight", "across": 0.0}):
            joins.straight_passes(self.out, Passes.PASSES[:2], [{**Passes.CHOSEN, "cut": cut}], self.seen)
        self.assertEqual(len(asked), 2)
        self.assertLess(max(abs(a - AT) for a in asked), 6)

    def scan(self) -> Path:
        """The frame scanned by one pass, as it is stored before it is straightened."""
        for name, about in (("before", {"dpi": 300}), ("scan", {"dpi": 3600, "of": "before", "frames": [{"number": 6, "window": [AT + 100, AT + FAR, 870, 4297]}]})):
            d = self.out / name
            d.mkdir()
            (d / "pass.json").write_text(json.dumps({"dpi": about["dpi"], "line_pixels": WIDTH}))
            (d / "scan.json").write_text(json.dumps(about))
        self.seen.tofile(self.out / "before" / "pass.raw")
        whole = np.zeros((AT + LINES + 100, WIDTH, 3), "<u2")
        whole[AT:AT + LINES] = self.back
        whole.tofile(d / "pass.raw")
        return d

    def test_the_only_pass_of_a_frame_is_measured_again_too(self):
        d = self.scan()
        said = drift.straighten(d)
        self.assertEqual([f["number"] for f in said], [6])
        self.assertLess(said[0]["left"]["turn"], 3)
        made = np.fromfile(d / "pass.raw", "<u2").reshape(-1, WIDTH, 3)[AT:AT + LINES]
        self.assertLess(abs(self.askew(made)), 2)
        drift.undo(d)
        before, found = (d / "pass.raw").read_bytes(), drift._swing

        def wrong(*a, **more):
            m = found(*a, **more)
            m["turn"][-900:] -= 0.03
            return m
        with mock.patch.object(drift, "_swing", wrong):
            self.assertEqual(drift.straighten(d), [])
        self.assertEqual((drift.state(d), (d / "pass.raw").read_bytes()), ([], before))


@unittest.skipIf(cv2 is None, "cv2 is not installed")
class InfraredByTheBars(unittest.TestCase):
    """drift.infrared_nodes, infrared_laid: the infrared part on the colour part of a negative, by the bars at both its ends."""

    LINES, ENDS = 4000, (300, 3600)

    def part(self, late=0.0, turn=0.0, aside=0) -> np.ndarray:
        """One channel: dense film between two bars, `late` lines later at the first and twice that at the second."""
        y, x = np.arange(self.LINES, dtype=np.float32)[:, None], np.arange(WIDTH, dtype=np.float32)[None]
        a, b = (e + late * n + turn * (x - drift.MIDDLE) for n, e in enumerate(self.ENDS, 1))
        light = np.clip(y - a + 0.5, 0, 1) * np.clip(b - y + 0.5, 0, 1) * np.clip(x - aside - 869.5, 0, 1) * np.clip(4297.5 + aside - x, 0, 1)
        return 60 + 2500 * light

    def test_along_and_turned(self):
        colour, infra = np.repeat(self.part()[:, :, None], 3, 2).astype("<u2"), (18 * self.part(20, 0.004)).astype("<u2")
        nodes = drift.infrared_nodes(infra, colour)
        self.assertEqual(len(nodes), 2)
        for (line, late, turn), end, there in zip(nodes, self.ENDS, (20, 40)):
            self.assertLess(abs(line - end), 2)
            self.assertLess(abs(late - there), 1)
            self.assertLess(abs(turn - 0.004), 3e-4)
        made = drift.infrared_laid(infra, nodes, 30)
        for _, late, turn in drift.infrared_nodes(made, colour):
            self.assertLess(abs(late - 30), 1)
            self.assertLess(abs(turn), 3e-4)

    def test_no_bar_says_nothing(self):
        colour, infra = np.repeat(self.part()[:, :, None], 3, 2).astype("<u2"), (18 * self.part()).astype("<u2")
        self.assertEqual(drift.infrared_nodes(infra[500:3400], colour[500:3400]), [])
        self.assertEqual(len(drift.infrared_nodes(infra[500:], colour[500:])), 1)

    def test_a_colour_part_that_lies_aside_still_does_not_say_it(self):
        """The only pass of a swung frame is straightened after the join: the bar of the preview stands for its own."""
        colour, infra = np.repeat(self.part()[:, :, None], 3, 2).astype("<u2"), (18 * self.part(20)).astype("<u2")
        aside = np.roll(colour, 40, axis=1)
        self.assertEqual(drift.infrared_nodes(infra, aside), [])
        seen = colour[:3996].reshape(333, 12, WIDTH, 3).mean(1).astype("<u2")
        nodes = drift.infrared_nodes(infra, aside, seen=seen, at=0)
        self.assertEqual([round(late / 5) for _, late, _ in nodes], [4, 8])


@unittest.skipIf(cv2 is None, "cv2 is not installed")
class DustAndBars(unittest.TestCase):
    """joins.infrared_place: upstream's place by the dust, and what our edges of the bars say beside it."""
    def test_only_a_frame_the_holder_swung_in_is_followed_line_by_line(self):
        path = lambda most, aside=0.0: {"late": (np.array([0.0, -most]), np.array([0.0, 1.0])), "aside": np.array([0.0, aside])}  # noqa: E731
        with mock.patch.object(joins.irmarks, "usable", return_value=True):
            self.assertEqual([joins.followed(p, 3600, WIDTH) for p in (None, path(7.6), path(34.6), path(3, 47.0))], [False, False, True, True])
        with mock.patch.object(joins.irmarks, "usable", return_value=False):  # nothing finds it finer afterwards
            self.assertEqual([joins.followed(p, 3600, WIDTH) for p in (None, path(7.6))], [False, True])


    def test_the_bars_stand_against_dust_that_is_not_sure_and_against_the_other_frames(self):
        part = InfraredByTheBars().part
        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            for n in (1, 2, 3):  # the infrared comes 50 lines late in every one of them
                np.repeat(part()[:, :, None], 3, 2).astype("<u2").tofile(out / f"part-{n}.raw")
                np.roll((18 * part()).astype("<u2"), 50, axis=0).tofile(out / (joins.INFRARED_PART % n))
            said = [{"late": (120.0, 0.0), "shifts": ((880.0, 0.0), (4300.0, 0.0)), "sure": sure} for sure in (30.0, 4.0)]
            one = said[0]
            with mock.patch.object(joins.infrared, "dust_place", new=lambda *_: said.pop(0) if said else None):  # a Mock would hold the files open
                late = joins.infrared_place(out, 3, WIDTH)
            kept = json.loads((out / "infrared.json").read_text())["frames"]
            np.roll((18 * part()).astype("<u2"), 50, axis=0).tofile(out / (joins.INFRARED_PART % 1))
            with mock.patch.object(joins.infrared, "dust_place", new=lambda *_: {**one, "sure": 1.6e6}):  # one grain that happens to agree
                self.assertEqual(joins.infrared_by_dust(out, 1, WIDTH), {})
        self.assertEqual((late[1], kept["1"]["by"]), (0, "dust"))  # sure: laid, and nothing of ours moves it again
        for n in (2, 3):  # not sure and 70 lines off the bars; none, and the other frame lies 70 lines elsewhere
            self.assertNotIn("by", kept[str(n)])
            self.assertLess(abs(late[n] - 50 - frames.shift(3600)[1]), 2)  # the green of a scan is stored that many lines later


class Places(unittest.TestCase):
    """tools/merge.py: where a pass lies on the reference."""

    @staticmethod
    def grain(lines, seed=1):
        rng = np.random.default_rng(seed)
        a = rng.normal(size=(lines, WIDTH + 1)).astype(np.float32)
        a = a[:, 1:] + a[:, :-1]
        a[1:] += a[:-1].copy()
        return np.repeat((12000 + 1500 * a)[:, :, None], 3, axis=2)

    def test_a_pass_that_comes_late_and_wanders(self):
        """As frame 5 of the scan of 2026-12-23: 150 lines late, up to three pixels aside, a few lines to and fro. No one place
        matches the whole of it, and from none the blocks reach 130 lines: it was dropped."""
        scene, n = self.grain(4000), 3400
        y = np.arange(n)
        late, aside = 150 + np.rint(9 * np.sin(y / 330)).astype(int), np.rint(3 * np.sin(y / 500)).astype(int)
        ref = scene[300:300 + n].astype("<u2")
        noise = np.random.default_rng(2).normal(0, 1500, (n, WIDTH)).astype(np.float32)
        x = np.arange(WIDTH)
        other = np.stack([scene[300 + k - late[k], (x + aside[k]) % WIDTH] + noise[k][:, None] for k in y]).clip(0, 65535).astype("<u2")
        rows = merge.shift_map(ref, other)
        self.assertGreater(sum(r[3] >= merge.GOOD for r in rows), len(rows) // 2)
        self.assertAlmostEqual(float(np.median([r[1] for r in rows if r[3] >= merge.GOOD])), 150, delta=10)


class Said(unittest.TestCase):
    def test_the_list_says_what_was_straightened_and_offers_no_undo_for_it(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "s"
            d.mkdir()
            (d / "pass.json").write_text(json.dumps({"dpi": 3600}))
            (d / "scan.json").write_text(json.dumps({"frames": [{"number": 5}, {"number": 6, "passes": [5, 7], "straightened": -48.0}]}))
            got = strips.listed(Path(t), [{"name": "s"}])[0]
            self.assertEqual((got["straightened"], got["undo"]), ([6], False))
            self.assertEqual(drift.undo(d), [])
            (d / drift.FILE).write_text(json.dumps({"frames": [{"number": 5}]}))
            (d / drift.KEPT).write_bytes(b"")
            got = strips.listed(Path(t), [{"name": "s"}])[0]
            self.assertEqual((got["straightened"], got["undo"]), ([5, 6], True))


if __name__ == "__main__":
    unittest.main()
