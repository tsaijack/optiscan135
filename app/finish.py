""""Archive roll..." of the Rolls page: what of the roll is exported, its archive, called parcel here (app/parcel.py), made and read again, and only then, after
a question of its own, its scans into the Recycle Bin. Local addition (Film-scanner, 2026-12-24), not upstream; the page's part is
static/finish.js, the route is below /api/rolls (app/rolls.py). The pictures and the archive have a place each (rollfolder.folder_for), which may be
the same; the original scans go into the archive too when the person wants it (app/scankeep.py), and a roll archived so is opened again here (`back`).

Film cannot be scanned again for ever, so here everything has to hold before anything goes. The scans go only when this very program
has made the parcel or looked it through (`Finish.parcel`, which is kept in memory alone: after a start everything is looked at anew), and at
that moment, with nothing else at work on the strips and nothing able to begin:

- the roll is as it was archived, its name and its notes too; its strips are all there, none with a link in it, and nothing else needs them;
- every frame, also one left out, is as it was when the parcel was made (rollfolder.key);
- every file of the parcel, the scans in it too, is read again from the disk and is the one that was looked through (its checksum);
- every file of the strips, and of their previews when the scans were copied, has the size and the time it had then, and there is none more;
- every file of the parcel lies outside every folder that goes, links followed;
- no file of the strips is open in any program, and all the strips together fit into the Recycle Bin.

`No` for anything else: then nothing goes. The strips go one by one, since Windows takes one folder at a time. Should it refuse one after
others went, the rest stays, and the page says which. After the strips go the previews that were copied with them, but for those that another scan
needs or the scanner may still scan from (`Finish._with`). When the original scans are not kept, no preview goes: it is in no archive. So the parcel is whole in any case."""

from __future__ import annotations

import contextlib
import ctypes
import gc
import os
import shutil
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic, recycle  # noqa: E402
import clearing  # noqa: E402  (app/clearing.py)
import dust  # noqa: E402  (app/dust.py)
import exports  # noqa: E402  (app/exports.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import parcel  # noqa: E402  (app/parcel.py)
import projects  # noqa: E402  (app/projects.py)
import rollfolder  # noqa: E402  (app/rollfolder.py)
import rolls  # noqa: E402  (app/rolls.py)
import rollwork  # noqa: E402  (app/rollwork.py)
import scankeep  # noqa: E402  (app/scankeep.py)
import scanner  # noqa: E402  (app/scanner.py)
import strips  # noqa: E402  (app/strips.py)
from clearing import No  # noqa: E402

IDLE = {"running": False, "what": "", "roll": None, "text": "", "part": 0.0, "stopping": False, "stopped": False, "error": None, "look": None, "parcel": None, "gone": None, "back": None,
        "copying": False}  # the original scans are being copied and compared: Stop ends that at once, else after the frame in work
SPARE = 500_000_000  # bytes that stay free on each disk of the parcel
GOING: set = set()  # the folders on their way to the Recycle Bin: nobody opens them (server.Handler.open)
WATCHED = ("pass.raw", "infrared.raw", "scan.json", "cut.json", "edit.json", "film-line.json", "roll-start.json", "turns.json", "dust-marks/marks.json")


class Stopped(Exception):
    """Stop was pressed: the files written so far stay, and nothing goes."""


def spoken(numbers: list) -> str:
    """[1, 2, 3, 5] -> "1-3, 5"."""
    out, runs = [], []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    for a, b in runs:
        out.append(str(a) if a == b else f"{a}, {b}" if b == a + 1 else f"{a}-{b}")
    return ", ".join(out)


def _frames(numbers: list) -> str:
    return f"{'Frame' if len(numbers) == 1 else 'Frames'} {spoken(numbers)}"


