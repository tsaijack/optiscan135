"""What a roll keeps for its strips (app/rollkeeps.py; docs/roll-remembers.md): Natural or Classic and Repair mould are written by a press on a control for
the whole roll alone, the strips and frames that come follow, and what a person set in a frame is never changed by it. At the end random presses, with
strips that join and leave and a reading, a repair or an export beside them. Local addition (Film-scanner, 2026-12-27), not upstream."""

import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

import test_natural_switch as switch  # it sets the path to app/
import test_roll_state as state
import dust
import jsonfile
import mouldwork
import newscan
import rollkeeps
import rolls
import rollstart
import rollwork
import scanner
import strips
from optiscan.picture import chain

A, B = state.A, state.B
CLASSIC, NATURAL, OWN = rollstart.CLASSIC, rollstart.NATURAL, rollstart.OWN
FOUND = {"kind": "dust", "r": 5, "points": [[70.5, 210.5]], "infrared": True}


class Develop(switch.Files):
    """Natural or Classic, on the files alone: strips a, b in the roll, c, d, e in none."""

    def setUp(self):
        super().setUp()
        self.edit("a", {})
        for name in "abcde":
            (self.scans / name / rollstart.LINE).write_text(json.dumps({"own": True}))
        p = mock.patch.object(scanner, "SCANS", self.scans)
        p.start()
        self.addCleanup(p.stop)

    def whole(self, to):
        """The button for the whole roll."""
        return rollstart.turn(self.scans, rollstart._folders(self.scans, self.now()), to, self.now(), every=True)

    def fresh(self, *names):
        """Scans just made: Natural, as every new one."""
        for name in names:
            (self.scans / name / "scan.json").write_text(json.dumps({**newscan.said(), "film": "colour"}))
            self.edit(name, {})

    def develops(self, *names):
        return [rollstart.developed(rollstart.read(self.scans / n) or rollstart.first(self.scans / n)) for n in names]

    def join(self, *names):
        rolls.move(self.scans, list(names), self.roll)

    def test_one_strip_or_a_look_writes_nothing_on_the_roll(self):
        before = self.file(self.roll).read_bytes()
        rollstart.turn(self.scans, [self.scans / "a"], NATURAL, self.now())
        rollstart.about(self.scans, self.now())
        rolls._told(self.scans)
        self.assertEqual(self.file(self.roll).read_bytes(), before)
        self.assertIsNone(rollkeeps.develop(self.now()))

    def test_what_was_said_for_the_roll_is_for_the_strips_that_come(self):
        self.fresh("c", "d")
        self.whole(CLASSIC)  # they are in it already: said all the same
        self.assertEqual(self.now()["develop"], CLASSIC)
        self.join("c")
        self.assertEqual(self.develops("a", "b", "c"), [CLASSIC] * 3)
        self.whole(NATURAL)
        self.join("d")
        self.assertEqual(self.develops("a", "b", "c", "d"), [NATURAL] * 4)
        self.whole(CLASSIC)
        self.join("e")
        self.assertEqual(self.develops(*"abcde"), [CLASSIC] * 5)

    def test_with_a_start_they_have_its_colours_too(self):
        self.give("K1", every=True)
        self.fresh("c")
        self.whole(CLASSIC)
        self.join("c")
        self.assertEqual(self.labels("c"), ["K1"] * 4)
        self.whole(NATURAL)
        self.join("d")
        self.assertEqual((self.labels("c"), self.labels("d")), (["NK1"] * 4, ["NK1"] * 4))

    def test_nothing_said_a_strip_keeps_the_develop_it_came_with(self):
        self.give("K1", every=True)
        self.fresh("c")
        self.join("c", "d")
        self.assertEqual(self.develops("a", "b", "c", "d"), [CLASSIC, CLASSIC, NATURAL, CLASSIC])
        self.assertEqual(sorted(set(self.now()) & {"develop", "mould"}), [])

    def test_a_strip_somebody_worked_on_keeps_its_own(self):
        self.whole(NATURAL)
        self.edit("c", {"2": {"brightness": 4}})
        self.edit("d", {"2": {"rotation": 90}})  # turned upright: nobody chose colours by that
        rollstart.turn(self.scans, [self.scans / "e"], NATURAL, None)
        rollstart.turn(self.scans, [self.scans / "e"], CLASSIC, None)  # by hand there and back
        was = self.state("c")
        self.join("c", "d", "e")
        self.assertEqual((self.develops("c", "d", "e"), self.state("c")), ([CLASSIC, NATURAL, CLASSIC], was))

    def test_a_strip_goes_with_every_roll_it_comes_into_till_somebody_works_on_it(self):
        self.edit("c", {})
        self.whole(NATURAL)
        other = rolls.new(self.scans, "S", ["d"])
        rollstart.turn(self.scans, [self.scans / "d"], CLASSIC, next(r for r in rolls.listed(self.scans) if r["id"] == other), every=True)
        for roll, to in ((self.roll, NATURAL), (other, CLASSIC), (self.roll, NATURAL)):
            rolls.move(self.scans, ["c"], roll)
            self.assertEqual(self.develops("c"), [to])
        self.set("c", 1, brightness=3)
        rolls.move(self.scans, ["c"], other)
        self.assertEqual((self.develops("c"), self.state("c")[0][2]), ([NATURAL], 3))

    def test_a_strip_tried_by_itself_before_the_press_for_the_roll_goes_with_it_like_the_others(self):
        self.fresh("c", "d", "e")
        self.join("c", "d", "e")
        rollstart.turn(self.scans, [self.scans / "c"], CLASSIC, self.now())
        self.set("e", 2, brightness=3)
        rollstart.turn(self.scans, [self.scans / "e"], CLASSIC, self.now())
        before = {n: self.state(n) for n in "ce"}
        self.whole(CLASSIC)
        self.assertEqual((self.develops("c", "d", "e"), {n: self.state(n) for n in "ce"}), ([CLASSIC] * 3, before))
        other = rolls.new(self.scans, "N")
        rolls.note(self.scans, other, develop=NATURAL)
        rolls.move(self.scans, ["c", "d", "e"], other)
        self.assertEqual(self.develops("c", "d", "e"), [NATURAL, NATURAL, CLASSIC])  # a frame of e was corrected
        rollstart.turn(self.scans, [self.scans / "c"], CLASSIC, None)  # by hand after it: its own again
        rolls.move(self.scans, ["c"], None)
        rolls.move(self.scans, ["c"], other)
        self.assertEqual(self.develops("c"), [CLASSIC])

    def test_a_roll_of_one_strip_can_say_it(self):
        self.roll = rolls.new(self.scans, "One", ["d"])
        self.assertTrue(self.whole(NATURAL))
        self.join("e")
        self.assertEqual(self.develops("d", "e"), [NATURAL] * 2)

    def test_black_and_white_and_slides_do_not_go_with_it(self):
        self.whole(NATURAL)
        for name, film in (("c", "bw"), ("d", "positive")):
            jsonfile.change(self.scans / name / "scan.json", film=film)
        before = {n: (self.scans / n / rollstart.FILE).exists() for n in "cd"}
        self.join("c", "d")
        self.assertEqual((self.develops("c", "d"), before), ([CLASSIC] * 2, {n: (self.scans / n / rollstart.FILE).exists() for n in "cd"}))

    def test_a_strip_that_joins_while_a_press_waits_is_not_lost(self):
        """The press asks the open strips first, which can take a minute; the roll it read before that is not the roll any more."""
        real = rollstart._ready

        def waits(folders):
            if "c" not in self.now()["strips"] and folders:
                thread = threading.Thread(target=rolls.move, args=(self.scans, ["c"], self.roll))
                thread.start()
                until = time.time() + 20
                while "c" not in self.now()["strips"] and time.time() < until:
                    time.sleep(0.01)
                self.addCleanup(thread.join, 20)
            real(folders)
        for press in (lambda: self.whole(NATURAL), lambda: self.give("K1", every=True), lambda: rollstart.undo(self.scans, self.now()), lambda: self.give("K1", every=True) or rollstart.use(self.scans, self.now(), "a")):
            rolls.move(self.scans, ["c"], None)
            with mock.patch.object(rollstart, "_ready", waits):
                press()
            self.assertEqual(self.now()["strips"], ["a", "b", "c"])

    def test_a_strip_at_work_follows_when_that_has_ended_unless_somebody_changed_it(self):
        self.whole(NATURAL)
        busy, real = {"c", "d"}, rollstart._ready

        def ready(folders):
            if any(f.name in busy for f in folders):
                raise rollstart.Busy("at work")
            real(folders)
        with mock.patch.object(rollstart, "_ready", ready), mock.patch.object(rollstart, "WAITS", 0.05):
            self.join("c", "d")
            self.assertEqual(self.develops("c", "d"), [CLASSIC] * 2)
            rollstart.atomic.write(self.scans / "d" / rollstart.FILE, json.dumps({"version": 1, "roll": "", "stay": {}, "starts": {}, "cmy": {}}))
            busy.clear()
            until = time.time() + 10
            while self.develops("c") == [CLASSIC] and time.time() < until:
                time.sleep(0.02)
            time.sleep(0.3)
        self.assertEqual(self.develops("c", "d"), [NATURAL, CLASSIC])

    def late(self, *names):
        """These strips join while they are at work, and the program is closed before that has ended; what the file of the roll says of them then."""
        with mock.patch.object(rollstart, "_ready", side_effect=rollstart.Busy("at work")), mock.patch.object(rollstart.threading, "Timer") as timer:
            self.join(*names)
        self.assertTrue(timer.called)
        return self.now()["late"]

    def test_a_strip_at_work_follows_after_the_program_was_closed_too(self):
        self.whole(NATURAL)
        self.assertEqual(sorted(self.late("c", "d", "e")), ["c", "d", "e"])
        rollstart.atomic.write(self.scans / "d" / rollstart.FILE, json.dumps({"version": 1, "roll": "", "stay": {}, "starts": {}, "cmy": {}}))  # by hand meanwhile
        rolls.move(self.scans, ["e"], None)
        rollstart.late(self.scans)
        self.assertEqual((self.develops("c", "d", "e"), self.now()["late"]), ([NATURAL, CLASSIC, CLASSIC], {}))
        before = self.file(self.roll).read_bytes()
        rollstart.late(self.scans)
        self.assertEqual(self.file(self.roll).read_bytes(), before)

    def test_one_that_follows_when_its_work_has_ended_waits_no_more(self):
        self.whole(NATURAL)
        self.late("c")
        rollstart.joined(self.scans, self.roll, ["d"])  # another one says nothing of it
        self.assertEqual(sorted(self.now()["late"]), ["c"])
        rollstart.joined(self.scans, self.roll, ["c"], {"of": self.now()["late"], "until": 0})
        self.assertEqual((self.develops("c"), self.now()["late"]), ([NATURAL], {}))

    def test_the_program_asks_for_them_when_it_begins(self):
        import server
        with mock.patch.object(rollstart, "late") as late, mock.patch.object(server, "Server"), mock.patch.object(server, "look_after_memory"), mock.patch.object(server.desktop, "full_speed"), \
                mock.patch.object(server.desktop, "no_nap"), mock.patch.object(server.Handler, "station", None, create=True):
            server.editor(SimpleNamespace())
        late.assert_called_once_with(self.scans)

    def test_what_scan_says_new_strips_start_with(self):
        says = lambda: rollkeeps.begins(self.scans, self.now())  # noqa: E731
        self.assertEqual(says(), "They start with: Natural")
        self.give("K1", every=True)
        self.assertEqual(says(), "They start with: Natural · roll colours")
        self.whole(CLASSIC)
        rolls.note(self.scans, self.roll, mould=True)
        self.assertEqual(says(), "They start with: Classic · roll colours · Repair mould")
        jsonfile.change(self.scans / scanner.PREFS_FILE, infrared=False)  # nothing to find the threads in
        self.assertEqual(says(), "They start with: Classic · roll colours")
        jsonfile.change(self.scans / scanner.PREFS_FILE, infrared=True)
        rolls.note(self.scans, self.roll, start=switch.start("K2", twin=False), mould=False, develop=NATURAL)
        self.assertEqual(says(), "They start with: Natural")  # the start is of Classic alone: a new strip does not have it
        for film, said in (("bw", "They start with: roll colours"), ("positive", "")):
            jsonfile.change(self.scans / scanner.PREFS_FILE, film=film)
            self.assertEqual(says(), said)

    def test_the_page_asks_again_when_the_film_or_the_mould_of_the_roll_was_chosen(self):
        text = {n: (state.STATIC / n).read_text(encoding="utf-8") for n in ("main.js", "mould.js", "rolls.js", "settings.js")}
        self.assertIn('setPref("infrared", on).then(() => window.dispatchEvent(new Event("optiscan:rolls")))', text["settings.js"])
        self.assertIn('setPref("film", film).then(() => window.dispatchEvent(new Event("optiscan:rolls")))', text["main.js"])
        self.assertIn("parent.dispatchEvent(new Event('optiscan:rolls'))", text["mould.js"])
        self.assertIn('window.addEventListener("optiscan:rolls", () => load());', text["rolls.js"])

    def test_nonsense_in_the_file_is_as_nothing_said(self):
        rolls.note(self.scans, self.roll, develop="sepia", mould="yes")
        self.assertEqual((rollkeeps.develop(self.now()), rollkeeps.mould(self.now()), rollkeeps.begins(self.scans, self.now())), (None, None, "They start with: Natural"))


