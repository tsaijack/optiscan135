"""The holder of a 135i that swings while a strip is scanned, taken out of the pass afterwards.

Local addition (Film-scanner, 2026-12-22), not upstream. When the holder turns round at its far end, the first frame
on the way back is scanned while the holder settles in its guide: measured on two runs of one 135i it lies some 50
pixels (0.35 mm) aside, 40 lines along and turned by 0.4 to 0.5 degrees, and comes straight within about 2500 lines.
A pass forward shows none of it. So the preview of the same load, made forward, says where everything belongs:

- across: the two edges of the holder's window, line by line, against the same edges in the preview;
- along and turned: the picture itself, matched tile by tile with the preview; where it says nothing (a plain sky)
  the usual share of the shift across (ALONG, TURN) stands in.

`straighten` writes the frame back into pass.raw as it would lie had the holder run true. The lines it replaces are
kept in drift-before.raw, and `undo` puts them back bit by bit. Needs cv2; without it nothing is done.

A frame of several passes (OptiScan) cannot be straightened once they are joined, and a pass by the infrared light swings by
itself: those are straightened each on its own before the join (`straighten_pass`, called by app/joins.py)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .. import atomic, frames
from . import stripes

FILE, KEPT = "drift.json", "drift-before.raw"
WIDTH = frames.WIDTH
LEFT, RIGHT = (760, 960), (4180, 4400)  # where the edges of the window are looked for, pixels
LEAST = 15.0         # pixels across (0.1 mm) under which a frame is left as it is: other frames move by up to 9
AGREE = 6.0          # the two edges move together; further apart one of them is no edge
ALONG, TURN = 0.67, 1.5e-4  # lines along, and radians, for a pixel across: the two runs gave 0.71, 0.64 and 1.3e-4, 1.7e-4
MIDDLE = 2687        # the pixel the turn is counted from: the middle of the window
BEFORE, AFTER = 130, 640  # lines of 3600 dpi around a frame's window that are its own
TILE, TILE_STEP = 70, 15  # lines of 300 dpi
TILES = ((240, 520), (420, 700), (600, 880), (780, 1060))  # columns at 900 per inch
EASE = 30            # lines of 300 dpi over which a correction begins and ends
MATCH = 0.45         # correlation a tile needs


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        return None


def _map(folder: Path, mode: str = "r"):
    raw = Path(folder) / "pass.raw"
    if frames.pass_width(raw) != WIDTH:
        return None
    return np.memmap(raw, dtype="<u2", mode=mode).reshape(-1, WIDTH, 3)


def _json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _crossing(v: np.ndarray, from_right: bool) -> float:
    """Where the light of the window begins, coming from the holder, in parts of a pixel; NaN without an edge."""
    v = v[::-1] if from_right else v
    dark, light = float(np.median(v[:30])), float(np.median(v[-50:]))
    if light < 1500 or light < 2.5 * dark:
        return np.nan
    half = (dark + light) / 2
    i = int(np.argmax(v > half))
    if i == 0:
        return np.nan
    at = i - 1 + (half - v[i - 1]) / max(1e-6, v[i] - v[i - 1])
    return len(v) - 1 - at if from_right else at


def _edges(data, first: int, last: int, block: int) -> np.ndarray:
    """(line, left, right) of the window's edges for every `block` lines."""
    out = []
    for y in range(first, last - block + 1, block):
        row = np.asarray(data[y:y + block, :, 0], np.float32).mean(0)
        out.append((y + (block - 1) / 2, LEFT[0] + _crossing(row[slice(*LEFT)], False), RIGHT[0] + _crossing(row[slice(*RIGHT)], True)))
    return np.array(out)


