"""Where the exported frames of a roll go, what they are called, and what is remembered of each file. Local addition (Film-scanner,
2026-12-24), not upstream: server.py asks `Files.of` for the export of a strip that is in a roll, finish.py makes the parcel here.

    <top>/<name of the roll>/jpeg/20261223-233244-frame-5.jpg        <top>: a folder beside the scans folder, or the one the person chose

The folder: outside the scans folder, so that a scan thrown away takes no picture with it. It is made for one roll: one that is there
already is never taken for another roll, which gets "Holiday (2)". It stays the roll's when that gets another name (the file of the roll
names its "folders"), so nothing has to be moved and nothing is in two places.

The names: the strip and the number of the frame on it, which stay the same whatever becomes of the roll. The number in the roll can be
put in front ("05_..."), for a program that sorts by name; the strip and its own number stay in the name then too, so a file never
passes for another frame when the strips were put in another order. All formats of one export get the same name. A name
that is taken gets "-v2", as upstream does it.

The archive of a roll (finish.py) has a place of its own when the person chose one (`ARCHIVE`), with a folder for each roll in the same way; else it
is in the folder of the exports.

What is remembered: exports.json in the folder of the scan, for the strips of a roll: each file with its frame, what it was made of
(`key`), its size and its checksum. So it can be said later which frames were changed after they were exported."""

from __future__ import annotations

import ctypes
import hashlib
import json
import mmap
import os
import re
import sys
import threading
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic  # noqa: E402
import dust  # noqa: E402  (app/dust.py)
import exports  # noqa: E402  (app/exports.py)
import framelist  # noqa: E402  (app/framelist.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import mouldwork  # noqa: E402  (app/mouldwork.py)
import rolls  # noqa: E402  (app/rolls.py)
import scanner  # noqa: E402  (app/scanner.py)
from clearing import RECORD, No, record  # noqa: E402

PREF = "roll-exports"  # editor.json: {"folder": the place chosen (none: beside the scans), "numbers": "strip" or "roll"}
ARCHIVE = "roll-archive"  # editor.json: {"folder": where the archives of the rolls go (none: with the exports)}
NUMBERS = "strip"  # the names to begin with: "strip", or "roll" for the number in the roll in front
NAME_MOST = 60
PICTURES = ("jpeg", "tiff", "tiff-prophoto", "instagram")  # a finished picture; a DNG is the negative
_writing = threading.Lock()


