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

CACHED = re.compile(r"(meta|preview|strip|table[23]|noise|sharpness)-.*|gains.*\.npy|auto-crop.*\.json")  # of app-cache: made anew from the pass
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
        # those of several passes, straightened before the join (joins.straight_passes): there is nothing to undo
        by_pass = {f["number"] for f in about.get("frames") or [] if isinstance(f, dict) and f.get("number") and f.get("straightened")}
        out.append({**e, "dpi": dpi, "frames": numbers, "of": about.get("of"), "preview": dpi == 300 and not numbers,
                    "exported": any((folder / "export").glob("*/*")), "edited": (folder / "edit.json").exists(),
                    "straightened": sorted({f["number"] for f in drift.state(folder)} | by_pass), "undo": bool(drift.state(folder)), "picture": int(made_at.stat().st_mtime) if (made_at := picture(folder)) else None})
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


def in_use(scan) -> bool:
    """Whether an export or a dust job reads the scan: neither its pass nor what its colours start from may change under it."""
    marks = getattr(scan, "dust_marks", None)
    return scan.export_lock.locked() or (marks is not None and (marks.job["running"] or marks.mending.locked()))


def _marked(folder: Path, places: dict) -> list:
    """The frames in `places` ({number on the film: place in the scan}) with dust marked: their marks lie where the picture
    was. marks.json goes by the place."""
    marks = _json(folder / "dust-marks" / "marks.json").get("frames") or {}
    return [n for n, i in places.items() if isinstance(marks.get(str(i)), dict) and marks[str(i)].get("marks")]


def _forget_pictures(folder: Path) -> None:
    for p in (folder / "app-cache").glob("*"):
        if p.is_file() and CACHED.fullmatch(p.name):
            atomic.remove(p)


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
        if handler.station.snapshot().get("busy"):
            return handler.json({"error": "Busy: when the scan is done."}, 409)
        if not _busy.acquire(blocking=False):
            return handler.json({"error": "Already at work."}, 409)
        if not handler.cut_lock.acquire(blocking=False):  # the scan is being opened anew after a cut
            _busy.release()
            return handler.json({"error": "Busy: when the cut is done."}, 409)
        scan.straightening = True  # before the question: no dust job begins from here on (server.py)
        exporting = scan.export_lock.acquire(blocking=False)
        try:
            marks = getattr(scan, "dust_marks", None)
            if not exporting or (marks is not None and (marks.job["running"] or marks.mending.locked())):
                return handler.json({"error": "Busy: when the export or the dust repair is done."}, 409)
            if handler.scan is not scan:
                return handler.json({"error": "Another scan was opened."}, 409)
            scan.settled()
            scan.kept.wait(20)  # its own cache files are written before they are taken away
            try:
                done = drift.straighten(scan.dir) if parts == ["straighten"] else drift.undo(scan.dir)
            except (OSError, ValueError) as e:
                return handler.json({"error": f"Not done: {e}"}, 500)
            numbers = [f["number"] for f in done]
            places = {n: i for i, n in enumerate(scan.labels, 1) if n in numbers}
            if done:
                import dust
                scan.dropped = True
                dust.marks_of(scan).infrared_unread(places.values())
                _forget_pictures(scan.dir)
                if handler.scan is scan:  # not when the person opened another meanwhile
                    reopen(scan)
            return handler.json({"frames": numbers, "marked": _marked(scan.dir, places)})
        finally:
            scan.straightening = False
            if exporting:
                scan.export_lock.release()
            handler.cut_lock.release()
            _busy.release()
    return handler.json({"error": "not found"}, 404)
