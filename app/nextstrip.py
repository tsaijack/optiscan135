"""Whether the film in the scanner goes on being the same strip. Local addition (Film-scanner, 2026-12-26), not upstream, where a strip
goes on through an Eject until New strip is pressed: when that was forgotten the next strip was laid over the one before it.

Here a strip ends when its film was out: the next Preview finds the frames of a new one, unless the person says before it that it is the same
again (blown clean, or frames to scan once more). Nothing is sent to the scanner, no file is touched and no strip is closed by any of it:
only what the next frames add to is another (Station._strip_root). Of a scanner fed by hand (an 8200i, an 8300i) nothing is known here,
and its film goes on as before (Station._film)."""

from __future__ import annotations

import time

NEW, SAME = "new", "same"


class Film:
    """Which strip the film in the scanner is of. Every call with the lock of the station held."""

    def __init__(self, station):
        self.station = station
        self.serial = int(time.time())  # another number for another strip, also after the program was started anew
        self.begun = False  # a preview or a scan was made of it
        self.out = False  # it has been out of the scanner since
        self.same = None  # the person said that the next is the same: (the holder, the loads) at that moment

    def known(self) -> bool:
        return self.begun or bool(self.station._strip_root)

    def went_out(self) -> None:
        """The holder is out. What the person said stays when it was out already then; a holder that went in and came out since asks anew."""
        self.out = True
        if self.same and self.same != (False, self.station._loads):
            self.same = None

    def went_in(self) -> None:
        """A holder was loaded: it was out, also when nobody pressed Eject (the scanner was off meanwhile)."""
        self.out = True

    def next(self) -> str | None:
        """What a Preview begins now: NEW, SAME (as the person said), or None: the strip inside goes on."""
        if not self.known():
            return NEW
        return None if not self.out else SAME if self.same else NEW

    def say(self, same: bool) -> bool:
        """The person says which it is. False: there is no choice (any more), and nothing is changed."""
        if not (self.out and self.known()) or self.station._busy == "scan":
            return False
        self.same = (self.station._holder, self.station._loads) if same else None
        return True

    def begin(self) -> None:
        """A preview of the film inside is made, or its frames are about to be scanned: from here on it is the strip it was said to be."""
        if self.next() == NEW:
            self.forget()
        self.begun, self.out, self.same = True, False, None

    def forget(self) -> None:
        """Another strip: the next frames add to none."""
        s = self.station
        s._previewed, s._strip_root, s._scanned = {}, None, {}
        self.serial += 1
        self.begun, self.out, self.same = False, False, None

    def said(self) -> dict:
        """For the page (Station.snapshot). "strip": the preview the strip in work goes by; "film": the number of the strip."""
        s, by_hand = self.station, self.station._by_hand
        return {"next_strip": None if by_hand else self.next(), "may_be_same": self.out and self.known() and not by_hand,
                "strip": s._strip_root, "film": self.serial}