class Finish:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = dict(IDLE)  # always a new dict: the page reads it meanwhile
        self.parcel: dict | None = None  # of the last `make` that came to its end: what `remove` goes by
        self.scan = None  # the strip in work
        self.station = None
        self.places: list = []  # the folders in work, for the words when their disk is gone
        self.done = 0  # bytes, of `follow`

    # ---- one job at a time ----
    def say(self, **now) -> None:
        with self.lock:
            self.state = {**self.state, **now}

    def start(self, what: str, roll: str | None, work) -> bool:
        with self.lock:
            if self.state["running"]:
                return False
            self.state = {**IDLE, "running": True, "what": what, "roll": roll}
            self.places = []
        threading.Thread(target=self._run, args=(work,), daemon=True, name="optiscan-finish").start()
        return True

    def _run(self, work) -> None:
        try:
            work()
        except Stopped:
            self.say(stopped=True)
        except No as e:
            self.say(error=str(e))
        except OSError as e:
            traceback.print_exc()
            self.say(error=f"{scankeep.sentence(e, *self.places)} {'The archive is as it was.' if self.state['what'] == 'back' else 'The scans are where they were.'}")
        except Exception as e:  # said, and nothing goes
            traceback.print_exc()
            self.say(error=f"{type(e).__name__}: {e}. The scans are where they were.")
        finally:
            self.scan = None
            self.say(running=False, text="")

    def stop(self) -> bool:
        if self.state["running"] and self.state["what"] != "remove":
            self.say(stopping=True)
        return self.state["stopping"]

    def go_on(self) -> None:
        if self.state["stopping"]:
            raise Stopped()

    def follow(self, text: str, total: int):
        """What the copying of `total` bytes calls for every piece: says how far it is, ends at Stop, and waits while the scanner is at work, which needs the disk."""
        self.done = 0
        self.say(copying=True)

        def step(size: int) -> None:
            self.go_on()
            while self.station is not None and self.station.snapshot().get("busy"):
                self.say(text="Waiting for the scanner")
                time.sleep(0.5)
                self.go_on()
            self.done += size
            done = min(self.done, total)
            self.say(text=f"{text}: {done / 1e9:.1f} of {total / 1e9:.1f} GB", part=done / total if total else 0.0)
        return step

    def said(self) -> dict:
        state, scan = self.state, self.scan
        now = scan.export_progress() if state["running"] and scan is not None else {}
        return {**state, "now": {k: now.get(k) for k in ("what", "done", "total")} if now.get("running") else None}

    # ---- the strips ----
    def _roll(self, scans: Path, roll: str, rows: list) -> tuple[dict, list, list]:
        """(the roll, the folders of its strips, the names of the previews in it); `No` when one is missing."""
        r, by = rolls._roll(rolls.listed(scans), roll), {row["name"]: row for row in rows}
        gone = [n for n in r["strips"] if n not in by]
        if gone:
            raise No(f"{'A strip' if len(gone) == 1 else f'{len(gone)} strips'} of this roll {'is' if len(gone) == 1 else 'are'} missing: {', '.join(gone)}. Put {'it' if len(gone) == 1 else 'them'} back, "
                     "or take out of the roll by the menu of the strip. Nothing was done.")
        mine = [n for n in r["strips"] if not by[n]["preview"]]
        if not mine:
            raise No("There is no scan in this roll.")
        return r, [clearing.folder_of(scans, n) for n in mine], [n for n in r["strips"] if by[n]["preview"]]

    def _open(self, folder: Path, desk):
        """The strip in `folder` as it is open now, ready; opened beside the others when it is not."""
        try:
            scan = rollwork.opened(folder, desk)
        except rollwork.Skipped as e:
            raise No(f"{folder.name}: {e}") from None
        while not scan.ready:
            self.go_on()
            if scan.error and not scan.dropped:
                raise No(f"{folder.name} cannot be opened: {scan.error}")
            time.sleep(0.03)
            scan = desk.of(folder) or scan
        if getattr(scan, "straightening", False) and folder not in GOING and self.state["what"] != "remove":
            raise No(f"{folder.name} is being straightened: try again when that is done.")
        scan.settled()
        return scan

    @staticmethod
    def _said(r: dict) -> dict:
        """What the file of a roll says, but for its place among the others: what an archive has of it."""
        return {k: v for k, v in r.items() if k != "order"}

    def _numbered(self, r: dict, folders: list, desk) -> dict:
        """{folder: the number in the roll of the frame before its first}, as the windows count: also the frames of a preview in the roll."""
        desk.room(max(desk.wanted - 2, len(folders)))
        for folder in folders:
            self.say(text=f"Looking at strip {folders.index(folder) + 1} of {len(folders)}")
            self._open(folder, desk)
        return {folder: (rollfolder.number_of(r, folder.name, 1, desk=desk) or 1) - 1 for folder in folders}

    # ---- what is exported ----
    def look(self, scans: Path, roll: str, rows: list, desk) -> None:
        r, folders, previews = self._roll(scans, roll, rows)
        before, out = self._numbered(r, folders, desk), []
        older = {"files": 0, "bytes": 0}
        for folder in folders:
            scan, files = self._open(folder, desk), self._there(folder)
            for n in range(1, len(scan.windows) + 1):
                now = rollfolder.judged(scan, n, files)
                out.append({"strip": folder.name, "n": n, "label": scan.labels[n - 1], "number": before[folder] + n, "state": now["state"],
                            "where": sorted({str(Path(f["path"]).parent) for f in now["files"]})})
            inside = clearing.exported(folder, scans)
            older = {k: older[k] + inside[k] for k in older}
        pictures, archive = (self._place(scans, roll, archive) for archive in (False, True))
        need, kept = {"pictures": 0, "archive": 0}, None
        if not pictures["problem"] and not archive["problem"]:
            tops = Path(pictures["folder"]), Path(archive["folder"])
            need = self._need(*tops, folders, [(f, n) for f in folders for n in range(1, len(self._open(f, desk).windows) + 1)], desk)
            kept = self._to_keep(scans, r, folders, tops[1])
        self.say(look={"roll": roll, "name": r["name"], **{k: pictures[k] for k in ("folder", "cloud", "chosen", "problem")}, "archive": archive, "strips": [f.name for f in folders], "previews": previews,
                       "frames": out, "earlier": older, "need": need, "scans": kept})

    @staticmethod
    def _place(scans: Path, roll: str, archive: bool) -> dict:
        """Where the pictures or the archive of the roll go: {"folder", "cloud", "chosen", "problem": why that cannot be}."""
        out, folder = {"folder": None, "cloud": None, "chosen": False, "problem": None}, scans
        try:
            out["chosen"] = (rollfolder.archive_place(scans) if archive else rollfolder.chosen(scans)["folder"]) is not None
            folder = rollfolder.folder_for(scans, roll, archive=archive)
            scankeep.nearest(folder)
        except No as e:
            return {**out, "problem": str(e)}
        except OSError as e:
            return {**out, "problem": scankeep.sentence(e, folder)}
        return {**out, "folder": str(folder), "cloud": rollfolder.cloud(folder)}

    def _wanted(self, scans: Path, roll: str, folders: list, top: Path):
        """What scankeep.Copy asks for the files of the scans, as they are now."""
        def wanted() -> dict:
            out, r = {}, rolls._roll(rolls.listed(scans), roll)
            mine = [*folders, *scankeep.previews_for(scans, folders)[0]]
            for folder in mine:
                out.update(scankeep.files_of(folder))
            out.update({name: scans / name for name in (scanner.PREFS_FILE, scanner.CALIBRATION_FILE) if (scans / name).is_file()})
            names = {f.name for f in mine}
            return {**out, f"{rolls.FOLDER}/{r['id']}.json": scankeep.roll_file({**r, "strips": [n for n in r["strips"] if n in names]}, top)}
        return wanted

    @staticmethod
    def _settings(folders: list):
        """The same for the small files that say what was done to each strip."""
        return lambda: {f"{f.name}/{name}": f / name for f in folders for name in scankeep.SETTINGS if (f / name).is_file()}

    def _to_keep(self, scans: Path, r: dict, folders: list, top: Path) -> dict:
        """What the page says of the original scans before they are kept: {"bytes", "files", "more": bytes still to be written, "previews", "missing", "unknown",
        "refused": why they cannot be kept there, or None}."""
        previews, missing, unknown = scankeep.previews_for(scans, folders)
        out = {"bytes": 0, "files": 0, "more": 0, "previews": [p.name for p in previews], "missing": missing, "unknown": unknown, "refused": None}
        try:
            wanted = self._wanted(scans, r["id"], folders, top)
            sizes = [len(v) if isinstance(v, bytes) else v.stat().st_size for v in wanted().values()]
            out.update(bytes=sum(sizes), files=len(sizes), more=scankeep.Copy(top, scankeep.SCANS, wanted).missing())
            at = scankeep.nearest(top)
            if not scankeep.keeps_times(at):
                out["refused"] = scankeep.TIMES.format(at.anchor)
        except No as e:
            out["refused"] = str(e)
        return out

    _there, _repaired_since = staticmethod(rollfolder.there), staticmethod(rollfolder.repaired_since)

    # ---- the parcel ----
    def make(self, scans: Path, roll: str, leave: set, rows: list, desk, station, keep: bool = True) -> None:
        """The parcel of the roll without the frames `leave` ({(strip, n)}); what is there already and is right is taken. `keep`: the original scans go into it too."""
        self.parcel, self.station = None, station
        r, folders, previews = self._roll(scans, roll, rows)
        held = [*folders, *(scankeep.previews_for(scans, folders)[0] if keep else [])]
        exports.AT_WORK.extend(held)  # nobody deletes or straightens them meanwhile
        try:
            before = self._numbered(r, folders, desk)
            top = rollfolder.folder_for(scans, roll, make=True)
            archive = rollfolder.folder_for(scans, roll, make=True, archive=True)
            r = rolls._roll(rolls.listed(scans), roll)  # it names these folders now
            tops = {kind: top if kind == "jpeg" else archive for kind in parcel.KINDS}
            self.places = [top, archive]
            for folder in folders:
                if rollfolder.within(top, folder) or rollfolder.within(archive, folder):
                    raise No(f"The folder of the exports lies inside the strip {folder.name}. Choose another in Export.")
            if keep and not scankeep.keeps_times(archive):
                raise No(scankeep.TIMES.format(archive.anchor))
            files, keys, told, pictures, repairs = {}, {}, {}, {}, {}
            wanted = [(folder, n) for folder in folders for n in range(1, len(self._open(folder, desk).windows) + 1)]
            kept = [(folder, n) for folder, n in wanted if (folder.name, n) not in leave]
            if not kept:
                raise No("Every frame is left out: there is nothing to keep.")
            self._room(scans, r, top, archive, folders, kept, desk, keep)
            by_roll = rollfolder.chosen(scans)["numbers"] == "roll"
            waiting, rounds, scans_in, settings_in, stamps, whole = list(wanted), 0, None, None, {}, False
            while not whole:
                rounds += 1
                self.say(copying=False)
                if rounds > 4:
                    raise No("The frames are being changed meanwhile. Try again when nobody works on them.")
                for at, (folder, n) in enumerate(waiting):
                    self.go_on()
                    scan, number = self._open(folder, desk), before[folder] + n
                    if n > len(scan.windows):
                        raise No(f"The cut of {folder.name} was changed meanwhile. Begin again.")
                    if (folder, n) in kept:
                        self.say(text=f"Frame {number}: {kept.index((folder, n)) + 1} of {len(kept)}", part=at / len(waiting))
                    key, s = rollfolder.key(scan, n), scan.look(scan.settings(n))
                    keys[folder, n] = key
                    pictures[folder, n] = scan.thumb(n, parcel.CELL)
                    told[folder, n] = {"number": number, "label": scan.labels[n - 1], "name": None, "infrared": False, **parcel.of_frame(scan, n)}
                    if (folder, n) not in kept:
                        continue
                    for path in [p for p, f in files.items() if f["frame"] == (folder.name, n)]:
                        del files[path]  # of the round before: the frame was changed since
                    try:
                        name, made = self._frame(r, tops, scan, n, s, key, number if by_roll else None)
                    except ValueError as e:
                        raise No(f"Frame {number}: {e}. The scans are where they were.") from None
                    repairs[folder, n] = _patch(folder, n)
                    told[folder, n].update(name=name, infrared="infrared" in made, unrepaired=made["jpeg"].get("unrepaired"))
                    for f in made.values():
                        files[f["path"]] = {"sha256": f["sha256"], "bytes": f["bytes"], "frame": (folder.name, n), "number": number}
                waiting = self._others(folders, wanted, keys, repairs, desk)
                if waiting:
                    continue
                # the scans last, when nothing more is written into them; a frame or a word of the roll changed while they were copied is archived anew, and they are looked at again
                now = rolls._roll(rolls.listed(scans), roll)
                if now["strips"] != r["strips"]:
                    raise No("The strips of the roll were changed meanwhile. Begin again.")
                r = now
                for folder in folders:
                    self._open(folder, desk).kept.wait(20)  # its own cache files are written: they may be among those that are kept
                stamps = scankeep.stamps(folders)
                settings_in = scankeep.Copy(archive, scankeep.DARKROOM, self._settings(folders), lambda size: self.go_on())
                settings_in = (settings_in, *settings_in.write())
                if keep:
                    scans_in = self._keep(scans, roll, folders, archive)
                    stamps = scans_in[0].stamps
                waiting = self._others(folders, wanted, keys, repairs, desk)
                whole = not waiting and self._said(rolls._roll(rolls.listed(scans), roll)) == self._said(r) and (keep or stamps == scankeep.stamps(folders))
            self.say(text="The notes and the contact sheet", part=1.0, copying=False)
            for path, f in self._earlier(top, folders).items():
                files[path] = f
            left = [told[k]["number"] for k in wanted if k not in kept]
            earlier = bool(files) and any(f["frame"] is None for f in files.values())
            kept_scans = None
            if scans_in:
                previews_in, missing, unknown = scankeep.previews_for(scans, folders)
                kept_scans = {"folder": scans_in[1].name, "strips": [f.name for f in folders], "previews": [p.name for p in previews_in], "missing": missing, "unknown": unknown, "files": scans_in[2]}
            for path in self._whole(r, top, archive, folders, desk, wanted, told, pictures, keys, {"pictures": str(top) if top != archive else None, "earlier": earlier, "scans": kept_scans}):
                data = rollfolder.from_disk(path)
                if path.suffix == ".jpg":
                    parcel._picture(data, _size(data))
                files[str(path.resolve())] = {"sha256": rollfolder.checksum(data), "bytes": len(data), "frame": None, "number": None}
            for _, folder, inside in filter(None, (settings_in, scans_in)):
                files.update({str((folder / rel).resolve()): {**f, "frame": None, "number": None, "scan": folder is not settings_in[1]} for rel, f in inside.items()})
            path = scankeep.note(archive, self._list(r, top, archive, files, [told[k] | {"strip": k[0].name} for k in wanted], kept_scans), time.strftime("%Y-%m-%d %H:%M"))
            data = rollfolder.from_disk(path)
            if not jsonfile.read(path):
                raise No(f"{path.name} cannot be read again. The scans are where they were.")
            files[str(path.resolve())] = {"sha256": rollfolder.checksum(data), "bytes": len(data), "frame": None, "number": None}
            for path in files:
                self._outside(path, folders)
            self.go_on()
            self.parcel = {"roll": roll, "strips": list(r["strips"]), "folders": folders, "files": files, "keys": {f: [keys[g, n] for g, n in wanted if g == f] for f in folders}, "before": before, "top": str(archive), "pictures": str(top),
                           "with": [scans / n for n in kept_scans["previews"]] if kept_scans else [], "stamps": stamps, "kept": keep, "record": self._said(r)}
            going, staying = self._with(scans, roll, folders, self.parcel["with"], rows, station)
            size, again = sum(projects.folder_bytes(f) for f in [*folders, *going]), sum(p.stat().st_size for f in [*folders, *going] for part in clearing.remakeable(f).values() for p in part)
            previews = [n for n in previews if n not in {p.name for p in going}]
            self.say(parcel={"roll": roll, "name": r["name"], "folder": str(top), "archive": str(archive), "strips": [f.name for f in folders], "previews": previews, "frames": len(kept), "left": left,
                             "files": sum(1 for f in files.values() if not f.get("scan")), "bytes": sum(f["bytes"] for f in files.values() if not f.get("scan")), "scans": size, "again": again, "going": [p.name for p in going], "staying": [[p.name, why] for p, why in staying],
                             "kept": {**{k: kept_scans[k] for k in ("previews", "missing", "unknown")}, "folder": str(scans_in[1]), "files": len(scans_in[2]), "bytes": sum(f["bytes"] for f in scans_in[2].values())} if kept_scans else None, "without_infrared": [told[k]["number"] for k in kept if not told[k]["infrared"]],
                             "unrepaired": [[told[k]["number"], told[k]["unrepaired"]] for k in kept if told[k]["unrepaired"]], **self._may_go(scans, folders, rows, station, size)})
        finally:
            for folder in held:
                exports.AT_WORK.remove(folder)

    def _others(self, folders: list, wanted: list, keys: dict, repairs: dict, desk) -> list:
        """The frames that are not what they were when their files were made, or whose repair is another one."""
        now = {folder: self._keys(self._open(folder, desk)) for folder in folders}
        if any(len(v) != sum(1 for f, _ in wanted if f == folder) for folder, v in now.items()):
            raise No("The cut of a strip was changed meanwhile. Begin again.")
        return [(folder, n) for folder, n in wanted if now[folder][n - 1] != keys[folder, n] or (folder, n) in repairs and _patch(folder, n) != repairs[folder, n]]

    def _keep(self, scans: Path, roll: str, folders: list, archive: Path) -> tuple:
        """The original scans into the archive, each file proved: (the scankeep.Copy, the folder, its files)."""
        self._outside(str(archive / scankeep.SCANS), folders)
        wanted = self._wanted(scans, roll, folders, archive)
        copy = scankeep.Copy(archive, scankeep.SCANS, wanted)
        copy.go_on = self.follow("Copying and checking the original scans", copy.missing() + sum(len(v) if isinstance(v, bytes) else v.stat().st_size for v in wanted().values()))
        return copy, *copy.write()

    @staticmethod
    def _list(r: dict, top: Path, archive: Path, files: dict, frames: list, kept: dict | None) -> dict:
        """What archive.json says (docs/archive-places.md). Paths from the folder of the archive or of the pictures, so that the folders can be moved."""
        out, places = [], [("archive", archive.resolve()), ("pictures", top.resolve())]
        for path, f in sorted(files.items()):
            if not f.get("scan"):
                name, at = next(((name, at) for name, at in places if at in Path(path).parents), ("elsewhere", None))
                out.append({"in": name, "path": Path(path).relative_to(at).as_posix() if at else path, "bytes": f["bytes"], "sha256": f["sha256"]})
        return {"version": 1, "program": "NordicLab OptiScan 135", "roll": {k: v for k, v in r.items() if k not in ("order", "archived")}, "pictures": str(top),
                "frames": [{"number": f["number"], "strip": f["strip"], "frame": f["label"], "name": f["name"]} for f in frames], "files": out, "scans": kept}

    def _keys(self, scan) -> list:
        return [rollfolder.key(scan, n) for n in range(1, len(scan.windows) + 1)]

    def _need(self, top: Path, archive: Path, folders: list, kept: list, desk) -> dict:
        """The bytes that the files of the frames `kept` still take: {"pictures", "archive"}."""
        need, at = {"pictures": 0, "archive": 0}, {"jpeg": top, "dng": archive, "infrared": archive}
        for folder in folders:
            need["pictures"] += sum(p.stat().st_size for p in (folder / "export").rglob("*") if p.is_file())
            scan = self._open(folder, desk)
            there = {(f["format"], f["key"]) for f in self._there(folder) if f["format"] in at and Path(f["path"]).parent.parent == at[f["format"]].resolve() and f["path"].endswith(parcel.KINDS[f["format"]][1])}
            for n in [n for f, n in kept if f == folder]:
                (w, h), key = scan.final_size(n, 0), rollfolder.key(scan, n)
                need["pictures"] += w * h if ("jpeg", key) not in there else 0
                need["archive"] += (w * h * 6 if ("dng", key) not in there else 0) + (w * h if ("infrared", key) not in there and parcel.has_infrared(scan, n) else 0)
        return need

    def _room(self, scans: Path, r: dict, top: Path, archive: Path, folders: list, kept: list, desk, keep: bool) -> None:
        need, disks = self._need(top, archive, folders, kept, desk), {}
        if keep:
            need["archive"] += scankeep.Copy(archive, scankeep.SCANS, self._wanted(scans, r["id"], folders, archive)).missing()
        for place, size in ((top, need["pictures"]), (archive, need["archive"])):  # both on one disk count together
            at = disks.setdefault(os.stat(place).st_dev, [place, SPARE])
            at[1] += size
        for place, size in disks.values():
            free = shutil.disk_usage(place).free
            if free < size:
                raise No(f"There is not enough room on the disk of {place}: the archive takes about {size / 1e9:.1f} GB and {free / 1e9:.1f} GB are free. The scans are where they were.")

    def _frame(self, r: dict, tops: dict, scan, n: int, s: dict, key: str, number) -> tuple[str, dict]:
        """The three files of frame `n` under one name: (the name, {kind: its entry in the record}), each read again from the disk.
        A file of the frame as it is now, which was exported before, is taken when it is whole; else another is made beside it."""
        kinds = ["jpeg", "dng", *(["infrared"] if parcel.has_infrared(scan, n) else [])]
        size, expected = scan.final_size(n, s["rotation"]), None
        base, bad = rollfolder.stem(scan.dir.name, scan.labels[n - 1], number), set()
        for last in (False, False, True):
            there = {os.path.normcase(f["path"]): f for f in self._there(scan.dir) if f["key"] == key and f["path"] not in bad and not self._repaired_since(scan, n, f)}
            name, have = self._named({k: v.resolve() for k, v in tops.items()}, base, kinds, there)
            made = dict(have)
            files = rollfolder.Files(scan, r, tops["jpeg"], {n: number}, {n: name})
            todo = [k for k in ("jpeg", "dng") if k not in made]
            infrared = "infrared" in kinds and "infrared" not in made
            # the two take as long as each other and are made side by side, but not beside a scan: the scanner is not to wait for the processor
            side = ThreadPoolExecutor(1) if infrared and todo and not (self.station and self.station.snapshot().get("busy")) else None
            data = side.submit(parcel.infrared_tiff, scan, n, s, name) if side else None
            if side:
                side.shutdown(wait=False)
            if todo:
                self.scan = scan
                while scan.export_many([n], [{"format": k, "into": tops[k] / parcel.KINDS[k][0], "of_roll": True} for k in todo], files) is None:  # another export of this strip ends first
                    self.go_on()
                    time.sleep(0.1)
                self.scan = None
                made.update({f["format"]: f for f in files.made})
                if set(todo) - set(made):  # Stop of the Export window ended it
                    raise Stopped()
            if infrared:
                data = data.result() if data else parcel.infrared_tiff(scan, n, s, name)
                path = tops["infrared"] / parcel.KINDS["infrared"][0] / f"{name}.{parcel.KINDS['infrared'][1]}"
                path.parent.mkdir(exist_ok=True)
                atomic.write(path, data)
                made["infrared"] = files.keep("infrared", path, n=n, label=scan.labels[n - 1], number=number, key=key)
            if any(Path(f["path"]).stem != name for f in made.values()):  # the name was taken at that very moment
                bad |= {f["path"] for f in made.values()}
                continue
            try:
                for kind, f in made.items():
                    data = rollfolder.from_disk(Path(f["path"]))
                    if rollfolder.checksum(data) != f["sha256"]:
                        raise ValueError(f"{Path(f['path']).name} was changed after it was written")
                    if kind == "dng":
                        expected = parcel.samples(scan, n, s) if expected is None else expected
                        parcel.check_dng(data, expected)
                    elif kind == "jpeg":
                        parcel.check_jpeg(data, size)
                    else:
                        parcel.check_infrared(data, parcel.infrared_samples(scan, n)[0])
                return name, made
            except (ValueError, OSError) as e:
                if last or kind not in have:  # one written just now: writing it again would not make it better
                    raise ValueError(f"{Path(f['path']).name}: {e}") from None
                bad.add(f["path"])
        raise ValueError("its files could not be given one name")

    @staticmethod
    def _named(tops: dict, base: str, kinds: list, there: dict) -> tuple[str, dict]:
        """The name for the files of a frame, and those of them that are there: one with its finished picture first, else the first that is free."""
        best, k = None, 1
        while True:
            name, have, free = base if k == 1 else f"{base}-v{k}", {}, 0
            k += 1
            for kind in kinds:
                path = tops[kind] / parcel.KINDS[kind][0] / f"{name}.{parcel.KINDS[kind][1]}"
                f = there.get(os.path.normcase(str(path)))
                if f and f["format"] == kind:
                    have[kind] = f
                elif not os.path.lexists(path):
                    free += 1
            if len(have) + free < len(kinds):  # a file of another picture has this name
                continue
            if "jpeg" in have:
                return name, have
            best = best or (name, have)
            if free == len(kinds):
                return best

    def _earlier(self, top: Path, folders: list) -> dict:
        """What was exported into the folders of the strips, before the exports of a roll had a place outside: copied, and read again."""
        out = {}
        for folder in folders:
            for src in sorted(p for p in (folder / "export").rglob("*") if p.is_file()):
                self.go_on()
                self.say(text=f"Earlier exports of {folder.name}")
                digest, size = _digest(src), src.stat().st_size
                want = top / parcel.EARLIER / folder.name / src.relative_to(folder / "export")
                path, k = want, 1
                while path.exists() and (path.stat().st_size != size or _digest(path) != digest):
                    k += 1
                    path = want.with_name(f"{want.stem}-v{k}{want.suffix}")
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with atomic.writing(path) as to, open(src, "rb") as data:
                        shutil.copyfileobj(data, to, 8 << 20)
                    shutil.copystat(src, path)
                if rollfolder.checksum(rollfolder.from_disk(path)) != digest:
                    raise No(f"The copy of {src.name} is not like it. The scans are where they were.")
                out[str(path.resolve())] = {"sha256": digest, "bytes": size, "frame": None, "number": None}
        return out

    def _whole(self, r: dict, top: Path, archive: Path, folders: list, desk, wanted: list, told: dict, pictures: dict, keys: dict, where: dict) -> list:
        rows = []
        for folder in folders:
            scan = self._open(folder, desk)
            rows.append({"name": folder.name, "label": scan.named()["label"], **parcel.of_strip(scan), "frames": [told[f, n] for f, n in wanted if f == folder]})
        text = parcel.notes(r, rows, time.strftime("%Y-%m-%d %H:%M"), where).encode("utf-8-sig")
        more = len({row["name"] for row in rows}) > 1
        cells = [(f"{told[k]['number']}" + (f"   strip {folders.index(k[0]) + 1}, frame {told[k]['label']}" if more or told[k]["label"] != told[k]["number"] else ""), pictures[k], not told[k]["name"]) for k in wanted]
        of = rollfolder.checksum(repr([r["name"], [(text, left) for text, _, left in cells], [keys[k] for k in wanted]]).encode())
        sheet = parcel.contact_sheet(r["name"], f"{len(wanted)} frames, {len(folders)} strip{'' if len(folders) == 1 else 's'}, scanned {rows[0]['label']}" + (f" to {rows[-1]['label']}" if more else ""), cells, of)
        return [parcel.put(archive, parcel.NOTES, text, parcel.same_notes(text)), *(parcel.put(place, parcel.SHEET, sheet, parcel.same_sheet(of)) for place in dict.fromkeys((top, archive)))]

    # ---- the scans ----
    @staticmethod
    def _outside(path: str, folders: list) -> None:
        for folder in folders:
            if rollfolder.within(Path(path), folder):
                raise No(f"{Path(path).name} lies inside the strip {folder.name} and would go with it. Nothing was moved.")

    @staticmethod
    def _may_go(scans: Path, folders: list, rows: list, station, size: int) -> dict:
        """{"refused": why the scans have to stay, or None, "crowded": the Recycle Bin would push out its oldest}."""
        room = recycle.room(scans, size)
        try:
            for folder in folders:
                clearing.folder_of(scans, folder.name)
                clearing.may_go(folder, scans, rows, station)
                if any(rollfolder.within(p, folder) and not rollfolder.within(p, folder / "export") for p in rollfolder.targets(scans)):  # what lies in export/ was copied
                    raise No(f"A folder that was chosen for exports lies inside the strip {folder.name}. Choose another in Export.")
            if room["why"]:
                raise No(room["why"])
        except No as e:
            return {"refused": str(e), "crowded": False}
        return {"refused": None, "crowded": room["crowded"]}

    @staticmethod
    def _with(scans: Path, roll: str, folders: list, previews: list, rows: list, station) -> tuple[list, list]:
        """Of the `previews` that were copied: (those that go with the strips `folders`, [(another, why it stays)])."""
        rows = [r for r in rows if (scans / r["name"] / "pass.raw").is_file()]
        needs, newest, held, by = clearing.needed_by(scans), clearing.newest_previews(rows, scans), station.built_on(), {r["name"]: r for r in rows}
        others = {n: r["name"] for r in scankeep.every_roll(scans) if r["id"] != roll for n in r["strips"]}
        go, stay = list(previews), []

        def why(p: Path) -> str | None:
            going = {f.name for f in (*folders, *go)}
            unread = [n for n in needs.get(None, []) if n not in going]
            if p.name not in by or not by[p.name]["preview"]:
                return "it is a scan of its own"
            if set(needs.get(p.name, [])) - going:
                return "another scan needs it"
            if unread:
                return clearing.UNKNOWN.format(unread[0])
            if p.name in held or p.name in newest:
                return "the scanner may still scan from it"
            if p.name in others:
                return f"it is in the roll {others[p.name]}"
            try:
                clearing.folder_of(scans, p.name)
            except No as e:
                return str(e)
            return "exported files lie in it" if clearing.exported(p, scans)["inside"] or any(rollfolder.within(t, p) for t in rollfolder.targets(scans)) else None
        while True:
            found = next(((p, w) for p in go if (w := why(p))), None)
            if found is None:
                return go, stay
            go.remove(found[0])  # and then the others anew: one that it needs stays with it
            stay.append(found)

    def remove(self, handler, scans: Path, confirm: list, asked: list, entries, reopen) -> None:
        """The scans of the parcel made last into the Recycle Bin, when everything holds (the module's docstring); of the previews copied with them those the person
        was `asked` about, as far as they may go now."""
        made, desk = self.parcel, handler.desk
        self.parcel = None  # once: whatever happens, the next time everything is looked at anew
        if made is None or confirm != [f.name for f in made["folders"]]:
            raise No("The archive has to be created first. Nothing was moved.")
        folders, roll = made["folders"], made["roll"]
        if not set(asked) <= {p.name for p in made["with"]}:
            raise No("The previews are not those in the archive. Nothing was moved.")
        busy = rollwork.work.state
        if busy["running"] and {f.name for f in folders} & {rollwork.framelist.folder_of(s).name for s in busy["strips"]}:
            raise No("Busy: when the dust repair of the roll is done. Nothing was moved.")
        gone, stayed = [], []
        self._numbered(rolls._roll(rolls.listed(scans), roll), [f for f in folders if (f / "pass.raw").is_file()], desk)  # all open, so that nothing begins on one of them below
        with strips._alone(handler, [*folders, *(p for p in made["with"] if p.name in asked)]):
            rows = strips.listed(scans, entries())
            now = rolls._roll(rolls.listed(scans), roll)["strips"]
            if now != made["strips"]:
                raise No("The strips of the roll are not those in the archive any more. Nothing was moved.")
            _, again, _ = self._roll(scans, roll, rows)
            if again != folders:
                raise No("The strips of the roll are not those in the archive any more. Nothing was moved.")
            self._same_roll(scans, made)
            going, staying = self._with(scans, roll, folders, [p for p in made["with"] if p.name in asked], rows, handler.station)
            refused = self._may_go(scans, folders, rows, handler.station, sum(projects.folder_bytes(f) for f in [*folders, *going]))["refused"]
            if refused:
                raise No(f"Nothing was moved. {refused}")
            for at, (path, f) in enumerate(made["files"].items(), 1):
                self.say(text=f"Checking the archive: file {at} of {len(made['files'])}", part=at / len(made["files"]))
                self._outside(path, [*folders, *going])
                what = f"{Path(path).name} (frame {f['number']})" if f["number"] else f"{Path(path).name} of {Path(path).parent.name}" if f.get("scan") else Path(path).name
                try:
                    rollfolder.settled(Path(path))
                    size, time_ns = scankeep.stamp(Path(path))
                    right = size == f["bytes"] and rollfolder.digest(Path(path)) == f["sha256"]
                except OSError as e:
                    raise No(f"Nothing was moved: {what} cannot be read ({scankeep.why(e, made['top'])}).") from None
                if not right:
                    raise No(f"Nothing was moved: {what} is not as it was written.")
                if f.get("scan") and time_ns != f["mtime_ns"]:
                    raise No(f"Nothing was moved: the time of {what} is not that of the scan any more. Archive the roll again.")
            self.say(text="Looking at the strips once more")
            seen = {}
            for folder in folders:
                seen[folder] = _stamps(folder)
                if self._keys(self._open(folder, desk)) != made["keys"][folder]:
                    raise No(f"Nothing was moved: {self._changed(self._open(folder, desk), made['keys'][folder], made['before'][folder])} of {folder.name} changed after the archive was created. Archive the roll again.")
                if not self._copied(folder, made):
                    raise No(f"Nothing was moved: a file was exported into the strip {folder.name} after the archive was created. Archive the roll again.")
            GOING.update([*folders, *going])
            closed = []
            try:
                for folder in [*folders, *going]:  # all are closed, then looked at: when one cannot go, none does
                    scan = strips.held(handler, folder)
                    if scan is not None and scan.ready:
                        scan.settled()
                        scan.kept.wait(20)
                    handler.put_away(folder)
                    dust.forget(folder)
                    closed.append((folder, scan))
                scan = None
                gc.collect()
                open_ = _open_file([*folders, *going])
                if open_:
                    raise No(f"Nothing was moved: {open_} is still open, here or in another program. Try again in a moment.")
                if any(_stamps(folder) != seen[folder] for folder in folders):
                    raise No("Nothing was moved: a strip was changed at this very moment. Archive the roll again.")
                self._as_copied(folders, made)
                self._same_roll(scans, made)
                for folder in folders:
                    self.say(text=f"Moving strip {len(gone) + 1} of {len(folders)} to the Recycle Bin")
                    recycle.trash(folder)
                    gone.append(folder)
                    handler.station.forget(folder)
                    rolls.forget(scans, folder.name)
                stayed = [[p.name, why] for p, why in staying] + self._previews_away(handler, scans, going, dict(closed), reopen)
            except (No, OSError) as e:
                GOING.clear()
                for folder, scan in closed:
                    if scan is not None and folder not in gone and (folder / "pass.raw").is_file():
                        reopen(scan)
                if gone:
                    raise No(f"{len(gone)} of {len(folders)} strips are in the Recycle Bin, the others stayed: {e} The archive is complete: {made['top']}") from None
                raise No(str(e)) from None
            finally:
                GOING.clear()
        self.say(gone={"strips": [f.name for f in gone], "previews": [p.name for p in going if p.name not in {n for n, _ in stayed}], "stayed": stayed, "folder": made["top"], "pictures": made["pictures"],
                       "kept": made["kept"], "roll": self._undone(scans, made)})

    def _previews_away(self, handler, scans: Path, going: list, closed: dict, reopen) -> list:
        """The previews into the Recycle Bin after their strips: [[one that Windows did not take, why]]. The strips are gone by then, so this is no error."""
        left = []
        for at, folder in enumerate(going, 1):
            self.say(text=f"Moving preview {at} of {len(going)} to the Recycle Bin")
            try:
                recycle.trash(folder)
            except OSError as e:
                left.append([folder.name, str(e)])
                if closed.get(folder) is not None and (folder / "pass.raw").is_file():
                    with contextlib.suppress(OSError):
                        reopen(closed[folder])
                continue
            handler.station.forget(folder)
            rolls.forget(scans, folder.name)
        return left

    def _same_roll(self, scans: Path, made: dict) -> None:
        """`No` when the roll is not as it was archived: its name, its notes and all else its file says would be lost with it."""
        if self._said(rolls._roll(rolls.listed(scans), made["roll"])) != made["record"]:
            raise No("Nothing was moved: the name, the notes or a setting of the roll was changed after the archive was created. Archive the roll again.")

    def _undone(self, scans: Path, made: dict) -> str | None:
        """The roll taken from the list, its strips being gone; why it stays, when it is not as it was archived: then something of it is in no archive."""
        went = {f.name for f in (*made["folders"], *made["with"])}
        rest = lambda r: {**self._said(r), "strips": [n for n in r["strips"] if n not in went]}  # noqa: E731
        with rolls._changing:
            now = next((r for r in rolls.listed(scans) if r["id"] == made["roll"]), None)
            if now is None:
                return "its file cannot be read just now" if (scans / rolls.FOLDER / f"{made['roll']}.json").exists() else None
            if rest(now) != rest(made["record"]):
                return "it was changed while its strips went"
            try:
                rolls.undo(scans, made["roll"])
            except (No, OSError) as e:
                return str(e)
        return None

    @staticmethod
    def _as_copied(folders: list, made: dict) -> None:
        """`No` when a file of the strips or their previews is not the one that was copied, or there is one more: everything is closed by now."""
        try:
            now = scankeep.stamps([*folders, *made["with"]])
        except OSError as e:
            raise No(f"Nothing was moved: a strip cannot be read ({e.strerror or e}).") from None
        other = sorted(rel for rel in {*now, *made["stamps"]} if now.get(rel) != made["stamps"].get(rel))
        if other:
            raise No(f"Nothing was moved: {other[0]} changed after the archive was created. Archive the roll again.")

    # ---- opened again ----
    def back(self, scans: Path, folder: Path, station) -> None:
        """The roll archived in `folder`, with its scans, into the scans folder again."""
        self.station, self.places = station, [folder, scans]

        def room(size: int) -> None:
            free = shutil.disk_usage(scans).free
            if free < size + SPARE:
                raise No(f"There is not enough room on the disk of {scans}: the scans take {size / 1e9:.1f} GB and {free / 1e9:.1f} GB are free. Nothing was changed.")
        step = [None]
        self.say(back=scankeep.back(folder, scans, room, lambda size: step[0](size), lambda size: step.__setitem__(0, self.follow("Bringing the scans back", size))))

    def _changed(self, scan, keys: list, before: int) -> str:
        """Which frames, by their numbers in the roll, are not what they were."""
        now = self._keys(scan)
        return _frames([before + n for n, (a, b) in enumerate(zip(now, keys), 1) if a != b]).lower() if len(now) == len(keys) else "the cut"

    @staticmethod
    def _copied(folder: Path, made: dict) -> bool:
        have = {f["sha256"] for f in made["files"].values()}
        return all(_digest(p) in have for p in (folder / "export").rglob("*") if p.is_file())


