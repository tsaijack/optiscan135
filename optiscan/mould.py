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
throughout. Works on lines x pixels of the frame's window as the pass has them. Needs cv2.

Not in optiscan/picture: what develops a frame lies there and is part of the key every developed frame and every repair is kept under
(develop.code), and with the switch off nothing of a frame is other than before."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .picture import infrared, irmarks

VERSION = 1
SHARP, EVEN = 0.7, 1.5   # how far the infrared is evened out: for the threads, and for the places of the model (as irmarks.SMOOTH)
REACH, LEAST, ROUGH = 2, 0.012, 0.0012  # px around a thread; the faintest thread of the infrared (log); the bend from which one is looked for
PASSES = 2               # a thread looks flatter than it is: what the first look leaves the second one takes
RAMP = (0.02, 0.05)      # below this share the infrared is its own noise: nothing by it alone, then little by little
THICK, OPAQUE, SPOT = (3, 0.12), 0.30, 0.05  # for the model: wider than 2 x 3 px at 12 %; 30 %; a spot of 5 % (log)
DENSE, LESS = (0.22, 0.40), (0.13, 0.06)  # the share of threads in the film around from which, and at which, the model gets less; by how much both limits rise
SIDE, EDGE = 512, 32     # the tiles worked on threads, and what is read around each
FEWEST = 400             # px of thread a piece of the frame must have to be measured, and
PIECES = 2               # so many such pieces the frame
BOUNDS = (1.0, 2.0)      # of the strength
WORKERS = max(2, min(10, (os.cpu_count() or 4) - 1))  # threads: more were hardly any faster
MOST = 1.2               # the most light given back (log): more is the model's work


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        return None


def usable() -> bool:
    return _cv2() is not None


def seen(data, ir, window, dpi: int, shift, where) -> list:
    """The infrared of a frame window as irmarks.look lays it on the colours, evened out by SHARP and by EVEN pixels: 1.0 clean film, lines x
    pixels of the window. `where`: the "place" look found, so that it is not looked for again; the one by EVEN is look's "picture"."""
    cv2 = _cv2()
    l0, l1, p0, p1 = (int(v) for v in window)
    la, lb = max(0, l0 - irmarks.MARGIN), min(len(data) - max(shift), len(ir), l1 + irmarks.MARGIN)
    pa, pb = max(0, p0 - irmarks.MARGIN), min(data.shape[1], p1 + irmarks.MARGIN)
    size, (ry, rx) = (lb - la, pb - pa), irmarks.REACH
    with ThreadPoolExecutor(4) as pool:
        logs = pool.map(lambda c: np.log(np.maximum(np.asarray(data[la + shift[c]:lb + shift[c], pa:pb, c]).astype(np.float32), np.float32(infrared.FLOOR))), range(3))
        ys, xs = np.clip(np.arange(la - ry, lb + ry), 0, len(ir) - 1), np.clip(np.arange(pa - rx, pb + rx), 0, ir.shape[1] - 1)
        raw = np.asarray(ir[ys[0]:ys[-1] + 1], np.float32)[ys - ys[0]][:, xs]
        area = irmarks._film_area(cv2, raw)
        raw /= np.maximum(infrared.clear_level(raw, area=area), np.float32(1e-6))
        raw[~area] = 1.0
        logs = list(logs)
        t, bent = _lie(cv2, raw, np.exp(sum(logs) / 3) if where else None, where, size)
        area = irmarks._laid(cv2, area.astype(np.uint8), where, size, irmarks.REACH, nearest=True, bent=bent).astype(bool)
        del raw
        stride, ones = infrared._fit_stride(size), np.ones(size[1], np.float32)
        thin = np.s_[::stride, ::stride]

        def smoothed(by):
            return cv2.GaussianBlur(t, (0, 0), sigmaX=by, sigmaY=max(0.6, by * dpi / 3600))
        first = smoothed(irmarks.SMOOTH)
        colours = np.stack([np.asarray(data[la + d:lb + d, pa:pb, c])[thin] for c, d in enumerate(shift)], axis=-1).reshape(-1, 3)
        coef = infrared._picture_fit(infrared._ratio(first[thin], ones[::stride], area[thin]), colours, area[thin])
        dyes = np.exp(-sum(v * np.float32(k) for v, k in zip(logs, coef)) - np.float32(coef[3]))  # the light the dyes hold back, once for all
        del logs

        def one(by):
            v = np.maximum(first if by == irmarks.SMOOTH else smoothed(by), np.float32(1e-4)) * dyes
            v[~area] = 1.0
            return irmarks._even(cv2, v, area)[l0 - la:l0 - la + max(0, l1 - l0), p0 - pa:p0 - pa + max(0, p1 - p0)]
        return list(pool.map(one, (SHARP, EVEN)))


