"""A pass laid on another by its blocks (merge.py: lay), brought closer: to a tenth of a line along the holder and of a pixel across.

Local addition (Film-scanner, 2026-12-25). The holder of our 135i does not run evenly: between the middles of two blocks of 200 lines a
pass lies up to 3 lines off, and across it was moved by whole pixels only. The mean of two passes was so softer than one of them: in the
worst 400 lines of a frame the edges had 84 % of their steepness. Nothing else took it: neither the resampling (a pass moved by half a
line keeps its edges) nor the colours (laid by green, red and blue lie within a tenth).

Every line lies as a whole, so all of its pixels say together where: the differences between the passes against the slope of the
picture (least squares, over WINDOW lines), three numbers a line: along, turned and across. numpy only."""

from __future__ import annotations

import threading

import numpy as np

import backtest as bt
from optiscan.picture.threads import in_order

LOOK = slice(1000, 4200)  # pixels of the film that are looked at, for lines of 5184
ROUNDS = ((2, 128), (1, 64), (1, 64))  # (pixels brought together, lines of a window) of each time it is measured
MOST = 4.0  # lines or pixels a time
WEAK = 0.02  # of the usual slope in the picture: where there is less than about that, a pass stays where the blocks laid it
ODD = 0.35  # difference (log 2) that is no shift: dust, a scratch
BRIGHT = 42000  # reference samples over it are not looked at: the other pass may be cut off there
EDGE = 16  # lines and pixels that the filters take at each side
AT_ONCE = 128
TAPS = np.arange(-2, 4)
PLACE, NEAR, OFF = (64, 160), 0.5, 1.0  # what is left is looked for in places of (lines, pixels); within NEAR the pass counts in full, from OFF on not at all
_x = np.arange(1001)[:, None] / 1000 - TAPS
TABLE = np.sinc(_x) * np.sinc(_x / 3)
TABLE = (TABLE / TABLE.sum(1, keepdims=True)).astype(np.float32)
TAP = [np.ascontiguousarray(weights) for weights in TABLE.T]
FEW = 32  # lines worked on at a time: fewer, and four threads wait for each other at every step (8: no quicker than one thread); more, and it leaves the processor's own memory
_own = threading.local()  # what _room holds; a new one after every pass, or the editor would keep some 100 MB for good


def _room(name: str, *shape: int, kind=np.float32) -> np.ndarray:
    """An array of this thread to work in, the same memory every time: for a large new one Windows clears the memory first, which
    took as long as the sums. What is in it holds until the thread asks for `name` again."""
    held, size = _own.__dict__, int(np.prod(shape))
    if name not in held or held[name].size < size or held[name].dtype != kind:
        held[name] = np.empty(size, kind)
    return held[name][:size].reshape(shape)


def _let_go() -> None:
    global _own
    _own = threading.local()


def drawn(long: np.ndarray, first: int, last: int, dy, dx, turn, cols: slice, colours: slice, into: tuple | None = None, between: bool = True) -> tuple:
    """Lines first..last of the grid out of `long` (float32) and where it has them (put in the two arrays `into`, if given): Lanczos 3
    along (merge.resample) and across (not `between` pixels: moved by whole ones). FEW lines and one colour at a time, the sums of a
    pixel in the same order as line by line: so the bits are the same."""
    h, w = long.shape[:2]
    x = np.arange(cols.start - 2, cols.stop + 3)  # with what the taps across take
    at, aslant = np.clip(x, 0, w - 1), x - (bt.STRIP.start + bt.STRIP.stop - 1) / 2
    n, colours = cols.stop - cols.start, range(3)[colours]
    out, valid = into or (np.empty((last - first, n, len(colours)), np.float32), np.empty((last - first, n), bool))
    for one in range(first, last, FEW):
        k = np.arange(one, min(one + FEW, last))
        here = slice(one - first, one - first + len(k))
        aside = np.floor(dx[k]).astype(int)
        p = (k + dy[k])[:, None] + turn[k][:, None] * aslant
        line_of = np.floor(p)
        p -= line_of
        p *= 1000
        part, line_of = p.astype(int), line_of.astype(int)
        low, high = int(line_of.min()) - 2, int(line_of.max()) + 4  # the lines of the pass that the taps take
        ok = True
        if x[0] + aside.min() < 0 or x[-1] + aside.max() >= w:
            ok = (x + aside[:, None] >= 0) & (x + aside[:, None] < w)
        if low < 0 or high > h:
            ok = ok & (line_of - 2 >= 0) & (line_of + 3 < h)
        valid[here] = ok if ok is True else ok[:, 2 : 2 + n]
        src = np.clip(at + aside[:, None], 0, w - 1)
        left, right = int(src.min()), int(src.max()) + 1
        rows = slice(low, high) if low >= 0 and high <= h else np.clip(np.arange(low, high), 0, h - 1)
        place = line_of  # in `near`, of what the first tap takes
        place -= low + 2
        place *= right - left
        place += src
        place -= left
        weights = [tap[part] for tap in TAP]
        across = TABLE[((dx[k] - aside) * 1000).astype(int)]
        near = _room("near", high - low, right - left)
        line, total = _room("line", *part.shape), _room("total", len(k), n)
        for c, colour in enumerate(colours):
            near[:] = long[rows, left:right, colour]
            for t in range(6):
                taken = near.reshape(-1)[t * (right - left) :][place]
                np.multiply(taken, weights[t], out=taken if t else line)
                if t:
                    line += taken
            for t in range(6) if between else ():
                more = np.multiply(line[:, t : t + n], across[:, t, None], out=taken[:, :n] if t else total)
                if t:
                    total += more
            out[here, :, c] = total if between else line[:, 2 : 2 + n]
    return out, valid


