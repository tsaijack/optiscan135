"""The holder is not left inside the scanner (local addition, 2026-12-27): it comes out by itself after a scan of frames and after ten
minutes of waiting, a pause of the computer is not taken for a silent scanner, and what cannot be ejected is told in plain words.

That day the holder's way home was given up after 1.05 s in which nothing was read: Windows had paused the program."""
import contextlib
import io as textio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    import numpy as np  # noqa: F401
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import scanner  # noqa: E402
import server  # noqa: E402
from optiscan import calibrate, driver, framescan, models, of135i, scan, sequence  # noqa: E402
from optiscan.driver8200i import Sender  # noqa: E402
from test_driver135i import SLOT, Unit  # noqa: E402
from test_scanner import wait  # noqa: E402
from test_station135i import PREVIEW, Rounds  # noqa: E402

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


class Paused:
    """A scanner that is busy for its first `busy` reads, and a clock that stands but for the computer's pause of `pause` seconds
    after read `after`: the scanner works on meanwhile and is ready then. `silent`: it never is."""

    model = models.OF135I

    def __init__(self, busy, ready, after=4, pause=1.05, silent=False):
        self.states, self.after, self.pause, self.silent = (busy, ready), after, pause, silent
        self.now, self.reads, self.late = 0.0, 0, 0
        self.sent = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def control_out(self, value, index, data, **allow):
        self.sent.append((value, index, bytes(data)))

    def control_in(self, value, index, length, brequest=0xA0):
        return bytes([self.read_reg((value & 0x100) | (index >> 8)), 0x55])

    def read_reg(self, reg, brequest=0xA0):
        if reg not in (0x100, 0x101, 0x105):
            return 0
        self.reads += 1
        self.late += self.now > 0
        state = self.states[self.reads > self.after and not self.silent]
        if self.reads == self.after:
            self.now += self.pause
        return state


class APause(unittest.TestCase):
    """Every wait of the driver for the scanner: a limit that ran out in a pause is judged by a read made after it."""

    def waits(self):
        """(name, what it reads while busy, when ready, seconds of the pause, the wait on a scanner)."""
        def run(cls, io, **have):
            r = cls.__new__(cls)
            sequence.Sequence.__init__(r, io, io.sleep, io.clock)
            r.__dict__.update(have)
            return r

        front = lambda io: run(calibrate.FrontEnd, io, after_pass=False)  # noqa: E731
        frames = lambda io: run(framescan.FramePasses, io, after_pass=False, data_end=0.0, step_select=scan.HALF)  # noqa: E731
        white = lambda io: run(scan.Scan, io, after_pass=False, lit=0xDC)._white_lines_end()  # noqa: E731
        return (("no data", 0xC5, 0x85, 1.05, lambda io: front(io).wait_data("pass", 0.0, 0)),
                ("too few words", 0, 9, 1.05, lambda io: front(io).wait_data("pass", 0.0, 3)),
                ("the scan bit", 0xF1, 0xF0, 6, lambda io: front(io).wait_scan_stop("line")),
                ("after the white lines", 0xF1, 0xF0, 6, lambda io: self.ends_or(white, io)),
                ("a pass that stays", 0xF1, 0xF0, 4, lambda io: frames(io)._stopped()),
                ("a motor that starts late", 0xD0, 0xD1, 0.6, lambda io: self.ends_or(lambda io: run(sequence.Sequence, io).run_motor(9), io)),
                ("a move", 0xD1, 0xF8, 3, lambda io: run(sequence.Sequence, io).run_motor(2)),
                ("a scanner fed by hand", 0x01, 0x00, 3, lambda io: self.sender(io).until("data", 2.0, lambda s: not s & 1)))

    @staticmethod
    def ends_or(do, io):
        """`do(io)`, whose wait is over when the scanner is ready: what follows is not played here."""
        try:
            do(io)
        except sequence.Aborted as e:
            if "does not stop" in str(e) or "never came up" in str(e):
                raise

    @staticmethod
    def sender(io):
        s = Sender.__new__(Sender)
        s.io, s.sleep, s.clock, s.status, s.where, s.reg02 = io, io.sleep, io.clock, [], "", 0
        s.look, s.of = lambda: None, mock.Mock(requests=(0xA0, 0xA0))
        return s

    def test_a_scanner_that_was_ready_meanwhile_is_not_silent(self):
        for name, busy, ready, pause, do in self.waits():
            if name == "a motor that starts late":  # it has started, and never stops here: the limit of the move ends it
                continue
            with self.subTest(name):
                io = Paused(busy, ready, pause=pause)
                do(io)
                self.assertGreater(io.reads, io.after)

    def test_a_silent_scanner_is_given_up_after_one_read_past_the_limit(self):
        for name, busy, ready, pause, do in self.waits():
            with self.subTest(name):
                io = Paused(busy, ready, pause=pause, silent=True)
                with self.assertRaises(sequence.Aborted):
                    do(io)
                self.assertLessEqual(io.reads, io.after + 2)  # the one that judges, and that of the motor stop

    def test_a_start_that_was_held_up_counts_from_when_it_went_out(self):
        io = Paused(0xC5, 0x85, after=99)
        io.control_out = lambda value, index, data, **allow: setattr(io, "now", io.now + 5)
        r = calibrate.FrontEnd.__new__(calibrate.FrontEnd)
        sequence.Sequence.__init__(r, io, io.sleep, io.clock)
        self.assertEqual(r.start_scan("pass", 0x23, motor_power=True), io.now)


