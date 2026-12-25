"""One start of the colours for a whole roll: measured from the frames of it that the person chooses, and kept as numbers. Without
it every strip starts from its own (openscan.Scan.numbers), and nothing here does anything. Local addition (Film-scanner, 2026-12-24),
not upstream; its route is below /api/rolls (rolls.route), the page's part is static/rollstart.js. More: docs/roll-start.md.

The roll (rolls/<id>.json) says which start its strips take:
    "start": {"key", "method", "version", "numbers", "frames": [[strip, frame], ...], "strips": those of the roll then, "made"}, "start-undo": {"act", "start": the one before, "what"}
A strip keeps what its own frames are developed with (roll-start.json in its folder), so nothing that happens to the roll changes a picture:
    "roll": the key of the start of its frames ("": its own, as film-line.json has it), "stay": {frame: key} for those that start from another,
    "starts": {key: {"method", "version", "numbers"}}, "cmy": {key: {frame: the filters set on that start, put by}},
    "back": what "roll" and "stay" were before the strip was put on Measured or Standard, and "own": which of the two it was on (film-line.json),
    "undo": the same before the last act on the roll.
The filters (CMY) belong to the start they were set on, as with Scan.set_own_line: they go and come with it, and none is lost."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import NamedTuple

import numpy as np

import jsonfile  # app/jsonfile.py; its import of optiscan needs the path the editor has set
from optiscan import atomic
from optiscan.picture import chain, develop, negative

FILE, LINE, VERSION = "roll-start.json", "film-line.json", 1  # LINE: openscan.OWN_FILE
FAR = 0.12  # density by which the base of a strip lies off the middle one of its roll, in any colour, to be pointed out: perhaps another film
NUMBERS = ("auto", "low", "high", "balance", "exposure")
DEFAULT_METHOD = "measured"
_acting = threading.RLock()  # one change of a start at a time
_measuring = threading.Lock()  # the frames of one strip at a time: a start given to seven strips opens all of them anew at once
_writing = threading.RLock()  # held only while the two files of a strip are written: never while another lock is waited for


# ---- how a start is measured ----
class Method(NamedTuple):
    """`measure(pictures)`: samples of the frames, about 300 per inch -> the numbers of a film as develop.measure takes them for
    `strip` (NUMBERS). Another method is one more entry here; one that gives the same pictures other numbers is another version."""
    name: str
    version: int
    measure: object


def _measured(pictures: list) -> dict:
    """As a strip is measured (openscan.film_head, the film's own grey line), with the frames of all its strips in one. Their samples
    are reckoned back to one exposure by the scan already, so they are put together as they are: the base read in a strip without a
    clear place is up to 0.35 of density off, more than strips of one film differ (0.05)."""
    import openscan
    with openscan.ThreadPoolExecutor(openscan.workers(8.0 * 24e6)) as pool:
        return openscan.film_head(pictures, None, False, each=pool.map, own=True)


METHODS = {"measured": Method("Measured", 1, _measured)}


def key_of(method: str, version: int, numbers: dict) -> str:
    """The same numbers of the same method are the same start."""
    return hashlib.sha1(json.dumps([method, version, numbers], sort_keys=True).encode()).hexdigest()[:12]


# ---- what a strip keeps ----
def read(folder: Path) -> dict:
    doc = jsonfile.read(folder / FILE)
    return doc if isinstance(doc.get("starts"), dict) else {}


def label(doc: dict, n) -> str:
    """The key of the start of frame `n`; "" for the strip's own."""
    key = (doc.get("stay") or {}).get(str(n), doc.get("roll") or "")
    return key if key in doc.get("starts", {}) else ""


def _looks(settings) -> dict:
    return {k: v for k, v in chain.clean(settings if isinstance(settings, dict) else None).items() if k not in ("patch", "rotation", "colour_noise")}


def corrected(settings) -> bool:
    """Whether the person set anything of the look of a frame that has to do with where its colours start: a turn, a cut, the place
    looked at and the colour noise are none."""
    return _looks(settings) != _looks(None)


def _mark(settings) -> str:
    return hashlib.sha1(json.dumps(_looks(settings), sort_keys=True).encode()).hexdigest()[:12]


def _touched(doc: dict, edits: dict) -> set:
    """The frames something is kept of; every other one is as it came and goes with the strip."""
    return {str(n) for part in (edits, doc.get("stay") or {}, *(doc.get("cmy") or {}).values()) for n in part}


def arranged(doc: dict, edits: dict, roll: str, stay: dict) -> tuple:
    """(doc, {frame: filters}) with the strip on the start `roll` and the frames of `stay` on theirs: the filters of every frame
    whose start is another now are put by under the old one, those once set on the new one come back (none the first time)."""
    new = {**doc, "version": VERSION, "roll": roll, "stay": {n: k for n, k in stay.items() if k != roll}, "cmy": {k: dict(v) for k, v in (doc.get("cmy") or {}).items()}}
    cmy = {}
    for n in _touched(doc, edits) | set(stay):
        was, now = label(doc, n), label(new, n)
        if was == now:
            continue
        have = (edits.get(n) or {}).get("cmy") or [0.0, 0.0, 0.0]
        back = new["cmy"].get(now, {}).pop(n, [0.0, 0.0, 0.0])
        if any(have):
            new["cmy"].setdefault(was, {})[n] = have
        if have != back:
            cmy[n] = back
    new["cmy"] = {k: v for k, v in new["cmy"].items() if v}
    return new, cmy


def on_own(doc: dict, edits: dict, own) -> tuple:
    """(doc, {frame: filters}) with the strip's own start Measured (`own` True) or Standard, as Scan.set_own_line does it. doc["line"] is
    film-line.json (`_change` puts it there). For a strip all on its own start: filters of a start of the roll must not get among them."""
    line = doc["line"]
    if own is None or own == line["own"]:  # None: noted before "own" was
        return doc, {}
    packs, before = {n: s["cmy"] for n, s in edits.items() if isinstance(s, dict) and any(s.get("cmy") or [])}, line.get("cmy") or {}
    return {**doc, "line": {"own": own, "cmy": packs}}, {n: before.get(n, [0.0, 0.0, 0.0]) for n in set(packs) | set(before)}


def _with(edits: dict, cmy: dict) -> dict:
    return {**edits, **{n: {**(edits.get(n) or {}), "cmy": pack} for n, pack in cmy.items()}}


def renumbered(doc: dict, place: dict) -> dict:
    """The file of a strip whose frame n is frame place[n] now: after another cut, or in a scan that grew (joins.carry)."""
    def moved(of):
        return {str(place[int(n)]): v for n, v in (of or {}).items() if int(n) in place}

    def state(of):
        return {**of, **{k: moved(of[k]) for k in ("stay", "after") if k in of}}
    return {**state(doc), "cmy": {k: moved(v) for k, v in (doc.get("cmy") or {}).items()}, **{k: state(doc[k]) for k in ("back", "undo") if doc.get(k)}}


def carry(base: Path, out: Path, place: dict) -> None:
    doc = read(base)
    if doc:
        atomic.write(out / FILE, json.dumps(renumbered(doc, place), indent=1))


class Start:
    """What an open scan (openscan.Scan) has of roll-start.json, and the numbers its frames are developed with."""

    def __init__(self, folder: Path):
        self.dir, self.doc = folder, read(folder)
        self.mark = json.dumps(self.doc, sort_keys=True) if self.doc else ""  # another one: the scan open is not what its folder says (desk.same)
        self.of = {}  # frame -> the numbers it is developed with, as develop takes them
        self.cached, self.new, self.lock = None, False, threading.Lock()  # {"key-n": what is measured of frame n under that start}

    def label(self, scan, n=None) -> str:
        """The key of the start of frame `n` (None: of the strip); "" for the strip's own, which a slide and a film fed by hand always have."""
        if not self.doc or scan.positive or scan.by_hand:
            return ""
        return label(self.doc, n) if n is not None else label({**self.doc, "stay": {}}, 0)

    def offer(self, scan, n: int, picture) -> None:
        """Before frame `n` can be shown: its own three numbers and shift under the start of the roll, from `picture()`, or as the
        cache has them."""
        key = self.label(scan, n)
        if not key:
            return
        head = {k: self.doc["starts"][key]["numbers"][k] for k in NUMBERS}
        f = self._kept(scan).get(f"{key}-{n}") or self._measure(key, n, picture)
        self.of[n] = {**head, "frames": [None] * (n - 1) + [f]}
        scan.stats[n] = (f["black"], f["white"], f["pivot"])

    def _measure(self, key: str, n: int, picture) -> dict:
        head = {k: self.doc["starts"][key]["numbers"][k] for k in NUMBERS}
        self.cached[f"{key}-{n}"] = f = develop.measure([picture()], head, False, auto=True)["frames"][0]
        self.new = True
        return f

    def ahead(self, scan, pictures: dict) -> None:
        """The frames the cache does not know yet, measured on threads (0.6 s each): {frame: a function that gives its picture}."""
        import openscan
        todo = [(self.label(scan, n), n) for n in pictures]
        todo = [(key, n) for key, n in todo if key and f"{key}-{n}" not in self._kept(scan)]
        if todo:
            with _measuring, openscan.ThreadPoolExecutor(openscan.workers(8.0 * 24e6)) as pool:
                list(pool.map(lambda kn: self._measure(*kn, pictures[kn[1]]), todo))

    def _kept(self, scan) -> dict:
        with self.lock:
            if self.cached is None:
                doc = jsonfile.read(self._path(scan))
                self.cached = {k: f for k, f in (doc.get("frames") or {}).items() if isinstance(f, dict) and set(f) >= {"black", "white", "shift", "pivot"}} if doc.get("version") == VERSION else {}
            return self.cached

    @staticmethod
    def _path(scan) -> Path:
        return scan.cache / f"meta-roll-{scan.tag()}.json"

    def keep(self, scan) -> None:
        """Into the cache, once every frame is there."""
        if self.new:
            self.new = False
            atomic.write(self._path(scan), json.dumps({"version": VERSION, "frames": self.cached}))

    def strip(self, scan) -> dict:
        """The numbers of the whole strip, for the picture of the pass."""
        key = self.label(scan)
        return {**{k: self.doc["starts"][key]["numbers"][k] for k in NUMBERS}, "frames": []} if key else scan.numbers

    def tag(self, scan) -> str:
        """In the names of the pictures of the pass: "" without a start of a roll."""
        used = [self.label(scan)] + [self.label(scan, n) for n in range(1, len(scan.windows) + 1)]
        return "-r" + hashlib.sha1("|".join(used).encode()).hexdigest()[:8] if any(used) else ""

    def noted(self, scan, n: int) -> dict:
        """For the darkroom notes (parcel.of_frame)."""
        key = self.label(scan, n)
        return {"roll_start": {"key": key, **self.doc["starts"][key]}} if key else {}

    def about(self, scan) -> dict | None:
        """For the page (Scan.info): the start of the strip and of each frame; None when no roll ever gave it one."""
        return {"on": self.label(scan), "frames": {n: self.label(scan, n) for n in range(1, len(scan.windows) + 1)}} if self.doc else None


# ---- a change ----
class Busy(Exception):
    """A strip is being exported or repaired, or it is not read yet: nothing was changed."""


# the strips open in the editor: server.py puts these in place. `opened(folder)`: the scan open of it, or None; `anew(scan)`: opens it again
opened, anew = (lambda folder: None), (lambda scan: None)


def _ready(folders: list) -> None:
    """No strip that something works on: asked of all before the first is changed. One being opened (they all are for some seconds after a
    change) is waited for."""
    import strips
    until = time.time() + 60
    for folder in folders:
        while (scan := opened(folder)) is not None and not scan.ready and not scan.error and time.time() < until:
            time.sleep(0.05)
        if scan is not None and (not scan.ready and not scan.error or strips.in_use(scan)):
            raise Busy("A strip of this roll is being opened, exported or repaired. Try again when that has ended.")
    for folder in folders:
        scan = opened(folder)
        if scan is not None:
            scan.settled()  # the turns of a scan just opened are written first


def _edits(folder: Path) -> dict:
    kept = jsonfile.read(folder / "edit.json").get("frames")
    return kept if isinstance(kept, dict) else {}


def _change(folder: Path, does) -> bool:
    """`does(doc, edits)` -> the roll-start.json of the strip as `arranged` gives it, None for no change. Written together with the filters
    of edit.json: the new ones stand in roll-start.json until edit.json has them, so a stop in between loses none (`mend`). A strip
    that is open is opened anew with them."""
    scan = opened(folder)
    lock = scan.lock if scan is not None else threading.Lock()
    with lock:
        doc, edits = read(folder), scan.edits if scan is not None else _edits(folder)
        line = jsonfile.read(folder / LINE)
        if not isinstance(line.get("own"), bool):  # not kept yet: as Scan._own_line has it
            line = {"own": not any(any(s.get("cmy") or []) for s in edits.values() if isinstance(s, dict))}
        said = does({**doc, "line": line}, edits)
        if said is None:
            return False
        new, cmy = said
        new = dict(new)
        now = new.pop("line")
        if {**new, "undo": None, "back": None} == {**doc, "undo": None, "back": None} and not cmy and now == line:  # no picture changes: noted, and that is all
            if new != doc:
                atomic.write(folder / FILE, json.dumps(new, indent=1))
                if scan is not None:
                    scan.start = _same(scan.start, new)
            return False
        with _writing:
            if cmy or now != line:  # and which own start it is on: without a file that is told from the filters, which change here
                atomic.write(folder / FILE, json.dumps({**new, "set": cmy, "line": now}, indent=1))
                _set(folder, edits, cmy, now)
            atomic.write(folder / FILE, json.dumps(new, indent=1))
    if scan is not None:
        anew(scan)
    return True


def _same(start: Start, doc: dict) -> Start:
    start.doc, start.mark = doc, json.dumps(doc, sort_keys=True)
    return start


def _set(folder: Path, edits: dict, cmy: dict, line: dict | None = None) -> None:
    if line:
        atomic.write(folder / LINE, json.dumps(line, indent=1))
    for n, pack in cmy.items():
        edits[n] = {**(edits.get(n) or {}), "cmy": pack}
    atomic.write(folder / "edit.json", json.dumps({"frames": edits}, indent=1))


def mend(folder: Path) -> None:
    """The program stopped between the two files of a change: it is brought to its end before the strip is read."""
    if "set" not in read(folder):
        return
    with _writing:  # it may be at work just now: its end is waited for
        doc = read(folder)
        if "set" in doc:
            _set(folder, _edits(folder), doc["set"], doc.get("line"))
            atomic.write(folder / FILE, json.dumps({k: v for k, v in doc.items() if k not in ("set", "line")}, indent=1))


def _state(doc: dict) -> dict:
    return {"roll": doc.get("roll") or "", "stay": dict(doc.get("stay") or {}), "own": doc["line"]["own"]}


def _give(doc: dict, edits: dict, start: dict, act: str, every: bool = False, only=None) -> tuple:
    """The strip on the roll's `start`: the frames nobody has corrected; `every`: all; `only`: this frame alone. What was is kept for the undo `act`."""
    key = start["key"]
    doc = {**doc, "starts": {**doc.get("starts", {}), key: {k: start[k] for k in ("method", "version", "numbers")}}}
    before, back, first = _state(doc), doc.get("back"), {}
    if only is not None:
        new, cmy = arranged(doc, edits, before["roll"], {**before["stay"], str(only): key})
    else:
        if back:  # the strip was put on Measured or Standard: first as it was before that
            doc, first = on_own(doc, edits, back.get("own"))
            edits = _with(edits, first)
            doc, more = arranged(doc, edits, back["roll"], back["stay"])
            edits, first = _with(edits, more), {**first, **more}
        stay = {} if every else {n: label(doc, n) for n in _touched(doc, edits) if corrected(edits.get(n))}
        new, cmy = arranged(doc, edits, key, stay)
    cmy = {**first, **cmy}
    if only is None:
        new.pop("back", None)
    after = {n: _mark({**(edits.get(n) or {}), **({"cmy": cmy[n]} if n in cmy else {})}) for n in set(edits) | set(cmy)}
    new["undo"] = {"act": act, **before, "after": after, **({"back": back} if back else {})}
    return new, cmy


def _take_back(act: str):
    """The strip as it was before `act`. A frame corrected since stays as it is."""
    def does(doc, edits):
        undo = doc.get("undo") or {}
        if undo.get("act") != act:
            return None
        if undo.get("left"):  # put on Measured or Standard since: no picture changes, and what Roll would bring back is what was before the act
            return {**{k: v for k, v in doc.items() if k != "undo"}, "back": {k: undo[k] for k in ("roll", "stay", "own") if k in undo}}, {}
        since = {n for n in _touched(doc, edits) if _mark(edits.get(n)) != undo["after"].get(n, _mark(None))}
        new, cmy = arranged(doc, edits, undo["roll"], {**undo["stay"], **{n: label(doc, n) for n in since}})
        new.pop("undo", None)
        if undo.get("back"):  # it was all on its own start then, on the other one perhaps
            new, more = on_own(new, _with(edits, cmy), undo.get("own"))
            new, cmy = {**new, "back": undo["back"]}, {**cmy, **more}
        return new, cmy
    return does


def leave(folder: Path) -> bool:
    """The strip back on its own start (Measured or Standard was pressed), every frame of it; `use` brings back what was."""
    def does(doc, edits):
        if not doc or not (doc.get("roll") or doc.get("stay")):
            return None
        new, cmy = arranged(doc, edits, "", {})
        return {**new, "back": _state(doc), **({"undo": {**doc["undo"], "left": True}} if doc.get("undo") else {})}, cmy
    with _acting:
        return _change(folder, does)


def use(scans: Path, roll: dict, name: str, only=None) -> bool:
    """The strip `name` on the start of its roll: as it was before Measured or Standard was pressed, then the roll's start for the frames
    nobody has corrected. `only`: this one frame, also a corrected one."""
    import rolls
    start, folder, act = _start(roll), scans / name, f"{time.time_ns():x}"
    with _acting:
        _ready([folder])
        rolls._write(scans, roll, **{"start-undo": {"act": act, "start": start, "what": "strip" if only is None else "frame"}})
        return _change(folder, lambda doc, edits: _give(doc, edits, start, act, False, only))


def _start(roll: dict) -> dict:
    start = roll.get("start")
    if not isinstance(start, dict) or not isinstance(start.get("numbers"), dict) or not start.get("key"):
        raise ValueError("This roll has no start of its own yet.")
    return start


def _folders(scans: Path, roll: dict, names=None) -> list:
    return [scans / n for n in roll["strips"] if (names is None or n in names) and (scans / n / "pass.raw").is_file()]


def _takes(folder: Path) -> bool:
    """A slide and a film fed by hand keep their own start."""
    import openscan
    kept = opened(folder) or openscan.Scan(folder, bool(jsonfile.read(folder / "scan.json").get("mirror")))
    return not kept.positive and not kept.by_hand


def give(scans: Path, roll: dict, start: dict, every: bool, what: str) -> None:
    """`start` for the roll and its strips; the act before it can no longer be undone. The roll's file is written first: a stop in between
    leaves strips on the start they had, never one on half of it."""
    import rolls
    with _acting:
        folders = [f for f in _folders(scans, roll) if _takes(f)]
        _ready(folders)
        act = f"{time.time_ns():x}"
        rolls._write(scans, roll, start=start, **{"start-undo": {"act": act, "start": roll.get("start"), "what": what}})
        for folder in folders:
            _change(folder, lambda doc, edits: _give(doc, edits, start, act, every))


def undo(scans: Path, roll: dict) -> None:
    import rolls
    with _acting:
        last = roll.get("start-undo")
        if not isinstance(last, dict):
            raise ValueError("There is nothing to undo.")
        folders = _folders(scans, roll)
        _ready(folders)
        for folder in folders:
            _change(folder, _take_back(last["act"]))
        rolls._write(scans, roll, start=last["start"], **{"start-undo": None})


def joined(scans: Path, roll_id: str, names: list) -> None:
    """Strips that came into a roll take its start, but for frames corrected already. Never an error: the strip is in the roll, and its
    start can be chosen in Edit."""
    import sys

    import rolls
    try:
        with _acting:
            roll = next((r for r in rolls.listed(scans) if r["id"] == roll_id), None)
            if roll is None or not roll.get("start"):
                return
            start, act = _start(roll), (roll.get("start-undo") or {}).get("act", "")
            for folder in _folders(scans, roll, names):
                if _takes(folder):
                    _ready([folder])
                    _change(folder, lambda doc, edits: None if doc.get("roll") == start["key"] else _give(doc, edits, start, act, False))
    except Exception as e:
        print(f"{', '.join(names)}: not on the start of the roll: {type(e).__name__}: {e}", file=sys.stderr, flush=True)


# ---- measuring ----
def pictures(scan, wanted: list) -> list:
    """The frames of a strip to measure a roll on, one after another (a preview is 24 MB), about 300 per inch."""
    out = []
    for n in wanted:
        p = scan._preview_again(n)
        k = max(1, round(p.shape[1] * scan.dpi / max(1, scan.windows[n - 1][1] - scan.windows[n - 1][0]) / 300))
        out.append(negative.film_only(negative.binned(p, k)).astype(np.float32))
    return out


class Samples:
    """What was read of the frames while the person chooses among them: each frame once, about 1.4 MB, and the start measured last. A tick
    then costs the measuring alone, and Apply takes the very start whose line was drawn. Let go when the choosing ends (`done`), or
    after KEEP seconds in which nobody asked: the page was closed."""
    KEEP = 300.0

    def __init__(self):
        self.lock, self.of, self.last, self.timer = threading.RLock(), {}, (None, None), None  # of: (strip's folder, frame) -> (its cut and side, picture)

    def read(self, folder: Path, scan, wanted: list) -> list:
        """The pictures of the frames `wanted`, read when they are not here yet, or were of another cut."""
        import openscan
        with self.lock:
            mark = scan.tag()
            todo = [n for n in wanted if self.of.get((folder, n), (None,))[0] != mark]
            with openscan.ThreadPoolExecutor(openscan.workers(8.0 * 24e6)) as pool:
                self.of.update(((folder, n), (mark, p[0])) for n, p in zip(todo, pool.map(lambda n: pictures(scan, [n]), todo)))
            self._wait()
            return [self.of[folder, n][1] for n in wanted]

    def start(self, name, measure) -> dict:
        """`measure()`, or what it gave the last time when that was for the same `name`."""
        with self.lock:
            if self.last[0] != name:
                self.last = (name, measure())
            self._wait()
            return self.last[1]

    def _wait(self) -> None:
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(self.KEEP, self.done)
        self.timer.daemon = True
        self.timer.start()

    def done(self) -> None:
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.of, self.last, self.timer = {}, (None, None), None


samples = Samples()


def _negative(folder: Path, desk):
    """The strip in `folder`, open and read; None for a slide or a film fed by hand: they keep their own start."""
    import rollwork
    scan = rollwork.opened(folder, desk)
    until = time.time() + 120
    while not (scan.ready and scan.kept.is_set()):
        if scan.error and not scan.dropped or time.time() > until:
            raise ValueError(f"Strip {folder.name} could not be read: {scan.error or 'it took too long'}")
        time.sleep(0.05)
        scan = desk.of(folder) or scan
    return None if scan.positive or scan.by_hand else scan


def measure(scans: Path, roll: dict, chosen: list, method: str, desk) -> dict:
    """The start of the roll from the frames `chosen` ([[strip, frame], ...])."""
    how, got, used, marks = METHODS[method], [], [], []
    for name in roll["strips"]:
        wanted = sorted({n for s, n in chosen if s == name})
        scan = _negative(scans / name, desk) if wanted else None
        if scan is None:
            continue
        wanted = [n for n in wanted if n <= len(scan.windows)]
        got += samples.read(scans / name, scan, wanted)
        used += [[name, n] for n in wanted]
        marks.append((name, scan.tag(), *wanted))
    if not got:
        raise ValueError("Tick at least one frame of a colour negative.")
    head = samples.start((str(scans), method, how.version, *marks), lambda: how.measure(got))
    numbers = {k: head[k] for k in NUMBERS}
    return {"key": key_of(method, how.version, numbers), "method": method, "version": how.version, "numbers": numbers, "frames": used, "strips": list(roll["strips"]), "made": time.strftime("%Y-%m-%d %H:%M:%S")}


# ---- the plots while frames are chosen ----
POINTS = 240  # of a frame at most; the page draws fewer of each the more are ticked


def points(scans: Path, name: str, desk) -> dict:
    """{frame: [red, green, blue, red, ...]} of the strip `name`: places spread over what is measured of each frame, as 1000 times the
    logarithm of their light. The density of one is the logarithm of the film base (`line`) less that. Read once (Samples)."""
    scan, out = _negative(scans / name, desk), {}
    wanted = range(1, len(scan.windows) + 1) if scan is not None else []
    for n, p in zip(wanted, samples.read(scans / name, scan, wanted) if scan is not None else []):
        there = negative.inner(p).reshape(-1, 3)
        some = there[np.random.default_rng(n).permutation(len(there))[:POINTS]]  # the same places every time
        out[n] = np.round(1000 * np.log10(np.maximum(some, 1.0))).astype(int).reshape(-1).tolist()
    return out


def line(numbers: dict) -> dict:
    """What the plots show of the numbers of a start: the film base, and the densities of red and of blue that are grey at each density of
    green, up to the densest place measured. It is their table `balance` (develop.film_balance) as densities, nothing fitted anew."""
    low, high = np.asarray(numbers["low"]), np.asarray(numbers["high"])
    red, green, blue = np.round(np.asarray(numbers["balance"]) * np.log10(high / low), 4).T.tolist()
    return {"base": np.round(1000 * np.log10(high)).astype(int).tolist(), "green": green, "red": red, "blue": blue}


# ---- what the page is told ----
def base_of(folder: Path):
    """The base of the film as the strip itself was measured (density 0 of its three colours), from memory or its cache."""
    scan = opened(folder)
    if scan is not None and scan.numbers.get("high"):
        return None if scan.positive else scan.numbers["high"]
    for meta in sorted((folder / "app-cache").glob("meta-*-own.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        high = (jsonfile.read(meta).get("numbers") or {}).get("high")
        if isinstance(high, list) and len(high) == 3:
            return high
    return None


def far(bases: dict) -> dict:
    """{strip: how far its base lies off the middle one of the roll (density)} for those further than FAR; of two strips that differ so, both."""
    known = {s: np.log10(np.maximum(b, 1.0)) for s, b in bases.items() if b}
    if len(known) < 2:
        return {}
    middle = np.median(list(known.values()), axis=0)
    off = {s: float(np.abs(b - middle).max()) * (2 if len(known) == 2 else 1) for s, b in known.items()}
    return {s: round(v, 3) for s, v in off.items() if v > FAR}


def about(scans: Path, roll: dict) -> dict:
    """The start of a roll for the page. Nothing is opened or written for it."""
    start, strips_ = roll.get("start") if isinstance(roll.get("start"), dict) else None, {}
    folders = _folders(scans, roll)
    for folder in folders:
        scan = opened(folder)
        doc, edits = (scan.start.doc, scan.edits) if scan is not None else (read(folder), _edits(folder))
        mine = [n for n in edits if corrected(edits[n])]
        strips_[folder.name] = {"on": label({**doc, "stay": {}}, 0), "corrected": len(mine), "other": sorted(int(n) for n in mine if start and label(doc, n) != start["key"])}
    last = roll.get("start-undo")
    return {"id": roll["id"], "name": roll["name"], "start": {**{k: start[k] for k in ("key", "method", "version", "frames", "made")}, "strips": start.get("strips") or [], "called": METHODS[start["method"]].name if start["method"] in METHODS else start["method"]} if start else None,
            "strips": strips_, "far": far({f.name: base_of(f) for f in folders}), "undo": last.get("what") if isinstance(last, dict) else None}


def route(handler, method: str, parts: list, query: dict, scans: Path) -> None:
    """GET /api/rolls/start?id= or ?strip=: `about`, {"id": null} for a strip in no roll. POST {"id", "frames": [[strip, n], ...], "every", "method"}: measures and gives; .../use {"id", "strip",
    "frame"}; .../every {"id"}: the start there is for all frames, corrected ones too; .../undo {"id"}. Each answers `about` after it.
    While frames are chosen, none of which writes anything: .../points {"id", "strip"}: `points`; .../line {"id", "frames", "method"}: `line` of the start they
    would give; .../done: what was read for it is let go."""
    import rolls
    body = handler.body() if method == "POST" else query
    find = lambda: rolls._roll(rolls.listed(scans), body.get("id"))  # noqa: E731
    if method == "GET" and not parts:
        if "strip" in query and not any(query["strip"] in r["strips"] for r in rolls.listed(scans)):
            return handler.json({"id": None})
        return handler.json(about(scans, next(r for r in rolls.listed(scans) if query["strip"] in r["strips"]) if "strip" in query else find()))
    roll = find()
    if method != "POST" or parts not in ([], ["use"], ["every"], ["undo"], ["points"], ["line"], ["done"]):
        return handler.json({"error": "not found"}, 404)
    try:
        if parts == ["done"]:
            samples.done()
            return handler.json({})
        if parts == ["points"]:
            if body.get("strip") not in roll["strips"]:
                return handler.json({"error": "Which strip?"}, 400)
            return handler.json({"points": points(scans, body["strip"], handler.desk)})
        if parts in ([], ["line"]):
            chosen, how = body.get("frames"), body.get("method") or DEFAULT_METHOD
            if how not in METHODS or not isinstance(chosen, list) or not all(isinstance(c, list) and len(c) == 2 and isinstance(c[0], str) and type(c[1]) is int and c[1] > 0 for c in chosen):
                return handler.json({"error": "Which frames?"}, 400)
            start = measure(scans, roll, chosen, how, handler.desk)
            if parts:
                return handler.json(line(start["numbers"]))
            with handler.cut_lock:
                give(scans, find(), start, body.get("every") is True, "measure")
        else:
            with handler.cut_lock:
                roll = find()
                if parts == ["undo"]:
                    undo(scans, roll)
                elif parts == ["every"]:
                    give(scans, roll, _start(roll), True, "every")
                else:
                    name, only = body.get("strip"), body.get("frame")
                    if name not in roll["strips"] or not (only is None or type(only) is int and only > 0):
                        return handler.json({"error": "Which strip?"}, 400)
                    use(scans, roll, name, only)
    except Busy as e:
        return handler.json({"error": str(e)}, 409)
    except ValueError as e:
        return handler.json({"error": str(e)}, 400)
    return handler.json(about(scans, find()))
