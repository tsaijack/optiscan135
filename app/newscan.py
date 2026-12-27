"""What the scan.json of a scan just made says of how its frames start, beside what the pass was: the colour noise (colournoise.py) and the
develop (rollstart.py, NEW_DEVELOP); and what its film is (filmkind.py). Local addition (Film-scanner, 2026-12-26), not upstream."""

from __future__ import annotations

import colournoise  # app/colournoise.py
import rollstart  # app/rollstart.py


def said(film: str, base=None) -> dict:
    """`film`: what it is (filmkind.py). `base`: the folder of the scan whose other frames the new one takes over; its frames stay as they came."""
    return {"film": film, **colournoise.scanned(base), **rollstart.scanned(base)}