def _lie(cv2, raw, grey, where, size) -> tuple:
    """(the infrared `raw` on the colours, how it is bent): the steps of irmarks.look from its "place" on."""
    def laid(bent=None):
        return irmarks._laid(cv2, raw, where, size, irmarks.REACH, bent=bent)
    t = laid()
    dark = irmarks._darker(cv2, grey) if where else None
    bent = irmarks.bend(irmarks.specks(t, dark), size) if where else None
    if bent is None:
        return t, None
    t = laid(bent)
    for _ in range(irmarks.AGAIN):
        if np.abs(bent).max() < irmarks.NEAR / 2:
            break
        more = irmarks.bend(irmarks.specks(t, dark), size)
        if more is None or np.abs(more).max() < 0.5:
            break
        bent = bent + more
        t = laid(bent)
    return t, bent


def _ways(cv2, x) -> tuple:
    """(how much darker a line through every pixel is than what is beside it, roughly; the direction across it as two pictures)."""
    g = cv2.GaussianBlur(x, (0, 0), 1.3)
    k = np.array([1, -2, 1], np.float32)
    xx, yy = cv2.filter2D(g, -1, k[None]), cv2.filter2D(g, -1, k[:, None])
    xy = cv2.filter2D(g, -1, np.array([[1, 0, -1], [0, 0, 0], [-1, 0, 1]], np.float32) / 4)
    xx, yy, xy = (cv2.GaussianBlur(v, (0, 0), 1.5) for v in (xx, yy, xy))
    half = (xx - yy) / 2
    root = np.sqrt(half * half + xy * xy) + 1e-9
    c = half / root  # the cosine of twice the angle
    nx, ny = np.sqrt((1 + c) / 2), np.sqrt((1 - c) / 2)
    return (xx + yy) / 2 + root, nx, np.where(xy < 0, -ny, ny)


def _drawn(cv2, v, x, y) -> np.ndarray:
    """`v` at the places (x, y), as many as there are."""
    n = len(x)
    pad = -n % 1024
    x, y = (np.concatenate([a, np.zeros(pad, np.float32)]).reshape(-1, 1024) for a in (x, y))
    return cv2.remap(v, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).ravel()[:n]


def _beside(cv2, m, ys, xs, nx, ny, d=4, along=2.5, across=0.55) -> tuple:
    """At the pixels (ys, xs): (the line through them, the film `d` pixels to its one side, to its other), each the mean along a short piece."""
    x, y = xs.astype(np.float32), ys.astype(np.float32)
    fine, soft = cv2.GaussianBlur(m, (0, 0), across), cv2.GaussianBlur(m, (0, 0), 1.0)
    out = []
    for v, off, steps in ((fine, 0, (-4.5, -3, -1.5, 0, 1.5, 3, 4.5)), (soft, d, (-4, -2, 0, 2, 4)), (soft, -d, (-4, -2, 0, 2, 4))):
        w = np.exp(-0.5 * (np.array(steps) / along) ** 2)
        total = np.zeros(len(x), np.float32)
        for t, share in zip(steps, w / w.sum()):
            total += np.float32(share) * _drawn(cv2, v, x + off * nx - t * ny, y + off * ny + t * nx)
        out.append(total)
    return tuple(out)


def _threads(cv2, x) -> tuple:
    """The threads of the infrared `x` (log): (where one is within REACH pixels, how strong it is there, the direction across it)."""
    rough, nx, ny = _ways(cv2, x)
    ys, xs = np.nonzero(rough > ROUGH)
    best = np.zeros(x.shape, np.float32)
    if len(ys):
        mid, one, two = _beside(cv2, x, ys, xs, nx[ys, xs], ny[ys, xs])
        best[ys, xs] = np.maximum(np.minimum(one, two) - mid, 0)
    top = cv2.dilate(best, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * REACH + 1,) * 2))
    return top > LEAST, top, nx, ny, best


RING = None


def _spots(cv2, x) -> np.ndarray:
    """How much darker than the film 5 pixels away in EVERY direction (log)."""
    global RING
    if RING is None:
        y, z = np.mgrid[-5:6, -5:6]
        RING = (np.abs(np.hypot(y, z) - 5) < 0.5).astype(np.uint8)
    return cv2.erode(cv2.GaussianBlur(x, (0, 0), 1.1), RING) - cv2.GaussianBlur(x, (0, 0), 1.2)


