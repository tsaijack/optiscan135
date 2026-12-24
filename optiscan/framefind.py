"""Find the frames of a pass by the picture, for any holder: how many there are, where they lie, which holder it is.

Nothing here talks to the scanner. The editor, the scan plan and the prescan take their frames from `frame_windows`
(below), which keeps frames.find_windows' six windows wherever the strip holder is seen as it always was. Numpy only.

What a pass shows, darkest to brightest:

- the holder: plastic, the darkest thing there is (bars between the windows, the rim, the mounts of slides);
- film: a negative's pictures, and brighter than any of them its clear base (the gaps between frames, blank film);
- open light: nothing in the way, the samples at the top of the scale. Past the end of the holder, through the holes
  of its tab, and in a holder's channel where no film lies.

The steps (`find` on a small map of the green channel, about 300 lines per inch):

1. the channel: the columns across that are lit along most of the pass;
2. the tab: lines near the start that are lit outside the channel; the bright islands in it are the holes that tell
   the holders apart (four on the strip holder as seen on our 135, one on the slide holder by a review; the panorama
   holder is said to carry the strip holder's four);
3. openings: runs of lines where the channel shows film. The bars of a holder end them, and so does open light;
4. inside an opening, the gaps between frames of a negative: lines that are clear base from side to side, 0.6 to 8 mm
   long, with at least a half frame of film on both sides. An opening is cut into frames at them;
5. the holder: `open` when an opening is longer than a frame and a half (the panorama holder, or a strip holder with
   its bars cut), `slides` by one hole or by openings spaced wider than a strip's, else `strip`.

`find_frames` does this for the samples of a pass, puts the edges of the holder back on the full lines, and for the
strip holder of a whole pass adds the windows that were too dark to be seen at their known places. When nothing is
found it gives the windows of frames.find_windows and says so (`fallback`).

Positions are those of frames.find_windows: lines after the colour shift, pixels across; a mirrored scan is turned
only when its picture is written, so nothing differs here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import frames, session

MAP_DPI = 300        # lines per inch of the map along the holder
MAP_ACROSS = 225     # and about this many columns per inch across
TOP = 60000          # a sample at or above this is open light (or film clipped at the top of the scale)
FILM = 0.08          # film is brighter than the holder by this share of the way to the brightest film
LIT = 0.5            # share of the channel that is lit in a line of an opening
RIM = 150            # and by at least this above the brightest of the holder beside the channel
OUTSIDE = 0.05       # share of the columns outside the channel lit in a line of the tab
TAB_REACH = 40.0     # mm from the start of the pass within which the tab is looked for
OPEN_LINE = 0.9      # share of the channel at the top of the scale in a line without film
LEAST_OPENING = 8.0  # mm: a shorter run of film is not an opening
JOIN = 0.5           # mm: openings closer than this are one (a scratch of the holder, a hair across)
CLEAR = 0.95         # a line is clear when its 5th percentile across is above this share of the film base
GAP = (0.6, 8.0)     # mm: the length of a gap between frames
LEAST_PICTURE = 16.0  # mm of film between two gaps, and between a gap and the end of the opening (a half frame is 18)
STANDS_OUT = 1.15    # clear film is at least this much brighter than a usual line of the film (its 5th percentile)
INNER = 0.1          # share of the channel left out at each side when a line is judged clear (the film's own edge)
FRAME = 36.0         # mm, a frame of a strip; an opening longer than FRAME * LONG is an open channel
LONG = 1.5
STRIP_PITCH = 38.0   # mm from frame to frame of a strip; mounts lie wider
FORMATS = (18.0, 24.0, 36.0, 58.0, 65.0)  # mm along the film: half frame, square, full frame, swing lens, XPan
NEAR = 1.5           # mm: a frame this close to a format is taken for it
GRID_NEAR = 3.0      # mm: an opening this close to a window of frames.WINDOWS is that window

STRIP, OPEN, SLIDES, UNKNOWN = "strip", "open", "slides", "unknown"
STRIP_HOLES, SLIDE_HOLES = 4, 1


@dataclass(frozen=True)
class Frame:
    """A frame: lines first..last (last is the line after it) and pixels p0..p1, the units of frames.find_windows.
    `start` and `end` say what bounds it along the film: "holder" (a bar or the rim), "gap" (clear film between
    frames), "light" (the film ends), "data" (the pass ends) or "grid" (not seen, put at its known place)."""
    first: int
    last: int
    p0: int
    p1: int
    start: str = "holder"
    end: str = "holder"
    confidence: float = 0.0

    @property
    def window(self) -> tuple:
        return (self.first, self.last, self.p0, self.p1)


@dataclass
class Finding:
    """What `find` and `find_frames` give."""
    holder: str = UNKNOWN
    holder_confidence: float = 0.0
    holes: int | None = None        # holes of the tab seen in the pass; None when the tab is not in it
    channel: tuple = (0, 0)         # pixels across
    level: float = 0.0              # samples above it are film
    edge_level: float = 0.0         # where an edge of the holder is put in its half shadow
    openings: list = field(default_factory=list)  # (first line, line after the last): film seen through the holder
    frames: list = field(default_factory=list)
    gaps: list = field(default_factory=list)      # (first line, line after the last, clearness 0..1) taken as gaps
    fallback: bool = False          # the frames are frames.find_windows' because nothing could be found
    notes: list = field(default_factory=list)

    def windows(self) -> list:
        return [f.window for f in self.frames]


def _runs(flags) -> list:
    """(first, after the last) of every run of true values."""
    edges = np.flatnonzero(np.diff(np.concatenate(([0], np.asarray(flags, np.int8), [0]))))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def _islands(mask) -> list:
    """The connected groups of true cells of a small mask: (cells, touches the first line or a side) each."""
    seen, found = np.zeros(mask.shape, bool), []
    for start in zip(*np.nonzero(mask)):
        if seen[start]:
            continue
        seen[start], stack, cells, edge = True, [start], 0, False
        while stack:
            i, j = stack.pop()
            cells += 1
            edge = edge or i == 0 or j == 0 or j == mask.shape[1] - 1
            for a, b in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if 0 <= a < mask.shape[0] and 0 <= b < mask.shape[1] and mask[a, b] and not seen[a, b]:
                    seen[a, b] = True
                    stack.append((a, b))
        found.append((cells, edge))
    return found


def film_level(m) -> float:
    """The level between the holder and film of the map `m`."""
    below = m[m < TOP]
    if below.size == 0:
        return float(frames.THRESHOLD)
    low, high = np.percentile(below, 5), np.percentile(below, 99)
    if high < 5 * low + 2 * RIM:  # nothing but the holder (and open light): no level in between
        return float(TOP)
    return float(low + FILM * (high - low))


def holder_level(m, c0: int, c1: int, first: float) -> float:
    """The same from the holder itself: the columns beside the channel c0..c1 show nothing else after the tab. A
    dense negative (a sky, a lamp) is hardly brighter than a tenth of the clear film and still twice the holder."""
    rim = np.concatenate((m[:, : max(0, c0 - 2)], m[:, c1 + 2 :]), 1)
    if rim.shape[1] < 4:
        return first
    after = rim[int(len(rim) * 0.2) :]
    dark = float(np.percentile(after, 99))
    return min(first, max(2 * dark, dark + RIM))


def find(m, along_dpi: float = MAP_DPI, across_dpi: float = MAP_ACROSS, negative: bool = True) -> Finding:
    """The holder and the frames of the map `m` (lines along the holder by columns across, one colour), in lines and
    columns of the map. `negative`: the film's base is its brightest part and the gaps are looked for by it; with
    False (slide film) a gap is as dark as the holder and ends an opening by itself."""
    m = np.asarray(m, np.float32)
    lines, columns = m.shape
    mm, mm_across = along_dpi / 25.4, across_dpi / 25.4
    result = Finding()
    if lines < LEAST_OPENING * mm or columns < 8:
        result.notes.append("too small a picture")
        return result
    level = film_level(m)
    lit, top = m > level, m >= TOP

    share = lit.mean(0)
    wide = _runs(share >= 0.5 * share.max()) if share.max() > 0 else []
    if not wide:
        result.notes.append("nothing but the holder")
        return result
    c0, c1 = max(wide, key=lambda r: r[1] - r[0])
    result.channel = (c0, c1)
    result.edge_level = level  # the half shadow of the holder's edges is crossed here, as frames.find_windows has it
    result.level = level = holder_level(m, c0, c1, level)
    lit = m > level
    inside = lit[:, c0:c1].mean(1)
    rim = np.concatenate((lit[:, : max(0, c0 - 2)], lit[:, c1 + 2 :]), 1)

    # The tab: lit beside the channel, near the start.
    tab = 0
    if rim.shape[1] >= 0.5 * mm_across:
        beside = np.flatnonzero(rim[: int(TAB_REACH * mm)].mean(1) > OUTSIDE)
        if beside.size:
            tab = int(beside[-1]) + 1
            least, most = 0.5 * mm * mm_across, 80 * mm * mm_across  # a hole is a few mm each way
            result.holes = sum(1 for cells, edge in _islands(top[:tab]) if not edge and least <= cells <= most)

    # Openings: film in the channel. Lines without film (open light from side to side) end one as a bar does.
    empty = top[:, c0:c1].mean(1) >= OPEN_LINE
    film = (inside >= LIT) & ~empty
    film[:tab] = False
    runs = _runs(film)
    joined = []
    for a, b in runs:
        if joined and a - joined[-1][1] < JOIN * mm and not empty[joined[-1][1] : a].any():
            joined[-1] = (joined[-1][0], b)
        else:
            joined.append((a, b))
    # A short run of open light between two runs of film is a gap that clipped, not the end of the film.
    def shadow(a: int, b: int) -> bool:  # the half shadow at the rim of an empty channel, not film
        return b - a < mm and (empty[max(0, a - 2) : a].any() or empty[b : b + 2].any())

    openings, clipped = [], []
    for a, b in (r for r in joined if not shadow(*r)):
        between = openings and empty[openings[-1][1] : a].all() and (a - openings[-1][1]) <= GAP[1] * mm
        if between and negative:
            clipped.append((openings[-1][1], a))
            openings[-1] = (openings[-1][0], b)
        else:
            openings.append((a, b))
    openings = [(a, b) for a, b in openings if b - a >= LEAST_OPENING * mm]
    result.openings = openings
    if not openings:
        result.notes.append("no film seen in the channel")
        return result

    def bound(line: int, before: bool) -> str:
        """What lies next to an opening's edge."""
        if (before and line <= 0) or (not before and line >= lines):
            return "data"
        near = empty[max(0, line - 3) : line] if before else empty[line : line + 3]
        return "light" if near.any() else "holder"

    # Gaps between the frames of a negative inside each opening.
    inner = max(1, int((c1 - c0) * INNER))
    low = np.percentile(m[:, c0 + inner : c1 - inner], 5, axis=1) if c1 - c0 > 2 * inner + 2 else m[:, c0:c1].min(1)
    seen = np.concatenate([low[a:b] for a, b in openings])
    seen = seen[seen < TOP]
    base = float(np.percentile(seen, 99.5)) if seen.size else float(TOP)
    if negative and seen.size and base < STANDS_OUT * float(np.median(seen)):
        negative = False  # no line stands out as clear film: an even film would be cut anywhere
        result.notes.append("no clear film seen between frames")
    cut = {}
    for a, b in openings:
        cuts = []
        if negative:
            clear = (low[a:b] >= CLEAR * base)
            candidates = []
            for g0, g1 in _runs(clear):
                if GAP[0] * mm <= g1 - g0 <= GAP[1] * mm:
                    quality = float(np.clip(np.minimum(low[a + g0 : a + g1], base).mean() / base, 0, 1))
                    candidates.append((quality, a + g0, a + g1))
            for quality, g0, g1 in sorted(candidates, reverse=True):
                room = LEAST_PICTURE * mm
                if g0 - a >= room and b - g1 >= room and all(g0 - c[2] >= room or c[1] - g1 >= room for c in cuts):
                    cuts.append((quality, g0, g1))
            cuts.sort(key=lambda c: c[1])
        cut[(a, b)] = cuts

    def pieces(a: int, b: int) -> list:
        edges = [a] + [e for _, g0, g1 in cut[(a, b)] for e in (g0, g1)] + [b]
        return [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]

    # The frames of a film are of one length: a gap that leaves two odd pieces which together make that length is a
    # dark place of one picture (a night sky reads as clear from side to side), not a gap.
    lengths = [(q - p) / mm for a, b in openings for p, q in pieces(a, b)]
    usual = max(lengths, key=lambda v: sum(abs(v - w) <= NEAR for w in lengths))
    merged = set()
    if sum(abs(usual - w) <= NEAR for w in lengths) >= 2:
        def fits(v: float) -> bool:
            return abs(v - usual) <= NEAR
        for a, b in openings:
            again = True
            while again:
                again = False
                parts = pieces(a, b)
                for i in range(len(parts) - 1):
                    one, two = (parts[i][1] - parts[i][0]) / mm, (parts[i + 1][1] - parts[i + 1][0]) / mm
                    both = (parts[i + 1][1] - parts[i][0]) / mm
                    if not fits(one) and not fits(two) and abs(both - usual) <= 2 * NEAR:
                        del cut[(a, b)][i]
                        merged.add(parts[i][0])
                        again = True
                        break

    for a, b in openings:
        edge, kind, sure = a, bound(a, True), 1.0
        for quality, g0, g1 in cut[(a, b)] + [(1.0, b, b)]:
            end = "gap" if g1 > g0 else bound(b, False)
            length = (g0 - edge) / mm
            known = any(abs(length - f) <= NEAR for f in FORMATS + (usual,))
            confidence = min(sure, quality if g1 > g0 else 1.0) * (0.9 if known else 0.6) * (0.8 if edge in merged else 1.0)
            result.frames.append(Frame(edge, g0, c0, c1, kind, end, round(confidence, 2)))
            if g1 > g0:
                result.gaps.append((g0, g1, round(quality, 3)))
            edge, kind, sure = g1, "gap", quality

    # The holder.
    longest = max(b - a for a, b in openings) / mm
    starts = [a for a, _ in openings]
    pitch = float(np.median(np.diff(starts))) / mm if len(starts) > 1 else None
    if longest > FRAME * LONG:
        result.holder, result.holder_confidence = OPEN, 0.8 if result.holes in (None, STRIP_HOLES) else 0.5
        if result.holes == STRIP_HOLES:
            result.notes.append("the tab is the strip holder's: a panorama holder, or a strip holder with its bars cut")
    elif result.holes == SLIDE_HOLES:
        result.holder, result.holder_confidence = SLIDES, 0.7
    elif pitch is not None and pitch > STRIP_PITCH + 4:
        result.holder, result.holder_confidence = SLIDES, 0.4
        result.notes.append(f"openings {pitch:.1f} mm apart, wider than a strip's {STRIP_PITCH:.0f}")
    else:
        fits = pitch is None or abs(pitch - STRIP_PITCH) <= 2 or abs(pitch % STRIP_PITCH) <= 2
        result.holder = STRIP
        result.holder_confidence = (0.9 if result.holes == STRIP_HOLES else 0.6) if fits else 0.3
    return result


