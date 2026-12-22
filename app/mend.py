"""The repair of a frame with many small places, several of them to one run of the model. Local addition (Film-scanner,
2026-12-22), not upstream.

dust.repair_picture gives the model a piece of 512 pixels for every place that is not near another: 1.7 s a speck, minutes a
frame. The model looks at what is around a place, and around a speck that is a few dozen pixels. So the cut-outs of small places
are laid side by side in one piece: 25 of 102 pixels, or 4 of 256. Measured on specks laid over clean film, where the picture
under them is known (125 of them): off by 3.7 of 255 on the average and 6.7 at the 95th percentile, against 3.4 and 6.5 with a
piece for each; a blur gives 4.5 and 11.9. What is too large for a cut-out (mould, long scratches) has its pieces as before,
and takes the small places near it along."""

from __future__ import annotations

import numpy as np

CELLS = ((44, 102), (100, 256))  # a place up to so many pixels long: the side of its cut-out
CLEAR = 20                       # pixels a place keeps from the side of a cut-out that it shares with another


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        return None


def usable() -> bool:
    return _cv2() is not None


def plan(mask: np.ndarray) -> list:
    """What the model is asked, in order: ("piece", [(y0, x0, now)]) or ("cells", side, [(y0, x0, now), ...]); `now`: what
    is filled there. Every pixel of `mask` is in one of them, once. Nothing here hangs on the picture."""
    import dust
    cv2 = _cv2()
    side, room = dust.SIDE, dust.INNER
    h, w = mask.shape
    out, left = [], mask.copy()
    count, lab, about, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    large = np.maximum(about[:, 2], about[:, 3]) > CELLS[-1][0]
    large[0] = False
    big = large[lab]
    while True:
        rows = np.flatnonzero(big.any(axis=1))
        if not len(rows):
            break
        y = int(rows[0])
        x = int(np.flatnonzero(big[y])[0])
        y0, x0 = min(max(y - 96, 0), max(h - side, 0)), min(max(x - side // 2, 0), max(w - side, 0))
        here = (slice(y0, y0 + side), slice(x0, x0 + side))
        inner = np.zeros((side, side), dtype=bool)
        inner[(room if y0 else 0):(side - room if y0 + side < h else side), (room if x0 else 0):(side - room if x0 + side < w else side)] = True
        now = left[here] & inner
        now[y - y0, x - x0] = True
        left[here] &= ~now
        big[here] &= ~now
        out.append(("piece", side, [(y0, x0, now)]))
    count, lab, about, _ = cv2.connectedComponentsWithStats(left.astype(np.uint8), connectivity=8)
    boxes, size = about[:, :4].astype(int), np.maximum(about[:, 2], about[:, 3])
    waits = np.ones(count, bool)
    waits[0] = False
    under = 0
    for most, cell in CELLS:
        cells = []
        for c in np.flatnonzero((size > under) & (size <= most)):
            if not waits[c]:
                continue
            x, y, bw, bh = boxes[c]
            y0, x0 = int(min(max(y + bh // 2 - cell // 2, 0), h - cell)), int(min(max(x + bw // 2 - cell // 2, 0), w - cell))
            # the others that lie well inside the same cut-out are filled with it
            along = waits & (size <= most) & (boxes[:, 0] >= x0 + CLEAR) & (boxes[:, 1] >= y0 + CLEAR) \
                & (boxes[:, 0] + boxes[:, 2] <= x0 + cell - CLEAR) & (boxes[:, 1] + boxes[:, 3] <= y0 + cell - CLEAR)
            along[c] = True
            waits &= ~along
            cells.append((y0, x0, along[lab[y0:y0 + cell, x0:x0 + cell]]))
        each = (side // cell) ** 2
        out += [("cells", cell, cells[i:i + each]) for i in range(0, len(cells), each)]
        under = most
    return out


def _grained(tile, got, hidden, now, rng):
    """`got` in the place of `tile` where `now`, with grain as uneven as the film next to the place (dust.repair_picture)."""
    cv2 = _cv2()

    def blur(a, k):  # dust.blur, in cv2
        return cv2.blur(np.ascontiguousarray(a, np.float32), (2 * k + 1, 2 * k + 1), borderType=cv2.BORDER_REPLICATE)

    def grow(m, k):
        return cv2.dilate(m.astype(np.uint8), np.ones((2 * k + 1, 2 * k + 1), np.uint8)) > 0
    ring = grow(hidden, 10) & ~grow(hidden, 2)
    share = np.maximum(blur(ring, 12), 1e-3)[..., None]
    fine, gave = tile - blur(tile, 1), got - blur(got, 1)
    want = blur(np.where(ring[..., None], fine ** 2, 0), 12) / share
    have = blur(np.where(now[..., None], gave ** 2, 0), 12) / np.maximum(blur(now, 12), 1e-3)[..., None]
    noise = rng.standard_normal(size=tile.shape, dtype=np.float32)
    noise -= blur(noise, 1)
    noise /= noise.std()
    return np.where(now[..., None], got + noise * np.sqrt(np.maximum(want - have, 0)), tile)


def repair(picture: np.ndarray, mask: np.ndarray, fill, seed: int = 0, progress=None, piece=None) -> None:
    """Fills `mask` in `picture` (float32 sRGB 0..1), in place. `fill`, `seed` and `progress` as in dust.repair_picture;
    `piece(k, of, boxes, parts)`: before the first run (k = 0) and after run k of `of`, with every place it filled."""
    import dust
    side = dust.SIDE
    h, w = picture.shape[:2]
    if h < side or w < side:
        raise dust.NotRepaired(f"the frame is {w} x {h} pixels, smaller than the piece of {side} the model takes")
    runs, rng = plan(mask), np.random.default_rng(seed)
    total, done = int(mask.sum()), 0
    if piece:
        piece(0, len(runs), None, None)
    for k, (_, cell, cells) in enumerate(runs, 1):
        across = side // cell
        tile = np.empty((side, side, 3), np.float32)
        tile[:] = picture[cells[0][0], cells[0][1]]
        hidden = np.zeros((side, side), bool)
        at = [(slice(i // across * cell, (i // across + 1) * cell), slice(i % across * cell, (i % across + 1) * cell)) for i in range(len(cells))]
        for (y0, x0, _), o in zip(cells, at):
            here = (slice(y0, y0 + cell), slice(x0, x0 + cell))
            tile[o], hidden[o] = picture[here], mask[here]
        got = fill(tile, hidden)
        boxes, parts = [], []
        for (y0, x0, now), o in zip(cells, at):
            here = (slice(y0, y0 + cell), slice(x0, x0 + cell))
            # only its own pixels: two cut-outs of a run may lie over each other
            picture[here][now] = _grained(tile[o], np.where(now[..., None], got[o], tile[o]), hidden[o], now, rng)[now]
            done += int(now.sum())
            if piece:
                ys, xs = np.flatnonzero(now.any(axis=1)), np.flatnonzero(now.any(axis=0))
                box = [x0 + int(xs[0]), y0 + int(ys[0]), x0 + int(xs[-1]) + 1, y0 + int(ys[-1]) + 1]
                boxes.append(box)
                parts.append(picture[box[1]:box[3], box[0]:box[2]])
        if progress:
            progress(done, total)
        if piece:
            piece(k, len(runs), boxes, parts)
