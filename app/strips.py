"""The strips scanned before, for the page: a list with a small picture each (static/strips.js), and the straightening of a
strip whose holder swung (optiscan/picture/drift.py). Local addition (Film-scanner, 2026-12-22), not upstream; server.py
calls `route` for /api/strips/..., the station calls `straightened` when the frames of a scan are put together."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from optiscan import atomic
from optiscan.picture import drift

CACHED = re.compile(r"(meta|preview|strip|table2|noise|sharpness)-.*|gains.*\.npy|auto-crop.*\.json")  # of app-cache: made anew from the pass
_busy = threading.Lock()


def _json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def picture(folder: Path) -> Path | None:
    """The newest small picture of the strip that the editor made when the scan was open; None before that."""
    made = [p for p in (folder / "app-cache").glob("strip-*.jpg") if p.is_file()]
    return max(made, key=lambda p: p.stat().st_mtime) if made else None


def listed(scans: Path, entries: list) -> list:
    """`entries` (server.scan_list, newest first) with what the list shows of each. "first": shown without asking for all:
    the newest scan of every strip loaded, or its preview when nothing else was made of it."""
    out, seen = [], set()
    for e in entries:
        folder, about = scans / e["name"], _json(scans / e["name"] / "scan.json")
        made = _json(folder / "pass.json")
        numbers = [f["number"] for f in about.get("frames") or [] if isinstance(f, dict) and f.get("number")]
        dpi = made.get("dpi") or about.get("dpi")
        out.append({**e, "dpi": dpi, "frames": numbers, "of": about.get("of"), "preview": dpi == 300 and not numbers,
                    "exported": any((folder / "export").glob("*/*")), "edited": (folder / "edit.json").exists(),
                    "straightened": [f["number"] for f in drift.state(folder)], "picture": picture(folder) is not None})
    used = {e["of"] for e in out if e["of"]}
    for e in out:
        strip = (e["of"] or e["name"], e["dpi"])
        e["first"] = strip not in seen and not (e["preview"] and e["name"] in used)
        seen.add(strip)
    return out


def straightened(folder: Path, numbers=None) -> str:
    """After a scan: its swung frames straightened, and the words for the person ("" when there was nothing to do)."""
    done = drift.straighten(folder, numbers)
    return "" if not done else "Straightened: frame " + ", ".join(str(f["number"]) for f in done) + "."


def _marked(folder: Path, numbers: list) -> list:
    """The frames among `numbers` with dust marked: their marks lie where the picture was."""
    marks = _json(folder / "dust-marks" / "marks.json").get("frames") or {}
    return [n for n in numbers if isinstance(marks.get(str(n)), dict) and marks[str(n)].get("marks")]


def _forget_pictures(folder: Path) -> None:
    for p in (folder / "app-cache").glob("*"):
        if p.is_file() and CACHED.fullmatch(p.name):
            atomic.remove(p, 1.0)


def route(handler, method: str, parts: list, query: dict, scan, scans: Path, entries, reopen) -> None:
    """GET /api/strips: the list. GET picture.jpg?name=. POST straighten or undo: of the scan that is open, which is then
    opened anew (`reopen(scan)`)."""
    if not parts and method == "GET":
        return handler.json(listed(scans, entries()))
    if parts == ["picture.jpg"] and method == "GET":
        name = query.get("name", "")
        path = picture(scans / name) if re.fullmatch(r"[\w.-]+", name) and name not in (".", "..") else None
        if path is None:
            return handler.json({"error": "no picture"}, 404)
        return handler.send(path.read_bytes(), "image/jpeg", 200, {"Cache-Control": "no-cache"})
    if parts in (["straighten"], ["undo"]) and method == "POST":
        if scan is None:
            return handler.json({"error": "Open the scan first."}, 409)
        if not scan.ready:
            return handler.json({"error": "The scan is still being opened."}, 409)
        if handler.station.snapshot().get("busy") or scan.export_state.get("running"):
            return handler.json({"error": "Busy: when the scan or the export is done."}, 409)
        if not _busy.acquire(blocking=False):
            return handler.json({"error": "Already at work."}, 409)
        try:
            scan.settled()
            scan.kept.wait(20)  # its own cache files are written before they are taken away
            try:
                done = drift.straighten(scan.dir) if parts == ["straighten"] else drift.undo(scan.dir)
            except (OSError, ValueError) as e:
                return handler.json({"error": f"Not done: {e}"}, 500)
            numbers = [f["number"] for f in done]
            if done:
                scan.dropped = True
                _forget_pictures(scan.dir)
                reopen(scan)
            return handler.json({"frames": numbers, "marked": _marked(scan.dir, numbers)})
        finally:
            _busy.release()
    return handler.json({"error": "not found"}, 404)
