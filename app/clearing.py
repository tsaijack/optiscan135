"""What of a strip can be taken from the disk, and what stays: read from the folders, before the person is asked and again
before anything is done. Nothing is removed here but the files of `clear`, which the program makes again; whole folders go to
the Recycle Bin (optiscan/recycle.py), called from app/strips.py. Local addition (Film-scanner, 2026-12-24), not upstream.

What `clear` takes, and what it is made from again:

    app-cache/preview-N-*.npy, meta-*.json   the frames as the editor shows them: from pass.raw, when the strip is opened
    dust-marks/frame-N.npy, .jpg, .json      the frames developed for the Dust tab: from pass.raw and edit.json, there
    dust-marks/repaired-N.tif                the repaired frame as a TIFF: from the same and patch-N.npz, by Repair
    dust-marks/mould-N.npz                   where its mould threads were found (mouldwork.py): from the pass and the infrared, by Repair
    dust-marks/fills-N.npz                   what the model gave for each piece, kept to save time: from the model, by Repair

Everything else stays. Of the files the program made, these: patch-N.npz (the repair itself: the export lays it in, and the
person has looked at it) and repaired-N.jpg, which says that it was made; infrared-N.* and the small pictures of app-cache (a few
MB, and the list shows one of them), with those of the Rolls page (app-cache/sheet, app/sheets.py); auto-crop.json (it tells a cut of Auto crop from one by hand); carried-* (a repair not
taken over yet).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic  # noqa: E402
from optiscan.picture import chain  # noqa: E402
import colournoise  # noqa: E402  (app/colournoise.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import projects  # noqa: E402  (app/projects.py)
import scanner  # noqa: E402  (app/scanner.py)

VIEWS, DEVELOPED, REPAIRED = "views", "developed", "repaired"  # the parts of `remakeable`, as the page names them (strips.js)


UNKNOWN = "the scan.json of {} cannot be read, so nobody can say which preview that scan needs"


class No(Exception):
    """Refused, in words for the person; `status` is that of the answer."""

    def __init__(self, text: str, status: int = 409):
        super().__init__(text)
        self.status = status


def link_in(folder: Path) -> str | None:
    """As projects.link_inside, and the junctions of Windows too, which are links to a folder that `islink` does not know."""
    junction = getattr(os.path, "isjunction", lambda path: False)  # Python 3.12
    for at, folders, _ in os.walk(folder):
        for name in folders:
            if junction(os.path.join(at, name)):
                return str(Path(at, name).relative_to(folder))
    return projects.link_inside(folder)


def folder_of(scans: Path, name) -> Path:
    """The folder of the scan `name`, right inside the scans folder and nothing but a folder there, with no link in it or in
    its place; `No` for any other. The name comes from the page: it is looked for among the names there are."""
    scans = scans.resolve()
    if not scanner.plain_name(name) or name not in os.listdir(scans):
        raise No("There is no such strip in the scans folder.", 404)
    folder = scans / name
    if folder.is_symlink() or folder.resolve() != folder:
        raise No("This strip's folder is a link to another place. It is left alone.", 400)
    if not (folder / "pass.raw").is_file():
        raise No("This folder holds no scan (no pass.raw). It is left alone.", 404)
    link = link_in(folder)
    if link:
        raise No(f"This strip's folder holds a link ({link}) to another place. It is left alone.", 400)
    return folder


def needed_by(scans: Path) -> dict:
    """{name of a scan: the names of the scans that need it}. A scan of frames needs the preview it was made from (scan.json
    "of"): its colours start from that whole strip (openscan._film_numbers), and it is straightened against it, before and after
    the passes are joined, which is what keeps double pictures out. What needs a scan in another way later is to be added here:
    everything below asks this. A roll (app/rolls.py) needs none: a strip deleted is taken out of its roll. Under None: the scans whose scan.json cannot be read, which may need any."""
    needs: dict = {}
    for folder in scans.iterdir():
        about = folder / "scan.json"
        of = jsonfile.read(about).get("of")
        if of is None and about.is_file() and not jsonfile.read(about):
            needs.setdefault(None, []).append(folder.name)
        if isinstance(of, str) and of and of != folder.name:
            needs.setdefault(of, []).append(folder.name)
    return {name: sorted(by) for name, by in needs.items()}


def newest_previews(rows: list, scans: Path) -> set:
    """The preview made last, by its name and by its file (one of them when they agree): after a restart the scanner goes on
    from it (Station.plan)."""
    names = [r["name"] for r in rows if r["preview"]]
    return {max(names), max(names, key=lambda n: (scans / n / "pass.raw").stat().st_mtime)} if names else set()


# ---- what the person made ----
def exported(folder: Path, scans: Path) -> dict:
    """The exported files that lie inside: {"files", "bytes", "inside": there are such files, or a folder chosen for exports is there}."""
    files = [p for p in (folder / "export").rglob("*") if p.is_file()]
    return {"files": len(files), "bytes": sum(p.stat().st_size for p in files), "inside": projects.exports_inside(folder, scans)}


RECORD = "exports.json"  # of a strip in a roll: what was exported of it to the folder of the roll (app/rollfolder.py)


def record(folder: Path, read=jsonfile.read) -> list:
    """The files RECORD names, the oldest first. `read`: jsonfile.kept for who writes it again."""
    files = read(folder / RECORD).get("files")
    return [f for f in files if isinstance(f, dict) and isinstance(f.get("path"), str)] if isinstance(files, list) else []


def exported_outside(folder: Path) -> bool:
    """Whether one of them is still where it was put."""
    return any(os.path.isfile(f["path"]) for f in record(folder))


def edited(folder: Path) -> bool:
    """Whether the person set anything of a frame in Edit. A frame turned upright by the program alone is not edited."""
    kept, turned = jsonfile.read(folder / "edit.json").get("frames"), jsonfile.read(folder / "turns.json")
    rest = lambda s: {k: v for k, v in s.items() if k != "rotation"}  # noqa: E731
    if not isinstance(kept, dict):
        return (folder / "edit.json").exists()  # not to be read: taken for work
    came = {colournoise.KEY: colournoise.came(folder)}
    for n, s in kept.items():
        try:
            s = chain.clean({**came, **s})
        except (ValueError, TypeError, AttributeError, KeyError):
            return True
        if rest(s) != rest(chain.clean(came)) or s["rotation"] and turned.get(n) != "auto":
            return True
    return False


def marked(folder: Path) -> dict:
    """The dust marked: {"marks", "by_hand": of those, "frames", "aside": there are marks of an earlier cut too}."""
    path = folder / "dust-marks" / "marks.json"
    doc = jsonfile.read(path)
    frames, aside = doc.get("frames"), doc.get("aside")
    marks = [m for e in (frames.values() if isinstance(frames, dict) else []) if isinstance(e, dict) for m in [e.get("marks") or []] if m]
    return {"marks": sum(map(len, marks)), "by_hand": sum(1 for of in marks for m in of if not (isinstance(m, dict) and m.get("ir"))), "frames": len(marks),
            "aside": bool(aside) or (path.exists() and not doc)}


def worked_on(folder: Path, scans: Path) -> bool:
    """Whether something of the person's lies in the folder: edits, a cut, marks or exports."""
    marks = marked(folder)
    return edited(folder) or (folder / "cut.json").exists() or bool(marks["marks"] or marks["aside"]) or exported(folder, scans)["inside"]