def film_map(samples, dpi: int = frames.DPI, width: int = frames.WIDTH, across_dpi: int | None = None) -> tuple:
    """(map, lines of the pass per line of the map, pixels per column, first line): the green channel of the pass
    `samples` made small. Line i of the map is lines first + i * kl ... of the pass counted after the colour shift."""
    across_dpi = across_dpi or frames.DPI * max(1, width // frames.WIDTH)
    kl, kp = max(1, dpi // MAP_DPI), max(1, round(across_dpi / MAP_ACROSS))
    lag = frames.shift(dpi)
    data = np.asarray(samples)
    n = data.size // (width * 3)
    image = data[: n * width * 3].reshape(n, width, 3)
    first, usable = lag[frames.GREEN], n - max(lag)
    count, columns = max(0, usable) // kl, width // kp
    picked = image[first : first + count * kl : max(1, kl // 3), : columns * kp : max(1, kp // 4), frames.GREEN]
    per_line, per_column = len(range(0, kl, max(1, kl // 3))), len(range(0, kp, max(1, kp // 4)))
    m = picked.reshape(count, per_line, columns, per_column).mean((1, 3), dtype=np.float32)
    return m, kl, kp, 0


def _whole(samples, dpi: int, width: int) -> bool:
    return frames.line_count(samples, width) >= session.pass_lines(dpi) - 2 and dpi in session.PASS_DPIS


def find_frames(samples, dpi: int = frames.DPI, width: int = frames.WIDTH, negative: bool = True,
                across_dpi: int | None = None, grid: bool | None = None) -> Finding:
    """The holder and the frames of the pass `samples` (frames.words), in lines after the colour shift and pixels.
    `grid`: the pass is a whole one of the 135 from the home sensor, so the windows of the strip holder have known
    places (None: told by the line count and the width). `across_dpi`: pixels per inch across when the pass is not
    ours (3600 times width / 5184 otherwise)."""
    ours = across_dpi is None and width % frames.WIDTH == 0
    across = across_dpi or frames.DPI * max(1, width // frames.WIDTH)
    if grid is None:
        grid = ours and _whole(samples, dpi, width)
    m, kl, kp, _ = film_map(samples, dpi, width, across)
    found = find(m, dpi / kl, across / kp, negative)
    level = found.edge_level or float(frames.THRESHOLD)
    data = np.asarray(samples)
    n = data.size // (width * 3)
    image = data[: n * width * 3].reshape(n, width, 3)
    lag = frames.shift(dpi)[frames.GREEN]
    c0, c1 = found.channel[0] * kp, found.channel[1] * kp

    def along(line: int, rising: bool) -> int:
        """The full line at which the middle of the channel crosses the level, near line `line` of the map."""
        a, b = max(0, (line - 2) * kl), min(n - lag, (line + 2) * kl)
        inset = (c1 - c0) // 4
        part = image[a + lag : b + lag, c0 + inset : c1 - inset : 48, frames.GREEN].mean(1)
        above = np.flatnonzero(part >= level)
        if above.size == 0 or above.size == part.size:
            return line * kl
        return a + int(above[0]) if rising else a + int(above[-1]) + 1

    def across_edges(first: int, last: int) -> tuple:
        """The pixels at which the channel begins and ends over the lines first..last."""
        step = max(1, (last - first) // 64)
        inset = (last - first) // 8
        rows = image[first + inset + lag : last - inset + lag : step, :, frames.GREEN]
        if rows.shape[0] == 0:
            return c0, c1
        reach = 3 * kp
        a, b = max(0, c0 - reach), min(width, c1 + reach)
        profile = rows[:, a:b].mean(0)
        above = np.flatnonzero(profile >= level)
        if above.size == 0:
            return c0, c1
        return a + int(above[0]), a + int(above[-1]) + 1

    scaled = []
    for f in found.frames:
        first = along(f.first, True) if f.start == "holder" else f.first * kl
        last = along(f.last, False) if f.end == "holder" else f.last * kl
        scaled.append(Frame(first, last, *across_edges(first, last), f.start, f.end, f.confidence))
    found.frames = scaled
    found.openings = [(a * kl, b * kl) for a, b in found.openings]
    found.gaps = [(a * kl, b * kl, q) for a, b, q in found.gaps]
    found.channel = (c0, c1)

    known = frames.find_windows(samples, dpi, width) if ours else []
    if not found.frames:
        found.frames = [Frame(*w, "grid", "grid", 0.2) for w in known]
        found.fallback, found.holder, found.holder_confidence = True, STRIP if known else UNKNOWN, 0.0
        found.notes.append("the windows of the strip holder at their known places")
        return found
    if grid and found.holder == STRIP and known:
        near = GRID_NEAR * dpi / 25.4
        taken = set()
        for f in found.frames:
            if f.start == "gap" or f.end == "gap":
                continue
            match = [i for i, w in enumerate(known) if abs(w[0] - f.first) <= near and abs(w[1] - f.last) <= near]
            if not match:
                found.holder_confidence = min(found.holder_confidence, 0.3)
                found.notes.append(f"lines {f.first}-{f.last} are not a window of the strip holder")
                return found
            taken.add(match[0])
        if not any(f.start == "gap" for f in found.frames):
            for i, w in enumerate(known):
                if i not in taken:
                    found.frames.append(Frame(*w, "grid", "grid", 0.3))
                    found.notes.append(f"window {i + 1} is too dark to be seen: put at its known place")
            found.frames.sort(key=lambda f: f.first)
    return found


# The editor's use: which windows a pass is cut into and the plan scans, with frames.find_windows where this finds
# nothing. The person may name the holder (editor.json "holder"): "strip" keeps the fixed windows of the strip holder
# (the cut before 2026-12-18), "panorama" and "slides" take the frames as found, without the strip holder's grid.
CHOICES = ("auto", "strip", "panorama", "slides")
NAMES = {STRIP: "Strip holder", OPEN: "Open holder", SLIDES: "Slide holder", UNKNOWN: "Holder not recognised"}
CHOSEN_NAMES = {"strip": "Strip holder", "panorama": "Panorama holder", "slides": "Slide holder"}


def describe(about: dict, count: int) -> str:
    """What the page shows for a finding (`frame_windows`' second value) with `count` frames: "Strip holder · 6 frames",
    "Open holder · 3 frames", "Holder not recognised · 6 windows"."""
    plural = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"  # noqa: E731
    if about.get("fallback"):
        return f"Holder not recognised · {plural(count, 'window')}"
    name = CHOSEN_NAMES.get(about.get("chosen")) or NAMES.get(about.get("holder"), NAMES[UNKNOWN])
    return f"{name} · {plural(count, 'frame')}"


def _is_grid(found: Finding, known: list, dpi: int) -> bool:
    """The frames found are windows of the strip holder at their places (each within GRID_NEAR of one, no gap cut
    inside a window): the windows of frames.find_windows stand for them, so the strip holder is cut as before."""
    if found.holder != STRIP or not known or not found.frames or found.gaps:
        return False
    near = GRID_NEAR * dpi / 25.4
    return all(any(abs(w[0] - f.first) <= near and abs(w[1] - f.last) <= near for w in known) for f in found.frames)


def off_along(found: Finding, dpi: int) -> int:
    """Lines by which the holder lies after its usual place along the film, by the edges `found`, where that is farther
    than frames.find_windows looks for an edge (SEARCH_LINES, 0.85 mm): it kept the usual lines then, though the finder
    had seen the true ones (issue 29). 0 where it finds them by itself, and where the frames do not agree."""
    usual = frames._windows(dpi)
    off = [min((a - w[i] for w in usual), key=abs) for f in found.frames for i, a, edge in ((0, f.first, f.start), (1, f.last, f.end)) if edge == "holder"]
    if len(off) < 2:
        return 0
    middle = sorted(off)[len(off) // 2]
    close = 0.4 * dpi / 25.4
    if abs(middle) <= 0.9 * frames.SEARCH_LINES * dpi / frames.DPI or sum(abs(v - middle) <= close for v in off) < 0.75 * len(off):
        return 0
    return middle


def frame_windows(samples, dpi: int = frames.DPI, width: int = frames.WIDTH, holder: str = "auto",
                  negative: bool = True) -> tuple:
    """(windows, about) of the pass `samples`: the windows (first line, line after the last, first pixel, pixel after
    the last; frames.find_windows' units) to cut and to plan, and what the page says of them: {"holder": strip, open,
    slides or unknown, "chosen": the person's choice of CHOICES, "fallback": the windows are frames.find_windows'
    because nothing was found (or the finder failed), "grid": the windows are frames.find_windows' (the strip holder,
    or the fallback), "holes", "confidence" (of the holder), "frames": per window
    {"start", "end", "confidence"}, "notes"}.

    The strip holder seen where its windows are (or chosen by the person) gives exactly frames.find_windows' windows,
    as before; anything else (a frame longer than a window, a half frame cut at its gaps, another holder) the frames
    found."""
    holder = holder if holder in CHOICES else "auto"
    ours = width % frames.WIDTH == 0

    def known() -> list:
        return frames.find_windows(samples, dpi, width) if ours else []

    def grid(windows: list, what: str, fallback: bool, notes: list) -> tuple:
        return windows, {"holder": STRIP if windows else UNKNOWN, "chosen": holder, "fallback": fallback, "grid": True, "holes": None,
                         "confidence": 0.0, "notes": notes, "frames": [{"start": what, "end": what, "confidence": 0.3} for _ in windows]}

    if holder == "strip":
        return grid(known(), "holder", False, ["the strip holder, as chosen: its windows at their known places"])
    try:
        found = find_frames(samples, dpi, width, negative)
    except Exception as e:  # the finder is new: a pass it cannot read is cut as before
        return grid(known(), "grid", True, [f"the frame finder failed ({type(e).__name__}: {e})"])
    if found.fallback or not found.frames:
        return grid(known(), "grid", True, list(found.notes))
    windows, along = known(), 0
    if holder == "auto" and _is_grid(found, windows, dpi):
        along = off_along(found, dpi)
        if along:
            windows = frames.find_windows(samples, dpi, width, off=along)
        out, near = windows, GRID_NEAR * dpi / 25.4
        seen = lambda w: next((f for f in found.frames if abs(w[0] - f.first) <= near and abs(w[1] - f.last) <= near), None)  # noqa: E731
        marks = [{"start": f.start, "end": f.end, "confidence": f.confidence} if f else {"start": "grid", "end": "grid", "confidence": 0.3}
                 for f in map(seen, out)]
    else:
        out = found.windows()
        marks = [{"start": f.start, "end": f.end, "confidence": f.confidence} for f in found.frames]
    return out, {"holder": found.holder, "chosen": holder, "fallback": False, "grid": out is windows, **({"along": along} if along else {}), "holes": found.holes,
                 "confidence": found.holder_confidence, "notes": list(found.notes), "frames": marks}
