"""A pass laid on another by its blocks (merge.py: lay), brought closer: to a tenth of a line along the holder and of a pixel across.

Local addition (Film-scanner, 2026-12-25). The holder of our 135i does not run evenly: between the middles of two blocks of 200 lines a
pass lies up to 3 lines off, and across it was moved by whole pixels only. The mean of two passes was so softer than one of them: in the
worst 400 lines of a frame the edges had 84 % of their steepness. Nothing else took it: neither the resampling (a pass moved by half a
line keeps its edges) nor the colours (laid by green, red and blue lie within a tenth).

Every line lies as a whole, so all of its pixels say together where: the differences between the passes against the slope of the
picture (least squares, over WINDOW lines), three numbers a line: along, turned and across. numpy only."""

from __future__ import annotations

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


def drawn(long: np.ndarray, first: int, last: int, dy, dx, turn, cols: slice, colours: slice) -> tuple:
    """Lines first..last of the grid out of `long` (float32) and where it has them: Lanczos 3 along (merge.resample) and across."""
    h, w = long.shape[:2]
    x = np.arange(cols.start - 2, cols.stop + 3)  # with what the taps across take
    at = np.clip(x, 0, w - 1)
    out = np.empty((last - first, cols.stop - cols.start, len(range(3)[colours])), np.float32)
    valid = np.zeros(out.shape[:2], bool)
    for k in range(first, last):
        aside = int(np.floor(dx[k]))
        src = np.clip(at + aside, 0, w - 1)
        p = k + dy[k] + turn[k] * (x - (bt.STRIP.start + bt.STRIP.stop - 1) / 2)
        i0 = np.floor(p).astype(int)
        wts = TABLE[((p - i0) * 1000).astype(int)]
        low, high = max(0, min(int(i0.min()) - 2, h - 1)), max(1, min(int(i0.max()) + 4, h))
        near = long[low:high, :, colours]
        line = np.zeros((len(x), out.shape[2]), np.float32)
        for t, tap in enumerate(TAPS):
            line += near[np.clip(i0 + tap, low, high - 1) - low, src] * wts[:, t, None]
        across = TABLE[int((dx[k] - aside) * 1000)]
        n = out.shape[1]
        out[k - first] = sum(across[t] * line[t : t + n] for t in range(6))
        inside = (x + aside >= 0) & (x + aside < w) & (i0 - 2 >= 0) & (i0 + 3 < h)
        valid[k - first] = inside[2 : 2 + n]
    return out, valid


def _feature(v: np.ndarray, per: int) -> np.ndarray:
    """The fine structure of samples, smoothed a little, without what changes slowly; EDGE less at each side (after `per`)."""
    v = np.log2(np.maximum(v, 64.0, dtype=np.float32))
    if per > 1:
        h, w = v.shape[0] // per, v.shape[1] // per
        v = v[: h * per, : w * per].reshape(h, per, w, per).mean(axis=(1, 3))
    v = v - v.mean()
    for _ in range(3):
        v = (v[:-2] + 2 * v[1:-1] + v[2:]) / 4
        v = (v[:, :-2] + 2 * v[:, 1:-1] + v[:, 2:]) / 4
    r = EDGE - 3
    c = np.cumsum(np.pad(v, ((1, 0), (0, 0))), axis=0, dtype=np.float64)
    slow = (c[2 * r + 1 :] - c[: -2 * r - 1]) / (2 * r + 1)
    c = np.cumsum(np.pad(slow, ((0, 0), (1, 0))), axis=1)
    slow = (c[:, 2 * r + 1 :] - c[:, : -2 * r - 1]) / (2 * r + 1)
    return v[r:-r, r:-r] - slow.astype(np.float32)


def _slopes(ref: np.ndarray, other: np.ndarray, valid: np.ndarray, per: int) -> tuple:
    """(slope along, across, difference) of every place, the places that say nothing at 0."""
    a, b = _feature(ref, per), _feature(other, per)
    m = (a + b) / 2
    along, across = np.zeros_like(m), np.zeros_like(m)
    along[1:-1], across[:, 1:-1] = (m[2:] - m[:-2]) / 2, (m[:, 2:] - m[:, :-2]) / 2
    ok = _seen(ref, valid, per) & (np.abs(b - a) < ODD)
    return along * ok, across * ok, (b - a) * ok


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


def _left(ref: np.ndarray, long: np.ndarray, dy, dx, turn, per: int, window: int) -> tuple:
    """(along, across, turn) that the pass still lies off, for every line."""
    n, edge = len(ref), EDGE * per
    centre = ((LOOK.start + LOOK.stop - 1) / 2 - (bt.STRIP.start + bt.STRIP.stop - 1) / 2)

    def part(first):
        last = min(first + AT_ONCE, n - edge)
        got, valid = drawn(long, first - edge, last + edge, dy, dx, turn, LOOK, slice(1, 2))
        along, across, off = _slopes(ref[first - edge : last + edge, LOOK, 1], got[..., 0], valid, per)
        x = ((np.arange(along.shape[1]) - (along.shape[1] - 1) / 2) * per / 1000).astype(np.float32)
        by = (along, along * x, across)
        return (np.stack([np.stack([np.einsum("ij,ij->i", p, q, dtype=np.float64) for q in by], -1) for p in by], -2),
                np.stack([np.einsum("ij,ij->i", p, off, dtype=np.float64) for p in by], -1))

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
    for per, window in ROUNDS:
        along, across, turned = _left(ref, long, dy, dx, turn, per, window)
        dy, dx, turn = dy - along, dx - across, turn - turned
    out, valid = np.empty((n, long.shape[1], 3), np.float32), np.empty((n, long.shape[1]), bool)

    def part(first):
        last = min(first + AT_ONCE, n)
        got, valid[first:last] = drawn(long, first, last, dy, dx, turn, slice(0, long.shape[1]), slice(0, 3))
        got[~valid[first:last]] = 0
        out[first:last] = got

    for _ in in_order(part, range(0, n, AT_ONCE)):
        pass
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
            band = [np.pad(v[max(0, first - pad) : last + pad, LOOK.start - pad : LOOK.stop + pad], ((above, below), (0, 0)), mode=how)
                    for v, how in ((ref[..., 1], "edge"), (laid[..., 1], "edge"), (valid, "constant"))]
            s = [m[:, : cols * wide // per].reshape(len(m), cols, wide // per) for m in _slopes(*band, per)]
            said += [np.einsum("ijk,ijk->j", s[i], s[j], dtype=np.float64) for i, j in ((0, 0), (1, 1), (0, 1), (0, 2), (1, 2))]
            if per == 1:
                fa, fb = (_feature(m, 1) * _seen(band[0], band[2], 1) for m in band[:2])
        fa, fb = (m[:, : cols * wide].reshape(len(m), cols, wide) for m in (fa, fb))
        return np.stack(said + [np.einsum("ijk,ijk->j", x, y, dtype=np.float64) for x, y in ((fa, fa), (fb, fb), (fa, fb))])

    said = np.stack(list(in_order(part, range(max(1, rows - 1)))), 1)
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
    return (along[:, i] * (1 - f) + along[:, i + 1] * f).astype(np.float32)
