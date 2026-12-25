"""Dust and scratches of a frame: marked by hand in the Dust tab of the editor,
repaired, and the repair judged. The export of the editor puts
the same repair into the files it writes.

The frames are developed as the editor exports them now (the saved settings of
the scan with their detail work, mirrored and turned the same way) and kept in
<scan>/dust-marks/: frame-N.npy (16 bit), frame-N.jpg for the page, and
frame-N.json with the key of what the frame was developed from
(openscan.Scan.frame_key); with another key the frame is developed again.
Everything marked goes to <scan>/dust-marks/marks.json after every change:

    {"frames": {"1": {"size": [w, h], "mirror": true, "rotation": 0, "window": [x0, x1, y0, y1],
                      "marks": [{"kind": "dust", "r": 6, "points": [[x, y], ...]}],  # one found from infrared also "ir": true
                      "infrared": {"places": 722, "window": [x0, x1, y0, y1]},  # the infrared marks were put in for this cut (below)
                      "checked": [[x0, y0, x1, y1], ...],
                      "review": [{"box": [x0, y0, x1, y1], "verdict": "good"}],
                      "repaired": {"marks": 67, "pixels": 12402, "frame": "<key>"}}},
     "aside": [{"frame": 1, ...}]}

in pixels of the exported frame; a mark is a dot (one point) or a stroke, `r`
is half its width. A checked area is a box in which everything was marked.

The marks belong to the frame as it was when they were made: its size, the
side of the film, its turn and its window in the pass. Turned or seen from the
other side since, they are carried over exactly (`Marks.fit`). Cut anew, they
go with the film to the frame they lie in now, and those in no frame wait in
"aside" with "left": true until a frame reaches them (`Marks.follow`). A record
that says too little for that, or is found to be of another cut only later, no longer fits (`Misfit`): the page starts the
frame over and the old record goes to "aside" whole. A record whose window carries another number now (a frame
was taken out or put in on the Cut table) follows its window (`Marks.rehome`).

Repair needs onnxruntime and the LaMa model (Apache 2.0) at
local/models/lama_fp32.onnx, from huggingface.co/Carve/LaMa-ONNX. Under a
mark only what stands out from the film around it is replaced; the model
fills it from a piece of 512 pixels around, and grain as strong as next to it
is put on top (`repair_picture`). What it replaced is kept as a patch,
patch-N.npz: the rows, the columns and the 16-bit sRGB values of the replaced
pixels, under a key of the frame, the marks and REPAIR. The page's Repair and
the export take the same patch: made once, it is laid into every file of the
frame (for a ProPhoto file through develop.reburned). The page also writes
repaired-N.tif (16 bit, sRGB) and repaired-N.jpg.

A scan of an OpticFilm 135i or 8200i has an infrared picture beside its pass (infrared.raw: optiscan/picture/infrared.py).
When the person asks for it ("Read this frame", "Read all frames": POST read/N and read; local addition, before it was
the first opening of a frame), what the infrared shows as dust is put in
as marks (`Marks.infrared_once`): a speck as a Dust dot, a hair or a scratch as a Scratch stroke along it, each
with "ir": true. They are marks like the hand ones from then on: shown, rubbed out, repaired, kept. "Redo from
infrared" of the page (POST infrared/N, then GET infrared/N) finds them anew and the page puts them in the place
of the infrared marks that are left; the hand marks stay. No
repair reads the infrared: "Repair all" repairs what is marked and says where it was not read. A scan without
infrared.raw (every scan of an OpticFilm 135) never comes near any of this.

The rule for when they are put in: once for every cut of the frame. "infrared" in the frame's record names the
window they were found for. While the frame keeps that window nothing is looked for again, so a mark the person
rubbed out stays out and what they added is never written over. When the frame is cut anew (another window) its marks
go with it, and "searched" names the windows that were looked through: when its infrared is read again only what lies
outside them is added, once. Hand marks made on the cut of
now while infrared was switched off stay when it is switched on and the infrared marks come in beside them.

Black and white film (scan.film "bw"): nothing is put in by itself. Silver holds infrared back as dust does, so
the picture itself would be marked. Chromogenic black and white film (developed in C-41, dyes only) is clear in
infrared like colour film, but the editor cannot tell the two apart yet: for such a film "Redo from infrared"
puts the marks in on request.

The locks, one set for a folder whatever scan the editor has made of it (Marks.__init__). Held in this order when
more than one is: mending, making(n), lock.
  mending       one repair at a time (the model takes all the processor): `patch`, for the page and for the export.
  making(n)     one for every frame: the files frame-N.* and the infrared marks of frame n. Held while frame n is
                developed, so two askers of one frame develop it once; the frames do not wait for each other, and
                neither do the marks of another frame. Only DEVELOPING frames are developed at a time (`room`:
                a develop takes about half a gigabyte): the others wait for a place with making(n) held.
  lock          the record (`data`, marks.json) and `job`; never held while anything slow is done.
What takes no lock: a frame that is already developed is read from its files (`frame`: frame-N.jpg is removed
before the key of a new develop is written, so a picture read under the key of now is the picture of that key),
and so is the question whether infrared marks are still to be put in (`infrared_once`).
The page asks for one frame at a time and gives up the one before: the frame asked for last is the one wanted
(`want`). A develop that still waits for a place when another frame is wanted is not begun (Overtaken, the page
gets 409); one that has begun is finished and kept, in its own place, beside the develop of the frame wanted now.

The repair of the page says how far it is piece by piece (`job`: "step", "pieces", "of", "boxes"; GET piece/N.K.png
is what piece K put into the frame, 8 bit, for the page to show until the whole repair is there). What the model
gave for a piece is kept in fills-N.npz under a hash of the piece and of what was hidden in it (`remembered`):
the model gives the same for the same piece, so a repair after one more mark asks the model for the pieces that
changed and takes the others from there, value for value.
GET outline/N.G.json is where the repair of frame N replaced something, as lines around it that keep G pixels away
(`outline`; local addition): the page draws them over the repaired frame, and they never lie on a replaced pixel.

"Repair mould" (local addition): app/mouldwork.py, "mould" and "spared" of a record.

"Repair all" (POST repair; local addition) is one job for the folder: every frame in its order, its infrared read
first where that was never done ("read" of its batch says where), and what is repaired as it is marked now passed over (`repair_all`). `job` then
has "batch" (BATCH) beside what it says of the frame it is at. "Stop" (POST stop; local addition) ends the repair of
the page, of one frame or of all: the job asks at every step and after every run of the model (`halt`), and nothing of
the frame it was at is kept, so that frame is as it was before. A frame whose patch is already there when Stop is
pressed is finished: only its files are still written. A repair of the export is never stopped by it.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import threading
import time
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import mend  # local addition
import mouldwork  # local addition
import scanner
from optiscan import atomic, frames, tiff
from optiscan.picture import develop, infrared, irmarks, negative

KINDS = {"dust": 255, "scratch": 128}
# The models: local/models in the repository; in the Mac application packaging/macos/build.sh puts them in its
# "models" (sys._MEIPASS: the application's own files).
MODELS = Path(getattr(sys, "_MEIPASS", "")) / "models" if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent / "local" / "models"
MODEL = MODELS / "lama_fp32.onnx"
SIDE = 512        # the piece the model sees
INNER = 64        # a place this near the side of a piece waits for a piece of its own
STANDS_OUT = 0.04  # of the scale: the least a pixel under a mark differs from the film around to be replaced
LONG = 32         # pixels: a mark longer than twice this is judged piece by piece, against what stands out this near
FAINT = 0.01      # ... and there down to this, where the film is even enough for a scratch so faint to be seen
SHARE = 0.3       # ... and of the most any pixel under that mark differs
REPAIR = 1        # the version of the repair: another number, and the kept patches are made again
GEOMETRY = ("size", "mirror", "rotation", "window")  # of a frame, in its record: what the places of its marks hang on
DEVELOPING = 2    # frames developed at a time: the one wanted now beside one that was begun for a frame left since
FILLS = 1         # the version of fills-N.npz


class NotRepaired(Exception):
    """The repair of a frame cannot be made: the export writes the frame without it and says why."""


class Misfit(NotRepaired):
    """The marks were made on another cut of the frame."""


class Stopped(Exception):
    """The person pressed Stop: the repair of the page ends here, and nothing of the frame it was at is kept."""


class Overtaken(Exception):
    """The frame was not developed: the page asked for another one while this one waited its turn."""


def blur(a: np.ndarray, k: int) -> np.ndarray:
    """The mean over a square of 2k+1 pixels."""
    c = np.cumsum(np.cumsum(np.pad(a, ((k + 1, k), (k + 1, k)), mode="edge"), 0, dtype=np.float64), 1)
    n = 2 * k + 1
    return ((c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]) / (n * n)).astype(np.float32)


def grow(m: np.ndarray, k: int) -> np.ndarray:
    return blur(m.astype(np.float32), k) > 0.5 / (2 * k + 1) ** 2


def soft(a: np.ndarray) -> np.ndarray:
    return np.stack([blur(a[..., c], 1) for c in range(a.shape[2])], -1)


def brushed(m: dict, x0: int, y0: int, w: int, h: int) -> np.ndarray:
    """The pixels under one mark, in a window of the frame."""
    picture = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(picture)
    r, points = m["r"], [(x - x0, y - y0) for x, y in m["points"]]
    if len(points) > 1:
        draw.line(points, fill=255, width=max(1, round(2 * r)))
    for x, y in points:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return np.asarray(picture) > 0


def defects(picture: np.ndarray, marks: list) -> np.ndarray:
    """What to replace: under each mark, the pixels that stand out from the film next to the mark."""
    h, w = picture.shape[:2]
    mask = np.zeros((h, w), dtype=bool)
    for m in marks:
        xs, ys = [p[0] for p in m["points"]], [p[1] for p in m["points"]]
        pad = int(m["r"]) + 24
        x0, x1 = max(0, int(min(xs)) - pad), min(w, int(max(xs)) + pad + 1)
        y0, y1 = max(0, int(min(ys)) - pad), min(h, int(max(ys)) + pad + 1)
        if x1 - x0 < 3 or y1 - y0 < 3:
            continue
        brush = brushed(m, x0, y0, x1 - x0, y1 - y0)
        if not brush.any():
            continue
        level = blur(picture[y0:y1, x0:x1].mean(axis=2), 1)
        clear = (~grow(brush, 2)).astype(np.float32)
        weight = blur(clear, 10)
        around = np.where(weight > 0.05, blur(level * clear, 10) / np.maximum(weight, 1e-6), np.median(level[clear > 0]) if clear.any() else np.median(level))
        off = level - around
        inside = off[brush]
        if -inside.min() > inside.max():  # darker than the film around: turn it over
            off, inside = -off, -inside
        least = max(STANDS_OUT, SHARE * float(inside.max()))
        if max(max(xs) - min(xs), max(ys) - min(ys)) > 2 * LONG:
            # a scratch is strong over one part of the picture and faint over another: one threshold for all of it left the
            # faint parts standing (issue 5, 2026-12-23: a quarter to a third of a scratch along the film was replaced)
            strongest = infrared._dilate(np.where(brush, off, 0).astype(np.float32), LONG)
            grain = np.sqrt(blur(off * off * clear, 10) / np.maximum(weight, 1e-6))
            least = np.maximum(np.clip(3 * grain, FAINT, STANDS_OUT), SHARE * strongest)
        core = brush & (off > least)
        if not core.any():
            core = brush
        mask[y0:y1, x0:x1] |= grow(core, 2) & grow(brush, 2)
    return mask


# ---- the repair: one for the Dust page and for the export ----
_lama = None  # the session of the model, one for the process
_lama_lock = threading.Lock()
_run_lock = threading.Lock()  # one run of the model at a time: the graphics takes no two, and two folders may be repaired at once


def model_file() -> Path:
    """The model of the repair: the lean one where tools/lean_lama.py has made it (the same numbers), else MODEL. Local addition."""
    lean = MODEL.with_name("lama_lean.onnx")
    return lean if lean.exists() else MODEL


def session_of(onnxruntime):
    """The model on the graphics chip where onnxruntime can (onnxruntime-directml, the lean model; the faster chip of two), else on
    the processor. OPTISCAN_REPAIR=cpu keeps it off the graphics. Local addition."""
    offered = getattr(onnxruntime, "get_available_providers", list)()  # a runtime that cannot say has the processor
    if ("DmlExecutionProvider" in offered and model_file().name != MODEL.name
            and os.environ.get("OPTISCAN_REPAIR") != "cpu"):
        options = onnxruntime.SessionOptions()
        options.enable_mem_pattern = False  # DirectML asks for both
        options.execution_mode = onnxruntime.ExecutionMode.ORT_SEQUENTIAL
        try:
            return onnxruntime.InferenceSession(str(model_file()), options, providers=[
                ("DmlExecutionProvider", {"performance_preference": "high_performance"}), "CPUExecutionProvider"])
        except Exception:
            pass
    return onnxruntime.InferenceSession(str(model_file()), providers=["CPUExecutionProvider"])


def on_the_processor():
    """The session of the process, from now on without the graphics."""
    global _lama
    import onnxruntime
    with _lama_lock:
        if _lama is None or _lama.get_providers()[0] != "CPUExecutionProvider":
            _lama = onnxruntime.InferenceSession(str(model_file()), providers=["CPUExecutionProvider"])
        return _lama


def lama():
    """The LaMa model as a fill: (piece, hidden) -> the piece filled, 0..1. The model is loaded at the first call,
    once for the process. NotRepaired when the model or onnxruntime is not there."""
    global _lama
    with _lama_lock:
        if _lama is None:
            if not model_file().exists():
                raise NotRepaired(f"no model at {MODEL} (lama_fp32.onnx of huggingface.co/Carve/LaMa-ONNX)")
            try:
                import onnxruntime
            except ImportError:
                raise NotRepaired("onnxruntime is not installed") from None
            try:
                _lama = session_of(onnxruntime)
            except Exception as e:
                raise NotRepaired(f"the model at {MODEL} cannot be loaded: {e}") from None
        session = _lama

    def fill(tile: np.ndarray, hidden: np.ndarray) -> np.ndarray:
        nonlocal session
        asked = {"image": tile.transpose(2, 0, 1)[None], "mask": hidden[None, None].astype(np.float32)}
        try:
            with _run_lock:
                got = session.run(None, asked)[0][0]
            if not np.isfinite(got).all():
                raise ValueError("the graphics gave no numbers")
        except Exception:  # local addition: the graphics gave up (switched off, out of memory): the processor goes on
            if session.get_providers()[0] == "CPUExecutionProvider":
                raise
            session = on_the_processor()
            with _run_lock:
                got = session.run(None, asked)[0][0]
        return got.transpose(1, 2, 0) / 255

    return fill


def warm() -> None:
    """The model loaded and run once while the scanner is at rest: that holds every thread of the program up for a second or more, the
    one that takes the lines from the scanner too (docs/several-strips.md). Without a model nothing is done, and with OPTISCAN_WARM=0
    neither (it keeps the memory of the model free until the first repair). Local addition."""
    if os.environ.get("OPTISCAN_WARM") == "0" or not model_file().exists():
        return
    try:
        lama()(np.zeros((SIDE, SIDE, 3), np.float32), np.ones((SIDE, SIDE), bool))
    except Exception as e:  # Repair says it when it is pressed
        print(f"The repair model is not ready: {e}", file=sys.stderr)


def pieces(mask: np.ndarray):
    """The pieces the repair goes through for what `mask` marks, in their order: (y0, x0, now, left) for each, a
    piece of SIDE pixels a side from (y0, x0), `now` what is filled in it this time and `left` how many pixels
    wait after it. Nothing of this hangs on the picture, so the pieces can be counted before the model is asked."""
    side, room = SIDE, INNER
    h, w = mask.shape
    left = mask.copy()
    while True:
        rows = np.flatnonzero(left.any(axis=1))
        if not len(rows):
            break
        y = int(rows[0])
        x = int(np.flatnonzero(left[y])[0])
        y0, x0 = min(max(y - 96, 0), max(h - side, 0)), min(max(x - side // 2, 0), max(w - side, 0))
        here = (slice(y0, y0 + side), slice(x0, x0 + side))
        inner = np.zeros((side, side), dtype=bool)  # room around what is filled, except at the side of the frame
        inner[(room if y0 else 0):(side - room if y0 + side < h else side), (room if x0 else 0):(side - room if x0 + side < w else side)] = True
        now = left[here] & inner
        now[y - y0, x - x0] = True  # so that every piece gets something done
        left[here] &= ~now
        yield y0, x0, now, int(left.sum())


def repair_picture(picture: np.ndarray, marks: list, fill, seed: int = 0, progress=None, piece=None) -> np.ndarray:
    """Replaces in place, in a float32 sRGB picture 0..1 (H, W, 3), what stands out under the marks; returns the
    mask of what was replaced. `fill(piece, hidden)` gives a piece of SIDE pixels a side with its hidden pixels
    filled (`lama()`, or a stand-in); grain as uneven as the film next to the place is put on top, drawn from `seed`.
    The replaced pixels may lie a little outside 0..1. `progress(done, total)`, in pixels, is called after every
    piece; when it raises, the work ends there: nothing was written anywhere but into `picture`.
    `piece(k, of, box, part)`, when given, is called before the first piece (k = 0, no box) and after piece k of
    `of`: `box` [x0, y0, x1, y1] is where it filled something and `part` the picture there as it is now.
    NotRepaired for a frame smaller than a piece."""
    side = SIDE
    h, w = picture.shape[:2]
    if h < side or w < side:
        raise NotRepaired(f"the frame is {w} x {h} pixels, smaller than the piece of {side} the model takes")
    mask = defects(picture, marks)
    total = int(mask.sum())
    rng = np.random.default_rng(seed)
    of = sum(1 for _ in pieces(mask)) if piece else 0
    if piece:
        piece(0, of, None, None)
    for k, (y0, x0, now, left) in enumerate(pieces(mask), 1):
        here = (slice(y0, y0 + side), slice(x0, x0 + side))
        tile, hidden = picture[here], mask[here]
        got = np.where(now[..., None], fill(tile, hidden), tile)
        # grain: as uneven as the film next to the place, less what the model gave
        ring = grow(hidden, 10) & ~grow(hidden, 2)
        share = np.maximum(blur(ring.astype(np.float32), 12), 1e-3)
        fine, gave = tile - soft(tile), got - soft(got)
        want = np.stack([blur(np.where(ring, fine[..., c] ** 2, 0), 12) / share for c in range(3)], -1)
        have = np.stack([blur(np.where(now, gave[..., c] ** 2, 0), 12) / np.maximum(blur(now.astype(np.float32), 12), 1e-3) for c in range(3)], -1)
        noise = rng.normal(size=tile.shape).astype(np.float32)
        noise -= soft(noise)
        noise /= noise.std()
        picture[here] = np.where(now[..., None], got + noise * np.sqrt(np.maximum(want - have, 0)), tile)
        if progress:
            progress(total - left, total)
        if piece:
            ys, xs = np.flatnonzero(now.any(axis=1)), np.flatnonzero(now.any(axis=0))
            box = [x0 + int(xs[0]), y0 + int(ys[0]), x0 + int(xs[-1]) + 1, y0 + int(ys[-1]) + 1]
            piece(k, of, box, picture[box[1]:box[3], box[0]:box[2]])
    return mask


def infrared_marks(shapes: list, window, dpi: int, width: int, mirror: bool, rotation: int) -> list:
    """Defects found in the infrared of a frame window (infrared.shapes: points as [pixel, line] from the window's
    first pixel and line) as marks of the frame as it is exported: mirrored, turned, in its pixels. One point: a
    Dust dot. A line of points: a Scratch stroke (the brush of the page along a hair). A checked Area is not made:
    it says that a person looked at everything inside, which nobody did."""
    across, along = frames.picture_steps(dpi, width)
    shape = develop.frame_size(window, dpi, width)
    out = []
    for s in shapes:
        points = [develop.oriented(shape, mirror, rotation, (x + 0.5) / across, (y + 0.5) / along) for x, y in s["points"]]
        out.append({"kind": "dust" if len(points) == 1 else "scratch", "r": round(max(1.5, s["r"] / max(across, along)), 1),
                    "points": [[round(float(x), 1), round(float(y), 1)] for x, y in points], "ir": True, **({"d": s["d"]} if "d" in s else {})})
    return out


def has_depth(m: dict) -> bool:
    """Whether a mark was found by irmarks.py in the infrared (local addition)."""
    return bool(m.get("ir")) and "d" in m


def marked_in(entry: dict) -> bool:
    """Whether a record holds anything a person did."""
    return bool(entry.get("marks") or entry.get("checked") or entry.get("review") or entry.get("spared"))


def inside(window, outer) -> bool:
    """Whether a window (first line, line after, first pixel, pixel after) lies in another."""
    return outer[0] <= window[0] and window[1] <= outer[1] and outer[2] <= window[2] and window[3] <= outer[3]


def searched_in(entry: dict) -> list:
    """The windows of the pass whose infrared marks a record has had, whatever became of them since."""
    out, found = [list(w) for w in entry.get("searched", [])], entry.get("infrared")
    if isinstance(found, dict):
        w = found.get("window", entry.get("window"))
        if w and list(w) not in out:
            out.append(list(w))
    return out


def kept_of(entry: dict) -> dict:
    """What a record hands on with its marks when the frame is cut anew: how the person set the infrared, and by which way of
    looking its marks were found. Local addition."""
    found = entry.get("infrared") if isinstance(entry.get("infrared"), dict) else {}
    own = {k: found[k] for k in ("level", "grow") if found.get(k) is not None}
    return {**({"infrared": {"window": None, **own}} if own else {}), **({"mould": entry["mould"]} if "mould" in entry else {}), "infrared_version": entry.get("infrared_version", 0)}


def parted(points: list, within) -> tuple[list, list]:
    """A stroke (points [x, y]) cut where it leaves a region: (the runs in it, the runs out of it), `within(x, y)` says which.
    A stroke that lies on one side whole comes back as it is; one that crosses gets points close enough to be cut at."""
    sides = {bool(within(x, y)) for x, y in points}
    if len(sides) == 1:
        return ([points], []) if sides.pop() else ([], [points])
    fine = [points[0]]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        k = max(1, int(np.ceil(max(abs(x1 - x0), abs(y1 - y0)) / 8)))
        fine += [[x0 + (x1 - x0) * i / k, y0 + (y1 - y0) * i / k] for i in range(1, k + 1)]
    runs = {True: [], False: []}
    side, run = bool(within(*fine[0])), [fine[0]]
    for p in fine[1:]:
        now = bool(within(*p))
        if now != side:
            runs[side].append(run)
            side, run = now, []
        run.append(p)
    runs[side].append(run)
    return runs[True], runs[False]


IDLE = {"step": "", "pieces": 0, "of": 0, "boxes": [], "at": 0.0, "piece_s": None}  # of a job that has not said more yet
ENDED = {"stopping": False, "stopped": False, "batch": None}  # Stop was pressed; the job ended by it; what "Repair all" did so far
# of "Repair all" and "Read all frames": how many frames it goes through and which of them it is at (1..), and the frames
# whose infrared it read, that it repaired, left alone because that was done already, found nothing marked in, and could not repair ({"frame", "why"})
BATCH = {"of": 0, "at": 0, "read": [], "repaired": [], "already": [], "unmarked": [], "failed": []}


OUTLINES = (2, 4, 8, 16, 32, 64, 128)  # pixels an outline keeps away: the page takes the one that is a few pixels on the screen


def outline(rows: np.ndarray, cols: np.ndarray, shape: tuple, gap: int) -> list:
    """The places (rows, cols) of a picture of `shape` as closed lines around them, [x0, y0, x1, y1, ...] each, `gap` pixels
    away; places nearer to each other than twice that share one. No line comes nearer than gap / 2 to a place. Needs cv2."""
    import cv2
    room = gap + 3  # a place at the side of the picture has its line outside it, not across the place
    away = np.full((shape[0] + 2 * room, shape[1] + 2 * room), 255, np.uint8)
    away[np.asarray(rows) + room, np.asarray(cols) + room] = 0
    near = (cv2.distanceTransform(away, cv2.DIST_L2, 5) <= gap + 1).astype(np.uint8)
    found, inside = cv2.findContours(near, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)[-2:]
    # a gap between places is lined too, but for the small ones: many places close together would be all lines
    found = [c for c, i in zip(found, inside[0] if inside is not None else ()) if i[3] < 0 or cv2.contourArea(c) > (6 * gap) ** 2]
    lines = [cv2.approxPolyDP(c, gap / 4, True).reshape(-1) - room for c in found]
    return [c.tolist() for c in lines if len(c) >= 6]


@contextlib.contextmanager
def held(lock, halt=None, wait=None):
    """`lock` held. While another has it `halt()` is asked again and again, and may raise; `wait()` is called once."""
    if not lock.acquire(blocking=False):
        wait and wait()
        while not lock.acquire(timeout=0.1):
            halt and halt()
    try:
        yield
    finally:
        lock.release()


class Marks:
    def __init__(self, scan, earlier: "Marks | None" = None):
        """`scan`: a scan the editor has open and loaded (openscan.Scan). `earlier`: the Marks of a scan the editor made
        of the same folder before (marks_of): the record, the locks and the job are theirs, one for the folder, so
        what a repair that still runs on the earlier scan saves is the record the page works on."""
        self.scan = scan
        self.dir = scan.dir
        self.out = self.dir / "dust-marks"
        self.file = self.out / "marks.json"
        self.fill = None  # the fill of the repair; None: the LaMa model (lama())
        self.remember = None  # whether what the fill gave is kept for the next repair (fills-N.npz); None: for the model only
        self.redone: dict = {}  # frame -> (its geometry, the marks) of the last "Redo from infrared", for the page to fetch
        self.count = len(scan.windows)
        if earlier is not None:
            self.lock, self.makings, self.mending = earlier.lock, earlier.makings, earlier.mending
            self.rooms = earlier.rooms
            self.job, self.data, self.shared = earlier.job, earlier.data, earlier.shared
            self.shared["latest"] = self
            with self.lock:
                self.rehome()
            return
        # held in this order when more than one is: mending, making(n), lock (the module's docstring says what each is for)
        self.lock, self.makings, self.mending = threading.Lock(), {}, threading.Lock()
        self.rooms = threading.BoundedSemaphore(DEVELOPING)
        self.job = {"what": "repair", "frame": 0, "running": False, "done": 0, "total": 0, "error": None, **IDLE, **ENDED}  # never another dict: shared
        # of the folder: the Marks of the scan made last (a scan keeps its own Marks itself, marks_of), the frame the page
        # asked for last (`want`) and what the pieces of the running repair put in (`crops`: piece -> PNG)
        self.shared = {"latest": self, "wanted": None, "crops": {}}
        try:
            self.data = json.loads(self.file.read_text())
            if not (isinstance(self.data, dict) and isinstance(self.data.get("frames", {}), dict)
                    and all(isinstance(e, dict) for e in self.data.get("frames", {}).values())
                    and isinstance(self.data.get("aside", []), list) and all(isinstance(e, dict) for e in self.data.get("aside", []))):
                raise ValueError("not a record of marks")
        except OSError:
            self.data = {"frames": {}}
        except ValueError:  # a damaged file, or one that is not a record of marks: keep it aside, not overwritten by the next save
            try:
                self.file.replace(self.file.with_name("marks.json.bak"))
            except OSError:
                pass
            self.data = {"frames": {}}
        self.rehome()

    def rehome(self) -> None:
        """Marks follow their frame. After a frame was taken out or put in on the Cut table the frames that were
        not touched carry other numbers: a record whose window is that of another frame now goes to that frame. A
        record in its way that fits no frame goes to "aside", and a frame whose record does not fit it takes back
        the record of its window from there."""
        try:
            place = {tuple(int(v) for v in w): str(n) for n, w in enumerate(self.scan.windows, 1)}
        except (TypeError, ValueError):
            return
        frames = self.data.setdefault("frames", {})
        aside = self.data.get("aside") or []
        home = lambda e: place.get(tuple(e["window"])) if isinstance(e.get("window"), list) else None  # noqa: E731
        out = {n: e for n, e in frames.items() if home(e) == n}
        rest = [(n, e) for n, e in frames.items() if n not in out]
        changed = False
        for n, e in list(rest):  # windows that carry another number now
            if home(e) is not None and home(e) not in out:
                out[home(e)] = e
                rest.remove((n, e))
                changed = True
        rest, aside, recut = self.follow(out, rest, aside, place)
        changed = changed or recut
        for n, e in rest:  # a record without a window, or of a window that is no more: it stays where there is room
            if n not in out:
                out[n] = e
                continue
            changed = True
            if marked_in(e):
                aside.append({"frame": int(n), **e, "left": True})
        for i in range(len(aside) - 1, -1, -1):  # the last put aside first
            n = home(aside[i])
            there = out.get(n, {})
            if n is None or home(there) == n or (marked_in(there) and "window" not in there):
                continue
            if marked_in(there):
                aside.append({"frame": int(n), **there})
            out[n] = {k: v for k, v in aside.pop(i).items() if k not in ("frame", "left")}
            changed = True
        if changed:
            self.data["frames"] = out
            self.data.pop("aside", None)
            if aside:
                self.data["aside"] = aside
            self.save()

    def follow(self, out: dict, rest: list, aside: list, place: dict) -> tuple[list, list, bool]:
        """Marks follow the film when it is cut anew: every frame of `place` ({window: number}) that has no record of its own in `out`
        gets one, of the marks that lie in its window now, out of the records of the windows that are no more: `rest` ((number,
        record)) and those rehome put into `aside` before ("left"). So a frame made larger or smaller, two frames made one and one made
        two keep their marks (asked for in issue 5, 2026-12-23). What lies in no frame waits in `aside`, and comes back when a
        frame reaches it again. The places searched in the infrared go along ("searched"), so what was rubbed out stays out.
        Returns what is left of `rest` and `aside`, and whether anything was done."""
        whole = {tuple(e["window"]) for e in aside if isinstance(e.get("window"), list) and not e.get("left")}  # the old record of that very cut returns
        free = {w: n for w, n in place.items() if n not in out and w not in whole}
        known = lambda e: isinstance(e.get("window"), list) and all(k in e for k in GEOMETRY)  # noqa: E731
        sources = [(n, e, False) for n, e in rest if known(e)] + [(str(e["frame"]), e, True) for e in reversed(aside) if e.get("left") and known(e)]
        steps = frames.picture_steps(self.scan.dpi, self.scan.width)  # pixels across, lines along
        shape = lambda w: develop.frame_size(w, self.scan.dpi, self.scan.width)  # noqa: E731
        gone, left = [], []
        for number, e, waited in sources:
            w = e["window"]
            near = [(v, n) for v, n in free.items() if min(v[1], w[1]) > max(v[0], w[0]) and min(v[3], w[3]) > max(v[2], w[2])]
            if not near:
                continue

            def film(x, y, w=w, e=e):  # a point of the old frame -> (line, pixel) of the pass
                r, c = develop.unoriented(shape(w), e["mirror"], e["rotation"], x, y)
                return w[0] + c * steps[1], w[2] + r * steps[0]

            marks, checked = e.get("marks", []), e.get("checked", [])
            for v, n in near:
                now = self.geometry(int(n))

                def point(x, y, v=v, now=now):
                    line, pixel = film(x, y)
                    return develop.oriented(shape(v), now["mirror"], now["rotation"], (pixel - v[2]) / steps[0], (line - v[0]) / steps[1])

                def within(x, y, v=v):
                    line, pixel = film(x, y)
                    return v[0] <= line < v[1] and v[2] <= pixel < v[3]

                entry = out.setdefault(n, {**now, "marks": []})
                stay, had = [], len(entry["marks"])
                for m in marks:
                    here, there = parted(m["points"], within)
                    entry["marks"] += [{**m, "points": [[round(a, 1) for a in point(x, y)] for x, y in run]} for run in here]
                    stay += [{**m, "points": [[round(a, 1) for a in p] for p in run]} for run in there]
                marks, own = stay, kept_of(e)
                if any(m.get("ir") for m in entry["marks"][had:]):  # of two frames made one, the older way of looking counts
                    entry["infrared_version"] = min(entry.get("infrared_version", own["infrared_version"]), own["infrared_version"])
                if "infrared" in own:
                    entry.setdefault("infrared", own["infrared"])
                if "mould" in own:
                    entry.setdefault("mould", own["mould"])
                spared = [{**m, "points": [[round(a, 1) for a in point(x, y)] for x, y in run]} for m in e.get("spared", []) for run in parted(m["points"], within)[0]]
                if spared:
                    entry["spared"] = entry.get("spared", []) + spared
                for b in [b for b in checked if within(b[0], b[1]) and within(b[2] - 1, b[3] - 1)]:
                    (xa, ya), (xb, yb) = point(b[0], b[1]), point(b[2], b[3])
                    entry.setdefault("checked", []).append([round(min(xa, xb)), round(min(ya, yb)), round(max(xa, xb)), round(max(ya, yb))])
                    checked = [c for c in checked if c is not b]
                seen = entry.setdefault("searched", [])
                seen += [s for s in searched_in(e) if s not in seen]
            gone.append(id(e))
            if marks or checked:
                left.append({"frame": int(number), **{k: e[k] for k in GEOMETRY}, "marks": marks, "checked": checked, **kept_of(e), "left": True})
        for n in {n for _, n in place.items() if n in out and not out[n].get("searched", True)}:
            del out[n]["searched"]
        return [(n, e) for n, e in rest if id(e) not in gone], [e for e in aside if id(e) not in gone] + left[::-1], bool(gone)

    # ---- the frame ----
    def settings(self, n: int) -> dict:
        """The settings frame n is developed with now."""
        return self.scan.look(self.scan.settings(n))

    def label(self, n: int):
        """The number on the film of frame n: what the page shows."""
        labels = getattr(self.scan, "labels", [])
        return labels[n - 1] if n <= len(labels) else n

    def geometry(self, n: int, s: dict | None = None) -> dict:
        """The frame as it is developed now: its size, the side of the film, its turn and its window in the pass."""
        rotation = int((self.settings(n) if s is None else s)["rotation"])
        return {"size": list(self.scan.final_size(n, rotation)), "mirror": bool(self.scan.mirror), "rotation": rotation,
                "window": [int(v) for v in self.scan.windows[n - 1]]}

    def kept_key(self, n: int) -> str | None:
        """The key frame-N.npy was developed under (openscan.Scan.frame_key), from frame-N.json beside it."""
        try:
            return json.loads((self.out / f"frame-{n}.json").read_text())["key"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def making(self, n: int):
        """The lock of frame n: its files frame-N.* and its infrared marks (the module's docstring)."""
        return self.makings.setdefault(n, threading.RLock())  # one for the frame whoever asks first: setdefault is one step

    def want(self, n: int):
        """The page asks for frame n: the frame wanted from now on. Returns the question whether it still is."""
        self.shared["wanted"] = n
        return lambda: self.shared["wanted"] == n

    @contextlib.contextmanager
    def room(self, wanted=None, halt=None):
        """A place to develop a frame in: DEVELOPING at a time for the folder. `wanted()`, when given, is asked
        while waiting and once more with the place in hand: Overtaken as soon as it says no, and nothing is begun.
        `halt()` is asked while waiting and may raise."""
        while not self.rooms.acquire(timeout=0.05):
            halt and halt()
            if wanted is not None and not wanted():
                raise Overtaken("another frame was opened meanwhile")
        try:
            if wanted is not None and not wanted():
                raise Overtaken("another frame was opened meanwhile")
            yield
        finally:
            self.rooms.release()

    def words(self, n: int, s: dict | None = None, wanted=None, halt=None) -> np.ndarray:
        """The frame as the export has it now, 16 bit, sRGB: kept in frame-N.npy, and developed again when the
        settings, the cut, the pass or the code are not what it was developed from. `wanted`: as in `room`, for a
        frame only the page waits for; a frame that is kept is given whatever it says. `halt()`: asked while waiting and
        as the rows are developed; when it raises, nothing of the frame is written."""
        s = self.settings(n) if s is None else s
        key = self.scan.frame_key(n, s)
        path, about = self.out / f"frame-{n}.npy", self.out / f"frame-{n}.json"
        with held(self.making(n), halt):
            self.out.mkdir(exist_ok=True)
            words = None
            if self.kept_key(n) == key:
                try:
                    words = np.load(path)
                except Exception:  # empty, cut short or not a frame at all: developed again
                    words = None
            if words is None:
                with self.room(wanted, halt):
                    grain = self.scan.grain_level(n, s) if self.scan.needs_grain(s) else None
                    words = self.scan.with_pass(lambda samples, data: develop.developed(
                        data, self.scan.windows[n - 1], self.scan.dpi, self.scan.mirror, self.scan.gains, self.scan.numbers_of(n), n, s, grain,
                        **({"progress": lambda done, total: halt()} if halt else {})))
                about.unlink(missing_ok=True)  # a crash from here on leaves a frame without a key: developed again
                with atomic.writing(path) as f:
                    np.save(f, words)
                (self.out / f"frame-{n}.jpg").unlink(missing_ok=True)
                atomic.write(about, json.dumps({"key": key}))
                self.adopt(n, key, words)
        try:
            self.fit(n, s)
        except Misfit:  # the picture is shown all the same; the page says that the marks are of another cut
            pass
        return words

    def adopt(self, n: int, key: str, words: np.ndarray) -> None:
        """The repair carried from an earlier scan of the film (joins.carry_repair, carried-* files) becomes the
        repair of frame n, just developed as `words` under `key`: only when the frame it was made of is the very same
        picture, value for value, and the marks are the ones it was made of. Then its patch is kept under the key of
        this frame, and the pictures of the Check view with the record of the repair too. Otherwise nothing is taken
        and Repair makes it again. The carried files are removed either way: this is tried once."""
        c = self.out
        files = [c / f"carried-{n}.npy", c / f"carried-{n}.json", c / f"carried-patch-{n}.npz", c / f"carried-repaired-{n}.jpg", c / f"carried-repaired-{n}.tif"]
        if not files[0].exists():
            return
        was = None
        try:
            old = json.loads(files[1].read_text())["key"]
            was = np.load(files[0], mmap_mode="r")
            same = was.shape == words.shape and was.dtype == words.dtype and np.array_equal(was, words)
            was = None  # the file is let go before it is removed
            if not same:
                return
            with self.lock:
                marks = [[m["r"], [list(p) for p in m["points"]]] for m in self.entry(n).get("marks", [])]
            sign = lambda frame: hashlib.sha1(json.dumps([REPAIR, frame, marks, *self.infrared_way(n)]).encode()).hexdigest()
            with np.load(files[2]) as kept:
                if str(kept["key"]) != sign(old):
                    return  # a patch of other marks
                patch = {k: kept[k] for k in ("rows", "cols", "words", "painted") if k in kept}
            path = c / f"patch-{n}.npz"
            with atomic.writing(path) as f:
                np.savez(f, key=np.array(sign(key)), **patch)
            with self.lock:
                done = self.entry(n).get("repaired")
                if isinstance(done, dict) and done.get("frame") == old and files[3].exists():
                    atomic.replace(files[3], c / f"repaired-{n}.jpg")
                    if files[4].exists():
                        atomic.replace(files[4], c / f"repaired-{n}.tif")
                    done["frame"] = key
                    self.save()
        except Exception:
            pass  # damaged or half carried: Repair makes the repair again
        finally:
            was = None
            for file in files:
                try:
                    file.unlink(missing_ok=True)
                except OSError:
                    pass

    def frame(self, n: int, wanted=None) -> bytes:
        """The frame for the page, a JPEG: of the frame as it is developed now, never one kept from other settings.
        One that is kept is read without waiting for anything (the module's docstring says why that is safe).
        `wanted` as in `words`: Overtaken when the frame was not developed because another one is wanted now."""
        s = self.settings(n)
        key = self.scan.frame_key(n, s)
        path = self.out / f"frame-{n}.jpg"
        if self.kept_key(n) == key:
            try:
                return path.read_bytes()
            except OSError:  # developed, the picture for the page not made yet
                pass
        with self.making(n):
            if self.kept_key(n) != key or not path.exists():
                words = self.words(n, s, wanted)
                atomic.write(path, develop.page_picture(develop.to_8bit(words), quality=93, subsampling=0))
            return path.read_bytes()

    # ---- what was marked ----
    def save(self) -> None:
        self.out.mkdir(exist_ok=True)
        atomic.write(self.file, json.dumps(self.data, indent=1))

    def entry(self, n: int) -> dict:
        return self.data["frames"].get(str(n), {})

    def marked(self, n: int) -> bool:
        """Whether anything is marked in frame n for a repair, or its mould is to be taken out. Reads no pass."""
        return bool(self.entry(n).get("marks")) or mouldwork.on(self, n)

    def fit(self, n: int, s: dict | None = None) -> None:
        """Brings the record of frame n to the frame as it is developed now. Turned or seen from the other side of
        the film since the marks were made: the points and the boxes are carried over, exactly. Cut anew: Misfit, and
        nothing is changed. A record from before the window was kept is taken for the cut of now when the size of
        its frame is the size of now. A record with nothing marked in it just takes the frame of now."""
        now = self.geometry(n, s)
        with self.lock:
            entry = self.data["frames"].get(str(n))
            if entry is None or {k: entry.get(k) for k in GEOMETRY} == now:
                return
            if "size" not in entry or not marked_in(entry):
                if isinstance(entry.get("infrared"), dict) and "window" in entry:
                    entry["infrared"].setdefault("window", entry["window"])  # of the cut it was found for, not of the new one
                entry.update(now)
                return self.save()
            mirror, rotation = entry.get("mirror", now["mirror"]), entry.get("rotation", now["rotation"])
            if (list(self.scan.final_size(n, rotation)) != list(entry["size"]) if entry.get("window") is None
                    else list(entry["window"]) != now["window"]):
                k = len(entry.get("marks", []))
                raise Misfit(f"frame {self.label(n)} was cut anew after its dust was marked: the {k} mark{'' if k == 1 else 's'} no longer fit it")
            if (mirror, rotation) != (now["mirror"], now["rotation"]):
                shape = develop.frame_size(self.scan.windows[n - 1], self.scan.dpi, self.scan.width)

                def point(x, y):
                    return develop.oriented(shape, now["mirror"], now["rotation"], *develop.unoriented(shape, mirror, rotation, x, y))

                def box(b):
                    (xa, ya), (xb, yb) = point(b[0], b[1]), point(b[2], b[3])
                    return [round(min(xa, xb)), round(min(ya, yb)), round(max(xa, xb)), round(max(ya, yb))]

                for m in entry.get("marks", []) + entry.get("spared", []):
                    m["points"] = [[round(v, 1) for v in point(x, y)] for x, y in m["points"]]
                if "checked" in entry:
                    entry["checked"] = [box(b) for b in entry["checked"]]
                for v in entry.get("review", []):
                    v["box"] = box(v["box"])
            entry.update(now)
            self.save()

    def fresh(self, n: int, s: dict | None = None) -> None:
        """Before new marks are kept for frame n: a record made on another cut of the frame goes to "aside" in
        marks.json, and the frame starts with an empty one."""
        try:
            self.fit(n, s)
        except Misfit:
            now = self.geometry(n, s)
            with self.lock:
                old = self.data["frames"].pop(str(n), None)
                if old is not None:
                    self.data.setdefault("aside", []).append({"frame": n, **old})
                self.data["frames"][str(n)] = {**now, "marks": []}
                self.save()

    def is_repaired(self, n: int, s: dict | None = None) -> bool:
        """Whether repaired-N.jpg is the repair of the frame as it is developed now."""
        key = (self.entry(n).get("repaired") or {}).get("frame")
        return bool(key) and (self.out / f"repaired-{n}.jpg").exists() and key == self.scan.frame_key(n, self.settings(n) if s is None else s)

    def is_current(self, n: int) -> bool:
        """Whether the repair of the page is that of frame n as it is developed and marked now: what "Repair all" passes
        over, but for a frame whose infrared it reads first. The patch says so (its key); the record of the pictures has to be of that patch, which the export may have
        made since for other marks. Local addition."""
        s = self.settings(n)
        done = self.entry(n).get("repaired")
        if not self.is_repaired(n, s):
            return False
        try:
            self.fit(n, s)
            marks, key = self.patch_key(n, s)
            with np.load(self.out / f"patch-{n}.npz") as kept:  # its values are not read, the head of the rows says how many: this is asked for every frame, often
                if str(kept["key"]) != key:
                    return False
                with kept.zip.open("rows.npy") as f:
                    np.lib.format.read_magic(f)
                    pixels, = np.lib.format.read_array_header_1_0(f)[0]
                return (done.get("marks"), done.get("pixels")) == (len(marks), pixels)
        except Exception:  # no patch, a damaged one, or marks of another cut
            return False

    def repair_state(self, n: int) -> str | None:
        """What the pictures of the frames say of the repair of frame n: "current" (`is_current`: "Repair all" passes over
        it), "changed" (repaired once, but the marks or the settings are others now: to be repaired again), or None: not
        repaired, or nothing marked in it any more. Local addition."""
        if not self.marked(n):
            return None
        return "current" if self.is_current(n) else "changed" if self.entry(n).get("repaired") else None

    def repair_states(self) -> dict:
        return {n: self.repair_state(n) for n in range(1, self.count + 1)}

    def to_repair(self, states: dict) -> list:
        """The frames "Repair all" would repair now: marked, and not repaired as they are marked and developed now. Not one whose marks
        are of another cut (`fit` says so, and this writes nothing). `states`: `repair_states`. Local addition."""
        def of_now(n):
            window = self.entry(n).get("window")
            return window is None or list(window) == self.geometry(n)["window"]
        return [n for n, state in states.items() if state != "current" and self.marked(n) and of_now(n)]

    def kept(self, n: int) -> dict:
        s = self.settings(n)
        try:
            self.fit(n, s)
        except Misfit as e:  # the marks are of another cut: the page starts over, the record stays until something new is kept
            note = {"misfit": str(e)}
        else:
            note = {}
        note["infrared_read"] = self.infrared_read(n, s)  # nothing is read here: the person asks for it
        if "misfit" in note:
            return {"marks": [], "checked": [], "review": [], "repaired": None, "mould_can": mouldwork.able(self), **note}
        if self.infrared_waits(n):
            note["infrared_bw"] = True
        e = self.entry(n)
        return {"marks": e.get("marks", []), "checked": e.get("checked", []), "review": e.get("review", []),
                "repaired": e.get("repaired") if self.is_repaired(n, s) else None, "infrared_level": self.infrared_level(n),
                "infrared_grow": self.infrared_grow(n), "infrared_old": self.infrared_old(n),
                "mould": mouldwork.setting(self, n), "spared": e.get("spared", []), "mould_can": mouldwork.able(self), **note}

    # ---- dust from the infrared picture of a 135i scan ----
    def infrared_map(self):
        """infrared.raw of the scan (lines x width), or None: no such file (every scan of an OpticFilm 135), or not
        of the size of the pass."""
        try:
            lines = (self.dir / "pass.raw").stat().st_size // (self.scan.width * 6)
        except OSError:
            return None
        return infrared.stored(self.dir, self.scan.width, lines)

    def has_infrared(self) -> bool:
        return self.infrared_map() is not None

    def infrared_on(self) -> bool:
        """Whether "Infrared capture" is on in the settings of the scans folder this scan lies in."""
        return scanner.infrared_choice(self.dir.parent)["capture"]

    def infrared_found(self, n: int, s: dict | None = None) -> list:
        """What the infrared shows as dust in frame n, as marks of the frame as it is developed now. Reads the
        window of the frame only. ValueError when the scan has no infrared picture."""
        ir = self.infrared_map()
        if ir is None:
            raise ValueError("this scan has no infrared picture")
        now = self.geometry(n, s)
        window, dpi = self.scan.windows[n - 1], self.scan.dpi
        listed = self.scan._listed() if hasattr(self.scan, "_listed") else []
        own = next((f for f in listed if isinstance(f, dict) and f.get("number") == self.label(n)), {})
        if own.get("infrared_dpi") != 1200 and irmarks.usable(dpi, self.scan.width):  # local addition: irmarks.py
            kept = self.infrared_look(n, s)
            level = self.infrared_level(n) or kept["level"]
            return [m for m in kept["marks"] if m["d"] >= level]
        levels = {"levels": infrared.LOW_LEVELS} if own.get("infrared_dpi") == 1200 else {}  # an 8200i's quick infrared pass
        mask = self.scan.with_pass(lambda _, data: infrared.window_mask(data, ir, window, frames.shift(dpi), **levels))
        del ir
        return infrared_marks(infrared.shapes(mask), window, dpi, self.scan.width, now["mirror"], now["rotation"])

    # local addition (Film-scanner, 2026-12-22): how dark every place is, the picture for the page, the level the person set
    def infrared_level(self, n: int) -> float | None:
        """The least light a place must hold back to be marked in frame n, percent, as the person set it; None: not set."""
        done = self.entry(n).get("infrared")
        level = done.get("level") if isinstance(done, dict) else None
        return float(level) if isinstance(level, (int, float)) and level > 0 else None

    def infrared_grow(self, n: int) -> int:
        """How many pixels around a place of the infrared are replaced with it, as the person set it (else irmarks.GROW)."""
        done = self.entry(n).get("infrared")
        grow = done.get("grow") if isinstance(done, dict) else None
        return max(0, min(irmarks.MOST_GROW, int(grow))) if isinstance(grow, (int, float)) else irmarks.GROW

    def infrared_way(self, n: int) -> list:
        """What the repair of frame n hangs on beside its marks, for the key of the patch: [] unless it goes by the pixels
        of the infrared."""
        if not irmarks.usable(self.scan.dpi, self.scan.width) or not any(has_depth(m) for m in self.entry(n).get("marks", [])) or not self.has_infrared():
            return mouldwork.way(self, n)
        return [["infrared", irmarks.VERSION, self.infrared_level(n), self.infrared_grow(n)], *mouldwork.way(self, n)]

    def infrared_mask(self, n: int, s: dict | None = None) -> np.ndarray | None:
        """The pixels of frame n, as it is developed now, that the repair replaces for the infrared marks that are left in
        it: what is dark in the infrared under each, `infrared_grow` pixels wider. None: no such marks."""
        if not self.infrared_way(n):
            return None
        with self.lock:
            marks = [m for m in self.entry(n).get("marks", []) if has_depth(m)]
        if not marks:
            return None
        look = self.infrared_look(n, s)
        with np.load(self.out / f"infrared-{n}.npz") as kept:
            depth = kept["depth"]
        h, w = depth.shape
        under = np.zeros((h, w), dtype=bool)
        for m in marks:
            r = m["r"] + 1  # the places were rounded
            xs, ys = [p[0] for p in m["points"]], [p[1] for p in m["points"]]
            x0, x1 = max(0, int(min(xs) - r) - 1), min(w, int(max(xs) + r) + 2)
            y0, y1 = max(0, int(min(ys) - r) - 1), min(h, int(max(ys) + r) + 2)
            if x1 > x0 and y1 > y0:
                under[y0:y1, x0:x1] |= brushed({**m, "r": r}, x0, y0, x1 - x0, y1 - y0)
        # marks that came along from another cut may be paler than the level found for this one
        level = min([self.infrared_level(n) or look["level"], *(m["d"] for m in marks)])
        return irmarks.replaced(depth, level, under, self.infrared_grow(n))

    def infrared_look(self, n: int, s: dict | None = None) -> dict:
        """What irmarks.look finds in frame n as it is developed now: {"marks": every place that may be dust, with "d", the
        most light it holds back in percent, "level", "least", "noise", "place", "shown"}. Kept in infrared-N.json with
        its picture, infrared-N.jpg, and its depth (irmarks.look), infrared-N.npz, until the pass, the infrared, the cut or the turn is another."""
        now, about, path = self.geometry(n, s), self.out / f"infrared-{n}.json", self.out / f"infrared-{n}.jpg"
        files = [(p.stat().st_size, p.stat().st_mtime_ns) for p in (self.dir / "pass.raw", self.dir / infrared.FILE)]
        key = hashlib.sha1(json.dumps([irmarks.VERSION, now, files]).encode()).hexdigest()
        with self.making(n):
            try:
                kept = json.loads(about.read_text())
                if kept["key"] == key and path.exists() and zipfile.is_zipfile(path.with_suffix(".npz")):
                    return kept
            except (OSError, ValueError, KeyError, TypeError):
                pass
            ir = self.infrared_map()
            if ir is None:
                raise ValueError("this scan has no infrared picture")
            window, dpi = self.scan.windows[n - 1], self.scan.dpi
            got = self.scan.with_pass(lambda _, data: irmarks.look(data, ir, window, dpi, frames.shift(dpi)))
            del ir
            picture = Image.fromarray(np.ascontiguousarray(irmarks.shown(got.pop("picture")).T))  # rows across the film, as the frame is developed
            depth = np.ascontiguousarray(got.pop("depth").T)
            height, width = develop.frame_size(window, dpi, self.scan.width)
            if picture.size != (width, height):
                picture = picture.resize((width, height), Image.BOX)
                (a, b), (h, w) = (depth.shape[0] // height, depth.shape[1] // width), (height, width)
                depth = depth[:h * a, :w * b].reshape(h, a, w, b).max(axis=(1, 3))
            self.out.mkdir(exist_ok=True)
            about.unlink(missing_ok=True)
            with atomic.writing(path) as f:
                Image.fromarray(np.ascontiguousarray(develop.orient(np.asarray(picture), now["mirror"], now["rotation"]))).save(f, "JPEG", quality=93)
            with atomic.writing(path.with_suffix(".npz")) as f:
                bent = got.pop("bent")  # for mould.py: a line each of the window and its margin, none where there is no bend
                np.savez_compressed(f, depth=np.ascontiguousarray(develop.orient(depth, now["mirror"], now["rotation"])), bent=np.zeros((0, 4), np.float32) if bent is None else bent)
            kept = {"key": key, "grow": irmarks.GROW, "most_grow": irmarks.MOST_GROW, "shown": list(irmarks.SHOWN), "marks": infrared_marks(got.pop("places"), window, dpi, self.scan.width, now["mirror"], now["rotation"]), **got}
            atomic.write(about, json.dumps(kept))
            return kept

    def infrared_bent(self, n: int) -> np.ndarray | None:
        """How the infrared of frame n is bent, as the `infrared_look` before this found it; None: looked at before 2026-12-25, when it was not kept, or the file is unreadable."""
        try:
            with np.load(self.out / f"infrared-{n}.npz") as kept:
                return kept["bent"] if "bent" in kept else None
        except (OSError, ValueError, zipfile.BadZipFile):
            return None

    def infrared_untouched(self, n: int) -> bool:
        """Whether frame n still has just what was put in by an earlier way of looking (irmarks.VERSION; none: before it was
        there), with no level set by the person and nothing repaired from it."""
        entry = self.entry(n)
        marks, done = entry.get("marks") or [], entry.get("infrared")
        return (irmarks.usable(self.scan.dpi, self.scan.width) and bool(marks) and isinstance(done, dict) and done.get("places") == len(marks)
                and not entry.get("repaired") and self.infrared_level(n) is None and self.infrared_old(n) and all(m.get("ir") for m in marks))

    def infrared_old(self, n: int) -> bool:
        """Whether infrared marks of frame n come from an earlier way of looking: they may lie beside the dust."""
        entry = self.entry(n)
        return (irmarks.usable(self.scan.dpi, self.scan.width) and entry.get("infrared_version") != irmarks.VERSION
                and any(m.get("ir") for m in entry.get("marks") or []))

    def infrared_done(self, n: int, s: dict | None = None) -> bool:
        """Whether the infrared marks were put in for frame n as it is cut now ("infrared" of its record names the
        window; a record from before the window was named there: its own window)."""
        return self._infrared_of_cut(n, s) and not self.infrared_untouched(n)

    def _infrared_of_cut(self, n: int, s: dict | None = None) -> bool:
        entry, now = self.entry(n), self.geometry(n, s)["window"]
        done = entry.get("infrared")
        if isinstance(done, dict) and done.get("window", entry.get("window")) == now:
            return True
        return entry.get("window") == now and any(inside(now, w) for w in entry.get("searched", []))

    def infrared_read(self, n: int, s: dict | None = None) -> bool | None:
        """Whether the infrared of frame n was read for the cut of now; None: there is none, or the film is black and white
        ("Redo from infrared" is for that). Marks of an earlier way of looking count as read. Local addition."""
        if self._infrared_of_cut(n, s):
            return True
        return None if getattr(self.scan, "bw", False) or not self.has_infrared() else False

    def infrared_settled(self, n: int, s: dict | None = None) -> bool:
        """Whether there are no infrared marks to put in for frame n by itself (`infrared_once`)."""
        return bool(self.infrared_done(n, s) or getattr(self.scan, "bw", False) or not self.has_infrared() or not self.infrared_on())

    def infrared_waits(self, n: int) -> bool:
        """Whether the infrared marks of frame n are held back only because the film is black and white."""
        return bool(getattr(self.scan, "bw", False)) and not self.infrared_done(n) and self.has_infrared() and self.infrared_on()

    def infrared_once(self, n: int, s: dict | None = None, asked: bool = False) -> int | None:
        """Puts the infrared marks into the record of frame n if that was never done for the frame as it is cut
        now, and returns how many; None when there is nothing to do: done for this cut before (whatever the person
        has made of the marks since), no infrared picture, switched off in the settings, or black and white film
        (silver is as dark in infrared as dust; see the module's docstring). A record of another cut that has marks
        goes to "aside" (`fresh`). `asked`: the person pressed Read: done whatever the settings say."""
        nothing = lambda: (self.infrared_done(n, s) or getattr(self.scan, "bw", False) or not self.has_infrared()) if asked else self.infrared_settled(n, s)  # noqa: E731
        if nothing():  # asked before the lock: the marks of a frame that is being developed do not wait for it
            return None
        with self.making(n):
            if nothing():
                return None
            found = self.infrared_found(n, s)
            self.fresh(n, s)
            now = self.geometry(n, s)
            with self.lock:
                entry = self.data["frames"].setdefault(str(n), {})
                if "size" not in entry:
                    entry.update(now)
                if entry.get("searched") and not self.infrared_old(n):  # the frame was cut anew and its marks came along: only what lies where nobody looked yet
                    found = [m for m in found if not any(self.lies_in(m, now, w) for w in entry["searched"])]
                    entry["marks"] = entry.get("marks", []) + found
                else:
                    entry["marks"] = [m for m in entry.get("marks", []) if not m.get("ir")] + found
                was = entry.get("infrared") or {}  # what the person set stays
                entry["infrared"] = {"places": len(found), "window": now["window"], **{k: was[k] for k in ("level", "grow") if was.get(k) is not None}}
                entry["infrared_version"] = irmarks.VERSION
                self.save()
            return len(found)

    def infrared_unread(self, numbers) -> None:
        """The pictures of these frames were moved under their marks (strips.py): their infrared is to be read again. What
        the person set for it stays; reading puts the new marks in the place of the old."""
        with self.lock:
            read = [e for e in map(self.entry, numbers) if isinstance(e.get("infrared"), dict) or e.get("searched")]
            for e in read:
                e.pop("searched", None)
                if isinstance(e.get("infrared"), dict):
                    e["infrared"]["window"] = None
            if read:
                self.save()

    def lies_in(self, mark: dict, now: dict, window) -> bool:
        """Whether the middle of a mark of a frame (`now`: its geometry) lies in a window of the pass."""
        across, along = frames.picture_steps(self.scan.dpi, self.scan.width)
        x, y = mark["points"][len(mark["points"]) // 2]
        r, c = develop.unoriented(develop.frame_size(now["window"], self.scan.dpi, self.scan.width), now["mirror"], now["rotation"], x, y)
        line, pixel = now["window"][0] + c * along, now["window"][2] + r * across
        return window[0] <= line < window[1] and window[2] <= pixel < window[3]

    def infrared_redo(self, n: int) -> None:
        """The job of "Redo from infrared": the marks found now, kept for the page to fetch (`redone`). The record
        is not touched: the page puts them in the place of its infrared marks and keeps the lot, so Undo works."""
        self.redone = {n: (self.geometry(n), self.infrared_found(n))}

    def put(self, n: int, body: dict) -> None:
        def box(b):
            x0, y0, x1, y1 = (float(v) for v in b)
            return [round(min(x0, x1)), round(min(y0, y1)), round(max(x0, x1)), round(max(y0, y1))]

        def one(m):
            out = {"kind": m["kind"], "r": round(float(m.get("r", 4)), 1),
                   "points": [[round(float(x), 1), round(float(y), 1)] for x, y in m["points"]]}
            if m.get("ir"):
                out["ir"] = True
                if isinstance(m.get("d"), (int, float)):
                    out["d"] = round(float(m["d"]), 1)
            return out

        marks = [one(m) for m in body["marks"] if m.get("kind") in KINDS and m.get("points")]
        checked = [b for b in map(box, body.get("checked", [])) if b[2] - b[0] >= 8 and b[3] - b[1] >= 8]
        review = [{"box": box(v["box"]), "verdict": v["verdict"]} for v in body.get("review", []) if v.get("verdict") in ("good", "bad")]
        self.fresh(n)  # the page marks the frame as it is developed now
        now = self.geometry(n)
        with self.lock:
            entry = self.data["frames"].setdefault(str(n), {})
            if "size" not in entry:  # a new record says at once which frame its marks are of
                entry.update(now)
            if body.get("read") is False and self._infrared_of_cut(n):  # read since the page got its marks: they are not lost to a stroke
                marks += [m for m in entry.get("marks", []) if m.get("ir")]
            if marks != entry.get("marks"):  # else as they are written already: a browser sends 0 for -0.0, and the repair kept for them would not be known as theirs (patch_key)
                entry["marks"] = marks
            if body.get("anew") is True:  # the page has put marks found now in the place of the old ones
                entry["infrared_version"] = irmarks.VERSION
                if not self._infrared_of_cut(n):  # black and white film: "Redo from infrared" is its first reading
                    entry["infrared"] = {**(entry.get("infrared") or {}), "places": sum(1 for m in marks if m.get("ir")), "window": now["window"]}
            if isinstance(entry.get("infrared"), dict) and "level" in body:  # None: the one that is found
                entry["infrared"].pop("level", None)
                if isinstance(body["level"], (int, float)) and 0 < body["level"] < 100:
                    entry["infrared"]["level"] = round(float(body["level"]), 1)
            if isinstance(entry.get("infrared"), dict) and "grow" in body:
                entry["infrared"].pop("grow", None)
                if isinstance(body["grow"], (int, float)) and 0 <= body["grow"] <= irmarks.MOST_GROW:
                    entry["infrared"]["grow"] = int(body["grow"])
            if "checked" in body:
                entry["checked"] = checked
            if "review" in body:
                entry["review"] = review
            mouldwork.put(entry, body)
            self.save()

    # ---- the negative of a frame, turned as the frame is now ----
    def negative(self, n: int) -> np.ndarray:
        x0, x1, y0, y1 = self.scan.windows[n - 1]
        picture = self.scan.with_pass(lambda _, data: negative.window(data, x0, x1, y0, y1, self.scan.dpi, False, self.scan.gains))
        return np.ascontiguousarray(develop.orient(picture, self.scan.mirror, self.geometry(n)["rotation"]))

    # ---- the jobs: one at a time, the page polls `job` ----
    def start(self, what: str, n: int, batch: dict | None = None, wait: bool = False) -> bool:
        """False when one runs already. `wait`: the caller's own thread does it (app/rollwork.py)."""
        with self.lock:
            if self.job["running"]:
                return False
            self.job.update({"what": what, "frame": n, "running": True, "done": 0, "total": 0, "error": None, **IDLE, "boxes": [], "at": time.monotonic(),
                             **ENDED, "batch": batch})
            if what == "repair":
                self.shared["crops"] = {}  # those of the repair before were for the page to show until that repair was there
        if wait:
            self._run(what, n)
        else:
            threading.Thread(target=self._run, args=(what, n), daemon=True).start()
        return True

    def start_repair(self, n: int) -> bool:
        return self.start("repair", n)

    def start_all(self, wait: bool = False) -> bool:
        """"Repair all" of the page (`repair_all`)."""
        return self.start("repair", 0, dict(BATCH), wait)

    def start_read(self, n: int | None = None, wait: bool = False) -> bool:
        """"Read this frame", or with no number "Read all frames" (`read_all`)."""
        return self.start("read", n or 0, None if n else dict(BATCH), wait)

    def stop(self) -> bool:
        """Stop: the running repair of the page, or its reading of the infrared, ends at its next question (`halt`). False when there is none to stop."""
        with self.lock:
            asked = self.job["running"] and self.job["what"] in ("repair", "read", "mould")
            if asked:
                self.job["stopping"] = True
            return asked

    def halt(self) -> None:
        """What the job of the page asks all the way through: raises when Stop was pressed."""
        if self.job["stopping"]:
            raise Stopped("stopped")

    def _run(self, what: str, n: int) -> None:
        import traceback
        try:
            if what == "repair" and self.job["batch"] is not None:
                self.repair_all()
            elif what == "repair":
                self.repair(n)
            elif what == "read" and self.job["batch"] is not None:
                self.read_all()
            elif what == "read":
                self.step("infrared")
                self.infrared_once(n, asked=True)
            elif what == "mould":
                self.step("mould")
                mouldwork.look(self, n, halt=self.halt)
            else:
                self.infrared_redo(n)
        except Stopped:
            self.job["stopped"] = True
        except Exception as e:  # shown by the page
            traceback.print_exc()
            self.job["error"] = f"{type(e).__name__}: {e}"
        self.job["running"] = False

    def step(self, name: str) -> None:
        """What the running job is at, for the page."""
        self.job["step"], self.job["at"] = name, time.monotonic()

    # ---- the repair ----
    def patch_key(self, n: int, s: dict) -> tuple[list, str]:
        """The marks of frame n and the key a patch of them is kept under (patch-N.npz)."""
        with self.lock:
            marks = [{"r": m["r"], "points": [list(p) for p in m["points"]]} for m in self.entry(n).get("marks", [])]
        key = hashlib.sha1(json.dumps([REPAIR, self.scan.frame_key(n, s), [[m["r"], m["points"]] for m in marks], *self.infrared_way(n)]).encode()).hexdigest()
        return marks, key

    def kept_patch(self, n: int, s: dict) -> dict | None:
        """The patch kept for frame n as it is now ({"rows", "cols", "words"} as `patch` gives), or None when there is
        none, it is of other marks or settings, or the marks are of another cut. Makes nothing, takes no lock."""
        try:
            self.fit(n, s)
            marks, key = self.patch_key(n, s)
            if not self.marked(n):
                return None
            with np.load(self.out / f"patch-{n}.npz") as kept:
                if str(kept["key"]) == key:
                    return {"rows": kept["rows"], "cols": kept["cols"], "words": kept["words"]}
        except Exception:
            pass
        return None

    def repaired_outline(self, n: int, gap: int) -> list | None:
        """`outline` of what the repaired picture of frame n (repaired-N.jpg) shows repaired; None when there is no such
        repair, or its patch was made anew since (by an export, of other marks). Local addition."""
        s = self.settings(n)
        done = self.entry(n).get("repaired")
        if not self.is_repaired(n, s):
            return None
        try:
            with np.load(self.out / f"patch-{n}.npz") as kept:
                rows, cols = kept["rows"], kept["cols"]
                count, painted = len(rows), kept["painted"] if "painted" in kept else None
            if painted is not None:  # where light was given back is no place of the repair to draw a line around: the page tints it
                rows, cols = rows[painted], cols[painted]
        except Exception:
            return None
        if count != done.get("pixels"):
            return None
        w, h = self.geometry(n, s)["size"]
        return outline(rows, cols, (h, w), gap)

    def remembered(self, n: int, fill):
        """`fill` with a memory, and what keeps that memory: (fill, keep). What the fill gave for a piece is kept
        in fills-N.npz under a hash of the piece and of what was hidden in it; asked with the very same piece
        again, the kept values are put into it and the fill is not called. Only the hidden pixels are kept, and
        only they are ever taken from what a fill gives (repair_picture). `keep()` writes the fills of this
        repair, and no others: the file does not grow with the repairs; `keep(True)`, of one that was stopped, those it
        did not come to as well."""
        path = self.out / f"fills-{n}.npz"
        about = json.dumps([FILLS, REPAIR, SIDE, [model_file().stat().st_size, model_file().stat().st_mtime_ns] if self.fill is None else None])
        old, used = {}, {}
        try:
            with np.load(path) as kept:
                if str(kept["about"]) == about:
                    old = {k: kept[k] for k in kept.files if k != "about"}
        except Exception:  # none yet, of another model or version, or damaged: the fill is asked
            pass

        def with_memory(tile: np.ndarray, hidden: np.ndarray) -> np.ndarray:
            key = "f" + hashlib.sha1(np.ascontiguousarray(tile).tobytes() + np.packbits(hidden).tobytes()).hexdigest()
            got = used.get(key, old.get(key))
            if got is None or got.shape != (int(hidden.sum()), tile.shape[2]):
                out = fill(tile, hidden)
                used[key] = np.ascontiguousarray(out[hidden])
                return out
            used[key] = got
            out = tile.astype(got.dtype)
            out[hidden] = got
            return out

        def keep(stopped: bool = False) -> None:
            try:
                self.out.mkdir(exist_ok=True)
                with atomic.writing(path) as f:
                    np.savez(f, about=np.array(about), **({**old, **used} if stopped else used))
            except OSError:  # no memory then: the next repair asks the fill for every piece
                pass

        return with_memory, keep

    def patch(self, n: int, s: dict, frame, progress=None, piece=None, step=None, halt=None) -> dict | None:
        """What the repair replaces in frame n developed with the settings `s`: {"rows", "cols": the places,
        "words": their 16-bit sRGB values, "marks": how many marks, "made": whether it was made just now}; None when
        nothing is marked. Kept in patch-N.npz under a key of the frame, the marks and REPAIR: asked for again, it is
        read back, and neither the model nor `frame` is touched. `frame()` gives the frame developed with `s`, 16 bit,
        sRGB, mirrored and turned; it is called only when the repair has to be made. `progress(done, total)` as in
        repair_picture, and so is `piece`. `step(name)` is told what is begun: "waiting" (another repair of the folder
        runs, that of an export), "model" (it is loaded), "mending". `halt()` is asked while waiting, between the steps
        and after every run of the model: when it raises (Stopped), no patch is written.
        Misfit when the marks are of another cut; NotRepaired when the repair cannot be made."""
        with held(self.mending, halt, step and (lambda: step("waiting"))):
            halt and halt()
            self.fit(n, s)
            marks, key = self.patch_key(n, s)
            if not self.marked(n):
                return None
            path = self.out / f"patch-{n}.npz"
            try:
                with np.load(path) as kept:
                    if str(kept["key"]) == key:
                        return {"rows": kept["rows"], "cols": kept["cols"], "words": kept["words"], "marks": len(marks), "made": False, "mould": "painted" in kept}
            except Exception:  # missing, cut short or damaged: made again
                pass
            step and step("model")
            fill, keep = self.fill or lama(), None
            if self.fill is None if self.remember is None else self.remember:
                fill, keep = self.remembered(n, fill)
            words = frame()
            halt and halt()
            step and step("mending")
            while True:
                laid = mouldwork.laid(self, n, s, words, step, halt)  # its threads taken out, and what is left for the model
                step and laid and step("mending")
                also = laid[1] if laid else self.infrared_mask(n, s)
                with self.lock:
                    marks_by_hand = [m for m in self.entry(n).get("marks", []) if not has_depth(m)]
                now, sign = self.patch_key(n, s)
                if not self.marked(n):
                    return None
                if sign == key:
                    break
                marks, key = now, sign  # marked on meanwhile: the patch is of the marks it is made from, and its key says which
            picture = (laid[0] if laid else words).astype(np.float32)
            picture /= 65535
            if halt:
                told = progress

                def progress(done, total):
                    told and told(done, total)
                    halt()
            try:
                if also is not None:  # the marks of the infrared are repaired by its own pixels, the others as ever
                    mask = also | defects(picture, marks_by_hand)
                    mend.repair(picture, mask, fill, n, progress, piece)
                else:
                    mask = repair_picture(picture, marks, fill, n, progress, piece)
            except Stopped:
                keep and keep(True)
                raise
            keep and keep()
            rows, cols = np.nonzero(mask | (laid[0] != words).any(axis=-1) if laid else mask)
            painted = {"painted": mask[rows, cols]} if laid else {}
            words = np.round(np.clip(picture[rows, cols], 0, 1) * 65535).astype("<u2")
            del picture
            self.out.mkdir(exist_ok=True)
            with atomic.writing(path) as f:
                np.savez(f, key=np.array(key), rows=rows.astype(np.int32), cols=cols.astype(np.int32), words=words, **painted)
            return {"rows": rows, "cols": cols, "words": words, "marks": len(marks), "made": True, "mould": bool(laid)}

    def mend(self, n: int, s: dict, words: np.ndarray, space: str | None, frame, progress=None) -> bool:
        """Puts the repair of frame n into `words`, in place: the frame developed with `s` as it is about to be
        written, 16 bit, mirrored and turned, burned into `space` ("prophoto", else sRGB). False when nothing is
        marked. `frame` and `progress` as in `patch`, which also says what is raised."""
        p = self.patch(n, s, frame, progress)
        if p is None:
            return False
        words[p["rows"], p["cols"]] = develop.reburned(p["words"], space)
        return True

    def repair(self, n: int) -> None:
        """The Repair of the page: the frame as it is developed now with its patch laid in, as repaired-N.tif and
        repaired-N.jpg.
        `job` says what it is at ("step": developing, waiting, model, mending, writing) and how far, piece by piece.
        Stopped when Stop was pressed before the patch was made: then nothing was written."""
        s = self.settings(n)
        self.halt()
        self.step("developing")
        words = self.words(n, s, halt=self.halt)
        began = [0.0]

        def progress(done, total):
            self.job["done"], self.job["total"] = done, total

        def piece(k, of, box, part):
            now = time.monotonic()
            if not k:
                began[0] = now
            else:  # what the piece put in, as the page will see it in the repaired frame: shown there until that one comes
                boxes, parts = (box, part) if isinstance(part, list) else ([box], [part])  # mend.py: several places to a run
                for i, one in enumerate(parts, len(self.job["boxes"]) + 1):
                    self.shared["crops"][i] = develop.page_picture(develop.to_8bit(np.round(np.clip(one, 0, 1) * 65535).astype("<u2")), "PNG", compress_level=1)
                self.job["boxes"] = self.job["boxes"] + boxes
                self.job["piece_s"] = round((now - began[0]) / k, 2)
            self.job["pieces"], self.job["of"], self.job["at"] = k, of, now

        def same() -> None:
            # The editor may have opened the folder again meanwhile, with another cut: this is the repair of the frame
            # as it was, and record n may be that of another frame now.
            now = self.shared["latest"].scan.windows
            if n > len(now) or [int(v) for v in now[n - 1]] != [int(v) for v in self.scan.windows[n - 1]]:
                raise NotRepaired(f"frame {self.label(n)} was cut anew while it was repaired: press Repair again")

        p = self.patch(n, s, lambda: words, progress, piece, self.step, self.halt)
        if p is None:
            raise ValueError("nothing is marked in this frame")
        same()
        self.step("writing")
        words[p["rows"], p["cols"]] = p["words"]
        h, w = words.shape[:2]
        tiff.write(self.out / f"repaired-{n}.tif", w, h, (np.ascontiguousarray(row).tobytes() for row in words),
                   develop.pitch_dpi(self.scan.dpi, self.scan.width), None, develop.tiff_profile("srgb"))
        atomic.write(self.out / f"repaired-{n}.jpg", develop.page_picture(develop.to_8bit(words), quality=93, subsampling=0))
        with self.lock:
            same()
            entry = self.data["frames"].setdefault(str(n), {})
            entry["repaired"] = {"marks": p["marks"], "pixels": int(len(p["rows"])), "frame": self.scan.frame_key(n, s),
                                 **({"mould": mouldwork.setting(self, n)["strength"]} if p.get("mould") else {"grow": self.infrared_grow(n)} if any(w[0] == "infrared" for w in self.infrared_way(n)) else {})}
            entry["review"] = [v for v in entry.get("review", []) if v["verdict"] == "good"]  # what was bad is to be looked at again
            self.save()

    def read_all(self) -> None:
        """"Read all frames": the infrared of every frame that was not read for its cut of now (`infrared_once`), in their
        order. What the person marked stays, and a frame that was read is not read again. Local addition."""
        def add(kind, what):
            self.job["batch"] = {**self.job["batch"], kind: self.job["batch"][kind] + [what]}

        todo = [n for n in range(1, self.count + 1) if self.has_infrared() and not getattr(self.scan, "bw", False) and not self.infrared_done(n)]
        self.job["batch"] = {**self.job["batch"], "of": len(todo), "already": [n for n in range(1, self.count + 1) if n not in todo and self.infrared_read(n)]}
        for at, n in enumerate(todo, 1):
            self.halt()
            self.job["frame"] = n
            self.job["batch"] = {**self.job["batch"], "at": at}
            self.step("infrared")
            try:
                self.shared["latest"].infrared_once(n, asked=True)
                add("read", n)
            except Exception as e:
                import traceback
                traceback.print_exc()
                add("failed", {"frame": n, "why": str(e) or type(e).__name__})

    def repair_all(self) -> None:
        """The "Repair all" of the page: `repair` for every frame in its order, but those that are repaired as they are
        marked now. Only what is marked is repaired: the infrared is never read here (the person's choice, 2026-12-22), so a
        frame with nothing marked is passed over, and marks of another cut are not put aside. A frame that cannot be
        repaired is noted and the next one is gone on to. `job["batch"]` says how far it is (BATCH; always a new dict: the
        page reads it meanwhile). Local addition."""
        def say(**now):
            self.job["batch"] = {**self.job["batch"], **now}

        def add(kind, what):
            say(**{kind: self.job["batch"][kind] + [what]})

        self.step("looking")
        todo = []
        for n in range(1, self.count + 1):
            self.halt()
            if self.is_current(n):
                add("already", n)
            else:
                todo.append(n)
        say(of=len(todo))
        if todo:  # without the model no frame can be repaired: said once, before any is developed
            self.step("model")
            self.fill or lama()
        for at, n in enumerate(todo, 1):
            self.halt()
            self.shared["crops"] = {}
            self.job.update({"frame": n, "done": 0, "total": 0, **IDLE, "boxes": [], "at": time.monotonic()})
            say(at=at)
            marks = self.shared["latest"]  # the scan may have been opened anew meanwhile (another film, a calibration)
            try:
                if n > marks.count:
                    raise NotRepaired("the film was cut anew meanwhile: this frame is no more")
                marks.fit(n)
                if not marks.marked(n):
                    add("unmarked", n)
                    continue
                marks.repair(n)
                add("repaired", n)
            except Stopped:
                raise
            except Exception as e:
                import traceback
                traceback.print_exc()
                add("failed", {"frame": n, "why": str(e) or type(e).__name__})


_open: dict | None = None  # the folder of a scan -> the Marks of the scan the editor made of it last
_open_lock = threading.Lock()
open_still = lambda folder: False  # whether the editor has the strip in `folder` open beside others (app/desk.py); set by server.py  # noqa: E731


def marks_of(scan) -> Marks:
    """The marks of the editor's scan. The editor makes its scan anew (opened again, cut anew, another film, a
    calibration) while a repair or an export may still run on the one before: the Marks of all the scans of one folder
    share one record (Marks.__init__), and a scan keeps the Marks it had. The record of another folder is let go, and
    read from its file the next time, unless something still runs on it."""
    global _open
    with _open_lock:
        if _open is None:
            _open = {}
        key = Path(scan.dir).resolve()
        last = _open.get(key)
        m = getattr(scan, "dust_marks", None)  # kept on the scan, and let go with it: a table of them here would hold every scan made
        if last is None or m is None or m.shared is not last.shared:
            m = scan.dust_marks = Marks(scan, last)
        _open = {k: v for k, v in _open.items() if v.job["running"] or v.mending.locked() or open_still(k)}
        _open[key] = m.shared["latest"]
        return m


def at_work(folder: Path) -> bool:
    """Whether a repair or a search runs on the scan in `folder`, whichever scan the editor has open. Local addition."""
    with _open_lock:
        m = (_open or {}).get(Path(folder).resolve())
    return m is not None and (m.job["running"] or m.mending.locked())


def forget(folder: Path) -> None:
    """The scan in `folder` is gone: its record is not kept for a folder of that name (one put back is read anew). Local addition."""
    with _open_lock:
        (_open or {}).pop(Path(folder), None)


def route(h, method: str, parts: list, scan) -> None:
    """/api/dust/...: `h` is the editor's request handler, `scan` its open scan."""
    if scan is None or not scan.ready:
        return h.json({"error": "no scan is open yet"}, 409)
    m = marks_of(scan)

    def number(text: str):
        n = int(text) if text.isdigit() else 0
        return n if 1 <= n <= m.count else None

    if method == "GET" and parts == ["info"]:
        frames = m.data["frames"]
        now, states = {n: m.settings(n) for n in range(1, m.count + 1)}, m.repair_states()
        return h.json({"name": m.dir.name, "frames": m.count, "labels": list(scan.labels) or list(range(1, m.count + 1)),
                       "marked": {n: len(f.get("marks", [])) for n, f in frames.items()},
                       "checked": {n: len(f.get("checked", [])) for n, f in frames.items()},
                       "repaired": [n for n, s in now.items() if m.is_repaired(n, s)],
                       "states": states, "to_repair": m.to_repair(states),
                       "infrared_read": {n: m.infrared_read(n, s) for n, s in now.items()},
                       # for the page to lay a quick picture out before the frame is developed, and to know a frame it has shown before
                       "sizes": {n: m.geometry(n, s)["size"] for n, s in now.items()},
                       "keys": {n: hashlib.sha1(str(scan.frame_key(n, s)).encode()).hexdigest()[:16] for n, s in now.items()},
                       "infrared": m.has_infrared()})
    if method == "GET" and parts == ["repair"]:
        job = dict(m.job)
        job["since"] = round(max(0.0, time.monotonic() - job.pop("at")), 2)  # in the step or the piece it is at
        return h.json(job)
    if method == "GET" and parts == ["states"]:  # for the frames of Edit and Export (repaired.js; local addition)
        states = m.repair_states()
        return h.json({"states": states, "to_repair": m.to_repair(states), "infrared_read": {n: m.infrared_read(n) for n in range(1, m.count + 1)}, "running": m.job["running"] and m.job["what"] != "infrared"})
    if method == "POST" and parts == ["repair"]:  # every frame of the scan (local addition)
        if not m.start_all():
            return h.json({"error": "a repair or a search is running"}, 409)
        return h.json({"started": "all"})
    if method == "POST" and parts == ["read"]:  # the infrared of every frame (local addition)
        if not m.has_infrared():
            return h.json({"error": "this scan has no infrared picture"}, 404)
        return h.json({"started": "all"}) if m.start_read() else h.json({"error": "a repair or a search is running"}, 409)
    if method == "POST" and parts == ["stop"]:  # local addition
        return h.json({"stopping": m.stop()})
    if len(parts) != 2:
        return h.json({"error": "not found"}, 404)
    what, n = parts[0], number(parts[1].split(".")[0])
    if n is None:
        return h.json({"error": "no such frame"}, 404)
    if method == "GET" and what == "frame":
        try:
            return h.send(m.frame(n, m.want(n)), "image/jpeg")
        except Overtaken as e:  # the page has left this frame: nothing was developed for it
            return h.json({"error": str(e)}, 409)
    if method == "GET" and what == "piece":  # piece/N.K.png: what piece K of the running repair of frame n put in
        k = parts[1].split(".")[1] if parts[1].count(".") == 2 else ""
        body = m.shared["crops"].get(int(k)) if k.isdigit() and m.job["what"] == "repair" and m.job["frame"] == n else None
        return h.send(body, "image/png") if body else h.json({"error": "no such piece"}, 404)
    if method == "GET" and what == "repaired":
        path = m.out / f"repaired-{n}.jpg"
        return h.send(path.read_bytes(), "image/jpeg") if path.exists() else h.json({"error": "not repaired yet"}, 404)
    if method == "GET" and what == "outline":  # outline/N.G.json: where frame N was repaired (local addition)
        gap = parts[1].split(".")[1] if parts[1].count(".") == 2 else ""
        if not gap.isdigit() or int(gap) not in OUTLINES or not mend.usable():
            return h.json({"error": "no such outline"}, 404)
        lines = m.repaired_outline(n, int(gap))
        return h.json({"lines": lines}) if lines is not None else h.json({"error": "not repaired yet"}, 404)
    if mouldwork.route(h, m, n, method, what, parts[1].split(".")[1:]):  # local addition
        return None
    if what in ("infrared-places", "infrared-picture", "infrared-mask") and method == "GET":  # local addition: irmarks.py
        if not m.has_infrared() or not irmarks.usable(scan.dpi, scan.width):
            return h.json({"error": "no infrared picture to look at"}, 404)
        try:
            if what == "infrared-mask":  # what the repair replaces for the marks as they are kept now: red on nothing
                mask = m.infrared_mask(n)
                if mask is None:
                    return h.json({"error": "no infrared marks in this frame"}, 404)
                picture = Image.fromarray(mask.astype(np.uint8), "P")
                picture.putpalette([0, 0, 0, 255, 77, 106])
                body = io.BytesIO()
                picture.save(body, "PNG", bits=1, transparency=0, compress_level=1)
                return h.send(body.getvalue(), "image/png")
            found = m.infrared_look(n)
            return h.json(found) if what == "infrared-places" else h.send((m.out / f"infrared-{n}.jpg").read_bytes(), "image/jpeg")
        except (OSError, ValueError) as e:
            return h.json({"error": str(e)}, 500)
    if what == "infrared" and method in ("GET", "POST"):
        if not m.has_infrared():
            return h.json({"error": "this scan has no infrared picture"}, 404)
        if method == "POST":
            if not m.start("infrared", n):
                return h.json({"error": "a repair or a search is running"}, 409)
            return h.json({"started": n})
        of, found = m.redone.get(n, (None, None))
        if of != m.geometry(n):
            return h.json({"error": "nothing found yet"}, 404)
        return h.json({"marks": found})
    if method == "GET" and what == "marks":
        return h.json(m.kept(n))
    if method == "POST" and what == "read":  # the infrared of this frame (local addition)
        if m.infrared_read(n) is None:
            return h.json({"error": "this frame has no infrared picture to read"}, 404)
        return h.json({"started": n}) if m.start_read(n) else h.json({"error": "a repair or a search is running"}, 409)
    if method == "PUT" and what == "marks":
        m.put(n, h.body())  # marks of another cut of the frame go aside first (Marks.fresh)
        return h.json({"kept": len(m.entry(n).get("marks", []))})
    if method == "POST" and what == "repair":
        try:
            m.fit(n)
        except Misfit as e:
            return h.json({"error": str(e)}, 409)
        if not m.marked(n):
            return h.json({"error": "nothing is marked in this frame"}, 400)
        if not m.start("repair", n):
            return h.json({"error": "a repair or a search is running"}, 409)
        return h.json({"started": n})
    h.json({"error": "not found"}, 404)
