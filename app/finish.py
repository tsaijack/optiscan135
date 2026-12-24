""""Archive roll..." of the Rolls page: what of the roll is exported, its archive, called parcel here (app/parcel.py), made and read again, and only then, after
a question of its own, its scans into the Recycle Bin. Local addition (Film-scanner, 2026-12-24), not upstream; the page's part is
static/finish.js, the route is below /api/rolls (app/rolls.py).

Film cannot be scanned again for ever, so here everything has to hold before anything goes. The scans go only when this very program
has made the parcel or looked it through (`Finish.parcel`, which is kept in memory alone: after a start everything is looked at anew), and at
that moment, with nothing else at work on the strips and nothing able to begin:

- the roll has the strips it had, all of them there, none with a link in it, and nothing else needs them;
- every frame, also one left out, is as it was when the parcel was made (rollfolder.key);
- every file of the parcel is read again from the disk and is the one that was looked through (its checksum);
- every file of the parcel lies outside every folder that goes, links followed;
- no file of the strips is open in any program, and all the strips together fit into the Recycle Bin.

`No` for anything else: then nothing goes. The strips go one by one, since Windows takes one folder at a time. Should it refuse one after
others went, the rest stays, and the page says which: the parcel is whole in any case."""

from __future__ import annotations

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
import parcel  # noqa: E402  (app/parcel.py)
import projects  # noqa: E402  (app/projects.py)
import rollfolder  # noqa: E402  (app/rollfolder.py)
import rolls  # noqa: E402  (app/rolls.py)
import rollwork  # noqa: E402  (app/rollwork.py)
import strips  # noqa: E402  (app/strips.py)
from clearing import No  # noqa: E402