def _digest(path: Path) -> str:
    import hashlib
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hashlib.sha256(f.read()).hexdigest()


def _size(data: bytes) -> tuple:
    import io
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as p:
            return p.size
    except OSError as e:
        raise No(f"The contact sheet cannot be read: {e}") from None


def _patch(folder: Path, n: int) -> tuple | None:
    """Which dust repair frame `n` has: another word when it was made anew, None without one."""
    try:
        return scankeep.stamp(folder / "dust-marks" / f"patch-{n}.npz")
    except OSError:
        return None


def _stamps(folder: Path) -> list:
    """How the files a person's work lies in are now: a change makes another list."""
    out = []
    for name in WATCHED:
        try:
            s = (folder / name).stat()
            out.append((name, s.st_size, s.st_mtime_ns))
        except OSError:
            out.append((name, None, None))
    return out


def _open_file(folders: list, seconds: float = 10.0) -> str | None:
    """A file of the folders that some program has open, waited for: Windows moves no folder with one in it. None: none has."""
    if sys.platform != "win32":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    end = time.monotonic() + seconds

    def held(path) -> bool:
        handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)  # GENERIC_READ, shared with nobody, OPEN_EXISTING
        if handle in (None, ctypes.c_void_p(-1).value):
            return ctypes.get_last_error() == 32  # ERROR_SHARING_VIOLATION
        kernel.CloseHandle(handle)
        return False
    for folder in folders:
        for path in [p for p in folder.rglob("*") if p.is_file()]:
            while held(path):
                if time.monotonic() >= end:
                    return f"{path.name} of the strip {folder.name}"
                time.sleep(0.2)
    return None


