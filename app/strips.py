"""The strips scanned before, for the page: a list with a small picture each (static/strips.js), and the straightening of a
strip whose holder swung (optiscan/picture/drift.py). Local addition (Film-scanner, 2026-12-22), not upstream; server.py
calls `route` for /api/strips/..., the station calls `straightened` when the frames of a scan are put together.
Since 2026-12-24 strips are also taken away here, into the Recycle Bin, and what the program can make again is cleared: what
goes and what stays is decided in app/clearing.py."""

from __future__ import annotations

import contextlib
import gc
import json
import re
import threading
from pathlib import Path

from optiscan import atomic, recycle
from optiscan.picture import drift
import clearing  # app/clearing.py
import projects  # app/projects.py
from clearing import No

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


def _exported(folder: Path) -> bool:
    import rollfolder  # it needs what needs this
    return rollfolder.exported(folder)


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
                    "exported": any((folder / "export").glob("*/*")) or _exported(folder), "edited": (folder / "edit.json").exists(),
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


def held(handler, folder: Path):
    """The scan the editor has open of `folder`, whether or not the request is about it; None when it has none (app/desk.py)."""
    desk = getattr(handler, "desk", None)
    scan = desk.of(folder) if desk else None
    return scan or (handler.scan if handler.scan is not None and getattr(handler.scan, "dir", None) == folder else None)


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
            atomic.remove(p, missing_ok=True)


# ---- strips taken away, and files that can be made again (clearing.py) ----
@contextlib.contextmanager
def _alone(handler, folders: list):
    """Nothing else is at work on the scans in `folders`, and nothing begins, inside the block: no job of the scanner, no export, no
    dust job, no straightening and no new cut. `No` says what is."""
    import dust
    import exports
    with contextlib.ExitStack() as after:
        for lock, text in ((_busy, "Already at work."), (handler.cut_lock, "Busy: when the cut is done.")):
            if not lock.acquire(blocking=False):
                raise No(text)
            after.callback(lock.release)
        if not after.enter_context(handler.station.holding()):
            raise No("The scanner is busy: when it is done.")
        early = handler.early
        for scan in filter(None, (held(handler, folder) for folder in folders)):
            if not scan.ready and not scan.error:
                raise No("This strip is still being opened: try again in a moment.")
            scan.straightening = True  # no dust job begins from here on (server.py)
            after.callback(setattr, scan, "straightening", False)
            if not scan.export_lock.acquire(blocking=False):
                raise No("Busy: when the export is done.")
            after.callback(scan.export_lock.release)
        if early is not None and early is not held(handler, early.dir) and early.dir in folders and not early.ready and not early.error:
            raise No("This strip is still being opened: try again in a moment.")
        if any(folder in exports.AT_WORK for folder in folders):  # also of a strip that is not open any more
            raise No("Busy: when the export is done.")
        if any(dust.at_work(folder) for folder in folders):
            raise No("Busy: when the dust repair is done.")
        yield


def _to_bin(handler, folder: Path, reopen) -> bool:
    """One folder into the Recycle Bin: whether it was the strip the page shows. One that is open is closed first (Windows moves no folder with a
    file open in it) and opened again when it could not go. recycle.Refused says why it did not."""
    import dust
    import rolls
    scan, shown = held(handler, folder), handler.scan is not None and handler.scan.dir == folder
    if scan is not None and scan.ready:
        scan.settled()
        scan.kept.wait(20)  # its own cache files are written before they go
    handler.put_away(folder)
    dust.forget(folder)
    gc.collect()  # a map of the pass that only an old error still holds
    try:
        recycle.trash(folder)
    except OSError:
        if scan is not None and (folder / "pass.raw").is_file():
            with contextlib.suppress(OSError):
                reopen(scan)
        raise
    handler.station.forget(folder)
    rolls.forget(folder.parent, folder.name)
    return shown


def about(folder: Path, scans: Path, rows: list, station) -> dict:
    """What the page says before a strip is deleted: what goes with it, and "refused" when it may not go."""
    out = {**next(r for r in rows if r["name"] == folder.name), "bytes": projects.folder_bytes(folder), "exports": clearing.exported(folder, scans),
           "edited": clearing.edited(folder), "cut": (folder / "cut.json").exists(), "marks": clearing.marked(folder),
           "with": clearing.preview_with(folder, scans, rows, station), "refused": None}
    room = recycle.room(folder, out["bytes"] + ((out["with"] or {}).get("bytes") or 0))
    try:
        clearing.may_go(folder, scans, rows, station)
        if room["why"]:
            raise No(room["why"])
    except No as e:
        out["refused"] = str(e)
    return {**out, "crowded": room["crowded"]}


