"""The holder of a 135i that swings while a strip is scanned, taken out of the pass afterwards.

Local addition (Film-scanner, 2026-12-22), not upstream. When the holder turns round at its far end, the first frame
on the way back is scanned while the holder settles in its guide: measured on two runs of one 135i it lies some 50
pixels (0.35 mm) aside, 40 lines along and turned by 0.4 to 0.5 degrees, and comes straight within about 2500 lines.
A pass forward shows none of it. So the preview of the same load, made forward, says where everything belongs:

- across: the two edges of the holder's window, line by line, against the same edges in the preview;
- along and turned: the picture itself, matched tile by tile with the preview, and at the ends of a frame the cross bars
  of the window, which are straight and dark in every light; where nothing says it (a plain sky) the usual share of the shift
  across (ALONG, TURN) stands in. What is left is measured on the straightened picture, and taken out, until nothing is.

Whatever was straightened is measured once more at the end (`_left`): a pass that is still turned, or off along, is no straight one.
Until 2026-12-24 only its place across was looked at, and a frame was left askew by a degree at its end.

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
TILE, TILE_STEP = 40, 8  # lines of 300 dpi
TILES = tuple((x, x + 160) for x in range(232, 905, 96))  # columns at 900 per inch
EASE = 30            # lines of 300 dpi over which a correction begins and ends
MATCH = 0.45         # correlation a tile needs
FAR, NEAR = 30, 6    # lines of 300 dpi a tile is looked for either way: at first, and once the pass is laid by what they said
ROUNDS = 5           # measured, laid, measured again
SLOW, FAST = 60.0, 14.0  # lines of 300 dpi over which what the tiles say is drawn together: the slow part first
SIDE = 1600.0        # pixels from the middle to the side of the window
BAR = 600            # the most light in a cross bar of the holder's window, and
BAR_LINES = 8        # how many lines of 300 dpi it is thick at the least
BAR_PLACES = tuple(range(1050, 4091, 80))  # pixels where the edge of a bar is looked for
BAR_REACH = 48       # lines of 300 dpi either way a bar of the preview is looked for in a pass
BAR_WEIGHT = 6.0     # of a bar among the tiles
LEFT_TURN, LEFT_ALONG = 6.0, 5.0  # lines a straightened frame may still be off: from side to side (2000 pixels), and in the middle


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


def _ends(lines, at: float, per: float, far: bool) -> np.ndarray:
    """The line at which the picture ends (`far`), or begins, at a cross bar of the holder's window near line `at` of `lines`
    (lines x WIDTH, `per` of them to a line of 300 dpi), at each of BAR_PLACES; NaN where it is not seen: half way between
    the light beside it and the dark of the bar, in parts of a line."""
    reach = int(np.ceil(7 * per))
    lo, hi = max(0, int(at) - reach), min(len(lines), int(at) + reach + 1)
    out = np.full(len(BAR_PLACES), np.nan)
    if hi - lo < reach:
        return out
    block = np.asarray(lines[lo:hi], np.float32)
    v = np.stack([block[:, x - 20:x + 20].mean(1) for x in BAR_PLACES], 1)
    if not far:
        v = v[::-1]
    beside = max(2, round(2.5 * per))  # the light is that of the lines next to the edge: a frame may be dense there
    for n, c in enumerate(v.T):
        dark = float(c[-max(2, len(c) // 6):].mean())
        lit = np.flatnonzero(c > max(300.0, 3 * dark, float(c.max()) / 10))
        if not len(lit) or not beside < (i := int(lit[-1])) < len(c) - 2:
            continue
        half = (float(np.median(c[max(0, i - 1 - beside):i - 1])) + dark) / 2
        above = np.flatnonzero(c > half)
        if not len(above) or i - (j := int(above[-1])) > max(2, per):
            continue
        got = j + (c[j] - half) / max(1e-6, c[j] - c[j + 1])
        out[n] = lo + got if far else hi - 1 - got
    return out


def _lit(lines, k: int) -> np.ndarray:
    """Whether there is light in each line (of one channel, lines x WIDTH) of a window: not so on its cross bars."""
    light = np.percentile(np.asarray(lines[:, LEFT[1] + 100:RIGHT[0] - 100:16], np.float32), 90, axis=1)
    return np.convolve(light > max(300.0, 4 * float(light.min()), float(light.max()) / 50), np.ones(k), "same") > k / 2


def _bars(seen) -> list:
    """(line, far) of the edges of the cross bars in a stretch of the preview: where a picture ends, and where one begins."""
    dark = np.asarray(seen[:, LEFT[1] + 100:RIGHT[0] - 100:16, 1]).max(1) < BAR
    step = np.flatnonzero(np.diff(np.concatenate([[False], dark, [False]]).astype(np.int8)))
    return [(int(line), far) for a, b in zip(step[::2], step[1::2]) if b - a >= BAR_LINES
            for line, far in ((a, True), (b, False)) if BAR_LINES < line < len(dark) - 2]


def _line_through(x: np.ndarray, y: np.ndarray, most: float = 4.0) -> tuple | None:
    """(at MIDDLE, turn) of the straight line through what is known of `y`; None when too few places say the same."""
    ok = np.isfinite(y)
    for _ in range(5):
        if ok.sum() < len(BAR_PLACES) // 2 or np.ptp(x[ok]) < SIDE:
            return None
        q = np.polyfit(x[ok] - MIDDLE, y[ok], 1)
        off = np.abs(y - np.polyval(q, x - MIDDLE))
        ok = np.isfinite(y) & (off < max(1.0, min(most, 3 * 1.4826 * float(np.median(off[ok])))))
    return float(q[1]), float(q[0])


def _bar_nodes(data, seen, k: int, late: float) -> list:
    """What the cross bars of the holder's window in the pass say: (line, lines along, turn) of each against the preview, whose
    line i lies at line i * k + late of the pass."""
    x, out = np.array(BAR_PLACES, np.float64), []
    for line, far in _bars(seen):
        there = _ends(seen[:, :, 1], line, 1, far) * k + (k - 1) / 2 + late
        if not np.isfinite(there).any() or not 0 < (about := float(np.nanmedian(there))) < len(data):
            continue
        # the pass may lie some way off where the preview has the bar: the middle of the row is looked for first (the next edge of
        # this kind is a whole frame away)
        lo, hi = max(0, int(about) - BAR_REACH * k), min(len(data), int(about) + BAR_REACH * k)
        lit = _lit(data[lo:hi, :, 1], k)
        edges = np.flatnonzero(lit[:-1] & ~lit[1:] if far else ~lit[:-1] & lit[1:])
        edges = [i for i in edges if (len(lit) - i if far else i) > 3 * k and not (lit[i + 2:i + BAR_LINES * k] if far else lit[max(0, i - BAR_LINES * k):i - 1]).any()]
        if not edges:
            continue
        here = _ends(data[:, :, 1], lo + min(edges, key=lambda i: abs(lo + i - about)), k, far)
        got = _line_through(x, here - there)
        if got:
            out.append((float(np.clip(about + got[0], 0, len(data) - 1)), *got))
    return out


def _own_window(lines, k: int) -> dict:
    """{far: about where the picture of the frame ends and begins} of a part (lines x WIDTH, one channel) that has one frame and
    may have the cross bars beside it: only those of its two ends that are in it."""
    lit = _lit(lines, k)
    step = np.flatnonzero(np.diff(np.concatenate([[False], lit, [False]]).astype(np.int8)))
    runs = [[int(a), int(b)] for a, b in zip(step[::2], step[1::2])]
    for one, two in list(zip(runs, runs[1:])):  # a dense place is no bar
        if two[0] - one[1] < BAR_LINES * k:
            two[0] = one[0]
            runs.remove(one)
    if not runs:
        return {}
    a, b = max(runs, key=lambda r: r[1] - r[0])
    return {far: line for far, line in ((False, a), (True, b)) if 3 * k < line < len(lit) - 3 * k}


ASIDE = 8.0          # pixels the infrared may lie aside of the colour beside a bar that is to say how it lies along


def infrared_nodes(one, part, k: int = 12, green: int = 0, seen=None, at: int = 0) -> list:
    """How the infrared picture `one` (lines x WIDTH) of a frame lies on its colour picture `part` (x 3), both straightened, by the
    cross bars of the holder's window, dark in either: [(line of the picture, lines the infrared comes later there, turn)],
    of none, one or both ends of the frame. `green`: infrared.along_shift. The only pass of a frame is straightened after
    the join: where it lies aside still, the bar of the preview `seen` stands for its own, which the part lies on from line `at`."""
    if _cv2() is None or part.shape[1] != WIDTH:
        return []
    x, out = np.array(BAR_PLACES, np.float64), []

    def beside(v, line: int, far: bool) -> np.ndarray:
        """Where the two edges of the window are in the lines next to a bar: (left, right), NaN for one that is not seen."""
        first = line - 40 * k if far else line + 2 * k
        got = _edges(v, max(0, first), min(len(v), first + 38 * k), 2 * k).reshape(-1, 3)[:, 1:]
        return np.array([np.median(side[np.isfinite(side)]) if np.isfinite(side).any() else np.nan for side in got.T])

    there, here = _own_window(part[:, :, 1], k), _own_window(one, k)
    for far in there.keys() & here.keys():
        i, c = here[far], there[far]
        infra, colour = _ends(one, i, k, far), _ends(part[:, :, 1], c, k, far) - green
        aside = beside(one[:, :, None], i, far) - beside(part, c, far)
        if not np.isfinite(aside).any():
            continue
        if abs(float(np.mean(aside[np.isfinite(aside)]))) > ASIDE:
            if seen is None:
                continue
            bars = [line for line, end in _bars(seen) if end == far]
            near = min(bars, key=lambda line: abs(line * k - at - c), default=None)
            if near is None or abs(near * k - at - c) > BAR_REACH * k:
                continue
            colour = _ends(seen[:, :, 1], near, 1, far) * k + (k - 1) / 2 - at - green
        if (got := _line_through(x, infra - colour)) is not None:
            out.append((float(np.nanmedian(colour)), *got))
    return sorted(out)


def infrared_laid(one: np.ndarray, nodes: list, late: int) -> np.ndarray:
    """The infrared picture `one` laid on the lines of its colour picture by `infrared_nodes`, but for the `late` lines it comes
    later as a whole: between two bars in a straight line, with one bar turned at that end only."""
    cv2, n = _cv2(), len(one)
    line, at = np.arange(n, dtype=np.float64) - late, [y for y, _, _ in nodes]  # of the picture, for each line of the result
    along, turn = np.interp(line, at, [d for _, d, _ in nodes]), np.interp(line, at, [s for _, _, s in nodes])
    if len(nodes) == 1:
        turn = turn * (1 - np.clip(np.abs(line - at[0]) / n, 0, 1))
    x, out = np.arange(WIDTH, dtype=np.float32)[None], np.empty_like(one)
    for y in range(0, n, 1024):
        row = (line + along)[y:y + 1024, None] + turn[y:y + 1024, None] * (x - MIDDLE)
        lo = int(np.clip(row.min() - 2, 0, n - 1))
        hi = int(np.clip(row.max() + 3, lo + 1, n))
        out[y:y + 1024] = np.rint(cv2.remap(np.asarray(one[lo:hi], np.float32), np.broadcast_to(x, row.shape).astype(np.float32), (row - lo).astype(np.float32),
                                            cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE))
    return out


def _laid(cv2, a: np.ndarray, across: np.ndarray, along: np.ndarray, turn: np.ndarray, k: int) -> np.ndarray:
    """The reduced picture `a` as it would lie, had the holder run true; the three line by line of `a`, in pixels and lines of the pass."""
    x = np.arange(a.shape[1], dtype=np.float32)[None]
    row = np.arange(len(a))[:, None] + (along[:, None] + turn[:, None] * (4 * x + 1.5 - MIDDLE)) / k
    col = np.broadcast_to(x + across[:, None] / 4, row.shape)
    return cv2.remap(a, col.astype(np.float32), row.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _tiles(cv2, a: np.ndarray, b: np.ndarray, pad: int, reach: int) -> np.ndarray:
    """(middle line, pixels from MIDDLE, lines along, how alike) of each of TILES of the reduced picture `a` that is found in
    `b`: how many lines (of 300 dpi) it comes later there. Line i of `a` belongs on line i + pad of `b`. Across the picture lies
    right already, by the edges of the window: left free there too, a tile goes where the streaks of the sensor, or a cross bar, match."""
    out = []
    for y in range(0, len(a) - TILE + 1, TILE_STEP):
        top, end = max(0, y + pad - reach), min(len(b), y + pad + TILE + reach)
        if end - top < TILE + 2:
            continue
        for lo, hi in TILES:
            t, area = a[y:y + TILE, lo:hi], b[top:end, lo - 2:hi + 2]
            t, area = t - t.mean(0), area - area.mean(0)  # what runs along the whole tile says nothing of its place along
            if t.std() < 1e-3:
                continue
            m = cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED)
            i, j = np.unravel_index(int(m.argmax()), m.shape)
            if not np.isfinite(m[i, j]) or m[i, j] < MATCH or not 0 < i < len(m) - 1:
                continue
            p, q, n = m[i - 1, j], m[i, j], m[i + 1, j]
            out.append((y + (TILE - 1) / 2, 4 * (lo + hi) / 2 - MIDDLE, y + pad - top - i - 0.5 * (p - n) / min(p - 2 * q + n, -1e-6), m[i, j]))
    return np.array(out, np.float64).reshape(-1, 4)


def _drawn(nodes: np.ndarray, at: np.ndarray, wide: float = SLOW, fine: float = FAST) -> tuple:
    """(lines along, turn in lines from the middle to SIDE) at the lines `at`, drawn through `nodes` ((line, side -1 to 1, lines
    along, weight)): what goes slowly first, then what is left. A node that says something else than those around it is left
    out little by little; far from every node nothing is said (0)."""
    (y, u, off, weight), at = nodes.T, np.asarray(at, np.float64)
    plane, trust = np.column_stack([np.ones(len(y)), u]), np.ones(len(y))
    out = np.zeros((len(at), 2))
    for _ in range(5):
        out[:] = 0
        here = np.zeros(len(y))
        for sigma, hold in ((wide, 0.05), (fine, 1.0)):
            part = np.zeros_like(out)
            for n, line in enumerate(at):
                v = weight * trust * np.exp(-0.5 * ((y - line) / sigma) ** 2)
                part[n] = np.linalg.solve((plane * v[:, None]).T @ plane + hold * np.eye(2), (plane * v[:, None]).T @ (off - here))
            out += part
            here += np.interp(y, at, part[:, 0]) + u * np.interp(y, at, part[:, 1])
        trust = 1 / (1 + ((off - here) / 4.0) ** 2)
    return out[:, 0], out[:, 1]


def _swing(cv2, data, seen, first: int, last: int, k: int, per: float, infra: bool = False) -> dict | None:
    """What the holder did over the lines `first` to `last` of `data`, against the preview `seen`: None when it cannot be
    told, {"most": pixels} when it ran true, else also what `_straight` goes by (measure). `infra`: lines by the infrared
    light, in which there is no picture to match: the usual share says how far along and turned, and a cross bar how much of it."""
    got = _across(cv2, data, seen, first, last, k, infra)
    if got is None:
        return None
    most = float(np.abs(got[1]).max())
    if most < LEAST:
        return {"most": most}
    lines, p = np.arange(first, last), np.interp(np.arange(first, last), *got)
    rows = first + k * np.arange((last - first) // k) + (k - 1) / 2  # a line of 300 dpi each
    aside = np.interp(rows, lines, p)
    along, turn = ALONG * per * aside, TURN * per * aside
    still, off = np.abs(aside) < 3, np.clip((np.abs(aside) - 1) / 6, 0, 1)
    top = max(0, first // k - FAR - 2)
    bars = lambda late: [(line + first, *rest) for line, *rest in _bar_nodes(data[first:last], seen[top:last // k + 2 * FAR], k, late + top * k - first)]  # noqa: E731
    row_of = lambda line: int(np.clip((line - first) // k, 0, len(rows) - 1))  # noqa: E731
    matched = 0
    if infra:
        found = [(row_of(line), there, turned) for line, there, turned in bars(0.0)]
        level = next((there for i, there, _ in found if still[i]), None)
        for i, there, turned in found:
            if abs(aside[i]) < LEAST:
                continue
            if 0 <= turned / turn[i] <= 3:
                turn, matched = turn * (turned / turn[i]), 1
            if level is not None and 0 <= (there - level) / along[i] <= 3:
                along = along * ((there - level) / along[i])
    else:
        a = _reduced(cv2, data, first, last, k)
        b = _reduced(cv2, seen, top, min(len(seen), last // k + FAR + 2), 1)
        pad, late = first // k - top, 0.0
        for n in range(ROUNDS):
            reach = NEAR if n else FAR
            shift = round(late / k)
            nodes = _tiles(cv2, _laid(cv2, a, aside, along, turn, k), b, pad - shift, reach)
            if not len(nodes):
                break
            where = nodes[:, 0].astype(int)
            nodes = np.column_stack([nodes[:, 0], nodes[:, 1] / SIDE, nodes[:, 2] * k + shift * k, nodes[:, 3] ** 2])
            true = still[where]
            if n == 0 or true.sum() >= 8:  # where the holder ran true, the picture says how the pass lies as a whole
                late = float(np.median(nodes[true, 2] if true.sum() >= 8 else nodes[:, 2]))
            nodes[:, 2] -= late
            if n == 0:
                nodes = nodes[np.abs(nodes[:, 2]) < 0.8 * NEAR * k]
            for line, there, turned in bars(late) if n else []:
                i = row_of(line)
                for u in np.linspace(-1, 1, 5):
                    nodes = np.vstack([nodes, ((line - first) / k, u, there - along[i] + (turned - turn[i]) * SIDE * u, BAR_WEIGHT)])
            swung = off[np.clip(nodes[:, 0].astype(int), 0, len(off) - 1)] >= 0.8
            if swung.sum() < 8 and not (nodes[swung, 3] == BAR_WEIGHT).any():  # a plain sky; a bar at its end says it still
                if n:
                    break
                continue
            matched = len(np.unique(nodes[swung, 0]))
            more, side = _drawn(nodes, np.arange(len(rows), dtype=np.float64))
            along, turn = along + more * off, turn + side / SIDE * off
    along, turn = np.interp(lines, rows, along), np.interp(lines, rows, turn)
    # only the swing: from where it leaves LEAST / 5 round its largest place, led in and out over EASE lines
    big, near = int(np.abs(p).argmax()), np.abs(p) > LEAST / 5
    before, after = np.flatnonzero(~near[:big]), np.flatnonzero(~near[big:])
    a, b = (int(before[-1]) + 1 if len(before) else 0), (big + int(after[0]) if len(after) else len(p))
    ease = EASE * k
    lo, hi = max(0, a - ease), min(len(p), b + ease)
    at = np.arange(lo, hi)
    weight = np.minimum(1.0 if a == 0 else np.clip((at - lo) / max(1, a - lo), 0, 1), 1.0 if b == len(p) else np.clip((hi - at) / max(1, hi - b), 0, 1))
    return {"most": most, "first": int(lines[lo]), "last": int(lines[hi - 1]) + 1, "across": p[lo:hi] * weight,
            "along": along[lo:hi] * weight, "turn": turn[lo:hi] * weight, "matched": matched}


def _left(cv2, data, seen, at: int, k: int, first: int, last: int, infra: bool = False) -> dict | None:
    """How the picture still lies against the preview over the lines `first` to `last` of a pass after it was straightened,
    measured anew: {"turn": the most lines it is off from side to side (2000 pixels), "along": and in the middle, against the
    lines around them}. `data` begins at line `at` of that pass, on a whole line of the preview `seen`. None: nothing says it.
    `infra`: by the cross bars alone, and only the turn."""
    top = max(0, at // k - FAR - 2)
    b = seen[top:(at + len(data)) // k + FAR + 2]
    pad, inside = at // k - top, lambda line: first <= at + line < last
    if infra:
        turned = [abs(turn) * 2000 for line, _, turn in _bar_nodes(data, b, k, -pad * k) if inside(line)]
        return {"turn": max(turned), "along": 0.0} if turned else None
    nodes = _tiles(cv2, _reduced(cv2, data, 0, len(data), k), _reduced(cv2, b, 0, len(b), 1), pad, FAR)
    if len(nodes) < 8:
        return None
    outside = [i for i, y in enumerate(nodes[:, 0] * k) if not inside(y)]
    late = float(np.median(nodes[outside if len(outside) >= 8 else slice(None), 2])) * k
    nodes = np.column_stack([nodes[:, 0], nodes[:, 1] / SIDE, nodes[:, 2] * k - late, nodes[:, 3] ** 2])
    nodes = nodes[np.abs(nodes[:, 2]) < 2 * NEAR * k]  # further off it is another place that looks alike
    for line, there, turned in _bar_nodes(data, b, k, late - pad * k):
        nodes = np.vstack([nodes, *((line / k, u, there + turned * SIDE * u, BAR_WEIGHT) for u in np.linspace(-1, 1, 5))])
    rows = np.unique(nodes[[inside(y) for y in nodes[:, 0] * k], 0])
    rows = np.array([y for y in rows if (np.abs(nodes[:, 0] - y) <= FAST).sum() >= 8])
    if not len(rows):
        return None
    along, side = _drawn(nodes, rows)
    return {"turn": float(np.abs(side).max()) * 2000 / SIDE, "along": float(np.abs(along).max())}


def measure(folder: Path, numbers=None) -> list:
    """The frames of the scan in `folder` during which the holder swung: per frame the lines it concerns and, for
    every line of them, pixels across, lines along and the turn; "left": what is left of it in the lines `_straight` made of
    them (_left). [] when there is nothing to compare with."""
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
            found.append({"number": f.get("number"), **m, "left": lambda made, m=m, first=first, last=last: _left_of(cv2, data, made, m, seen, 0, k, first, last)})
    return found


def _left_of(cv2, data, made: np.ndarray, m: dict, seen, at: int, k: int, first: int, last: int, infra: bool = False) -> dict | None:
    """`_left` of the lines `made` (`_straight` by `m`) between the lines of `data` around them, `first` to `last` at the most:
    as far as a tile needs to say how the picture lies beside them. `at`: the line of the preview (in lines of the pass) line 0 of `data` is on."""
    room = 3 * TILE * k
    lo, hi = max(first, m["first"] - room) // k * k, min(last, m["last"] + room)
    lo += k * (lo < first)
    laid = np.concatenate([np.asarray(data[lo:m["first"]]), made[max(0, lo - m["first"]):], np.asarray(data[m["last"]:hi])])
    return _left(cv2, laid, seen, at + lo, k, at + m["first"], at + m["last"], infra)


def _worse(left: dict | None, turn: float = LEFT_TURN, along: float = LEFT_ALONG) -> bool:
    return left is not None and (left["turn"] > turn or left["along"] > along)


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
    (the most, in pixels), "matched", "left": {"turn", "along"} of _left}]. A scan that was straightened already is left
    alone ([]), and so is a frame that would not lie clearly better than the scanner gave it."""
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
    made, better = [], []
    for m in found:
        lines, left = _straight(cv2, data, m, gains), None
        if "left" in m:
            # there is no other pass to take: what is a little askew still is better than what lies some 50 pixels aside
            left, was = m["left"](lines), (2000 * float(np.abs(m["turn"]).max()), float(np.abs(m["along"]).max()))
            if _worse(left, max(LEFT_TURN, was[0] / 2), max(LEFT_ALONG, was[1] / 2)):
                continue
        made.append(lines)
        better.append({**m, "left": left and {name: round(v, 1) for name, v in left.items()}})
    found = better
    if not found:
        return []
    said = [{"number": m["number"], "first": m["first"], "last": m["last"], "across": round(float(m["across"][np.abs(m["across"]).argmax()]), 1),
             "matched": m["matched"], **({"left": m["left"]} if m["left"] else {})} for m in found]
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
    `at(lines)`: the line of the preview, in lines of `dpi`, its first line (along the holder) lies at; `gains()`: pass_gains.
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
    left = _left_of(cv2, data, made, m, seen, 0, k, 0, min(int(lit[-1]) + 1, len(seen) * k), infra)
    if left:
        said["left"] = {name: round(v, 1) for name, v in left.items()}
    lo, hi = m["first"] // k * k, m["last"]
    laid = np.concatenate([data[lo:m["first"]], made])
    rest = _aside(cv2, laid, seen[lo // k:], 0, hi - lo, k, infra)
    rest = rest[1][np.isfinite(rest[1])] if rest else []
    if not len(rest) or np.mean(np.abs(rest) <= REST) < 0.9:
        return {"state": UNKNOWN, **said, "why": "the holder swung, and the pass did not come out straight"}
    if _worse(left) and (m["matched"] or not infra):
        return {"state": UNKNOWN, **said, "why": "the holder swung, and the pass did not come out straight: %.0f lines off from side to side, %.0f along"
                % (left["turn"], left["along"])}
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
    atomic.remove(folder / FILE, missing_ok=True)  # first: without it the scan counts as not straightened, whatever becomes of the other
    atomic.remove(folder / KEPT, missing_ok=True)
    return was
