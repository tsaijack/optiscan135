"""The driver the editor calls (optiscan/driver.py), for an OpticFilm 135i: the same calls with the same results and files.

- `start`, `load`, `quit`, `eject`: the vendor's sequences for a 135i with their state checks and logs
  (optiscan/of135i.py).
- `strip_preview`, `strip_frames`, `scan_frames`, `strip_home`: the 135's own mechanics, as its owner uses them in
  the editor (docs/protocol.md, "A strip without idle moves"): the preview at 300 dpi from the home sensor after
  which the holder stays at the far end and waits, the frames from there on the way back, each with its own
  exposure, and the holder home after the last. The passes and moves are framescan.FramePasses on a 135i's tick,
  motor curve and registers (optiscan/scan.py, `own`), not the vendor's sequence for a 135i.

A 135i's pass is one row of the sensor, a line of 5256 pixels with the chip's shading applied; the editor is
written for the 135's two rows (lines of 10368 pixels, brought together afterwards). `AsWide` hands the data on
as such lines, the first 5184 pixels with each pixel twice, so that everything that reads a pass while it comes
goes on as it is; frame-N.raw and pass.raw are then the 5184 pixels a line (the author's decision of 2026-12-18:
a 135i's line is stored as 5184 pixels; its 72 more lie at the far end of the line).

Every call is behind models.step_allowed ("start", "load", "eject", "quit"; "preview" and "frames" for the passes)
and goes to a log in `log_dir` in the format of the usbtrace recordings (optiscan/runlog.py).

Not written: a whole pass (`scan`), a second run of passes in a session (after the holder is home: Eject, and the
holder in again), 7200 dpi (both rows), the load after an eject without the scanner switched off, infrared.
Nothing of this was ever sent to a scanner.
"""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import time
from pathlib import Path

from . import atomic, framescan, load as load_seq, models, of135i, runlog, session
from .driver import Driver, Refused, Stopped, developing, whole_pass
from .sequence import LAMP, LOADER, MOTORENB, Aborted

PIXELS = session.LINE_PIXELS  # of a stored line
STAGES = {"cold": "cold", "warm": "cold", "warm, holder": "cold", "started": "started", "started, holder in": "started",
          "started, holder": "started", "loaded": "loaded", "after scan": "after_pass", "scan stopped": "after_pass",
          "started, holder out": "started", "not taken in": "started", "ejected": "cold",  # start() closes the ejected session first
          "cold, holder": "other", "brought out": "other", "other": "other"}
NOT_TAKEN = "The rollers did not take the holder. Push it in until it stops, hold it there and press Connect again."
ONE_RUN = "a 135i takes one run of passes a session: Eject, then push the holder in again"


def widened(data: bytes, line_pixels: int) -> bytes:
    """Lines of `line_pixels` pixels as lines of the 135's two rows: the first 5184 pixels, each twice."""
    import numpy as np

    lines = np.frombuffer(data, dtype="<u2").reshape(-1, line_pixels, 3)[:, :PIXELS]
    return np.repeat(lines, 2, axis=1).tobytes()


def narrowed(source: Path, path: Path, about: dict) -> Path:
    """`path` (5184 pixels a line) of a file of widened lines, with the .json optiscan/picture/wide.py writes."""
    import numpy as np

    wide = np.memmap(source, dtype="<u2", mode="r")
    lines = len(wide) // (2 * PIXELS * 3)
    wide = wide[: lines * 2 * PIXELS * 3].reshape(lines, 2 * PIXELS, 3)
    with atomic.writing(path) as f:
        for y in range(0, lines, 512):
            f.write(np.ascontiguousarray(wide[y:y + 512, ::2]).tobytes())
    del wide
    path.with_suffix(".json").write_text(json.dumps({"line_pixels": PIXELS, "lines": lines, "row_distance": 0, "averaged": True, **about}, indent=1))
    return path


def narrowed_frame(source: Path, path: Path, p: dict, dpi: int) -> None:
    """frame-N.raw of the pass `p` of a run at `dpi` from its file of widened lines, which is removed."""
    narrowed(source, path, {"dpi": p.get("dpi", dpi), **({"reverse": True} if p.get("reverse") else {}),
                            **({"infrared": True} if p.get("infrared") else {})})
    atomic.remove(source)


