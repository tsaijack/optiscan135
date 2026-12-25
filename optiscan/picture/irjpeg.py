"""The infrared picture of one frame kept as a JPEG beside its DNG, small enough to stay when the scan goes: 3600 dpi across the film,
1800 along it, one channel, quality 95. Local addition (Film-scanner, 2026-12-24), not upstream.

It lies on the colour picture of the DNG (irmarks.look): the same cut, turned over and turned the same way. Only along the film two
pixels of the DNG are one here (the infrared is read at 1800 dpi). What a pixel holds is the light that came through, 1.0 for clean film,
as its square root, so that the dark places keep their steps:

    light = WHITE * (value / 255) ** 2

About 99 % of the dust found in the scan is found again in it (measurements/2026-12-24 of the project). The JPEG says all this itself, in
its comment (JSON): `read` gives the light back on the pixels of the DNG."""

from __future__ import annotations

import io
import json

import numpy as np
from PIL import Image

from . import develop

WHITE = 1.2       # the light that is 255: clean film is 1.0, with the noise above it
QUALITY = 95
ALONG = 1800      # pixels per inch along the film


def write(laid, dpi: int, mirror: bool, rotation: int, across: int = 3600, **about) -> tuple[bytes, tuple[int, int]]:
    """`laid`: the light, lines x pixels, as it lies on the window of the frame, one line for every 1/1800 inch of the film. The JPEG and
    its (width, height). `dpi`: of the pass; `across`: pixels per inch of a line; `about`: more for the comment."""
    n, lines = max(1, dpi // ALONG), np.asarray(laid, np.float32)
    grey = np.rint(255 * np.sqrt(np.clip(lines / WHITE, 0, 1))).astype(np.uint8)
    grey = np.ascontiguousarray(develop.orient(grey.T, mirror, rotation))  # rows across the film, as the frame is developed
    flat = rotation % 180 == 0  # the film runs from left to right
    note = {"program": "NordicLab OptiScan 135", "infrared": 1, "light": f"{WHITE} * (value / 255) ** 2, 1.0 is clean film",
            "along": "columns" if flat else "rows", "lines": n, "mirror": bool(mirror), "rotation": int(rotation), **about}
    res = (dpi / n, across)

    def encoded(optimize: bool) -> bytes:
        out = io.BytesIO()
        Image.fromarray(grey).save(out, "JPEG", quality=QUALITY, optimize=optimize, comment=json.dumps(note).encode(), dpi=tuple(round(v) for v in (res if flat else res[::-1])))
        return out.getvalue()

    try:
        data = encoded(True)
    except OSError:  # as in develop.save_jpeg: Pillow gives an optimized picture a fixed room, and a very grainy one needs more
        data = encoded(False)
    return data, (grey.shape[1], grey.shape[0])


def read(data: bytes, size: tuple[int, int] | None = None) -> tuple[np.ndarray, dict]:
    """(the light, float32, what the comment says) of a JPEG `write` made; on the pixels of the DNG when its `size` (width, height) is given."""
    with Image.open(io.BytesIO(data)) as picture:
        note = json.loads(picture.info.get("comment", b"{}"))
        light = WHITE * (np.asarray(picture, np.float32) / 255) ** 2
    for axis, want in enumerate(size[::-1] if size is not None else ()):
        have = light.shape[axis]
        if have < want:  # along the film: one line for two
            light = np.repeat(light, -(-want // have), axis)
            over = light.shape[axis] - want if note.get("rotation") in (180, 270) else 0  # turned so that the film runs backward: the line that stood in for a missing one is the first
            light = light.take(range(over, over + want), axis)
        elif have > want:  # a scan of 1800 dpi, whose DNG has half as many pixels across
            k = have // want
            light = light.take(range(want * k), axis)
            light = light.reshape(*light.shape[:axis], want, k, *light.shape[axis + 1:]).mean(axis + 1)
    return light, note
