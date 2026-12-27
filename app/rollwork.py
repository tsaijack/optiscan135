""""Repair all" and "Read all frames" of the Dust window for a whole roll: its strips one after the other, each as the button does
it for one strip (dust.Marks.repair_all, which reads the infrared first where nobody has, and read_all), so what is done and what is passed over is the
same. It is for the strips named at the press: one that joins the roll later is not taken in. It goes on in the
program, whichever strip the page shows and also when the page is loaded anew. One at a time. Local addition (Film-scanner,
2026-12-24), not upstream; asked for by static/rollwork.js, its route is below /api/rolls (app/rolls.py)."""

from __future__ import annotations

import threading
import time
import traceback
from pathlib import Path

import dust  # app/dust.py
import framelist  # app/framelist.py
import jsonfile  # app/jsonfile.py
import places  # app/places.py
from openscan import Scan  # app/openscan.py
from projects import link_inside, linked  # app/projects.py

IDLE = {"running": False, "what": "", "strips": [], "at": 0, "stopping": False, "stopped": False, "done": []}


class Skipped(Exception):
    """This strip cannot be worked on: said, and the next one is gone on to."""


class Work:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = dict(IDLE)  # always a new dict: the page reads it meanwhile
        self.marks = None  # of the strip in work

    def say(self, **now) -> None:
        with self.lock:
            self.state = {**self.state, **now}

    def start(self, what: str, strips: list, desk) -> bool:
        """`strips`: what the pages call them (Scan.id), in the order of the roll. False while another roll is in work, or Repair mould is switched for one."""
        with self.lock:
            if self.state["running"] or dust.mouldwork.pressing.locked():
                return False
            self.state = {**IDLE, "running": True, "what": what, "strips": strips, "done": []}
        threading.Thread(target=self._run, args=(what, strips, desk), daemon=True).start()
        return True

    def _run(self, what: str, strips: list, desk) -> None:
        try:
            for at, strip in enumerate(strips, 1):
                if self.state["stopping"]:
                    break
                self.say(at=at)
                said = {"strip": strip, "batch": None, "error": None}
                try:
                    said["batch"], said["error"] = self._strip(what, framelist.folder_of(strip).resolve(), desk)
                except Skipped as e:
                    said["error"] = str(e)
                except Exception as e:  # this strip's own fault: the others are worked on all the same
                    traceback.print_exc()
                    said["error"] = f"{type(e).__name__}: {e}"
                self.say(done=[*self.state["done"], said])
        finally:
            self.marks = None
            self.say(running=False, stopped=self.state["stopping"])

    def _strip(self, what: str, folder: Path, desk) -> tuple:
        scan = ready(folder, desk, lambda: self.state["stopping"])
        if scan is None:
            return None, None
        if getattr(scan, "straightening", False):
            raise Skipped("it is being straightened")
        marks = self.marks = dust.marks_of(scan)
        if what == "read" and not marks.has_infrared():
            raise Skipped("it has no infrared picture")
        while not (marks.start_all(wait=True) if what == "repair" else marks.start_read(wait=True)):  # a repair of one frame ends first
            if self.state["stopping"]:
                return None, None
            time.sleep(0.05)
        job = dict(marks.job)
        if job["stopped"]:  # Stop of the strip's own bar is meant for all of it
            self.say(stopping=True)
        return job["batch"], job["error"]

    def stop(self) -> bool:
        if not self.state["running"]:
            return False
        self.say(stopping=True)
        for _ in range(50):  # the strip may be about to begin
            marks = self.marks
            if not self.state["running"] or marks is not None and marks.stop():
                break
            time.sleep(0.02)
        return True

    def said(self) -> dict:
        """The state for the page, with how far the strip in work is ("job": its frame, step and batch)."""
        state, marks = self.state, self.marks
        job = dict(marks.job) if state["running"] and marks is not None else None
        return {**state, "job": {k: job[k] for k in ("running", "frame", "step", "pieces", "of", "batch")} if job else None}


def opened(folder: Path, desk) -> Scan:
    """The strip in `folder` as it is open here; opened beside the others when it is not."""
    if not (folder / "pass.raw").is_file():
        raise Skipped("it is not there")
    try:
        places.refused(folder, places.STRIP_OF_ONE)
    except places.No as e:
        raise Skipped(str(e).rstrip(".")) from None
    link = link_inside(folder)
    if link:
        raise Skipped(linked(link))
    with desk.lock:
        scan = desk.of(folder)
        if scan is not None and not scan.error:
            return scan
        scan = Scan(folder, bool(jsonfile.read(folder / "scan.json").get("mirror")))
        desk.hold(scan)
    threading.Thread(target=scan.load, daemon=True).start()
    return scan


def ready(folder: Path, desk, stop=lambda: False) -> Scan | None:
    """`opened`, waited for until it is read; Skipped says why it cannot be. None: `stop()` said so."""
    scan = opened(folder, desk)
    while not scan.ready:
        if scan.error and not scan.dropped:
            raise Skipped(scan.error)
        if stop():
            return None
        time.sleep(0.05)
        scan = desk.of(folder) or scan  # cut or opened anew meanwhile
    return scan


work = Work()


def route(handler, method: str, parts: list) -> None:
    """GET /api/rolls/work: Work.said. POST {"what": "repair" or "read", "strips"}: begins; POST /api/rolls/work/stop."""
    if method == "GET" and not parts:
        return handler.json(work.said())
    if method == "POST" and parts == ["stop"]:
        return handler.json({"stopping": work.stop()})
    if method == "POST" and not parts:
        body = handler.body()
        what, strips = body.get("what"), body.get("strips")
        if what not in ("repair", "read") or not isinstance(strips, list) or not strips or not all(isinstance(s, str) and s for s in strips):
            return handler.json({"error": "Which strips, and what is to be done?"}, 400)
        if not work.start(what, list(dict.fromkeys(strips)), handler.desk):
            return handler.json({"error": "A whole roll is being worked on already, or Repair mould is just being switched for one."}, 409)
        return handler.json({"started": what})
    return handler.json({"error": "not found"}, 404)