def _feature(v: np.ndarray, per: int, out: np.ndarray | None = None) -> np.ndarray:
    """The fine structure of samples, smoothed a little, without what changes slowly; EDGE less at each side (after `per`, 1 or 2)."""
    a = _room("a", *v.shape)
    np.log2(np.maximum(v, 64.0, out=a, dtype=np.float32), out=a)
    if per == 2:
        h, w = v.shape[0] // 2, v.shape[1] // 2
        pairs = np.add(a[: 2 * h, : 2 * w : 2], a[: 2 * h, 1 : 2 * w : 2], out=_room("b", 2 * h, w))
        a = np.add(pairs[::2], pairs[1::2], out=_room("a", h, w))
        a /= 4
    a -= a.mean()
    h, w = a.shape
    b = _room("b", h, w)
    for _ in range(3):
        got = np.multiply(a[1:-1], 2, out=b[: h - 2, :w])
        got += a[:-2]
        got += a[2:]
        got /= 4
        h, w = h - 2, w - 2
        a = np.multiply(got[:, 1:-1], 2, out=a[:h, :w])
        a += got[:, :-2]
        a += got[:, 2:]
        a /= 4
    r = EDGE - 3
    size = 2 * r + 1
    c = _room("c", h + 1, w, kind=np.float64)
    c[0] = 0
    np.cumsum(a, axis=0, dtype=np.float64, out=c[1:])
    slow = np.subtract(c[size:], c[:-size], out=_room("slow", h - 2 * r, w, kind=np.float64))
    slow /= size
    c = _room("c", h - 2 * r, w + 1, kind=np.float64)
    c[:, 0] = 0
    np.cumsum(slow, axis=1, out=c[:, 1:])
    slow = np.subtract(c[:, size:], c[:, :-size], out=slow[:, : w - 2 * r])
    slow /= size
    less = _room("less", *slow.shape)
    less[:] = slow
    return np.subtract(a[r:-r, r:-r], less, out=np.empty_like(less) if out is None else out)


def _slopes(a: np.ndarray, b: np.ndarray, seen: np.ndarray):
    """(slope along, across, difference) of every place of two features, the places that say nothing at 0: FEW lines at a time, in
    arrays that the next ones are put in."""
    h, w = a.shape
    for first in range(0, h, FEW):
        last = min(first + FEW, h)
        top, end = max(first - 1, 0), min(last + 1, h)
        m = np.add(a[top:end], b[top:end], out=_room("m", end - top, w))
        m /= 2
        along, across, off = (_room(name, last - first, w) for name in ("along", "across", "off"))
        np.subtract(b[first:last], a[first:last], out=off)
        ok = seen[first:last] & (np.abs(off, out=along) < ODD)
        along[:], across[:] = 0, 0
        inner = slice(1 if first == 0 else 0, last - first - (last == h))
        np.subtract(m[2:], m[:-2], out=along[inner])
        np.subtract(m[first - top : last - top, 2:], m[first - top : last - top, :-2], out=across[:, 1:-1])
        along /= 2
        across /= 2
        for v in (along, across, off):
            v *= ok
        yield along, across, off


def _exact(name: str, v: np.ndarray) -> np.ndarray:
    """`v` in 8 bytes, to be added up."""
    out = _room(name, *v.shape, kind=np.float64)
    out[:] = v
    return out