# ---- files the program makes again ----
def _same_numbers(folder: Path) -> bool:
    """Whether the frames would come out as they are when their pictures are made anew. Their colours start from the preview
    of the strip: not when it is gone, or was changed since. Without a cut of its own the frames would be looked for
    again: not where edits or marks hang on them."""
    metas = [p.stat().st_mtime for p in (folder / "app-cache").glob("meta-*.json")]
    of = jsonfile.read(folder / "scan.json").get("of")
    if of:
        source = folder.parent / str(of)
        if not metas or not scanner.plain_name(of) or not (source / "pass.raw").is_file():
            return False
        if max(p.stat().st_mtime for p in (source, *(p for p in source.iterdir() if p.is_file()))) > min(metas):
            return False
    marks = marked(folder)
    return (folder / "cut.json").exists() or not (edited(folder) or marks["marks"] or marks["aside"])


def remakeable(folder: Path) -> dict:
    """{part: its files}, in the order in which they are to be removed: what says that others are whole goes first, so that a
    stop in between leaves nothing that is taken for whole."""
    cache, dust = folder / "app-cache", folder / "dust-marks"
    some = lambda at, *patterns: sorted(p for text in patterns for p in (at.iterdir() if at.is_dir() else ()) if re.fullmatch(text, p.name) and p.is_file())  # noqa: E731
    parts: dict = {VIEWS: [], DEVELOPED: [], REPAIRED: []}
    views = some(cache, r"preview-\d+-.+\.npy")
    if views and _same_numbers(folder):
        parts[VIEWS] = [*some(cache, r"meta-.+\.json"), *views]
    for n in sorted({int(p.name[6:-4]) for p in some(dust, r"frame-\d+\.npy")}):
        parts[DEVELOPED] += [p for p in (dust / f"frame-{n}.json", dust / f"frame-{n}.jpg", dust / f"frame-{n}.npy") if p.is_file()]
    parts[REPAIRED] = [p for p in some(dust, r"repaired-\d+\.tif", r"fills-\d+\.npz", r"mould-\d+\.npz") if (dust / f"patch-{re.search(r'[0-9]+', p.name)[0]}.npz").is_file()]
    return parts


