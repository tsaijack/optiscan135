"""The infrared picture of a frame laid on its colour picture, and the dust in it with how dark each place is.

Local addition (Film-scanner, 2026-12-22), not upstream. Upstream's `infrared.window_mask` takes the infrared as it
lies in infrared.raw and with fixed levels (0.93 / 0.97), set on a picture with 0.8 % of noise. On the first separate pass
of our own 135i (1800 dpi) the noise was 1.9 % and the infrared lay 19 lines beside the colour: 19800 marks, of which
some 3 % were dust, and those beside the dust. So here:

- `place` finds how the infrared lies on the colour picture as pass.raw is now (straightened by drift.py or not), from
  the dust itself, which is dark in both;
- the infrared is evened out (a Gaussian of SMOOTH pixels, a third of the size of a speck) before it is judged: noise
  falls to a half and a speck hardly pales, which finds half as many specks again at the same share of false ones;
- the repair takes the very pixels that are dark in the infrared (`depth`, `replaced`), not a brush over them: mould is a
  web of hairs, and what a brush covers of it is mostly film;
- every place comes with its `d`, the most light it holds back in percent, so the page can move the level without
  asking again. `level` is the one to begin with: NOISES times the noise of this very picture, never under upstream's.

Needs cv2; without it (`usable`) upstream's way is taken.

What is found is kept until VERSION is another one: a change that finds anything else, here or in what it uses of infrared.py, raises
it. A frame has 20 million pixels, so what looks at each by itself is worked a few rows at a time (`_by_rows`): numpy takes new
memory from the system for every step of a whole picture, which took longer than the reckoning."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import infrared
from .threads import in_order

VERSION = 4
DPIS = (1800, 3600)
MARGIN = 64          # pixels around the window that are read with it: the local levels need film around a place
REACH = (300, 60)    # lines and pixels the infrared may lie off: 9 to 130 lines on one strip of six frames, 2026-12-22
TILE = 640
SMOOTH = 1.5         # pixels of 3600 dpi
NOISES, LEAST_NOISES, REST_NOISES = 7.0, 4.5, 3.85  # the level to begin with, the lowest offered, and where a place ends
LEVEL, LEAST, REST = 7.0, 3.5, 3.0  # percent: the same three, at the least
ROWS = 32            # lines worked at a time: some 470 kB
SHOWN = (0.70, 1.06)  # the transmission that is black and white in the picture for the page


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        return None


def usable(dpi: int, width: int) -> bool:
    return _cv2() is not None and dpi in DPIS and width < 6000


def _by_rows(work, lines: int, together: int = 1) -> None:
    """work(slice) for all the lines, ROWS at a time (a whole number of times `together`), on the threads of the picture."""
    rows = -(-ROWS // together) * together
    share = max(1, -(-lines // (16 * rows))) * rows

    def part(a):
        for b in range(a, min(lines, a + share), rows):
            work(slice(b, min(lines, a + share, b + rows)))
    for _ in in_order(part, range(0, lines, share)):
        pass


def _darker(cv2, a) -> np.ndarray:
    """The picture `a` (lines x pixels) against its surroundings (log), below 0 where it is darker."""
    logs = np.empty(a.shape, np.float32)

    def log(r):
        np.log(np.maximum(np.asarray(a[r], np.float32), 1e-3), out=logs[r])
    _by_rows(log, len(a))
    near, wide = cv2.GaussianBlur(logs, (0, 0), 1.0), cv2.GaussianBlur(logs, (0, 0), 7.0)

    def less(r):
        near[r] -= wide[r]
    _by_rows(less, len(a))
    return near


def _spots(dark, least: float) -> np.ndarray:
    """What is darker than its surroundings (`_darker`), as far as it is more than `least` (log)."""
    out = np.empty_like(dark)

    def over(r):
        out[r] = np.clip(-dark[r], least, 0.6) - least
    _by_rows(over, len(dark))
    return out


def place(ir, dark, reach=REACH) -> dict | None:
    """How the infrared lies on the colour picture, of which `dark` is `_darker`: ir[y + dy, x + dx] shows the place of colour[y, x]. `ir` has `reach`
    more lines and pixels on every side (one value per pixel). {"dy", "dx": four numbers each: in the
    middle, what comes on from there to the last line and to the last pixel, and with the square of the way along;
    "tiles"}, or None: too little dust."""
    cv2 = _cv2()
    with ThreadPoolExecutor(8) as pool:  # cv2 lets go of the interpreter: the same numbers, sooner
        return _place(cv2, pool, _spots(dark, 0.08), _spots(_darker(cv2, ir), 0.05), reach)


def _place(cv2, pool, a, b, reach) -> dict | None:
    (h, w), (ry, rx) = a.shape, reach
    tiles, at = [], []
    for y in np.linspace(0, max(0, h - TILE), max(1, round(h / TILE))).astype(int):
        for x in np.linspace(0, max(0, w - TILE), max(1, round(w / TILE))).astype(int):
            t = a[y:y + TILE, x:x + TILE]
            if np.count_nonzero(t) < 30:
                continue
            tiles.append((b[y:y + t.shape[0] + 2 * ry, x:x + t.shape[1] + 2 * rx], t))
            at.append((y + t.shape[0] / 2 - h / 2, x + t.shape[1] / 2 - w / 2))
    maps = list(pool.map(lambda v: cv2.matchTemplate(*v, cv2.TM_CCOEFF_NORMED), tiles))
    sound = [i for i, m in enumerate(maps) if np.isfinite(m).all()]
    maps, at = [maps[i] for i in sound], [at[i] for i in sound]
    if not maps:
        return None
    whole = cv2.GaussianBlur(np.sum(maps, axis=0), (0, 0), 2.0)  # the tiles together: one place for the whole frame first
    i, j = np.unravel_index(int(whole.argmax()), whole.shape)
    spread = 1.4826 * float(np.median(np.abs(whole - np.median(whole)))) + 1e-9
    if whole[i, j] - np.median(whole) < 8 * spread or not (0 < i < whole.shape[0] - 1 and 0 < j < whole.shape[1] - 1):
        return None
    got = []
    for m, (y, x) in zip(maps, at):  # then every tile near it: the holder turns and drifts a little along a frame
        i0, j0 = max(0, i - 10), max(0, j - 10)
        near = m[i0:i + 11, j0:j + 11]
        k, l = np.unravel_index(int(near.argmax()), near.shape)
        if near[k, l] > 0.12:
            got.append((y, x, i0 + k - ry, j0 + l - rx, near[k, l]))
    middle = {"dy": [float(i - ry), 0.0, 0.0, 0.0], "dx": [float(j - rx), 0.0, 0.0, 0.0], "tiles": len(got)}
    if len(got) < 8:
        return middle
    got = np.array(got)
    plane = np.column_stack([np.ones(len(got)), got[:, 0] / (h / 2), got[:, 1] / (w / 2), (got[:, 0] / (h / 2)) ** 2])
    keep = np.ones(len(got), bool)
    for _ in range(4):
        if keep.sum() < 8 or np.ptp(got[keep, 0]) < h / 3 or np.ptp(got[keep, 1]) < w / 3:
            return middle
        weigh = np.sqrt(got[keep, 4])[:, None]
        fit = np.linalg.lstsq(plane[keep] * weigh, got[keep, 2:4] * weigh, rcond=None)[0]
        off = np.abs(got[:, 2:4] - plane @ fit).max(1)
        keep = off < 2.5
    return {"dy": [round(float(v), 2) for v in fit[:, 0]], "dx": [round(float(v), 2) for v in fit[:, 1]], "tiles": int(keep.sum())}


NEAR, HALF = 8, 9    # pixels a speck may still lie off, and half the side of the piece around it that is compared
AGAIN = 6            # times at the most the specks are looked for again after a bend of more than half of NEAR: until nothing moves any more
WIDE, FINE = 260.0, 55.0  # lines over which the specks are drawn together: the slow part first, then what the motor does


def specks(ir, dark, most: int = 3000) -> np.ndarray:
    """The clear specks of the infrared `ir`, which lies on the colour picture but for a few pixels, and where each lies in the
    colour, of which `dark` is `_darker`: (line, pixel, lines off, pixels off, how alike) each."""
    cv2 = _cv2()
    b = _spots(_darker(cv2, ir), 0.03)
    h, w = b.shape
    room = HALF + NEAR + 1
    _, _, about, middle = cv2.connectedComponentsWithStats((b > 0.02).view(np.uint8), connectivity=8)
    big = np.flatnonzero((about[:, 4] >= 6) & (about[:, 2] < 60) & (about[:, 3] < 60))
    big = big[big > 0]
    big = big[np.argsort(-about[big, 4], kind="stable")[:most]]
    at = np.rint(middle[big][:, ::-1]).astype(int)  # line, pixel
    at = at[((at >= room) & (at < (h - room, w - room))).all(1)]
    if not len(at):
        return np.zeros((0, 5))
    m, r = np.empty((len(at), 2 * NEAR + 1, 2 * NEAR + 1), np.float32), HALF + NEAR

    def alike(first):
        for k, (y, x) in enumerate(at[first:first + 200].tolist(), first):
            a = np.clip(-dark[y - r:y + r + 1, x - r:x + r + 1], 0.06, 0.6) - np.float32(0.06)  # `_spots` of the piece
            cv2.matchTemplate(a, b[y - HALF:y + HALF + 1, x - HALF:x + HALF + 1], cv2.TM_CCOEFF_NORMED, m[k])
    for _ in in_order(alike, range(0, len(at), 200)):
        pass
    i, j = np.unravel_index(m.reshape(len(m), -1).argmax(1), m.shape[1:])
    k = np.arange(len(m))
    best = m[k, i, j]
    good = np.isfinite(best) & (best >= 0.7) & (i > 0) & (i < 2 * NEAR) & (j > 0) & (j < 2 * NEAR)
    at, i, j, k, best = at[good], i[good], j[good], k[good], best[good]

    def top(p, n):  # of the parabola through three values, from the middle one
        under = p - 2 * best + n
        return np.where(under != 0, 0.5 * (p - n) / np.where(under != 0, under, 1), 0)
    return np.column_stack([at, i - NEAR + top(m[k, i - 1, j], m[k, i + 1, j]), j - NEAR + top(m[k, i, j - 1], m[k, i, j + 1]), best]).astype(np.float64)


def bend(found: np.ndarray, size) -> np.ndarray | None:
    """What is left after `place`, line by line, from the `specks`: the motor and the holder run unevenly, a few pixels
    to and fro within some 800 lines, the whole line alike (measured on our 135i, 2026-12-22). (lines, 4): lines and
    pixels to add in the middle of the line, and what comes on to its last pixel. None with too few specks."""
    if len(found) < 12:
        return None
    h, w = size
    y, u, off = found[:, 0], found[:, 1] / (w / 2) - 1, -found[:, 2:4]
    plane, at, trust = np.column_stack([np.ones(len(y)), u]), np.arange(0, h + 15, 15.0), np.ones(len(y))

    def each(work):  # work(slice) for the places `at`, a few at a time, on threads, put together
        return np.concatenate(list(in_order(work, [slice(a, a + 8) for a in range(0, len(at), 8)])))
    far = y - at[:, None]
    wide, fine = (each(lambda r: np.exp(-0.5 * (far[r] / over) ** 2)) for over in (WIDE, FINE))  # how much each speck counts at each of `at`

    def slowly(r):
        by = (plane * (trust * wide[r])[..., None]).swapaxes(1, 2)
        return np.linalg.solve(by @ plane + np.diag([0.3, 2.0]), by @ off)

    def quickly(r):
        v = trust * fine[r]
        return (v[..., None] * left).sum(1) / (v.sum(1) + 0.3)[:, None]
    for _ in range(4):  # a speck that says something else than those beside it is left out little by little
        slow = each(slowly)
        here = np.stack([np.interp(y, at, slow[:, 0, c]) + u * np.interp(y, at, slow[:, 1, c]) for c in range(2)], 1)
        left = off - here
        fast = each(quickly)
        here += np.stack([np.interp(y, at, fast[:, c]) for c in range(2)], 1)
        trust = 1 / (1 + (np.abs(off - here).max(1) / 1.5) ** 2)
    slow[:, 0] += fast
    lines = np.arange(h)
    return np.stack([np.interp(lines, at, slow[:, p, c]) for p in range(2) for c in range(2)], 1).astype(np.float32)  # dy, dx, dy to the side, dx to the side


def _laid(cv2, a, where: dict | None, size, reach, nearest=False, bent=None):
    """`a` (with `reach` around it) on the lines and pixels of the colour picture."""
    rows, cols = _places_of(where, size, reach, bent)
    return cv2.remap(a, cols, rows, cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _places_of(where: dict | None, size, reach, bent=None) -> tuple:
    """(line, pixel) of the infrared, with `reach` around it, for every pixel of the colour picture."""
    h, w = size
    dy, dx = (where["dy"], where["dx"]) if where else ((0.0,) * 4, (0.0,) * 4)
    y, x = np.arange(h, dtype=np.float32), np.arange(w, dtype=np.float32)
    v, u = (y / max(1, h / 2) - 1)[:, None], (x / max(1, w / 2) - 1)[None]
    rows, cols = np.empty((h, w), np.float32), np.empty((h, w), np.float32)

    def part(r):
        for out, start, d, c in ((rows, y[r, None] + np.float32(reach[0]), dy, 0), (cols, x[None] + np.float32(reach[1]), dx, 1)):
            np.add(start, d[0] + d[1] * v[r] + d[2] * u + d[3] * v[r] * v[r], out=out[r])
            if bent is not None:
                out[r] += bent[r, c:c + 1]
                out[r] += bent[r, c + 2:c + 3] * u
    _by_rows(part, h)
    return rows, cols


def _kept(cv2, a, where: dict | None, size, reach, bent, cut, step: int) -> np.ndarray:
    """`a` on the colour picture as `_laid`, of the window `cut` alone and with one line for `step` of it. The infrared is read at 1800
    dpi and stored with every line held twice, or now and then once or three times (infrared.of_pass, moved_along): it is taken here
    from the lines that were read. Laid at 3600 and drawn together after, a tenth of the dust was lost (2026-12-24)."""
    first = np.flatnonzero(np.r_[True, (a[1:, ::16] != a[:-1, ::16]).any(1)])  # where another line begins
    held = len(a) / len(first)
    centre = (first + np.r_[first[1:], len(a)] - 1) / 2
    rows, cols = (v[cut] for v in _places_of(where, size, reach, bent))
    rows = np.interp(rows, centre, np.arange(len(first), dtype=np.float32)).astype(np.float32)
    a = a[first]

    def drawn(v):  # the mean of every `step` lines, the last one for those missing of its group
        v = np.concatenate([v, np.repeat(v[-1:], -len(v) % step, 0)])
        return v.reshape(-1, step, v.shape[1]).mean(1)
    lay = lambda rows, cols: cv2.remap(a, cols, rows, cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)  # noqa: E731
    return lay(drawn(rows), drawn(cols)) if held > 0.75 * step else drawn(lay(rows, cols))


def _clear_level(ir, area) -> np.ndarray:
    """infrared.clear_level(ir, area=area), its very bits: the columns with as many pixels of film are taken together."""
    step, q = max(1, len(ir) // 2000), 90.0
    ir, area = ir[::step], area[::step]
    if not area.any():
        return infrared.clear_level(ir, q, area=area)
    many = area.sum(0)
    level = np.empty(ir.shape[1], np.float32)
    if not many.all():
        level[:] = np.percentile(ir[area], q)  # of a column without film: that of all the film

    def part(a):
        c = slice(a, a + 128)
        v = np.where(area[:, c], ir[:, c], np.float32(np.inf)).T.copy()
        v.sort(axis=1)
        for n in np.unique(many[c]):
            if n:
                at = np.flatnonzero(many[c] == n)
                level[a + at] = np.percentile(v[at, :n], q, axis=1)
    for _ in in_order(part, range(0, ir.shape[1], 128)):
        pass
    return infrared._unscratched(level)


def _mean(cv2, a, n: int) -> np.ndarray:
    """infrared._box both ways (the mean of n x n pixels, the edges held), in cv2: the same but for the last digits, 20 times
    as fast."""
    return cv2.blur(np.asarray(a, np.float32), (n, n), borderType=cv2.BORDER_REPLICATE)


def _film_area(cv2, ir) -> np.ndarray:
    """infrared.film_area, counted in whole numbers."""
    around = cv2.boxFilter((ir > infrared._film_cut(ir)).view(np.uint8), cv2.CV_32S, (101, 101), normalize=False, borderType=cv2.BORDER_REPLICATE)
    film = (around > 101 * 101 // 2).view(np.uint8)
    count, lab = cv2.connectedComponents(1 - film, connectivity=8)  # what is no film; what of it does not reach the border is a hole in the film
    hole = np.ones(count, bool)
    hole[0] = False
    for side in (lab[0], lab[-1], lab[:, 0], lab[:, -1]):
        hole[side] = False
    if hole.any():
        film |= hole[lab].view(np.uint8)
    return cv2.erode(film, np.ones((31, 31), np.uint8), borderType=cv2.BORDER_REPLICATE).view(bool)


def _boxed(cv2, a, n: int) -> np.ndarray:
    """infrared._box both ways, its very bits, in steps that fit the cache."""
    def along(a):  # the mean of n pixels of a line, the edges held, from the running sums
        (lines, size), out = a.shape, np.empty(a.shape, np.float32)

        def part(at):
            sums, mean = np.zeros((16, size + n), np.float64), np.empty((16, size), np.float64)
            for b in range(at, min(lines, at + 256), 16):
                v = a[b:b + 16]
                s, m = sums[:len(v)], mean[:len(v)]
                s[:, 0] = 0
                s[:, 1:1 + n // 2] = v[:, :1]
                s[:, 1 + n // 2:1 + n // 2 + size] = v
                s[:, 1 + n // 2 + size:] = v[:, -1:]
                np.cumsum(s, axis=1, out=s)
                np.subtract(s[:, n:], s[:, :-n], out=m)
                m /= n
                out[b:b + 16] = m
        for _ in in_order(part, range(0, lines, 256)):
            pass
        return out
    return along(cv2.transpose(along(cv2.transpose(a.view(np.uint8) if a.dtype == bool else a))))


def _local_level(cv2, t, inside, n: int, wide: int) -> np.ndarray:
    """infrared._local_level, its very bits, some four times as fast: a cell of 8 x 8 numbers of single precision adds up exactly in
    double precision, in whatever order."""
    cell = infrared.CELL
    level = np.zeros((-(-t.shape[0] // cell), -(-t.shape[1] // cell)), np.float32)
    clean, kept = np.empty(t.shape, bool), np.empty(t.shape, np.float32)
    ends = np.arange(0, t.shape[1], cell)

    def cells(r):
        total, count = (np.add.reduceat(np.add.reduceat(a, np.arange(0, len(a), cell), 0, dtype=np.float64), ends, 1)
                        for a in (np.where(inside[r], t[r], np.float32(0)), inside[r].astype(np.float32)))
        level[r.start // cell:-(-r.stop // cell)] = np.where(count >= cell * cell / 2, total / np.maximum(count, 1), 0)
    _by_rows(cells, len(t), cell)
    near = _near(cv2, level, t.shape)

    def parted(r):
        clean[r] = (t[r] >= np.float32(infrared.DARK) * near[r]) | ~inside[r]
        kept[r] = np.where(clean[r], t[r], np.float32(0))
    _by_rows(parted, len(t))
    del near
    if clean.all():
        return _boxed(cv2, t, n)
    share, level = _boxed(cv2, clean, n), _boxed(cv2, kept, n)
    poor = share < 0.1
    np.divide(level, share, out=level, where=~poor)
    if poor.any():  # the larger box and the plain mean are worked only around these pixels
        ys, xs = np.flatnonzero(poor.any(1)), np.flatnonzero(poor.any(0))
        reach = wide // 2 + 1
        box = (slice(max(0, ys[0] - reach), ys[-1] + 1 + reach), slice(max(0, xs[0] - reach), xs[-1] + 1 + reach))
        poor = poor[box]
        share = _boxed(cv2, clean[box], wide)
        some = poor & (share >= 0.02)
        level[box][some] = _boxed(cv2, kept[box], wide)[some] / share[some]
        none = poor & ~some
        if none.any():
            level[box][none] = _boxed(cv2, t[box], n)[none]
    return level


def _near(cv2, level, shape) -> np.ndarray:
    """The largest level of the cells around, for every pixel."""
    cell, reach = infrared.CELL, infrared.CELLS
    near = cv2.dilate(level, np.ones((2 * reach + 1, 2 * reach + 1), np.uint8), borderType=cv2.BORDER_REPLICATE)
    return cv2.resize(near, (near.shape[1] * cell, near.shape[0] * cell), interpolation=cv2.INTER_NEAREST)[:shape[0], :shape[1]]


def _even(cv2, t, inside, n: int = 31, wide: int = 127) -> np.ndarray:
    """`t` divided by infrared._local_level(t, inside), with `_mean`; the few places where hardly any clean film is near are
    worked by the original."""
    cell, (h, w) = infrared.CELL, t.shape
    level = np.empty((-(-h // cell), -(-w // cell)), np.float32)

    def cells(r):
        film = inside[r].astype(np.float32)
        pad = ((0, -len(film) % cell), (0, -w % cell))
        total, count = (np.pad(a, pad).reshape(-(-len(film) // cell), cell, -(-w // cell), cell).sum((1, 3)) for a in (t[r] * film, film))
        level[r.start // cell:-(-r.stop // cell)] = np.where(count >= cell * cell / 2, total / np.maximum(count, 1), 0)
    _by_rows(cells, h, cell)
    near, clean, out = _near(cv2, level, t.shape), np.empty(t.shape, bool), np.empty(t.shape, np.float32)

    def parted(r):
        clean[r] = (t[r] >= np.float32(infrared.DARK) * near[r]) | ~inside[r]
        out[r] = np.where(clean[r], t[r], np.float32(0))
    _by_rows(parted, h)
    del near
    share = _mean(cv2, clean, n)
    if share.min() < 0.1:
        level, share = _local_level(cv2, t, inside, n, wide), None
    else:
        level = _mean(cv2, out, n)

    def divided(r):
        v = level[r] if share is None else level[r] / share[r]
        np.divide(t[r], np.maximum(v, np.float32(1e-6)), out=out[r])
        out[r][~inside[r]] = 1.0
    _by_rows(divided, h)
    return out


def _around(cv2, ir, top: int, bottom: int, left: int, right: int) -> np.ndarray:
    """The lines and pixels from `top`, `left` to `bottom`, `right` of the infrared; those beyond its edges are those at them."""
    a, b, c, d = max(0, top), min(len(ir), bottom), max(0, left), min(ir.shape[1], right)
    return cv2.copyMakeBorder(np.asarray(ir[a:b, c:d], np.float32), a - top, bottom - b, c - left, right - d, cv2.BORDER_REPLICATE)


def _levelled(cv2, ir, top: int, bottom: int, left: int, right: int, keep: bool = False) -> tuple:
    """(the light the infrared lets through in `_around`, 1.0 clean film and what is no film; where film is; with `keep` the same with the
    bars of the holder as dark as they are). The level of every pixel of the sensor goes out before the picture is moved: it belongs to
    the pixel, not to the film."""
    raw = _around(cv2, ir, top, bottom, left, right)
    area = _film_area(cv2, raw)
    level = np.maximum(_clear_level(raw, area), np.float32(1e-6))
    whole = np.empty_like(raw) if keep else None

    def evened(r):
        raw[r] /= level
        if keep:
            whole[r] = raw[r]
        raw[r][~area[r]] = 1.0
    _by_rows(evened, len(raw))
    return raw, area, whole


def bent_of(cv2, raw, dark, where: dict | None, size) -> tuple:
    """(the infrared `raw`, with REACH around it, laid on the colour picture, of which `dark` is `_darker`; how it is bent there, see `bend`,
    or None). `where`: its `place`."""
    t = _laid(cv2, raw, where, size, REACH)
    bent = bend(specks(t, dark), size) if where else None
    if bent is None:
        return t, None
    t = _laid(cv2, raw, where, size, REACH, bent=bent)
    for _ in range(AGAIN):
        if np.abs(bent).max() < NEAR / 2:
            break
        # specks near the end of NEAR were not seen, and those beside them pulled the line their way: once more from where they lie now
        more = bend(specks(t, dark), size)
        if more is None or np.abs(more).max() < 0.5:
            break
        bent = bent + more
        t = _laid(cv2, raw, where, size, REACH, bent=bent)
    return t, bent


def look(data, ir, window, dpi: int, shift, least=LEVEL, keep: bool = False) -> dict:
    """The infrared of one frame window of a scan (`data`: the pass, `ir`: infrared.raw, both as window_mask takes them):
    {"picture": the light let through, 1.0 clean film (lines x pixels of the window), "places": infrared.shapes with "d",
    "depth": per pixel ten times the "d" of the place it belongs to, 0 outside, "noise", "level", "least": percent,
    "place": see `place`, "bent": see `bent_of`}. `keep`: with "laid" too, the infrared of the window as it lies on the colour picture, one line for
    every 1/1800 inch, before it is evened out and before the light of the dyes is taken off: 1.0 is clean film (irjpeg.py keeps it)."""
    cv2 = _cv2()
    l0, l1, p0, p1 = (int(v) for v in window)
    la, lb = max(0, l0 - MARGIN), min(len(data) - max(shift), len(ir), l1 + MARGIN)
    pa, pb = max(0, p0 - MARGIN), min(data.shape[1], p1 + MARGIN)
    if lb - la < 8 or pb - pa < 8:
        raise ValueError("the frame lies outside the pass")
    colours = [np.asarray(data[la + s:lb + s, pa:pb, c]) for c, s in enumerate(shift)]
    ry, rx = REACH
    raw, area, whole = _levelled(cv2, ir, la - ry, lb + ry, pa - rx, pb + rx, keep)
    dark = _darker(cv2, _grey(colours))
    where, size = place(raw, dark), (lb - la, pb - pa)
    t, bent = bent_of(cv2, raw, dark, where, size)
    if bent is not None:
        where["bend"] = round(float(np.abs(bent[:, :2]).max()), 1)
    del dark
    area = _laid(cv2, area.astype(np.uint8), where, size, REACH, nearest=True, bent=bent).astype(bool)
    del raw
    t = cv2.GaussianBlur(t, (0, 0), sigmaX=SMOOTH, sigmaY=max(0.6, SMOOTH * dpi / 3600))
    ones = np.ones(size[1], np.float32)
    stride = infrared._fit_stride(size)
    coef = infrared._picture_fit(infrared._ratio(t[::stride, ::stride], ones[::stride], area[::stride, ::stride]),
                                 np.stack([c[::stride, ::stride] for c in colours], axis=-1).reshape(-1, 3), area[::stride, ::stride])

    def cleared(r):
        t[r] = infrared._transmission(t[r], ones, area[r], [c[r] for c in colours], coef, 0, 0)
    _by_rows(cleared, len(t))
    t = _even(cv2, t, area)
    del colours
    clean = t[::3, ::3][area[::3, ::3]]
    noise = 148.26 * float(np.median(np.abs(clean - np.median(clean)))) if len(clean) else 0.0
    level, low, rest = max(least, NOISES * noise), max(min(LEAST, least), LEAST_NOISES * noise), max(REST, REST_NOISES * noise)
    out = {"noise": round(noise, 2), "level": round(level, 1), "least": round(low, 1), "place": where, "bent": bent}
    cut = slice(l0 - la, l0 - la + max(0, l1 - l0)), slice(p0 - pa, p0 - pa + max(0, p1 - p0))
    if keep:
        out["laid"] = _kept(cv2, whole, where, size, REACH, bent, cut, max(1, dpi // 1800))
    t = t[cut]
    places, depth = _places(cv2, t, low, rest)
    return {**out, "picture": t, "places": places, "depth": depth}


GROW, MOST_GROW = 4, 12  # pixels around a place that are replaced with it: its edge is soft, and the colour is sharper


def replaced(depth, level: float, under, grow: int = GROW) -> np.ndarray:
    """What the repair replaces: the places of `depth` (look) that hold back `level` percent, as far as they lie `under`
    the marks that are left (bool), and `grow` pixels around them."""
    cv2 = _cv2()
    mask = ((depth >= max(1, round(10 * level))) & under).astype(np.uint8)
    return (cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))) if grow > 0 else mask).astype(bool)


def _grey(colours) -> np.ndarray:
    out = np.empty(colours[0].shape, np.float32)

    def part(r):
        np.exp(sum(np.log(np.maximum(c[r].astype(np.float32), 1.0)) for c in colours) / len(colours), out=out[r])
    _by_rows(part, len(out))
    return out


def _places(cv2, t, low: float, rest: float) -> tuple:
    """The places of `t` that hold back `low` percent or more somewhere, out to where they hold back `rest`: as
    infrared.shapes gives them (one pixel wider), each with "d", the most it holds back; and "depth" of `look`."""
    held = 100 * (1 - t)
    count, lab, _, _ = cv2.connectedComponentsWithStats((held > min(rest, low)).astype(np.uint8), connectivity=8)
    good = np.zeros(count, bool)
    good[lab[held >= low]] = True
    good[0] = False
    inner = good[lab]
    mask = cv2.dilate(inner.astype(np.uint8), np.ones((3, 3), np.uint8))
    count, lab, _, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    ys, xs = np.nonzero(mask)
    of = lab[ys, xs]
    order = np.argsort(of, kind="stable")
    ys, xs, of = ys[order], xs[order], of[order]
    size = np.bincount(of, minlength=count)[1:]
    ends = np.cumsum(size)
    starts, most = ends - size, np.zeros(count, np.uint16)
    if count < 2:
        return [], np.zeros(t.shape, np.uint16)
    # most places are specks, one point each: infrared._brush for all of them at once (whole numbers add up exactly, in any order)
    cx, cy = np.add.reduceat(xs, starts) / size, np.add.reduceat(ys, starts) / size
    far = np.maximum.reduceat(np.hypot(xs - np.repeat(cx, size), ys - np.repeat(cy, size)), starts) + 0.5
    speck = far <= np.maximum(3.0, 1.8 * np.sqrt(size / np.pi))
    out = []
    for number, (a, b, x, y, r, one, d) in enumerate(zip(*(v.tolist() for v in (starts, ends, cx, cy, far, speck, np.maximum.reduceat(held[ys, xs], starts)))), 1):
        d = round(d, 1)
        most[number] = round(10 * d)
        if one:
            out.append({"points": [[x, y]], "r": r + 3.0, "pixels": b - a, "d": d})
            continue
        had = len(out)
        infrared._brush(xs[a:b].astype(np.float64), ys[a:b].astype(np.float64), 3.0, 3, out)
        for s in out[had:]:
            s["d"] = d
    return out, np.where(inner, most[lab], 0).astype(np.uint16)


def shown(t) -> np.ndarray:
    """The picture for the page: 8 bit, dust dark on grey."""
    lo, hi = SHOWN
    return np.clip(np.rint((t - lo) * (255 / (hi - lo))), 0, 255).astype(np.uint8)
