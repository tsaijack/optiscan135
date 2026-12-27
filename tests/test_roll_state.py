"""The lines that say on which frames of a roll a control holds (app/rollstate.py, app/static/rollstate.js; docs/roll-state.md): every state and every
reason, the same from the files of strips that are not open as from open ones, and nothing written for it. Local addition (Film-scanner, 2026-12-26),
not upstream."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_finish  # it sets the path to app/
import test_mould
import dust
import mouldwork
import openscan
import rolls
import rollstate
import server
from optiscan import models

A, B = test_finish.A, test_finish.B
STATIC = test_finish.several.STATIC
YES = rollstate.YES
CLOSED = SimpleNamespace(of=lambda folder: None)  # a program in which no strip is open
MARKS = {"marks": [{"kind": "dust", "r": 6, "points": [[280.5, 102.5]]}], "checked": []}


def files(folder: Path) -> dict:
    return {str(p.relative_to(folder)): (p.stat().st_mtime_ns, p.stat().st_size, p.read_bytes() if p.stat().st_size < 1 << 20 else None) for p in folder.rglob("*") if p.is_file()}


class Words(unittest.TestCase):
    """What is written, from the words of the frames."""

    def line(self, what, *strips, waits=()):
        rows, before = [], 0
        for k, words in enumerate(strips, 1):
            rows += [(k, n, before + n, w) for n, w in enumerate(words, 1)]
            before += len(words)
        said = rollstate.line(what, rows, waits)
        return [said["state"], said["text"], *said["why"]]

    def test_all_some_and_none(self):
        self.assertEqual(self.line("repair", [YES] * 3, [YES] * 3), ["all", "Repaired: all 6 frames"])
        self.assertEqual(self.line("repair", [YES, "yet", YES], [YES] * 3), ["some", "Repaired: 5 of 6 frames", "Frame 2: not yet"])
        self.assertEqual(self.line("export", ["yet"] * 3, ["yet"] * 3), ["none", "Exported: 0 of 6 frames"])  # the first line says it all
        self.assertEqual(self.line("mould", ["new"] * 3, ["unread"] * 3), ["none", "Off for all 6 frames"])
        self.assertEqual(self.line("copy", [YES] * 3), ["all", "Same corrections as this frame: all 3"])

    def test_whole_strips_and_single_frames(self):
        self.assertEqual(self.line("export", ["changed"] * 2, ["changed"] * 2, [YES, "changed", "yet"], ["yet"] * 2)[2:],
                         ["Strips 1, 2 and frame 6: changed since", "Strip 4 and frame 7: not yet"])
        self.assertEqual(self.line("natural", ["classic"] * 2, ["classic"] * 2)[1:], ["Natural: 0 of 4 frames", "All frames: Classic"])
        self.assertEqual(self.line("repair", ["yet", "yet", YES])[2:], ["Frames 1, 2: not yet"])  # of a roll with one strip never "strip 1"

    def test_the_words_go_with_one_frame_and_with_many(self):
        self.assertEqual(self.line("colours", ["own", YES, YES])[2:], ["Frame 1: corrected by you, keeps its own start colours"])
        self.assertEqual(self.line("copy", ["other"] * 2, [YES] * 2)[2:], ["Strip 1: keeps its own brightness, contrast and filters"])  # one strip, of whatever many frames
        self.assertEqual(self.line("copy", ["other"] * 2, ["other"] * 2, [YES] * 2)[2:], ["Strips 1, 2: keep their own brightness, contrast and filters"])
        self.assertEqual(self.line("colours", ["own", "own", YES])[2:], ["Frames 1, 2: corrected by you, keep their own start colours"])
        self.assertEqual(self.line("repair", [YES]), ["all", "Repaired: 1 of 1 frame"])

    def test_one_reason_is_said_once(self):
        few = "too few threads, the ordinary repair is used"
        self.assertEqual(self.line("mould", [rollstate.FEW_OFF, YES, "few"])[1:], ["On for 1 of 3 frames", f"Frames 1, 3: {few}"])
        self.assertEqual(self.line("mould", [rollstate.FEW_OFF, YES, YES])[1:], ["On for 2 of 3 frames", f"Frame 1: {few}"])
        self.assertEqual(self.line("repair", ["failed: disk full", YES, "failed: disk full", "failed: no light"])[2:], ["Frames 1, 3: failed: disk full", "Frame 4: failed: no light"])

    def test_what_only_the_person_marked_is_counted_and_said(self):
        self.assertEqual(self.line("repair", [YES, rollstate.BY_HAND]), ["some", "Repaired: all 2 frames", "Frame 2: only what you marked: infrared not read yet"])

    def test_a_strip_nothing_is_known_of(self):
        rows = [(1, 1, 1, YES), (2, 1, None, rollstate.WAIT), (3, 1, None, "yet"), (3, 2, None, YES)]
        said = rollstate.line("repair", rows, [2])
        self.assertEqual((said["state"], said["text"], said["why"]), ("some", "Repaired: 2 of 4 frames", ["Strip 3, frame 1: not yet", "Strip 2: still being opened"]))
        self.assertEqual(self.line("mould", ["unread"], [rollstate.WAIT], waits=[2])[0:2], ["none", "On for 0 of 2 frames"])  # not "off": who knows

    def test_a_strip_that_could_not_be_opened(self):
        said = rollstate.line("repair", [(1, 1, 1, YES), (3, 1, None, YES)], failed=[2])  # not even how many frames it has is known
        self.assertEqual((said["state"], said["text"], said["why"]), ("some", "Repaired: 2 of 2 frames", ["Strip 2: could not be opened"]))
        said = rollstate.line("repair", [(1, 1, 1, "yet"), (2, 1, 2, rollstate.FAILED)], [3], [2])
        self.assertEqual((said["state"], said["text"], said["why"]), ("none", "Repaired: 0 of 2 frames", ["Strip 1: not yet", "Strip 2: could not be opened", "Strip 3: still being opened"]))
        later = lambda words, **more: list(rollstate.line("mould", [(1, n, n, w) for n, w in enumerate(words, 1)], later=True, **more).values())  # noqa: E731
        used = "Used in each frame when it is repaired"
        others, one = "Used in the other frames when they are repaired", "Used in the other frame when it is repaired"  # but for those that are named: not in each
        for words, said in ((["unread"] * 3, ["On for the whole roll", [used], "all"]), ([YES, "unread"], ["On for the whole roll", [used], "all"]),
                            ([YES, "unread", "off"], ["On for the whole roll", ["Frame 3: you switched it off", others], "some"]), (["unread", "off"], ["On for the whole roll", ["Frame 2: you switched it off", one], "some"]), ([YES, YES], ["On for all 2 frames", [], "all"]),
                            (["bw", "bw", "unread", "unread"], ["On for the whole roll", ["Frames 1, 2: black and white, not for this film", others], "some"]),
                            (["new", "unread", "unread"], ["On for the whole roll", ["Frame 1: not switched on", others], "some"])):
            self.assertEqual(later(words), said)
        self.assertEqual(later(["unread"], waits=[2])[1:], [[used, "Strip 2: still being opened"], "some"])
        self.assertEqual(later(["unread"] * 2, failed=[2])[1:], [["Strip 2: could not be opened", others], "some"])
        reads = "ot repaired yet. Repair reads the infrared first"
        self.assertEqual(self.line("repair", ["unread"] * 2), ["none", "Repaired: 0 of 2 frames", "N" + reads])
        self.assertEqual(self.line("repair", [YES, "unread", "unread"]), ["some", "Repaired: 1 of 3 frames", "Frames 2, 3: n" + reads])
        self.assertEqual(rollstate.line("mould", [(1, 1, 1, "new")], failed=[2])["text"], "On for 0 of 1 frame")  # not "off": who knows

    def test_every_word_a_control_can_give_has_its_text(self):
        for what, words in rollstate.WHY.items():
            for word, text in words.items():
                self.assertTrue(text and not text.endswith("."), (what, word))
        self.assertEqual(sorted(w for part in rollstate.PARTS.values() for w in part), sorted(rollstate.WHY))


class Roll(test_finish.Roll):
    """Two strips of a roll in the editor. Whatever is asked is asked twice: of the open strips, and of the files alone."""

    def setUp(self):
        super().setUp()
        rollstate._kept.clear()
        for name in (A, B):
            self.until(lambda name=name: self.ask("GET", f"/api/scan?scan={name}")[1], lambda s: s.get("ready") and not s.get("turning"))
            dust.marks_of(self.held(name)).fill = self.fill

    def doc(self):
        return next(r for r in rolls.listed(self.scans) if r["id"] == self.roll)

    def state(self, of, frame=None, strip=A):
        """{control: [state, text, reasons]}, told by the program and, the same, from the files."""
        status, said = self.ask("GET", f"/api/rolls/state?strip={strip}&of={of}" + (f"&frame={frame}" if frame else ""))
        self.assertEqual((status, said["wait"]), (200, False), said)
        rollstate._kept.clear()
        before = files(self.scans)
        with mock.patch.object(dust, "_open", None):
            rest = rollstate.about(self.scans, self.doc(), CLOSED, of.split(","), strip, frame)
        self.assertEqual(files(self.scans), before)
        self.assertEqual({k: rest[k] for k in ("lines", "wait", *(["mould"] if "mould" in said else []))}, {k: said[k] for k in said if k in ("lines", "wait", "mould")})
        self.assertEqual({k: rest.get(k) for k in ("again", "keeps", "able")}, {k: said.get(k) for k in ("again", "keeps", "able")})
        rollstate._kept.clear()
        self.notes = {k: v["note"] for k, v in said["lines"].items() if "note" in v}
        return {k: [v["state"], v["text"], *v["why"]] for k, v in said["lines"].items()}

    def settle(self):
        for name in (A, B):
            self.until(lambda name=name: self.ask("GET", f"/api/scan?scan={name}")[1], lambda s: s.get("ready") and not s.get("turning"))
            dust.marks_of(self.held(name)).fill = self.fill

    def post(self, path, body):
        status, said = self.ask("POST", path, body)
        self.assertEqual(status, 200, said)
        self.settle()
        return said

    def set(self, name, n, **values):
        self.assertEqual(self.ask("PUT", f"/api/frame/{n}/settings?scan={name}", values)[0], 200)

    def film(self, name, film):
        self.post(f"/api/film?scan={name}", {"film": film})


class Develop(Roll):
    def test_natural_and_classic_and_which_strips_differ(self):
        self.assertEqual(self.state("develop"), {"natural": ["none", "Natural: 0 of 12 frames", "All frames: Classic"], "classic": ["all", "Classic: all 12 frames"]})
        self.post(f"/api/develop?scan={A}", {"develop": "natural"})
        self.assertEqual(self.state("develop"), {"natural": ["some", "Natural: 6 of 12 frames", "Strip 2: Classic"], "classic": ["some", "Classic: 6 of 12 frames", "Strip 1: Natural"]})
        self.post(f"/api/develop?scan={A}", {"develop": "natural", "roll": True})
        self.assertEqual(self.state("develop")["natural"], ["all", "Natural: all 12 frames"])

    def test_black_and_white_and_slides_are_not_counted_as_classic(self):
        self.post(f"/api/develop?scan={A}", {"develop": "natural"})
        for film, why in (("bw", "Strip 2: black and white, not for this film"), ("positive", "Strip 2: slides, not for this film")):
            self.film(B, film)
            self.assertEqual(self.state("develop")["natural"], ["some", "Natural: 6 of 12 frames", why])
            said = self.ask("GET", f"/api/rolls/start?strip={A}")[1]["strips"]
            self.assertEqual((said[A]["turns"], said[B]["turns"]), (True, False))  # and the button "for the whole roll" is not there for it
            self.film(B, "colour")
        self.assertTrue(self.ask("GET", f"/api/rolls/start?strip={A}")[1]["strips"][B]["turns"])

    def test_a_scanner_the_choice_is_not_for(self):
        folder = self.scans / B
        with mock.patch.object(models, "BY_HAND", {rollstate.joins.model_of(folder).key}):
            self.assertEqual(rollstate._develop(folder, None, 2, "natural"), ["hand", "hand"])


class Colours(Roll):
    def test_the_whole_way(self):
        self.assertEqual(self.state("colours"), {})  # the roll has no start: there is no line
        self.set(A, 2, cmy=[0, 10, 0])
        self.post("/api/rolls/start", {"id": self.roll, "frames": [[A, 1], [B, 1]]})
        self.assertEqual(self.state("colours")["colours"], ["some", "Roll colours: 11 of 12 frames", "Frame 2: corrected by you, keeps its own start colours"])
        self.post("/api/rolls/start/every", {"id": self.roll})
        self.assertEqual(self.state("colours")["colours"], ["all", "Roll colours: all 12 frames"])
        self.post(f"/api/film-line?scan={B}", {"own": True})
        self.assertEqual(self.state("colours")["colours"], ["some", "Roll colours: 6 of 12 frames", "Strip 2: on Measured"])
        self.film(B, "positive")
        self.assertEqual(self.state("colours")["colours"][2:], ["Strip 2: slides, not for this film"])


class Copy(Roll):
    def test_the_same_differs_and_the_other_develop(self):
        self.assertEqual(self.state("copy", 1)["copy"], ["all", "Same corrections as this frame: all 12"])
        self.set(A, 1, brightness=5, saturation=1.3)
        self.assertEqual(self.state("copy", 1)["copy"], ["some", "Same corrections as this frame: 1 of 12", "Strip 2 and frames 2-6: corrected differently"])
        for name in (A, B):
            for n in range(1, 7):
                self.set(name, n, brightness=5, saturation=1.3)
        self.assertEqual(self.state("copy", 1)["copy"][0], "all")
        self.post(f"/api/develop?scan={B}", {"develop": "natural"})  # brightness is put by: Copy leaves it alone there
        self.assertEqual(self.state("copy", 1)["copy"], ["some", "Same corrections as this frame: 6 of 12", "Strip 2: keeps its own brightness, contrast and filters"])
        self.set(B, 1, saturation=1.0)
        self.assertEqual(self.state("copy", 1)["copy"][2:], ["Frame 7: corrected differently", "Frames 8-12: keep their own brightness, contrast and filters"])

    def test_the_turn_and_the_noise_of_a_frame_are_its_own(self):
        self.set(A, 2, rotation=90)
        self.assertEqual(self.state("copy", 1)["copy"][0], "all")

    def test_no_line_without_a_frame(self):
        self.assertEqual((self.state("copy"), self.state("copy", 99)), ({}, {}))


class Repair(Roll):
    def repair(self, name, n):
        dust.marks_of(self.held(name)).repair(n)

    def put(self, name, n, marks=MARKS):
        self.assertEqual(self.ask("PUT", f"/api/dust/marks/{n}?scan={name}", marks)[0], 200)

    def test_each_reason_but_those_of_the_infrared(self):
        for n in (1, 2, 3, 4):
            self.put(A, n)
        for n in (2, 3, 4):
            self.repair(A, n)
        self.set(A, 3, brightness=9)
        self.put(A, 4, {"marks": [*MARKS["marks"], {"kind": "dust", "r": 5, "points": [[60, 200]]}], "checked": []})
        said = self.state("repair")["repair"]
        self.assertEqual(said, ["some", "Repaired: 1 of 12 frames", "Frame 3: colours or cut changed since", "Frame 4: marks changed since", "Frame 1: not yet", "Strip 2 and frames 5, 6: nothing marked"])
        m = dust.marks_of(self.held(A))
        self.assertEqual([n for n in range(1, 5) if m.repair_state(n) != "current"], [1, 3, 4])  # as Repair all judges

    def test_another_cut(self):
        self.put(A, 1)
        windows = [list(w) for w in self.held(A).windows]
        with mock.patch.object(dust.Marks, "geometry", lambda m, n, s=None: {"window": [w + 40 for w in windows[n - 1]], "mirror": False, "rotation": 0}):
            m = rollstate.Look(self.held(A))
            self.assertEqual(rollstate._repair(m)[0], "cut")

    def test_a_failure_is_kept_when_the_program_starts_anew_and_goes_with_a_repair(self):
        for n in (1, 2):
            self.put(A, n)
        m = dust.marks_of(self.held(A))

        def full(tile, hidden):
            raise OSError("the disk is full")
        m.fill = full
        with self.assertRaises(OSError):
            self.repair(A, 1)
        m.fill = self.fill
        self.assertEqual(self.state("repair")["repair"][2:4], ["Frame 1: failed: the disk is full", "Frame 2: not yet"])  # `state` reads the files too, as a program does that was started anew
        self.set(A, 2, brightness=3)
        self.put(A, 1, {"marks": [*MARKS["marks"], {"kind": "dust", "r": 5, "points": [[60, 200]]}], "checked": []})
        self.assertEqual(self.state("repair")["repair"][2], "Frames 1, 2: not yet")  # of other marks it is not known
        self.put(A, 1)
        self.repair(A, 1)
        self.assertNotIn("repair_failed", m.entry(1))
        self.assertEqual(self.state("repair")["repair"][1:3], ["Repaired: 1 of 12 frames", "Frame 2: not yet"])

    def test_no_model_is_a_failure_of_every_frame_and_stop_is_none(self):
        for n in (1, 2):
            self.put(A, n)
        m = dust.marks_of(self.held(A))
        m.fill = None
        self.lama.side_effect = dust.NotRepaired("no model")
        with mock.patch("traceback.print_exc"):
            m.start_all()
            self.until(lambda: m.job["running"], lambda running: not running)
        self.assertEqual(self.state("repair")["repair"][2], "Frames 1, 2: failed: no model")

        def stop(tile, hidden):
            raise dust.Stopped()
        m.fill = stop
        for n in (1, 2):
            m.entry(n).pop("repair_failed")
        with self.assertRaises(dust.Stopped):
            self.repair(A, 1)
        self.assertNotIn("repair_failed", m.entry(1))

    def test_the_infrared_not_read_and_only_what_the_person_marked(self):
        self.put(A, 1)
        self.put(A, 2)
        self.repair(A, 1)
        with mock.patch.object(dust.Marks, "has_infrared", lambda m: True), mock.patch.object(dust.Marks, "infrared_read", lambda m, n: n == 3):
            words = rollstate._repair(rollstate.Look(self.held(A)))
        self.assertEqual(words, [rollstate.BY_HAND, "yet", "clean", "unread", "unread", "unread"])


class Export(Roll):
    def test_the_judgement_is_that_of_archive_roll(self):
        self.assertEqual(self.state("export")["export"], ["none", "Exported: 0 of 12 frames"])
        self.export(A, [1, 2, 3])
        self.export(B, [1], [{"format": "dng"}])
        self.set(A, 2, brightness=0.25)
        self.assertEqual(self.state("export")["export"], ["some", "Exported: 2 of 12 frames", "Frame 7: only the DNG, no picture", "Frame 2: changed since", "Frames 4-6, 8-12: not yet"])
        archive = self.states()  # what the window of Archive roll says of each frame
        of = {}
        for name in (A, B):
            words = rollstate._of_marks(self.scans.resolve() / name, self.held(name), "export")
            of |= {(name, n): "exported" if w == YES else "changed" if w == "changed" else "none" for n, w in enumerate(words, 1)}
        self.assertEqual({k: v for k, v in archive.items() if k != (B, 1)}, {k: v for k, v in of.items() if k != (B, 1)})
        self.set(A, 2, brightness=0)
        self.assertEqual(self.state("export")["export"][1], "Exported: 3 of 12 frames")
        (self.folder / "jpeg" / f"{A}-frame-1.jpg").unlink()
        self.assertEqual(self.state("export")["export"][1], "Exported: 2 of 12 frames")

    def test_dust_marked_or_repaired_since(self):
        self.export(A, [1, 2])
        self.mark(A, 1)
        self.assertEqual(self.state("export")["export"][2], "Frame 1: changed since")


class Whole(Roll):
    PARTS = "develop,colours,copy,mould,repair,export"

    def test_looking_writes_nothing_and_opens_nothing(self):
        self.set(A, 1, brightness=4)
        self.mark(A, 2)
        self.export(A, [1])
        before = files(self.top)
        for _ in range(2):
            self.state(self.PARTS, 1)
        with mock.patch.object(openscan.Scan, "load", side_effect=AssertionError("opened")), mock.patch.object(server.Handler, "desk", SimpleNamespace(of=lambda folder: None)):
            self.assertEqual(self.ask("GET", f"/api/rolls/state?strip={A}&of={self.PARTS}&frame=1")[0], 200)
        self.assertEqual(files(self.top), before)

    def test_a_strip_that_was_never_opened_is_waited_for(self):
        self.make("20261222-190000")
        said = rollstate.about(self.scans, {**self.doc(), "strips": [A, B, "20261222-190000"]}, server.Handler.desk, ["repair", "develop"], A)
        self.assertTrue(said["wait"])
        self.assertEqual(said["lines"]["repair"]["why"][-1], "Strip 3: still being opened")

    def test_a_strip_that_cannot_be_opened_is_said_so_and_not_waited_for(self):
        self.mark(A)
        for number, spoil in enumerate((lambda f: (f / "pass.raw").write_bytes(b"x" * 1000), lambda f: (f / "pass.raw").write_bytes(b"")), 1):
            name = f"20261222-19000{number}"
            self.make(name)
            spoil(self.scans / name)
            doc = {**self.doc(), "strips": [A, name, B]}
            self.assertTrue(rollstate.about(self.scans, doc, server.Handler.desk, ["repair"])["wait"])  # nobody has tried yet
            self.ask("POST", "/api/open", {"name": name, "beside": True})
            with mock.patch("traceback.print_exc"), mock.patch("sys.stderr"):
                scan = self.until(lambda name=name: self.held(name), lambda s: s.error or s.ready)
            self.assertTrue(scan.error and not scan.ready and not scan.dropped, (number, scan.error))
            self.assertEqual(scan.error, "the files of this scan may be damaged or not complete")  # and not what Python says of it
            before = files(self.scans)
            said = rollstate.about(self.scans, doc, server.Handler.desk, self.PARTS.split(","), A, 1)
            self.assertFalse(said["wait"])
            self.assertEqual({v["why"][-1] for v in said["lines"].values()}, {"Strip 2: could not be opened"})
            self.assertNotIn("all", {v["state"] for v in said["lines"].values()})
            self.assertEqual(said["lines"]["classic"]["text"], "Classic: 12 of 12 frames")
            self.assertNotIn(name, said["mould"])
            self.assertEqual(files(self.scans), before)

    def test_one_that_was_open_before_and_fails_now_keeps_its_frames_in_the_count(self):
        scan = self.held(B)
        with mock.patch.object(scan, "error", "OSError: gone"):
            said = rollstate.about(self.scans, self.doc(), server.Handler.desk, ["develop"], A)
            self.assertEqual((said["wait"], said["lines"]["classic"]["text"], said["lines"]["classic"]["why"]), (False, "Classic: 6 of 12 frames", ["Strip 2: could not be opened"]))
            with mock.patch.object(scan, "dropped", True):  # given up for a newer cut, which comes: no failure
                scan.error = "replaced by a newer cut"
                self.assertFalse(rollstate.refused(scan.dir, scan))
                said = rollstate.about(self.scans, self.doc(), SimpleNamespace(of=lambda f: scan if f == scan.dir else self.held(f.name)), ["repair"], A)
                self.assertNotIn("could not be opened", str(said))

    def test_one_that_is_being_opened_again_is_asked_for_again(self):
        """After Natural for the whole roll the files of a damaged strip say Natural too: "all 12 frames" must not stay there when it cannot be opened."""
        again = SimpleNamespace(ready=False, error=None, dropped=False)
        look = lambda: rollstate.about(self.scans, self.doc(), SimpleNamespace(of=lambda f: again if f.name == B else self.held(f.name)), ["develop"], A)  # noqa: E731
        self.assertTrue(look()["wait"])
        again.error = "OSError: gone"
        said = look()
        self.assertEqual((said["wait"], said["lines"]["classic"]["why"]), (False, ["Strip 2: could not be opened"]))

    def test_a_strip_with_a_link_in_its_folder_is_never_opened(self):
        with mock.patch.object(openscan, "link_inside", lambda folder: folder / "x" if folder.name == B else None):
            said = rollstate.about(self.scans, self.doc(), CLOSED, ["repair"], A)
        self.assertEqual((said["wait"], said["lines"]["repair"]["why"][-1]), (False, "Strip 2: could not be opened"))

    def test_the_record_written_while_it_is_looked_at(self):
        self.mark(A)
        m = dust.marks_of(self.held(A))
        look = rollstate.Look(self.held(A))
        self.assertFalse(m.lock.locked())
        m.data["frames"]["1"]["repair_failed"] = {"why": "x", "of": "y"}
        m.data["frames"]["5"] = {"marks": []}
        self.assertNotIn("repair_failed", look.entry(1))  # it is as it was at one moment
        self.assertNotIn("5", look.data["frames"])

        def changes(_):
            d = {1: 1}
            for k in d:
                d[k + 1] = 1
        with mock.patch.object(rollstate, "_repair", changes):
            status, said = self.ask("GET", f"/api/rolls/state?strip={A}&of=repair")
        self.assertEqual((status, said["wait"]), (200, True))
        with mock.patch.object(rollstate, "_repair", side_effect=RuntimeError("another fault")), self.assertRaises(RuntimeError):
            rollstate._of_marks(self.scans.resolve() / A, self.held(A), "repair")

    def test_a_strip_in_no_roll_and_nonsense(self):
        self.make("20261222-200000")
        self.assertEqual(self.ask("GET", "/api/rolls/state?strip=20261222-200000&of=repair"), (200, {"id": None}))
        self.assertEqual(self.ask("GET", f"/api/rolls/state?strip={A}&of=all")[0], 400)
        self.assertEqual(self.ask("GET", f"/api/rolls/state?strip={A}")[0], 400)

    def test_what_takes_long_is_worked_out_once_until_a_file_changes(self):
        self.mark(A)
        folder, scan = self.scans.resolve() / A, self.held(A)
        with mock.patch.object(rollstate, "_repair", side_effect=rollstate._repair) as worked:
            for _ in range(3):
                rollstate._of_marks(folder, scan, "repair")
            self.assertEqual(worked.call_count, 1)
            self.set(A, 1, brightness=2)
            self.until(lambda: json.loads((folder / "edit.json").read_text())["frames"].get("1", {}).get("brightness"), lambda b: b == 2)
            rollstate._of_marks(folder, scan, "repair")
            self.assertEqual(worked.call_count, 2)


@unittest.skipUnless(test_mould.mould.usable() and test_mould.irmarks.usable(3600, test_mould.made.WIDTH), "needs cv2")
class Mould(test_mould.InTheRepair):
    """Repair mould on a piece of film at 3600 dpi with threads; its tests are those of test_mould, here only those of the line."""

    def word(self):
        return rollstate._mould(rollstate.Look(self.scan))[0]

    def test_switched_on_off_and_not_touched(self):
        self.assertEqual(self.word(), "unread")
        with mock.patch.object(dust.Marks, "infrared_read", lambda m, n: True):
            self.assertEqual(self.word(), "new")
        self.put()
        self.assertEqual(self.word(), YES)
        self.put(on=False)
        self.assertEqual(self.word(), "off")

    def test_too_few_threads_whether_the_page_has_switched_it_off_since_or_not(self):
        self.put()
        with mock.patch.object(mouldwork, "few", lambda m, n: True):
            self.assertEqual(self.word(), "few")
            self.put(on=False)
            self.assertEqual(self.word(), rollstate.FEW_OFF)

    def test_where_it_cannot_be(self):
        with mock.patch.object(mouldwork, "able", lambda m: False):
            self.assertEqual(self.word(), "cannot")
            for name, value, why in (("dpi", 1800, "dpi"), ("film", "bw", "bw"), ("film", "positive", "positive")):
                with mock.patch.object(self.scan, name, value):
                    self.assertEqual(self.word(), why)
            with mock.patch.object(dust.Marks, "has_infrared", lambda m: False):
                self.assertEqual(self.word(), "none")

    def test_a_repair_from_before_the_switch_was_moved(self):
        self.put()
        self.m.repair(1)
        say = lambda: rollstate._repair(rollstate.Look(self.scan))  # noqa: E731
        self.assertEqual(say(), [YES])
        self.put(on=False)
        self.assertEqual(say(), ["mould"])
        self.put(strength=60)
        self.assertEqual(say(), ["mould"])
        self.put()
        self.assertEqual(say(), [YES])


for _name in [n for n in dir(test_mould.InTheRepair) if n.startswith("test_")]:  # run in test_mould.py
    setattr(Mould, _name, None)


PAGE = """
class El extends EventTarget { constructor(tag) { super(); Object.assign(this, { tag, kids: [], dataset: {}, hidden: false, className: "", textContent: "", id: "", parentNode: { after: (e) => after.push(e), previousElementSibling: { after: (e) => after.push(e) } } }); }
  append(...k) { this.kids.push(...k); } replaceChildren(...k) { this.kids = k; } after(e) { after.push(e); } setAttribute() {} get children() { return this.kids; }
  get classList() { return { contains: (c) => this.className.split(" ").includes(c), add: (c) => { this.className += ` ${c}`; }, remove: (c) => { this.className = this.className.split(" ").filter((x) => x !== c).join(" "); } }; } }
