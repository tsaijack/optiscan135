"""One start of the colours for a whole roll (app/rollstart.py): which frames it reaches, what stays as it is, the filters that go and
come with it, the way back, and that without it nothing is different. Local addition (Film-scanner, 2026-12-24), not upstream."""

import hashlib
import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import test_several_strips as several  # it sets the path to app/
import test_rolls
import desk
import joins
import openscan
import parcel
import rolls
import rollstart
import server
from optiscan.picture import chain

A, B, C = "20261222-170000", "20261222-180000", "20261222-190000"


def start(key, high=40000.0):
    numbers = {"auto": True, "low": [2000.0, 1500.0, 1800.0], "high": [high, 20000.0, 16000.0], "balance": [[0.0] * 3, [1.0] * 3], "exposure": 5.0}
    return {"key": key, "method": "measured", "version": 1, "numbers": numbers, "frames": [["a", 1]], "made": ""}


class Files(test_rolls.Bed):
    """Strips that are not open: the files alone."""

    def setUp(self):
        super().setUp()
        for name, value in (("opened", lambda folder: None), ("anew", lambda scan: None)):
            p = mock.patch.object(rollstart, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.edit("a", {"1": {"cmy": [0, 20, 40]}, "2": {"rotation": 90}, "3": {"brightness": 10}})
        self.edit("b", {})
        self.roll = rolls.new(self.scans, "R", ["a", "b"])

    def edit(self, name, frames):
        (self.scans / name / "edit.json").write_text(json.dumps({"frames": frames}))

    def cmy(self, name, n):
        return json.loads((self.scans / name / "edit.json").read_text())["frames"].get(str(n), {}).get("cmy")

    def now(self):
        return next(r for r in rolls.listed(self.scans) if r["id"] == self.roll)

    def labels(self, name):
        doc = rollstart.read(self.scans / name)
        return [rollstart.label(doc, n) for n in (1, 2, 3, 4)]

    def give(self, key, every=False):
        rollstart.give(self.scans, self.now(), start(key), every, "measure")

    def everything(self):
        return {str(p.relative_to(self.scans)): p.read_bytes() for p in self.scans.rglob("*.json") if p.is_file()}

    def test_only_frames_nobody_corrected_take_it(self):
        self.give("K1")
        self.assertEqual(self.labels("a"), ["", "K1", "", "K1"])
        self.assertEqual(self.labels("b"), ["K1"] * 4)
        self.assertEqual(self.cmy("a", 1), [0, 20, 40])

    def test_all_frames_and_the_way_back_with_every_filter(self):
        self.give("K1", every=True)
        self.assertEqual(self.labels("a"), ["K1"] * 4)
        self.assertEqual(self.cmy("a", 1), [0.0, 0.0, 0.0])
        rollstart.undo(self.scans, self.now())
        self.assertEqual((self.labels("a"), self.labels("b")), ([""] * 4, [""] * 4))
        self.assertEqual(self.cmy("a", 1), [0, 20, 40])
        self.assertIsNone(self.now()["start"])

    def test_measured_again_goes_to_the_frames_not_corrected_since(self):
        self.give("K1")
        self.edit("b", {"2": {"cmy": [5, 0, 0]}})
        self.give("K2")
        self.assertEqual(self.labels("b"), ["K2", "K1", "K2", "K2"])
        self.assertEqual(self.labels("a"), ["", "K2", "", "K2"])
        rollstart.undo(self.scans, self.now())
        self.assertEqual((self.labels("a"), self.labels("b")), (["", "K1", "", "K1"], ["K1"] * 4))
        self.assertEqual((self.cmy("b", 2), self.now()["start"]["key"]), ([5, 0, 0], "K1"))

    def test_a_frame_corrected_after_it_stays_at_the_undo(self):
        self.give("K1")
        self.edit("b", {"3": {"contrast": 2.0}})
        rollstart.undo(self.scans, self.now())
        self.assertEqual(self.labels("b"), ["", "", "K1", ""])

    def test_filters_come_back_through_measured_and_roll(self):
        self.give("K1")
        self.edit("b", {"1": {"cmy": [0, 0, 30]}})
        self.assertTrue(rollstart.leave(self.scans / "b"))
        self.assertEqual((self.labels("b"), self.cmy("b", 1)), ([""] * 4, [0.0, 0.0, 0.0]))
        self.edit("b", {"1": {"cmy": [0, 7, 0]}})
        rollstart.use(self.scans, self.now(), "b")
        self.assertEqual((self.labels("b"), self.cmy("b", 1)), (["K1"] * 4, [0, 0, 30]))
        rollstart.leave(self.scans / "b")
        self.assertEqual(self.cmy("b", 1), [0, 7, 0])

    def test_one_corrected_frame_takes_it_and_goes_back(self):
        self.give("K1")
        rollstart.use(self.scans, self.now(), "a", 1)
        self.assertEqual((self.labels("a"), self.cmy("a", 1)), (["K1", "K1", "", "K1"], [0.0, 0.0, 0.0]))
        rollstart.undo(self.scans, self.now())
        self.assertEqual((self.labels("a"), self.cmy("a", 1), self.now()["start"]["key"]), (["", "K1", "", "K1"], [0, 20, 40], "K1"))

    def test_the_undo_does_not_bring_back_a_strip_put_on_measured_since(self):
        self.give("K1")
        self.give("K2")
        rollstart.leave(self.scans / "b")
        rollstart.undo(self.scans, self.now())
        self.assertEqual(self.labels("b"), [""] * 4)
        rollstart.use(self.scans, self.now(), "b")
        self.assertEqual(self.labels("b"), ["K1"] * 4)

    def test_a_strip_that_joins_takes_it_and_one_that_leaves_keeps_it(self):
        self.give("K1")
        self.edit("c", {"2": {"cmy": [0, 9, 0]}})
        rolls.move(self.scans, ["c"], self.roll)
        self.assertEqual(self.labels("c"), ["K1", "", "K1", "K1"])
        before = {n: (self.labels(n), (self.scans / n / "edit.json").read_bytes()) for n in "abc"}
        rolls.move(self.scans, ["b"], None)
        rolls.undo(self.scans, self.roll)
        self.assertEqual({n: (self.labels(n), (self.scans / n / "edit.json").read_bytes()) for n in "abc"}, before)

    def test_the_undo_reaches_a_strip_that_joined_after_it(self):
        self.give("K1")
        rolls.move(self.scans, ["c"], self.roll)
        rollstart.undo(self.scans, self.now())
        self.assertEqual(self.labels("c"), [""] * 4)

    def test_a_scan_that_joins_by_itself_takes_it(self):
        self.give("K1")
        (self.scans / "editor.json").write_text(json.dumps({"rolls": {"into": self.roll}}))
        rolls.join(self.scans, "d")
        self.assertEqual(self.labels("d"), ["K1"] * 4)

    def test_a_roll_without_a_start_writes_nothing_beside_its_strips(self):
        rolls.move(self.scans, ["c"], self.roll)
        rolls.undo(self.scans, self.roll)
        self.assertEqual([p for p in self.scans.rglob(rollstart.FILE)], [])

    def test_a_stop_between_the_two_files_loses_no_filter(self):
        with mock.patch.object(rollstart, "_set", side_effect=OSError("the power went")), self.assertRaises(OSError):
            self.give("K1", every=True)
        self.assertEqual(self.cmy("a", 1), [0, 20, 40])
        rollstart.mend(self.scans / "a")
        self.assertEqual((self.labels("a"), self.cmy("a", 1)), (["K1"] * 4, [0.0, 0.0, 0.0]))
        rollstart.undo(self.scans, self.now())
        self.assertEqual(self.cmy("a", 1), [0, 20, 40])

    def test_random_acts_and_their_undo_give_every_byte_back(self):
        rng = np.random.default_rng(5)
        for step in range(60):
            name, n = str(rng.choice(list("ab"))), str(rng.integers(1, 5))
            frames = json.loads((self.scans / name / "edit.json").read_text())["frames"]
            self.edit(name, {**frames, n: {**frames.get(n, {}), "cmy": [0, int(rng.integers(0, 3)) * 10, 0]}})
            if step % 7 == 3:
                rollstart.leave(self.scans / name)
            looks = lambda: {s: ([rollstart.label(rollstart.read(self.scans / s), k) for k in range(1, 5)], [self.cmy(s, k) or [0, 0, 0] for k in range(1, 5)]) for s in "ab"}  # noqa: E731
            before, kept = looks(), self.now()["start"]
            self.give(f"K{rng.integers(1, 4)}", bool(rng.integers(0, 2)))
            after = looks()
            rollstart.undo(self.scans, self.now())
            self.assertEqual((looks(), self.now()["start"]), (before, kept), step)
            if step % 2:
                self.give(f"K{rng.integers(1, 4)}", bool(rng.integers(0, 2)))
            self.assertTrue(after)

    def test_the_frames_keep_theirs_in_another_cut_and_in_a_scan_that_grew(self):
        self.give("K1")
        doc = rollstart.renumbered(rollstart.read(self.scans / "a"), {1: 2, 2: 3, 3: 5})
        self.assertEqual([rollstart.label(doc, n) for n in range(1, 6)], ["K1", "", "K1", "K1", ""])
        joins.carry_settings(self.scans / "a", self.scans / "e", [1, 2, 3], [7, 1, 2, 3])
        self.assertEqual([rollstart.label(rollstart.read(self.scans / "e"), n) for n in range(1, 5)], ["K1", "", "K1", ""])

    def test_another_film_is_pointed_out(self):
        same = {"a": [44000, 19000, 17000], "b": [42000, 18500, 16600], "c": [43000, 19500, 17300]}
        self.assertEqual(rollstart.far(same), {})
        self.assertEqual(list(rollstart.far({**same, "d": [33500, 15755, 8770]})), ["d"])


class Notes(unittest.TestCase):
    def test_the_darkroom_notes_name_the_start_of_a_frame(self):
        frame = {"number": 1, "label": 1, "name": "x", "infrared": True, "corrections": [], "dust": 0, "by_hand": 0, "numbers": {"black": 0.1}}
        strip = {"name": "a", "label": "a", "film": "colour negative", "dpi": 3600, "scanner": "135i", "mirror": False, "method": "Measured", "code": "c", "numbers": {"exposure": 2.0}}
        said = lambda **more: parcel.notes({"name": "R"}, [{**strip, "frames": [{**frame, **more}]}], "now")  # noqa: E731
        given = {k: start("K1")[k] for k in ("key", "method", "version", "numbers")}
        self.assertIn("Start of the roll, K1: measured, version 1", said(roll_start=given))
        self.assertIn("start: of the roll (K1), black 0.1", said(roll_start=given))
        self.assertNotIn("roll", said().split("Strip 1")[1])


class Shown(several.Several):
    """Two strips open in the server, their pictures of the simulated scanner."""

    def setUp(self):
        super().setUp()
        self.make(B)
        self.darker(B, 0.6)
        server.Handler.scan, server.Handler.desk = None, desk.Desk(lambda: server.Handler.scan)
        self.roll = rolls.new(self.scans, "R", [A, B])
        self.bring(A), self.bring(B)

    def darker(self, name, light):
        """Another subject on the strip `name`: it measures itself differently."""
        path = self.scans / name / "pass.raw"
        data = np.fromfile(path, "<u2").astype(np.float64)
        np.clip(60000 * (data / 60000) ** light, 0, 65535).astype("<u2").tofile(path)

    def bring(self, name):
        self.ask("POST", "/api/open", {"name": name})
        return self.ready(name)

    def ready(self, name):
        return self.until(lambda: self.ask("GET", f"/api/scan?scan={name}")[1], lambda s: s.get("ready") and not s.get("turning"))

    def held(self, name):
        return server.Handler.desk.of(self.scans.resolve() / name)

    def pictures(self, name):
        """What the page and the export make of each frame: the density with its numbers, and the developed frame."""
        info, scan = self.ready(name), self.held(name)
        out = []
        for f in info["frames"]:
            n = f["number"]
            _, d = self.ask("GET", f"/api/frame/{n}/density?level=2&scan={name}")
            words = scan.with_pass(lambda samples, data, n=n: openscan.develop.developed(data, scan.windows[n - 1], scan.dpi, scan.mirror, scan.gains, scan.numbers_of(n), n, chain.clean(scan.settings(n)), None))
            out.append((hashlib.sha1(d).hexdigest(), f.get("exposure", info["strip"]["exposure"]), f["black"], f["white"], f["pivot"], hashlib.sha1(words.tobytes()).hexdigest(), scan.frame_key(n, scan.look(scan.settings(n)))))
        return out

    def post(self, what="", **body):
        code, said = self.ask("POST", f"/api/rolls/start{what}", {"id": self.roll, **body})
        self.assertEqual(code, 200, said)
        return said

    def frames(self):
        return [[name, f["number"]] for name in (A, B) for f in self.ready(name)["frames"]]

    def test_the_whole_way(self):
        plain = {name: self.pictures(name) for name in (A, B)}
        self.assertNotEqual(self.held(A).numbers["low"], self.held(B).numbers["low"])
        self.ask("PUT", f"/api/frame/1/settings?scan={A}", {**self.held(A).settings(1), "cmy": [0, 20, 0]})
        edited = self.pictures(A)[0]
        said = self.post(frames=self.frames())
        self.assertEqual((said["start"]["called"], said["strips"][A]["other"], said["undo"]), ("Measured", [1], "measure"))
        on = {name: self.pictures(name) for name in (A, B)}
        self.assertEqual(on[A][0], edited)  # corrected: as it was
        self.assertTrue(all(x[0] != y[0] and x[5] != y[5] for x, y in zip(on[B], plain[B])))
        info = self.ready(B)
        self.assertEqual({f["exposure"] for f in info["frames"]}, {json.loads((self.scans / "rolls" / f"{self.roll}.json").read_text())["start"]["numbers"]["exposure"]})
        self.assertEqual(self.post(frames=self.frames())["start"]["key"], said["start"]["key"])  # the same frames, the same start
        self.assertEqual({name: self.pictures(name) for name in (A, B)}, on)
        # closed and opened again, out of the roll, and the roll undone: the same pictures
        server.Handler.scan, server.Handler.desk = None, desk.Desk(lambda: server.Handler.scan)
        self.bring(A), self.bring(B)
        self.ask("POST", "/api/rolls/move", {"strips": [B], "roll": None})
        self.assertEqual({name: self.pictures(name) for name in (A, B)}, on)
        self.ask("POST", "/api/rolls/move", {"strips": [B], "roll": self.roll})
        self.assertEqual({name: self.pictures(name) for name in (A, B)}, on)
        # every frame, and back
        self.post("/every")
        self.assertNotEqual(self.pictures(A)[0], edited)
        self.post("/undo")
        self.assertEqual({name: self.pictures(name) for name in (A, B)}, on)
        # Measured: as the strip was
        code, said = self.ask("POST", f"/api/film-line?scan={B}", {"own": True})
        self.assertEqual((code, said), (200, {"anew": True}))
        self.assertEqual(self.pictures(B), plain[B])
        self.post("/use", strip=B)
        self.assertEqual({name: self.pictures(name) for name in (A, B)}, on)

    def test_a_strip_read_for_the_first_time_looks_as_one_read_from_its_cache(self):
        self.post(frames=self.frames())
        on = self.pictures(B)
        server.Handler.scan, server.Handler.desk = None, desk.Desk(lambda: server.Handler.scan)
        shutil.rmtree(self.scans / B / "app-cache")
        self.bring(B)
        self.assertEqual(self.pictures(B), on)

    def test_a_scan_just_made_takes_it_although_it_was_opened_early(self):
        """The strip is read while the holder is on its way back (Handler.early), and joins its roll only when the job is done."""
        self.post(frames=self.frames())
        before = {name: self.pictures(name) for name in (A, B)}
        self.make(C)
        early = server.Handler.early = server.Scan(self.scans.resolve() / C, False)
        early.load()
        (self.scans / "editor.json").write_text(json.dumps({"rolls": {"into": self.roll}}))
        rolls.join(self.scans.resolve(), C)
        self.bring(C)
        self.assertIsNot(self.held(C), early)
        self.assertEqual({f["exposure"] for f in self.ready(C)["frames"]}, {self.held(B).start.of[1]["exposure"]})
        self.assertEqual({name: self.pictures(name) for name in (A, B)}, before)

    def test_looking_changes_no_file(self):
        self.post(frames=self.frames())
        files = lambda: {str(p): p.read_bytes() for p in self.scans.rglob("*") if p.is_file() and "app-cache" not in p.parts and p.suffix != ".raw"}  # noqa: E731
        self.pictures(A), self.pictures(B)
        before = files()
        server.Handler.scan, server.Handler.desk = None, desk.Desk(lambda: server.Handler.scan)
        self.bring(A), self.bring(B)
        self.assertEqual(sorted(self.ask("GET", f"/api/rolls/start?id={self.roll}")[1]["far"]), [A, B])  # the one made darker has another base
        self.pictures(B)
        self.assertEqual(files(), before)

    def test_a_strip_at_work_is_not_changed(self):
        with self.held(B).export_lock:
            code, said = self.ask("POST", "/api/rolls/start", {"id": self.roll, "frames": self.frames()})
        self.assertEqual(code, 409, said)
        self.assertEqual(list(self.scans.rglob(rollstart.FILE)), [])
        self.assertIsNone(json.loads((self.scans / "rolls" / f"{self.roll}.json").read_text())["start"])

    def test_an_act_right_after_another_waits_for_the_strips(self):
        plain = {name: self.pictures(name) for name in (A, B)}
        self.post(frames=self.frames())
        self.post("/every")
        self.post("/undo")
        self.post(frames=[[A, 1]])
        self.post("/undo")
        self.assertEqual({name: rollstart.label(rollstart.read(self.scans / name), 1) != "" for name in (A, B)}, {A: True, B: True})
        for name in (A, B):
            self.ready(name)  # Measured is for a strip that is read (server.film_line)
            self.assertEqual(self.ask("POST", f"/api/film-line?scan={name}", {"own": True}), (200, {"anew": True}))
        self.assertEqual({name: self.pictures(name) for name in (A, B)}, plain)

    def test_nonsense_from_the_page_is_refused(self):
        for body in ({}, {"frames": [["x"]]}, {"frames": [[A, 0]]}, {"frames": []}, {"frames": [[A, 1]], "method": "magic"}):
            self.assertEqual(self.ask("POST", "/api/rolls/start", {"id": self.roll, **body})[0], 400, body)
        self.assertEqual(self.ask("POST", "/api/rolls/start/use", {"id": self.roll, "strip": A})[0], 400)  # it has none yet
        self.assertEqual(self.ask("POST", "/api/rolls/start/undo", {"id": self.roll})[0], 400)
        self.assertEqual(self.ask("GET", "/api/rolls/start?id=none")[0], 404)


if __name__ == "__main__":
    unittest.main()
