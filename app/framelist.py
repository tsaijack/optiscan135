"""The frames of several strips as one row: frame 1 to 42 of a roll, and back. What a frame is called for good is its strip and
its number in that strip (Place); the number in the row only says where it is shown, and is another one as soon as a strip
before it is cut into more frames. So nothing is ever saved under it. static/framelist.js is the same for the page. Local
addition (Film-scanner, 2026-12-24), not upstream: docs/several-strips.md."""

from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple

import jsonfile  # app/jsonfile.py
import openscan  # app/openscan.py
import scanner  # app/scanner.py
from projects import scan_label  # app/projects.py


class Place(NamedTuple):
    strip: str  # Scan.id
    number: int  # of the frame in that strip, from 1: what /api/frame/N and edit.json go by


def row(strips) -> list[Place]:
    """The frames of `strips` ((id, how many frames) of each, in the order of the film): row(...)[n - 1] is frame n."""
    return [Place(strip, n) for strip, count in strips for n in range(1, (count or 0) + 1)]


def number(places: list[Place], strip: str, n: int) -> int | None:
    """The number in the row of frame `n` of `strip`; None when it is not in it."""
    return places.index(Place(strip, n)) + 1 if Place(strip, n) in places else None


def folder_of(strip: str) -> Path:
    """The folder of what the pages call `strip`: a name in the scans folder, or a whole path."""
    return scanner.SCANS / strip if scanner.plain_name(strip) else Path(strip)


def windows_kept(folder: Path) -> list | None:
    """The windows of the frames of a strip that is not open, read from its files: its cut, else those the editor found when
    it was open last. None: it has to be opened to know."""
    cut = openscan.Scan.cut_of(folder)
    if cut:
        return cut
    for meta in sorted((folder / "app-cache").glob("meta-*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            return [tuple(w) for w in json.loads(meta.read_text())["windows"]]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def about(strip: str, scan=None) -> dict:
    """What the page needs to lay out the frames of a strip before it is open: {"id", "label", "frames": the numbers on the film
    of its frames or None when they are not known yet, "missing": there is no such strip}. `scan`: it, when it is open."""
    folder = folder_of(strip)
    if scan is not None and scan.labels and not scan.error:
        return {"id": scan.id, "label": scan.named()["label"], "frames": list(scan.labels), "missing": False}
    if not (folder / "pass.raw").is_file():
        return {"id": strip, "label": strip, "frames": [], "missing": True}
    windows, listed = windows_kept(folder), jsonfile.read(folder / "scan.json").get("frames")
    return {"id": strip, "label": scan_label(folder.name, 0, 0).split(" · ")[0],
            "frames": None if windows is None else openscan.film_numbers(windows, listed), "missing": False}


def route(handler, query: dict):
    """GET /api/frames?strips=a,b,c (the names percent-encoded): the strips in that order, `about` each."""
    names = [n for n in handler.path.partition("strips=")[2].partition("&")[0].split(",") if n]
    from urllib.parse import unquote
    out = []
    for name in dict.fromkeys(unquote(n) for n in names):
        out.append(about(name, handler.desk.of(folder_of(name).resolve())))
    handler.desk.room(len(out))
    return handler.json({"strips": out})
