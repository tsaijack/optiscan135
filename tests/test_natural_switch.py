"""Natural beside Classic (app/rollstart.py, app/openscan.py): a strip goes from one to the other and back and nothing set in either is lost, the
page and the export show the same, and a strip nobody has put on Natural is what it was. Local addition (Film-scanner, 2026-12-26), not upstream."""

import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

import test_roll_start as bed  # it sets the path to app/
import jsonfile
import newscan
import openscan
import rolls
import rollstart
import scanner
import server
import sheets
import strips
from optiscan.picture import chain, chroma, colour, natural
from test_colour_noise import lab, words

A, B, C = bed.A, bed.B, bed.C
STRONG = ({}, {"contrast": 2.8, "saturation": 1.6}, {"contrast": 2.6, "cmy": [30, 0, 15], "brightness": 15}, {"contrast": 1.0, "cmy": [0, 25, 10], "brightness": -15, "auto_neutral": 100})
CLASSIC, NATURAL, OWN = rollstart.CLASSIC, rollstart.NATURAL, rollstart.OWN


def far(p, q):
    """How far two pictures of 16-bit words lie apart (Delta E, the mean)."""
    return float(np.sqrt(sum(np.square(x - y) for x, y in zip(lab(p), lab(q)))).mean())


def start(key, twin=True):
    """The start of a roll, with one for Natural measured from the same frames."""
    out = bed.start(key)
    if twin:
        numbers = {"pipeline": "natural", "base": [40000.0, 20000.0, 16000.0], "line": [0.86, 0.03, 1.19, 0.0], "cast": None, "slope": 1.0}
        out["twin"] = {"key": f"N{key}", "method": NATURAL, "version": natural.VERSION, "numbers": numbers}
    return out


class Files(bed.Files):
    """Strips that are not open."""

    def turn(self, name, to):
        return rollstart.turn(self.scans, [self.scans / name], to, self.now())

    def state(self, name):
        """Per frame: its start, its filters, brightness and contrast."""
        kept = json.loads((self.scans / name / "edit.json").read_text())["frames"]
        s = [chain.clean(kept.get(str(n))) for n in (1, 2, 3, 4)]
        return [(key, *(x[k] for k in ("cmy", "brightness", "contrast", "saturation"))) for key, x in zip(self.labels(name), s)]

    def set(self, name, n, **values):
        path = self.scans / name / "edit.json"
        frames = json.loads(path.read_text())["frames"]
        frames[str(n)] = dict(chain.clean({**frames.get(str(n), {}), **values}))
        self.edit(name, frames)

    def give(self, key, every=False, to=CLASSIC):
        rollstart.give(self.scans, self.now(), rollstart._facing(start(key), to), every, "measure")

    def test_there_and_back_with_every_filter(self):
        self.set("a", 1, brightness=7, contrast=2.2, saturation=1.3)
        classic = self.state("a")
        self.assertTrue(self.turn("a", NATURAL))
        fresh = [([0, 0, 0], 0, chain.CONTRAST)] * 4
        self.assertEqual([(s[1], s[2], s[3]) for s in self.state("a")], fresh)
        self.assertEqual(self.labels("a"), [OWN] * 4)
        self.assertEqual(self.state("a")[0][4], 1.3)  # the saturation belongs to both
        self.set("a", 1, cmy=[0, 5, 0], brightness=-4)
        self.set("a", 4, contrast=1.4)
        there = self.state("a")
        self.assertFalse(self.turn("a", NATURAL))
        for _ in range(2):
            self.turn("a", CLASSIC)
            self.assertEqual(self.state("a"), classic)
            self.turn("a", NATURAL)
            self.assertEqual(self.state("a"), there)

    def test_frames_on_the_start_of_the_roll_go_to_its_twin(self):
        self.give("K1")
        classic = self.state("a")
        self.assertEqual(self.labels("a"), ["", "K1", "", "K1"])
        self.turn("a", NATURAL)
        self.assertEqual(self.labels("a"), [OWN, "NK1", OWN, "NK1"])
        self.turn("a", CLASSIC)
        self.assertEqual(self.state("a"), classic)
        self.assertEqual(self.labels("b"), ["K1"] * 4)  # the other strip is not touched

    def test_a_start_from_before_there_were_two_comes_back_too(self):
        rollstart.give(self.scans, self.now(), start("K0", twin=False), True, "measure")
        rollstart.give(self.scans, self.now(), start("K1"), False, "measure")
        self.set("a", 2, cmy=[0, 0, 8])
        rollstart.use(self.scans, self.now(), "a", 2)
        self.set("a", 2, cmy=[0, 0, 9])
        before = self.state("a")
        self.turn("a", NATURAL)
        self.turn("a", CLASSIC)
        self.assertEqual(self.state("a"), before)

    def test_the_whole_roll_and_strips_that_come_later(self):
        self.give("K1", every=True)
        rollstart.turn(self.scans, rollstart._folders(self.scans, self.now()), NATURAL, self.now(), every=True)
        self.assertEqual((self.labels("a"), self.labels("b")), (["NK1"] * 4, ["NK1"] * 4))
        self.assertEqual((self.now()["start"]["key"], self.now()["start"]["twin"]["key"]), ("NK1", "K1"))
        said = rollstart.about(self.scans, self.now())
        self.assertEqual({s["develop"] for s in said["strips"].values()}, {NATURAL})
        self.assertEqual([s["other"] for s in said["strips"].values()], [[], []])
        rolls.move(self.scans, ["c"], self.roll)
        self.assertEqual(self.labels("c"), ["NK1"] * 4)

    def test_measured_and_roll_keep_the_develop(self):
        self.give("K1", every=True)
        self.turn("a", NATURAL)
        self.set("a", 1, cmy=[0, 3, 0])
        rollstart.leave(self.scans / "a")
        self.assertEqual((self.labels("a"), self.cmy("a", 1)), ([OWN] * 4, [0, 0, 0]))
        self.assertFalse(rollstart.leave(self.scans / "a"))
        rollstart.use(self.scans, self.now(), "a")
        self.assertEqual((self.labels("a"), self.cmy("a", 1)), (["NK1"] * 4, [0, 3, 0]))

    def test_the_undo_of_the_roll_still_works_after_a_turn(self):
        self.give("K1", every=True)
        self.give("K2", every=True)
        self.turn("a", NATURAL)
        self.set("a", 3, brightness=5)
        rollstart.undo(self.scans, self.now())
        self.assertEqual(self.labels("a"), ["NK1", "NK1", "NK2", "NK1"])  # frame 3 was corrected since
        self.assertEqual(self.labels("b"), ["K1"] * 4)
        self.turn("a", CLASSIC)
        self.assertEqual(self.labels("a"), ["K1"] * 4)  # in Classic nobody touched it

    def test_random_turns_and_corrections_keep_each_develop_to_itself(self):
        rng = np.random.default_rng(5)
        self.edit("a", {})
        self.give("K1", every=True)
        kept, at = {CLASSIC: {}, NATURAL: {}}, CLASSIC
        for step in range(60):
            if rng.integers(0, 2):
                n = int(rng.integers(1, 5))
                kept[at][n] = ([0.0, float(rng.integers(1, 9)), 0.0], float(rng.integers(-9, 9)), 1.0 + float(rng.integers(0, 9)) / 10)
                self.set("a", n, cmy=kept[at][n][0], brightness=kept[at][n][1], contrast=kept[at][n][2])
            if rng.integers(0, 2):
                at = NATURAL if at == CLASSIC else CLASSIC
                self.turn("a", at)
            self.assertEqual([s[1:4] for s in self.state("a")], [kept[at].get(n, ([0, 0, 0], 0, chain.CONTRAST)) for n in (1, 2, 3, 4)], step)

    def test_the_frames_keep_theirs_in_another_cut(self):
        self.set("a", 1, brightness=7)
        self.turn("a", NATURAL)
        doc = rollstart.renumbered(rollstart.read(self.scans / "a"), {1: 2, 2: 3, 3: 4})
        self.assertEqual(doc["tone"][CLASSIC]["2"]["brightness"], 7)
        self.assertEqual((doc["roll"], doc["left"]), (OWN, {"roll": "", "stay": {}}))
        self.give("K1")
        doc = rollstart.renumbered(rollstart.read(self.scans / "a"), {1: 2, 2: 3, 3: 4})
        self.assertEqual(doc["left"]["stay"], {"2": "", "4": ""})  # corrected in Classic
        self.assertEqual((set(doc["left"]["undo"]["after"]), set(doc["undo"]["after"])), ({"2", "3", "4"}, {"2", "3", "4"}))

    def test_a_stop_between_the_two_files_loses_nothing(self):
        self.set("a", 1, brightness=7)
        before = self.state("a")
        with mock.patch.object(rollstart, "_set", side_effect=OSError("the power went")), self.assertRaises(OSError):
            self.turn("a", NATURAL)
        rollstart.mend(self.scans / "a")
        self.assertEqual((self.labels("a"), self.state("a")[0][2]), ([OWN] * 4, 0))
        self.turn("a", CLASSIC)
        self.assertEqual(self.state("a"), before)

    def test_filters_put_by_as_the_program_wrote_them_before(self):
        rollstart._set(self.scans / "a", {}, {"1": [0, 5, 0]})
        self.assertEqual(self.cmy("a", 1), [0, 5, 0])


