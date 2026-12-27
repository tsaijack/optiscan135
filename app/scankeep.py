"""The scans of a roll in its archive: copied there, proved, and brought back (app/finish.py asks for both). Local addition (Film-scanner,
2026-12-27), not upstream; what lies where is in docs/archive-places.md.

    scans/<strip>/...            every file of the strip but those the program makes again (clearing.remakeable) and its earlier exports, which
                                 the archive has already
    scans/<preview>/...          the previews those strips need (clearing.needed_by)
    scans/rolls/<id>.json        the roll; editor.json and scanner-calibration.json beside it: `scans` is a scans folder of its own

A file is written under another name beside its place and gets its own name when it is whole, with the time of the source to 100 ns: the
repairs and the previews of a strip hang on the exact times of its passes. Then both files are read again from the disk itself and compared.
Nothing in the archive is written over: where a file with that name is another one, everything goes into "scans (2)", and what is the same there gets
a second name instead of a second copy. Nothing of the source is ever changed here."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic  # noqa: E402
import clearing  # noqa: E402  (app/clearing.py)
import exports  # noqa: E402  (app/exports.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import projects  # noqa: E402  (app/projects.py)
import rollfolder  # noqa: E402  (app/rollfolder.py)
import rolls  # noqa: E402  (app/rolls.py)
import scanner  # noqa: E402  (app/scanner.py)
from clearing import No  # noqa: E402

SCANS, DARKROOM, MANIFEST = "scans", "darkroom", "archive.json"
SETTINGS = ("scan.json", "cut.json", "edit.json", "film-line.json", "roll-start.json", "turns.json", "pass.json", "passes.json", "infrared.json", "drift.json", "dust-marks/marks.json")  # of a strip, into DARKROOM
COMING = ".from-archive-"  # a folder in the scans folder in which a roll is put together before its strips get their places
ROUNDS = 4
TMP = re.compile(r".+\.\d+-\d+\.tmp")  # as atomic names a file that is being written
# of a strip: kept for speed, and made anew whenever it does not fit: a change there is none of the person's. Not the pictures of its frames, meta-* and preview-*: `files_of` gives them
# only where they would not come out the same again (clearing.remakeable), as in a strip whose preview is gone
LOOSE = re.compile(r"app-cache/(?!auto-crop|meta-|preview-).*|dust-marks/infrared-\d+\.(json|jpg|npz)")
GONE = (2, 3, 21, 53, 55, 59, 64, 67, 121, 433, 483, 1005, 1006, 1117, 1167)  # winerror: the disk or the share is not there any more
_nothing = lambda *a, **k: None  # noqa: E731


class Changed(Exception):
    """A file of the source is not what it was when it was looked at."""


def stamp(path: Path) -> tuple:
    s = os.stat(path)
    return s.st_size, s.st_mtime_ns


def keeps_times(folder: Path) -> bool:
    """Whether a file there keeps its time to 100 ns, tried with one of our own: exFAT and FAT do not."""
    probe = folder / f"times.{os.getpid()}-0.tmp"
    try:
        for ns in (1_798_305_273_123_456_700, 1_798_305_274_999_999_900):
            probe.write_bytes(b"x")
            os.utime(probe, ns=(ns, ns))
            if probe.stat().st_mtime_ns != ns:
                return False
        return True
    finally:
        with contextlib.suppress(OSError):
            probe.unlink(missing_ok=True)


def nearest(folder: Path) -> Path:
    """`folder`, or the first above it that is there; OSError when not even its disk is."""
    for p in (folder, *folder.parents):
        if p.is_dir():
            return p
    raise FileNotFoundError(2, "the disk is not there", str(folder))


# ---- what goes along ----
def files_of(folder: Path) -> dict:
    """{path from the scans folder: the file} of a strip or a preview: all of it but what is made again and what lies in export/."""
    link = clearing.link_in(folder)
    if link:
        raise No(f"The folder {folder.name} holds a link ({link}) to another place. The scans are where they were.")
    again, out = {p for part in clearing.remakeable(folder).values() for p in part}, {}

    def unread(e):  # a folder that cannot be listed is no empty one
        raise e
    for at, folders, names in os.walk(folder, onerror=unread):
        if Path(at) == folder and "export" in folders:
            folders.remove("export")
        out.update({p.relative_to(folder.parent).as_posix(): p for p in (Path(at, n) for n in names) if p not in again and not TMP.fullmatch(p.name)})
    if f"{folder.name}/pass.raw" not in out:
        raise FileNotFoundError(2, "there is no pass.raw any more", str(folder))
    return dict(sorted(out.items()))


def previews_for(scans: Path, folders: list) -> tuple[list, list, list]:
    """(the folders of the previews that `folders` need, the names of those that are missing, the strips of which nobody can say)."""
    needs = clearing.needed_by(scans)
    have, want, missing = [f.name for f in folders], [], []
    todo = list(have)
    while todo:
        name = todo.pop(0)
        for of in sorted(n for n, by in needs.items() if n is not None and name in by):
            if of in have or of in want or of in missing:
                continue
            if scanner.plain_name(of) and (scans / of / "pass.raw").is_file():
                want.append(of)
                todo.append(of)
            else:
                missing.append(of)
    return [scans / n for n in want], missing, [n for n in needs.get(None, []) if n in have]


def roll_file(roll: dict, folder: Path) -> bytes:
    """The file of the roll as it lies in the archive: without its place among the rolls of the page, which says nothing there."""
    kept = {k: v for k, v in roll.items() if k != "order"}
    return json.dumps({**kept, "archived": {"folder": str(folder)}, "version": rolls.VERSION}, indent=1).encode()


def loose(rel: str) -> bool:
    """Whether the file may be another one than in the source: see LOOSE. The choices of the editor count as such, they are of no strip."""
    first, _, rest = rel.partition("/")
    return first in (scanner.PREFS_FILE, scanner.CALIBRATION_FILE) or bool(LOOSE.fullmatch(rest))


def stamps(folders: list) -> dict:
    """How every file of `folders` that is of the scan or of the person is now: another dict after any change, also a file more or fewer."""
    return {rel: stamp(p) for folder in folders for rel, p in files_of(folder).items() if not loose(rel)}


# ---- into the archive ----
class Copy:
    """What `wanted()` gives ({path: a file, or bytes}) into `<top>/<base>`, or "<base> (2)"... `go_on(bytes)` hears of every piece and may raise.
    `write` gives (the folder, {path: {"bytes", "sha256", "mtime_ns"}}) when every file there was read again and is that of the source."""

    def __init__(self, top: Path, base: str, wanted, go_on=_nothing):
        self.top, self.base, self.wanted, self.go_on = top, base, wanted, go_on
        self.sound: dict = {}  # file of the archive -> (its stamp, its checksum), proved by this very run
        self.bad: set = set()  # files that were there and are not what they pass for
        self.mine: set = set()  # files this run wrote
        self.stamps: dict = {}  # {path: size and time} of the source files that were copied, but the loose ones
        self.before: dict = {}  # file of the source -> its stamp when this round began
        self.known: dict = {}  # file of the source -> (its stamp, its checksum)

    def folder(self, k: int) -> Path:
        return self.top / (self.base if k == 1 else f"{self.base} ({k})")

    def _there(self) -> list:
        """The folders there are, in order."""
        out = []
        while os.path.lexists(self.folder(len(out) + 1)):
            out.append(self.folder(len(out) + 1))
        return out

    @staticmethod
    def _like(path: Path, value) -> bool:
        """Whether the file `path` passes for `value`: by size and time, or by what is in it."""
        try:
            return path.is_file() and (path.read_bytes() == value if isinstance(value, bytes) else stamp(path) == stamp(value))
        except OSError:
            return False

    def fits(self, folder: Path, wanted: dict) -> bool:
        """Whether `folder` can hold `wanted`: no file there is another one, and none more lies in the folders of the strips."""
        for rel, value in wanted.items():
            path = folder / rel
            if path in self.bad or os.path.lexists(path) and not (path.is_file() if loose(rel) else self._like(path, value)):
                return False
        tops = {rel.split("/")[0] for rel in wanted if "/" in rel}
        more = (p.relative_to(folder).as_posix() for t in tops for p in (folder / t).rglob("*") if p.is_file())
        return all(rel in wanted or loose(rel) or TMP.fullmatch(rel) for rel in more)

    def place(self, wanted: dict) -> Path:
        there = self._there()
        return next((f for f in there if self.fits(f, wanted)), self.folder(len(there) + 1))

    def missing(self) -> int:
        """The bytes that are still to be written, for the room on the disk."""
        wanted = self.wanted()
        folder, out = self.place(wanted), 0
        for rel, value in wanted.items():
            size = len(value) if isinstance(value, bytes) else os.stat(value).st_size
            if not (folder / rel).is_file() and self._twin(folder, rel, value) is None:
                out += size
        return out

    def _twin(self, folder: Path, rel: str, value) -> Path | None:
        """The same file in an earlier folder: it can have a second name here."""
        return None if isinstance(value, bytes) else next((f / rel for f in reversed(self._there()) if f != folder and f / rel not in self.bad and self._like(f / rel, value)), None)

    def write(self) -> tuple[Path, dict]:
        for _ in range(ROUNDS):
            wanted = self.wanted()
            before = {rel: None if isinstance(v, bytes) else stamp(v) for rel, v in wanted.items()}
            self.before = {v: before[rel] for rel, v in wanted.items() if isinstance(v, Path)}
            try:
                done = self._round(wanted)
                now = self.wanted()
                self.stamps = {rel: v for rel, v in before.items() if v is not None and not loose(rel)}
                if {rel: v for rel, v in before.items() if not loose(rel)} == {rel: None if isinstance(v, bytes) else stamp(v) for rel, v in now.items() if not loose(rel)} \
                        and all(now[rel] == v for rel, v in wanted.items() if isinstance(v, bytes) and not loose(rel)):
                    return done
            except (Changed, FileNotFoundError):  # a file that went meanwhile: looked at anew, but not when it is the disk that went
                if not self.top.is_dir():
                    raise
            self._withdraw()
        raise No("The scans are being changed meanwhile. Try again when nobody works on them. The scans are where they were.")

    def _withdraw(self) -> None:
        """What this run wrote and does not fit any more is taken away again; what was there before is never touched."""
        wanted = self.wanted()
        for path in list(self.mine):
            folder = next((f for f in self._there() if f in path.parents), None)
            if folder is None:
                continue
            rel = path.relative_to(folder).as_posix()
            if rel not in wanted or not (loose(rel) or self._like(path, wanted[rel])):
                atomic.remove(path, missing_ok=True)
                self.mine.discard(path)

    def _round(self, wanted: dict) -> tuple[Path, dict]:
        while True:
            folder, out = self.place(wanted), {}
            for rel, value in wanted.items():
                path = folder / rel
                if os.path.lexists(path):
                    about = self._proved(path, None if loose(rel) else value)
                    if about is None:  # it was there, and is not what it passed for: it stays, and all goes into another folder
                        self.bad.add(path)
                        break
                else:
                    about = self._put(folder, rel, value)
                out[rel] = about
            else:
                self._times(folder, wanted)
                return folder, out

    def _proved(self, path: Path, value) -> dict | None:
        """The entry of the file `path` when it is `value`, each read from the disk; `value` None: whatever it is. None: it is not."""
        at = stamp(path)
        if self.sound.get(path, (None,))[0] != at:
            if isinstance(value, Path):  # both at once: they mostly lie on two disks
                with ThreadPoolExecutor(1) as side:
                    want = side.submit(self._source, value)
                    try:
                        found = rollfolder.digest(path, self.go_on)
                    finally:
                        want.exception()
                    want = want.result()
            else:
                found = rollfolder.digest(path, self.go_on)
                want = found if value is None else hashlib.sha256(value).hexdigest()
            if found != want:
                if isinstance(value, Path) and self.known[value][0] != self.before.get(value):  # the source is another one by now
                    raise Changed()
                return None
            self.sound[path] = at, found
        return {"bytes": at[0], "sha256": self.sound[path][1], "mtime_ns": at[1]}

    def _source(self, path: Path) -> str:
        at = stamp(path)
        if self.known.get(path, (None,))[0] != at:
            try:
                self.known[path] = at, rollfolder.digest(path)
            except OSError:
                if stamp(path) != at:  # another file took its place while it was read
                    raise Changed() from None
                raise
        if stamp(path) != at:
            raise Changed()
        return self.known[path][1]

    def _put(self, folder: Path, rel: str, value) -> dict:
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        for p in path.parent.glob(f"{path.name}.*.tmp"):  # of a run that was cut off
            if TMP.fullmatch(p.name):
                atomic.remove(p, missing_ok=True, seconds=0)
        twin = self._twin(folder, rel, value)
        if twin is not None:
            about = self._proved(twin, value)
            if about is not None:
                with contextlib.suppress(OSError):  # a disk that knows no second names: copied
                    os.link(twin, path)
                    self.mine.add(path)
                    self.sound[path] = self.sound[twin]
                    return about
            else:
                self.bad.add(twin)
        write(value, path, self.go_on)
        self.mine.add(path)
        rollfolder.settled(path)
        about = self._proved(path, value)
        if about is None:
            raise No(f"The copy of {path.name} in the archive is not like it. The scans are where they were.")
        return about

    @staticmethod
    def _times(folder: Path, wanted: dict) -> None:
        """The folders get the times of those they come from, where a disk keeps them: only the age of a preview goes by them."""
        for rel, value in wanted.items():
            if isinstance(value, Path) and "/" in rel:
                for to, of in zip((folder / rel).parents, value.parents):
                    if to == folder:
                        break
                    with contextlib.suppress(OSError):
                        s = of.stat()
                        os.utime(to, ns=(s.st_atime_ns, s.st_mtime_ns))


def write(value, path: Path, go_on=_nothing, mtime_ns: int | None = None) -> str:
    """`value` (a file or bytes) as the new file `path`, whole or not at all, with the time of the file (or `mtime_ns`); the checksum of what was
    read of it. `Changed` when the file is another one after it than before."""
    tmp, h = atomic._beside(path), hashlib.sha256()
    try:
        was = None if isinstance(value, bytes) else os.stat(value)
        with open(tmp, "xb") as to:
            if was is None:
                h.update(value)
                to.write(value)
            else:
                with open(value, "rb") as of:
                    while piece := of.read(rollfolder.CHUNK):
                        go_on(len(piece))
                        h.update(piece)
                        to.write(piece)
            to.flush()
            os.fsync(to.fileno())
        if was is not None:
            if stamp(value) != (was.st_size, was.st_mtime_ns) or tmp.stat().st_size != was.st_size:
                raise Changed()
            ns = was.st_mtime_ns if mtime_ns is None else mtime_ns
            os.utime(tmp, ns=(was.st_atime_ns, ns))
            if tmp.stat().st_mtime_ns != ns:
                raise No(TIMES.format(path.anchor or path.parent))
        if os.path.lexists(path):
            raise FileExistsError(17, "a file with this name came meanwhile", str(path))
        atomic.patiently(lambda: os.rename(tmp, path))
        return h.hexdigest()
    except BaseException:
        with contextlib.suppress(OSError):
            atomic.remove(tmp, missing_ok=True, seconds=0)
        raise


TIMES = ("The disk {} does not keep the exact times of files (exFAT does not), and the repairs hang on them. The scans cannot be kept there: take a disk with NTFS, or archive without "
         "the original scans. The scans are where they were.")


# ---- the list of what is in the archive ----
def _lists(folder: Path) -> dict:
    """{which: the file} of the lists in the archive, the last one the newest."""
    found = ((re.fullmatch(r"archive(?:-v(\d{1,6}))?\.json", p.name), p) for p in folder.glob("archive*.json"))
    return dict(sorted((int(m[1] or 1), p) for m, p in found if m))


def archive_of(folder: Path) -> Path | None:
    """The archive that `folder` is or lies in; None when it is in none. By what is there, without opening the list: one that cannot be read is one too."""
    for f in dict.fromkeys(at for p in (Path(folder), Path(folder).resolve()) for at in (p, *p.parents)):
        try:
            if (f / DARKROOM).is_dir() and _lists(f):
                return f
        except OSError:  # that folder cannot be looked into
            continue
    return None


def listed(folder: Path) -> list:
    """What they say, the newest first: [(its path, what it says)]. A damaged one counts as none. One that cannot be read now raises OSError: the one before it
    says how the roll was at an earlier time."""
    return [(p, doc) for p in reversed(_lists(folder).values()) if (doc := jsonfile.look(p))]


def note(folder: Path, doc: dict, made: str) -> Path:
    """The list `doc` into the archive: the newest there when it says the same, but for its time, else a new one."""
    there = listed(folder)
    if there and {k: v for k, v in there[0][1].items() if k != "made"} == json.loads(json.dumps(doc)):
        return there[0][0]
    k = max(_lists(folder), default=0) + 1
    path = folder / (MANIFEST if k == 1 else f"archive-v{k}.json")
    atomic.write(path, json.dumps({"made": made, **doc}, indent=1))
    return path


def _of(folder: Path) -> dict:
    """{"folder": where the scans of the archive lie, "strips", "previews", "files": {path: entry}, "roll", "made"}, looked at closely: the file may
    come from anywhere. `No` when there are none."""
    docs = listed(folder)
    if not docs:
        raise No(f"There is no archive of a roll in {folder} (no {MANIFEST}).", 404)
    doc = next((d for _, d in docs if isinstance(d.get("scans"), dict)), None)
    if doc is None:
        raise No("This roll was archived without its scans: there is nothing to open. Its pictures and negatives are ordinary files.", 409)
    bad = No(f"The list of this archive ({MANIFEST}) cannot be understood. Nothing was changed.")
    of, roll = doc["scans"], doc.get("roll")
    names = lambda key: of[key] if isinstance(of.get(key), list) and all(scanner.plain_name(n) and not n.startswith(".") for n in of[key]) else None  # noqa: E731
    strips, previews, files = names("strips"), names("previews"), of.get("files")
    if not strips or previews is None or not scanner.plain_name(of.get("folder")) or not isinstance(roll, dict) or not isinstance(files, dict) or not isinstance(roll.get("name"), str):
        raise bad
    good = {}
    for rel, f in files.items():
        parts = PurePosixPath(rel).parts
        if not isinstance(f, dict) or not all(type(f.get(k)) is int and f[k] >= 0 for k in ("bytes", "mtime_ns")) or not re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256"))):
            raise bad
        if parts[:1] and parts[0] in (*strips, *previews):
            if len(parts) < 2 or "/".join(parts) != rel or not all(scanner.plain_name(p) and not re.search(r'[\\:*?"<>|]', p) for p in parts):
                raise bad
            good[rel] = f
    if not all(f"{n}/pass.raw" in good for n in (*strips, *previews)):
        raise bad
    return {"folder": folder / of["folder"], "strips": strips, "previews": previews, "files": good, "roll": roll, "made": str(doc.get("made") or "")}


def found(place: Path, scans: Path) -> list:
    """The archives in the folder `place` that hold scans, for the page: [{"folder", "name", "made", "strips", "bytes", "here": it is in the scans folder, as `back` has it}]."""
    out, rolled = [], rolls.listed(scans)
    try:
        inside = sorted(p for p in place.iterdir() if p.is_dir() and any(p.glob("archive*.json")))
    except OSError:
        return out
    for folder in inside:
        try:
            a = _of(folder)
        except (No, OSError):
            continue
        out.append({"folder": str(folder), "name": str(a["roll"]["name"]), "made": a["made"], "strips": len(a["strips"]), "bytes": sum(f["bytes"] for f in a["files"].values()),
                    "here": _here(scans, a, rolled)})
    return sorted(out, key=lambda a: a["made"], reverse=True)


# ---- and back ----
def every_roll(scans: Path) -> list:
    """rolls.listed, but OSError when the file of a roll cannot be read now: whoever asks here takes a strip that no roll names for one that is in none."""
    with rolls._changing:
        for path in (scans / rolls.FOLDER).glob("*.json"):
            jsonfile.look(path)
        return rolls.listed(scans)


def _in_rolls(a: dict, every: list) -> dict:
    """{strip of the archive: the roll it is in now}."""
    return {n: r for r in every for n in r["strips"] if n in a["strips"]}


def _here(scans: Path, a: dict, every: list) -> bool:
    """Whether there is nothing to bring back: every strip is there and in a roll. The page locks its button by it, and `back` refuses by it."""
    return set(_in_rolls(a, every)) == set(a["strips"]) and all((scans / n / "pass.raw").is_file() for n in a["strips"])


def _of_another(a: dict, every: list) -> None:
    """`No` when a strip of the archive is in another roll by now: the person put it there, and it is not taken out without a word."""
    for n, r in _in_rolls(a, every).items():
        if r["id"] != a["roll"].get("id"):
            raise No(f"The strip {n} is in the roll {r['name']} now. Take it out of that roll first (by the menu of the strip), then open the archive again.")


def _same(scans: Path, name: str, files: dict, go_on) -> bool:
    """Whether the strip `name` in the scans folder is the one of the archive, to the byte."""
    folder = scans / name
    if clearing.link_in(folder):
        return False
    mine = {rel: f for rel, f in files.items() if rel.startswith(f"{name}/") and not loose(rel)}
    try:
        here = stamps([folder])
        return set(here) == set(mine) and all(here[rel] == (f["bytes"], f["mtime_ns"]) for rel, f in mine.items()) and all(rollfolder.digest(scans / rel, go_on) == f["sha256"] for rel, f in mine.items())
    except OSError:
        return False


def _same_pass(scans: Path, name: str, files: dict, go_on) -> bool:
    """Whether it is at least the same picture of the film: a preview that was worked on since is taken, and the page says so."""
    f = files[f"{name}/pass.raw"]
    try:
        return stamp(scans / name / "pass.raw") == (f["bytes"], f["mtime_ns"]) and rollfolder.digest(scans / name / "pass.raw", go_on) == f["sha256"]
    except OSError:
        return False


def back(folder: Path, scans: Path, room, go_on=_nothing, about=_nothing) -> dict:
    """The roll in the archive `folder` into the scans folder again, as it was: {"roll": its id, "strips", "name", "changed": previews that stayed there and were
    worked on since}. The archive is only read.
    Everything is put together in a folder of its own and proved by the list of the archive before the first strip gets its place, and nothing that is in the
    scans folder is written over. `room(bytes)` raises when they do not fit; `about(bytes)` hears how much there is to do."""
    a, scans = _of(folder), scans.resolve()
    held = [scans / n for n in (*a["previews"], *a["strips"])]
    exports.AT_WORK.extend(held)  # nobody deletes or clears those that are there, or that come: a preview lies there for minutes with nothing that needs it
    try:
        return _back(folder, a, scans, room, go_on, about)
    finally:
        for at in held:
            exports.AT_WORK.remove(at)


def _back(folder: Path, a: dict, scans: Path, room, go_on, about) -> dict:
    every = every_roll(scans)
    if _here(scans, a, every):
        others = sorted({r["name"] for r in _in_rolls(a, every).values() if r["id"] != a["roll"].get("id")})
        raise No(f"{a['roll']['name']} is in the scans folder already" + (f": its strips are in the roll {', '.join(others)}." if others else "."))
    try:
        _of_another(a, every)
    except No as e:
        raise No(f"{e} Nothing was changed.") from None
    here = [n for n in (*a["previews"], *a["strips"]) if os.path.lexists(scans / n)]
    about(sum(f["bytes"] for rel, f in a["files"].items() if rel.split("/")[0] in here and not loose(rel)))
    changed = [n for n in here if not _same(scans, n, a["files"], go_on)]
    for name in changed:
        if name in a["strips"]:
            raise No(f"The strip {name} is in the scans folder already and is not as it was archived. Nothing was changed.")
        if not _same_pass(scans, name, a["files"], go_on):
            raise No(f"The preview {name} is in the scans folder already and is another one than in the archive. Nothing was changed.")
    new = {rel: f for rel, f in a["files"].items() if rel.split("/")[0] not in here}
    size = sum(f["bytes"] for f in new.values())
    if new and not keeps_times(scans):
        raise No(TIMES.format(scans.anchor))
    room(size)
    about(2 * size)
    coming = scans / f"{COMING}{a['strips'][0]}"
    placed = []
    try:
        for rel, f in new.items():
            src, path = a["folder"] / rel, coming / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if not (path.is_file() and stamp(path) == (f["bytes"], f["mtime_ns"])):  # else of a run that was cut off
                atomic.remove(path, missing_ok=True)
                try:
                    got = write(src, path, go_on, f["mtime_ns"])
                except FileNotFoundError:
                    raise No(f"{rel} is missing in the archive. Nothing was changed.") from None
                except Changed:
                    raise No(f"{rel} is being changed in the archive. Nothing was changed.") from None
                if got != f["sha256"]:
                    raise No(f"{rel} in the archive is not as it was written. Nothing was changed.")
                rollfolder.settled(path)
            if rollfolder.digest(path, go_on) != f["sha256"] or path.stat().st_size != f["bytes"]:
                raise No(f"The copy of {rel} is not like it. Nothing was changed.")
        Copy._times(coming, {rel: a["folder"] / rel for rel in new})
        go_on(0)
        went = _missing(scans, here)  # what was there when all this began, minutes ago
        if went:
            raise No(f"{went} went out of the scans folder meanwhile. Nothing was changed. Open the archive again: it is brought back too.")
        for name in (*a["previews"], *a["strips"]):  # a strip never stands there without its preview
            if name not in here:
                if os.path.lexists(scans / name):
                    raise No(f"{name} came into the scans folder meanwhile. It was left alone.")
                atomic.patiently(lambda: os.rename(coming / name, scans / name))
                placed.append(name)
        went = _missing(scans, (*a["previews"], *a["strips"]))
        if went:
            raise No(f"{went} went out of the scans folder meanwhile.")
        roll, name = _rolled(scans, a, folder)
        return {"roll": roll, "strips": a["strips"], "name": name, "changed": changed}
    except BaseException as e:
        if placed and isinstance(e, (No, OSError)):
            if all(rel.split("/")[0] in placed for rel in new):
                raise No(f"The scans are in the scans folder again, whole, but not yet as a roll: {e} Open the archive again after it: what is there is taken as it is.") from None
            raise No(f"{len(placed)} of {len(new and {rel.split('/')[0] for rel in new})} folders are in the scans folder again, whole; the rest is not: {e} Open it again from the archive: what is there is taken as it is.") from None
        raise
    finally:
        _tidy(coming, a["files"])


def _missing(scans: Path, names) -> str | None:
    """The first of these scans that is not there."""
    return next((n for n in names if not (scans / n / "pass.raw").is_file()), None)


def _rolled(scans: Path, a: dict, folder: Path) -> tuple[str, str]:
    """The roll itself, with a word that it comes from an archive: (its id, its name). When it is there still, since only a part of its strips had gone, they come
    into it, and its name and its notes stay as they are now."""
    with rolls._changing:
        every, wanted = every_roll(scans), str(a["roll"].get("id"))
        _of_another(a, every)  # once more: minutes have gone by
        named = {n for r in every if r["id"] != wanted for n in r["strips"]}  # a preview may be in another roll: it stays there
        there = a["roll"].get("strips") if isinstance(a["roll"].get("strips"), list) else []
        mine = [n for n in there if n in a["strips"] or n in a["previews"] and n not in named]
        mine += [n for n in a["strips"] if n not in mine]
        came = {"archived": {"folder": str(folder), "made": a["made"]}}
        own = next((r for r in every if r["id"] == wanted), None)
        if own is not None:
            rolls._write(scans, own, strips=[*mine, *(n for n in own["strips"] if n not in mine)], **came)
            return own["id"], own["name"]
        taken = {r["id"] for r in every}
        ids = (wanted if rolls.ID.fullmatch(wanted) else "archived", *(f"archived-{k}" for k in range(2, 10 ** 6)))
        roll = next(i for i in ids if i not in taken and not (scans / rolls.FOLDER / f"{i}.json").exists())
        order = max([len(every), *(int(r["order"]) + 1 for r in every if isinstance(r["order"], (int, float)))])
        rolls._write(scans, {**a["roll"], "id": roll, "strips": mine, "order": order, **came})
        return roll, a["roll"]["name"]


def _tidy(coming: Path, files: dict) -> None:
    """The folder a roll was put together in goes, with the copies in it that were not needed. Nothing else is in it, and nothing else is removed. Never an
    error: the strips are in their places by then, or were never to be."""
    if not os.path.isdir(coming):
        return
    left = [coming / rel for rel in files]
    with contextlib.suppress(OSError):
        left += [p for p in coming.rglob("*.tmp") if TMP.fullmatch(p.name)]
    for p in left:
        with contextlib.suppress(OSError):
            atomic.remove(p, missing_ok=True, seconds=1)
    for at, _, names in os.walk(coming, topdown=False):
        with contextlib.suppress(OSError):
            os.rmdir(at)


def why(e: OSError, *places) -> str:
    """The words for an error of a disk."""
    if e.errno == 28 or getattr(e, "winerror", None) in (39, 112):
        return "The disk is full"
    for place in filter(None, places):
        with contextlib.suppress(OSError):
            nearest(Path(place))
            if Path(place).exists():
                continue
        return f"The folder {place} is not there any more: was its disk taken away?"
    return "The disk is not there any more" if getattr(e, "winerror", None) in GONE[2:] else str(e.strerror or e)


def sentence(e: OSError, *places) -> str:
    """`why` with its full stop, unless it asks something."""
    text = why(e, *places)
    return text if text.endswith(("?", ".")) else f"{text}."
