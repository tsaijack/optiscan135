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

Needs cv2; without it (`usable`) upstream's way is taken."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import infrared

VERSION = 4
DPIS = (1800, 3600)
MARGIN = 64          # pixels around the window that are read with it: the local levels need film around a place
REACH = (300, 60)    # lines and pixels the infrared may lie off: 9 to 130 lines on one strip of six frames, 2026-12-22
TILE = 640
SMOOTH = 1.5         # pixels of 3600 dpi
NOISES, LEAST_NOISES, REST_NOISES = 7.0, 4.5, 3.85  # the level to begin with, the lowest offered, and where a place ends
LEVEL, LEAST, REST = 7.0, 3.5, 3.0  # percent: the same three, at the least
SHOWN = (0.70, 1.06)  # the transmission that is black and white in the picture for the page


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        return None


def usable(dpi: int, width: int) -> bool:
    return _cv2() is not None and dpi in DPIS and width < 6000


def _spots(cv2, a, least: float) -> np.ndarray:
    """What is darker than its surroundings in the picture `a` (lines x pixels), as far as it is more than `least` (log)."""
    a = np.log(np.maximum(np.asarray(a, np.float32), 1e-3))
    a = cv2.GaussianBlur(a, (0, 0), 1.0) - cv2.GaussianBlur(a, (0, 0), 7.0)
    return np.clip(-a, least, 0.6) - least


def place(ir, colour, reach=REACH) -> dict | None:
    """How the infrared lies on the colour picture: ir[y + dy, x + dx] shows the place of colour[y, x]. `ir` has `reach`
    more lines and pixels on every side than `colour` (one value per pixel). {"dy", "dx": four numbers each: in the
    middle, what comes on from there to the last line and to the last pixel, and with the square of the way along;
    "tiles"}, or None: too little dust."""
    cv2 = _cv2()
    with ThreadPoolExecutor(8) as pool:  # cv2 lets go of the interpreter: the same numbers, sooner
        return _place(cv2, pool, *pool.map(lambda v: _spots(cv2, *v), ((colour, 0.08), (ir, 0.05))), reach)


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


def specks(ir, colour, most: int = 3000) -> np.ndarray:
    """The clear specks of the infrared `ir`, which lies on `colour` but for a few pixels, and where each lies in the
    colour: (line, pixel, lines off, pixels off, how alike) each."""
    cv2 = _cv2()
    a, b = _spots(cv2, colour, 0.06), _spots(cv2, ir, 0.03)
    h, w = a.shape
    room = HALF + NEAR + 1
    count, _, about, middle = cv2.connectedComponentsWithStats((b > 0.02).astype(np.uint8), connectivity=8)
    big = np.flatnonzero((about[:, 4] >= 6) & (about[:, 2] < 60) & (about[:, 3] < 60))
    big = big[big > 0]
    big = big[np.argsort(-about[big, 4], kind="stable")[:most]]
    got = []
    for x, y in middle[big]:
        x, y = int(round(x)), int(round(y))
        if not (room <= y < h - room and room <= x < w - room):
            continue
        m = cv2.matchTemplate(a[y - HALF - NEAR:y + HALF + NEAR + 1, x - HALF - NEAR:x + HALF + NEAR + 1], b[y - HALF:y + HALF + 1, x - HALF:x + HALF + 1], cv2.TM_CCOEFF_NORMED)
        i, j = np.unravel_index(int(m.argmax()), m.shape)
        if not np.isfinite(m[i, j]) or m[i, j] < 0.7 or not (0 < i < 2 * NEAR and 0 < j < 2 * NEAR):
            continue

        def top(p, q, n):
            return 0.5 * (p - n) / (p - 2 * q + n) if p - 2 * q + n else 0.0
        got.append((y, x, i - NEAR + top(m[i - 1, j], m[i, j], m[i + 1, j]), j - NEAR + top(m[i, j - 1], m[i, j], m[i, j + 1]), m[i, j]))
    return np.array(got, np.float64).reshape(-1, 5)


