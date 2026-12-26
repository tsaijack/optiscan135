"""Colour noise: the grain of a colour film that differs from one colour to the next is smoothed away, the lightness stays as it is to
the last digit a file holds, so nothing gets softer: the eye sees detail in the lightness.

In CIELAB (D65) L* is not touched; a* and b* are taken apart into a low band (a Gaussian) and the rest, and of the rest only the
share k comes back (the idea of Fuji's US 5,739,922, expired; written from the public description):

    ab' = low + k (ab - low)

k is 1 where there is a border between colours and 0 where the colour only trembles, found in two ways: a slope of the low band
(the border of two areas), and what stands out of the low band at half its radius (a thing too small to have a slope of its own in
it: a button, lips far away). The radius is given at 3600 dpi and scaled with the pitch, as in detail.py.

Two ways in, one filter:
  smooth   the finished picture, 16 bit or 0..1, sRGB or ProPhoto RGB: what an export writes, after the dust repair, so that a kept
           repair is not made again when the slider moves and no colour of a speck runs into the film round it
  density  the balanced density that the page's shader renders (`film` for that of the Natural develop): the same shares, found in the
           picture at the settings every frame starts with, on the differences between the three densities; every pixel keeps the light
           it had. So the sliders and the cells of Edit cost what they did, and only the slider of the colour noise asks for the picture again
Local addition (Film-scanner, 2026-12-26), not upstream. numpy only."""

from __future__ import annotations

import numpy as np

from . import chain, colour, detail, natural
from .threads import in_order

KEY = "colour_noise"   # the setting of a frame, 0..100 (chain.LIMITS)
DEFAULT = 30.0         # what the frames of a new scan start with (app/colournoise.py); one made before has 0. At 60 a small pale
                       # glint, the wet light on a lid or a lip, takes on the colour of the skin round it (the user, 2026-12-26)
RADIUS = 2.5 / 60.0    # px at 3600 dpi for 1 of the slider: 1.25 at the default, 2.5 at 60, 4.2 at the end
SLOPE = (6.0, 14.0)    # CIELAB units over the radius: under the first the slope of the low band is noise, over the second a border
STANDS = (10.0, 22.0)  # and what stands out of the low band
BLOCK = 256            # rows at a time
LEAST = 0.3            # px: a smaller radius changes nothing that could be seen (small pictures)


def radius(amount: float, pitch: float) -> float:
    """The Gaussian of the low band in pixels of a picture of `pitch` dpi; 0: nothing to do."""
    r = RADIUS * float(amount) * pitch / 3600.0
    return r if r >= LEAST else 0.0


def margin(r: float) -> int:
    """Rows and columns round a region that the filter reads."""
    return int(np.ceil(3.0 * r)) + int(np.ceil(1.5 * r)) + 3


