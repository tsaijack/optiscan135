"""Mould threads taken out of a frame by giving back the light they hold back, instead of painting over them. Local addition
(Film-scanner, 2026-12-25), not upstream.

A thread of mould lets most of the light through: the picture is still under it. irmarks.py marks a web of threads as one place,
and the repair model then has to invent most of what lies under the web (a pearl necklace was gone). Here:

- the infrared says where the threads are. They hold back the same share of red, green and blue, about the 1.2th power of what
  the infrared loses; how much is measured on every frame (`strength`), on the areas across the threads, so that the blur of the
  infrared (read at 1800 dpi) does not count;
- first every pixel gets back what the infrared says, but no pixel is made clearer than the clearest film beside it;
- what is left of a thread, the infrared being blurred, is measured in the colours themselves: only within REACH pixels of a thread
  of the infrared, only where the film is lighter on BOTH sides, and at most twice what the infrared says;
- to the model goes what cannot be lifted, mould or dust alike: thick and nearly opaque places, spots (darker than the film around
  in every direction; a thread is so only across), and what is still off its surroundings after the lifting.

Measured on eight pieces of four frames of family negatives and on real mould laid over clean film: docs/mould.md. In log light
throughout. Works on lines x pixels of the frame's window as the pass has them. Needs cv2."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

VERSION = 1
SHARP, EVEN = 0.7, 1.5   # how far the infrared is evened out: for the threads, and for the places of the model (as irmarks.SMOOTH)
ANGLES, REACH, LEAST = 12, 2, 0.012  # directions looked in; px around a thread; the faintest thread of the infrared (log)
PASSES = 2               # a thread looks flatter than it is: what the first look leaves the second one takes
RAMP = (0.02, 0.05)      # below this share the infrared is its own noise: nothing by it alone, then little by little
THICK, OPAQUE, SPOT = (3, 0.12), 0.30, 0.05  # for the model: wider than 2 x 3 px at 12 %; 30 %; a spot of 5 % (log)
SIDE, EDGE = 512, 48     # the tiles worked on threads, and what is read around each
FEWEST = 400             # px of thread a piece of the frame must have to be measured, and
PIECES = 2               # so many such pieces the frame
BOUNDS = (1.0, 2.0)      # of the strength
WORKERS = max(2, min(10, (os.cpu_count() or 4) - 1))  # threads: more were hardly any faster
MOST = 1.2               # the most light given back (log): more is the model's work

_kernels: dict = {}


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        return None


def usable() -> bool:
    return _cv2() is not None


def _kernel(i: int, across: float, along: float) -> np.ndarray:
    """The mean along a short piece of line in direction `i` of ANGLES."""
    if (i, across, along) not in _kernels:
        y, x = np.mgrid[-8:9, -8:9].astype(np.float32)
        a = np.pi * i / ANGLES
        u, v = x * np.cos(a) + y * np.sin(a), -x * np.sin(a) + y * np.cos(a)
        g = np.exp(-0.5 * ((u / along) ** 2 + (v / across) ** 2))
        _kernels[i, across, along] = g / g.sum()
    return _kernels[i, across, along]


def _aside(i: int, d: float) -> tuple[int, int]:
    """`d` pixels to the side of a line in direction `i`: (lines, pixels)."""
    a = np.pi * i / ANGLES
    return int(round(d * np.cos(a))), int(round(-d * np.sin(a)))


def _three(cv2, m, i: int, d: float, across: float, along: float) -> tuple:
    """(the line through every pixel, the film `d` pixels to its one side, to its other); the sides are one picture, moved."""
    dy, dx = _aside(i, d)
    beside = cv2.filter2D(m, -1, _kernel(i, 1.0, along))
    return cv2.filter2D(m, -1, _kernel(i, across, along)), np.roll(beside, (-dy, -dx), (0, 1)), np.roll(beside, (dy, dx), (0, 1))


def _sides(cv2, m, way, on, across=0.7, along=2.5, d=4) -> list:
    """`_three` in the direction `way` of every pixel, where `on`."""
    out = [np.zeros(m.shape, np.float32) for _ in range(3)]
    for i in np.unique(way[on]):
        here = on & (way == i)
        for v, w in zip(out, _three(cv2, m, int(i), d, across, along)):
            v[here] = w[here]
    return out


def _lines(cv2, x) -> tuple:
    """The threads of the infrared `x` (log): (how much darker than the film on both sides, the direction)."""
    best, way = np.full(x.shape, -9, np.float32), np.zeros(x.shape, np.uint8)
    for i in range(ANGLES):
        mid, one, two = _three(cv2, x, i, 4, 0.7, 2.5)
        r = cv2.subtract(cv2.min(one, two), mid)
        more = cv2.compare(r, best, cv2.CMP_GT)
        cv2.copyTo(r, more, best)
        way[more > 0] = i
    return best, way


def _near(cv2, best, way) -> tuple:
    """(where a thread is within REACH pixels, how strong it is there, its direction)."""
    top, to = best.copy(), way.copy()
    for dy in range(-REACH, REACH + 1):
        for dx in range(-REACH, REACH + 1):
            if 0 < dy * dy + dx * dx <= REACH * REACH + 1:
                b = np.roll(best, (dy, dx), (0, 1))
                more = b > top
                top[more], to[more] = b[more], np.roll(way, (dy, dx), (0, 1))[more]
    return top > LEAST, top, to


def _spots(cv2, x) -> np.ndarray:
    """How much darker than the film 5 pixels away in EVERY direction (log)."""
    beside, least = cv2.GaussianBlur(x, (0, 0), 1.1), np.full(x.shape, 9, np.float32)
    for i in range(ANGLES):
        dy, dx = _aside(i, 5)
        least = cv2.min(least, cv2.min(np.roll(beside, (-dy, -dx), (0, 1)), np.roll(beside, (dy, dx), (0, 1))))
    return least - cv2.GaussianBlur(x, (0, 0), 1.2)


def _by_infrared(cv2, colour, t, k: float) -> np.ndarray:
    """The light to give back by the infrared alone (log, three colours), no pixel clearer than the clearest film within 4 pixels."""
    share = np.clip((1 - t - RAMP[0]) / (RAMP[1] - RAMP[0]), 0, 1)
    lift = -k * np.log(np.clip(t, 0.1, 1.0)) * share * share * (3 - 2 * share)
    clear = (t > 0.97).astype(np.float32)
    near = cv2.GaussianBlur(clear, (0, 0), 1.2)
    film = np.stack([np.where(near > 0.15, cv2.GaussianBlur(colour[..., c] * clear, (0, 0), 1.2) / np.maximum(near, 1e-3), 0) for c in range(3)], -1)
    top = cv2.dilate(film, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    most = np.log(np.maximum(top, colour) / colour)
    return np.where(top > 0, np.minimum(lift[..., None], most), lift[..., None]).astype(np.float32)


def _tile(cv2, colour, t, even, k: float, grain: tuple) -> tuple:
    """(the light to give back, what the model paints) of a tile."""
    def disc(r):
        return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    colour = np.maximum(colour.astype(np.float32), 1)
    x = np.log(np.clip(t, 0.05, 1.2)).astype(np.float32)
    on, strong, way = _near(cv2, *_lines(cv2, x))
    lift = _by_infrared(cv2, colour, t, k)
    had = lift.mean(-1)
    now, more = np.log(colour).mean(-1) + had, np.zeros(t.shape, np.float32)
    if on.any():
        room = np.where(on, np.maximum(2 * k * strong - had, 0), 0)
        for _ in range(PASSES):  # to the mean of both sides, but at an edge of the picture, where only one is lighter, not at all
            mid, one, two = _sides(cv2, now + more, way, on)
            more = np.clip(more + np.where(on, np.clip(np.minimum((one + two) / 2 - mid, 1.6 * (np.minimum(one, two) - mid)) + 0.3 * grain[0], 0, None), 0), 0, room)
    lift = lift + more[..., None]
    held = 1 - even
    marked = (held >= THICK[1]).astype(np.uint8)
    thick = cv2.dilate(cv2.morphologyEx(marked, cv2.MORPH_OPEN, disc(THICK[0])), disc(2)) & marked
    paint = cv2.dilate(thick | (held >= OPAQUE).astype(np.uint8), disc(3)) | cv2.dilate((_spots(cv2, x) > SPOT).astype(np.uint8), disc(4))
    look = on & (strong > 0.03)
    if look.any():  # still too light, or lifted too much
        mid, one, two = _sides(cv2, now + more, way, look, 0.9, 1.5)
        off = max(0.12, 5 * grain[1])
        left = (np.minimum(one, two) - mid > off) | ((mid - np.maximum(one, two) > off) & (cv2.dilate(lift.mean(-1), np.ones((3, 3))) > off))
        paint |= cv2.dilate((look & left).astype(np.uint8), disc(1))
    return np.minimum(lift, MOST).astype(np.float32), paint > 0


def _across(cv2, v, ys, xs, way, offs) -> np.ndarray:
    a = np.pi * way[ys, xs] / ANGLES
    x, y = xs[:, None] - np.sin(a)[:, None] * offs, ys[:, None] + np.cos(a)[:, None] * offs
    return np.concatenate([cv2.remap(v, x[i:i + 30000].astype(np.float32), y[i:i + 30000].astype(np.float32), cv2.INTER_LINEAR,
                                     borderMode=cv2.BORDER_REPLICATE) for i in range(0, len(xs), 30000)])


def _piece_strength(cv2, colour, t) -> tuple | None:
    """(strength, px of thread) of a piece: the light the colours miss across its threads against what the infrared misses."""
    x = np.log(np.clip(t, 0.05, 1.2)).astype(np.float32)
    best, way = _lines(cv2, x)
    a = np.pi * way / ANGLES
    gy, gx = np.mgrid[:t.shape[0], :t.shape[1]].astype(np.float32)
    nx, ny = -np.sin(a).astype(np.float32), np.cos(a).astype(np.float32)
    beside = [cv2.remap(best, gx + o * nx, gy + o * ny, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) for o in (-1, 1)]
    on = (best > 0.05) & (best < 0.3) & (best >= beside[0]) & (best >= beside[1])
    on[:20] = on[-20:] = False
    on[:, :20] = on[:, -20:] = False
    ys, xs = np.nonzero(on)
    if len(ys) < FEWEST:
        return None
    offs = np.arange(-8, 8.01, 0.5)
    near, far = np.abs(offs) <= 3, np.abs(offs) >= 5
    m = np.log(np.maximum(colour.astype(np.float32), 1)).mean(-1)
    lost = [np.median(v - v[:, far].mean(1, keepdims=True), 0)[near].sum() for v in (_across(cv2, w, ys, xs, way, offs) for w in (m, x))]
    return (float(lost[0] / lost[1]), len(ys)) if lost[1] < 0 else None


def strength(colour, t, threads: int = WORKERS) -> float | None:
    """How much more of the colours' light the threads of this frame hold back than of the infrared (a power). None: too few threads
    to say, and then there is nothing for this module to do."""
    cv2 = _cv2()
    h, w = t.shape
    side = min(700, h, w)
    at = [(int(y), int(x)) for y in np.linspace(min(60, h - side), max(0, h - side - 60), max(1, round(h / 1000)))
          for x in np.linspace(min(60, w - side), max(0, w - side - 60), max(1, round(w / 830)))]
    with ThreadPoolExecutor(threads) as pool:
        got = [g for g in pool.map(lambda p: _piece_strength(cv2, colour[p[0]:p[0] + side, p[1]:p[1] + side], t[p[0]:p[0] + side, p[1]:p[1] + side]), at) if g]
    if len(got) < min(PIECES, len(at)):
        return None
    k = float(np.average([g[0] for g in got], weights=[g[1] for g in got]))
    return float(np.clip(k, *BOUNDS)) if k > 0.5 else None


def find(colour, t, even, k: float, threads: int = WORKERS, halt=None) -> tuple:
    """(the light to give back at 100 %: log, lines x pixels x 3; what the model paints: bool) of a frame. `colour`: its samples,
    `t` and `even`: the light the infrared lets through, evened out by SHARP and by EVEN pixels, 1.0 clean film."""
    cv2 = _cv2()
    h, w = t.shape

    def framed(a):
        return cv2.copyMakeBorder(a, EDGE, EDGE, EDGE, EDGE, cv2.BORDER_REFLECT_101 if min(h, w) > EDGE else cv2.BORDER_REPLICATE)
    colour, t, even = framed(np.ascontiguousarray(colour)), framed(np.ascontiguousarray(t)), framed(np.ascontiguousarray(even))
    places = [(y, x) for y in range(0, h, SIDE) for x in range(0, w, SIDE)]

    def of(a, y, x):
        return a[y:y + SIDE + 2 * EDGE, x:x + SIDE + 2 * EDGE]

    def noise(at):  # of the clean film, for the two ways a line is looked at
        on, _, way = _near(cv2, *_lines(cv2, np.log(np.clip(of(t, *at), 0.05, 1.2)).astype(np.float32)))
        off = ~on
        if off.sum() < 20000:
            return np.nan, np.nan
        m, out = np.log(np.maximum(of(colour, *at).astype(np.float32), 1)).mean(-1), []
        for across, along in ((0.7, 2.5), (0.9, 1.5)):
            mid, one, two = _sides(cv2, m, way, off, across, along)
            r = (np.minimum(one, two) - mid)[off]
            out.append(1.4826 * float(np.median(np.abs(r - (np.median(r) if across == 0.9 else 0)))))
        return out
    lift, paint = np.zeros((h, w, 3), np.float32), np.zeros((h, w), bool)

    def work(at):
        halt and halt()
        y, x = at
        a, b = min(SIDE, h - y), min(SIDE, w - x)
        got = _tile(cv2, of(colour, y, x), of(t, y, x), of(even, y, x), k, grain)
        lift[y:y + a, x:x + b], paint[y:y + a, x:x + b] = (v[EDGE:EDGE + a, EDGE:EDGE + b] for v in got)
    with ThreadPoolExecutor(threads) as pool:  # cv2 lets go of the interpreter
        sample = np.array(list(pool.map(noise, places[len(places) // 16::max(1, len(places) // 8)])), np.float64)
        sound = sample[np.isfinite(sample[:, 0])]
        grain = tuple(np.median(sound, 0)) if len(sound) else (0.02, 0.02)
        list(pool.map(work, places))
    return lift, paint


def restored(colour, lift, share: float) -> np.ndarray:
    """The samples with `share` (1.0: all) of `lift` given back, as the pass has them (16 bit)."""
    return np.round(np.clip(colour.astype(np.float32) * np.exp(np.float32(share) * lift), 1, 65535)).astype("<u2")
