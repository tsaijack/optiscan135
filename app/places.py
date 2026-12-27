"""Where the scans are kept. A place is a whole scans folder (its strips, its rolls, editor.json, the calibration), and the editor works in
one at a time: scanner.SCANS. So a roll never lies half in one and half in another. The places used before are remembered, and one of them
is gone back to with a click; nothing is moved or copied when the place is changed, and the next strip goes into a roll of the new one.

A place that was used and cannot be reached, or whose folder is there without what it had (another disk under the same letter), is away
(scanner.away): the editor opens all the same and says so, and nothing is made in it.

Local addition (Film-scanner, 2026-12-27), not upstream. docs/scan-place.md"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import threading
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jsonfile  # noqa: E402  (app/jsonfile.py)
import scanner  # noqa: E402  (app/scanner.py)
from optiscan import atomic, meter  # noqa: E402
from projects import folder_text  # noqa: E402  (app/projects.py)

SPARE = 5e9       # bytes of the disk that are not counted as room
STRIP = 3.1e9     # a strip at 3600 dpi with what the editor keeps beside it, until there are some to measure (16 of them, 2026-12-27)
MEASURED = 8      # so many of the last strips say how large one is
PER_PLACE = ("rolls",)  # of the settings what belongs to a place: the roll that new strips go to
BEFORE = "editor-before.json"  # the settings that were in a place when others came along
INSIDE = "OptiScan"  # the folder made in one that holds other things

FILE: Path | None = None  # a text file with the folder alone (server.py --scans-file): read at the start, written when the place is changed
LIST: Path | None = None  # the places used; None: remembered while the program runs
_known: list = []  # {"path", "used": it has held something, "apart": its settings were begun without those of the others}, the last one first
_lock = threading.RLock()


class No(Exception):
    """This folder is not taken; the text says why."""


# ---- what is remembered ----
def named(file: Path) -> Path:
    """The folder a text file names, there or not. ValueError when it does not name one."""
    text = Path(file).read_text(encoding="utf-8-sig").strip()
    if not text or "\n" in text or not Path(text).is_absolute():
        raise ValueError(f"{file} has to hold one whole path, and nothing else")
    return Path(text)


def begin(folder: Path, beside: Path | None = None, file: Path | None = None, gone: bool = False) -> Path:
    """The place the program starts with, there or not. `beside`: the file of the program's settings, whose neighbour keeps the list.
    `gone`: the person chose it, and it cannot be reached."""
    global FILE, LIST, _known
    folder = Path(folder).resolve()
    with _lock:
        FILE, LIST = file, beside and beside.with_name(f"{beside.stem}-places.json")
        kept = jsonfile.read(LIST).get("places") if LIST else None
        _known = [{"path": e["path"], "used": e.get("used") is True, "apart": e.get("apart") is True} for e in (kept if isinstance(kept, list) else [])
                  if isinstance(e, dict) and isinstance(e.get("path"), str) and Path(e["path"]).is_absolute()]
        now(folder, used=(gone or file is not None) and not folder.is_dir())  # named, and not there: it was there when it was chosen
    if LIST and not scanner.away(folder) and (folder / scanner.PREFS_FILE).is_file():
        with contextlib.suppress(OSError):  # the copy as it was stays
            _keep((folder / scanner.PREFS_FILE).read_text(encoding="utf-8"))
    return folder


def _entry(folder: Path) -> dict | None:
    return next((e for e in _known if Path(e["path"]) == Path(folder)), None)


def now(folder: Path, used: bool = False, apart: bool | None = None) -> None:
    """This place is the one in use."""
    with _lock:
        e = _entry(folder) or {"path": str(folder), "used": False, "apart": False}
        e["used"] = e["used"] or used or scanner.holds(folder)
        if apart is not None:
            e["apart"] = apart
        if _known[:1] != [e]:
            _known[:] = [e, *(k for k in _known if k is not e)]
        _write()
    if e["used"]:
        scanner.expected(folder, True)


def anew(folder: Path) -> None:
    """The person takes this folder, which is there, as it is: what was known of it is forgotten."""
    with _lock:
        e = _entry(folder)
        if e is not None:
            e["used"] = False
    scanner.forgotten(folder)
    scanner.away(folder)  # seen as it is now


def _write() -> None:
    if LIST is not None:
        with contextlib.suppress(OSError):  # then it is known until the program is closed
            LIST.parent.mkdir(parents=True, exist_ok=True)
            atomic.write(LIST, json.dumps({"places": _known}, indent=1))


def used(folder: Path) -> None:
    """Something was kept in this place."""
    with _lock:
        e = _entry(folder)
        if e is not None and not e["used"]:
            e["used"] = True
            _write()
    scanner.expected(folder, True)


def was_used(folder: Path) -> bool:
    e = _entry(folder)
    return e is not None and e["used"]


def key(folder: Path) -> str:
    """The name a page has for the place it was made for (server.Handler.page)."""
    return "%08x" % zlib.crc32(str(folder).encode())


# ---- the settings ----
def _copy() -> Path | None:
    """The settings as they were last, beside the list: for when they are needed and their own disk is away."""
    return LIST and LIST.with_name(LIST.stem.removesuffix("-places") + "-choices.json")


def chose(folder: Path, text: str) -> None:
    """The settings of `folder` were written (server.Handler.prefs)."""
    used(folder)
    _keep(text)


def _keep(text: str) -> None:
    if _copy() is not None:
        with contextlib.suppress(OSError):
            atomic.write(_copy(), text)


def along(old: Path, new: Path) -> None:
    """The settings go along to another place, but for what belongs to a place (PER_PLACE). What was there is kept beside them. OSError
    when those there cannot be read or written: then they stay."""
    if scanner.holds(old):
        used(old)
    apart = (_entry(old) or {}).get("apart") is True
    if scanner.away(old):
        mine = jsonfile.read(_copy()) if _copy() is not None else {}
    else:
        mine = jsonfile.look(old / scanner.PREFS_FILE) if old.is_dir() else {}
    path = new / scanner.PREFS_FILE
    there = jsonfile.kept(path)
    if not mine or apart and there:  # nothing to bring, or settings that began anew because the others could not be read
        now(new, apart=None if there else True)
        return
    both = {**{k: v for k, v in mine.items() if k not in PER_PLACE}, **{k: there[k] for k in PER_PLACE if k in there}}
    if both != there:
        if there:
            atomic.write(new / BEFORE, json.dumps(there, indent=1))
        atomic.write(path, json.dumps(both, indent=1))
    now(new, apart=False)


# ---- which folder ----
def in_archive(folder: Path) -> bool:
    """Whether the folder is the archive of a roll or lies in one. No strips are scanned or worked on there: it is what the person keeps for good,
    and one changed file is enough that the list of the archive does not fit any more (scankeep.back)."""
    import scankeep  # here: it loads most of the editor, and packaging/optiscan_app.py asks this module before that
    return scankeep.archive_of(folder) is not None


ARCHIVE = "This is the archive of a roll, which stays as it is: to work on that roll, bring it back with “Open archived roll…” on the Rolls page."
STRIP_OF_ONE = "Use “Open archived roll…” on the Rolls page. This strip lies in an archive, which stays as it is."  # what to do comes first: the bar at the top is narrow


def refused(folder: Path, why: str = ARCHIVE) -> None:
    """No for a folder that is not taken, however it was named; also for a strip that is to be opened, which would be worked on there."""
    if in_archive(folder):
        raise No(why)


def fits(folder: Path, current: Path) -> None:
    """No for a folder the person named that is no place: an archive, one strip, or one inside the scans folder in use."""
    refused(folder)
    if (folder / "pass.raw").exists():
        raise No("This is the folder of one strip. Choose the folder the strips are to lie in.")
    if folder != current and folder.is_relative_to(current):
        raise No("This folder lies inside the scans folder in use. Choose another.")


def this_computer(default: Path | None) -> Path:
    """The place on the disk of this computer: the one used last there, else the one the program starts with."""
    for e in list(_known):
        folder = Path(e["path"])
        if folder.is_relative_to(Path.home()) and folder.is_dir() and not in_archive(folder):
            return folder
    return default or Path.home() / "OptiScan"


def picked(folder: Path, current: Path) -> Path:
    """The place for a folder the person picked: itself when it is a scans folder or empty, else a folder of its own in it, so that
    strips never lie among other things. No for one that is no place (fits)."""
    folder = Path(folder)
    fits(folder, current)
    if folder == current or _entry(folder) or scanner.holds(folder) or not any(p.name.lower() not in ("desktop.ini", ".ds_store") for p in folder.iterdir()):
        return folder
    if any((p / "pass.raw").is_file() for p in folder.iterdir() if p.is_dir()):
        return folder
    return folder / INSIDE


# ---- what the page is told ----
def others(current: Path) -> list:
    """The places used beside the one in use: [{"path", "full", "there", "rolls": how many}]. One whose folder was removed from the
    disk of this computer is no place any more."""
    out = []
    for e in list(_known):
        folder = Path(e["path"])
        if folder == current or not e["used"]:
            continue
        there = scanner.holds(folder)
        if not there and folder.anchor == Path.home().anchor and os.path.isdir(folder.anchor) and scanner.WINDOWS:
            continue
        if there and in_archive(folder):  # taken before this was refused
            continue
        rolls = 0
        with contextlib.suppress(OSError):
            rolls = sum(1 for p in (folder / "rolls").glob("*.json")) if there else 0
        out.append({"path": folder_text(folder), "full": str(folder), "there": there, "rolls": rolls})
    return out


_sizes: dict = {}  # folder of a strip -> (when it changed, its bytes)


def _size(strip: Path) -> int:
    stamp = strip.stat().st_mtime_ns
    if _sizes.get(strip, (None,))[0] != stamp:
        total = 0
        for root, _, names in os.walk(strip):
            for name in names:
                with contextlib.suppress(OSError):
                    total += os.stat(os.path.join(root, name)).st_size
        _sizes[strip] = (stamp, total)
    return _sizes[strip][1]


def room(scans: Path) -> int | None:
    """For about how many more strips the disk has room, by the size of the last ones there; None when it cannot be asked."""
    try:
        disk = next(p for p in (scans, *scans.parents) if p.is_dir())
        free, sizes = shutil.disk_usage(disk).free, []
        for d in sorted(scans.iterdir(), reverse=True) if scans.is_dir() else []:
            if (d / "pass.raw").is_file() and jsonfile.read(d / "scan.json").get("dpi") != meter.PRESCAN_DPI:
                sizes.append(_size(d))
                if len(sizes) == MEASURED:
                    break
    except (OSError, StopIteration):
        return None
    return max(0, int((free - SPARE) // max(1e8, sum(sizes) / len(sizes) if sizes else STRIP)))


def about(current: Path, default: Path | None) -> dict:
    away = scanner.away(current)
    here = this_computer(default)
    return {"there": not away, "place": key(current), "room": None if away else room(current), "others": others(current),
            "here": folder_text(here) if away and here != current else None}


# ---- another place ----
def written(folder: Path) -> bool:
    """The place kept for the next start, where a text file names it. False when there is none, or it cannot be written."""
    if FILE is None:
        return False
    try:
        atomic.write(FILE, folder.as_posix().encode("utf-8") + b"\n")
        return True
    except OSError as e:
        print(f"the scans folder is not kept for the next start: {e}", file=sys.stderr, flush=True)
        return False