def bend(found: np.ndarray, size) -> np.ndarray | None:
    """What is left after `place`, line by line, from the `specks`: the motor and the holder run unevenly, a few pixels
    to and fro within some 800 lines, the whole line alike (measured on our 135i, 2026-12-22). (lines, 4): lines and
    pixels to add in the middle of the line, and what comes on to its last pixel. None with too few specks."""
    if len(found) < 12:
        return None
    h, w = size
    y, u, off = found[:, 0], found[:, 1] / (w / 2) - 1, -found[:, 2:4]
    plane, at, trust = np.column_stack([np.ones(len(y)), u]), np.arange(0, h + 15, 15.0), np.ones(len(y))
    for _ in range(4):  # a speck that says something else than those beside it is left out little by little
        slow, fast = np.zeros((len(at), 2, 2)), np.zeros((len(at), 2))
        for k, l in enumerate(at):
            v = trust * np.exp(-0.5 * ((y - l) / WIDE) ** 2)
            slow[k] = np.linalg.solve((plane * v[:, None]).T @ plane + np.diag([0.3, 2.0]), (plane * v[:, None]).T @ off)
        here = np.stack([np.interp(y, at, slow[:, 0, c]) + u * np.interp(y, at, slow[:, 1, c]) for c in range(2)], 1)
        for k, l in enumerate(at):
            v = trust * np.exp(-0.5 * ((y - l) / FINE) ** 2)
            fast[k] = (v[:, None] * (off - here)).sum(0) / (v.sum() + 0.3)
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
    rows = y[:, None] + np.float32(reach[0]) + (dy[0] + dy[1] * v + dy[2] * u + dy[3] * v * v).astype(np.float32)
    cols = x[None] + np.float32(reach[1]) + (dx[0] + dx[1] * v + dx[2] * u + dx[3] * v * v).astype(np.float32)
    if bent is not None:
        rows, cols = rows + bent[:, :1] + bent[:, 2:3] * u.astype(np.float32), cols + bent[:, 1:2] + bent[:, 3:4] * u.astype(np.float32)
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


def _mean(cv2, a, n: int) -> np.ndarray:
    """infrared._box both ways (the mean of n x n pixels, the edges held), in cv2: the same but for the last digits, 20 times
    as fast."""
    return cv2.blur(np.asarray(a, np.float32), (n, n), borderType=cv2.BORDER_REPLICATE)


def _film_area(cv2, ir) -> np.ndarray:
    """infrared.film_area with `_mean`."""
    film = infrared._fill_holes(_mean(cv2, ir > infrared._film_cut(ir), 101) > 0.5)
    return _mean(cv2, film, 31) > 0.999