finish = Finish()


def route(handler, method: str, parts: list, scans: Path, entries) -> None:
    """GET /api/rolls/finish: Finish.said. POST {"what", "id"}: "look", "make" (with "leave": [[strip, frame]...], and "scans": false when the original scans are
    not to be kept) or "remove" (with "confirm" and "previews": the names of the strips and of the previews the person was asked about) begins; "back" with "path": an archive is opened again.
    POST finish/stop. GET finish/archived: the archives there are at the places of now (scankeep.found); POST finish/archived: another folder, by the dialog."""
    if method == "GET" and not parts:
        return handler.json(finish.said())
    if method == "GET" and parts == ["archived"]:
        places = dict.fromkeys(filter(None, (rollfolder.archive_place(scans), rollfolder.chosen(scans)["folder"] or rollfolder.usual(scans))))
        return handler.json({"places": [str(p) for p in places], "archives": [a for p in places for a in scankeep.found(p, scans)]})
    if method == "POST" and parts == ["archived"]:
        import desktop
        try:
            path = desktop.choose_folder("Folder of an archived roll")
        except desktop.NoDialog as e:
            raise No(str(e), 501) from None
        return handler.json({"path": str(path)} if path else {"cancelled": True})
    if method == "POST" and parts == ["stop"]:
        return handler.json({"stopping": finish.stop()})
    if method != "POST" or parts:
        return handler.json({"error": "not found"}, 404)
    body = handler.body()
    what, roll, leave, confirm = body.get("what"), body.get("id"), body.get("leave") or [], body.get("confirm")
    asked = body.get("previews") or []
    if what == "back":
        folder = Path(str(body.get("path") or ""))
        if not folder.is_absolute() or not folder.is_dir():
            raise No(f"The folder {folder} is not there.", 400)
        if not finish.start("back", None, lambda: finish.back(scans, folder, handler.station)):
            raise No("A roll is being archived already.")
        return handler.json({"started": what})
    if what not in ("look", "make", "remove") or not isinstance(roll, str) or not isinstance(leave, list) or not all(isinstance(v, list) and len(v) == 2 for v in leave) \
            or not isinstance(asked, list) or not all(isinstance(n, str) for n in asked):
        raise No("Which roll, and what is to be done?", 400)
    rolls._roll(rolls.listed(scans), roll)
    rows = strips.listed(scans, entries())
    if what == "look":
        work = lambda: finish.look(scans, roll, rows, handler.desk)  # noqa: E731
    elif what == "make":
        work = lambda: finish.make(scans, roll, {(str(s), int(n)) for s, n in leave}, rows, handler.desk, handler.station, body.get("scans") is not False)  # noqa: E731
    else:
        if finish.parcel is not None and finish.parcel["roll"] != roll:
            raise No("The archive is of another roll. Nothing was moved.")
        work = lambda: finish.remove(handler, scans, confirm, asked, entries, handler.reopen)  # noqa: E731
    if not finish.start(what, roll, work):
        raise No("A roll is being archived already.")
    return handler.json({"started": what})