def freed(files: list) -> int:
    """The bytes the disk gets back when `files` go: a file with two names (openscan and joins link them) counts once, and not
    at all while a name of it stays."""
    seen: dict = {}
    for p in files:
        s = p.stat()
        names, size = seen.get((s.st_dev, s.st_ino), (s.st_nlink, 0))[0], s.st_size
        seen[(s.st_dev, s.st_ino)] = (names - 1, size)
    return sum(size for left, size in seen.values() if left <= 0)


def to_clear(folder: Path) -> dict:
    """What the page says before `clear`: {"parts": {part: bytes}, "bytes", "files", "views_stay": the pictures of the frames stay
    although they are large, since they would not come out the same}."""
    parts = remakeable(folder)
    files = [p for part in parts.values() for p in part]
    return {"parts": {name: freed(part) for name, part in parts.items()}, "bytes": freed(files), "files": len(files),
            "views_stay": not parts[VIEWS] and any((folder / "app-cache").glob("preview-*.npy"))}


def clear(folder: Path) -> dict:
    """The files of `remakeable` removed for good: {"bytes": given back, "files": how many, "left": names of those still in use}."""
    files, left = [p for part in remakeable(folder).values() for p in part], []
    size, seconds = freed(files), 5.0
    for p in files:
        about = p.with_suffix(".json")
        if p.suffix != ".json" and p.name.startswith("frame-") and about in left:
            left.append(p)  # its key could not go: it stays with it
        elif not atomic.remove(p, missing_ok=True, seconds=seconds):
            left.append(p)
            seconds = 0.5  # the others are not waited for as long
    return {"bytes": size - sum(p.stat().st_size for p in left if p.exists()), "files": len(files) - len(left), "left": [p.name for p in left]}


# ---- whole folders ----
def preview_with(folder: Path, scans: Path, rows: list, station) -> dict | None:
    """The preview the scan in `folder` was made from, when nothing else will need it: {"name", "label", "bytes", "work":
    the person worked on it}, or with "stays", why it is not offered. None: it has none on the disk, or others need it as before."""
    of = jsonfile.read(folder / "scan.json").get("of")
    row = next((r for r in rows if r["name"] == of), None)
    if row is None or not row["preview"] or of == folder.name:
        return None
    out = {"name": of, "label": row["label"]}
    needs = needed_by(scans)
    if [n for n in needs.get(of, []) if n != folder.name]:
        return {**out, "stays": "another scan of this strip needs it"}
    if [n for n in needs.get(None, []) if n != folder.name]:
        return {**out, "stays": UNKNOWN.format(needs[None][0])}
    if of in station.built_on():
        return {**out, "stays": "the scanner may still scan from it (until New strip)"}
    if of in newest_previews(rows, scans):
        return {**out, "stays": "it is the newest one, and the scanner may still scan from it"}
    try:
        preview = folder_of(scans, of)
    except No as e:
        return {**out, "stays": str(e)}
    return {**out, "bytes": projects.folder_bytes(preview), "work": worked_on(preview, scans)}


def may_go(folder: Path, scans: Path, rows: list, station) -> None:
    """`No` when the folder has to stay: another scan needs it, or the scanner works from it."""
    needs = needed_by(scans)
    if needs.get(folder.name):
        labels = {r["name"]: r["label"] for r in rows}
        raise No(f"This preview is needed by the scan of {', '.join(labels.get(n, n).split(' · ')[0] for n in needs[folder.name])}: its colours start from it, and it is "
                 "straightened against it. Delete that scan first; the preview is offered with it.")
    unread = [n for n in needs.get(None, []) if n != folder.name]
    if unread and any(r["name"] == folder.name and r["preview"] for r in rows):
        raise No(f"This preview stays: {UNKNOWN.format(unread[0])}.")
    if folder.name in station.built_on():
        raise No("The scanner still works from this preview. Press New strip first, or load the next strip and press it then.")


def old_previews(scans: Path, rows: list, station, open_name: str | None) -> dict:
    """The previews that nothing needs, and those that stay: {"go": [{"name", "label", "bytes"}], "stay": {why: how many}}. Why:
    "needed" by a scan, "unknown" whether (needed_by), "scanner": the newest or one the scanner works from, "open" in the editor, "work": the person edited, cut,
    marked or exported in it, "link": not a plain folder."""
    needs, newest, held = needed_by(scans), newest_previews(rows, scans), station.built_on()
    go, stay = [], {}
    for r in rows:
        if not r["preview"]:
            continue
        name, why = r["name"], None
        if name in needs:
            why = "needed"
        elif None in needs:
            why = "unknown"
        elif name in newest or name in held:
            why = "scanner"
        elif name == open_name:
            why = "open"
        else:
            try:
                folder = folder_of(scans, name)
                why = "work" if worked_on(folder, scans) else None
            except (No, OSError):
                why = "link"
        if why:
            stay[why] = stay.get(why, 0) + 1
        else:
            go.append({"name": name, "label": r["label"], "bytes": projects.folder_bytes(folder)})
    return {"go": go, "stay": stay}
