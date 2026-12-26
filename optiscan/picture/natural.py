"""The Natural develop of a colour negative: film samples to a picture the way an enlarger prints them, on formulas of our own. Local
addition (Film-scanner, 2026-12-26), not upstream; the specification is design/natural-develop.md, sections 3.2 and 3.3. Needs numpy only.

What it does otherwise than the develop of chain.py (Classic there): the filters and the exposure are densities given BEFORE the curve;
the curve is a straight line with a soft shoulder and a soft toe, so no share of a frame is cut to white or to black; saturation is
taken in Oklab. A frame is placed by where its things are (blocks with some detail in them), not by its lightest and darkest half per cent.

Three steps, each a function:
- `measure_roll(pictures)`: what the frames of a roll (or of a strip) have in common, {"base", "line", "cast", "slope", "anchors", "left_out"}: the
  density of the clear film, the grey line of the film, and how far the greys in the pictures lie off that line in the shadows, the
  middle and the lights, the contrast such a film needs, and the frames of another colour that did not count for the greys;
- `measure_frame(picture, roll)`: {"shift", "slope"}, the exposure and the contrast of one frame;
- `on_film(picture, roll)`, the density the editor keeps of a frame, and `print_of(density, roll, frame, settings)`: extended sRGB-encoded
  values as chain.render_wide gives them, for colour.to_srgb and the others (which hold `colour.compress`). develop.density and
  develop.render_wide call these two for numbers that say {"pipeline": "natural"} (`numbers_of`); `render` is both in one.
Everything measured is plain numbers for json. All after `on_film` works on each pixel alone, with the constants below and no table but the
curves of the person, and the shader (app/static/gl.js) does the same steps in the same order. Densities are decimal logarithms; "green's measure" is the density of green
that a grey place would have."""

from __future__ import annotations

import numpy as np

from . import chain, develop, negative

VERSION = 1
LUMA = chain.LUMA

# ---- the print ----
SLOPE = 2.4        # print density per density of the film (green's measure), the contrast of the paper
MIDDLE = 0.78      # print density of a place at exposure 0
D_MIN, D_MAX = 0.06, 2.30       # the white and the black of the paper
SHOULDER, TOE = 2.8, 6.0        # how sharply the line turns into them (higher: a harder corner)
SEPARATION = 1.12  # the three print densities spread from their middle by this
SATURATION = 1.0   # of Oklab, at the setting chain.SATURATION
AUTO_NEUTRAL = 0.5  # what a frame is placed with, whatever the slider says: so that the slider moves the colours and not the brightness
CLICK = 0.5        # density of the film for 100 of a filter or of the brightness, at the slope 1: a click is then about as much as in Classic

# ---- what is measured ----
BLOCKS = 72        # blocks along the shorter side of a frame: the middle value of each stands for it, so grain and dust do not count
TEXTURE = 0.05     # density a place spans with its neighbours, from which it counts as a thing and not as a bare wall, sky or fogged film
FAR = 0.30         # a frame whose colour lies so far off the middle of the roll is left out of the neutral axis
CAST_LIMIT = 0.12  # density the neutral axis is moved at most
BANDS = (0.15, 0.5, 0.85)  # the middle of the shadows, the mids and the lights on the way from the thinnest to the densest things
TRUST = 0.5        # how sure an anchor of the axis has to be to count: at least 5 in 100 of its tone are about grey
_FADE = develop.AUTO_FOOT


def _log(picture: np.ndarray) -> np.ndarray:
    return np.log10(np.maximum(np.asarray(picture, dtype=np.float32), 1.0))


def _base(roll: dict) -> np.ndarray:
    """The clear film of a roll, never so low that a logarithm fails."""
    return np.maximum(np.asarray(roll["base"], dtype=np.float32), 2.0)


