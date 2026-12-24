"""Where the picture lies inside a window of the holder.

A window of the holder is a little larger than a picture, and the film does
not always lie with a picture in the middle of it: a window then shows the
end of the picture next to it and the strip of clear film between the two,
and along the long sides the clear edge of the film. `tighten` finds those
strips of clear film and gives the window of the picture alone. Numpy only;
nothing here talks to the scanner.

Clear film is the brightest thing a pass of a negative holds: nothing but the
base of the film. A line across the window that is clear from side to side
belongs to the gap between two pictures (or lies outside the picture); a
picture with deep shadows has clear places, but hardly ever a run of lines
clear from side to side. So:

1. the level of clear film, per colour: the brightest of the windows' own
   upper levels (one frame without any clear film does not lower it);
2. along the film, the runs of lines that are clear across: at an end of
   the window a run of END lines (of 3600 per inch) is enough, a film that
   lies a little off shows only a sliver of the gap there; in the middle it
   takes GAP lines. The picture is the longest stretch between such runs and
   the ends of the window, INSET lines taken off at each run;
3. across the film, the same over that stretch: only what is clear from the
   edge of the window inwards is taken off;
4. at every side that is still the edge of the holder, SHADOW lines or pixels
   are taken off: the half shadow of the holder's edge. At the two ends along the
   film as many lines as the shadow is seen to have, up to SHADOW_MOST: on an
   8200i it is 24 to 28 lines, and what was left of it showed as a white line.

A window whose longest stretch is under LEAST of it is left as it is: that is
a frame of clear film, or a picture so dark that it cannot be told from one.
Tried on the six frames of one film (2026-12-09), where the gaps seen are 35
to 70 lines.
"""

from __future__ import annotations

import numpy as np

CLEAR = 0.85     # a sample is clear film above this share of the film base (the gaps seen read 0.93 to 0.98 of it)
ACROSS = 0.95    # a line is clear when this share of its samples is
GAP = 40         # lines of 3600 per inch: the shortest run that counts as a gap in the middle of a window
END = 10         # and at an end of it
REACH = 30       # a run is at an end when it begins within this many lines of it (the half shadow lies between)
SHADOW = 12      # lines (pixels) taken off at an edge of the holder
SHADOW_MOST = 45  # lines at the most, where the shadow is seen to go on
LIT = 0.9        # of the light further in (SHADOW_MOST to BESIDE lines), from which a line is out of the shadow
BESIDE = 65
INSET = 6        # lines (pixels) of 3600 per inch taken off the picture at a gap
LEAST = 0.5      # of the window: a shorter stretch is not taken for the picture
STEP = 2         # every 2nd line and pixel of 3600 per inch is looked at
UPPER = 99.0     # percentile of a window taken as its clear film


def _sampled(data, window, lag, dpi: int, width: int):
    """The window, every STEP-th line and pixel (of 3600 per inch), the colours on one line: (array, lines a
    sample, pixels a sample)."""
    x0, x1, y0, y1 = window
    sl, sp = max(1, STEP * dpi // 3600), max(1, STEP * width // 5184)
    rows = np.arange(x0, x1, sl)
    rows = rows[rows + max(lag) < data.shape[0]]
    return np.stack([data[rows + lag[c], y0:y1:sp, c] for c in range(3)], axis=-1).astype(np.float32), sl, sp


def _shadow(part, scale: float, unit: int) -> int:
    """Lines (of the pass) the holder's half shadow has at the first line of `part` (samples as _sampled gives them, a line
    every `unit`): the last line whose green is under LIT of what the same pixels have further in, by the middle one of the
    pixels, so that a dark thing in the picture is not taken for it. SHADOW at the least; and no more than that where the
    light does not go up steadily to its full (then it is the picture, not a shadow)."""
    least, most, beside = (max(1, round(v * scale / unit)) for v in (SHADOW, SHADOW_MOST, BESIDE))
    if len(part) < beside + 1 or most <= least:
        return max(1, round(SHADOW * scale))
    green = part[:beside, part.shape[1] // 10 : -(part.shape[1] // 10) or None, 1]
    light = np.median(green / np.maximum(green[most:].mean(axis=0), 1.0), axis=1)
    dark = np.flatnonzero(light[:most] < LIT)
    end = int(dark[-1]) + 1 if len(dark) else 0
    if end <= least or end >= most or (np.diff(light[: end + 1]) < -0.05).any() or light[0] > 0.7:
        return max(1, round(SHADOW * scale))
    return max(1, round((end + 1) * unit))


def _runs(flags) -> list:
    """(first, after the last) of every run of True."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], flags.astype(np.int8), [0]])))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def base_level(data, windows, lag, dpi: int, width: int) -> np.ndarray:
    """The level of clear film per colour over all `windows`."""
    return np.max([np.percentile(_sampled(data, w, lag, dpi, width)[0].reshape(-1, 3), UPPER, axis=0) for w in windows], axis=0)


def _stretch(flags, unit: int, scale: float, middle: bool) -> tuple:
    """(first, after the last, cut at the start, cut at the end) of the longest stretch of `flags` (clear or
    not, one per sample of `unit` lines or pixels; `scale` lines or pixels of the pass to one of 3600 per inch: 2 at
    7200, 1/12 in a preview at 300) that no gap breaks."""
    n = len(flags)
    reach = max(1, round(REACH * scale / unit))
    end, gap = max(2, round(END * scale / unit)), max(2, round(GAP * scale / unit))
    stops = [(0, 0)]
    for a, b in _runs(flags):
        at_end = a <= reach or b >= n - reach
        if (at_end and b - a >= end) or (middle and b - a >= gap):
            stops.append((0, b) if a <= reach else (a, n) if b >= n - reach else (a, b))
    stops.append((n, n))
    first, last = max(((a[1], b[0]) for a, b in zip(stops, stops[1:])), key=lambda s: s[1] - s[0])
    return first, last, first > 0, last < n


def tighten(data, window, lag, dpi: int, width: int, base) -> tuple:
    """The window of the picture inside `window` (the units of frames.find_windows), and whether a picture was
    told from clear film: the window itself and False when no stretch of picture is long enough."""
    x0, x1, y0, y1 = window
    part, sl, sp = _sampled(data, window, lag, dpi, width)
    kl, kp = dpi / 3600, width / 5184  # lines and pixels of the pass to one of 3600 per inch
    clear = (part >= CLEAR * np.asarray(base, dtype=np.float32)).all(axis=2)
    first, last, cut0, cut1 = _stretch(clear.mean(axis=1) >= ACROSS, sl, kl, True)
    if last - first < LEAST * clear.shape[0]:
        return tuple(int(v) for v in window), False
    left, right, cut2, cut3 = _stretch(clear[first:last].mean(axis=0) >= ACROSS, sp, kp, False)
    if right - left < LEAST * clear.shape[1]:
        left, right, cut2, cut3 = 0, clear.shape[1], False, False
    off = lambda cut, k: max(1, round((INSET if cut else SHADOW) * k))
    ends = [off(cut, kl) if cut else _shadow(part[::way], kl, sl) for cut, way in ((cut0, 1), (cut1, -1))]
    return (int(x0 + first * sl + ends[0]), int((x0 + last * sl if cut1 else x1) - ends[1]),
            int(y0 + left * sp + off(cut2, kp)), int((y0 + right * sp if cut3 else y1) - off(cut3, kp))), True
