"""The strips the editor has open at the same time: a whole roll can be edited, and one strip repaired and exported while the
scanner makes the next. `Handler.scan` stays what it was, the strip opened last; a page says with every request which strip it is
about (`scan` in the address, static/strip.js), and `Handler.route` takes that one. Local addition (Film-scanner,
2026-12-24), not upstream. Why it is made this way: docs/several-strips.md."""

from __future__ import annotations

import threading
import time
from pathlib import Path

KEEP = 9  # strips held open: a roll of 7, the preview of the next and its scan. One at work is held beyond that
MOST = 24  # and for a longer roll as many as it has, and those two, up to this: one at rest takes about 50 MB
AWAKE = 2  # of those, how many keep the pictures of their frames in memory whatever happens: the ones asked for last
REST = 20.0  # seconds nobody asked for a strip after which its pictures are let go (Scan.rest); they are read back from its cache
NOTHING = "-"  # what a page says that shows no strip (after New strip)


class Closed(Exception):
    """The strip a request names is not open here: nothing was read or written for it."""

    def __init__(self, on: str, text: str = "This strip is not open in the program any more."):
        super().__init__(text)
        self.on = on


def busy(scan) -> bool:
    """Whether something works on the scan that has to go on with it: it is being opened, exported, repaired or searched."""
    marks = getattr(scan, "dust_marks", None)
    return ((not scan.ready and not scan.error and not scan.dropped) or scan.export_lock.locked()
            or (marks is not None and (marks.job["running"] or marks.mending.locked())))


def same(kept, new) -> bool:
    """Whether `kept`, open already, is what `new` would become once loaded: the same lines, side, cut, film and calibration."""
    return (not kept.dropped and not kept.error and kept.written == new.written and kept.mirror == new.mirror
            and kept.film == new.film and kept.ktag() == new.ktag() and kept.start.mark == new.start.mark)


class Desk:
    def __init__(self, current):
        """`current()`: the strip opened last (Handler.scan, which others set too)."""
        self.current = current
        self.lock = threading.RLock()  # held while strips are put here or looked up, never while one is read or made
        self.scans: dict = {}  # folder -> scan, the one asked for longest ago first
        self.asked: dict = {}  # folder -> when it was asked for last (time.monotonic)
        self.wanted = 0  # how many the roll a page shows takes (room)

    def look(self) -> None:
        """The strip opened last is among those held, however it was opened."""
        scan = self.current()
        if scan is not None and self.scans.get(scan.dir) is not scan:
            self.hold(scan)

    def room(self, strips: int) -> None:
        """A page shows the frames of this many strips together (framelist.route): none of them has to go for another."""
        self.wanted = min(strips + 2, MOST)

    def hold(self, scan) -> None:
        """`scan` is the one open of its folder from now on. Strips beyond KEEP, or what the roll takes, that nothing works on are let go."""
        with self.lock:
            self.scans.pop(scan.dir, None)
            self.scans[scan.dir], self.asked[scan.dir] = scan, time.monotonic()
            over = len(self.scans) - max(KEEP, self.wanted)
            for d in [d for d, s in self.scans.items() if s is not scan and s is not self.current()] if over > 0 else []:
                if over > 0 and not busy(self.scans[d]):
                    self.forget(d)
                    over -= 1
            self.tidy()

    def find(self, on: str, wanted: bool = True):
        """The strip the page calls `on` (Scan.id); Closed when it is not open. `wanted`: False for a question that is asked of
        every strip of a roll again and again, and needs none of its pictures: it may go to rest all the same."""
        with self.lock:
            self.look()
            found = next((s for s in self.scans.values() if s.id == on), None)
            if found is None:  # by the bare name of its folder, as other programs may say it: when there is no doubt which
                named = [s for d, s in self.scans.items() if d.name == on]
                found = named[0] if len(named) == 1 else None
            if found is None:
                raise Closed(on)
            if wanted:
                self.scans[found.dir] = self.scans.pop(found.dir)  # asked for last
                self.asked[found.dir] = time.monotonic()
            self.tidy()
            return found

    def of(self, folder: Path):
        """The scan open of `folder`, None when it is not."""
        with self.lock:
            self.look()
            return self.scans.get(folder)

    def has(self, folder: Path) -> bool:
        """`of` without the lock, for who holds one of its own (dust.marks_of)."""
        return folder in self.scans

    def others(self) -> bool:
        """Whether a strip is open beside the one opened last."""
        with self.lock:
            self.look()
            return any(s is not self.current() and d.is_dir() for d, s in self.scans.items())

    def forget(self, folder: Path) -> None:
        with self.lock:
            self.scans.pop(folder, None)
            self.asked.pop(folder, None)

    def tidy(self) -> None:
        """The pictures of the strips nobody has asked for in a while go from memory; the strips stay open."""
        now = time.monotonic()
        for d, scan in list(self.scans.items())[:-AWAKE]:
            if now - self.asked.get(d, now) > REST and not busy(scan):
                scan.rest()