def _clearest(cv2, m, t, wide: int) -> np.ndarray:
    """The clearest film, evened out over the grain, within a circle `wide` pixels across; 0 where there is no clean film."""
    clear = (t > 0.97).astype(np.float32)
    near = cv2.GaussianBlur(clear, (0, 0), 1.2)
    film = np.where(near > 0.15, cv2.GaussianBlur(m * clear, (0, 0), 1.2) / np.maximum(near, 1e-3), 0).astype(np.float32)
    return cv2.dilate(film, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (wide, wide)))


def _by_infrared(cv2, m, t, k: float) -> np.ndarray:
    """The light to give back by the infrared alone (log), no pixel clearer than the clearest film within 4 pixels. `m`: the log of the colours' common light."""
    share = np.clip((1 - t - RAMP[0]) / (RAMP[1] - RAMP[0]), 0, 1)
    lift = -k * np.log(np.clip(t, 0.1, 1.0)) * share * share * (3 - 2 * share)
    top = _clearest(cv2, m, t, 9)
    return np.where(top > 0, np.minimum(lift, np.maximum(top - m, 0)), lift).astype(np.float32)


def _light(colour) -> np.ndarray:
    """The log of the light common to the three colours."""
    c = np.maximum(colour, 1).astype(np.float32)
    return np.log(c[..., 0] * c[..., 1] * c[..., 2]) / 3


def _tile(cv2, colour, t, even, k: float, grain: tuple) -> tuple:
    """(the light to give back, what the model paints) of a tile."""
    def disc(r):
        return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    held = 1 - even
    if t.min() > 1 - RAMP[0] and held.max() < THICK[1]:  # clean film
        return np.zeros(t.shape, np.float32), np.zeros(t.shape, bool)
    x, m = np.log(np.clip(t, 0.05, 1.2)).astype(np.float32), _light(colour)
    on, strong, nx, ny, best = _threads(cv2, x)
    lift = _by_infrared(cv2, m, t, k)
    ys, xs = np.nonzero(on)
    at = ys, xs
    side = (nx[at], ny[at])
    if len(ys):
        room, more = np.maximum(2 * k * strong[at] - lift[at], 0), np.zeros(len(ys), np.float32)
        now = m + lift
        for _ in range(PASSES):  # to the mean of both sides, but at an edge of the picture, where only one is lighter, not at all
            mid, one, two = _beside(cv2, now, ys, xs, *side)
            add = np.clip(np.minimum((one + two) / 2 - mid, 1.6 * (np.minimum(one, two) - mid)) + 0.3 * grain[0], 0, room - more)
            more += add
            now[at] += add
        lift[at] += more
    # Beside a spot the lifting may go too far (the infrared of it is wider than it is): there too no clearer than the clearest film near.
    spots = _spots(cv2, x)
    round_ = cv2.dilate((spots > SPOT / 2).astype(np.uint8), disc(5)) > 0
    if round_.any():
        top = _clearest(cv2, m, t, 15)
        lift = np.where(round_ & (top > 0), np.minimum(lift, np.maximum(top - m, 0)), lift).astype(np.float32)
    # what is left for the model; where the web is dense it gets less: there it would have to invent what lies under it
    dense = np.clip((cv2.blur((best > LEAST).astype(np.float32), (41, 41)) - DENSE[0]) / (DENSE[1] - DENSE[0]), 0, 1)
    marked = (held >= THICK[1] + LESS[0] * dense).astype(np.uint8)
    thick = cv2.dilate(cv2.morphologyEx(marked, cv2.MORPH_OPEN, disc(THICK[0])), disc(2)) & marked
    paint = cv2.dilate(thick | (held >= OPAQUE).astype(np.uint8), disc(3)) | cv2.dilate((spots > SPOT + LESS[1] * dense).astype(np.uint8), disc(4))
    look = strong[at] > 0.03 if len(ys) else np.zeros(0, bool)
    if look.any():  # still too light, or lifted too much
        ys, xs = ys[look], xs[look]
        mid, one, two = _beside(cv2, m + lift, ys, xs, side[0][look], side[1][look], along=1.5, across=0.8)
        off = max(0.12, 5 * grain[1])
        left = np.zeros(t.shape, np.uint8)
        left[ys, xs] = (np.minimum(one, two) - mid > off) | ((mid - np.maximum(one, two) > off) & (cv2.dilate(lift, np.ones((3, 3)))[ys, xs] > off))
        paint |= cv2.dilate(left, disc(1))
    return np.minimum(lift, MOST), paint > 0


def _across(cv2, v, ys, xs, nx, ny, offs) -> np.ndarray:
    x, y = xs[:, None] + nx[ys, xs][:, None] * offs, ys[:, None] + ny[ys, xs][:, None] * offs
    return np.concatenate([cv2.remap(v, x[i:i + 30000].astype(np.float32), y[i:i + 30000].astype(np.float32), cv2.INTER_LINEAR,
                                     borderMode=cv2.BORDER_REPLICATE) for i in range(0, len(xs), 30000)])


