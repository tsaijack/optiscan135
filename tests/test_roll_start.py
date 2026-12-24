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

    # ---- Roll, Standard, Measured and Roll again ----
    def press(self, name, what):
        """The buttons of Start colours, as server.film_line and /api/rolls/start/use do it."""
        if what == "Roll":
            rollstart.use(self.scans, self.now(), name)
        else:
            rollstart.leave(self.scans / name)
            openscan.Scan(self.scans / name, False).set_own_line(what == "Measured")

    def state(self, name):
        """Per frame: its start, with "" told apart into Measured and Standard, and its filters."""
        own = "Measured" if openscan.Scan(self.scans / name, False).own else "Standard"
        return [(key or own, [float(v) for v in self.cmy(name, n) or [0, 0, 0]]) for n, key in enumerate(self.labels(name), 1)]

    def correct(self, name, n, cmy):
        scan = openscan.Scan(self.scans / name, False)
        scan.put_settings(n, {**scan.settings(n), "cmy": cmy})

    def with_roll(self):
        """Frame 1 of "a" corrected on Measured before the roll had a start, frame 2 on the start of the roll."""
        self.edit("a", {})
        self.correct("a", 1, [0, 20, 40])
        self.give("K1")
        self.correct("a", 2, [0, 0, 30])
        had = self.state("a")
        self.assertEqual([k for k, _ in had], ["Measured", "K1", "K1", "K1"])
        return had

    def test_roll_brings_every_frame_back_whatever_was_pressed_in_between(self):
        had = self.with_roll()
        for between in (["Standard"], ["Measured"], ["Standard", "Measured"], ["Measured", "Standard"], ["Standard", "Measured", "Standard"], ["Standard"]):
            for what in between:
                self.press("a", what)
                self.assertEqual({k for k, _ in self.state("a")}, {what})
            self.press("a", "Roll")
            self.assertEqual(self.state("a"), had, between)

    def test_what_is_corrected_on_standard_stays_with_standard(self):
        had = self.with_roll()
        self.press("a", "Standard")
        for n in (1, 2, 3):
            self.correct("a", n, [0, n, 0])
        standard = self.state("a")
        self.press("a", "Measured")
        self.assertEqual(self.state("a")[0], ("Measured", [0, 20, 40]))
        self.press("a", "Roll")
        self.assertEqual(self.state("a"), had)
        self.press("a", "Standard")
        self.assertEqual(self.state("a"), standard)

    def test_a_strip_that_was_on_standard_before_the_roll_goes_back_to_it(self):
        self.edit("a", {})
        self.press("a", "Standard")
        self.correct("a", 1, [0, 5, 0])
        self.give("K1")
        had = self.state("a")
        self.assertEqual([k for k, _ in had], ["Standard", "K1", "K1", "K1"])
        for what in ("Measured", "Roll", "Standard", "Roll", "Measured", "Standard", "Roll"):
            self.press("a", what)
            if what == "Roll":
                self.assertEqual(self.state("a"), had)

    def test_the_undo_of_roll_after_standard_is_standard_again(self):
        had = self.with_roll()
        self.press("a", "Standard")
        self.correct("a", 2, [0, 9, 0])
        standard = self.state("a")
        self.press("a", "Roll")
        rollstart.undo(self.scans, self.now())
        self.assertEqual(self.state("a"), standard)
        self.press("a", "Roll")
        self.assertEqual(self.state("a"), had)

    def test_measured_again_while_a_strip_is_on_standard(self):
        """The strip takes part as if Roll had been pressed first; the undo of an act before Standard changes no picture of it."""
        had = self.with_roll()
        self.press("a", "Standard")
        standard = self.state("a")
        self.give("K2")
        self.assertEqual(self.state("a"), [had[0], had[1], ("K2", [0, 0, 0]), ("K2", [0, 0, 0])])
        rollstart.undo(self.scans, self.now())
        self.assertEqual(self.state("a"), standard)
        self.press("a", "Roll")
        self.give("K2")
        self.press("a", "Standard")
        rollstart.undo(self.scans, self.now())
        self.assertEqual(self.state("a"), standard)
        self.press("a", "Roll")
        self.assertEqual(self.state("a"), had)

    def test_a_stop_between_the_files_on_the_way_back_to_roll_loses_nothing(self):
        had = self.with_roll()
        self.press("a", "Standard")
        with mock.patch.object(rollstart, "_set", side_effect=OSError("the power went")), self.assertRaises(OSError):
            self.press("a", "Roll")
        self.assertEqual(self.state("a"), had)  # openscan.Scan ends it (mend)

    def test_random_buttons_and_corrections_keep_every_start_with_its_own_filters(self):
        rng, had = np.random.default_rng(3), self.with_roll()
        with_roll, at = [key for key, _ in had], "Roll"
        filters = {(key, n): cmy for n, (key, cmy) in enumerate(had, 1)}  # what was set on each start
        for step in range(80):
            starts = with_roll if at == "Roll" else [at] * 4
            if rng.integers(0, 2):
                n = int(rng.integers(1, 5))
                filters[starts[n - 1], n] = [0.0, float(rng.integers(1, 9)), 0.0]
                self.correct("a", n, filters[starts[n - 1], n])
            self.assertEqual(self.state("a"), [(key, filters.get((key, n), [0.0, 0.0, 0.0])) for n, key in enumerate(starts, 1)], (step, at))
            to = str(rng.choice([b for b in ("Roll", "Measured", "Standard") if b != at]))
            self.press("a", to)
            at = to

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

    def test_roll_standard_and_roll_again_also_when_the_program_starts_anew_in_between(self):
        self.ask("PUT", f"/api/frame/1/settings?scan={A}", {**self.held(A).settings(1), "cmy": [0, 20, 0]})
        self.post(frames=self.frames())
        self.ready(A)
        self.ask("PUT", f"/api/frame/2/settings?scan={A}", {**self.held(A).settings(2), "cmy": [0, 0, 30]})
        on = self.pictures(A)
        for between in ((False,), (False, True, False)):
            for own in between:
                self.ready(A)
                self.assertEqual(self.ask("POST", f"/api/film-line?scan={A}", {"own": own}), (200, {"anew": True}))
            self.assertNotEqual(self.pictures(A)[0], on[0])
            self.ask("PUT", f"/api/frame/2/settings?scan={A}", {**self.held(A).settings(2), "cmy": [0, 9, 0]})
            server.Handler.scan, server.Handler.desk = None, desk.Desk(lambda: server.Handler.scan)
            self.bring(A), self.bring(B)
            self.post("/use", strip=A)
            self.assertEqual(self.pictures(A), on)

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

    def test_the_plots_show_the_very_start_that_is_applied(self):
        self.addCleanup(rollstart.samples.done)
        files = lambda: {str(p): p.read_bytes() for p in self.scans.rglob("*") if p.is_file() and "app-cache" not in p.parts and p.suffix != ".raw"}  # noqa: E731
        before, chosen = files(), self.frames()[1:]
        with mock.patch.object(rollstart, "pictures", side_effect=rollstart.pictures) as read, \
                mock.patch.object(openscan, "film_head", side_effect=openscan.film_head) as measured:
            shown = {name: self.ask("POST", "/api/rolls/start/points", {"id": self.roll, "strip": name})[1]["points"] for name in (A, B)}
            self.ask("POST", "/api/rolls/start/line", {"id": self.roll, "frames": self.frames()})
            code, line = self.ask("POST", "/api/rolls/start/line", {"id": self.roll, "frames": chosen})
            self.assertEqual((code, files()), (200, before))  # looking writes nothing
            self.post(frames=chosen)
            self.assertEqual((read.call_count, measured.call_count), (len(self.frames()), 2))  # each frame read once; Apply took what was measured for the line
        numbers = json.loads((self.scans / "rolls" / f"{self.roll}.json").read_text())["start"]["numbers"]
        self.assertEqual(line, rollstart.line(numbers))
        self.assertEqual([[name, int(n)] for name in (A, B) for n in shown[name]], self.frames())
        self.assertTrue(all(0 < len(p) <= 3 * rollstart.POINTS and len(p) % 3 == 0 for of in shown.values() for p in of.values()))
        # a grey place of the line comes out grey: the three densities the picture is made of are one
        light = 10 ** (np.array(line["base"]) / 1000 - np.array([line[c] for c in ("red", "green", "blue")]).T[5:25])
        d = openscan.develop.auto_density(light[None], numbers)[0]
        self.assertLess(float(np.ptp(d, axis=1).max()), 0.002)
        self.ask("POST", "/api/rolls/start/done", {"id": self.roll})
        self.assertEqual((rollstart.samples.of, rollstart.samples.last), ({}, (None, None)))
        self.ready(A), self.ready(B)

    def test_the_same_start_with_and_without_the_plots(self):
        self.addCleanup(rollstart.samples.done)
        with mock.patch.object(openscan, "film_head", side_effect=openscan.film_head) as measured:
            plain = self.post(frames=self.frames())["start"]["key"]
            args = measured.call_args.args
        self.assertEqual(plain, rollstart.key_of("measured", 1, {k: openscan.film_head(*args, own=True)[k] for k in rollstart.NUMBERS}))  # and without threads
        self.ready(A), self.ready(B)

    def test_what_was_read_for_the_plots_is_of_the_cut_there_is(self):
        self.addCleanup(rollstart.samples.done)
        folder, scan = self.scans.resolve() / A, self.held(A)
        rollstart.samples.read(folder, scan, [1])
        with mock.patch.object(scan, "ckey", "another"), mock.patch.object(rollstart, "pictures", return_value=["new"]) as read:
            self.assertEqual(rollstart.samples.read(folder, scan, [1]), ["new"])
        self.assertEqual(read.call_count, 1)

    def test_nonsense_from_the_page_is_refused(self):
        self.assertEqual(self.ask("POST", "/api/rolls/start/line", {"id": self.roll, "frames": []})[0], 400)
        self.assertEqual(self.ask("POST", "/api/rolls/start/points", {"id": self.roll, "strip": "../x"})[0], 400)
        for body in ({}, {"frames": [["x"]]}, {"frames": [[A, 0]]}, {"frames": []}, {"frames": [[A, 1]], "method": "magic"}):
            self.assertEqual(self.ask("POST", "/api/rolls/start", {"id": self.roll, **body})[0], 400, body)
        self.assertEqual(self.ask("POST", "/api/rolls/start/use", {"id": self.roll, "strip": A})[0], 400)  # it has none yet
        self.assertEqual(self.ask("POST", "/api/rolls/start/undo", {"id": self.roll})[0], 400)
        self.assertEqual(self.ask("GET", "/api/rolls/start?id=none")[0], 404)


if __name__ == "__main__":
    unittest.main()