def _delete(handler, scans: Path, rows, body: dict, reopen) -> dict:
    """{"confirm": the name of the strip, "exports": true when the person was told that exported files go with it, "preview":
    the name of its preview, to go too}: {"deleted": names, "open": it was the strip open, "problem": why the preview stayed}."""
    folder, preview = clearing.folder_of(scans, body.get("confirm")), None
    if body.get("preview") is not None:
        preview = clearing.folder_of(scans, body["preview"])
    with _alone(handler, [folder, *([preview] if preview else [])]):
        now = rows()  # asked again: the dialog may have stood open for long
        clearing.may_go(folder, scans, now, handler.station)
        if clearing.exported(folder, scans)["inside"] and body.get("exports") is not True:
            raise No("Exported files lie inside this strip's folder and would go with it. Nothing was deleted.")
        if preview:
            too = clearing.preview_with(folder, scans, now, handler.station)
            if not too or too["name"] != preview.name or "stays" in too:
                why = too["stays"] if too and too["name"] == preview.name else "it is not of this strip"
                raise No(f"The preview stays: {why}. Nothing was deleted.")
        size = projects.folder_bytes(folder) + (projects.folder_bytes(preview) if preview else 0)
        why = recycle.room(folder, size)["why"]
        if why:
            raise No(f"Nothing was deleted. {why}")
        out = {"deleted": [folder.name], "open": _to_bin(handler, folder, reopen), "problem": None}
        if preview:
            try:
                out["open"] = _to_bin(handler, preview, reopen) or out["open"]
                out["deleted"].append(preview.name)
            except OSError as e:
                out["problem"] = f"The strip is in the Recycle Bin, its preview is not. {e}"
        return out


def _delete_previews(handler, scans: Path, rows, body: dict, reopen) -> dict:
    """{"confirm": the names the person was shown}: those of them that nothing needs now, each by itself. {"deleted", "bytes",
    "kept": how many stay after all, "problem": the first refusal}."""
    names = body.get("confirm")
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise No("Which previews?", 400)
    folders = [clearing.folder_of(scans, n) for n in dict.fromkeys(names)]
    out = {"deleted": [], "bytes": 0, "kept": 0, "problem": None}
    with _alone(handler, folders):
        go = {p["name"]: p["bytes"] for p in clearing.old_previews(scans, rows(), handler.station, handler.scan.dir.name if handler.scan else None)["go"]}
        why = recycle.room(scans, sum(go.get(f.name, 0) for f in folders))["why"]
        if why:
            raise No(f"Nothing was deleted. {why}")
        for folder in folders:
            if folder.name not in go:
                out["kept"] += 1
                continue
            try:
                _to_bin(handler, folder, reopen)
                out["deleted"].append(folder.name)
                out["bytes"] += go[folder.name]
            except OSError as e:
                out["kept"] += 1
                out["problem"] = out["problem"] or str(e)
    return out


def _clear(handler, scans: Path, body: dict) -> dict:
    folder = clearing.folder_of(scans, body.get("confirm"))
    with _alone(handler, [folder]):
        scan = held(handler, folder)
        if scan is not None and scan.ready:
            scan.settled()
            scan.kept.wait(20)  # its cache files are not written while they are taken away
        return clearing.clear(folder)


def _tidy(handler, method: str, what: str, query: dict, scans: Path, entries, reopen) -> dict:
    """GET says what would go, POST does it, of what "confirm" names."""
    rows = lambda: listed(scans, entries())  # noqa: E731
    if what == "previews":
        if method == "POST":
            return _delete_previews(handler, scans, rows, handler.body(), reopen)
        found = clearing.old_previews(scans, rows(), handler.station, handler.scan.dir.name if handler.scan else None)
        room = recycle.room(scans, sum(p["bytes"] for p in found["go"]))
        return {**found, "refused": room["why"], "crowded": room["crowded"]}
    if method == "POST":
        return _delete(handler, scans, rows, handler.body(), reopen) if what == "delete" else _clear(handler, scans, handler.body())
    folder, now = clearing.folder_of(scans, query.get("name")), rows()
    return about(folder, scans, now, handler.station) if what == "delete" else {**next(r for r in now if r["name"] == folder.name), **clearing.to_clear(folder)}


def route(handler, method: str, parts: list, query: dict, scan, scans: Path, entries, reopen) -> None:
    """GET /api/strips: the list. GET picture.jpg?name=. POST straighten or undo: of the scan that is open, which is then
    opened anew (`reopen(scan)`). GET (?name=) and POST delete, clear, previews: strips taken away (`_tidy`)."""
    if not parts and method == "GET":
        return handler.json(listed(scans, entries()))
    if parts in (["delete"], ["clear"], ["previews"]) and method in ("GET", "POST"):
        try:
            return handler.json(_tidy(handler, method, parts[0], query, scans.resolve(), entries, reopen))
        except No as e:
            return handler.json({"error": str(e)}, e.status)
        except recycle.Refused as e:
            return handler.json({"error": str(e)}, 409)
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
            if (held(handler, scan.dir) or handler.scan) is not scan:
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
                if held(handler, scan.dir) is scan:  # not when it was opened anew meanwhile
                    reopen(scan)
            return handler.json({"frames": numbers, "marked": _marked(scan.dir, places)})
        finally:
            scan.straightening = False
            if exporting:
                scan.export_lock.release()
            handler.cut_lock.release()
            _busy.release()
    return handler.json({"error": "not found"}, 404)