def _even(cv2, t, inside, n: int = 31, wide: int = 127) -> np.ndarray:
    """`t` divided by infrared._local_level(t, inside), with `_mean`; the few places where hardly any clean film is near are
    worked by the original."""
    cell, reach = infrared.CELL, infrared.CELLS
    h, w = t.shape
    film = inside.astype(np.float32)
    pad = ((0, -h % cell), (0, -w % cell))
    total, count = (np.pad(a, pad).reshape(-(-h // cell), cell, -(-w // cell), cell).sum((1, 3)) for a in (t * film, film))
    level = np.where(count >= cell * cell / 2, total / np.maximum(count, 1), 0).astype(np.float32)
    near = cv2.dilate(level, np.ones((2 * reach + 1, 2 * reach + 1), np.uint8), borderType=cv2.BORDER_REPLICATE)
    near = cv2.resize(near, (near.shape[1] * cell, near.shape[0] * cell), interpolation=cv2.INTER_NEAREST)[:h, :w]
    clean = (t >= np.float32(infrared.DARK) * near) | ~inside
    share = _mean(cv2, clean, n)
    if share.min() < 0.1:
        level = infrared._local_level(t, inside, n, wide)
    else:
        level = _mean(cv2, np.where(clean, t, np.float32(0)), n) / share
    out = t / np.maximum(level, np.float32(1e-6))
    out[~inside] = 1.0
    return out


def look(data, ir, window, dpi: int, shift, least=LEVEL, keep: bool = False) -> dict:
    """The infrared of one frame window of a scan (`data`: the pass, `ir`: infrared.raw, both as window_mask takes them):
    {"picture": the light let through, 1.0 clean film (lines x pixels of the window), "places": infrared.shapes with "d",
    "depth": per pixel ten times the "d" of the place it belongs to, 0 outside, "noise", "level", "least": percent,
    "place": see `place`}. `keep`: with "laid" too, the infrared of the window as it lies on the colour picture, one line for
    every 1/1800 inch, before it is evened out and before the light of the dyes is taken off: 1.0 is clean film (irjpeg.py keeps it). "bent": what `again` needs beside "place"."""
    cv2 = _cv2()
    l0, l1, p0, p1 = (int(v) for v in window)
    la, lb = max(0, l0 - MARGIN), min(len(data) - max(shift), len(ir), l1 + MARGIN)
    pa, pb = max(0, p0 - MARGIN), min(data.shape[1], p1 + MARGIN)
    if lb - la < 8 or pb - pa < 8:
        raise ValueError("the frame lies outside the pass")
    colours = [np.asarray(data[la + s:lb + s, pa:pb, c]) for c, s in enumerate(shift)]
    ry, rx = REACH
    ys, xs = np.clip(np.arange(la - ry, lb + ry), 0, len(ir) - 1), np.clip(np.arange(pa - rx, pb + rx), 0, ir.shape[1] - 1)
    raw = np.asarray(ir[ys[0]:ys[-1] + 1], np.float32)[ys - ys[0]][:, xs]
    # the level of every pixel of the sensor goes out before the picture is moved: it belongs to the pixel, not to the film
    area = _film_area(cv2, raw)
    raw /= np.maximum(infrared.clear_level(raw, area=area), np.float32(1e-6))
    whole = raw.copy() if keep else None  # with the bars of the holder as dark as they are
    raw[~area] = 1.0
    grey = _grey(colours)
    where = place(raw, grey)
    size = (lb - la, pb - pa)
    t = _laid(cv2, raw, where, size, REACH)
    bent = bend(specks(t, grey), size) if where else None
    if bent is not None:
        t = _laid(cv2, raw, where, size, REACH, bent=bent)
        for _ in range(AGAIN):
            if np.abs(bent).max() < NEAR / 2:
                break
            # specks near the end of NEAR were not seen, and those beside them pulled the line their way: once more from where they lie now
            more = bend(specks(t, grey), size)
            if more is None or np.abs(more).max() < 0.5:
                break
            bent = bent + more
            t = _laid(cv2, raw, where, size, REACH, bent=bent)
        where["bend"] = round(float(np.abs(bent[:, :2]).max()), 1)
    del grey
    area = _laid(cv2, area.astype(np.uint8), where, size, REACH, nearest=True, bent=bent).astype(bool)
    del raw
    t = cv2.GaussianBlur(t, (0, 0), sigmaX=SMOOTH, sigmaY=max(0.6, SMOOTH * dpi / 3600))
    ones = np.ones(size[1], np.float32)
    stride = infrared._fit_stride(size)
    coef = infrared._picture_fit(infrared._ratio(t[::stride, ::stride], ones[::stride], area[::stride, ::stride]),
                                 np.stack([c[::stride, ::stride] for c in colours], axis=-1).reshape(-1, 3), area[::stride, ::stride])
    t = _even(cv2, infrared._transmission(t, ones, area, colours, coef, 0, 0), area)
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


def again(data, ir, window, dpi: int, shift, where, bent, smooths) -> list:
    """The infrared of a window that `look` has laid on the colours before (`where`: its "place", `bent`), evened out by each of `smooths`
    pixels: 1.0 clean film, lines x pixels of the window. As "picture" of `look`, without looking for the place and the dust. For mould.py."""
    cv2 = _cv2()
    l0, l1, p0, p1 = (int(v) for v in window)
    la, lb = max(0, l0 - MARGIN), min(len(data) - max(shift), len(ir), l1 + MARGIN)
    pa, pb = max(0, p0 - MARGIN), min(data.shape[1], p1 + MARGIN)
    size, (ry, rx) = (lb - la, pb - pa), REACH
    ys, xs = np.clip(np.arange(la - ry, lb + ry), 0, len(ir) - 1), np.clip(np.arange(pa - rx, pb + rx), 0, ir.shape[1] - 1)
    raw = np.asarray(ir[ys[0]:ys[-1] + 1], np.float32)[ys - ys[0]][:, xs]
    area = _film_area(cv2, raw)
    raw /= np.maximum(infrared.clear_level(raw, area=area), np.float32(1e-6))
    raw[~area] = 1.0
    rows, cols = _places_of(where, size, REACH, bent)
    laid = cv2.remap(raw, cols, rows, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    area = cv2.remap(area.astype(np.uint8), cols, rows, cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE).astype(bool)
    del raw, rows, cols
    stride, ones = infrared._fit_stride(size), np.ones(size[1], np.float32)
    thin = np.s_[::stride, ::stride]

    def colour(c, at=np.s_[:]):
        return np.asarray(data[la + shift[c]:lb + shift[c], pa:pb, c])[at]
    first = cv2.GaussianBlur(laid, (0, 0), sigmaX=SMOOTH, sigmaY=max(0.6, SMOOTH * dpi / 3600))
    coef = infrared._picture_fit(infrared._ratio(first[thin], ones[::stride], area[thin]), np.stack([colour(c, thin) for c in range(3)], axis=-1).reshape(-1, 3), area[thin])
    with ThreadPoolExecutor(4) as pool:  # the light the dyes hold back, once for all
        dyes = np.exp(-sum(pool.map(lambda c: np.log(np.maximum(colour(c).astype(np.float32), np.float32(infrared.FLOOR))) * np.float32(coef[c]), range(3))) - np.float32(coef[3]))

        def one(smooth):
            t = first if smooth == SMOOTH else cv2.GaussianBlur(laid, (0, 0), sigmaX=smooth, sigmaY=max(0.6, smooth * dpi / 3600))
            t = np.maximum(t, np.float32(1e-4)) * dyes
            t[~area] = 1.0
            return _even(cv2, t, area)[l0 - la:l0 - la + max(0, l1 - l0), p0 - pa:p0 - pa + max(0, p1 - p0)]
        return list(pool.map(one, smooths))


GROW, MOST_GROW = 4, 12  # pixels around a place that are replaced with it: its edge is soft, and the colour is sharper


def replaced(depth, level: float, under, grow: int = GROW) -> np.ndarray:
    """What the repair replaces: the places of `depth` (look) that hold back `level` percent, as far as they lie `under`
    the marks that are left (bool), and `grow` pixels around them."""
    cv2 = _cv2()
    mask = ((depth >= max(1, round(10 * level))) & under).astype(np.uint8)
    return (cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))) if grow > 0 else mask).astype(bool)


def _grey(colours) -> np.ndarray:
    return np.exp(sum(np.log(np.maximum(c.astype(np.float32), 1.0)) for c in colours) / len(colours))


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
    ends = np.cumsum(np.bincount(of, minlength=count)[1:])
    out, most = [], np.zeros(count, np.uint16)
    for number, (a, b) in enumerate(zip(np.concatenate([[0], ends[:-1]]).astype(int), ends), 1):
        y, x, had = ys[a:b], xs[a:b], len(out)
        infrared._brush(x.astype(np.float64), y.astype(np.float64), 3.0, 3, out)
        d = round(float(held[y, x].max()), 1)
        most[number] = round(10 * d)
        for s in out[had:]:
            s["d"] = d
    return out, np.where(inner, most[lab], 0).astype(np.uint16)


def shown(t) -> np.ndarray:
    """The picture for the page: 8 bit, dust dark on grey."""
    lo, hi = SHOWN
    return np.clip(np.rint((t - lo) * (255 / (hi - lo))), 0, 255).astype(np.uint8)