const after = [], ids = {}, asked = [], mates = [];
globalThis.document = { getElementById: (id) => (ids[id] ||= Object.assign(new El("div"), { id })), createElement: (t) => new El(t), body: new El("body"), querySelectorAll: () => mates };
globalThis.window = globalThis;
const heard = new EventTarget(); for (const f of ["addEventListener", "dispatchEvent"]) globalThis[f] = heard[f].bind(heard);
globalThis.MutationObserver = class { constructor(f) { this.f = f; } observe() { (globalThis.watching ||= []).push(this.f); } };
globalThis.CustomEvent ||= class extends Event { constructor(t, o) { super(t); this.detail = o?.detail; } };
let answer = {}, late = 0;
globalThis.fetch = async (u) => { asked.push(u); const a = answer; await new Promise((r) => setTimeout(r, late)); return { ok: true, json: async () => a }; };
const wait = (ms) => new Promise((r) => setTimeout(r, ms)), said = [];
const lines = () => Object.fromEntries(after.filter((l) => !l.hidden).map((l) => [l.id, [l.className, ...l.kids.map((k) => k.textContent)]]));
const line = (text, state = "all", ...why) => ({ text, state, why });
"""


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class Page(unittest.TestCase):
    """static/rollstate.js in node, with a page of dummies."""

    def run_page(self, before, does):
        with tempfile.TemporaryDirectory() as t:
            js = Path(t) / "page.mjs"
            js.write_text(PAGE + before + f"\nawait import({json.dumps((STATIC / 'rollstate.js').as_uri())});\n{does}\nconsole.log(JSON.stringify(said)); process.exit(0);", encoding="utf-8")
            r = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    EDIT = """globalThis.location = { pathname: "/" }; globalThis.optiscanMany = { active: true }; globalThis.optiscanShows = () => "s1";
        globalThis.debug = { state: { frame: 2, scan: { frames: [{ natural: true }, { natural: false }] } } }; document.getElementById("app").className = "tab-edit";"""
    DUST = """globalThis.location = { pathname: "/dust.html" }; globalThis.innerWidth = 900; globalThis.optiscanMany = { active: true }; globalThis.optiscanStrip = { id: "s1" };"""

    def test_the_lines_of_edit_and_the_develop_of_the_frame_shown(self):
        said = self.run_page(self.EDIT + 'answer = { lines: { natural: line("N", "some", "Strip 2: Classic"), classic: line("C", "none"), copy: line("S") } };', """
            await wait(40); said.push([...asked], lines());
            debug.state.frame = 1; dispatchEvent(new CustomEvent("optiscan:frame")); await wait(40); said.push(asked.length, lines()["state-develop"]);
            document.getElementById("develop-line").hidden = true; watching.at(-1)(); said.push("state-develop" in lines());""")
        self.assertEqual(said[0], ["/api/rolls/state?strip=s1&of=develop,colours,copy&frame=2"])
        self.assertEqual(said[1], {"state-develop": ["roll-state none", "C"], "state-copy": ["roll-state all", "S"]})  # colours: the roll has no start
        self.assertEqual(said[2:], [2, ["roll-state some", "N", "Strip 2: Classic"], False])

    def test_without_a_roll_nothing_is_asked_and_nothing_shown(self):
        for before in ("delete globalThis.optiscanMany;", "optiscanMany.active = false;"):
            said = self.run_page(self.EDIT + before, "await wait(40); dispatchEvent(new CustomEvent('optiscan:frame')); optiscanRollState.ask(0); await wait(40); said.push([...asked], lines(), document.body.className);")
            self.assertEqual(said, [[], {}, ""])

    def test_a_roll_that_goes_takes_its_lines_along(self):
        said = self.run_page(self.EDIT + 'answer = { lines: { copy: line("S") } };', "await wait(40); said.push(Object.keys(lines())); delete globalThis.optiscanMany; dispatchEvent(new Event('optiscan:row')); said.push(lines());")
        self.assertEqual(said, [["state-copy"], {}])

    def test_many_changes_together_are_asked_for_once_and_a_late_answer_does_not_count(self):
        said = self.run_page(self.EDIT + 'answer = { lines: { copy: line("first") } };', """
            await wait(40); for (let i = 0; i < 20; i++) optiscanRollState.ask(); said.push(document.body.className.includes("states-old")); await wait(300); said.push(asked.length, document.body.className.includes("states-old"));
            late = 60; answer = { lines: { copy: line("late") } }; optiscanRollState.ask(0); await wait(20); late = 0; answer = { lines: { copy: line("new") } }; optiscanRollState.ask(0); await wait(100); said.push(lines()["state-copy"][1]);""")
        self.assertEqual(said, [True, 2, False, "new"])

    def test_a_slider_that_is_dragged_asks_only_when_it_rests(self):
        said = self.run_page(self.EDIT + 'answer = { lines: {} };', """
            await wait(40); for (let i = 0; i < 12; i++) { dispatchEvent(new CustomEvent("optiscan:frame", { detail: { saved: true } })); await wait(30); } said.push(asked.length); await wait(300); said.push(asked.length);""")
        self.assertEqual(said, [1, 2])

    def test_the_export_window_asks_for_its_own_line(self):
        said = self.run_page(self.EDIT + 'document.getElementById("app").className = "tab-export"; answer = { lines: { export: line("Exported: all 4 frames") } };', """
            await wait(40); dispatchEvent(new Event("optiscan:exported")); await wait(40); said.push([...asked], lines());""")
        self.assertEqual(said, [["/api/rolls/state?strip=s1&of=export&frame=2"] * 2, {"state-export": ["roll-state all", "Exported: all 4 frames"]}])

    def test_dust_the_sign_on_the_pictures_of_every_strip(self):
        said = self.run_page(self.DUST + """const card = (strip, own) => Object.assign(new El("div"), { dataset: strip ? { strip, own } : {} });
            document.getElementById("cards").kids = [card(), card()]; mates.push(card("s2", "1"), card("s2", "2"));
            const signs = () => [...document.getElementById("cards").kids, ...mates].map((c) => "mould" in c.dataset);
            answer = { lines: { mould: line("On for 2 of 4 frames", "some", "Frames 1, 4: x"), repair: line("R") }, mould: { s1: [2], s2: [1] } };""", """
            await wait(40); said.push([...asked], lines(), signs());
            answer = { lines: { mould: line("Off for all 4 frames", "none") }, mould: { s1: [], s2: [] } }; optiscanRollState.ask(0); await wait(40); said.push(lines(), signs());
            answer = { lines: {}, mould: { s1: [1] } }; optiscanRollState.ask(0); await wait(40); optiscanMany.active = false; optiscanRollState.ask(); said.push(signs());""")
        self.assertEqual(said[0], ["/api/rolls/state?strip=s1&of=mould,repair"])
        self.assertEqual(said[1], {"state-mould": ["roll-state some", "On for 2 of 4 frames", "M", "Frames 1, 4: x"], "state-repair": ["roll-state all", "R"]})
        self.assertEqual(said[2:], [[False, True, True, False], {"state-mould": ["roll-state none", "Off for all 4 frames"]}, [False] * 4, [False] * 4])

    def test_dust_asks_nothing_while_it_is_not_shown(self):
        said = self.run_page(self.DUST + "innerWidth = 0; answer = { lines: {} };", "await wait(40); said.push(asked.length); innerWidth = 900; dispatchEvent(new Event('resize')); await wait(40); said.push(asked.length);")
        self.assertEqual(said, [0, 1])

    def test_a_strip_still_being_opened_is_asked_for_again(self):
        said = self.run_page(self.EDIT + 'globalThis.setTimeout = ((real) => (f, ms) => real(f, ms === 2000 ? 50 : ms))(setTimeout); answer = { wait: true, lines: { copy: line("x") } };', """
            await wait(30); answer = { wait: false, lines: { copy: line("y") } }; await wait(200); said.push(asked.length, lines()["state-copy"][1]);""")
        self.assertEqual(said, [2, "y"])


class Files(unittest.TestCase):
    """What the page's files say; the handling was tried in a browser."""

    def text(self, name):
        return (STATIC / name).read_text(encoding="utf-8")

    def test_the_lines_are_on_the_pages_and_told_of_what_changes(self):
        self.assertIn('src="rollstate.js"', self.text("dust.html"))
        self.assertIn("rollstate.js", self.text("index.html"))
        self.assertIn("optiscanRollState?.ask()", self.text("rollwork.js"))
        self.assertIn('"optiscan:exported"', self.text("export.js"))

    def test_the_question_of_copy_says_what_does_not_go_along(self):
        self.assertIn("Brightness, contrast and filters do not go to", self.text("rollcopy.js"))

    def test_the_button_for_the_whole_roll_counts_only_strips_it_turns(self):
        self.assertIn("filter((o) => o.turns && o.develop !== here.develop)", self.text("rollstart.js"))


if __name__ == "__main__":
    unittest.main()
