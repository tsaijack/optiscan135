"""Read the passes of `optiscan backtest` (optiscan/backtest.py): did a pass run
backwards over the lines of the first, and how well does it fall on the same
pixels?

    python3 tools/backtest.py local/scans/<time>-backtest

Needs numpy (the system python3 has it). Nothing here talks to the scanner.

frame-1.raw ... frame-N.raw are the passes as the scanner sent them; passes.json
(when there) says which ran backwards (key "reverse"), otherwise pass 1 is
forward and pass 2 backward. A backward pass is turned round along the holder
before it is compared. The three colour rows are not brought to one line; each
channel is compared with the same channel on its own. For every pass after the
first the tool prints

- against pass 1, per channel: the shift (lines along the holder, pixels
  across; at least +-200 lines, +-4 pixels) that best matches, and the
  correlation; for a backward pass also the best correlation of the pass as it
  is, and the verdict below;
- the same against the previous pass of the same direction (does a direction
  repeat itself);
- for each of those pairs the shift in green in blocks of 200 lines along the
  holder with its correlation (the drift);
- per pass and channel the line of the largest step in the line means of the
  centre strip (the edge between the holder's bar and the picture), to a tenth
  of a line, counted along the holder (a backward pass turned round), and the
  offsets red-green and blue-green from it, along the holder and as recorded
  (in the order the lines came). Rows fixed in the sensor give offsets that
  change sign as recorded in a backward pass and stay equal along the holder;
  anything else is a finding.

For a backward pass against a forward one the table has two parts:
- flipped: the pass turned round along the holder, the shift that best matches
  the first, and the correlation there;
- unflipped: the best correlation of the pass as it is, so that a pass that
  did not run backwards is recognised;

then one line: ran backwards (the flipped copy matches, the unflipped does
not), ran forwards (the other way round), or no match. A pass that ran forwards
from the far end, over other lines, matches neither.

The comparison is made on a strip in the middle of the lines across and of
the across-pixel difference of the samples (the grain and edges of the film,
not its slow changes), the shift found by Fourier cross-correlation and then worked out exactly.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

LINE_PIXELS = 5184
STRIP = slice(2300, 2700)  # across the holder, inside the window
SKIP_LINES = 100
REACH = (200, 4)           # lines, pixels
GOOD = 0.25                # correlation that counts as a match
CLEAR = 0.2                # by which the better of flipped/unflipped must lead


def load(path: Path, width: int = LINE_PIXELS) -> np.ndarray:
    """The pass `path`, lines of `width` pixels (10368 for both rows of the sensor kept)."""
    data = np.memmap(path, dtype="<u2", mode="r")
    return data[: len(data) // (width * 3) * width * 3].reshape(-1, width, 3)


def feature(a: np.ndarray, c: int, margin: int, strip: slice | None = None) -> np.ndarray:
    """Across-pixel difference of channel c on the `strip` (STRIP), with `margin`
    pixels to each side for the search across."""
    strip = strip or STRIP
    x = a[SKIP_LINES:, strip.start - margin : strip.stop + margin, c].astype(np.float64)
    return np.diff(x, axis=1)


def corr(a: np.ndarray, b: np.ndarray, dy: int, dx: int, margin: int) -> float:
    """Correlation of b moved by (dy, dx) against a, on what both have."""
    n = min(a.shape[0], b.shape[0])
    lo, hi = max(0, -dy), min(n, n - dy)
    if hi - lo < 200:
        return -1.0
    w = a.shape[1] - 2 * margin
    x = a[lo:hi, margin : margin + w]
    y = b[lo + dy : hi + dy, margin + dx : margin + dx + w]
    x, y = x - x.mean(), y - y.mean()
    return float((x * y).sum() / np.sqrt((x * x).sum() * (y * y).sum() + 1e-12))


def fast(n: int) -> int:
    """The next length from `n` on that is a product of 2, 3 and 5: a Fourier transform of another takes several times as long."""
    while True:
        m = n
        for f in (2, 3, 5):
            while m % f == 0:
                m //= f
        if m == 1:
            return n
        n += 1


def best_shift(a: np.ndarray, b: np.ndarray, reach=REACH, margin: int = REACH[1]) -> tuple:
    """((lines, pixels), correlation): the shift of b against a within
    `reach`, found by Fourier cross-correlation of the two (padded, mean
    removed) and then worked out exactly at the best few places."""
    h, w = a.shape[0], a.shape[1]
    x, y = a - a.mean(), b - b.mean()
    size = (fast(h + 2 * reach[0]), fast(w))
    full = np.fft.irfft2(np.fft.rfft2(x, size) * np.conj(np.fft.rfft2(y, size)), size)  # full[k] ~ sum x[i] y[i - k]
    lags = [(dy, dx) for dy in range(-reach[0], reach[0] + 1) for dx in range(-reach[1], reach[1] + 1)]
    # b moved by (dy, dx) against a is what corr() takes: y[i + dy, j + dx] with x[i, j]: lag (-dy, -dx)
    top = sorted(lags, key=lambda l: -full[-l[0] % size[0], -l[1] % size[1]])[:5]
    found = {l: corr(a, b, l[0], l[1], margin) for l in top}
    best = max(found, key=found.get)
    return best, found[best]


def compare(first: np.ndarray, second: np.ndarray) -> list:
    """Per channel: (shift flipped, corr flipped, shift unflipped, corr unflipped)."""
    out = []
    for c in range(3):
        a = feature(first, c, REACH[1])
        out.append((*best_shift(a, feature(second[::-1], c, REACH[1])), *best_shift(a, feature(second, c, REACH[1]))))
    return out


def verdict(rows: list) -> str:
    flipped = float(np.mean([r[1] for r in rows]))
    plain = float(np.mean([r[3] for r in rows]))
    if flipped >= GOOD and flipped > plain + CLEAR:
        return "ran backwards"
    if plain >= GOOD and plain > flipped + CLEAR:
        return "ran forwards"
    return "no match"


BLOCK = 200
BLOCK_REACH = 130
CHANNELS = ("red", "green", "blue")


def block_shift(a: np.ndarray, b: np.ndarray, start: int, margin: int = REACH[1], reach: int | None = None, block: int | None = None) -> tuple:
    """((lines, pixels), correlation) of the `block` lines (BLOCK) of a from `start`
    against b, b moved by the shift within `reach` lines (BLOCK_REACH) and `margin`
    pixels; found by Fourier cross-correlation, the best few worked out."""
    block = block or BLOCK
    end, reach = start + block, BLOCK_REACH if reach is None else reach
    lo, hi = max(0, start - reach), min(b.shape[0], end + reach)
    if end > a.shape[0] or hi - lo < block:
        return (0, 0), -1.0
    x = a[start:end, margin : a.shape[1] - margin]
    x = x - x.mean()
    y = b[lo:hi] - b[lo:hi].mean()
    size = (fast(hi - lo + block), fast(y.shape[1] + x.shape[1]))
    full = np.fft.irfft2(np.fft.rfft2(y, size) * np.conj(np.fft.rfft2(x, size)), size)  # full[k] = sum x[i] y[i + k]
    lags = [(k, j) for k in range(0, hi - lo - block + 1) for j in range(2 * margin + 1)]
    top = sorted(lags, key=lambda l: -full[l])[:5]
    best = (0, 0), -1.0
    for k, j in top:
        w = y[k : k + block, j : j + x.shape[1]]
        w = w - w.mean()
        c = float((x * w).sum() / np.sqrt((x * x).sum() * (w * w).sum() + 1e-12))
        if c > best[1]:
            best = (lo + k - start, j - margin), c
    return best


def blocks(a: np.ndarray, b: np.ndarray) -> str:
    out = []
    for start in range(0, a.shape[0] - BLOCK + 1, BLOCK):
        (dy, dx), c = block_shift(a, b, start)
        out.append("%d:%+d,%+d(%.2f)" % (start + SKIP_LINES, dy, dx, c))
    return " ".join(out)


def edge(a: np.ndarray, c: int) -> float:
    """Line (to a tenth) of the largest step of the line means of the strip,
    channel c: where the mean crosses the middle of the step."""
    m = a[:, STRIP, c].astype(np.float64).mean(axis=1)
    k = 4
    step = np.array([m[i : i + k].mean() - m[i - k : i].mean() for i in range(k, len(m) - k)])
    i = int(np.argmax(np.abs(step))) + k
    before, after = m[max(0, i - 40) : max(1, i - 10)].mean(), m[i + 10 : i + 40].mean()
    mid = (before + after) / 2
    for j in range(max(1, i - 12), min(len(m), i + 12)):
        if (m[j - 1] - mid) * (m[j] - mid) <= 0 and m[j - 1] != m[j]:
            return j - 1 + (mid - m[j - 1]) / (m[j] - m[j - 1])
    return float(i)


def directions(out: Path, count: int) -> list:
    """True for a backward pass: from passes.json, else pass 1 forward, 2 backward."""
    plan = out / "passes.json"
    if plan.exists():
        passes = json.loads(plan.read_text())["passes"]
        if len(passes) == count:
            return [bool(p.get("reverse")) for p in passes]
    return [n % 2 == 1 for n in range(count)]


def table(rows: list) -> None:
    print("channel | flipped: shift (lines, pixels), correlation | unflipped: shift, correlation")
    for name, (s, c, su, cu) in zip(CHANNELS, rows):
        print("%-7s | %-20s %.3f | %-20s %.3f" % (name, s, c, su, cu))
    print("verdict: " + verdict(rows))


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 1
    out = Path(argv[0])
    files = sorted(out.glob("frame-*.raw"), key=lambda f: int(f.stem.split("-")[1]))
    if len(files) < 2:
        print("need at least two passes (frame-1.raw, frame-2.raw, ...) in " + str(out))
        return 1
    raw = [load(f) for f in files]
    back = directions(out, len(raw))
    print("passes: " + ", ".join("%d: %d lines %s" % (n + 1, r.shape[0], "backward" if b else "forward")
                                 for n, (r, b) in enumerate(zip(raw, back))))
    turned = [r[::-1] if b else r for r, b in zip(raw, back)]  # along the holder, forward orientation
    feats = [[feature(t, c, REACH[1]) for c in range(3)] for t in turned]
    for j in range(1, len(raw)):
        refs = [(0, "pass 1")]
        same = [i for i in range(j - 1, 0, -1) if back[i] == back[j]]
        if same:
            refs.append((same[0], "pass %d, the previous one the same way" % (same[0] + 1)))
        for i, name in refs:
            if i == j:
                continue
            print("\npass %d against %s%s" % (j + 1, name, " (turned round)" if back[j] != back[i] else ""))
            if back[j] and not back[i]:  # the table of the first version of this tool: the pass as it is too
                table(compare(raw[i], raw[j]))
            else:
                for c in range(3):
                    shift, cr = best_shift(feats[i][c], feats[j][c])
                    print("%-7s shift %s, correlation %.3f" % (CHANNELS[c], shift, cr))
            print("green blocks (first line:lines,pixels(correlation)): " + blocks(feats[i][1], feats[j][1]))
    print("\nedge of the largest step in the centre strip, line along the holder (turned round), tenths:")
    for n, t in enumerate(turned):
        e = [edge(t, c) for c in range(3)]
        print("pass %d %-8s red %.1f green %.1f blue %.1f | red-green %+.1f blue-green %+.1f | as recorded %+.1f %+.1f"
              % (n + 1, "backward" if back[n] else "forward", *e, e[0] - e[1], e[2] - e[1],
                 *((e[1] - e[0], e[1] - e[2]) if back[n] else (e[0] - e[1], e[2] - e[1]))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
