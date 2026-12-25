"""What the frames of a scan have for the slider Colour noise (optiscan/picture/chroma.py) while nobody has set it: scan.json says it,
"colour_noise", written when the film is scanned. A scan made before there was a slider has no such line and keeps its look: 0.
Local addition (Film-scanner, 2026-12-26), not upstream."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan.picture import chroma  # noqa: E402
import jsonfile  # noqa: E402  (app/jsonfile.py)

KEY = chroma.KEY
NEW = {KEY: chroma.DEFAULT}  # into the scan.json of a new scan, whatever film it is: only a colour negative is developed with it (chain.mono, chain.slide)


def came(folder: Path) -> float:
    """What the frames of the scan in `folder` came with."""
    v = jsonfile.read(folder / "scan.json").get(KEY)
    return min(100.0, max(0.0, float(v))) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else 0.0


def scanned(base: Path | None) -> dict:
    """For the scan.json of a scan just made; `base`: the scan whose other frames it takes over, whose frames then stay as they came."""
    return NEW if base is None else {KEY: v} if (v := came(base)) else {}