def _smoothstep(v: np.ndarray, ends: tuple) -> np.ndarray:
    t = np.clip((v - ends[0]) / (ends[1] - ends[0]), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _blur(v: np.ndarray, sigma: float) -> np.ndarray:
    """detail.gaussian without its reduced copy above sigma 6 (7200 dpi with the slider over 72): the grid of that copy starts at the
    corner of what it is given, so that a block would not come out as the same place of the whole picture does."""
    return detail._small(detail._small(np.asarray(v, dtype=np.float32), sigma, 1), sigma, 0)


def _slope(v: np.ndarray, axis: int) -> np.ndarray | float:
    """The square of the slope along an axis; none along one of a single pixel."""
    return np.square(np.gradient(v, axis=axis)) if v.shape[axis] > 1 else 0.0


def _share(a: np.ndarray, b: np.ndarray, low_a: np.ndarray, low_b: np.ndarray, r: float) -> np.ndarray:
    """k of every pixel."""
    slope = np.zeros(a.shape, np.float32)
    for v in (low_a, low_b):
        slope += _slope(v, 0) + _slope(v, 1)
    out = np.square(_blur(a, r / 2) - low_a) + np.square(_blur(b, r / 2) - low_b)
    k = np.maximum(_smoothstep(r * np.sqrt(slope), SLOPE), _smoothstep(np.sqrt(out), STANDS))
    return _blur(k, r / 2)  # the whole of a small thing, not only where it stands out most


def _smoothed(a: np.ndarray, b: np.ndarray, r: float, planes=None) -> tuple:
    """a*, b* -> the two smoothed; `planes`: these two are smoothed with the shares found in a* and b*, in their place."""
    low = [_blur(v, r) for v in (a, b)]
    k = _share(a, b, *low, r)
    if planes is None:
        planes = a, b
    else:
        low = [_blur(v, r) for v in planes]
    return tuple(lo + k * (v - lo) for v, lo in zip(planes, low))


def _f(t: np.ndarray) -> np.ndarray:
    return np.where(t > 216 / 24389, np.maximum(t, np.float32(1e-9)) ** np.float32(1 / 3), t * np.float32(841 / 108) + np.float32(4 / 29))


def _f_back(f: np.ndarray) -> np.ndarray:
    return np.where(f > 6 / 29, f * f * f, (f - np.float32(4 / 29)) * np.float32(108 / 841))


def _lab(lin: np.ndarray, to_xyz: np.ndarray) -> tuple:
    """Linear light -> (Y, f(Y), a*, b*); L* is 116 f(Y) - 16."""
    x, y, z = (lin @ row for row in to_xyz)  # each a share of the white
    fx, fy, fz = _f(x), _f(y), _f(z)
    return y, fy, np.float32(500) * (fx - fy), np.float32(200) * (fy - fz)


def _matrix(space: str | None) -> np.ndarray:
    """Linear RGB of a file's space -> X, Y, Z as shares of its white."""
    m = colour.PROPHOTO_TO_XYZ50 if space == "prophoto" else colour.rgb_to_xyz(colour.SRGB_PRIMARIES, colour.D65)
    return (m / m.sum(axis=1, keepdims=True)).astype(np.float32)


def _decoding(space: str | None) -> np.ndarray:
    """The linear light of every 16-bit value."""
    v = np.arange(65536) / 65535.0
    return (v**colour.PROPHOTO_GAMMA if space == "prophoto" else colour.linear(v)).astype(np.float32)


def _encoding(space: str | None) -> np.ndarray:
    """The 16-bit value of a square root of linear light, itself in 16 bits: the curve of the file is nearly that of the root, so a
    look into this is as good as the curve, to half a step in 65535."""
    lin = np.square(np.arange(65536) / 65535.0)
    return np.round((lin ** (1 / colour.PROPHOTO_GAMMA) if space == "prophoto" else colour.encode(lin)) * 65535).astype("<u2")


def _light(lin: np.ndarray, r: float, to_xyz: np.ndarray, back: np.ndarray) -> np.ndarray:
    """Linear RGB 0..1 with the colour noise taken out and the light of every pixel kept."""
    y, fy, a, b = _lab(lin, to_xyz)
    a, b = _smoothed(a, b, r)
    xyz = np.stack([_f_back(fy + a / np.float32(500)), y, _f_back(fy - b / np.float32(200))], axis=-1)
    out = xyz @ back
    lo, hi = out.min(axis=-1), out.max(axis=-1)
    outside = (lo < 0) | (hi > 1)
    if outside.any():  # towards the grey of the same light, as far as the space of the file ends
        o, g = out[outside], np.clip(y[outside], 0.0, 1.0)
        s = np.minimum(g / np.maximum(g - lo[outside], 1e-9), (1.0 - g) / np.maximum(hi[outside] - g, 1e-9))
        out[outside] = g[:, None] + np.clip(s, 0.0, 1.0)[:, None] * (o - g[:, None])
    return np.clip(out, 0.0, 1.0)


def smooth(words: np.ndarray, amount: float, pitch: float, space: str | None = None) -> np.ndarray:
    """A finished frame, 16 bit (H, W, 3), sRGB or ProPhoto RGB ("prophoto"), with the colour noise taken out in place; given back too.
    `amount`: 0..100, 0 leaves it as it is. `pitch`: its dpi on the film. A few rows at a time on threads, so that hardly more than
    the frame itself is held; what the rows beside a block were is put by before any of them is written."""
    r = radius(amount, pitch)
    if not r:
        return words
    m, (height, width) = margin(r), words.shape[:2]
    block = max(BLOCK, m)
    beside = {at: np.array(words[at - m : at + m]) for at in range(block, height, block)}
    to_xyz = _matrix(space)
    decoding, encoding, back = _decoding(space), _encoding(space), np.linalg.inv(to_xyz.astype(np.float64)).T.astype(np.float32)

    def one(first):
        last = min(height, first + block)
        parts = [beside[first][:m]] if first else []
        parts += [np.array(words[first:last])] + ([beside[last][m:]] if last < height else [])
        rows, top = np.concatenate(parts), m if first else 0
        for left in range(0, width, 2 * BLOCK):  # and a part of the row at a time: what is worked on stays in the processor
            right = min(width, left + 2 * BLOCK)
            lo, hi = max(0, left - m), min(width, right + m)
            done = _light(decoding[rows[:, lo:hi]], r, to_xyz, back)[top : top + last - first, left - lo : right - lo]
            words[first:last, left:right] = encoding[np.round(np.sqrt(done) * 65535).astype(np.uint16)]

    for _ in in_order(one, range(0, height, block)):
        pass
    return words


def density(d: np.ndarray, amount: float, pitch: float, exposure: float, black: float, white: float, pivot: float) -> np.ndarray:
    """Balanced density (H, W, 3) with the colour noise of the picture it makes taken out (float32, 0..1); `d` itself where there is
    nothing to do. `pitch`: of this picture on the film. The rest: the numbers of the frame, as chain.render_wide takes them."""
    r = radius(amount, pitch)
    if not r:
        return d
    usual, to_xyz = chain.clean(None), _matrix(None)
    spread = np.float32(3.0 * chain.PURITY)

    def work(p):
        lin = colour.linear(chain.render(p, usual, exposure, black, white, pivot)).astype(np.float32)
        _, _, a, b = _lab(lin, to_xyz)
        p += spread * (p - p.mean(axis=-1, keepdims=True))  # as the chain spreads them: from here on each is the light of its colour
        red, blue = _smoothed(a, b, r, (p[..., 0] - p[..., 1], p[..., 2] - p[..., 1]))
        q = np.stack([red, np.zeros_like(red), blue], axis=-1) + p[..., 1:2]
        light = lambda v: np.power(np.float32(10.0), np.float32(chain.RANGE) * v) @ chain.LUMA  # noqa: E731
        q += (np.log10(light(p) / light(q)) / np.float32(chain.RANGE))[..., None]  # the light the pixel had
        q = (q + spread * q.mean(axis=-1, keepdims=True)) / (1.0 + spread)
        return np.clip(q, 0.0, 1.0)

    return _tiles(d, margin(r), work)


def film(g: np.ndarray, amount: float, pitch: float, roll: dict, frame: dict) -> np.ndarray:
    """The same for the density of the Natural develop (natural.on_film), with the numbers of the frame as natural.print_of takes them."""
    r = radius(amount, pitch)
    if not r:
        return g
    usual, to_xyz, h = chain.clean(None), _matrix(None), np.float32(0.02)

    def light(e):  # of the file: pressed into sRGB, which makes a strong colour lighter or darker (a dark blue by 0.6 L* and more)
        return np.log(np.maximum(colour.compress(natural.printed(e, frame, usual)) @ natural.LUMA, np.float32(1e-5)))

    def work(p):
        e = natural.exposed(p, roll, frame, usual)
        _, _, a, b = _lab(np.clip(natural.printed(e, frame, usual), 0.0, 1.0), to_xyz)
        red, blue = _smoothed(a, b, r, (p[..., 0] - p[..., 1], p[..., 2] - p[..., 1]))
        q = np.stack([red, np.zeros_like(red), blue], axis=-1) + p[..., 1:2]
        # the light the pixel had: near enough by the three densities, then two steps along the curve of the print (one is not enough where
        # the three lie on quite different parts of it)
        q += ((p - q) @ natural.LUMA)[..., None]
        want = light(e)
        for _ in range(2):
            f = natural.exposed(q, roll, frame, usual)
            now = light(f)
            rise = light(f + h) - now
            q += np.where(rise > 1e-3, np.clip((want - now) / np.maximum(rise, 1e-3), -10.0, 10.0) * h, 0.0)[..., None]
        return q

    return _tiles(g, margin(r), work)


def _tiles(d: np.ndarray, m: int, work) -> np.ndarray:
    """`work` of a part of `d` that reaches `m` further on every side, for all of it, on threads."""
    height, width = d.shape[:2]
    out = np.empty(d.shape, np.float32)

    def one(at):
        first, left = at
        last, right = min(height, first + BLOCK), min(width, left + BLOCK)
        r0, r1, c0, c1 = max(0, first - m), min(height, last + m), max(0, left - m), min(width, right + m)
        out[first:last, left:right] = work(np.array(d[r0:r1, c0:c1], np.float32))[first - r0 : last - r0, left - c0 : right - c0]

    for _ in in_order(one, [(y, x) for y in range(0, height, BLOCK) for x in range(0, width, BLOCK)]):
        pass
    return out
