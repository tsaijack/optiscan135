"""What the film of a scan is, a colour negative, a black and white negative or a positive (a slide, E6): said in its scan.json ("film")
from the moment it is scanned. What was chosen in the Scan window (editor.json) is for the scans that come and never for one that is there.
Local addition (Film-scanner, 2026-12-27), not upstream, where a scan that says nothing goes with the choice made last."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jsonfile  # noqa: E402  (app/jsonfile.py)

FILMS = ("colour", "bw", "positive")
PREFS_FILE = "editor.json"  # as scanner.PREFS_FILE, which imports this


def _said(path: Path) -> str:
    """What the file says; "colour" when it says nothing. "bw": true or false is from before there was the positive."""
    kept = jsonfile.read(path)
    return kept["film"] if kept.get("film") in FILMS else "bw" if kept.get("bw") is True else "colour"


def of(folder: Path) -> str:
    """The film of the scan in `folder`. One that does not say it (made before 2026-12-27, or by the command line) is a colour negative,
    whatever was chosen since: another film is said in Edit, which writes it down."""
    return _said(folder / "scan.json")


def chosen(scans: Path) -> str:
    """The film of the next scan. Asked once, when it begins: what is chosen while it runs is for the one after it."""
    return _said(scans / PREFS_FILE)
