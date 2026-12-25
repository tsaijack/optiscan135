"""Join N >= 2 stored passes of the same stretch of film, taken with different
(or equal) line exposures, into one pass in which every colour channel uses the
light of every pass where that pass does not clip; report how the result
compares with the baseline (the shortest pass alone, which is what a single
exposure for all three colours gives).

    python3 tools/merge.py local/scans/<time>-backtest [--out DIR] [--sheet]
                           [--passes 1,2,3 | --short N --long N]

Needs numpy (the system python3 has it; --sheet also Pillow). Nothing here
talks to the scanner.

The input is a directory with frame-1.raw, frame-2.raw, ... and passes.json
whose "passes" list has, per pass, "exposure" and "reverse" (ran backwards).
Two layouts:

* `optiscan backtest`: all passes are of ONE stretch (one group);
* `optiscan scan --plan --per-channel`: each entry also has "frame" (1-based),
  "pass_of_frame" (0-based) and maybe "window_pixels"; passes with the same
  "frame" are one group over the same lines (pass 0 forward, then alternately
  backward and forward). Without "frame" all passes are one group.

Per group, one at a time (a frame pass is about 180 MB):

1. Reference = the pass with the smallest exposure (the first if equal): the
   baseline, and the lines and scale of the result. Every other pass is turned
   round along the holder if it ran backwards.
2. Shift map against the reference: green, across-pixel difference of the
   centre strip (as tools/backtest.py), blocks of 200 lines searched around the
   global shift; the line shift refined to a fraction by a parabola through the
   correlation at the neighbouring lines. Blocks whose correlation is below
   0.25 take the shift from their good neighbours; median of three over the
   blocks; linear in between. Fewer than three good blocks (MIN_BLOCKS): the
   pass is dropped with a message, the rest goes on.
3. The pass is resampled onto the reference's lines (linear between two lines
   along, the rounded shift across). Lines or pixels without data get weight 0.
4. Per channel pass = a * reference + b fitted on block means (8 x 8 pixels)
   where both are inside the range, dropping outliers; the scale between the
   passes is measured, not assumed. The level at which the pass clips is found
   per channel from the same blocks (65535 if it does not).
5. Weight w_i of a pass: 1 below 0.85, falling to 0 at 0.95 of its clip level,
   from the largest value within 2 lines and 2 pixels; 0 without data. The
   reference has w = 1 everywhere.
6. merged = sum_i(w_i * E_i * y_i) / sum_i(w_i * E_i) per channel and pixel,
   y_i = (x_i - b_i) / a_i the pass brought to the reference's scale, E_i its
   exposure. Where two passes are valid the short one keeps its share
   E_short / (E_short + E_long): all the light is used.

Output (--out, default the input directory): one group -> merged.raw (format of
frame-1.raw, on the reference's lines) and merged.json (one frame's entry);
several groups -> merged-<frame>.raw each and one merged.json {"frames": [entry
per frame]}. An entry has: frame, reference {pass, exposure}, passes (per pass:
exposure, backward, used, fit per channel {a, b, spread, clip}, blocks, lines
without data, or the reason it was dropped), dropped, reference_only (a frame
left with only the reference is copied as is), lines, and stats: share (by the
number of passes that contributed per pixel), light_gain (mean of sum w_i E_i /
E_ref), noise (32 x 32 blocks of film, not of the holder's bar, in three bands
of level, "dense", "middle" and "thin": baseline, merged, ratio, and the ratio
the light alone would give, 1 / sqrt of the light gain in those blocks; the
dense band is also the entry itself, the three are in "bands"). Part of the measured noise is film
grain common to all passes, so the measured ratio is expected to be closer to 1
than the predicted one.

--sheet also writes compare-<frame>.png (compare.png for one group): per
channel the densest (lowest level) 256 x 256 region inside the picture,
baseline left, merged right, grey, both stretched linearly over the 2nd..98th
percentile of the baseline crop. Nothing else is done to the pictures.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
import backtest as bt  # noqa: E402
import closer  # noqa: E402
from optiscan.picture.threads import in_order  # noqa: E402

FULL = 65535.0
# Share of a pass's clip level (65535 where none is found) up to which it is
# used whole, and from which not at all. 0.85 / 0.95 gave a green cast and
# streaks along the holder in the thin places of the frame of 2026-12-07 22:06:
# a channel reads low well before it clips (green at exposure 12: 6 % low at
# 0.97 of the clip level found, 14 % at 1.1), and the level in the picture's
# scale at which a pixel is full differs from pixel to pixel with the shading
# table. With 0.50 / 0.65 block means of the join stay within 0.5 of 255 of
# the reference in the positive (4.1 before, green).
W_ONE, W_ZERO = 0.50, 0.65
GOOD = 0.25          # block correlation that counts as a match
MIN_BLOCKS = 3
NAMES = bt.CHANNELS


class MergeError(Exception):
    pass


# ---- passes and groups -----------------------------------------------------

def read_passes(src: Path, width: int = bt.LINE_PIXELS) -> list:
    """[record] per frame-N.raw: dict(number, path, exposure, backward, frame,
    pass_of_frame, window, width). The raw data is loaded later, one group at a
    time, as lines of `width` pixels."""
    # frame-N.raw only: a scan at sensor speed 1 in ultra resolution keeps frame-N-sensor.raw beside them
    files = sorted((f for f in src.glob("frame-*.raw") if re.fullmatch(r"frame-\d+", f.stem)), key=lambda f: int(f.stem.split("-")[1]))
    plan = src / "passes.json"
    meta = json.loads(plan.read_text())["passes"] if plan.exists() else []
    out = []
    for k, f in enumerate(files):
        number = int(f.stem.split("-")[1])
        m = meta[number - 1] if number <= len(meta) else {}  # by its number: some may be made into frames already (app/ahead.py)
        out.append({"number": number, "path": f, "exposure": m.get("exposure"),
                    "backward": bool(m.get("reverse", k % 2 == 1 and not meta)),
                    "frame": m.get("frame"), "pass_of_frame": m.get("pass_of_frame"),
                    "window": m.get("window_pixels"), "width": width})
    return out


def select(recs: list, passes: list | None) -> list:
    if passes is None:
        return recs
    by = {r["number"]: r for r in recs}
    bad = [n for n in passes if n not in by]
    if bad or len(set(passes)) != len(passes):
        raise MergeError("--passes must name different passes of the directory (have %s)" % sorted(by))
    return [by[n] for n in passes]


def groups(recs: list) -> list:
    """[(frame or None, [records])] in order of first appearance."""
    out: dict = {}
    for r in recs:
        out.setdefault(r["frame"], []).append(r)
    return list(out.items())


def reference_first(recs: list) -> tuple:
    """(reference record, the others in order): the reference has the smallest
    exposure, the first of them if equal."""
    if any(r["exposure"] is None for r in recs):
        raise MergeError("no exposure in passes.json")
    ref = min(recs, key=lambda r: (r["exposure"], recs.index(r)))
    return ref, [r for r in recs if r is not ref]


def raw_of(rec: dict) -> np.ndarray:
    """The pass along the holder, lines running like a forward pass."""
    a = rec["raw"] if "raw" in rec else bt.load(rec["path"], rec.get("width", bt.LINE_PIXELS))
    return a[::-1] if rec["backward"] else a


# ---- shift map -------------------------------------------------------------

def block_corr(x: np.ndarray, y: np.ndarray, start: int, dy: int, dx: int, margin: int) -> float:
    """Correlation of a block x (BLOCK lines) against y moved by (dy, dx)."""
    n = x.shape[0]
    if start + dy < 0 or start + dy + n > y.shape[0]:
        return -1.0
    w = x.shape[1]
    v = y[start + dy : start + dy + n, margin + dx : margin + dx + w]
    xx, vv = x - x.mean(), v - v.mean()
    return float((xx * vv).sum() / np.sqrt((xx * xx).sum() * (vv * vv).sum() + 1e-12))


# Share of the pass's lines within which the whole of a later pass is first
# looked for against the reference, before the blocks look near that place.
# The blocks alone reach BLOCK_REACH lines (130), made for 3600 dpi; at 7200
# the later passes of an OptiScan frame of 2026-12-13 lay 203 and 397 lines
# late, no block matched and both were dropped.
GLOBAL_SHARE = 0.3
OUTLIER_LINES = 2.0  # a block's shift this far from the median of it and its neighbours is taken for a mistake
OUTLIER_PIXELS = 1


def global_shift(fa: np.ndarray, fb: np.ndarray, margin: int) -> int:
    """Lines by which the feature fb lies off fa as a whole (fb[i + g] ~ fa[i]);
    where the best place does not match (correlation below GOOD), what single blocks say (shift_by_blocks)."""
    reach = max(bt.BLOCK_REACH, int(min(fa.shape[0], fb.shape[0]) * GLOBAL_SHARE))
    (g, _), c = bt.best_shift(fa, fb, (reach, margin), margin)
    return int(g) if c >= GOOD else shift_by_blocks(fa, fb, margin, reach)


def shift_by_blocks(fa: np.ndarray, fb: np.ndarray, margin: int, reach: int) -> int:
    """global_shift for two passes that wander against each other (some pixels across, ten lines along), so that no one place
    matches all of their lines: every fourth block is looked for by itself within `reach`, and the best of those that another
    one bears out (within BLOCK_REACH / 2) says where. 0 when no two do. Local addition (Film-scanner, 2026-12-23): on
    our 135i a pass forward lies 112 to 130 lines after the one back over the same frame, at the end of what the blocks reach
    from 0, and the second pass of a frame of plain sharp picture was dropped."""
    found = []
    for start in range(bt.BLOCK, fa.shape[0] - bt.BLOCK + 1, 4 * bt.BLOCK):
        (dy, _), c = bt.block_shift(fa, fb, start, margin, reach)
        if c >= GOOD:
            found.append((c, dy))
    sure = [(c, dy) for i, (c, dy) in enumerate(found) if any(abs(dy - o) <= bt.BLOCK_REACH / 2 for j, (_, o) in enumerate(found) if j != i)]
    return int(max(sure)[1]) if sure else 0


def shift_map(short: np.ndarray, long: np.ndarray, strip: slice | None = None, margin: int | None = None, block: int | None = None) -> list:
    """[(centre line on the short pass, dy (fractional), dx, correlation)] per
    block of the green feature; long[i + dy] ~ short[i]. The blocks are looked
    for around the shift of the whole pass (global_shift). `strip`: the pixels looked at (tools/backtest.py: STRIP);
    `margin`: how many pixels across the passes may lie apart (REACH); `block`: lines of a block (BLOCK), for a pass laid
    already, which is looked for near its place only."""
    margin = bt.REACH[1] if margin is None else margin
    fa, fb = bt.feature(short, 1, margin, strip), bt.feature(long, 1, margin, strip)
    g = global_shift(fa, fb, margin) if block is None else 0
    reach, block = (None, bt.BLOCK) if block is None else (AGAIN, block)
    fb = fb[g:] if g >= 0 else np.concatenate([np.zeros((-g, fb.shape[1])), fb])  # fb[i] now ~ fa[i] near the blocks
    rows = []
    for start in range(0, fa.shape[0] - block + 1, block):
        (dy, dx), c = bt.block_shift(fa, fb, start, margin, reach, block)
        sub = float(dy)
        if c >= GOOD:
            x = fa[start : start + block, margin : fa.shape[1] - margin]
            cs = [block_corr(x, fb, start, dy + e, dx, margin) for e in (-1, 0, 1)]
            den = cs[0] - 2 * cs[1] + cs[2]
            if cs[0] > -1 and cs[2] > -1 and den < 0:
                sub = dy + float(np.clip(0.5 * (cs[0] - cs[2]) / den, -0.5, 0.5))
        rows.append((start + bt.SKIP_LINES + block / 2, sub + g, dx, c))
    return rows


def line_shifts(rows: list, n: int) -> tuple:
    """(dy per line, dx per line, cleaned rows): bad blocks filled from good
    neighbours, median of three, linear between the block centres."""
    good = [k for k, r in enumerate(rows) if r[3] >= GOOD]
    if len(good) < MIN_BLOCKS:
        raise MergeError("only %d of %d blocks match (correlation >= %.2f); passes cannot be aligned"
                         % (len(good), len(rows), GOOD))
    pos = np.array([r[0] for r in rows])
    dy = np.interp(pos, pos[good], [rows[k][1] for k in good])
    dx = np.interp(pos, pos[good], [rows[k][2] for k in good])
    pad = lambda v: np.concatenate([v[:1], v, v[-1:]])
    med = lambda v: np.median([pad(v)[:-2], pad(v)[1:-1], pad(v)[2:]], axis=0)
    # the median of three only where a block stands out from it: taken everywhere it flattened the bend of a
    # wandering shift by a line once every block matched (global_shift found the first block too)
    dy = np.where(np.abs(dy - med(dy)) > OUTLIER_LINES, med(dy), dy)
    dx = np.where(np.abs(dx - med(dx)) > OUTLIER_PIXELS, med(dx), dx)
    lines = np.arange(n)
    return np.interp(lines, pos, dy), np.rint(np.interp(lines, pos, dx)).astype(int), good


# ---- resampling ------------------------------------------------------------

# Local addition (Film-scanner, 2026-12-23): the frames of a 135i, joined with a look at their whole width. The holder of
# ours lies up to 8 pixels aside and turned by up to 0.0025 on the way back, so a pass that fits in the middle strip
# may lie 4 lines off at the sides, where nothing was looked at.
SIDES = (slice(1000, 1400), slice(3800, 4200))  # strips beside the middle one, for lines of 5184 pixels
ACROSS = 20          # pixels the passes may lie apart: one that lies 15 off is left so (optiscan/picture/drift.py: LEAST)
TURNED = 0.5         # lines at a side strip under which no turn is made of what the strips say
OFF, NEAR = 3.0, 1.0  # lines or pixels a block (and pixels an edge of the window) may lie off once a pass is laid; further off than
                      # NEAR it is laid once more, by shorter blocks: SHORT lines, looked for AGAIN lines either way
SHORT, AGAIN = 100, 16
ENOUGH = 0.9         # the share of the blocks of a strip, and of an edge, that lie so


def turned_shifts(short: np.ndarray, long: np.ndarray, n: int, block: int | None = None) -> tuple:
    """(dy per line in the middle, dx per line, turn per line: lines more for a pixel to the right, or None; the rows and
    good blocks of the strip dy is from) of a pass against the reference by three strips across. A strip that
    says too little is done without; `block`: as shift_map has it. MergeError when neither the middle one nor both others match."""
    middle = lambda s: (s.start + s.stop - 1) / 2
    found, why = {}, ""
    for strip, rows in in_order(lambda strip: (strip, shift_map(short, long, strip, ACROSS, block)), (bt.STRIP, *SIDES)):
        try:
            found[middle(strip)] = (*line_shifts(rows, n), rows)
        except MergeError as e:
            why = why or str(e)  # the words alone: the exception holds the passes, and Windows removes no mapped file
    x0 = middle(bt.STRIP)
    if x0 not in found and len(found) < 2:
        raise MergeError(why)
    xs = sorted(found)
    if x0 in found:
        dy, _, good, rows = found[x0]
        far = [x for x in xs if x != x0]
        turn = sum((x - x0) * (found[x][0] - dy) for x in far) / sum((x - x0) ** 2 for x in far) if far else np.zeros(n)
    else:
        (a, b), (_, _, good, rows) = xs, found[xs[0]]
        turn = (found[b][0] - found[a][0]) / (b - a)
        dy = found[a][0] + turn * (x0 - a)
    dx = np.rint(np.mean([found[x][1] for x in xs], axis=0)).astype(int)
    if block is None and np.abs(turn).max() * (middle(SIDES[1]) - x0) < TURNED:
        turn = None
    return dy, dx, turn, rows, good


def lay(ref: np.ndarray, other: np.ndarray) -> tuple:
    """The pass `other` laid on the reference by the whole width: (its lines, valid mask, rows, good blocks of turned_shifts).
    MergeError when it does not lie on it afterwards."""
    n = ref.shape[0]
    dy, dx, turn, rows, good = turned_shifts(ref, other, n)
    laid, valid = resample(other, dy, dx, n, turn)
    if lies_apart(ref, laid, valid, NEAR):
        try:
            more, aside, turned, _, _ = turned_shifts(ref, laid, n, SHORT)
        except MergeError:
            pass
        else:
            at, lines = np.arange(n) + more, np.arange(n)
            turn = turned + (0 if turn is None else np.interp(at, lines, turn))
            dy, dx = more + np.interp(at, lines, dy), aside + np.rint(np.interp(at, lines, dx)).astype(int)
            laid, valid = resample(other, dy, dx, n, turn)
        if apart := lies_apart(ref, laid, valid):
            raise MergeError("it does not lie on the other pass (%s)" % apart)
    del laid
    return *closer.closer(ref, other, dy, dx, turn), rows, good


def lies_apart(ref: np.ndarray, laid: np.ndarray, valid: np.ndarray, most: float = OFF) -> str:
    """Where a pass laid on the reference still does not lie on it, in words; "" when it does as far as the picture (at
    the left, in the middle and at the right) and the two edges of the holder's window say: ENOUGH of the places within `most`."""
    first, last = (int(v) for v in np.flatnonzero(valid.any(axis=1))[[0, -1]]) if valid.any() else (0, 0)
    if last - first < bt.SKIP_LINES + bt.BLOCK:
        return "too few lines in common"
    a, b = ref[first:last + 1], laid[first:last + 1]
    said = []
    for name, strip in (("left", SIDES[0]), ("middle", bt.STRIP), ("right", SIDES[1])):
        fa, fb = (bt.feature(v, 1, ACROSS, strip) for v in (a, b))
        found = list(in_order(lambda start: bt.block_shift(fa, fb, start, ACROSS, ACROSS), range(0, len(fa) - bt.BLOCK + 1, bt.BLOCK)))
        off = [max(abs(v) for v in shift) for shift, c in found if c >= GOOD]
        if len(off) >= MIN_BLOCKS and np.mean(np.array(off) <= most) < ENOUGH:
            said.append("%s: %d of %d places more than %d pixels off" % (name, sum(v > most for v in off), len(off), most))
    if ref.shape[1] == bt.LINE_PIXELS:
        from optiscan.picture import drift
        ea, eb = (drift._edges(v, 0, len(a), bt.BLOCK) for v in (a, b))
        for name, side in (("left", 1), ("right", 2)):
            off = np.abs(ea[:, side] - eb[:, side])
            off = off[np.isfinite(off)]
            if len(off) >= MIN_BLOCKS and np.mean(off <= OFF) < ENOUGH:
                said.append("%s edge of the window up to %.0f pixels off" % (name, off.max()))
    return "; ".join(said)