class Open(state.Roll):
    """Two strips of a roll open in the editor, over HTTP, with an infrared picture; what it shows is given here. The threads are few, so a
    repair is the ordinary one."""

    def setUp(self):
        super().setUp()
        for target, name, value in ((mouldwork, "able", lambda m: not m.scan.bw and not m.scan.positive and m.has_infrared()), (mouldwork, "few", lambda m, n: False), (rollstart, "WAITS", 0.05),
                                    (dust.Marks, "infrared_found", lambda m, n, s=None: [dict(FOUND)]), (dust, "MODEL", state.STATIC / "dust.html"), (dust.Marks, "infrared_map", self.map)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def map(m):
        return np.zeros((1, 1), "<u2")

    def said(self):
        return {k: v for k, v in self.doc().items() if k in ("develop", "mould")}

    def entry(self, name, n):
        return dust.marks_of(self.held(name)).entry(n)

    def on(self, name):
        return [n for n in range(1, 7) if mouldwork.setting(dust.marks_of(self.held(name)), n)["on"]]

    def read(self, name, *frames):
        for n in frames:
            dust.marks_of(self.held(name)).infrared_once(n)

    def switch(self, on, strip=A):
        return self.post("/api/rolls/mould", {"strip": strip, "on": on})

    def by_hand(self, name, n, on, strength=100):
        self.assertEqual(self.ask("PUT", f"/api/dust/marks/{n}?scan={name}", {"marks": [], "checked": [], "read": True, "mould": {"on": on, "strength": strength}, "spared": [], "mould_set": True})[0], 200)


class Mould(Open):
    def test_for_the_whole_roll_and_for_the_frames_read_later(self):
        self.read(A, 1, 2, 3)
        self.by_hand(A, 3, False, 80)
        self.assertEqual(self.said(), {})
        self.assertEqual(self.switch(True), {"frames": 2, "later": 9, "not": 0, "wrong": []})
        self.assertEqual((self.said(), self.on(A), self.on(B)), ({"mould": True}, [1, 2], []))
        self.read(A, 4)
        self.read(B, 5)
        self.assertEqual((self.on(A), self.on(B)), ([1, 2, 4], [5]))
        self.assertEqual(self.switch(False), {"frames": 4, "later": 0, "not": 0, "wrong": []})
        self.read(A, 5)
        self.assertEqual((self.said(), self.on(A), self.on(B)), ({"mould": False}, [], []))
        self.assertEqual(self.entry(A, 3)["mould"], {"on": False, "strength": 80})
        self.assertEqual((self.switch(True)["frames"], self.on(A)), (5, [1, 2, 4, 5]))

    def test_a_frame_or_one_strip_says_nothing_for_the_roll(self):
        self.read(A, 1, 2)
        before = (self.scans / "rolls" / f"{self.roll}.json").read_bytes()
        self.by_hand(A, 1, True)
        self.ask("POST", f"/api/dust/mould-all/1?scan={A}", {"on": True, "every": True})
        self.state("mould,repair,develop")
        self.read(B, 1)
        self.assertEqual((self.on(B), (self.scans / "rolls" / f"{self.roll}.json").read_bytes()), ([], before))

    def test_the_page_that_sends_along_what_it_had_does_not_switch_it_back(self):
        self.read(A, 1)
        old = {"marks": [], "checked": [], "read": True, "mould": {"on": False, "strength": 100}, "spared": [], "mould_set": False}  # opened before the press
        self.switch(True)
        self.assertEqual(self.ask("PUT", f"/api/dust/marks/1?scan={A}", old)[0], 200)
        self.assertEqual(self.on(A), [1])
        self.by_hand(A, 1, True, 60)  # the strength alone: the switch is still the roll's
        self.switch(False)
        self.switch(True)
        self.assertEqual((self.on(A), self.entry(A, 1)["mould"]["strength"]), ([1], 60))
        self.by_hand(A, 1, False, 60)
        self.switch(True)
        self.assertEqual(self.on(A), [])

    def test_a_strip_follows_the_roll_it_comes_into(self):
        self.read(B, 1, 2, 3)
        self.by_hand(B, 3, False)
        self.post("/api/rolls/move", {"strips": [B], "roll": None})
        self.switch(True)
        self.assertEqual(self.on(B), [])
        self.post("/api/rolls/move", {"strips": [B], "roll": self.roll})
        self.assertEqual(self.on(B), [1, 2])
        other = self.ask("POST", "/api/rolls/new", {"name": "Quiet", "strips": [B]})[1]["id"]
        self.settle()
        self.assertEqual(self.on(B), [1, 2])  # nobody said anything for that one
        self.assertEqual(self.switch(False, B)["frames"], 2)
        self.by_hand(B, 1, False)
        self.by_hand(B, 2, True)
        self.assertNotEqual(other, self.roll)
        self.post("/api/rolls/move", {"strips": [B], "roll": self.roll})
        self.assertEqual(self.on(B), [2])

    def test_a_strip_that_comes_into_a_roll_that_has_it_off(self):
        self.read(B, 1, 2)
        one = self.ask("POST", "/api/rolls/new", {"name": "On", "strips": [B]})[1]["id"]
        self.settle()
        self.switch(True, B)
        for on in (False, True):
            self.by_hand(B, 2, on)
        self.switch(False, A)
        self.post("/api/rolls/move", {"strips": [B], "roll": self.roll})
        self.assertEqual((self.on(B), one != self.roll), ([2], True))

    def test_a_strip_that_is_not_open_is_said_as_its_opening_will_have_it(self):
        self.read(B, 1, 2)
        rolls.note(self.scans, self.roll, mould=True)  # as if it had joined while closed: `state` compares the files alone with the open strips
        dust.marks_of(self.held(B)).follow_roll()
        self.assertEqual((self.state("mould")["mould"][1], self.on(B)), ("On for the whole roll", [1, 2]))

    def test_a_press_and_a_reading_at_the_same_time_miss_no_frame(self):
        for _ in range(4):
            with mock.patch.object(dust.Marks, "infrared_found", lambda m, n, s=None: time.sleep(0.01) or [dict(FOUND)]):
                threads = [threading.Thread(target=self.read, args=(name, 1, 2, 3, 4, 5, 6)) for name in (A, B)] + [threading.Thread(target=self.switch, args=(True,))]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(60)
            self.assertEqual((self.on(A), self.on(B)), (list(range(1, 7)), list(range(1, 7))))
            self.switch(False)
            for name in (A, B):
                m = dust.marks_of(self.held(name))
                with m.lock:
                    m.data["frames"].clear()
                    m.save()
            rolls.note(self.scans, self.roll, mould=None)

    def test_a_strip_it_is_not_for_and_one_that_cannot_be_opened(self):
        self.film(B, "bw")
        self.assertEqual((self.switch(True)["not"], self.said()), (1, {"mould": True}))
        real = rollwork.ready

        def ready(folder, desk, stop=lambda: False):
            if folder.name == B:
                raise rollwork.Skipped("the pass is damaged")
            return real(folder, desk, stop)
        with mock.patch.object(rollwork, "ready", ready):
            self.assertEqual(self.switch(False)["wrong"], [[2, "the pass is damaged"]])

    def test_the_lines_say_what_comes(self):
        self.read(A, 1, 2)
        self.assertEqual((self.state("mould")["mould"], self.notes), (["none", "Off for all 12 frames"], {}))
        self.switch(True)
        self.assertEqual((self.state("mould")["mould"][:3], self.notes), (["all", "On for the whole roll", "Used in each frame when it is repaired"], {"mould": "Also for strips that come later."}))

    def test_nonsense_from_the_page_is_refused(self):
        for body in ({}, {"strip": A}, {"strip": "none", "on": True}, {"strip": A, "on": "yes"}):
            self.assertEqual(self.ask("POST", "/api/rolls/mould", body)[0], 400)
        self.assertEqual(self.said(), {})


class Beside(Open):
    """What a press on the whole roll, a repair and a strip that joins do to each other."""

    def side_by_side(self, *does):
        threads = [threading.Thread(target=f, daemon=True) for f in does]
        for t in threads:
            t.start()
            time.sleep(0.1)  # the first one has its lock by now
        for t in threads:
            t.join(20)
        self.assertEqual([t.is_alive() for t in threads], [False] * len(does), "they wait for each other")

    def slow(self, of, name):
        real = getattr(of, name)

        def slowly(*args, **said):
            time.sleep(0.4)
            return real(*args, **said)
        p = mock.patch.object(of, name, slowly)
        p.start()
        self.addCleanup(p.stop)

    def new(self):
        return rolls.new(self.scans, None, [A])

    def test_a_new_roll_with_a_strip_that_is_being_read(self):
        self.switch(True)
        self.slow(rollkeeps, "mould_for")  # asked with the lock of the marks held
        self.side_by_side(lambda: self.read(A, 1), self.new)
        self.assertEqual(self.on(A), [])  # it is in the new roll by then, for which nobody said anything

    def test_a_new_roll_with_a_strip_while_the_roll_is_turned(self):
        self.slow(rolls, "note")  # with the lock of the starts held
        roll = self.doc()
        self.side_by_side(lambda: rollstart.turn(self.scans, rollstart._folders(self.scans, roll), CLASSIC, roll, every=True), self.new)
        self.settle()

    def test_nothing_waits_for_another_lock_with_that_of_the_rolls_held(self):
        real, held = rolls._joined, []

        def joined(*args):
            held.append(rolls._changing._is_owned())
            return real(*args)
        with mock.patch.object(rolls, "_joined", joined):
            rolls.move(self.scans, [B], rolls.new(self.scans, None, [A]))
            jsonfile.change(self.scans / scanner.PREFS_FILE, rolls={"into": self.roll})
            rolls.move(self.scans, [A, B], None)
            rolls.join(self.scans, A)
        self.assertEqual((set(held), len(held) >= 3), ({False}, True))

    def closed(self):
        """As if the program had been started anew: the marks are read from their files."""
        for name in (A, B):
            self.held(name).dust_marks = None
        dust._open.clear()

    def test_what_is_said_to_be_switched_was_switched(self):
        self.read(A, 1, 2)
        self.read(B, 1, 2, 3)
        self.closed()
        self.assertEqual(self.switch(True)["frames"], 5)
        self.closed()
        self.assertEqual(self.switch(True)["frames"], 0)
        self.closed()
        self.assertEqual((self.switch(False)["frames"], self.on(A) + self.on(B)), (5, []))
        self.assertEqual(self.switch(False)["frames"], 0)

    def working(self, what="read", strips=(A,)):
        """A repair or a reading that waits in its first frame till the answer is called."""
        there, go = threading.Event(), threading.Event()

        def found(m, n, s=None):
            there.set()
            go.wait(30)
            return [dict(FOUND)]
        p = mock.patch.object(dust.Marks, "infrared_found", found)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(go.set)
        self.post("/api/rolls/work", {"what": what, "strips": list(strips)})
        self.assertTrue(there.wait(30))

        def end():
            go.set()
            self.until(lambda: self.ask("GET", "/api/rolls/work")[1], lambda s: not s["running"], 90)
        return end

    def test_no_switch_for_all_while_they_are_repaired_or_read(self):
        for what in ("read", "repair"):
            end = self.working(what)
            for on in (True, False):
                status, said = self.ask("POST", "/api/rolls/mould", {"strip": B, "on": on})
                self.assertEqual((status, said["error"]), (409, mouldwork.AT_WORK))
                self.assertEqual(self.ask("POST", f"/api/dust/mould-all/1?scan={A}", {"on": on, "every": True, "force": True})[0], 409)
            self.assertIsNone(self.said().get("mould"))  # nor is it written on the roll
            self.by_hand(A, 6, True)  # one frame can be switched as ever
            end()
            self.assertEqual(self.ask("POST", "/api/rolls/mould", {"strip": A, "on": False})[0], 200)
            rolls.note(self.scans, self.roll, mould=None)
            with dust.marks_of(self.held(A)).lock:
                dust.marks_of(self.held(A)).data["frames"].clear()

    def test_nor_does_one_begin_while_it_is_switched(self):
        with mouldwork.pressing:
            self.assertEqual(self.ask("POST", "/api/rolls/work", {"what": "read", "strips": [A]})[0], 409)
            m = dust.marks_of(self.held(A))
            self.assertEqual((m.start("read", 1), m.start("repair", 1)), (False, False))
        self.assertTrue(m.start("read", 1, wait=True))

    def test_a_strip_that_joins_while_it_is_worked_on_follows_when_that_has_ended(self):
        self.read(A, 5, 6)
        self.post("/api/rolls/move", {"strips": [A], "roll": None})
        rolls.note(self.scans, self.roll, mould=True)
        end = self.working()
        self.post("/api/rolls/move", {"strips": [A], "roll": self.roll})
        self.assertEqual(self.on(A), [])  # not in the middle of it
        end()
        self.assertEqual(self.on(A), [1, 2, 3, 4, 5, 6])

    def sent(self, how, on, strength=100, n=1):
        """What the page sends of the switch; how it is then, and whose."""
        body = {"marks": [], "checked": [], "read": True, "mould": {"on": on, "strength": strength}, "spared": [], "mould_set": how}
        self.assertEqual(self.ask("PUT", f"/api/dust/marks/{n}?scan={A}", body)[0], 200)
        now = self.ask("GET", f"/api/dust/marks/{n}?scan={A}")[1]["mould"]
        return now["on"], now["strength"], now["by"]

    def test_the_strength_alone_does_not_move_the_switch(self):
        self.read(A, 1)
        self.assertEqual(self.sent("strength", True, 70), (False, 70, "roll"))  # a page that still shows it as on
        self.assertEqual(self.sent("strength", True, 100), (False, 100, "none"))
        self.switch(True)
        self.assertEqual(self.sent("strength", False, 60), (True, 60, "roll"))
        self.assertEqual(self.sent(True, False, 60), (False, 60, "person"))
        self.assertEqual(self.sent("strength", True, 90), (False, 90, "person"))

    def test_an_undo_gives_the_switch_back_to_whose_it_was(self):
        self.read(A, 1)
        self.assertEqual((self.sent(True, True), self.sent("none", False)), ((True, 100, "person"), (False, 100, "none")))
        self.assertEqual(self.state("mould")["mould"], ["none", "Off for all 12 frames"])
        self.switch(True)
        self.assertEqual((self.on(A), self.sent(True, False), self.sent("roll", True)), ([1], (False, 100, "person"), (True, 100, "roll")))
        self.assertEqual((self.sent(True, False), self.sent("none", False)), ((False, 100, "person"), (True, 100, "roll")))  # nobody's: then the roll has it as it says
        self.switch(False)
        self.assertEqual(self.sent("roll", True), (False, 100, "roll"))  # and as it says by now


class Again(Open):
    def test_a_strip_that_is_in_the_develop_already_is_not_developed_again(self):
        self.post(f"/api/develop?scan={A}", {"develop": "natural"})
        self.settle()
        self.assertEqual(self.ask("PUT", f"/api/dust/marks/1?scan={A}", state.MARKS)[0], 200)
        dust.marks_of(self.held(A)).repair(1)
        scan = self.held(A)
        key = scan.frame_key(1, scan.settings(1))
        self.post(f"/api/develop?scan={A}", {"develop": "natural", "roll": True})
        self.settle()
        self.assertIs(self.held(A), scan)  # nor opened anew
        self.assertEqual((scan.frame_key(1, scan.settings(1)), dust.marks_of(scan).is_current(1), scan.start.doc.get("with_roll")), (key, True, True))

    def test_how_many_repaired_frames_a_press_would_cost(self):
        for name, n in ((A, 1), (A, 2), (B, 3)):
            self.assertEqual(self.ask("PUT", f"/api/dust/marks/{n}?scan={name}", state.MARKS)[0], 200)
            dust.marks_of(self.held(name)).repair(n)
        again = lambda strip: self.ask("GET", f"/api/rolls/state?strip={strip}&of=develop")[1].get("again")  # noqa: E731
        self.assertEqual(again(A), {"repaired": 0, "wait": False})  # all are in the develop shown
        self.post(f"/api/develop?scan={B}", {"develop": "natural"})
        self.assertEqual((again(A)["repaired"], again(B)["repaired"]), (0, 2))  # B's own went with its turn
        self.post(f"/api/develop?scan={B}", {"develop": "natural", "roll": True})
        self.assertEqual((again(B)["repaired"], self.state("repair")["repair"][1]), (0, "Repaired: 0 of 12 frames"))
        self.state("develop")
        self.assertEqual(self.notes, {"natural": "Also for strips that come later.", "classic": "Strips that come later: Natural."})


class Presses(Open):
    """Random presses. Two things are held against the files after each round: what the person set in a frame, and that a strip is as a whole in one develop and,
    with what nobody set, as its roll has it."""
    ROUNDS = 12

    def test_random_presses_with_strips_that_come_and_go(self):
        self.wander(np.random.default_rng(1))

    def test_random_presses_again(self):
        self.wander(np.random.default_rng(2))

    def wander(self, rng):
        some = lambda *of: of[int(rng.integers(len(of)))]  # noqa: E731
        hand, tone, log = {}, {}, []

        def develop_of(name):
            return rollstart.developed(rollstart.read(self.scans / name) or rollstart.first(self.scans / name))

        def pressed(path, body):
            status, said = self.ask("POST", path, body)
            log.append((path, body, status))
            self.assertIn(status, (200, 400, 409), said)
            return status == 200
        inside = lambda: self.doc()["strips"]  # noqa: E731

        def act():
            what, name, n = some("natural", "classic", "mould", "one", "hand", "tone", "move", "undo", "work", "export", "stop"), some(A, B), some(1, 2, 3, 4)
            if what in ("natural", "classic") and inside():
                pressed(f"/api/develop?scan={inside()[0]}", {"develop": what, "roll": True})
            elif what == "one":
                if pressed(f"/api/develop?scan={name}", {"develop": some("natural", "classic")}):
                    self.settle()
            elif what == "mould" and inside():
                on, there = some(True, False), list(inside())
                if pressed("/api/rolls/mould", {"strip": there[0], "on": on}) and not on:
                    for key in [k for k, v in hand.items() if v and k[0] in there]:
                        del hand[key]  # "Turn off whole roll" is for every frame
            elif what == "hand" and dust.marks_of(self.held(name)).infrared_read(n):
                on = not mouldwork.setting(dust.marks_of(self.held(name)), n)["on"]  # a person can only move it
                self.by_hand(name, n, on, 70)
                log.append(("hand", name, n, on))
                if "roll" not in self.entry(name, n)["mould"]:  # else the roll came in between with the same
                    hand[name, n] = on
            elif what == "tone":
                self.settle()
                value = int(rng.integers(1, 20))
                self.set(name, n, brightness=value)
                tone[name, n, develop_of(name)] = value
                log.append(("tone", name, n, develop_of(name), value))
            elif what == "move":
                pressed("/api/rolls/move", {"strips": [name], "roll": None if name in inside() else self.roll})
            elif what == "undo":
                pressed("/api/rolls/start/undo", {"id": self.roll})
            elif what == "work" and inside():
                pressed("/api/rolls/work", {"what": some("repair", "repair", "read"), "strips": inside()})
            elif what == "stop":
                pressed("/api/rolls/work/stop", {})
            elif what == "export":
                threads.append(threading.Thread(target=self.ask, args=("POST", f"/api/export?scan={name}", {"frames": [n], "targets": [{"format": "jpeg"}]})))
                threads[-1].start()
        for _ in range(self.ROUNDS):
            threads = []
            for _ in range(int(rng.integers(1, 5))):
                act()
            self.until(lambda: self.ask("GET", "/api/rolls/work")[1], lambda s: not s["running"], 90)
            for t in threads:
                t.join(60)
            time.sleep(0.15)  # a strip that joined while it was at work follows now
            self.settle()
            self.check(hand, tone, develop_of, log)

    def check(self, hand, tone, develop_of, log):
        roll = self.doc()
        for name in (A, B):
            m, doc, to = dust.marks_of(self.held(name)), rollstart.read(self.scans / name), develop_of(name)
            self.assertEqual({rollstart.develops(doc, rollstart.label(doc, n)) for n in range(1, 7)}, {to}, log)
            for n in range(1, 5):
                self.assertEqual(self.held(name).settings(n)["brightness"], tone.get((name, n, to), 0), (name, n, to, log))
            other = CLASSIC if to == NATURAL else NATURAL
            for (s, n, d), value in tone.items():
                if s == name and d == other:
                    self.assertEqual(doc["tone"][other][str(n)]["brightness"], value, (name, n, log))
            for n in range(1, 7):
                now = mouldwork.setting(m, n)["on"]
                if (name, n) in hand:
                    self.assertEqual(now, hand[name, n], ("hand", name, n, log))
                elif name in roll["strips"] and m.infrared_read(n) and rollkeeps.mould(roll) is not None:
                    self.assertEqual(now, rollkeeps.mould(roll), ("roll", name, n, log))
            on_disk = json.loads(m.file.read_text())["frames"] if m.file.exists() else {}
            self.assertEqual({n: e.get("mould") for n, e in on_disk.items()}, {n: e.get("mould") for n, e in m.data["frames"].items()})
        if roll["strips"]:
            self.state("mould,repair,develop", strip=roll["strips"][0])  # and the lines say the same of the files alone


for _bed, _of in ((Develop, switch.Files), (Open, state.Roll), (Mould, state.Roll), (Beside, state.Roll), (Again, state.Roll), (Presses, state.Roll)):  # the tests of the beds run in their own files
    for _name in [n for n in dir(_of) if n.startswith("test_")]:
        setattr(_bed, _name, None)


if __name__ == "__main__":
    unittest.main()