class Mixed(Files):
    """A roll whose strips are not all in the same develop (agy's review of 2026-12-26, section 2)."""

    def setUp(self):
        super().setUp()
        for name in ("a", "b", "c"):
            (self.scans / name / rollstart.LINE).write_text(json.dumps({"own": True}))  # as openscan.Scan.put_settings writes it at the first correction

    def line(self, name):
        return json.loads((self.scans / name / rollstart.LINE).read_text())

    def doc(self, name):
        return rollstart.read(self.scans / name)

    def measured(self, name, own=True):
        """The button Measured: server.film_line itself, on a strip that is as good as open; `own` False: Standard, which the page has no more."""
        def now(_=None):
            scan = openscan.Scan(self.scans / name, False)
            scan.ready = True
            return scan
        said = []
        page = SimpleNamespace(scan=now(), body=lambda: {"own": own}, recut=lambda scan: None, json=lambda *a: said.append(a))
        with mock.patch.object(server.Handler, "now", now), mock.patch.object(openscan.Scan, "settled", lambda scan: None), mock.patch.object(strips, "in_use", lambda scan: False):
            server.Handler.film_line(page, {})
        self.assertEqual((len(said), list(said[0][0])), (1, ["anew"]), said)

    def film(self, name, film):
        jsonfile.change(self.scans / name / "scan.json", film=film)

    def use(self, name):
        rollstart.use(self.scans, self.now(), name)

    def undo(self):
        rollstart.undo(self.scans, self.now())

    def test_roll_pressed_on_natural_leaves_the_filters_of_classic_and_its_own_alone(self):
        self.edit("a", {})
        (self.scans / "a" / rollstart.LINE).write_text(json.dumps({"own": False, "cmy": {"1": [5, 0, 0]}}))
        self.give("K1", every=True)
        self.set("a", 1, cmy=[10, 0, 0])
        self.measured("a")
        self.assertEqual((self.line("a")["own"], self.cmy("a", 1)), (True, [5, 0, 0]))
        self.turn("a", NATURAL)
        self.set("a", 1, cmy=[25, 0, 0], brightness=-8)
        before = self.state("a")
        self.use("a")
        self.assertEqual((self.line("a"), self.labels("a")), ({"own": False, "cmy": {"1": [5, 0, 0]}}, ["NK1"] * 4))
        self.assertEqual((self.state("a")[0][1:3], self.doc("a")["cmy"][OWN]), (([0, 0, 0], -8), {"1": [25, 0, 0]}))  # as with Classic: put by for Measured
        self.undo()
        self.assertEqual((self.line("a")["own"], self.state("a")), (True, before))
        self.turn("a", CLASSIC)
        self.assertEqual((self.labels("a"), self.cmy("a", 1)), ([""] * 4, [5, 0, 0]))
        self.use("a")
        self.assertEqual((self.labels("a"), self.cmy("a", 1), self.line("a")["own"]), (["K1"] * 4, [10, 0, 0], False))
        self.turn("a", NATURAL)
        self.measured("a")
        self.assertEqual(self.state("a"), before)

    def test_frames_chosen_again_change_no_develop(self):
        self.set("a", 1, cmy=[12, 0, 0], brightness=15, contrast=2.1)
        self.give("K1")
        self.turn("b", NATURAL)
        a = self.state("a")[0]
        self.give("K2", to=NATURAL)
        self.assertEqual((self.labels("a"), self.labels("b")), (["", "K2", "", "K2"], ["NK2"] * 4))
        self.assertEqual(self.state("a")[0], a)
        self.measured("a")
        self.assertEqual(self.state("a")[0], a)
        self.use("a")
        self.give("K3", every=True, to=CLASSIC)
        self.assertEqual((self.labels("a"), self.labels("b")), (["K3"] * 4, ["NK3"] * 4))

    def test_a_strip_the_start_has_no_twin_for_stays_as_it_is(self):
        self.give("K1", every=True)
        self.turn("a", NATURAL)
        a = self.doc("a"), self.state("a")
        rollstart.give(self.scans, self.now(), start("K2", twin=False), True, "measure")
        self.assertEqual(((self.doc("a"), self.state("a")), self.labels("b")), (a, ["K2"] * 4))
        with self.assertRaises(ValueError):
            self.use("a")
        self.undo()
        self.assertEqual(((self.doc("a"), self.state("a")), self.labels("b")), (a, ["K1"] * 4))

    def test_a_strip_that_joins_keeps_the_develop_it_was_worked_on_in(self):
        self.edit("c", {"1": {"cmy": [3, 0, 0]}})
        self.give("K1", every=True, to=NATURAL)
        rolls.move(self.scans, ["c"], self.roll)
        self.assertEqual(self.labels("c"), ["", "K1", "K1", "K1"])

    def test_what_roll_brings_back_survives_natural_in_a_roll_from_before(self):
        self.edit("a", {"1": {"cmy": [3, 0, 0]}})
        rollstart.give(self.scans, self.now(), start("Rold", twin=False), False, "measure")
        self.assertFalse(rollstart.follows(self.scans / "a", {"start": start("K9")}))
        self.measured("a")
        self.assertTrue(rollstart.follows(self.scans / "a", self.now()))
        had, state = self.doc("a"), self.state("a")
        self.assertEqual(had["back"], {"roll": "Rold", "stay": {"1": ""}, "own": True})
        for _ in range(2):
            self.turn("a", NATURAL)
            self.turn("a", CLASSIC)
            now = self.doc("a")
            self.assertEqual((now["back"], now["undo"], self.state("a")), (had["back"], had["undo"], state))
        self.use("a")
        self.assertEqual(self.labels("a"), ["", "Rold", "Rold", "Rold"])

    def test_the_undo_reaches_a_frame_that_only_natural_knows(self):
        self.edit("a", {})
        self.turn("a", NATURAL)
        self.set("a", 1, brightness=-6, contrast=2.2)
        self.turn("a", CLASSIC)
        self.edit("a", {})
        self.give("K1", every=True)
        self.turn("a", NATURAL)
        self.assertEqual(self.labels("a"), ["NK1"] * 4)
        self.undo()
        self.assertEqual((self.labels("a"), self.state("a")[0][2:4]), ([OWN] * 4, (-6, 2.2)))

    def test_each_develop_keeps_the_frames_corrected_in_it(self):
        self.edit("a", {})
        self.give("K1", every=True)
        self.set("a", 1, cmy=[7, 0, 0])
        self.turn("a", NATURAL)
        self.set("a", 2, cmy=[0, 7, 0])
        self.give("K2", to=NATURAL)
        self.assertEqual((self.labels("a"), self.cmy("a", 2)), (["NK2", "NK1", "NK2", "NK2"], [0, 7, 0]))
        self.turn("a", CLASSIC)
        self.assertEqual((self.labels("a"), self.cmy("a", 1)), (["K1", "K2", "K2", "K2"], [7, 0, 0]))
        self.undo()
        self.assertEqual((self.labels("a"), self.cmy("a", 1)), (["K1"] * 4, [7, 0, 0]))
        self.turn("a", NATURAL)
        self.assertEqual((self.labels("a"), self.cmy("a", 2)), (["NK1"] * 4, [0, 7, 0]))


    def test_a_new_scan_of_another_film_takes_the_classic_start_of_its_roll(self):
        """The station writes what the film is (app/filmkind.py)."""
        self.give("K1", every=True)
        for name, film in (("c", "bw"), ("d", "positive"), ("e", "colour")):
            (self.scans / name / "scan.json").write_text(json.dumps(newscan.said(film)))
            self.edit(name, {})
            with mock.patch.object(scanner, "SCANS", self.scans):
                rolls.move(self.scans, [name], self.roll)
        self.assertEqual((self.labels("c"), self.doc("d"), self.labels("e")), (["K1"] * 4, {}, ["NK1"] * 4))

    def test_a_new_strip_nobody_has_opened_yet_is_said_to_be_natural(self):
        """It came into the roll while another strip is worked on: the line in Edit counts the strips of the other develop."""
        (self.scans / "a" / "scan.json").write_text(json.dumps(newscan.said("colour")))
        with mock.patch.object(scanner, "SCANS", self.scans):
            said = rollstart.about(self.scans, self.now())["strips"]
        self.assertEqual((said["a"]["develop"], said["b"]["develop"]), (NATURAL, CLASSIC))
        self.assertEqual(self.doc("a"), {})  # and nothing was written for it

    # ---- the second look of agy: a black and white film, and what the other side is told ----
    def test_a_black_and_white_strip_of_the_roll_stays_as_it_is(self):
        self.edit("b", {})
        self.set("b", 1, brightness=18, contrast=2.4, cmy=[4, 0, 0])
        for film in ("bw", "positive"):
            self.film("b", film)
            before = self.state("b")
            rollstart.turn(self.scans, rollstart._folders(self.scans, self.now()), NATURAL, self.now(), every=True)
            self.assertEqual((self.labels("a"), self.state("b"), self.doc("b")), ([OWN] * 4, before, {}))
        self.assertFalse(self.turn("b", NATURAL))

    def test_a_black_and_white_strip_that_joins_a_roll_on_natural_stays_classic(self):
        self.give("K1", every=True, to=NATURAL)
        self.film("c", "bw")
        self.edit("c", {})
        rolls.move(self.scans, ["c"], self.roll)
        self.assertEqual(self.labels("c"), ["K1"] * 4)

    def test_a_film_called_black_and_white_for_a_while_keeps_every_filter(self):
        self.edit("a", {})
        (self.scans / "a" / rollstart.LINE).write_text(json.dumps({"own": False, "cmy": {"1": [5, 0, 0]}}))
        self.set("a", 1, cmy=[9, 0, 0], brightness=3)
        self.turn("a", NATURAL)
        self.set("a", 1, cmy=[25, 0, 0], brightness=-8)
        natural_, line = self.state("a"), self.line("a")
        self.film("a", "bw")
        self.measured("a")
        self.assertEqual((self.state("a"), self.line("a")), (natural_, line))
        self.set("a", 2, brightness=12, contrast=2.4)  # corrected as black and white
        self.film("a", "colour")
        self.assertEqual(self.state("a")[0], natural_[0])
        self.assertEqual(self.state("a")[1][2:4], (12, 2.4))  # it is what Natural has now: the two films share it, as with Classic
        self.turn("a", CLASSIC)
        self.assertEqual((self.state("a")[0][1:4], self.state("a")[1][2:4], self.line("a")), (([9, 0, 0], 3, chain.CONTRAST), (0, chain.CONTRAST), line))

    def test_the_filters_of_standard_come_back_when_roll_is_pressed_on_natural(self):
        self.edit("a", {"1": {"cmy": [7, 0, 0]}})
        (self.scans / "a" / rollstart.LINE).unlink()  # an old strip: a filter and no such file is Standard
        rollstart.give(self.scans, self.now(), start("Rold", twin=False), False, "measure")
        self.turn("a", NATURAL)
        self.turn("a", CLASSIC)
        self.measured("a")
        self.assertEqual((self.cmy("a", 1), self.line("a")), ([0, 0, 0], {"own": True, "cmy": {"1": [7, 0, 0]}}))
        self.turn("a", NATURAL)
        self.set("a", 2, cmy=[0, 3, 0])
        rolls._write(self.scans, self.now(), start={**start("Rold"), "twin": start("Rold")["twin"]})  # as `both` measures it
        self.use("a")
        self.assertEqual(self.cmy("a", 2), [0, 3, 0])
        self.turn("a", CLASSIC)
        self.assertEqual((self.labels("a"), self.cmy("a", 1), self.line("a")["own"]), (["", "Rold", "Rold", "Rold"], [7, 0, 0], False))

    def test_an_untouched_strip_that_joins_has_the_start_in_both_develops(self):
        self.edit("c", {})
        self.give("K1", every=True, to=NATURAL)
        rolls.move(self.scans, ["c"], self.roll)
        self.assertEqual((self.labels("c"), self.doc("c")["left"]["roll"]), (["NK1"] * 4, "K1"))
        self.turn("c", CLASSIC)
        self.assertEqual(self.labels("c"), ["K1"] * 4)

    def test_a_strip_that_comes_back_has_the_start_in_the_develop_that_lacks_it_too(self):
        self.edit("a", {})
        self.give("K1", every=True)
        self.turn("a", NATURAL)
        self.turn("a", CLASSIC)
        rollstart.give(self.scans, self.now(), start("K2", twin=False), True, "measure")  # Natural stays on NK1
        rolls.move(self.scans, ["a"], None)
        rolls._write(self.scans, self.now(), start=start("K2"))  # as `both` measures it
        rolls.move(self.scans, ["a"], self.roll)
        self.assertEqual((self.labels("a"), self.doc("a")["left"]["roll"]), (["K2"] * 4, "NK2"))
        before = self.state("a")
        self.undo()  # of the act it joined on: the side that took nothing by it, too
        self.turn("a", NATURAL)
        self.assertEqual((before[0][0], self.labels("a")), ("K2", ["NK1"] * 4))

    def test_follows_knows_the_start_by_both_its_keys_and_from_either_develop(self):
        self.edit("a", {})
        self.assertFalse(rollstart.follows(self.scans / "a", {"start": start("K1")}))
        self.give("K1", every=True)
        for to in (NATURAL, CLASSIC):
            self.turn("a", to)
            for which in (CLASSIC, NATURAL):
                self.assertTrue(rollstart.follows(self.scans / "a", {"start": rollstart._facing(start("K1"), which)}))
        self.assertFalse(rollstart.follows(self.scans / "a", {"start": start("K2")}))

    # ---- anything, in any order ----
    def all_of(self, name):
        """Everything a strip has, an edit.json without the values nobody set."""
        doc = self.doc(name)
        view = lambda of: {"roll": of.get("roll") or "", "stay": of.get("stay") or {}, "back": of.get("back"), "undo": of.get("undo")}  # noqa: E731
        return {**view(doc), "left": view(doc["left"]) if doc.get("left") else None, "cmy": doc.get("cmy") or {}, "tone": doc.get("tone") or {}, "line": {"cmy": {}, **self.line(name)}, "state": self.state(name)}

    def seen(self, name):
        """The same without what the next undo would do, which is used up by one."""
        said = self.all_of(name)
        return {**said, "undo": None, "left": said["left"] and {**said["left"], "undo": None}}

    def same_from_either_side(self, names, act, said):
        """`act` with the strips `names` in the develop they are in, and from the other one with a turn before and after it: the very same files."""
        def told():
            out = {s: json.loads(json.dumps(self.all_of(s))) for s in names}
            for of in out.values():
                for side in (of, of["left"]):
                    side["undo"] = side["undo"] and {**side["undo"], "act": ""}  # a time
            return out
        had, results = self.everything(), []
        for around in (False, True):
            at = {s: rollstart.developed(self.doc(s)) for s in names}
            for s in names if around else ():
                self.turn(s, CLASSIC if at[s] == NATURAL else NATURAL)
            act()
            for s in names if around else ():
                self.turn(s, at[s])
            results.append(told())
            for path in self.scans.rglob("*.json"):
                if (name := str(path.relative_to(self.scans))) not in had:
                    path.unlink()
                elif path.read_bytes() != had[name]:
                    path.write_bytes(had[name])
        self.assertEqual(self.everything(), had)
        self.assertEqual(*results, said)

    def test_anything_in_any_order_on_a_mixed_roll(self):
        for seed in (4, 15, 17, 271600, time.time_ns() % 10**6):  # four that found something once (the last of them a fault of this test: see "move" in wander), and a new one
            with self.subTest(seed=seed):
                print(f"mixed roll: seed {seed}", flush=True)
                self.wander(np.random.default_rng(seed), 70)

    def wander(self, rng, steps):
        names, some = ["a", "b", "c"], lambda *of: of[int(rng.integers(len(of)))]

        def new(name):
            (self.scans / name / rollstart.FILE).unlink(missing_ok=True)
            self.edit(name, {})
            self.film(name, "colour")
            (self.scans / name / rollstart.LINE).write_text(json.dumps({"own": some(True, False)}))
        rolls.move(self.scans, ["c"], None)
        for name in names:
            new(name)
        rolls._write(self.scans, self.now(), start=None, **{"start-undo": None})
        filters, tone, both, count = {}, {}, {}, 0  # what was set on each start, in each develop, and in both

        def check(said):
            for name in names:
                doc, own = self.doc(name), self.line(name)["own"]
                at = rollstart.developed(doc)
                self.assertEqual({rollstart.develops(doc, k) for k in self.labels(name)}, {at}, said)
                for n, (key, cmy, *rest) in enumerate(self.state(name), 1):
                    brightness, contrast = tone.get((name, n, at), (0, chain.CONTRAST))
                    self.assertEqual((cmy, *rest), (filters.get((name, n, key or own), [0, 0, 0]), brightness, contrast, both.get((name, n), 1)), (said, name, n, key))

        def colour(name):
            return json.loads((self.scans / name / "scan.json").read_text())["film"] == "colour"

        def there_and_back(name):
            at, had = rollstart.developed(self.doc(name)), self.all_of(name)
            if not colour(name):
                self.assertEqual([self.turn(name, to) for to in (NATURAL, CLASSIC)], [False, False])
                return self.assertEqual(self.all_of(name), had)
            for to in (NATURAL, CLASSIC) if at == CLASSIC else (CLASSIC, NATURAL):
                self.assertTrue(self.turn(name, to))
            now = self.all_of(name)
            self.assertEqual({**now, "left": None}, {**had, "left": None})
            if had["left"]:
                self.assertEqual(now["left"], had["left"])

        def correct(name):
            n, doc = int(rng.integers(1, 5)), self.doc(name)
            what, key = some("cmy", "tone", "both", "all"), rollstart.label(doc, n) or self.line(name)["own"]
            if what in ("cmy", "all"):
                filters[name, n, key] = [0, int(rng.integers(0, 30)), 0]
                self.set(name, n, cmy=filters[name, n, key])
            if what in ("tone", "all"):
                tone[name, n, rollstart.developed(doc)] = (int(rng.integers(-20, 20)), some(1.2, 1.8, 2.4))
                self.set(name, n, **dict(zip(("brightness", "contrast"), tone[name, n, rollstart.developed(doc)])))
            if what == "both":
                both[name, n] = some(1, 1.4)
                self.set(name, n, saturation=both[name, n])

        def act(what, name):
            """An act on the start of the roll; None when there is no such start."""
            nonlocal count
            develops = {s: rollstart.developed(self.doc(s)) for s in names}
            if what == "give":
                count += 1
                of = rollstart._facing(start(f"K{count}"), some(CLASSIC, NATURAL))
                if some(0, 0, 1):
                    del of["twin"]
                two_sided = [s for s in self.now()["strips"] if colour(s) and self.doc(s).get("left")]
                every = some(True, False)
                if "twin" in of:
                    self.same_from_either_side(two_sided, lambda: rollstart.give(self.scans, self.now(), of, every, "measure"), "give")
                rollstart.give(self.scans, self.now(), of, every, "measure")
            else:
                if (self.now()["start"] or {}).get("twin") and colour(name) and self.doc(name).get("left"):
                    self.same_from_either_side([name], lambda: self.use(name), "use")
                had = {s: self.all_of(s) for s in names}
                try:
                    self.use(name)
                except ValueError:
                    self.assertEqual({s: self.all_of(s) for s in names}, had)
                    return False
            self.assertEqual({s: rollstart.developed(self.doc(s)) for s in names}, develops)
            return True

        for step in range(steps):
            what, name = some("correct", "correct", "correct", "turn", "turn", "turn all", "give", "give", "use", "use", "measured", "undo", "move", "move", "film", "film"), some(*names)
            said = (step, what, name)
            others = {s: self.all_of(s) for s in names if s != name}
            of_roll = name in self.now()["strips"]
            if what == "correct":
                correct(name)
            elif what == "turn":
                there_and_back(name)
                self.turn(name, some(CLASSIC, NATURAL))
            elif what == "turn all":
                to, films = some(CLASSIC, NATURAL), {s: self.all_of(s) for s in names if not colour(s)}
                rollstart.turn(self.scans, rollstart._folders(self.scans, self.now()), to, self.now(), every=True)
                self.assertEqual({s: self.all_of(s) for s in films}, films)
                self.assertLessEqual({rollstart.developed(self.doc(s)) for s in self.now()["strips"] if colour(s)}, {to})
            elif what in ("give", "use") and (what == "give" or of_roll):
                had, start_, then = {s: self.seen(s) for s in names}, self.now()["start"], some("go on", "undo", "turn, undo")
                if act(what, name) and then != "go on":
                    check(said)
                    turned = [s for s in names if some(0, 1) and colour(s)] if then == "turn, undo" else []
                    at = {s: rollstart.developed(self.doc(s)) for s in turned}
                    for s in turned:
                        self.turn(s, CLASSIC if at[s] == NATURAL else NATURAL)
                    self.undo()
                    check((*said, then))
                    for s in turned:
                        self.turn(s, at[s])
                    for s in names:  # one turned for the first time has a "left" since
                        now = self.seen(s)
                        self.assertEqual({**now, "left": None}, {**had[s], "left": None}, (said, then, s))
                        if had[s]["left"]:
                            self.assertEqual(now["left"], had[s]["left"], (said, then, s))
                    self.assertEqual(self.now()["start"], start_)
            elif what == "measured":
                had, own = self.all_of(name), some(True, True, False)
                self.measured(name, own)
                self.assertEqual(self.line(name)["own"], had["line"]["own"] if rollstart.developed(self.doc(name)) == NATURAL else own)
                self.assertEqual(set(self.labels(name)), {OWN if rollstart.developed(self.doc(name)) == NATURAL else ""})
            elif what == "undo" and self.now().get("start-undo"):
                self.same_from_either_side([s for s in self.now()["strips"] if colour(s) and self.doc(s).get("left")], self.undo, "undo")
                self.undo()
            elif what == "film":
                had = self.all_of(name)
                self.film(name, some("colour", "colour", "bw", "positive"))
                self.assertEqual(self.all_of(name), had)
            elif what == "move" and name != "b" and of_roll:  # b stays: a roll is never empty
                had = self.all_of(name)
                rolls.move(self.scans, [name], None)
                self.assertEqual(self.all_of(name), had)
            elif what == "move" and name != "b":
                if some(0, 1):  # another strip, which nobody has seen yet
                    new(name)
                    for of in (filters, tone, both):
                        for key in [k for k in of if k[0] == name]:
                            del of[key]
                into, doc = self.now()["start"], self.doc(name)
                at = rollstart.developed(doc)
                to = self.now().get("develop") or into and rollstart.develops({"starts": {into["key"]: into}}, into["key"]) == NATURAL and NATURAL or at  # what was said for the whole roll
                worked = (doc.get("left") and not doc.get("with_roll") or any(side.get("stay") or side.get("back") for side in (doc, doc.get("left") or {})) or doc.get("cmy") or doc.get("tone")
                          or [s[1:] for s in self.state(name)] != [([0, 0, 0], 0, chain.CONTRAST, 1)] * 4)
                # one nobody worked on follows what was said for the roll, and turned back by hand it would not be the same: compared where it stays
                if (into or {}).get("twin") and colour(name) and doc.get("left") and (worked or to == at):
                    self.same_from_either_side([name], lambda: rolls.move(self.scans, [name], self.roll), "move")
                rolls.move(self.scans, [name], self.roll)
                doc = self.doc(name)
                self.assertEqual(rollstart.developed(doc), at if worked or not colour(name) else to, said)
                facing = into and rollstart._facing(into, to)
                if not worked and colour(name) and into and rollstart._fits(facing, to):
                    self.assertEqual(doc["roll"], facing["key"], said)
                    if doc.get("left") and into.get("twin"):
                        self.assertEqual(doc["left"]["roll"], facing["twin"]["key"], said)
            if what in ("correct", "turn", "use", "measured", "film", "move"):
                self.assertEqual({s: {**self.all_of(s), "undo": 0, "left": 0} for s in others}, {s: {**v, "undo": 0, "left": 0} for s, v in others.items()}, said)
            check(said)