TAPS = 3  # Lanczos 3 along the holder: six lines
AT_ONCE = 128  # lines a thread resamples before the next one's turn (about a tenth of a second)


def resample(long: np.ndarray, dy: np.ndarray, dx: np.ndarray, n: int, turn: np.ndarray | None = None) -> tuple:
    """(long on the short pass's grid as float32 (n, pixels, 3), valid mask
    (n, pixels)). Along the holder Lanczos 3 over six lines: between two lines
    (the earlier way) lost 5 to 10 % of the film's fine structure above 0.25
    periods per pixel even for passes in one direction (docs/protocol.md, "What
    the join keeps of the grain"). Across, the rounded shift. The lines are made on
    threads (optiscan/picture/threads.py). `turn` (turned_shifts): dy is that of the middle strip, and so much more
    for every pixel to the right of it."""
    h, w = long.shape[0], long.shape[1]
    out = np.zeros((n, w, 3), np.float32)
    valid = np.zeros((n, w), bool)
    cols = np.arange(w)

    # the weights of the six lines for a thousand places between two lines
    x = np.arange(1001)[:, None] / 1000 - np.arange(-TAPS + 1, TAPS + 1)
    table = np.sinc(x) * np.sinc(x / TAPS)
    table = (table / table.sum(1, keepdims=True)).astype(np.float32)

    def turned(first: int) -> None:
        for k in range(first, min(first + AT_ONCE, n)):
            p = k + dy[k] + turn[k] * (cols - (bt.STRIP.start + bt.STRIP.stop - 1) / 2)
            i0, src = np.floor(p).astype(int), cols + dx[k]
            s = np.clip(src, 0, w - 1)
            wts = table[((p - i0) * 1000).astype(int)]
            total = np.zeros((w, 3), np.float32)
            for t in range(2 * TAPS):
                total += long[np.clip(i0 + t - TAPS + 1, 0, h - 1), s] * wts[:, t, None]
            ok = (src >= 0) & (src < w) & (i0 - TAPS + 1 >= 0) & (i0 + TAPS < h)
            out[k][ok], valid[k] = total[ok], ok

    def part(first: int) -> None:
        for k in range(first, min(first + AT_ONCE, n)):
            p = k + dy[k]
            i0 = int(np.floor(p))
            taps = np.arange(i0 - TAPS + 1, i0 + TAPS + 1)
            if taps[0] < 0 or taps[-1] >= h:
                continue
            x = p - taps
            wt = np.sinc(x) * np.sinc(x / TAPS)
            wt = (wt / wt.sum()).astype(np.float32)
            src = cols + dx[k]
            s = np.clip(src, 0, w - 1)
            out[k] = np.tensordot(wt, long[taps][:, s].astype(np.float32), axes=1)
            valid[k] = (src >= 0) & (src < w)

    for _ in in_order(part if turn is None else turned, range(0, n, AT_ONCE)):  # every line stands on its own: no two threads write to one
        pass
    return out, valid