IDLE = {"running": False, "what": "", "roll": None, "text": "", "part": 0.0, "stopping": False, "stopped": False, "error": None, "look": None, "parcel": None, "gone": None}
SPARE = 500_000_000  # bytes that stay free on the disk of the parcel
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

    # ---- one job at a time ----
    def say(self, **now) -> None:
        with self.lock:
            self.state = {**self.state, **now}

    def start(self, what: str, roll: str, work) -> bool:
        with self.lock:
            if self.state["running"]:
                return False
            self.state = {**IDLE, "running": True, "what": what, "roll": roll}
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
            self.say(error=f"{'The disk is full' if e.errno == 28 or getattr(e, 'winerror', 0) in (39, 112) else e.strerror or e}. The scans are where they were.")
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
        older, need = {"files": 0, "bytes": 0}, 0
        for folder in folders:
            scan, files = self._open(folder, desk), self._there(folder)
            for n in range(1, len(scan.windows) + 1):
                key = rollfolder.key(scan, n)
                mine = [f for f in files if f["format"] in rollfolder.PICTURES and (f["key"] == key or f["n"] == n)]
                now = [f for f in mine if f["key"] == key and not self._repaired_since(scan, n, f)]
                out.append({"strip": folder.name, "n": n, "label": scan.labels[n - 1], "number": before[folder] + n, "state": "exported" if now else "changed" if mine else "none",
                            "where": sorted({str(Path(f["path"]).parent) for f in now or mine})})
                w, h = scan.final_size(n, 0)
                need += int(w * h * 7.5) if not any(f["format"] == "dng" and f["key"] == key for f in files) else 0
            inside = clearing.exported(folder, scans)
            older = {k: older[k] + inside[k] for k in older}
        about = rollfolder.about(scans, roll)
        if about["problem"]:
            raise No(about["problem"])
        self.say(look={"roll": roll, "name": r["name"], "folder": about["folder"], "cloud": about["cloud"], "strips": [f.name for f in folders], "previews": previews, "frames": out,
                       "earlier": older, "need": need + older["bytes"]})

    @staticmethod
    def _repaired_since(scan, n: int, f: dict) -> bool:
        """Whether the dust of frame `n` could not be repaired when the picture `f` was exported, and is repaired now."""
        return bool(f.get("unrepaired")) and dust.marks_of(scan).kept_patch(n, scan.look(scan.settings(n))) is not None

    @staticmethod
    def _there(folder: Path) -> list:
        """The files that were exported of a strip and are where they were put, with the size they had."""
        out = []
        for f in rollfolder.record(folder):
            try:
                if os.stat(f["path"]).st_size == f.get("bytes"):
                    out.append({"n": None, "key": None, "format": None, **f})
            except OSError:
                continue
        return out

    # ---- the parcel ----
    def make(self, scans: Path, roll: str, leave: set, rows: list, desk, station) -> None:
        """The parcel of the roll without the frames `leave` ({(strip, n)}); what is there already and is right is taken."""
        self.parcel, self.station = None, station
        r, folders, previews = self._roll(scans, roll, rows)
        exports.AT_WORK.extend(folders)  # nobody deletes or straightens them meanwhile
        try:
            before = self._numbered(r, folders, desk)
            top = rollfolder.folder_for(scans, roll, make=True)
            for folder in folders:
                if rollfolder.within(top, folder):
                    raise No(f"The folder of the exports lies inside the strip {folder.name}. Choose another in Export.")
            files, keys, told, pictures = {}, {}, {}, {}
            wanted = [(folder, n) for folder in folders for n in range(1, len(self._open(folder, desk).windows) + 1)]
            kept = [(folder, n) for folder, n in wanted if (folder.name, n) not in leave]
            if not kept:
                raise No("Every frame is left out: there is nothing to keep.")
            self._room(top, folders, kept, desk)
            by_roll = rollfolder.chosen(scans)["numbers"] == "roll"
            waiting, rounds = list(wanted), 0
            while waiting:
                rounds += 1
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
                    told[folder, n] = {"number": number, "label": scan.labels[n - 1], "name": None, "infrared": False, **parcel.of_frame(scan, n, s)}
                    if (folder, n) not in kept:
                        continue
                    for path in [p for p, f in files.items() if f["frame"] == (folder.name, n)]:
                        del files[path]  # of the round before: the frame was changed since
                    try:
                        name, made = self._frame(r, top, scan, n, s, key, number if by_roll else None)
                    except ValueError as e:
                        raise No(f"Frame {number}: {e}. The scans are where they were.") from None
                    told[folder, n].update(name=name, infrared="infrared" in made, unrepaired=made["jpeg"].get("unrepaired"))
                    for f in made.values():
                        files[f["path"]] = {"sha256": f["sha256"], "bytes": f["bytes"], "frame": (folder.name, n), "number": number}
                now = {folder: self._keys(self._open(folder, desk)) for folder in folders}
                if any(len(v) != sum(1 for f, _ in wanted if f == folder) for folder, v in now.items()):
                    raise No("The cut of a strip was changed meanwhile. Begin again.")
                waiting = [(folder, n) for folder, n in wanted if now[folder][n - 1] != keys[folder, n]]
            self.say(text="The notes and the contact sheet", part=1.0)
            for path, f in self._earlier(top, folders).items():
                files[path] = f
            left = [told[k]["number"] for k in wanted if k not in kept]
            for path in self._whole(r, top, folders, desk, wanted, told, pictures, keys):
                data = rollfolder.from_disk(path)
                if path.suffix == ".jpg":
                    parcel._picture(data, _size(data))
                files[str(path.resolve())] = {"sha256": rollfolder.checksum(data), "bytes": len(data), "frame": None, "number": None}
            for path in files:
                self._outside(path, folders)
            self.go_on()
            self.parcel = {"roll": roll, "strips": list(r["strips"]), "folders": folders, "files": files, "keys": {f: [keys[g, n] for g, n in wanted if g == f] for f in folders}, "before": before, "top": str(top)}
            size = sum(projects.folder_bytes(f) for f in folders)
            self.say(parcel={"roll": roll, "name": r["name"], "folder": str(top), "strips": [f.name for f in folders], "previews": previews, "frames": len(kept), "left": left, "files": len(files),
                             "bytes": sum(f["bytes"] for f in files.values()), "scans": size, "without_infrared": [told[k]["number"] for k in kept if not told[k]["infrared"]],
                             "unrepaired": [[told[k]["number"], told[k]["unrepaired"]] for k in kept if told[k]["unrepaired"]], **self._may_go(scans, folders, rows, station, size)})
        finally:
            for folder in folders:
                exports.AT_WORK.remove(folder)

    def _keys(self, scan) -> list:
        return [rollfolder.key(scan, n) for n in range(1, len(scan.windows) + 1)]

    def _room(self, top: Path, folders: list, kept: list, desk) -> None:
        need = SPARE
        for folder in folders:
            need += sum(p.stat().st_size for p in (folder / "export").rglob("*") if p.is_file())
            scan, there = self._open(folder, desk), {(f["format"], f["key"]) for f in self._there(folder)}
            for n in [n for f, n in kept if f == folder]:
                w, h = scan.final_size(n, 0)
                key = rollfolder.key(scan, n)
                need += (w * h * 6 if ("dng", key) not in there else 0) + (w * h if ("jpeg", key) not in there else 0)
        free = shutil.disk_usage(top).free
        if free < need:
            raise No(f"There is not enough room on the disk of {top}: the archive takes about {need / 1e9:.1f} GB and {free / 1e9:.1f} GB are free. The scans are where they were.")

    def _frame(self, r: dict, top: Path, scan, n: int, s: dict, key: str, number) -> tuple[str, dict]:
        """The three files of frame `n` under one name: (the name, {kind: its entry in the record}), each read again from the disk.
        A file of the frame as it is now, which was exported before, is taken when it is whole; else another is made beside it."""
        kinds = ["jpeg", "dng", *(["infrared"] if parcel.has_infrared(scan, n) else [])]
        size, expected = scan.final_size(n, s["rotation"]), None
        base, bad = rollfolder.stem(scan.dir.name, scan.labels[n - 1], number), set()
        for last in (False, False, True):
            there = {os.path.normcase(f["path"]): f for f in self._there(scan.dir) if f["key"] == key and f["path"] not in bad and not self._repaired_since(scan, n, f)}
            name, have = self._named(top.resolve(), base, kinds, there)
            made = dict(have)
            files = rollfolder.Files(scan, r, top, {n: number}, {n: name})
            todo = [k for k in ("jpeg", "dng") if k not in made]
            infrared = "infrared" in kinds and "infrared" not in made
            # the two take as long as each other and are made side by side, but not beside a scan: the scanner is not to wait for the processor
            side = ThreadPoolExecutor(1) if infrared and todo and not (self.station and self.station.snapshot().get("busy")) else None
            data = side.submit(parcel.infrared_jpeg, scan, n, s, name) if side else None
            if side:
                side.shutdown(wait=False)
            if todo:
                self.scan = scan
                while scan.export_many([n], [{"format": k, "into": top / parcel.KINDS[k][0], "of_roll": True} for k in todo], files) is None:  # another export of this strip ends first
                    self.go_on()
                    time.sleep(0.1)
                self.scan = None
                made.update({f["format"]: f for f in files.made})
                if set(todo) - set(made):  # Stop of the Export window ended it
                    raise Stopped()
            if infrared:
                data, _ = data.result() if data else parcel.infrared_jpeg(scan, n, s, name)
                path = top / "infrared" / f"{name}.jpg"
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
                    else:
                        parcel.check_jpeg(data, size if kind == "jpeg" else parcel.infrared_size(scan, n, s["rotation"]))
                return name, made
            except (ValueError, OSError) as e:
                if last or kind not in have:  # one written just now: writing it again would not make it better
                    raise ValueError(f"{Path(f['path']).name}: {e}") from None
                bad.add(f["path"])
        raise ValueError("its files could not be given one name")

    @staticmethod
    def _named(top: Path, base: str, kinds: list, there: dict) -> tuple[str, dict]:
        """The name for the files of a frame, and those of them that are there: one with its finished picture first, else the first that is free."""
        best, k = None, 1
        while True:
            name, have, free = base if k == 1 else f"{base}-v{k}", {}, 0
            k += 1
            for kind in kinds:
                path = top / parcel.KINDS[kind][0] / f"{name}.{parcel.KINDS[kind][1]}"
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

    def _whole(self, r: dict, top: Path, folders: list, desk, wanted: list, told: dict, pictures: dict, keys: dict) -> list:
        rows = []
        for folder in folders:
            scan = self._open(folder, desk)
            rows.append({"name": folder.name, "label": scan.named()["label"], **parcel.of_strip(scan), "frames": [told[f, n] for f, n in wanted if f == folder]})
        text = parcel.notes(r, rows, time.strftime("%Y-%m-%d %H:%M")).encode("utf-8-sig")
        more = len({row["name"] for row in rows}) > 1
        cells = [(f"{told[k]['number']}" + (f"   strip {folders.index(k[0]) + 1}, frame {told[k]['label']}" if more or told[k]["label"] != told[k]["number"] else ""), pictures[k], not told[k]["name"]) for k in wanted]
        of = rollfolder.checksum(repr([r["name"], [(text, left) for text, _, left in cells], [keys[k] for k in wanted]]).encode())
        sheet = parcel.contact_sheet(r["name"], f"{len(wanted)} frames, {len(folders)} strip{'' if len(folders) == 1 else 's'}, scanned {rows[0]['label']}" + (f" to {rows[-1]['label']}" if more else ""), cells, of)
        return [parcel.put(top, parcel.NOTES, text, parcel.same_notes(text)), parcel.put(top, parcel.SHEET, sheet, parcel.same_sheet(of))]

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

    def remove(self, handler, scans: Path, confirm: list, entries, reopen) -> None:
        """The scans of the parcel made last into the Recycle Bin, when everything holds (the module's docstring)."""
        made, desk = self.parcel, handler.desk
        self.parcel = None  # once: whatever happens, the next time everything is looked at anew
        if made is None or confirm != [f.name for f in made["folders"]]:
            raise No("The archive has to be created first. Nothing was moved.")
        folders, roll = made["folders"], made["roll"]
        busy = rollwork.work.state
        if busy["running"] and {f.name for f in folders} & {rollwork.framelist.folder_of(s).name for s in busy["strips"]}:
            raise No("Busy: when the dust repair of the roll is done. Nothing was moved.")
        gone = []
        self._numbered(rolls._roll(rolls.listed(scans), roll), [f for f in folders if (f / "pass.raw").is_file()], desk)  # all open, so that nothing begins on one of them below
        with strips._alone(handler, folders):
            rows = strips.listed(scans, entries())
            now = rolls._roll(rolls.listed(scans), roll)["strips"]
            if now != made["strips"]:
                raise No("The strips of the roll are not those in the archive any more. Nothing was moved.")
            _, again, _ = self._roll(scans, roll, rows)
            if again != folders:
                raise No("The strips of the roll are not those in the archive any more. Nothing was moved.")
            refused = self._may_go(scans, folders, rows, handler.station, sum(projects.folder_bytes(f) for f in folders))["refused"]
            if refused:
                raise No(f"Nothing was moved. {refused}")
            for at, (path, f) in enumerate(made["files"].items(), 1):
                self.say(text=f"Checking the archive: file {at} of {len(made['files'])}", part=at / len(made["files"]))
                self._outside(path, folders)
                what = f"{Path(path).name} (frame {f['number']})" if f["number"] else Path(path).name
                try:
                    data = rollfolder.from_disk(Path(path))
                except OSError as e:
                    raise No(f"Nothing was moved: {what} cannot be read ({e.strerror or e}).") from None
                if len(data) != f["bytes"] or rollfolder.checksum(data) != f["sha256"]:
                    raise No(f"Nothing was moved: {what} is not as it was written.")
            self.say(text="Looking at the strips once more")
            seen = {}
            for folder in folders:
                seen[folder] = _stamps(folder)
                if self._keys(self._open(folder, desk)) != made["keys"][folder]:
                    raise No(f"Nothing was moved: {self._changed(self._open(folder, desk), made['keys'][folder], made['before'][folder])} of {folder.name} changed after the archive was created. Archive the roll again.")
                if not self._copied(folder, made):
                    raise No(f"Nothing was moved: a file was exported into the strip {folder.name} after the archive was created. Archive the roll again.")
            GOING.update(folders)
            closed = []
            try:
                for folder in folders:  # all are closed, then looked at: when one cannot go, none does
                    scan = strips.held(handler, folder)
                    if scan is not None and scan.ready:
                        scan.settled()
                        scan.kept.wait(20)
                    handler.put_away(folder)
                    dust.forget(folder)
                    closed.append((folder, scan))
                scan = None
                gc.collect()
                open_ = _open_file(folders)
                if open_:
                    raise No(f"Nothing was moved: {open_} is still open, here or in another program. Try again in a moment.")
                if any(_stamps(folder) != seen[folder] for folder in folders):
                    raise No("Nothing was moved: a strip was changed at this very moment. Archive the roll again.")
                for folder in folders:
                    self.say(text=f"Moving strip {len(gone) + 1} of {len(folders)} to the Recycle Bin")
                    recycle.trash(folder)
                    gone.append(folder)
                    handler.station.forget(folder)
                    rolls.forget(scans, folder.name)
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
        rolls.undo(scans, roll)
        self.say(gone={"strips": [f.name for f in gone], "folder": made["top"]})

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
    """GET /api/rolls/finish: Finish.said. POST {"what", "id"}: "look", "make" (with "leave": [[strip, frame]...]) or "remove" (with "confirm": the
    names of the strips the person was asked about) begins; POST finish/stop."""
    if method == "GET" and not parts:
        return handler.json(finish.said())
    if method == "POST" and parts == ["stop"]:
        return handler.json({"stopping": finish.stop()})
    if method != "POST" or parts:
        return handler.json({"error": "not found"}, 404)
    body = handler.body()
    what, roll, leave, confirm = body.get("what"), body.get("id"), body.get("leave") or [], body.get("confirm")
    if what not in ("look", "make", "remove") or not isinstance(roll, str) or not isinstance(leave, list) or not all(isinstance(v, list) and len(v) == 2 for v in leave):
        raise No("Which roll, and what is to be done?", 400)
    rolls._roll(rolls.listed(scans), roll)
    rows = strips.listed(scans, entries())
    if what == "look":
        work = lambda: finish.look(scans, roll, rows, handler.desk)  # noqa: E731
    elif what == "make":
        work = lambda: finish.make(scans, roll, {(str(s), int(n)) for s, n in leave}, rows, handler.desk, handler.station)  # noqa: E731
    else:
        if finish.parcel is not None and finish.parcel["roll"] != roll:
            raise No("The archive is of another roll. Nothing was moved.")
        work = lambda: finish.remove(handler, scans, confirm, entries, handler.reopen)  # noqa: E731
    if not finish.start(what, roll, work):
        raise No("A roll is being archived already.")
    return handler.json({"started": what})