# ---- a name, a place ----
def folder_name(name: str) -> str:
    """The name of a roll as Windows takes it for a folder."""
    text = " ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).split())[:NAME_MOST].rstrip(". ")
    if re.fullmatch(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?", text, re.I):
        text = f"Roll {text}"
    return text or "Roll"


def within(path: Path, folder: Path) -> bool:
    """Whether `path` lies in `folder` or is it, however it is written: links and junctions followed, and another letter or a share
    that leads to the same place known by the folder itself. Neither has to be there."""
    path, folder = Path(os.path.realpath(path)), Path(os.path.realpath(folder))
    if path == folder or folder in path.parents:
        return True
    try:
        at = folder.stat()
    except OSError:
        return False
    for p in (path, *path.parents):
        try:
            if at.st_ino and os.path.samestat(p.stat(), at):
                return True
        except OSError:
            continue
    return False


CLOUDS = re.compile(r"(OneDrive|Dropbox|Google ?Drive|My Drive|iCloud ?Drive|Nextcloud|pCloud ?Drive)\b.*", re.I)


def cloud(path: Path) -> str | None:
    """The service that copies what lies at `path` to the internet, as far as its folder says so; None."""
    for at in (Path(path), Path(os.path.realpath(path))):
        for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            root = os.environ.get(name)
            if root and (at == Path(root) or Path(root) in at.parents):
                return "OneDrive"
        for part in at.parts:
            m = CLOUDS.fullmatch(part)
            if m:
                return "Google Drive" if m[1].lower() == "my drive" else m[1]
    return None


def usual(scans: Path) -> Path:
    """The place nobody chose: beside the scans folder; in the person's own folder when the one beside is copied to a cloud, or there is none."""
    name = f"{scans.name or 'OptiScan'} exports"
    beside = [p for p in (scans.parent, Path.home()) if not within(p, scans)]
    return next((p for p in beside if not cloud(p)), beside[0] if beside else Path.home()) / name


def chosen(scans: Path) -> dict:
    """OSError when what the person chose cannot be read now (jsonfile.look): the files would go to another place, without a word."""
    kept = jsonfile.look(scans / scanner.PREFS_FILE).get(PREF)
    kept = kept if isinstance(kept, dict) else {}
    folder = kept.get("folder")
    return {"folder": Path(folder) if isinstance(folder, str) and folder and Path(folder).is_absolute() else None,
            "numbers": kept["numbers"] if kept.get("numbers") in ("strip", "roll") else NUMBERS}


def archive_place(scans: Path) -> Path | None:
    """The folder the person chose for the archives; None: they go where the exports go. OSError as in `chosen`."""
    kept = jsonfile.look(scans / scanner.PREFS_FILE).get(ARCHIVE)
    folder = kept.get("folder") if isinstance(kept, dict) else None
    return Path(folder) if isinstance(folder, str) and folder and Path(folder).is_absolute() else None


def targets(scans: Path) -> list:
    """The folders the person chose for single formats in the Export window. OSError when that cannot be read now: one may lie in a strip that is to go."""
    kept = jsonfile.look(scans / scanner.PREFS_FILE).get("export")
    of = kept.get("targets") if isinstance(kept, dict) else None
    return [Path(t["folder"]) for t in of if isinstance(t, dict) and isinstance(t.get("folder"), str) and t["folder"]] if isinstance(of, list) else []


def may_be(folder: Path, scans: Path) -> None:
    """`No` when the exports of a roll cannot go to `folder`."""
    if not folder.is_absolute() or not folder.is_dir():
        raise No(f"The folder for the rolls is not there: {folder}. Connect its disk, or choose another.", 400)
    if within(folder, scans):
        raise No("This folder lies in the scans folder, and the pictures would go when the scans go. Choose one outside it.", 400)


def folder_for(scans: Path, roll: str, make: bool = False, archive: bool = False) -> Path:
    """The folder of the roll with the id `roll`; `make`: it is there afterwards, and the roll remembers it. Without, only looked up.
    `archive`: that of its archive, which is the same one when no other place was chosen for the archives."""
    with rolls._changing:
        every = rolls.listed(scans)
        r, top = rolls._roll(every, roll), archive and archive_place(scans) or chosen(scans)["folder"]
        if top is not None:
            may_be(top, scans)
        else:
            top = usual(scans)
        named = lambda r: [Path(p) for p in r.get("folders") or [] if isinstance(p, str)] if isinstance(r.get("folders"), list) else []  # noqa: E731
        taken = {p for other in every if other is not r for p in named(other)}
        mine = next((p for p in reversed(named(r)) if p.parent == top and p not in taken), None)
        base, k = folder_name(r["name"]), 1
        while mine is None:
            path = top / (base if k == 1 else f"{base} ({k})")
            k += 1
            if path in taken or os.path.lexists(path):
                continue
            if make:
                try:
                    path.mkdir(parents=True)
                except FileExistsError:
                    continue
                rolls._write(scans, r, folders=[*map(str, named(r)), str(path)])
            mine = path
        if make:
            mine.mkdir(parents=True, exist_ok=True)
        return mine


def roll_of(scans: Path, strip: str) -> dict | None:
    return next((r for r in rolls.listed(scans) if strip in r["strips"]), None)


def number_of(roll: dict, strip: str, n: int, desk=None) -> int | None:
    """The number of frame `n` of `strip` in the roll, as the windows show it; None when a strip before it is not known yet."""
    before = 0
    for name in roll["strips"]:
        if name == strip:
            return before + n
        frames = framelist.about(name, desk.of(framelist.folder_of(name).resolve()) if desk else None)["frames"]
        if frames is None:
            return None
        before += len(frames)
    return None


def stem(strip: str, label, number: int | None) -> str:
    return f"{number:02d}_{strip}-frame-{label}" if number else f"{strip}-frame-{label}"


# ---- what a file was made of ----
def key(scan, n: int, s: dict | None = None, marks=None) -> str:
    """What the person sees of frame `n` depends on: its settings (`s`: as they were read for the file), its cut, its marks, the start
    of the colours and the lines of the pass (no colour noise taken out: the keys from before it stay true). As Scan.frame_key, without the code that develops: a newer program changes nobody's frames.
    `marks`: the record of the marks of the scan, when it is not the one the program works with (rollstate.Look)."""
    m = marks or dust.marks_of(scan)
    s = scan.look(scan.settings(n)) if s is None else s
    numbers = {k: v for k, v in scan.numbers_of(n).items() if k != "frames"}
    entry = m.entry(n)
    marks = [[m.get("kind"), m.get("r"), m.get("points")] for m in entry.get("marks") or []]
    way = [entry["infrared"].get("level"), entry["infrared"].get("grow")] if marks and isinstance(entry.get("infrared"), dict) else []
    way += mouldwork.way(m, n)  # [] with the switch off: the keys of before stay true
    gains = None if scan.gains is None else zlib.crc32(scan.gains.tobytes())
    what = [bool(scan.mirror), [int(v) for v in scan.windows[n - 1]], scan.dpi, scan.width, numbers, scan.numbers_of(n)["frames"][n - 1],
            {**scan.read_by(n, s), **({"colour_noise": s["colour_noise"]} if s.get("colour_noise") else {})}, scan._written(), gains, marks, way]
    return hashlib.sha1(json.dumps(what, sort_keys=True).encode()).hexdigest()[:16]


def there(folder: Path) -> list:
    """The files that were exported of a strip and are where they were put, with the size they had."""
    out = []
    for f in record(folder):
        try:
            if os.stat(f["path"]).st_size == f.get("bytes"):
                out.append({"n": None, "key": None, "format": None, **f})
        except OSError:
            continue
    return out


def repaired_since(scan, n: int, f: dict, marks=None) -> bool:
    """Whether the dust of frame `n` could not be repaired when the picture `f` was exported, and is repaired now."""
    return bool(f.get("unrepaired")) and (marks or dust.marks_of(scan)).kept_patch(n, scan.look(scan.settings(n))) is not None


def judged(scan, n: int, files: list, marks=None) -> dict:
    """Whether frame `n` is exported as it is now, of what is `there`: {"state": "exported", "changed" (since) or "none", "files": the pictures that say so, "key"}. For
    "Archive roll" and for the line of Export (rollstate.py)."""
    now = key(scan, n, marks=marks)
    mine = [f for f in files if f["format"] in PICTURES and (f["key"] == now or f["n"] == n)]
    good = [f for f in mine if f["key"] == now and not repaired_since(scan, n, f, marks)]
    return {"state": "exported" if good else "changed" if mine else "none", "files": good or mine, "key": now}


# ---- a file read from the disk ----
CHUNK = 8 << 20


def settled(path: Path) -> None:
    """What was written of the file is on the disk; nothing where that cannot be asked for."""
    try:
        with open(path, "r+b") as f:
            os.fsync(f.fileno())
    except OSError:  # open elsewhere, or not to be written: what there is of it is read
        pass


def from_disk(path: Path) -> bytes:
    """All of the file, read from the disk itself: not what Windows still holds of it in memory, which would be there also when
    the disk took it badly. In the plain way where that cannot be asked for."""
    settled(path)
    return b"".join(pieces(path))


def pieces(path: Path):
    """The same a piece at a time, for a file too large for the memory. OSError when it cannot be read to its end."""
    handle = _unbuffered(path) if sys.platform == "win32" else None
    if handle is None:
        with open(path, "rb") as f:
            while data := f.read(CHUNK):
                yield data
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    room, size, had = mmap.mmap(-1, CHUNK), 0, ctypes.c_uint32()  # begins at a page, as such a read wants it
    view = (ctypes.c_char * CHUNK).from_buffer(room)
    try:
        while True:
            if not kernel.ReadFile(handle, ctypes.addressof(view), CHUNK, ctypes.byref(had), None):
                if ctypes.get_last_error() == 38:  # ERROR_HANDLE_EOF
                    break
                raise ctypes.WinError(ctypes.get_last_error())
            size += had.value
            if had.value:
                yield room[:had.value]
            if had.value < CHUNK:
                break
    finally:
        kernel.CloseHandle(handle)
        del view
        room.close()
    if size < os.stat(path).st_size:
        raise OSError(f"{path.name} was not read to its end")


def _unbuffered(path: Path):
    """The file opened for reading past the memory of Windows; None where that is not to be had."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    handle = kernel.CreateFileW(str(path), 0x80000000, 0x7, None, 3, 0x20000000 | 0x08000000, None)  # GENERIC_READ, shared, OPEN_EXISTING, NO_BUFFERING | SEQUENTIAL_SCAN
    return None if handle in (None, ctypes.c_void_p(-1).value) else handle


def digest(path: Path, go_on=lambda size: None) -> str:
    """The checksum of the file as it lies on the disk. `go_on` hears of every piece, and may raise."""
    h = hashlib.sha256()
    for piece in pieces(path):
        h.update(piece)
        go_on(len(piece))
    return h.hexdigest()


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---- what is remembered ----
def remember(folder: Path, entry: dict) -> None:
    """OSError when what is remembered already cannot be read now: it is not written over."""
    with _writing:
        files = [f for f in record(folder, jsonfile.kept) if f["path"] != entry["path"]] + [entry]
        atomic.write(folder / RECORD, json.dumps({"version": 1, "files": files}, indent=1))


class Files:
    """The files of one export of a strip in a roll: Exports.export_many asks `begin` for the names of a frame and tells `wrote` what
    is written. `folder`: of the roll; `stems`: {frame: its name} when that is decided already (finish.py)."""

    def __init__(self, scan, roll: dict, folder: Path, numbers: dict, stems: dict | None = None):
        self.scan, self.roll, self.folder, self.numbers, self.stems = scan, roll, folder, numbers, stems or {}
        self.made, self.at = [], {}

    @classmethod
    def of(cls, scan, targets: list, wanted: list, desk=None) -> "Files | None":
        """For the export of the frames `wanted` of `scan`: None when the strip is in no roll. Every target without a folder of its own is given that of the roll."""
        scans = scanner.SCANS.resolve()
        roll = roll_of(scans, scan.dir.name) if scan.dir.parent == scans else None
        if roll is None:
            return None
        by_roll = chosen(scans)["numbers"] == "roll"
        numbers = {n: number_of(roll, scan.dir.name, n, desk) for n in wanted} if by_roll else {}
        if by_roll and None in numbers.values():
            raise No("The frames cannot be numbered through the roll: a strip before this one was never opened. Open it once, or have the files named by strip.")
        free = [t for t in targets if t.get("into") is None]
        folder = folder_for(scans, roll["id"], make=True) if free else None
        for t in free:
            t.update(into=folder / exports.EXPORT_FOLDERS[t["format"]], of_roll=True)
        return cls(scan, roll, folder, numbers)

    def begin(self, n: int, s: dict, label, jobs: list, path: dict) -> None:
        """The names of the files of frame `n` in the roll's folder, put into `path`; what they are made of is taken now, with the settings `s`."""
        self.at = {"n": n, "label": label, "number": self.numbers.get(n), "key": key(self.scan, n, s)}
        mine = [j for j in jobs if j["options"].get("of_roll")]
        base, k = self.stems.get(n) or stem(self.scan.dir.name, label, self.numbers.get(n)), 1
        name = base
        while any(os.path.lexists(j["folder"] / f"{name}.{j['ext']}") for j in mine):
            k += 1
            name = f"{base}-v{k}"
        for j in mine:
            path[id(j)] = j["folder"] / f"{name}.{j['ext']}"

    def wrote(self, fmt: str, path: Path) -> None:
        why = next((e["why"] for e in self.scan.export_dust["unrepaired"] if isinstance(e, dict) and e["frame"] == self.at["label"]), None) if fmt != "dng" else None
        self.keep(fmt, path, **self.at, **({"unrepaired": why} if why else {}))

    def keep(self, fmt: str, path: Path, **about) -> dict:
        data = from_disk(path)
        entry = {"path": str(path.resolve()), "format": fmt, "roll": self.roll["id"], **about, "bytes": len(data), "sha256": checksum(data),
                 "made": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.made.append(entry)
        try:
            remember(self.scan.dir, entry)
        except OSError as e:  # the picture is written: it only counts as not exported later
            print(f"{path.name} is not remembered: {e}", file=sys.stderr, flush=True)
        return entry


# ---- for the page ----
def about(scans: Path, roll: str) -> dict:
    """Where the exports of the roll go, for the page: {"roll", "name", "folder", "top", "chosen", "numbers", "cloud", "problem"}."""
    r, want = rolls._roll(rolls.listed(scans), roll), chosen(scans)
    out = {"roll": r["id"], "name": r["name"], "chosen": want["folder"] is not None, "numbers": want["numbers"], "folder": None, "cloud": None, "problem": None}
    try:
        folder = folder_for(scans, roll)
    except No as e:
        return {**out, "problem": str(e)}
    return {**out, "folder": str(folder), "cloud": cloud(folder)}


def route(handler, method: str, parts: list, query: dict, scans: Path):
    """GET /api/rolls/exports?strip= or ?roll=: `about`, {"roll": null} for a strip in no roll. POST exports/choose {"path"} (none: the dialog; "for": "archive" for its words):
    {"path", "cloud"} of a folder the exports or the archives of rolls can go to, which the page keeps with its choices."""
    if method == "GET" and not parts:
        roll = query.get("roll") or (roll_of(scans, query.get("strip")) or {}).get("id")
        return handler.json(about(scans, roll) if roll else {"roll": None})
    if method == "POST" and parts == ["choose"]:
        import desktop
        body = handler.body()
        path = body.get("path")
        if not path:
            try:
                path = desktop.choose_folder("Folder for the archives of the rolls" if body.get("for") == "archive" else "Folder for the exported rolls")
            except desktop.NoDialog as e:
                raise No(str(e), 501) from None
            if path is None:
                return handler.json({"cancelled": True})
        may_be(Path(str(path)), scans)
        return handler.json({"path": str(path), "cloud": cloud(Path(str(path)))})
    return handler.json({"error": "not found"}, 404)