for _name in [n for n in dir(Files) if n.startswith("test_") and n not in Mixed.__dict__]:
    setattr(Mixed, _name, None)


# the tests of the class it is made of are run in their own file
for _name in [n for n in dir(bed.Files) if n.startswith("test_") and n not in Files.__dict__]:
    setattr(Files, _name, None)


class Shown(bed.Shown):
    """Two strips open in the server."""

    def turn(self, name, to, **more):
        self.ready(name)
        code, said = self.ask("POST", f"/api/develop?scan={name}", {"develop": to, **more})
        self.assertEqual(code, 200, said)
        self.ready(name)
        return said["anew"]

    def test_there_and_back_and_nothing_of_it_in_a_strip_nobody_turned(self):
        plain = {name: self.pictures(name) for name in (A, B)}
        self.assertFalse(self.turn(A, CLASSIC))
        self.assertIsNone(self.kept(A, rollstart.FILE))
        self.assertTrue(self.turn(A, NATURAL))
        info, scan = self.ready(A), self.held(A)
        self.assertTrue(all(set(f["natural"]) == {"shift", "slope", "cast"} for f in info["frames"]))
        self.assertEqual(info["start"]["on"], "")  # its own: Measured
        there = self.pictures(A)
        self.assertTrue(all(x[0] != y[0] and x[5] != y[5] and x[6] != y[6] for x, y in zip(there, plain[A])))
        self.assertEqual(self.pictures(B), plain[B])
        self.assertIsNone(self.kept(B, rollstart.FILE))
        # closed, opened again, and with nothing in the cache: the same
        for clean in (False, True):
            server.Handler.scan, server.Handler.desk = None, bed.desk.Desk(lambda: server.Handler.scan)
            scan.kept.wait(20)
            if clean:
                bed.shutil.rmtree(self.scans / A / "app-cache")
            self.bring(A)
            again, was = self.pictures(A), {n: scan.level(n, 2) for n in scan.density}
            # smaller pictures of a pass just read may be off by the last bit of a float32 (the order of the sum); everything else is the same
            self.assertEqual([p[1:] for p in again], [p[1:] for p in there], clean)
            for n, d in was.items():
                np.testing.assert_allclose(self.held(A).level(n, 2), d, rtol=0, atol=5e-7)
            scan = self.held(A)
        self.bring(B)
        for to in (CLASSIC, NATURAL, CLASSIC):
            self.assertTrue(self.turn(A, to))
            self.assertEqual(strips.picture(self.scans.resolve() / A), self.held(A).strip_path())  # what the list of the Rolls page shows
        self.assertEqual(self.pictures(A), plain[A])

    def test_the_page_gets_what_the_export_writes(self):
        self.turn(A, NATURAL)
        scan = self.held(A)
        numbers, info = scan.numbers_of(1), self.ready(A)["frames"][0]
        body, said = scan.packed(1, scan.density[1])
        lo, hi = (float(v) for v in said["X-Span"].split(","))
        page = lo + np.frombuffer(body, "<u2").reshape(scan.density[1].shape) / 65535 * (hi - lo) - info["natural"]["shift"]
        np.testing.assert_allclose(page, scan.density[1], rtol=0, atol=6e-5)
        s = chain.clean({"cmy": [0, 6, 0], "brightness": 5, "auto_neutral": 80})
        np.testing.assert_array_equal(scan.render(1, scan.density[1], s), colour.to_srgb(natural.print_of(scan.density[1], numbers, numbers["frames"][0], s)))
        code, pixel = self.ask("GET", f"/api/frame/1/pixel?x=10.5&y=10.5&level=0&scan={A}&settings={json.dumps({'auto_neutral': 0}).replace(' ', '').replace('{', '%7B').replace('}', '%7D').replace(chr(34), '%22')}")
        self.assertEqual(code, 200)
        self.assertEqual(pixel["rgb"], chain.to_bytes(scan.render(1, scan.density[1][10:11, 10:11], {"auto_neutral": 0}))[0, 0].tolist())

    def test_the_close_view_and_the_export_agree_with_the_colour_noise_taken_out(self):
        with mock.patch.object(chroma, "RADIUS", chroma.RADIUS * 12):  # the made-up pass has 300 dpi, where there is nothing to do
            self.turn(A, NATURAL)
            scan = self.held(A)
            lo, hi = natural.SENT
            shift = scan.numbers_of(1)["frames"][0]["shift"]
            for s in STRONG:
                s = chain.clean({**s, "colour_noise": 60})
                plain = scan.with_pass(lambda _, data: openscan.develop.developed(data, scan.windows[0], scan.dpi, scan.mirror, scan.gains, scan.numbers_of(1), 1, s))  # noqa: B023
                file = chroma.smooth(plain.copy(), 60, openscan.develop.pitch_dpi(scan.dpi, scan.width))  # as Exports._last does it
                code, body = self.ask("GET", f"/api/frame/1/density?scan={A}&crop=0,0,1,1&noise=60")
                self.assertEqual(code, 200)
                sent = (lo + np.frombuffer(body, "<u2").reshape(plain.shape) / 65535 * (hi - lo) - shift).astype(np.float32)
                page = words(scan.render(1, sent, s))
                self.assertLess(far(page, file), 0.75 * far(plain, file), s)
            whole, quiet = scan.density[1], scan._quiet(1, 60.0)  # the picture that fits the window
            self.assertGreater(np.abs(whole - quiet).max(), 1e-3)
            light = [lab(words(scan.render(1, d, {})))[0] for d in (whole, quiet)]
            self.assertLess(np.abs(light[0] - light[1]).mean(), 0.1)

    def test_keys_know_of_auto_neutral_with_natural_alone(self):
        for to, same in ((CLASSIC, True), (NATURAL, False)):
            self.turn(A, to)
            scan = self.held(A)
            s = scan.look(scan.settings(1))
            key, sheet = scan.frame_key(1, s), sheets.key_of(scan, 1)
            scan.edits["1"] = {**s, "auto_neutral": 10.0}
            self.assertEqual((scan.frame_key(1, {**s, "auto_neutral": 10.0}) == key, sheets.key_of(scan, 1) == sheet), (same, same))
            del scan.edits["1"]

    def test_a_black_and_white_film_and_a_slide_take_neither(self):
        plain = self.pictures(A)
        self.turn(A, NATURAL)
        there = self.pictures(A)
        for film in ("bw", "positive"):
            self.assertEqual(self.ask("POST", f"/api/film?scan={A}", {"film": film})[1]["anew"], True)
            info = self.ready(A)
            self.assertFalse(any("natural" in f for f in info["frames"]))
            self.assertEqual(self.ask("POST", f"/api/develop?scan={A}", {"develop": NATURAL})[0], 400)
            if film == "bw":
                self.assertEqual([p[0] for p in self.pictures(A)], [p[0] for p in plain])
            self.ask("POST", f"/api/film?scan={A}", {"film": "colour"})
            self.assertEqual(self.pictures(A), there)

    def test_a_roll_measured_for_natural_and_the_plots(self):
        self.addCleanup(rollstart.samples.done)
        line = self.post("/line", frames=self.frames(), method=NATURAL)
        self.assertEqual((len(line["green"]), len(line["red"]), len(line["plain"]["blue"])), (33, 33, 33))
        for a in line["anchors"]:
            self.assertGreater(a["sure"], 0)
        self.turn(A, NATURAL)
        said = self.post(frames=self.frames(), method=NATURAL)
        self.assertEqual((said["start"]["called"], said["strips"][A]["develop"], said["strips"][B]["develop"]), ("Natural", NATURAL, CLASSIC))  # B keeps its own
        self.ready(A)
        self.turn(B, NATURAL)
        doc = json.loads((self.scans / "rolls" / f"{self.roll}.json").read_text())["start"]
        self.assertEqual((doc["method"], doc["twin"]["method"]), (NATURAL, "measured"))
        self.assertEqual(self.ready(A)["start"]["on"], doc["key"])
        self.turn(A, CLASSIC)
        self.assertEqual(self.ready(A)["start"]["on"], doc["twin"]["key"])
        self.assertTrue(self.turn(A, CLASSIC, roll=True))  # the other strip
        self.assertEqual(self.ready(B)["start"]["on"], doc["twin"]["key"])

    def test_a_roll_from_before_is_measured_once_more(self):
        with mock.patch.object(rollstart, "measure", side_effect=lambda *a, twin=False, **k: MEASURE(*a, **k)):
            self.post(frames=self.frames())
        self.assertNotIn("twin", json.loads((self.scans / "rolls" / f"{self.roll}.json").read_text())["start"])
        self.turn(A, NATURAL)
        self.assertTrue(self.ready(A)["start"]["on"])
        self.assertIn("twin", json.loads((self.scans / "rolls" / f"{self.roll}.json").read_text())["start"])

    def test_a_roll_natural_cannot_measure_still_has_its_start(self):
        no = mock.Mock(side_effect=ValueError("no picture"))
        with mock.patch.object(natural, "measure_roll", no), mock.patch.dict(rollstart.METHODS, {NATURAL: rollstart.METHODS[NATURAL]._replace(measure=no)}):
            said = self.post(frames=self.frames())
            self.assertEqual(said["start"]["called"], "Measured")
            self.turn(A, NATURAL)
            self.assertFalse(any("natural" in f for f in self.ready(A)["frames"]))  # not measured: it is shown as Classic
        server.Handler.scan, server.Handler.desk = None, bed.desk.Desk(lambda: server.Handler.scan)
        self.assertTrue(all("natural" in f for f in self.bring(A)["frames"]))  # asked again when it is opened the next time

    def test_another_cut_measures_the_strip_anew(self):
        self.turn(A, NATURAL)
        before = self.kept(A, rollstart.FILE)["starts"][OWN]
        windows = self.ask("GET", f"/api/cut?scan={A}")[1]["windows"]
        self.assertEqual(self.ask("POST", f"/api/cut?scan={A}", {"windows": windows[:2]})[0], 200)
        info = self.ready(A)
        self.assertEqual((len(info["frames"]), all("natural" in f for f in info["frames"])), (2, True))
        self.assertNotEqual(self.kept(A, rollstart.FILE)["starts"][OWN]["of"], before["of"])

    def test_what_a_new_scan_starts_with_is_one_constant(self):
        self.assertEqual(rollstart.NEW_DEVELOP, NATURAL)
        new = newscan.said("colour")
        self.assertEqual(new["develop"], NATURAL)
        self.assertNotIn("develop", newscan.said("colour", self.scans / A))  # frames added to a scan of before
        with mock.patch.object(rollstart, "NEW_DEVELOP", CLASSIC):
            self.assertNotIn("develop", newscan.said("colour"))
        self.make(C)
        path = self.scans / C / "scan.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **new}))
        info = self.bring(C)
        self.assertTrue(all("natural" in f for f in info["frames"]))
        self.assertEqual(newscan.said("colour", self.scans / C)["develop"], NATURAL)