def _filled(v: np.ndarray) -> np.ndarray | None:
    good = np.isfinite(v)
    if good.sum() < max(4, len(v) // 4):
        return None
    return np.interp(np.arange(len(v)), np.flatnonzero(good), v[good])


def _smooth(cv2, v: np.ndarray, sigma: float) -> np.ndarray:
    return cv2.GaussianBlur(np.asarray(v, np.float64).reshape(-1, 1), (1, 2 * int(3 * sigma) + 1), sigmaX=1, sigmaY=sigma, borderType=cv2.BORDER_REPLICATE).ravel()


def _aside(cv2, data, seen, first: int, last: int, k: int, infra: bool = False) -> tuple | None:
    """(lines, pixels across the holder lies off there, NaN where the two edges do not say it) of a stretch of the pass
    against the preview `seen`; None without edges in the preview. `k`: lines of the pass to one of the preview. `infra`: the infrared picture is up to 7 pixels narrower
    than the red one; half of that is taken off each edge."""
    a = _edges(data, first, last, 2 * k)
    b = _edges(seen, max(0, first // k - 12), min(len(seen), last // k + 12), 2)
    left, right = _filled(b[:, 1]), _filled(b[:, 2])
    if len(a) < 20 or left is None or right is None:
        return None
    at = a[:, 0] / k
    dl = a[:, 1] - np.interp(at, b[:, 0], _smooth(cv2, left, 6))
    dr = a[:, 2] - np.interp(at, b[:, 0], _smooth(cv2, right, 6))
    d = np.where(np.isfinite(dl) & np.isfinite(dr), (dl + dr) / 2, np.nan)
    if infra and np.isfinite(d).any():
        narrower = float(np.clip(np.nanmedian(dl - dr), -2 * AGREE, 2 * AGREE))
        dl, dr = dl - narrower / 2, dr + narrower / 2
    d[np.abs(dl - dr) > AGREE] = np.nan
    return a[:, 0], d


def _across(cv2, data, seen, first: int, last: int, k: int, infra: bool = False) -> tuple | None:
    """`_aside` with its holes filled, drawn smoothly; None where too little of it is known."""
    got = _aside(cv2, data, seen, first, last, k, infra)
    d = _filled(got[1]) if got else None
    if d is None:
        return None
    pad = np.pad(d, 3, mode="edge")
    d = np.median(np.lib.stride_tricks.sliding_window_view(pad, 7), axis=1)
    return got[0], _smooth(cv2, d, 1.5)


def _reduced(cv2, data, first: int, last: int, k: int) -> np.ndarray:
    """The green of a stretch at 300 lines and 900 pixels an inch, its slow part taken off."""
    n = (last - first) // k
    small = np.empty((n, WIDTH // 4), np.float32)
    for i in range(n):
        small[i] = np.asarray(data[first + i * k:first + (i + 1) * k, :, 1], np.float32).mean(0).reshape(-1, 4).mean(1)
    small = np.log(small + 200)
    return small - cv2.GaussianBlur(small, (0, 0), sigmaX=12, sigmaY=6)


def _shift(a: np.ndarray, b: np.ndarray) -> tuple:
    """(lines, pixels, correlation): how far the picture of `a` lies after that of `b`."""
    a, b = a - a.mean(), b - b.mean()
    size = (2 * a.shape[0], 2 * a.shape[1])
    c = np.fft.irfft2(np.fft.rfft2(a, size) * np.conj(np.fft.rfft2(b, size)), size)
    i, j = np.unravel_index(int(c.argmax()), c.shape)

    def top(line, m):
        n = len(line)
        x, y, z = line[(m - 1) % n], line[m], line[(m + 1) % n]
        at = m + (0.5 * (x - z) / (x - 2 * y + z) if x - 2 * y + z else 0.0)
        return at - n if at > n / 2 else at
    return top(c[:, j], i), top(c[i], j), float(c[i, j] / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-9))


def _tiles(a: np.ndarray, b: np.ndarray, first: int, k: int) -> list:
    """(middle line, pixels across, lines along, turn) wherever the tiles of a stretch agree on them."""
    out = []
    for y in range(0, min(len(a), len(b)) - TILE + 1, TILE_STEP):
        got = [(4 * (lo + hi) / 2, *_shift(a[y:y + TILE, lo:hi], b[y:y + TILE, lo:hi])) for lo, hi in TILES]
        got = np.array([g for g in got if g[3] > MATCH])
        if len(got) < 3:
            continue
        x, along, across = got[:, 0] - MIDDLE, got[:, 1] * k, got[:, 2] * 4
        turn, at = np.polyfit(x, along, 1)
        if np.std(along - (turn * x + at)) < 0.35 * k and np.ptp(across) < 25:
            out.append((first + (y + TILE / 2) * k, float(np.median(across)), float(at), float(turn)))
    return out


def _swing(cv2, data, seen, first: int, last: int, k: int, per: float, infra: bool = False) -> dict | None:
    """What the holder did over the lines `first` to `last` of `data`, against the preview `seen`: None when it cannot be
    told, {"most": pixels} when it ran true, else also what `_straight` goes by (measure). `infra`: lines by the infrared
    light, in which there is no picture to match: the usual share says how far along and turned."""
    got = _across(cv2, data, seen, first, last, k, infra)
    if got is None:
        return None
    most = float(np.abs(got[1]).max())
    if most < LEAST:
        return {"most": most}
    lines, p = np.arange(first, last), np.interp(np.arange(first, last), *got)
    if infra:
        nodes = np.empty((0, 4))
    else:
        a, b = _reduced(cv2, data, first, last, k), _reduced(cv2, seen, first // k, min(len(seen), last // k), 1)
        nodes = np.array(_tiles(a, b, first, k)).reshape(-1, 4)
    half = TILE * k // 2
    mean = np.array([p[max(0, int(y) - first - half):int(y) - first + half].mean() for y in nodes[:, 0]])
    nodes, mean = nodes[np.abs(nodes[:, 1] - mean) < 8], mean[np.abs(nodes[:, 1] - mean) < 8]
    still, off = np.abs(mean) < 3, np.abs(mean) >= 6
    along, turn = ALONG * per * p, TURN * per * p
    if still.sum() >= 2 and off.sum() >= 3:  # the picture tells: what it says beyond the usual share, drawn smoothly
        for values, share, target in ((nodes[:, 2], ALONG * per, along), (nodes[:, 3], TURN * per, turn)):
            rest = values - np.median(values[still]) - share * mean
            rest[still] = 0.0
            step = np.interp(lines[::k], nodes[:, 0], rest)
            target += np.interp(lines, lines[::k], _smooth(cv2, step, 20)) * np.clip((np.abs(p) - 1) / 6, 0, 1)
    # only the swing: from where it leaves LEAST / 5 round its largest place, led in and out over EASE lines
    big, near = int(np.abs(p).argmax()), np.abs(p) > LEAST / 5
    before, after = np.flatnonzero(~near[:big]), np.flatnonzero(~near[big:])
    a, b = (int(before[-1]) + 1 if len(before) else 0), (big + int(after[0]) if len(after) else len(p))
    ease = EASE * k
    lo, hi = max(0, a - ease), min(len(p), b + ease)
    at = np.arange(lo, hi)
    weight = np.minimum(1.0 if a == 0 else np.clip((at - lo) / max(1, a - lo), 0, 1), 1.0 if b == len(p) else np.clip((hi - at) / max(1, hi - b), 0, 1))
    return {"most": most, "first": int(lines[lo]), "last": int(lines[hi - 1]) + 1, "across": p[lo:hi] * weight,
            "along": along[lo:hi] * weight, "turn": turn[lo:hi] * weight, "matched": int(off.sum()) if still.sum() >= 2 else 0}


def measure(folder: Path, numbers=None) -> list:
    """The frames of the scan in `folder` during which the holder swung: per frame the lines it concerns and, for
    every line of them, pixels across, lines along and the turn. [] when there is nothing to compare with."""
    folder, cv2 = Path(folder), _cv2()
    about = _json(folder / "scan.json")
    of = str(about.get("of") or "")
    if cv2 is None or not of or "/" in of or "\\" in of or of in (".", ".."):
        return []
    source = folder.parent / of
    if not (source / "pass.raw").is_file() or _json(source / "pass.json").get("reverse"):
        return []
    data, seen = _map(folder), _map(source)
    dpi = _json(folder / "pass.json").get("dpi") or about.get("dpi")
    if data is None or seen is None or dpi not in (1800, 3600) or len(seen) * dpi // 300 < len(data) - dpi // 30:
        return []
    k, per = dpi // 300, dpi / 3600
    found = []
    for f in about.get("frames") or []:
        if not isinstance(f, dict) or not f.get("window") or (numbers and f.get("number") not in numbers):
            continue
        if len(f.get("passes") or [1]) > 1:  # several passes joined: each was straightened by itself before (straighten_pass)
            continue
        first = max(0, int(f["window"][0] - BEFORE * per)) // k * k
        last = min(len(data), int(f["window"][1] + AFTER * per))
        lit = np.flatnonzero(np.asarray(data[first:last, ::200, 0]).any(1))
        if not len(lit):
            continue
        first, last = (first + int(lit[0]) + k - 1) // k * k, first + int(lit[-1]) + 1
        m = _swing(cv2, data, seen, first, last, k, per)
        if m and "first" in m:
            found.append({"number": f.get("number"), **m})
    return found


def _straight(cv2, data, m: dict, gains: np.ndarray) -> np.ndarray:
    """The lines of `m` (measure) as they lie with the holder running true. The streaks belong to the pixels of the
    sensor, not to the film: they are taken out before the picture is moved and put back after, for the editor to
    find them where it looks for them."""
    first, last, pad = m["first"], m["last"], 120
    lo, hi = max(0, first - pad), min(len(data), last + pad)
    block = np.asarray(data[lo:hi], np.float32)
    block = stripes.apply(np.swapaxes(block, 0, 1).copy(), gains)  # pixels x lines
    n, x = last - first, np.arange(WIDTH, dtype=np.float32)
    out = np.empty((n, WIDTH, 3), np.float32)
    lines = np.arange(first, last, dtype=np.float64)
    for y in range(0, n, 512):
        e = min(n, y + 512)
        row = (lines[y:e] + m["along"][y:e])[:, None] + m["turn"][y:e][:, None] * (x[None] - MIDDLE)
        col = x[None] + np.interp(row.ravel(), lines, m["across"]).reshape(row.shape)
        out[y:e] = cv2.remap(block, (row - lo).astype(np.float32), col.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    out /= np.where(np.isnan(gains), 1.0, gains)[None]
    return np.clip(np.rint(out), 0, 65535).astype("<u2")


def straighten(folder: Path, numbers=None) -> list:
    """Straightens what `measure` finds in the scan and returns it in short: [{"number", "first", "last", "across"
    (the most, in pixels), "matched"}]. A scan that was straightened already is left alone ([])."""
    folder = Path(folder)
    if state(folder):
        return []
    found = measure(folder, numbers)
    if not found:
        return []
    cv2, data = _cv2(), _map(folder)
    dpi = _json(folder / "pass.json").get("dpi") or 3600
    gains = stripes.gains(data, dpi)
    gains[: LEFT[1]], gains[RIGHT[0]:] = 1.0, 1.0  # the edges of the window are off as a streak is, and are none
    made = [_straight(cv2, data, m, gains) for m in found]
    said = [{"number": m["number"], "first": m["first"], "last": m["last"], "across": round(float(m["across"][np.abs(m["across"]).argmax()]), 1),
             "matched": m["matched"]} for m in found]
    with atomic.writing(folder / KEPT) as out:  # whole on the disk before the first line of the pass is touched
        for m in found:
            out.write(np.ascontiguousarray(data[m["first"]:m["last"]]).tobytes())
    del data
    atomic.write(folder / FILE, json.dumps({"width": WIDTH, "frames": said}, indent=1))
    _put(folder, [(m["first"], lines.tobytes()) for m, lines in zip(found, made)])
    return said


def pass_gains(passes: list, dpi: int, infra: bool = False) -> np.ndarray:
    """stripes.gains from the passes of one frame ([lines x WIDTH x 3]), for straighten_pass. A pass by the infrared light is
    too short for stripes.LEAST_BLOCKS and has no picture that could be taken for a streak: half a block, and any number."""
    if infra:
        found = []
        for lines in passes:
            for y in range(0, len(lines) - 127, 128):
                block = np.asarray(lines[y:y + 128:stripes.STEP], np.float32)
                if (block[:, 1300:3900:16, 1].mean(1) >= frames.THRESHOLD).all():
                    level = np.log(np.maximum(block, 1.0)).mean(0)
                    found.append(level - stripes.smooth(level))
        out = np.ones((WIDTH, 3), np.float32) if len(found) < 5 else np.exp(-np.median(found, axis=0)).astype(np.float32)
        out[np.abs(out - 1) > stripes.MOST] = 1.0
    else:
        n = [len(lines) // stripes.BLOCK * stripes.BLOCK for lines in passes]
        out = stripes.gains(_Together(passes, n), dpi)
    out[: LEFT[1]], out[RIGHT[0]:] = 1.0, 1.0  # as in `straighten`
    return out


class _Together:
    """Passes one after the other for stripes.streaks, which reads them a block at a time; no copy."""

    def __init__(self, passes: list, lines: list) -> None:
        self.passes, self.ends, self.shape = passes, np.cumsum(lines), (sum(lines), *passes[0].shape[1:])

    def __getitem__(self, rows: slice) -> np.ndarray:
        i = int(np.searchsorted(self.ends, rows.start, side="right"))
        off = int(self.ends[i - 1]) if i else 0
        return np.asarray(self.passes[i][rows.start - off:rows.stop - off:rows.step])


STRAIGHT, STRAIGHTENED, UNKNOWN = "straight", "straightened", "unknown"
REST = 5.0  # pixels a straightened pass may still lie off, for nine lines in ten


def straighten_pass(path: Path, shape: tuple, backward: bool, at, seen, dpi: int, gains, infra: bool = False) -> dict:
    """One pass of a frame as the scanner gave it (`path`, lines x WIDTH x 3), before the passes of the frame are joined:
    measured against the preview `seen` and, where the holder swung, written anew as it would lie had it run true.
    `at(lines)`: the line of a whole pass at `dpi` its first line (along the holder) lies at; `gains()`: pass_gains.
    {"state": STRAIGHT, nothing touched; STRAIGHTENED; UNKNOWN: it cannot be told, or did not come out straight, nothing
    touched, "why"}, "across": the most it lay aside, pixels."""
    cv2, k = _cv2(), dpi // 300
    raw = np.memmap(path, dtype="<u2", mode="r").reshape(shape)
    data = raw[::-1] if backward else raw
    first = at(data)
    skip = max(0, -first) if first < 0 else (-first) % k  # the preview's lines and the pass's begin together
    skip += (-(first + skip)) % k
    data, seen = data[skip:], seen[(first + skip) // k:]
    lit = np.flatnonzero(np.asarray(data[:, ::200, 0]).any(1))
    m = _swing(cv2, data, seen, 0, min(int(lit[-1]) + 1, len(seen) * k), k, dpi / 3600, infra) if len(lit) and len(seen) else None
    if m is None:
        return {"state": UNKNOWN, "why": "the edges of the holder's window were not found in it"}
    if "first" not in m:
        return {"state": STRAIGHT, "across": round(m["most"], 1)}
    said = {"across": round(float(m["across"][np.abs(m["across"]).argmax()]), 1), "matched": m["matched"]}
    made = _straight(cv2, data, m, gains())
    lo, hi = m["first"] // k * k, m["last"]
    laid = np.concatenate([data[lo:m["first"]], made])
    rest = _aside(cv2, laid, seen[lo // k:], 0, hi - lo, k, infra)
    rest = rest[1][np.isfinite(rest[1])] if rest else []
    if not len(rest) or np.mean(np.abs(rest) <= REST) < 0.9:
        return {"state": UNKNOWN, **said, "why": "the holder swung, and the pass did not come out straight"}
    a, b = skip + m["first"], skip + m["last"]
    if backward:
        a, b, made = shape[0] - b, shape[0] - a, made[::-1]
    del data
    with atomic.writing(path) as out:  # a file of its own: `path` may be kept under another name too (joins.straight_passes)
        for y in range(0, a, 1024):
            out.write(raw[y:min(a, y + 1024)].tobytes())
        out.write(np.ascontiguousarray(made).tobytes())
        for y in range(b, shape[0], 1024):
            out.write(raw[y:y + 1024].tobytes())
        del raw  # Windows replaces no mapped file
    return {"state": STRAIGHTENED, **said}


def _put(folder: Path, parts: list) -> None:
    with open(folder / "pass.raw", "r+b") as raw:
        for first, block in parts:
            raw.seek(first * WIDTH * 6)
            raw.write(block)


def state(folder: Path) -> list:
    """The frames straightened in the scan, as `straighten` returned them; [] when none."""
    return _json(Path(folder) / FILE).get("frames") or [] if (Path(folder) / KEPT).exists() else []


def undo(folder: Path) -> list:
    """The lines as the scanner gave them, back in pass.raw. Returns the frames it concerned."""
    folder, was = Path(folder), state(folder)
    if not was:
        return []
    kept, parts, at = (folder / KEPT).read_bytes(), [], 0
    for f in was:
        size = (f["last"] - f["first"]) * WIDTH * 6
        parts.append((f["first"], kept[at:at + size]))
        at += size
    if at != len(kept):
        raise ValueError(f"{KEPT} does not fit {FILE}: nothing was changed")
    _put(folder, parts)
    atomic.remove(folder / FILE)  # first: without it the scan counts as not straightened, whatever becomes of the other
    atomic.remove(folder / KEPT)
    return was