class AsWide(framescan.FramePasses):
    """FramePasses whose sink gets the lines widened (see the module)."""

    @property
    def frame_sink(self):
        return self._widened

    @frame_sink.setter
    def frame_sink(self, sink) -> None:
        self._sink = sink

    def _widened(self, number: int, data: bytes) -> None:
        self._sink(number, widened(data, self.shape.line_pixels))


class Driver135i(Driver):
    log_dir: Path | None = None  # the application sets it; a trial's archive is what lies here
    _log = None                  # the log of the run of passes under way (kept while a strip is open)
    _widened = True              # what its passes leave on the disk before they are made frame-N.raw (AsWide)

    def _adopt(self) -> None:
        """After Driver.connect made this a Driver135i."""
        self._wide_frames_class = self._passes

    def _enter(self, write: bool) -> None:  # the model's gate is per step: `_stepping`
        if self.io is None:
            raise Refused("not connected", "state")
        if not self._lock.acquire(blocking=False):
            from .driver import Busy
            raise Busy("another call is running")

    def _folder(self) -> Path:
        base = self.log_dir or Path(tempfile.gettempdir()) / "optiscan-135i"
        return Path(base) / time.strftime("%Y%m%d-%H%M%S")

    @contextlib.contextmanager
    def _stepping(self, step: str):
        """`step` allowed for the model and named to the transport while the call runs."""
        if self.io is None:
            raise Refused("not connected", "state")
        if not models.step_allowed(self._model(), step):
            raise Refused(models.STEP_REFUSED % (self._model().name, step), "model")
        self._step = step
        (self._log or self.io).step = step
        try:
            yield
        finally:
            self._step = None
            (self._log or self.io).step = None
            if self._log is not None and not self.strip_open:
                self._log.close()
                self._log = None

    _step = None
    # the run takes the white lines of the infrared light in its calibration, so that a pass with "infrared" (the
    # light alone, at its own "dpi" along; framescan.FramePasses) may be asked of it: the editor's "separate" mode
    infrared_separate = False

    @property
    def strip_infrared(self) -> bool:
        """Whether the run left open (`strip_open`) took the white lines of the infrared light."""
        return self._strip is not None and bool(getattr(self._strip[0], "infrared", False))

    def _passes(self, io, sink, passes, **options):
        """The run of passes for the editor's calls, on a log of its own."""
        if options.pop("after_pass", False):
            raise ValueError(ONE_RUN)
        if self._log is not None:
            self._log.close()
        folder = self._folder()
        folder.mkdir(parents=True, exist_ok=True)
        self._log = runlog.Logged(io, folder / time.strftime(f"usb-%Y%m%d-%H%M%S-{self._step}.log"), self._clock)
        self._log.step = self._step
        run = AsWide(self._log, sink, passes, infrared=self.infrared_separate, **options)
        run.dark_exposures |= {max(run.exposures)}  # for the exposures asked of an open run later (FramePasses._dark_for)
        return run

    def _steps(self) -> of135i.Run:
        return of135i.Run(self.io, self._folder(), self._sleep, self._clock, say=lambda text: self._emit("load", "say", text=text))

    def _vendors(self, step: str, do) -> dict:
        """One of the vendor's steps (optiscan/of135i.py) as a call of the driver."""
        self._enter(True)
        try:
            self._emit(step, "begin")
            try:
                r = do(self._steps())
            except of135i.Refused as e:
                raise Refused(str(e), "model" if "has not run on one yet" in str(e) else "state") from e
            except of135i.Stopped as e:
                self._emit(step, "stopped")
                if "before any write" in str(e):
                    raise Refused(str(e).replace("before any write: ", "")) from e
                if load_seq.NOT_TAKEN in str(e):  # nothing is lost: the holder stands at the slot, Connect loads it again
                    raise Refused(NOT_TAKEN) from e
                raise Stopped(str(e), [tuple(pair) for pair in e.report["status"]], e.report["after"]) from e
            self._emit(step, "done")
            return r
        finally:
            self._lock.release()

    # calls

    def stage(self) -> dict:
        self._enter(False)
        try:
            name, why = of135i.stage(of135i.read_state(self.io))
            return {"stage": STAGES[name], "why": {"135i": name, "reason": why}}
        finally:
            self._lock.release()

    def start(self) -> dict:
        if self.stage()["why"]["135i"] == "ejected":  # read under the lock: Busy while another call runs  # the session the holder was ejected from is still open
            self._vendors("quit", lambda steps: steps.quit())
        r = self._vendors("start", lambda steps: steps.start())
        waiting = []  # as Driver.start: a byte left unread would be taken for a push by the load
        while (byte := self.io.read_interrupt(300)) is not None and len(waiting) < 8:
            waiting.append(byte)
        return {**r, "holder": r.get("kind") == "warm, holder", "interrupt": waiting}

    def load(self, wait_seconds: float, after_eject: bool = False, signalled: bool = False) -> dict:
        if after_eject or signalled:
            raise Refused("the load after an eject is not written for a 135i: switch it off for 30 s and on, then Connect")

        def wait(io, seconds: float, found=None) -> bool:
            end = self._clock() + seconds
            while self._clock() < end:
                if self._cancel.is_set():
                    raise Aborted("before any write: cancelled")
                got = io.read_interrupt(500)
                if got == load_seq.INSERT_SIGNAL:
                    return True
                if got is None and found and found(io):  # a unit that sends no byte for it
                    return True
                if got is not None:
                    raise Aborted(f"before any write: the interrupt endpoint sent {got:02x}, the recordings have 08")
            return False

        return self._vendors("load", lambda steps: steps.load(wait_seconds, wait))

    def out_move(self) -> dict:
        raise Refused("the start-up move once more is not written for a 135i: Connect loads the holder, then Eject")

    def scan(self, out, options=None, on_data=None) -> dict:
        raise Refused("a whole pass is not what the editor takes from a 135i: Preview, then the frames")

    def quit(self, standby: bool = True) -> dict:
        if self.strip_open:
            raise Refused("a strip is open: the holder is away from the home sensor (strip_home first)")
        return self._vendors("quit" if standby else "eject", lambda steps: steps.quit() if standby else steps.eject())

    def _loaded_problem(self, after_pass: bool) -> tuple:
        if after_pass:
            return ONE_RUN, 0
        state = of135i.read_state(self.io)
        name, why = of135i.stage(state)
        if name in of135i.SCANNED:
            return ONE_RUN, 0
        if name != "loaded":
            return 'the holder is not loaded: the scanner reads as "%s"%s' % (name, ": " + why if why else ""), 0
        return None, 0x30 if state["101"] & LAMP else 0  # Driver takes "the lamp is on" from reg 0x03 = 30

    def scan_frames(self, out: Path, passes: list, after_pass: bool = False, on_data=None, dpi: int = 3600,
                    sensor_speed: int = 2, average: bool = True, stay: bool = False) -> dict:
        """As Driver.scan_frames at sensor speed 1 with the rows averaged, whatever speed is asked for."""
        if dpi > 3600 or not average:
            raise Refused("7200 dpi and lines of 10368 pixels need both rows of the sensor, which is not written for a 135i")
        with self._stepping("frames"):
            return super().scan_frames(Path(out), self._crossings(passes), after_pass, None, dpi, 1, True, stay)

    def strip_frames(self, out: Path, passes: list, average: bool = True) -> dict:
        if not average:
            raise Refused("lines of 10368 pixels need both rows of the sensor, which is not written for a 135i")
        with self._stepping("frames"):
            return super().strip_frames(Path(out), self._crossings(passes), True)

    def _crossings(self, passes: list) -> list:
        """`passes` with the crossings at 300 dpi (framescan.crossing_pass, planned at exposure 1 for the 135) at the
        exposure a 135i's preview is made at: at 1 its holder cannot keep up with a line of 300 dpi."""
        slow = framescan.preview_exposure(self._model())
        return [{**p, "exposure": slow} if p.get("crossing") and p.get("dpi") == framescan.PREVIEW_DPI and p["exposure"] < slow else p
                for p in passes]

    def strip_home(self) -> dict:
        with self._stepping("frames" if models.step_allowed(self._model(), "frames") else "preview"):
            return super().strip_home()

    def strip_preview(self, out: Path, after_pass: bool = False, on_data=None) -> dict:
        """As Driver.strip_preview. The pass is made at framescan.preview_exposure, the shortest at which a 135i's
        holder keeps up with a line of 300 dpi: the 135's step periods."""
        with self._stepping("preview"):
            self._enter(True)
            try:
                out, exposure = Path(out), framescan.preview_exposure(self._model())
                if self.strip_open:
                    run, _ = self._strip
                    if not self.strip_far:
                        raise Refused("the holder stands at line %d, not at the far end: strip_home first" % self.strip_position)
                    status = self.io.read_reg(0x101, of135i.BREQUEST)
                    if status & (LOADER | MOTORENB):
                        raise Refused("reg 0x101 reads %02x: the holder is not where the preview left it" % status)
                    preview = {**framescan.strip_preview_back(), "exposure": exposure}
                    try:
                        run._checked([preview], run.passes[-1])
                    except ValueError as e:
                        raise Refused(str(e)) from e
                    out.mkdir(parents=True, exist_ok=True)
                    r, lines = self._strip_part(out, run, lambda: run.more([preview]), [out / "sensor.raw"], preview["lines"],
                                                len(run.passes), on_data)
                    self._strip = None  # the chip brought the holder home
                else:
                    reason, reg03 = self._loaded_problem(after_pass)
                    if reason:
                        raise Refused(reason)
                    preview = framescan.strip_preview(exposure)
                    try:
                        run = self._passes(self.io, None, [preview], sleep=self._sleep, clock=self._clock, lamp_on=reg03 == 0x30,
                                           dpi=3600, open_end=True)
                    except ValueError as e:
                        raise Refused(str(e)) from e
                    self.io.join()
                    out.mkdir(parents=True, exist_ok=True)
                    self._strip = None
                    r, lines = self._strip_part(out, run, run.run, [out / "sensor.raw"], preview["lines"], 0, on_data)
                    self._strip = (run, out)
                back = bool(preview.get("reverse"))
                self._emit("scan", "develop")
                with developing():
                    raw = narrowed(out / "sensor.raw", out / "pass.raw", {"dpi": preview["dpi"], **({"reverse": True} if back else {}),
                                                                          "table_level": list(run.flat[1])})  # for the exposures of the frames (meter.frame_plan)
                    atomic.remove(out / "sensor.raw")
                    if back:
                        whole_pass(raw, preview)
                self._emit("scan", "done")
                return {**r, "raw": raw, "lines": lines, "of_lines": preview["lines"], "away": not back,
                        "position": framescan.far_end() if not back else 0, "after": of135i.read_state(self.io)}
            finally:
                self._lock.release()

    def _note_whole(self, out: Path, run, passes: list, captured: list, line_bytes: int, about: dict) -> None:
        """As Driver._note_whole; the passes read whole are made frame-N.raw here (develop_whole finds them made)."""
        try:
            whole = [n for n, (p, path) in enumerate(zip(passes, captured), 1) if path.stat().st_size == p["lines"] * line_bytes]
            for name, data in {**run.lines, **run.blocks}.items():
                (out / (name.replace(",", "").replace(" ", "-") + ".bin")).write_bytes(data)
            self._develop_frames(out, run, [passes[n - 1] for n in whole], [captured[n - 1] for n in whole],
                                 [out / f"frame-{n}.raw" for n in whole], True)
            (out / "passes.json").write_text(json.dumps({**about, "passes": passes, "whole": whole, "stopped": True,
                                                         "table_level": list(run.flat[1])}, indent=1) + "\n")
        except Exception as e:
            print("the passes read whole are not kept: %r" % e, file=sys.stderr)  # stopped before the calibration was over, or the disk is gone: nothing is kept; the log says why

    def _develop_frames(self, out: Path, run, passes: list, captured: list, paths: list, average: bool) -> None:
        self._emit("scan", "develop")
        for p, source, path in zip(passes, captured, paths):
            narrowed_frame(source, path, p, run.run_dpi)

    def close(self) -> None:
        if self._log is not None:
            self._log.close()
            self._log = None
        super().close()