def blocks(picture: np.ndarray) -> np.ndarray:
    """The logarithm of the light of a frame in blocks (rows, columns, 3), each the middle value of its samples, without the holder and
    a margin at the edges (negative.film_only, negative.inner's share)."""
    p = np.asarray(picture)
    if p.size == 0:
        raise ValueError("an empty picture")
    p = negative.film_only(p)
    m = round(negative.MARGIN / negative.SIDE * min(p.shape[:2]))
    p = p[m : p.shape[0] - m, m : p.shape[1] - m]
    k = max(1, round(min(p.shape[:2]) / BLOCKS))
    p = p[:: max(1, k // 6), :: max(1, k // 6)]  # 36 samples of a block are enough
    k = k // max(1, k // 6)
    h, w = p.shape[0] // k, p.shape[1] // k
    p = p[: h * k, : w * k].reshape(h, k, w, k, 3).swapaxes(1, 2).reshape(h, w, k * k, 3)
    return np.median(_log(p), axis=2)


def textured(d: np.ndarray) -> np.ndarray:
    """Which blocks (rows, columns) of one density differ from their neighbours by TEXTURE or more."""
    e = np.pad(d, 1, mode="edge")
    near = np.stack([e[1 + i : e.shape[0] - 1 + i, 1 + j : e.shape[1] - 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)])
    return near.max(axis=0) - near.min(axis=0) >= TEXTURE


def on_line(d: np.ndarray, line) -> np.ndarray:
    """Densities above the clear film -> in green's measure by the film's grey line (a, b, c, d) as develop.AUTO_LINE has it: red of a
    grey place is a G + b, blue c G + d. The offsets come in over the foot of the film, so the clear film stays 0 in the three."""
    a, b, c, e = (float(v) for v in line)
    red, green, blue = d[..., 0], d[..., 1], d[..., 2]
    return np.stack([(red - b * (1.0 - np.exp(-np.maximum(red, 0.0) / _FADE))) / a, green,
                     (blue - e * (1.0 - np.exp(-np.maximum(blue, 0.0) / _FADE))) / c], axis=-1)


def neutral(g: np.ndarray, cast, strength: float) -> np.ndarray:
    """The neutral axis: red and blue in green's measure less `strength` of what greys lie off there. `cast` is {"red", "blue":
    (q0, q1, q2), "from", "to"}: q0 + q1 u + q2 u^2 of the density u itself, held at its ends outside the tones it was measured on (so the
    parabola never turns back there)."""
    out = np.array(g, dtype=np.float32)
    if not strength or not cast:
        return out
    for c, name in ((0, "red"), (2, "blue")):
        q = cast[name]
        u = np.clip(g[..., c], cast["from"], cast["to"])
        out[..., c] = g[..., c] - strength * (q[0] + u * (q[1] + u * q[2]))
    return out


def _weights(e: np.ndarray, reach: float) -> np.ndarray:
    """How much a place counts as a grey, from how far red and blue lie off green (..., 2): little when it is far off, and less when the
    direction is the one of leaves (green over red and blue), of a sky (blue over red) or of a warm light (red over blue)."""
    red, blue = e[..., 0], e[..., 1]
    w = np.exp(-(red**2 + blue**2) / (2.0 * reach**2))
    def over(v):
        return np.clip(v / 0.08, 0.0, 1.0)
    leaves, sky, warm = over(-blue) * over(0.04 - red), over(blue) * over(-red), over(red) * over(-blue)
    return w * (1.0 - 0.9 * np.maximum(leaves, sky)) * (1.0 - 0.6 * warm)


def _cast(frames: list) -> tuple:
    """(cast, anchors) of the frames' blocks in green's measure [(n, 3), ...]: in the shadows, the mids and the lights the place where the
    greys gather, sought from the film's own line outwards, every frame counted alike; then the parabola through the three."""
    pool = np.concatenate(frames)
    share = np.concatenate([np.full(len(f), 1.0 / len(f)) for f in frames])
    green, off = pool[:, 1], pool[:, [0, 2]] - pool[:, 1:2]
    low, high = np.percentile(green, [2, 98])
    span = float(high - low)
    if span < 0.2:
        return None, []  # hardly any tones to tell a bend from
    anchors = []
    for at in BANDS:
        band = share * np.exp(-0.5 * ((green - (low + at * span)) / (0.17 * span)) ** 2)
        middle = np.zeros(2)
        for reach in (0.14, 0.10, 0.08, 0.08):  # each time nearer about the place found
            w = band * _weights(off - (0.5 * middle), reach) * np.exp(-((off - middle) ** 2).sum(axis=1) / (2 * reach**2))
            middle = (w[:, None] * off).sum(axis=0) / max(w.sum(), 1e-12)
        sure = float(w.sum() / max(band.sum(), 1e-12))  # the share of this tone that is about grey
        sure = sure / (sure + 0.05)
        u = float((w * green).sum() / w.sum()) if w.sum() > 1e-12 else float(low + at * span)  # none at all: its place in the plot
        anchors.append({"green": u, "red": float(middle[0]), "blue": float(middle[1]), "sure": sure})
    known = [i for i, a in enumerate(anchors) if a["sure"] >= TRUST]
    if not known:
        return None, anchors
    # a tone with hardly any grey says nothing of the axis (its anchor lies at the edge of the next one): it takes the value of the nearest
    # tone that does, and outside the last such tone the axis is held
    near = [min(known, key=lambda k: abs(k - i)) for i in range(len(anchors))]
    out = {"from": float(low) if known[0] == 0 else anchors[known[0]]["green"],
           "to": float(high) if known[-1] == len(anchors) - 1 else anchors[known[-1]]["green"]}
    out["to"] = max(out["from"], out["to"])  # one tone alone may be both; the other way round a clamp is undefined in a shader
    for c, name in enumerate(("red", "blue")):
        x = np.array([a["green"] + a[name] if i in known else low + at * span for i, (a, at) in enumerate(zip(anchors, BANDS))])
        y = np.array([np.clip(anchors[k][name] * anchors[k]["sure"], -CAST_LIMIT, CAST_LIMIT) for k in near])
        out[name] = _parabola(x, y, low, high)
    return out, anchors


def _parabola(x: np.ndarray, y: np.ndarray, low: float, high: float) -> list:
    """(q0, q1, q2) of the parabola nearest to the three points, its bend held back, and flattened until what is left of a density after it
    (u - q(u)) rises everywhere between `low` and `high` by 0.6 at least."""
    mid, half = (low + high) / 2, (high - low) / 2
    t = (x - mid) / half
    m = np.stack([np.ones(3), t, t * t], axis=1)
    k = np.linalg.solve(m.T @ m + np.diag([0.0, 0.05, 0.3]), m.T @ y)
    steepest = max(abs(k[1] + 2 * k[2]), abs(k[1] - 2 * k[2])) / half
    if steepest > 0.4:
        k[1:] *= 0.4 / steepest
    q2 = k[2] / half**2
    return [float(k[0] - k[1] * mid / half + q2 * mid * mid), float(k[1] / half - 2 * q2 * mid), float(q2)]


def measure_roll(pictures, base=None) -> dict:
    """The numbers the frames of a roll have in common, from samples of them (about 300 per inch is enough). `base`: the samples of the
    clear film of the roll when they are known already (a strip measured alone has perhaps no clear place)."""
    pictures = list(pictures)
    if not pictures:
        raise ValueError("no frame to measure")
    logs = [blocks(p) for p in pictures]
    if base is None:
        base = 10.0 ** np.percentile(np.concatenate([b.reshape(-1, 3) for b in logs]), 99.9, axis=0)
    top = np.log10(np.maximum(np.asarray(base, dtype=np.float64), 2.0))
    line = develop.own_line([negative.film_only(p) for p in pictures], None, 10.0**top)
    grey = [on_line((top - b).astype(np.float32), line) for b in logs]
    things = [g[textured(g[..., 1])] if textured(g[..., 1]).sum() > 200 else g.reshape(-1, 3) for g in grey]
    colour = np.array([np.median(t[:, [0, 2]] - t[:, 1:2], axis=0) for t in things])
    lies = np.hypot(*(colour - np.median(colour, axis=0)).T)
    kept = [i for i in range(len(things)) if lies[i] <= FAR] or list(range(len(things)))  # two frames far from each other: neither is the odd one
    cast, anchors = _cast([things[i] for i in kept])
    tones = np.median([_tones(grey[i] @ LUMA) for i in kept], axis=0)
    return {"version": VERSION, "base": (10.0**top).tolist(), "line": [float(v) for v in line], "cast": cast, "anchors": anchors,
            "slope": float(np.clip(_steepness(tones[0], tones[2]), *STEEP)),
            "left_out": [i for i in range(len(things)) if i not in kept]}


SENT = (-2.5, 2.5)  # what the page gets of a density with the shift of its frame added; the paper is black or white long before either end


def for_page() -> dict:
    """The constants of the print for the shader (gl.js, `natural`); the matrices row by row."""
    return {"slope": SLOPE / chain.CONTRAST, "middle": MIDDLE, "ends": [D_MIN, D_MAX], "soft": [SHOULDER, TOE], "separation": SEPARATION, "saturation": SATURATION / chain.SATURATION,
            "click": CLICK / 100.0, "lms": _LMS.ravel().tolist(), "lab": _LAB.ravel().tolist(), "lms_back": _LMS_BACK.ravel().tolist(), "lab_back": _LAB_BACK.ravel().tolist()}


def numbers_of(roll: dict) -> dict:
    """What of `measure_roll` a frame is developed with, as develop.density and render_wide take it once "frames" is there."""
    return {"pipeline": "natural", **{k: roll[k] for k in ("base", "line", "cast", "slope")}}


def axis(roll: dict, green: np.ndarray, strength: float) -> dict:
    """{"red", "blue"}: the densities of the film that come out grey at each density of `green`, for a plot."""
    out = {}
    for c, name in ((0, "red"), (2, "blue")):
        x = np.linspace(-0.2, 3.0 * float(np.max(green)) + 1.0, 4000)
        there = neutral(on_line(np.stack([x] * 3, axis=-1), roll["line"]), roll["cast"], strength)[:, c]
        out[name] = np.interp(green, there, x)
    return out


# where a frame is put: exposure (green's measure times the contrast of the frame) counted from the print density MIDDLE
LIGHTS = 0.56      # the lights of a frame (its 98th percentile) come to this at most: about L* 90 ...
LIGHTS_LOW = 0.36  # ... and to this at least, by LIFT of what they lack
HOLD, LIFT = 0.85, 0.6
BROAD, BROAD_MOST = 0.26, 0.07  # a quarter of the frame as light as this is a face seen close by flash (or a wall): it is held to it by HOLD, but by BROAD_MOST at most
DARKS = -0.58      # where the thinnest places of a frame come to with the contrast it is given
STEEP = (0.85, 2.2)   # the contrast a whole roll is given at least and at most, a share of SLOPE: a thin or faded film needs much more
STEEPER = (0.8, 1.25)  # and one frame, a share of its roll's: a thin frame of a good roll is not blown up into grain
BARE = 0.4         # the share of the whole frame, bare places too, in its middle: skin seen close is as smooth as a wall
OWN = 0.8          # how far the tones there are decide over the contrast; the rest keeps to SLOPE
GREY, FIRM = 0.08, 0.5  # when the thinnest places still lack more than GREY to DARKS, the frame is printed darker by FIRM of the rest


def _tones(y: np.ndarray) -> tuple:
    """(darks, middle, lights, broad) of the blocks (rows, columns) of a frame; a quarter of it is lighter than `broad`. The lights, and most of the middle, are those of the blocks
    with something in them: bare walls, sky and fogged film ends do not decide over a face."""
    there = textured(y)
    things = y[there] if there.sum() > 200 else y.reshape(-1)

    def middle(v):
        a, b = np.percentile(v, [20, 80])
        there = v[(v >= a) & (v <= b)]
        return float((there if there.size else v).mean())
    return float(np.percentile(y, 2)), (1.0 - BARE) * middle(things) + BARE * middle(y), float(np.percentile(things, 98)), float(np.percentile(y, 75))


def _steepness(darks: float, lights: float) -> float:
    return float(((LIGHTS - DARKS) / max(lights - darks, 0.2)) ** OWN)


def measure_frame(picture: np.ndarray, roll: dict, strength: float = AUTO_NEUTRAL) -> dict:
    """{"shift", "slope"}: what is added to the densities of this frame, and how steep it is printed (a share of SLOPE)."""
    d = (np.log10(np.maximum(np.asarray(roll["base"]), 2.0)) - blocks(picture)).astype(np.float32)
    darks, middle, lights, broad = _tones(neutral(on_line(d, roll["line"]), roll["cast"], strength) @ LUMA)
    slope = float(np.clip(_steepness(darks, lights), *(roll["slope"] * v for v in STEEPER)))
    shift = -middle
    over = lights + shift - LIGHTS / slope
    if over > 0:
        shift -= over * HOLD
    shift += max(0.0, LIGHTS_LOW / slope - (lights + shift)) * LIFT
    shift -= min(BROAD_MOST, max(0.0, broad + shift - BROAD / slope) * HOLD)
    shift -= max(0.0, darks + shift - DARKS / slope - GREY) * FIRM
    return {"shift": float(shift), "slope": slope}


# ---- one pixel: the steps of the shader, from `print_of` on ----
def on_film(picture: np.ndarray, roll: dict) -> np.ndarray:
    """Samples -> the density of the film above its clear place, in green's measure (float32, -0.1 to about 3)."""
    return on_line(np.maximum(np.log10(_base(roll)) - _log(picture), -0.05), roll["line"]).astype(np.float32)


def exposed(g: np.ndarray, roll: dict, frame: dict, settings: dict) -> np.ndarray:
    """`on_film` -> the exposure of the three layers of the print: the neutral axis taken off by the setting "auto_neutral", then
    the frame's place, the filters and the brightness added. The axis comes before the filters: it was measured on the film, and a filter
    must not move the tones it is read at. What the person sets is counted on the print, not on the film: divided by the frame's slope, so
    that a click does the same to a thin film as to another. More of a filter takes its colour out of the picture (chain.render), the brightness kept."""
    unit = CLICK / 100.0 / frame["slope"]
    pack = np.asarray(settings["cmy"], dtype=np.float32) * np.float32(unit)
    return (neutral(g, roll["cast"], settings["auto_neutral"] / 100.0)
            + (pack - float(pack @ LUMA)) + np.float32(frame["shift"] + settings["brightness"] * unit)).astype(np.float32)


def _soft(x: np.ndarray, a: float) -> np.ndarray:
    """softplus: 0 far below 0, x far above it, ln 2 / a at 0."""
    return np.logaddexp(0.0, a * x).astype(np.float32) / np.float32(a)


def curve(e: np.ndarray, slope: float) -> np.ndarray:
    """Exposure of the print -> its density: a straight line between a soft shoulder (D_MIN) and a soft toe (D_MAX)."""
    p = MIDDLE - slope * e
    p = D_MIN + _soft(p - D_MIN, SHOULDER)
    return D_MAX - _soft(D_MAX - p, TOE)


def light(p: np.ndarray) -> np.ndarray:
    """Print density -> linear light, the paper's white as 1 and its black as 0."""
    black, white = 10.0**-D_MAX, 10.0**-D_MIN
    return ((10.0**-p - black) / (white - black)).astype(np.float32)


# Björn Ottosson's Oklab (public domain): linear sRGB -> cone responses -> (L, a, b)
_LMS = np.array([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566], [0.0883024619, 0.2817188376, 0.6299787005]], dtype=np.float32)
_LAB = np.array([[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099], [0.0259040371, 0.7827717662, -0.8086757660]], dtype=np.float32)
_LMS_BACK, _LAB_BACK = np.linalg.inv(_LMS.astype(np.float64)).astype(np.float32), np.linalg.inv(_LAB.astype(np.float64)).astype(np.float32)


def saturate(x: np.ndarray, amount: float) -> np.ndarray:
    """Linear light with its Oklab colour `amount` times as strong, lightness and hue kept."""
    if amount == 1.0:
        return x
    lab = np.cbrt(x @ _LMS.T) @ _LAB.T
    lab = lab * np.array([1.0, amount, amount], dtype=np.float32)
    return ((lab @ _LAB_BACK.T) ** 3) @ _LMS_BACK.T


def printed(e: np.ndarray, frame: dict, settings: dict) -> np.ndarray:
    """Exposure of the print -> its linear light."""
    p = curve(e, SLOPE * frame["slope"] * settings["contrast"] / chain.CONTRAST)
    middle = (p @ LUMA)[..., None]
    return light(middle + np.float32(SEPARATION) * (p - middle))


def picture_of(e: np.ndarray, frame: dict, settings: dict) -> np.ndarray:
    """Exposure of the print -> extended sRGB-encoded values."""
    return chain.srgb_encode(saturate(printed(e, frame, settings), SATURATION * settings["saturation"] / chain.SATURATION))


def print_of(g: np.ndarray, roll: dict, frame: dict, settings: dict | None = None) -> np.ndarray:
    """`on_film` -> extended sRGB-encoded values (float32), to be burned by colour.to_srgb and the like."""
    s = settings if isinstance(settings, chain.Clean) else chain.clean(settings)
    return chain.toned(picture_of(exposed(np.asarray(g, dtype=np.float32), roll, frame, s), frame, s), s)


def render(picture: np.ndarray, roll: dict, frame: dict, settings: dict | None = None) -> np.ndarray:
    """Samples of a frame -> the same."""
    return print_of(on_film(picture, roll), roll, frame, settings)