for _name in [n for n in dir(bed.Shown) if n.startswith("test_") and n not in Shown.__dict__]:
    setattr(Shown, _name, None)
MEASURE = rollstart.measure


class Plot(unittest.TestCase):
    def test_the_frames_left_out_are_named_and_the_points_lie_on_the_line(self):
        head = {"base": [40000.0, 20000.0, 16000.0], "line": [0.86, 0.03, 1.19, 0.0], "cast": {"red": [0.01, 0.03, 0.0], "blue": [-0.02, 0.05, 0.0], "from": 0.2, "to": 0.9}, "left_out": [1],
                "anchors": [{"green": g, "red": 0.01 + 0.03 * g, "blue": -0.02 + 0.05 * g, "sure": 0.9} for g in (0.2, 0.5, 0.9)]}
        said = rollstart.grey_line(head, [["a", 1], ["a", 2], ["b", 1]])
        self.assertEqual(said["left_out"], [["a", 2]])
        for a in said["anchors"]:
            for name in ("red", "blue"):
                self.assertAlmostEqual(a[name], float(np.interp(a["green"], said["green"], said[name])), delta=0.02)


class Noise(unittest.TestCase):
    def test_the_density_for_the_page_shows_what_the_file_has(self):
        """As tests/test_colour_noise.py has it for Classic."""
        rng = np.random.default_rng(4)
        g = np.empty((180, 240, 3), np.float32)
        g[:] = np.linspace(0.1, 1.0, 240)[None, :, None] + np.array([0.02, 0.0, -0.03])
        g[60:120, 100:160] += np.array([0.10, -0.04, -0.06], np.float32)
        g += rng.normal(0, 0.02, g.shape).astype(np.float32)
        roll = {"cast": {"red": [0.01, 0.03, 0.0], "blue": [-0.02, 0.05, 0.0], "from": 0.0, "to": 1.0}}
        for frame in ({"shift": -0.5, "slope": 1.0}, {"shift": -0.5, "slope": 1.8}):
            for s in ({}, {"contrast": 1.4, "brightness": -10, "cmy": [0, 8, 4], "auto_neutral": 0}):
                shown = lambda v: words(colour.to_srgb(natural.print_of(v, roll, frame, s)))  # noqa: B023,E731
                plain, page = shown(g), shown(chroma.film(g, 60, 3600, roll, frame))
                file = chroma.smooth(plain.copy(), 60, 3600)
                self.assertLess(far(page, file), 0.3 * far(plain, file))
        self.assertIs(chroma.film(g, 0, 3600, roll, frame), g)

    def test_no_colour_gets_lighter_or_darker(self):
        """In the file: also a dark blue, whose three densities lie on quite different parts of the curve and outside sRGB."""
        rng = np.random.default_rng(1)
        roll = {"cast": None}
        for name, d in (("skin", (0.9, 0.85, 0.75)), ("grey", (0.6, 0.6, 0.6)), ("dark blue", (0.18, 0.30, 0.85)), ("dark red", (0.8, 0.25, 0.2))):
            g = (np.array(d) + rng.normal(0, 0.05, (150, 200, 3))).astype(np.float32)
            for slope in (1.0, 2.0):
                frame = {"shift": -0.9, "slope": slope}
                was, now = (lab(words(colour.to_srgb(natural.print_of(v, roll, frame, {}))))[0] for v in (g, chroma.film(g, 60, 3600, roll, frame)))
                self.assertLess(np.abs(now - was).mean(), 0.05, (name, slope))
                self.assertLess(np.percentile(np.abs(now - was), 99), 0.5, (name, slope))

    def test_the_lights_are_not_cut_off_and_strong_settings_agree_too(self):
        """The density of Natural goes well above 1, where that of Classic ends (chroma.density)."""
        rng = np.random.default_rng(4)
        g = np.empty((180, 240, 3), np.float32)
        g[:] = np.linspace(0.1, 2.0, 240)[None, :, None] + np.array([0.02, 0.0, -0.03])
        g[60:120, 100:160] += np.array([0.10, -0.04, -0.06], np.float32)
        g += rng.normal(0, 0.02, g.shape).astype(np.float32)
        roll = {"cast": {"red": [0.01, 0.03, 0.0], "blue": [-0.02, 0.05, 0.0], "from": 0.0, "to": 1.0}}
        for frame in ({"shift": -1.0, "slope": 1.0}, {"shift": -1.0, "slope": 1.8}):
            q = chroma.film(g, 60, 3600, roll, frame)
            self.assertGreater(q.max(), 1.9)
            for s in STRONG:
                shown = lambda v: words(colour.to_srgb(natural.print_of(v, roll, frame, s)))  # noqa: B023,E731
                plain, page = shown(g), shown(q)
                file = chroma.smooth(plain.copy(), 60, 3600)
                self.assertLess(far(page, file), 0.4 * far(plain, file), (frame, s))
                self.assertLess(far(page[:, 180:], file[:, 180:]), 1.5, (frame, s))  # the lights by themselves


if __name__ == "__main__":
    unittest.main()