def _seen(ref: np.ndarray, valid: np.ndarray, per: int) -> np.ndarray:
    """The places of _feature that both passes have, with the lines the filters take."""
    v = valid[: len(ref) // per * per : per, : ref.shape[1] // per * per : per][:, EDGE:-EDGE]
    dark = (ref < BRIGHT)[: len(ref) // per * per : per, : ref.shape[1] // per * per : per]
    return v[EDGE:-EDGE] & v[: -2 * EDGE] & v[2 * EDGE :] & dark[EDGE:-EDGE, EDGE:-EDGE]


def _over(v: np.ndarray, n: int) -> np.ndarray:
    """Sums over `n` rows about each row (fewer at the ends)."""
    c = np.cumsum(np.pad(v, ((1, 0),) + ((0, 0),) * (v.ndim - 1)), axis=0)
    at = np.arange(len(v))
    return c[np.minimum(at + n // 2, len(v))] - c[np.maximum(at - n // 2, 0)]


def _left(ref: np.ndarray, long: np.ndarray, dy, dx, turn, per: int, window: int, kept: dict) -> tuple:
    """(along, across, turn) that the pass still lies off, for every line. `kept`: the features of the reference, for the next time."""
    n, edge = len(ref), EDGE * per
    centre = ((LOOK.start + LOOK.stop - 1) / 2 - (bt.STRIP.start + bt.STRIP.stop - 1) / 2)

    def part(first):
        last = min(first + AT_ONCE, n - edge)
        lines, wide = last - first + 2 * edge, LOOK.stop - LOOK.start
        got, valid = drawn(long, first - edge, last + edge, dy, dx, turn, LOOK, slice(1, 2),
                           (_room("got", lines, wide, 1), _room("valid", lines, wide, kind=bool)))
        near = ref[first - edge : last + edge, LOOK, 1]
        mine = kept.get((per, first))
        if mine is None:
            mine = _feature(near, per)
            if per == ROUNDS[-1][0]:
                kept[per, first] = mine
        other = _feature(got[..., 0], per, _room("other", *mine.shape))
        x = ((np.arange(mine.shape[1]) - (mine.shape[1] - 1) / 2) * per / 1000).astype(np.float32)
        a, b, k = np.empty((len(mine), 3, 3)), np.empty((len(mine), 3)), 0
        for along, across, off in _slopes(mine, other, _seen(near, valid, per)):
            by = [_exact("by%d" % i, v) for i, v in enumerate((along, np.multiply(along, x, out=_room("aslant", *along.shape)), across))]
            off, rows = _exact("off8", off), slice(k, k + len(off))
            for i in range(3):
                b[rows, i] = np.einsum("ij,ij->i", by[i], off)
                for j in range(i, 3):
                    a[rows, i, j] = a[rows, j, i] = np.einsum("ij,ij->i", by[i], by[j])
            k = rows.stop
        return a, b

    parts = list(in_order(part, range(edge, n - edge - AT_ONCE // 2, AT_ONCE)))
    a, b = (_over(np.concatenate([p[i] for p in parts]), window // per) for i in (0, 1))
    usual = np.median(np.diagonal(a, axis1=1, axis2=2), axis=0)
    a = a + np.diag(WEAK * usual + 1e-9)
    found = np.linalg.solve(a, b[..., None])[..., 0] * per  # what lies `s` later than the reference differs from it by -s times the slope
    found[:, 1] /= 1000
    found = np.clip(found, (-MOST, -0.001, -MOST), (MOST, 0.001, MOST))
    at = edge + (np.arange(len(found)) + 0.5) * per - 0.5
    along, turned, across = (np.interp(np.arange(n), at, found[:, i]) for i in range(3))
    return along - turned * centre, across, turned


def closer(ref: np.ndarray, long: np.ndarray, dy: np.ndarray, dx: np.ndarray, turn: np.ndarray | None) -> tuple:
    """(the pass on the lines of the reference as float32, valid mask) from where the blocks laid it (merge.lay)."""
    n = len(ref)
    dy, dx, turn = dy.astype(float), dx.astype(float), np.zeros(n) if turn is None else np.asarray(turn, float)
    kept = {}
    for per, window in ROUNDS:
        along, across, turned = _left(ref, long, dy, dx, turn, per, window, kept)
        dy, dx, turn = dy - along, dx - across, turn - turned
    del kept
    return whole(long, n, dy, dx, turn)


def whole(long: np.ndarray, n: int, dy, dx, turn, between: bool = True) -> tuple:
    """(`n` lines of the grid over the whole width, 0 where the pass has nothing, valid mask): drawn."""
    out, valid = np.empty((n, long.shape[1], 3), np.float32), np.empty((n, long.shape[1]), bool)

    def part(first):
        last = min(first + AT_ONCE, n)
        got, ok = drawn(long, first, last, dy, dx, turn, slice(0, long.shape[1]), slice(0, 3), (out[first:last], valid[first:last]), between)
        if not ok.all():
            got[~ok] = 0

    for _ in in_order(part, range(0, n, AT_ONCE)):
        pass
    _let_go()
    return out, valid


def share(ref: np.ndarray, laid: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """(lines, pixels) 0..1: how much a laid pass counts. 1 where it lies on the reference, 0 where it still does not, so that
    the reference alone is taken there and not a mean that is blurred; in between it goes over without a border. Where the
    picture has too little in it to say, nothing can be blurred: 1."""
    n, w = valid.shape
    (tall, wide), step = PLACE, PLACE[0] // 2
    rows, cols = (n - 2 * EDGE) // step, (LOOK.stop - LOOK.start - 2 * EDGE) // wide

    def part(row):
        first, last, said = row * step, row * step + tall + 2 * EDGE, []
        for per in (1, 2):  # by two pixels brought together as well: what lies three lines off is not seen for what it is by single ones
            pad = EDGE * (per - 1)
            above, below = max(0, pad - first), max(0, last + pad - n)
            band = [v[max(0, first - pad) : last + pad, LOOK.start - pad : LOOK.stop + pad] for v in (ref[..., 1], laid[..., 1], valid)]
            if above or below:
                band = [np.pad(v, ((above, below), (0, 0)), mode=how) for v, how in zip(band, ("edge", "edge", "constant"))]
            seen = _seen(band[0], band[2], per)
            a, b = (_feature(v, per, _room(name, *seen.shape)) for v, name in zip(band, ("mine", "other")))
            of_places = lambda name, v: _exact(name, v[:, : cols * wide // per]).reshape(len(v), cols, wide // per)
            sums = lambda v, pairs: [np.einsum("ijk,ijk->ij", v[i], v[j]) for i, j in pairs]
            lines = []
            for s in _slopes(a, b, seen):
                s = [of_places("by%d" % i, v) for i, v in enumerate(s)]
                lines.append(sums(s, ((0, 0), (1, 1), (0, 1), (0, 2), (1, 2))))
            said += [np.add.reduce(np.concatenate(v)) for v in zip(*lines)]
            if per == 1:
                lines = []
                for k in range(0, len(a), FEW):
                    s = [of_places("by%d" % i, v[k : k + FEW] * seen[k : k + FEW]) for i, v in enumerate((a, b))]
                    lines.append(sums(s, ((0, 0), (1, 1), (0, 1))))
                both = [np.add.reduce(np.concatenate(v)) for v in zip(*lines)]
        return np.stack(said + both)

    said = np.stack(list(in_order(part, range(max(1, rows - 1)))), 1)
    _let_go()
    off = 0.0
    for i, per in ((0, 1), (5, 2)):
        yy, xx, xy, yd, xd = said[i : i + 5]
        yy, xx = yy + WEAK * 5 * np.median(yy) + 1e-9, xx + WEAK * 5 * np.median(xx) + 1e-9
        det = yy * xx - xy * xy
        off = np.maximum(off, per * np.hypot((yd * xx - xd * xy) / det, (xd * yy - yd * xy) / det))
    # further off still the two have nothing in common, though there is more in the picture than noise
    aa, bb, ab = said[10:]
    noise = np.percentile(aa, 5)
    picture = np.clip(1 - noise / np.maximum(aa, 1e-9), 0, 1)
    off = np.where((aa > 2 * noise) & (ab < 0.5 * picture * np.sqrt(aa * bb)), OFF, off)
    round_it = np.pad(off, 1, mode="edge")  # the places about each too: what lies off begins before the middle of a place
    most = np.max([round_it[1 + i : 1 + i + len(off), 1 + j : 1 + j + cols] for i in (-1, 0, 1) for j in (-1, 0, 1)], axis=0)
    counts = np.clip((OFF - most) / (OFF - NEAR), 0, 1)
    if (counts == 1).all():
        return np.ones((n, w), np.float32)
    lines = EDGE + (np.arange(len(counts)) + 1) * step
    pixels = LOOK.start + EDGE + (np.arange(cols) + 0.5) * wide
    along = np.stack([np.interp(np.arange(n), lines, c) for c in counts.T], 1)
    at = np.clip((np.arange(w) - pixels[0]) / wide, 0, cols - 1)
    i = np.minimum(at.astype(int), cols - 2)
    f = (at - i).astype(np.float32)
    out = np.empty((n, w), np.float32)
    for k in range(0, n, AT_ONCE):
        rows = along[k : k + AT_ONCE]
        out[k : k + AT_ONCE] = rows[:, i] * (1 - f) + rows[:, i + 1] * f
    return out