def _piece_strength(cv2, colour, t) -> tuple | None:
    """(strength, px of thread) of a piece: the light the colours miss across its threads against what the infrared misses."""
    x = np.log(np.clip(t, 0.05, 1.2)).astype(np.float32)
    _, _, nx, ny, best = _threads(cv2, x)
    gy, gx = np.mgrid[:t.shape[0], :t.shape[1]].astype(np.float32)
    nx, ny = nx.astype(np.float32), ny.astype(np.float32)
    beside = [cv2.remap(best, gx + o * nx, gy + o * ny, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) for o in (-1, 1)]
    on = (best > 0.05) & (best < 0.3) & (best >= beside[0]) & (best >= beside[1])
    on[:20] = on[-20:] = False
    on[:, :20] = on[:, -20:] = False
    ys, xs = np.nonzero(on)
    if len(ys) < FEWEST:
        return None
    offs = np.arange(-8, 8.01, 0.5)
    near, far = np.abs(offs) <= 3, np.abs(offs) >= 5
    m = _light(colour)
    lost = [np.median(v - v[:, far].mean(1, keepdims=True), 0)[near].sum() for v in (_across(cv2, w, ys, xs, nx, ny, offs) for w in (m, x))]
    return (float(lost[0] / lost[1]), len(ys)) if lost[1] < 0 else None


def strength(colour, t) -> float | None:
    """How much more of the colours' light the threads of this frame hold back than of the infrared (a power). None: too few threads
    to say, and then there is nothing for this module to do."""
    cv2 = _cv2()
    h, w = t.shape
    side = min(700, h, w)
    at = [(int(y), int(x)) for y in np.linspace(min(60, h - side), max(0, h - side - 60), max(1, round(h / 1000)))
          for x in np.linspace(min(60, w - side), max(0, w - side - 60), max(1, round(w / 830)))]
    with ThreadPoolExecutor(WORKERS) as pool:
        got = [g for g in pool.map(lambda p: _piece_strength(cv2, colour[p[0]:p[0] + side, p[1]:p[1] + side], t[p[0]:p[0] + side, p[1]:p[1] + side]), at) if g]
    if len(got) < min(PIECES, len(at)):
        return None
    k = float(np.average([g[0] for g in got], weights=[g[1] for g in got]))
    return float(np.clip(k, *BOUNDS)) if k > 0.5 else None


def find(colour, t, even, k: float, halt=None) -> tuple:
    """(the light to give back at 100 %: log, lines x pixels, for the three colours alike; what the model paints: bool) of a frame. `colour`: its samples,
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
        on, _, nx, ny, _ = _threads(cv2, np.log(np.clip(of(t, *at), 0.05, 1.2)).astype(np.float32))
        ys, xs = np.nonzero(~on)
        if len(ys) < 20000:
            return np.nan, np.nan
        ys, xs = ys[::len(ys) // 20000], xs[::len(xs) // 20000]
        m, out = _light(of(colour, *at)), []
        for along, across in ((2.5, 0.55), (1.5, 0.8)):
            mid, one, two = _beside(cv2, m, ys, xs, nx[ys, xs], ny[ys, xs], along=along, across=across)
            r = np.minimum(one, two) - mid
            out.append(1.4826 * float(np.median(np.abs(r - (np.median(r) if along == 1.5 else 0)))))
        return out
    lift, paint = np.zeros((h, w), np.float32), np.zeros((h, w), bool)

    def work(at):
        halt and halt()
        y, x = at
        a, b = min(SIDE, h - y), min(SIDE, w - x)
        got = _tile(cv2, of(colour, y, x), of(t, y, x), of(even, y, x), k, grain)
        lift[y:y + a, x:x + b], paint[y:y + a, x:x + b] = (v[EDGE:EDGE + a, EDGE:EDGE + b] for v in got)
    with ThreadPoolExecutor(WORKERS) as pool:  # cv2 lets go of the interpreter
        sample = np.array(list(pool.map(noise, places[len(places) // 16::max(1, len(places) // 8)])), np.float64)
        sound = sample[np.isfinite(sample[:, 0])]
        grain = tuple(np.median(sound, 0)) if len(sound) else (0.02, 0.02)
        list(pool.map(work, places))
    return lift, paint


def restored(colour, lift, share: float) -> np.ndarray:
    """The samples with `share` (1.0: all) of `lift` given back, as the pass has them (16 bit)."""
    return np.round(np.clip(colour.astype(np.float32) * np.exp(np.float32(share) * lift)[..., None], 1, 65535)).astype("<u2")