# ---- scale fit and merge ---------------------------------------------------

def block_means(short: np.ndarray, longr: np.ndarray, valid: np.ndarray, c: int) -> tuple:
    """(short, long) means over 8 x 8 pixels, only where all 64 have long data."""
    n8, w8 = valid.shape[0] // 8 * 8, valid.shape[1] // 8 * 8
    ok = valid[:n8, :w8].reshape(n8 // 8, 8, w8 // 8, 8).all(axis=(1, 3))
    mean = lambda z: z[:n8, :w8].astype(np.float32).reshape(n8 // 8, 8, w8 // 8, 8).mean(axis=(1, 3))
    return mean(short[:, :, c])[ok].astype(np.float64), mean(longr[:, :, c])[ok].astype(np.float64)


def robust_line(x: np.ndarray, y: np.ndarray) -> tuple:
    keep = np.ones(x.size, bool)
    for _ in range(6):
        a, b = np.polyfit(x[keep], y[keep], 1)
        r = y - (a * x + b)
        sd = 1.4826 * np.median(np.abs(r[keep] - np.median(r[keep])))
        if sd == 0:  # the line goes through the points it kept exactly (equal passes): nothing to throw out
            break
        new = np.abs(r) < 3 * sd
        if (new == keep).all() or new.sum() < 2:  # fewer than two left: rounding error alone (equal passes), keep the fit
            break
        keep = new
    return float(a), float(b), float(sd)


def fit_scale(short: np.ndarray, longr: np.ndarray, valid: np.ndarray, c: int) -> tuple:
    """(a, b, spread, clip) for long = a * short + b on 8 x 8 block means,
    and the level at which the long pass clips (65535 if it does not).
    First a line through the darker half of the blocks; the blocks where the
    long pass falls under it by more than 3 % in the brightest 15 % say
    whether and where the long pass clips (their 90th percentile), and so do
    the brightest hundredth of the blocks alone (their median); then the
    fit again on the blocks below 0.8 of the clip level."""
    x, y = block_means(short, longr, valid, c)
    if x.size < 200:
        raise MergeError("too few pixels with data to fit the scale (%s)" % NAMES[c])
    lower = x <= np.median(x)
    a0, b0, _ = robust_line(x[lower], y[lower])
    pred = a0 * x + b0
    top = pred > np.percentile(pred, 85)
    sag = top & (y < 0.97 * pred)
    clip = FULL
    if sag.sum() > 0.5 * top.sum():
        clip = float(np.percentile(y[top], 90))
    # a pass that clips only in the thinnest places of the negative (a hundredth of the blocks): the rule above
    # does not see it and the clipped light was averaged in (red of the frame of 2026-12-13 at exposures 2.9, 4.9
    # and 10.8 came out 3 % low at 32000, 8 % at 41000 and 12 % at 47000 against the pass at 2.9 alone)
    peak = pred >= np.sort(pred)[-max(50, pred.size // 100)]
    if np.median(y[peak]) < 0.97 * np.median(pred[peak]):
        clip = min(clip, float(np.median(y[peak])))
    use = y < 0.8 * clip
    if use.sum() < 200:
        raise MergeError("too few pixels inside the range to fit the scale (%s)" % NAMES[c])
    a, b, sd = robust_line(x[use], y[use])
    return a, b, sd, clip


def box_max(v: np.ndarray, r: int = 2) -> np.ndarray:
    """Largest value within +-r lines and pixels (v: (n, w))."""
    out = v.copy()
    for k in range(1, r + 1):
        out[k:] = np.maximum(out[k:], v[:-k])
        out[:-k] = np.maximum(out[:-k], v[k:])
    v2 = out.copy()
    for k in range(1, r + 1):
        out[:, k:] = np.maximum(out[:, k:], v2[:, :-k])
        out[:, :-k] = np.maximum(out[:, :-k], v2[:, k:])
    return out


def weight(longr: np.ndarray, valid: np.ndarray, clip: float) -> np.ndarray:
    """(n, w) in 0..1 for one channel: 1 below W_ONE, 0 above W_ZERO of the
    level at which the long pass clips, by the largest long value around; 0
    without long data."""
    m = box_max(np.where(valid, longr, 0))
    w = np.clip((W_ZERO * clip - m) / ((W_ZERO - W_ONE) * clip), 0, 1)
    w = np.where(valid, w, 0).astype(np.float32)
    w[after_overflow(np.where(valid, longr, 0), clip)] = 0
    return w


OVERFLOW_RUN = 32  # pixels in a row at the ceiling that count as the sensor overflowing
OVERFLOW_AT = 0.98  # of the level at which the pass clips


def after_overflow(longr: np.ndarray, clip: float) -> np.ndarray:
    """(n, w) bool: the pixels of each line from the first run of OVERFLOW_RUN clipped pixels on. Where a channel
    of the sensor is driven far over its ceiling the charge runs on along the line: in a pass at exposure 10.8
    (red clips near 6) the holder beyond the frame held patches of full red, hundreds of pixels past the frame's
    edge, on the far side of the line only (scan 20261212-130317, frame 6). What comes after such a run in a
    line cannot be told from picture, so that channel of the pass is not used there. A few clipped pixels (a
    scratch, a speck of clear film) do not count."""
    full = longr >= OVERFLOW_AT * clip
    n, w = full.shape
    if w < OVERFLOW_RUN:
        return np.zeros((n, w), bool)
    c = np.cumsum(np.pad(full, ((0, 0), (1, 0))), axis=1, dtype=np.int32)
    run = (c[:, OVERFLOW_RUN:] - c[:, :-OVERFLOW_RUN]) == OVERFLOW_RUN  # run[k, x]: x .. x+RUN-1 all clipped
    hit = run.any(axis=1)
    first = np.where(hit, run.argmax(axis=1), w)
    return np.arange(w)[None, :] >= first[:, None]


class Joiner:
    """Running sum_i(w_i E_i y_i) / sum_i(w_i E_i) on the reference's grid."""

    def __init__(self, ref: np.ndarray, e_ref: float):
        self.ref, self.e_ref = ref, float(e_ref)
        self.num = [np.float32(e_ref) * ref[:, :, c].astype(np.float32) for c in range(3)]
        self.den = [np.full(ref.shape[:2], e_ref, np.float32) for c in range(3)]
        self.any = [np.ones(ref.shape[:2], np.uint8) for c in range(3)]    # passes with w > 0
        self.full = [np.ones(ref.shape[:2], np.uint8) for c in range(3)]   # passes with w = 1

    def add(self, other: np.ndarray, valid: np.ndarray, fits: list, e: float, share: np.ndarray | None = None) -> np.ndarray:
        """Add a pass already on the reference's grid; returns its weights (n, w, 3). `share`: how much it counts (closer.share)."""
        wts = np.zeros(other.shape, np.float32)
        for c in range(3):
            a, b, _, clip = fits[c]
            # a pass no longer exposed than the reference is no nearer its
            # ceiling than the reference, which is used everywhere
            wt = valid.astype(np.float32) if e <= self.e_ref else weight(other[:, :, c], valid, clip)
            wt = wt if share is None else wt * share
            self.num[c] += wt * np.float32(e) * ((other[:, :, c] - np.float32(b)) / np.float32(a))
            self.den[c] += wt * np.float32(e)
            self.any[c] += (wt > 0).astype(np.uint8)
            self.full[c] += (wt >= 1).astype(np.uint8)
            wts[:, :, c] = wt
        return wts

    def result(self) -> np.ndarray:
        out = np.zeros(self.ref.shape, np.uint16)
        for c in range(3):
            out[:, :, c] = np.clip(np.rint(self.num[c] / self.den[c]), 0, 65535)
        return out


def merge(short: np.ndarray, longr: np.ndarray, valid: np.ndarray, fits: list,
          e_short: float = 1.0, e_long: float = 3.0) -> tuple:
    """Two passes: (merged uint16 (n, w, 3), weights of the second (n, w, 3))."""
    j = Joiner(short, e_short)
    wts = j.add(longr, valid, fits, e_long)
    return j.result(), wts


# ---- check -----------------------------------------------------------------

def noise(img: np.ndarray, sel: np.ndarray, size: int = 32) -> float:
    """Median over the blocks `sel` (rows, cols) of size x size pixels of the
    std of the pixel-to-pixel difference across, over sqrt(2): grain and noise
    without the slow changes of the picture."""
    sds = []
    for r, c in zip(*np.nonzero(sel)):
        v = img[r * size : (r + 1) * size, c * size : (c + 1) * size].astype(np.float64)
        sds.append(np.diff(v, axis=1).std() / np.sqrt(2))
    return float(np.median(sds)) if sds else float("nan")


def check(j: Joiner, merged: np.ndarray, n_passes: int, size: int = 32) -> dict:
    """Numbers for the printed comparison; also merged.json's stats."""
    stats = {"share": {}, "light_gain": {}, "noise": {}}
    n, w = merged.shape[:2]
    nb, wb = n // size, w // size
    blocks = lambda z: z[: nb * size, : wb * size].reshape(nb, size, wb, size)
    for c in range(3):
        cnt = j.any[c]
        stats["share"][NAMES[c]] = {str(k): float((cnt == k).mean()) for k in range(1, n_passes + 1)}
        gain = j.den[c] / np.float32(j.e_ref)
        stats["light_gain"][NAMES[c]] = float(gain.mean())
        s = j.ref[:, :, c].astype(np.float32)
        lvl = blocks(s).mean(axis=(1, 3))
        # every block counts, whatever passes are in range there: where only
        # the opaque bar of the holder leaves all passes unclipped, "the most
        # passes" picked the bar, not film (seen 2026-12-07)
        every = np.ones(lvl.shape, bool)
        dark = np.percentile(s, 1)
        cand = every & (lvl > dark + 0.15 * (np.percentile(lvl, 90) - dark))
        if not cand.any():
            continue
        g_blocks = blocks(gain).mean(axis=(1, 3))
        sb, mb = s[: nb * size, : wb * size], merged[: nb * size, : wb * size, c]
        bands = []
        for name, lo, hi in (("dense", 0, 10), ("middle", 45, 55), ("thin", 90, 100)):
            a, b = np.percentile(lvl[cand], [lo, hi])
            sel = cand & (lvl >= a) & (lvl <= b)
            g = float(g_blocks[sel].mean())
            base, mer = noise(sb, sel, size), noise(mb, sel, size)
            bands.append({"band": name, "blocks": int(sel.sum()), "level": float(lvl[sel].mean()), "baseline": base,
                          "merged": mer, "ratio": mer / base, "light_gain": g, "predicted_ratio": float(1 / np.sqrt(g))})
        stats["noise"][NAMES[c]] = {**bands[0], "passes": int(round(float(blocks(j.any[c]).mean(axis=(1, 3))[cand & (lvl <= np.percentile(lvl[cand], 10))].mean()))),
                                    "bands": bands}
    return stats


def densest(j: Joiner, c: int, size: int = 256) -> tuple | None:
    """(y, x) of the densest (lowest level) size x size block of the reference
    inside the picture (even blocks: not across an edge), preferring blocks where the most passes are in range."""
    s = j.ref[:, :, c].astype(np.float32)
    nb, wb = s.shape[0] // size, s.shape[1] // size
    if nb < 1 or wb < 1:
        return None
    blocks = lambda z: z[: nb * size, : wb * size].reshape(nb, size, wb, size)
    lvl = blocks(s).mean(axis=(1, 3))
    sd = blocks(s).std(axis=(1, 3))  # a block across an edge of the picture has a large one
    dark = np.percentile(s, 1)
    # not "the most passes in range": that is the holder's bar
    cand = lvl > dark + 0.15 * (np.percentile(lvl, 90) - dark)
    if cand.any():
        flat = cand & (sd < 0.1 * lvl)
        cand = flat if flat.any() else cand & (sd <= np.median(sd[cand]))
        k = np.argmin(np.where(cand, lvl, np.inf))
        return (k // wb) * size, (k % wb) * size
    return None


def write_sheet(path: Path, j: Joiner, merged: np.ndarray, size: int = 256) -> bool:
    from PIL import Image
    rows = []
    for c in range(3):
        at = densest(j, c, size)
        if at is None:
            return False
        y, x = at
        base = j.ref[y : y + size, x : x + size, c].astype(np.float64)
        lo, hi = np.percentile(base, [2, 98])
        grey = lambda z: np.clip((z.astype(np.float64) - lo) / max(hi - lo, 1.0) * 255 + 0.5, 0, 255).astype(np.uint8)
        gap = np.full((size, 8), 128, np.uint8)
        rows.append(np.hstack([grey(base), gap, grey(merged[y : y + size, x : x + size, c])]))
    gap = np.full((8, rows[0].shape[1]), 128, np.uint8)
    Image.fromarray(np.vstack([rows[0], gap, rows[1], gap, rows[2]])).save(path)
    return True


def report(entry: dict) -> None:
    ref = entry["reference"]
    print("frame %s: reference pass %d (exposure %s), %d lines" % (entry["frame"] if entry["frame"] is not None else "-",
                                                                   ref["pass"], ref["exposure"], entry["lines"]))
    for d in entry["dropped"]:
        print("  pass %d dropped: %s" % (d["pass"], d["reason"]))
    if entry["reference_only"]:
        print("  only the reference left: copied as is")
        return
    for p in entry["passes"]:
        if not p["used"]:
            continue
        print("  pass %d (exposure %s%s): %d of %d blocks match, lines %.1f..%.1f, %d lines without data"
              % (p["pass"], p["exposure"], ", backward" if p["backward"] else "", p["blocks_matching"], len(p["blocks"]),
                 p["shift_lines"][0], p["shift_lines"][1], p["lines_without_data"]))
        for c in range(3):
            f = p["fit"][NAMES[c]]
            print("    %-5s a %.4f b %+.1f (fit spread %.1f) clip %s" % (NAMES[c], f["a"], f["b"], f["spread"],
                                                                      "%.0f" % f["clip"] if f["clip"] < FULL else "none"))
    for c in range(3):
        st = entry["stats"]
        sh = " / ".join("%d: %.1f%%" % (int(k), 100 * v) for k, v in st["share"][NAMES[c]].items())
        print("  %-5s pixels by passes %s; light x%.2f" % (NAMES[c], sh, st["light_gain"][NAMES[c]]))
        nz = st["noise"].get(NAMES[c])
        for b in (nz or {}).get("bands", []):
            print("        noise, %-6s film (level %5.0f, %d blocks): baseline %.1f, merged %.1f"
                  " (x%.2f; the light alone, x%.2f for light x%.2f)"
                  % (b["band"], b["level"], b["blocks"], b["baseline"], b["merged"], b["ratio"],
                     b["predicted_ratio"], b["light_gain"]))


# ---- one group -------------------------------------------------------------

def on_lines_of(ref_rec: dict, grid: np.ndarray, exposure: float) -> tuple:
    """The reference laid on the lines of the pass `grid` (of `exposure`) of the same frame (uint16), and how much of it was taken
    (closer.share); what it does not have of the lines (at an end, a few pixels at a side), or where it does not lie on them, is
    of `grid`, brought to its light: `grid` says where the picture lies. MergeError when it does not lie on it (lay)."""
    laid, valid, _, _ = lay(grid, raw_of(ref_rec))
    share = closer.share(grid, laid, valid)
    off = valid & (share < 1)
    for c in range(3):
        a, b, _, clip = fit_scale(laid, grid, valid, c)
        own = lambda at: (grid[:, :, c][at] - np.float32(b)) / np.float32(a)
        if off.any():  # but not where `grid` is cut off
            much = (1 - share[off]) * (1 if exposure <= ref_rec["exposure"] else weight(grid[:, :, c], np.ones_like(valid), clip)[off])
            laid[:, :, c][off] += much * (own(off) - laid[:, :, c][off])
        laid[:, :, c][~valid] = own(~valid)
    return np.clip(np.rint(laid), 0, 65535).astype(np.uint16), share


def join_group(frame, recs: list, log=print, whole: bool = False, lines_of: int | None = None) -> tuple:
    """(merged uint16, entry dict, Joiner) for the passes of one frame. `whole`: laid by the whole width (turned_shifts), and
    a pass that does not lie on the reference then is dropped (lay). `lines_of` (with `whole`; local addition, 2026-12-24): the number
    of the pass on whose lines the picture is to lie, where that is not the reference: the scale stays the reference's.
    A reference that does not lie on that pass is dropped."""
    ref_rec, others = reference_first(recs)
    grid = None
    if lines_of is not None and lines_of != ref_rec["number"]:
        grid_rec = next(r for r in others if r["number"] == lines_of)
        grid = raw_of(grid_rec)
        try:
            ref, taken = on_lines_of(ref_rec, grid, grid_rec["exposure"])
        except MergeError as e:
            why = str(e)  # the exception holds the passes, and Windows removes no mapped file
        else:
            why = ""
        if why:
            log("merge: frame %s pass %d dropped: %s" % (frame if frame is not None else "-", ref_rec["number"], why))
            del grid
            merged, entry, j = join_group(frame, others, log, whole, lines_of)
            entry["dropped"].insert(0, {"pass": ref_rec["number"], "reason": why})
            return merged, entry, j
    else:
        ref = raw_of(ref_rec)
    n = ref.shape[0]
    j = Joiner(ref, ref_rec["exposure"])
    entry = {"frame": frame, "reference": {"pass": ref_rec["number"], "exposure": ref_rec["exposure"], **({} if grid is None else {"lines_of": lines_of, "counts": round(float(taken.mean()), 4)})},
             "lines": int(n), "passes": [], "dropped": []}
    for r in others:
        info = {"pass": r["number"], "exposure": r["exposure"], "backward": r["backward"], "used": False}
        if r["window"] is not None:
            info["window_pixels"] = r["window"]
        try:
            other = raw_of(r)
            if grid is not None and r["number"] == lines_of:
                otherr, valid, rows, good = other.astype(np.float32), np.ones(other.shape[:2], bool), [], []
            elif whole:
                otherr, valid, rows, good = lay(ref, other)
            else:
                rows = shift_map(ref, other)
                dy, dx, good = line_shifts(rows, n)
                otherr, valid = resample(other, dy, dx, n)
            del other
            fits = [fit_scale(ref, otherr, valid, c) for c in range(3)]
        except MergeError as e:
            log("merge: frame %s pass %d dropped: %s" % (frame if frame is not None else "-", r["number"], e))
            entry["dropped"].append({"pass": r["number"], "reason": str(e)})
            entry["passes"].append(info)
            continue
        # the pass that gives the lines lies right as it is: on_lines_of has taken the reference away where the two differ
        share = closer.share(ref, otherr, valid) if whole and not (grid is not None and r["number"] == lines_of) else None
        j.add(otherr, valid, fits, r["exposure"], share)
        if share is not None:
            info["counts"] = round(float(share.mean()), 4)
        del otherr
        shifts = [rw[1] for rw in rows if rw[3] >= GOOD] or [0.0]
        info.update(used=True, blocks_matching=len(good), shift_lines=[float(min(shifts)), float(max(shifts))],
                    lines_without_data=int((~valid.any(axis=1)).sum()),
                    fit={NAMES[c]: {"a": fits[c][0], "b": fits[c][1], "spread": fits[c][2], "clip": fits[c][3]} for c in range(3)},
                    blocks=[{"line": rw[0], "lines": rw[1], "pixels": rw[2], "correlation": rw[3], "used": rw[3] >= GOOD} for rw in rows])
        entry["passes"].append(info)
    used = 1 + sum(1 for p in entry["passes"] if p["used"])
    entry["reference_only"] = used == 1
    merged = j.result()
    entry["stats"] = check(j, merged, used)
    return merged, entry, j


def process(recs: list, out: Path, sheet: bool = False, log=print) -> list:
    """Join every group of `recs`; write the outputs; return the entries."""
    if len(recs) < 2:
        raise MergeError("need at least two passes")
    grp = groups(recs)
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for frame, rs in grp:
        suffix = "" if len(grp) == 1 else "-%s" % ("x" if frame is None else frame)
        merged, entry, j = join_group(frame, rs, log)
        merged.astype("<u2").tofile(out / ("merged%s.raw" % suffix))
        entry["raw"] = "merged%s.raw" % suffix
        if sheet and not entry["reference_only"]:
            name = "compare%s.png" % suffix
            if write_sheet(out / name, j, merged):
                entry["sheet"] = name
        entries.append(entry)
        report(entry)
        del merged, j
    (out / "merged.json").write_text(json.dumps(entries[0] if len(entries) == 1 else {"frames": entries}, indent=1))
    return entries


def main(argv) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dir", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--passes", help="numbers of the passes to use, e.g. 1,2,3 (default: all)")
    ap.add_argument("--short", type=int, help="with --long: the two passes to use (same as --passes)")
    ap.add_argument("--long", type=int)
    ap.add_argument("--sheet", action="store_true", help="write compare-<frame>.png: baseline against merged")
    args = ap.parse_args(argv)
    try:
        try:
            passes = [int(x) for x in args.passes.split(",")] if args.passes else None
        except ValueError as e:
            raise MergeError("--passes: " + str(e))
        if (args.short is None) != (args.long is None):
            raise MergeError("--short and --long go together")
        if args.short is not None:
            passes = [args.short, args.long]
        process(select(read_passes(args.dir), passes), args.out or args.dir, args.sheet)
    except MergeError as e:
        print("merge: " + str(e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