class HeldUp(Unit):
    """The made-up 135i on a computer that is paused for `pause` seconds in the first wait for data of the holder's way home."""

    pause, waiting, silent = 1.05, None, False

    def start(self):
        super().start()
        last = self.passes[-1] if self.passes and self.regs[0x01] & 1 and self.regs[0x02] & 0x10 else None
        if last and last["reverse"] and last["home"] and last["lines"] == framescan.HOME_LINES and self.waiting is None:
            self.waiting = 4

    def status(self):
        status = super().status()
        if not self.waiting:
            return status
        if not self.silent:
            self.waiting -= 1
            if not self.waiting:
                self.now += self.pause
        return status | 0x40  # no data yet


class Station(Rounds):
    steps = ""  # what our build sends without a word of a trial

    def station(self, io):
        station = super().station(io)
        station.comes_out = True  # as app/server.py sets it
        return station

    def connected(self, made=Unit):
        io = made()
        station = self.station(io)
        io.hand = self.does_as_told
        station.prepare()
        self.said(wait(station), "Ready.")
        return io, station

    def prefs(self, **choices):
        (self.folder / scanner.PREFS_FILE).write_text(json.dumps(choices))

    def is_out(self, io, station):
        s = station.snapshot()
        self.assertEqual((s["holder"], s["inside"], station._strip_open(), round(io.where()), io.holder), (False, False, False, SLOT, True))

    def scanned(self, s):
        return [f["number"] for f in json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"]]


class AfterAScan(Station):
    def test_it_comes_out_and_the_next_strip_is_a_new_one(self):
        for infrared in (True, False):
            with self.subTest(infrared=infrared):
                self.prefs(infrared=infrared)
                io, station = self.connected()
                self.preview(station)
                order, eject, join = [], station._eject, station._put_together
                station._eject = lambda: order.append("eject") or eject()
                station._put_together = lambda job: order.append("join") or join(job)
                s = self.frames(station, 5, 6)
                self.said(s, "Scan done. " + scanner.OUT_BY_ITSELF)
                self.assertEqual(order, ["join", "eject"])
                self.is_out(io, station)
                self.assertEqual(any(p["infrared"] for p in io.passes), infrared)
                self.assertEqual(self.scanned(s), [5, 6])
                self.assertEqual((s["next_strip"], s["may_be_same"], s["scanned"]), ("new", True, {"3600": [5, 6]}))
                io.take()
                io.push()  # the next strip
                self.until(lambda: station.snapshot()["message"] == "Ready.")
                wait(station)
                self.assertEqual(self.scanned(self.frames(station, 1, name=Path(self.preview(station)["last_scan"]).name)), [1])

    def test_a_holder_pushed_in_right_after_it_came_out_is_loaded_at_once(self):
        """Nothing long comes between the holder coming out and the load: the hand is still there for the rollers."""
        io, station = self.connected()
        self.preview(station)
        order, eject, join, load = [], station._eject, station._put_together, station._load_after_eject

        def out():
            eject()
            order.append("out")
            io.take()
            io.push()

        station._eject = out
        station._put_together = lambda job: order.append("join") or join(job)
        station._load_after_eject = lambda *a: order.append("load") or load(*a)
        loads = station.snapshot()["loads"]
        self.frames(station, 6)
        self.until(lambda: station.snapshot()["loads"] == loads + 1)
        self.said(wait(station), "Ready.")
        self.assertEqual(order, ["join", "out", "load"])

    def test_stop_and_eject_are_refused_once_the_passes_are_over(self):
        """While the frames are put together, on the way home and on the way out: the holder comes out all the same, once."""
        for eject in (False, True):
            with self.subTest(eject=eject):
                io, station = self.connected()
                self.preview(station)
                said, stages = [], []

                def press(real):
                    def do(*a):
                        s = station.snapshot()
                        stages.append((real.__name__, s["busy"], s["finishing"], s["stopping"]))
                        said.append(station.cancel(eject=eject))
                        self.assertFalse(station.set_scans(station.scans / "other"))  # nor can the place of the scans be changed
                        return real(*a)
                    return do
                station._put_together = press(station._put_together)
                d = station._driver
                d.strip_home, d.eject = press(d.strip_home), press(d.eject)
                stage, tell = station._stage, press(lambda: None)

                def staged(name, text, *a, **k):  # the driver still has the job then: it joins the rows of the sensor
                    if text == "Joining the rows of the sensor":
                        tell()
                    stage(name, text, *a, **k)
                station._stage = staged
                s = self.frames(station, 6)
                self.assertEqual(said, [False] * 4)
                self.assertEqual(stages, [(name, "scan", True, False) for name in ("<lambda>", "_put_together", "strip_home", "eject")])
                self.said(s, "Scan done. " + scanner.OUT_BY_ITSELF)
                self.assertEqual((s["finishing"], self.scanned(s)), (False, [6]))
                self.is_out(io, station)

    def test_the_server_says_that_it_is_too_late(self):
        for taken, status in ((True, 202), (False, 409)):
            station = mock.Mock(cancel=mock.Mock(return_value=taken))
            handler = mock.Mock(station=station)
            handler.asked = lambda name, body: body
            handler.body = lambda: {"eject": True}
            server.Handler.scanner_route(handler, "POST", ["cancel"], {})
            station.cancel.assert_called_once_with(eject=True)
            handler.json.assert_called_once_with(station.snapshot(), status)

    def test_what_is_to_be_done_is_told_as_long_as_it_is_so(self):
        io, station = self.connected()
        self.assertEqual((station.snapshot()["to_do"], station.snapshot()["loads_itself"]), (None, False))
        self.preview(station)
        s = self.frames(station, 6)
        self.assertEqual((s["to_do"], s["loads_itself"]), (scanner.OUT_BY_ITSELF, True))
        station._say("Cancelled.")  # whatever was said last
        self.assertEqual(station.snapshot()["to_do"], scanner.OUT_BY_ITSELF)
        station.new_strip()
        self.assertEqual((station.snapshot()["message"], station.snapshot()["to_do"]), (scanner.NEXT_BY_ITSELF,) * 2)
        io.hand = None
        station.prepare()  # Connect all the same, and nobody pushes it in
        self.assertEqual(wait(station)["error"]["text"], "No holder pushed in. Push it in: it is loaded by itself.")
        io.push()
        self.until(lambda: station.snapshot()["message"] == "Ready.")
        s = wait(station)
        self.assertEqual((s["to_do"], s["loads_itself"], s["holder"]), (None, False, True))

    def test_ejected_before_the_program_was_opened(self):
        """What is told then is so: the next holder is loaded by itself."""
        io, station = self.connected()
        self.preview(station)
        station.eject()
        self.said(wait(station), scanner.OUT_BY_ITSELF)
        station._driver.close()
        again = self.station(io)
        again.eject()
        s = wait(again)
        self.said(s, scanner.OUT_BY_ITSELF)
        self.assertTrue(s["loads_itself"])
        io.take()
        io.push()
        self.until(lambda: again.snapshot()["message"] == "Ready.")

    def test_the_same_strip_again_goes_on_with_its_frames(self):
        io, station = self.connected()
        self.preview(station)
        self.frames(station, 6)
        self.assertTrue(station.same_strip(True))
        io.take()
        io.push()
        self.until(lambda: station.snapshot()["message"] == "Ready.")
        wait(station)
        self.preview(station)
        s = self.frames(station, 5)
        self.assertEqual(self.scanned(s), [5, 6])
        self.is_out(io, station)

    def test_the_box_off_leaves_it_waiting_also_when_it_is_unticked_during_the_scan(self):
        for late in ("before", "in the pass", "while the frames are put together"):
            with self.subTest(late):
                self.prefs(ejectdone=late != "before")
                io, station = self.connected()
                self.preview(station)
                join = station._put_together
                if late == "in the pass":
                    io.at_pass = lambda io: self.prefs(ejectdone=False)
                elif late != "before":
                    station._put_together = lambda job: self.prefs(ejectdone=False) or join(job)
                s = self.frames(station, 6)
                self.said(s, "Scan done. The holder waits where it stopped for the next scan.")
                self.assertTrue(station._strip_open() and station._strip_since and s["holder"])
                self.assertEqual(self.scanned(self.frames(station, 5)), [5, 6])  # and the strip goes on

    def test_ticked_while_the_frames_are_put_together_still_counts(self):
        self.prefs(ejectdone=False)
        io, station = self.connected()
        self.preview(station)
        join = station._put_together
        station._put_together = lambda job: join(job) and (self.prefs(ejectdone=True) or True)
        s = self.frames(station, 6)
        self.said(s, "Scan done. " + scanner.OUT_BY_ITSELF)
        self.assertEqual(self.scanned(s), [6])
        self.is_out(io, station)

    def test_not_after_a_preview(self):
        io, station = self.connected()
        name = Path(self.preview(station)["last_scan"]).name
        self.assertTrue(station._strip_open())
        station.scan_frames({"name": name, "exposures": [0, 0, 0, 0, 0, 2], "mirror": False, "preview": True})
        self.assertIsNone(wait(station)["error"])
        self.assertTrue(station._strip_open() and station.snapshot()["holder"])

    def test_not_after_stop(self):
        io, station = self.connected()
        self.preview(station)

        def stop(io):
            io.at_pass = None
            station.cancel()

        io.at_pass = stop
        s = self.frames(station, 5, 6)
        self.assertIsNone(s["error"])
        self.assertIn("Stopped. The holder is inside", s["message"])
        self.assertTrue(s["holder"])
        self.assertGreater(io.where(), SLOT)

    def test_not_when_stop_came_as_the_last_pass_ended(self):
        io, station = self.connected()
        self.preview(station)
        rows, said = station._driver._develop_frames, []
        station._driver._develop_frames = lambda *a, **k: (said.append(station.cancel()), rows(*a, **k))[1]  # the page is not told yet that the pass is over
        s = self.frames(station, 6)
        self.assertEqual((said, s["error"], s["holder"]), ([True], None, True))
        self.assertGreater(io.where(), SLOT)

    def test_not_after_a_failure(self):
        io, station = self.connected()
        self.preview(station)
        station._driver.strip_frames = mock.Mock(side_effect=driver.NotDeveloped("no"))
        with mock.patch.object(station, "_eject") as eject:
            s = self.frames(station, 6)
        self.assertIsNotNone(s["error"])
        eject.assert_not_called()
        self.assertTrue(station._strip_since)  # it comes out in time

    def test_a_holder_that_does_not_come_out_costs_no_frame_and_is_told(self):
        io, station = self.connected()
        self.preview(station)
        station._driver.strip_home = mock.Mock(side_effect=driver.Stopped("pass: no data after 1 s"))
        s = self.frames(station, 6)
        self.assertEqual(self.scanned(s), [6])
        self.assertEqual(s["error"]["kind"], "stopped")
        for words in ("Scan done.", "the holder did not come out", scanner.WAY_OUT_135I):
            self.assertIn(words, s["error"]["text"])
        self.assertTrue(s["inside"] and s["holder"])

    def test_frames_that_cannot_be_put_together_do_not_keep_it_inside(self):
        """Whether the joining says that it failed, or raises."""
        for where, what, kind in ((scanner, "put_together", "develop"), (scanner.Station, "_put_together", "memory")):
            with self.subTest(what):
                io, station = self.connected()
                self.preview(station)
                with mock.patch.object(where, what, side_effect=MemoryError("no room")):
                    s = self.frames(station, 6)
                self.assertEqual(s["error"]["kind"], kind)
                self.assertIn("no room", s["error"]["text"])
                self.assertIn(scanner.OUT_BY_ITSELF, s["error"]["text"])
                self.is_out(io, station)

    def test_neither_put_together_nor_out(self):
        io, station = self.connected()
        self.preview(station)
        station._driver.strip_home = mock.Mock(side_effect=driver.Stopped("pass: no data after 1 s"))
        with mock.patch.object(scanner, "put_together", side_effect=MemoryError("no room")):
            s = self.frames(station, 6)
        for words in ("no data after 1 s", scanner.WAY_OUT_135I, "no room"):
            self.assertIn(words, s["error"]["text"])
        self.assertTrue(s["inside"])

    def test_a_station_nobody_told_to_does_as_before(self):
        self.assertFalse(scanner.Station(lambda report: None, self.folder).comes_out)


class TenMinutes(Station):
    def test_after_a_preview_it_goes_home_and_out_with_the_computer_awake(self):
        io, station = self.connected()
        self.preview(station)
        asked = []
        station.awake, station._awake_now = asked.append, True
        with mock.patch.object(scanner, "STRIP_WAIT_SECONDS", 0):
            self.until(lambda: station.snapshot()["holder"] is False)
        s = wait(station)
        self.is_out(io, station)
        self.said(s, scanner.OUT_BY_ITSELF)
        self.assertTrue(any("the holder comes out" in line for line in s["log"]), s["log"])
        self.until(lambda: asked)
        self.assertEqual(asked, [False])  # given back once, when it was out: not for a moment before it set off

    def test_after_a_scan_with_the_box_off(self):
        self.prefs(ejectdone=False)
        io, station = self.connected()
        self.preview(station)
        self.frames(station, 6)
        station._strip_since = time.monotonic() - scanner.STRIP_WAIT_SECONDS - 1
        self.until(lambda: station.snapshot()["holder"] is False)
        wait(station)
        self.is_out(io, station)

    def test_not_forgotten_while_strips_are_taken_off_the_disk(self):
        io, station = self.connected()
        self.preview(station)
        with station.holding() as held:
            self.assertTrue(held)
            station._strip_since = time.monotonic() - scanner.STRIP_WAIT_SECONDS - 1
            time.sleep(0.2)
            self.assertIsNotNone(station._strip_since)
        self.until(lambda: station.snapshot()["holder"] is False)

    def test_the_way_home_of_that_day(self):
        """Ready 25 ms after the start, the program paused for 1.05 s after four reads."""
        io, station = self.connected(HeldUp)
        self.preview(station)
        station.eject()
        self.said(wait(station), scanner.OUT_BY_ITSELF)
        self.assertEqual(io.waiting, 0)
        self.is_out(io, station)

    def test_a_scanner_that_is_silent_on_the_way_home_is_still_given_up(self):
        io, station = self.connected(HeldUp)
        io.silent = True
        self.preview(station)
        station.eject()
        s = wait(station)
        self.assertIn("no data after 1 s", s["error"]["text"])
        self.assertIn(scanner.WAY_OUT_135I, s["error"]["text"])
        self.assertTrue(s["inside"] and s["holder"])


class NotOut(Station):
    THAT_DAY = {"gpio": 0x00, "031": 0xFE, "032": 0x97, "033": 0x0E, "037": 0x95, "100": 0x71, "101": 0xB4, "001": 0x22, "002": 0x24, "003": 0x30}

    def test_eject_where_nothing_can_be_sent_says_what_to_do(self):
        io, station = self.connected()
        real = of135i.read_state
        self.assertEqual(of135i.stage({**real(io), **self.THAT_DAY})[0], "other")
        sent = len(io.log)
        for press in (station.eject, station.eject, station.prepare):
            with mock.patch.object(of135i, "read_state", lambda io: {**real(io), **self.THAT_DAY}):
                press()
                s = wait(station)
            text = s["error"]["text"]
            self.assertEqual(s["error"]["kind"], "refused")
            for words in ("1. Switch the scanner off. 2. Wait 30 seconds. 3. Switch it on. 4. Press Connect. 5. Press Eject, an inch a press",):
                self.assertIn(words, text)
            for words in ("QuickScan", "0x", "recording"):
                self.assertNotIn(words, text)
            self.assertEqual(text.count("Press Connect"), 1)
            self.assertTrue(s["inside"] and s["off_first"])  # Eject is not the orange button
            self.assertTrue(any("0x31 = fe and 0x100 = 71" in line for line in s["log"]) or press == station.prepare, s["log"])
        self.assertEqual(len(io.log), sent)

    def test_and_that_way_brings_it_out(self):
        self.assertTrue(models.step_allowed(models.OF135I, "out", {}))
        io, station = self.connected()
        self.preview(station)
        station._driver.strip_home = mock.Mock(side_effect=driver.Stopped("pass: no data after 1 s"))
        station.eject()
        s = wait(station)
        self.assertIn(scanner.WAY_OUT_135I, s["error"]["text"])
        self.assertTrue(s["off_first"])
        io.switched()
        station.prepare()
        s = wait(station)
        self.assertIn("Press Eject: an inch a press", s["error"]["text"])
        self.assertEqual((s["inside"], s["off_first"]), (True, False))
        for _ in range(40):
            if io.where() <= SLOT:
                break
            station.eject()
            s = wait(station)
            self.assertIsNone(s["error"])
            if s["inside"]:
                self.assertFalse(s["off_first"])
                self.assertEqual(s["to_do"], f"Still inside? Eject again: {scanner.BY_THE_INCH}")
        self.assertLessEqual(io.where(), SLOT)
        io.take()
        station.eject()
        self.said(wait(station), "Holder out. Connect loads it again.")


class CtrlC(Station):
    """app/server.py in a terminal: the frames are put together and the holder comes out before the program ends."""

    def leave(self, station):
        said, web = textio.StringIO(), mock.Mock()
        with contextlib.redirect_stdout(said), mock.patch.object(server.os, "_exit") as gone:
            server.leave(web, station)
        return said.getvalue(), web, gone

    def test_while_the_frames_are_put_together(self):
        io, station = self.connected()
        self.preview(station)
        join, joining, go = station._put_together, threading.Event(), threading.Event()

        def slow(job):
            joining.set()
            go.wait(20)
            return join(job)
        station._put_together = slow
        name = Path(station.snapshot()["last_scan"]).name
        self.assertTrue(station.scan_frames({"name": name, "exposures": [0, 0, 0, 0, 0, 2], "mirror": False}))
        self.assertTrue(joining.wait(20))
        threading.Timer(0.3, go.set).start()
        said, web, gone = self.leave(station)
        s = station.snapshot()
        self.assertEqual((s["busy"], s["error"], self.scanned(s)), (None, None, [6]))
        self.is_out(io, station)
        for part in ("Closing", "put together", "the holder comes out", "Ctrl+C again ends at once"):
            self.assertIn(part, said)
        gone.assert_not_called()

    def test_with_only_a_holder_waiting(self):
        io, station = self.connected()
        self.preview(station)
        said, _, _ = self.leave(station)
        self.is_out(io, station)
        self.assertIn("the holder comes out", said)

    def test_nothing_in_the_scanner(self):
        said, web, _ = self.leave(self.station(Unit()))
        self.assertEqual(said, "")
        web.serve_forever.assert_not_called()

    def test_a_second_one_ends_at_once(self):
        io, station = self.connected()
        with mock.patch.object(station, "release", side_effect=KeyboardInterrupt):
            said, _, gone = self.leave(station)
        gone.assert_called_once_with(1)
        self.assertIn("Ended at once.", said)

    def test_what_did_not_come_out_is_told(self):
        io, station = self.connected()
        self.preview(station)
        station._driver.strip_home = mock.Mock(side_effect=driver.Stopped("pass: no data after 1 s"))
        said, _, _ = self.leave(station)
        self.assertIn("The holder is still inside.", said)
        self.assertIn(scanner.WAY_OUT_135I, said)


class ThePage(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "no node to run the scripts with")
    def test_the_orange_button(self):
        js = (STATIC / "scanner.js").read_text(encoding="utf-8")
        step = re.search(r"const comesOut = .*?\nfunction nextStep\(\) \{.*?\n\}", js, flags=re.S).group(0)
        base = {"key": "135i", "connected": True, "holder": True, "inside": False, "off_first": False, "loads_itself": False, "busy": None}
        out = {**base, "holder": False}
        cases = [("sc-preview", base), ("", {**out, "loads_itself": True}), ("sc-connect", out),
                 ("sc-eject", {**base, "inside": True}), ("sc-connect", {**base, "inside": True, "off_first": True}),
                 ("", {**base, "busy": "scan"}), ("", {**out, "key": "135", "loads_itself": True}), ("sc-preview", {**base, "key": "135", "inside": True, "off_first": True}),
                 # the disk of the scans is away (places.js): no pass is the next step, the way out of the holder still is
                 ("", {**base, "away": True}), ("", {**out, "loads_itself": True, "away": True}), ("sc-connect", {**out, "away": True}),
                 ("sc-eject", {**base, "inside": True, "away": True}), ("sc-connect", {**base, "inside": True, "off_first": True, "away": True})]
        run = ("const all = {}; const $ = (id) => all[id] ??= { id, on: new Set(), textContent: '', classList: { toggle(c, v) { v ? all[id].on.add(c) : all[id].on.delete(c); }, "
               "remove(c) { all[id].on.delete(c); }, contains: (c) => c === 'scans-away' && !!snap.away } };\nlet snap, plan = null; const of135 = () => !snap?.key || snap.key === '135';\n" + step
               + f"\nconsole.log(JSON.stringify({json.dumps([s for _, s in cases])}.map((s) => {{ snap = s; nextStep(); return Object.values(all).filter((b) => b.on.has('primary')).map((b) => b.id).join(); }})));")
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "do.js").write_text(run, encoding="utf-8")
            r = subprocess.run(["node", str(Path(t) / "do.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [want for want, _ in cases])

    def test_no_stop_once_the_passes_are_over_and_what_is_to_do_stays(self):
        js, bar = ((STATIC / name).read_text(encoding="utf-8") for name in ("scanner.js", "nextstrip.js"))
        self.assertIn('snap?.busy === "scan" && !snap.finishing ?', js)
        self.assertIn("STOPPABLE.includes(busy) && !s.finishing", js)
        self.assertIn('[notes, s.to_do].filter(Boolean).join(" ")', js)
        self.assertIn('s.finishing && s.activity?.stage === "returning" ? "holder coming out"', bar)

    def test_the_box_beside_scan(self):
        page, js = (STATIC / "index.html").read_text(encoding="utf-8"), (STATIC / "scanner.js").read_text(encoding="utf-8")
        self.assertIn('Eject when the scan is done <input type="checkbox" id="sc-ejectdone" checked>', page)
        self.assertLess(page.index('id="sc-frames-go"'), page.index('id="sc-ejectdone"'))
        self.assertLess(page.index('id="sc-ejectdone"'), page.index('id="sc-hand"'))
        self.assertIn('pref("ejectdone", true) !== false', js)
        self.assertIn('setPref("ejectdone", $("sc-ejectdone").checked)', js)

    def test_the_editor_sets_it(self):
        server = (STATIC.parent / "server.py").read_text(encoding="utf-8")
        self.assertIn("station.comes_out = True", server)


if __name__ == "__main__":
    unittest.main()
