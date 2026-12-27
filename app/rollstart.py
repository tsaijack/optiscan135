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
The filters (CMY) belong to the start they were set on, as with Scan.set_own_line: they go and come with it, and none is lost.

A start also says which of the two develops its frames have: "natural" (optiscan/picture/natural.py) for the method of that name, "classic"
(chain.py) for every other and for "". So the two live side by side, frame by frame, and nothing of this is written for a strip nobody
has put on Natural. What such a strip has more in its file:
    "starts": {OWN: {"method": "natural", "own": true, "numbers", "of"}}: its own start for Natural, measured when the strip is opened (`Start.settle`);
        "twin" in the starts of a roll: the key of the other one of the two measured from the same frames
    "tone": {develop: {frame: {"brightness", "contrast"}}}: those two belong to the develop they were set in, put by like the filters
    "left": "roll", "stay", "back" and "undo" as they are in the other develop. A turn puts these in place of those here and the other way round, and every
        act on the strip is done to both (`_act`): a frame corrected in one alone keeps its start there and not in the other.
    "with_roll": true while the develop it is in came with its roll and not by a press for this strip alone (`untouched`)."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple

import numpy as np

import filmkind  # app/filmkind.py
import jsonfile  # app/jsonfile.py; its import of optiscan needs the path the editor has set
from optiscan import atomic
from optiscan.picture import chain, develop, natural, negative

FILE, LINE, VERSION = "roll-start.json", "film-line.json", 1  # LINE: openscan.OWN_FILE
FAR = 0.12  # density by which the base of a strip lies off the middle one of its roll, in any colour, to be pointed out: perhaps another film
NUMBERS = ("auto", "low", "high", "balance", "exposure")
DEFAULT_METHOD = "measured"
CLASSIC, NATURAL = "classic", "natural"
NEW_DEVELOP = NATURAL  # what a new scan of a colour negative starts with (`CLASSIC` for the other): the one place that says it. Scans there are keep theirs
OWN = "own-natural"  # the key of a strip's own start for Natural; "" is its own for Classic
TONE = {"brightness": chain.DEFAULTS["brightness"], "contrast": chain.DEFAULTS["contrast"]}  # what belongs to a develop, beside the filters
_acting = threading.RLock()  # one change of a start at a time
_measuring = threading.Lock()  # the frames of one strip at a time: a start given to seven strips opens all of them anew at once
_writing = threading.RLock()  # held only while the two files of a strip are written: never while another lock is waited for


# ---- how a start is measured ----
class Method(NamedTuple):
    """`measure(pictures)`: samples of the frames, about 300 per inch -> the numbers of a film as develop.measure takes them for
    `strip` (NUMBERS), or for the Natural develop natural.measure_roll's. Another method is one more entry here; one that gives the same
    pictures other numbers is another version. `numbers(what measure gave)`: what is kept of it."""
    name: str
    version: int
    measure: object
    numbers: object = lambda head: {k: head[k] for k in NUMBERS}


def _measured(pictures: list) -> dict:
    """As a strip is measured (openscan.film_head, the film's own grey line), with the frames of all its strips in one. Their samples
    are reckoned back to one exposure by the scan already, so they are put together as they are: the base read in a strip without a
    clear place is up to 0.35 of density off, more than strips of one film differ (0.05)."""
    import openscan
    with openscan.ThreadPoolExecutor(openscan.workers(8.0 * 24e6)) as pool:
        return openscan.film_head(pictures, None, False, each=pool.map, own=True)


METHODS = {"measured": Method("Measured", 1, _measured), NATURAL: Method("Natural", natural.VERSION, natural.measure_roll, natural.numbers_of)}
METHOD_OF = {CLASSIC: DEFAULT_METHOD, NATURAL: NATURAL}


def key_of(method: str, version: int, numbers: dict) -> str:
    """The same numbers of the same method are the same start."""
    return hashlib.sha1(json.dumps([method, version, numbers], sort_keys=True).encode()).hexdigest()[:12]


# ---- what a strip keeps ----
def read(folder: Path, read=jsonfile.read) -> dict:
    """`read`: jsonfile.kept for who writes the file again."""
    doc = read(folder / FILE)
    return doc if isinstance(doc.get("starts"), dict) else {}


def label(doc: dict, n) -> str:
    """The key of the start of frame `n`; "" for the strip's own."""
    key = (doc.get("stay") or {}).get(str(n), doc.get("roll") or "")
    return key if key in doc.get("starts", {}) else ""


def develops(doc: dict, key: str) -> str:
    """The develop of the frames on the start `key`."""
    return NATURAL if key and (doc.get("starts") or {}).get(key, {}).get("method") == NATURAL else CLASSIC


def scanned(base: Path | None) -> dict:
    """For the scan.json of a scan just made: how it is developed. `base`: the scan whose other frames it takes over, whose frames then stay
    as they came. Classic is not written: it is what a scan without the line has."""
    said = NEW_DEVELOP if base is None else jsonfile.read(base / "scan.json").get("develop")
    return {"develop": NATURAL} if said == NATURAL else {}


def _looks(settings) -> dict:
    return {k: v for k, v in chain.clean(settings if isinstance(settings, dict) else None).items()
            if k not in ("patch", "rotation", "colour_noise") and (k != "auto_neutral" or v != chain.DEFAULTS[k])}


def corrected(settings) -> bool:
    """Whether the person set anything of the look of a frame that has to do with where its colours start: a turn, a cut, the place
    looked at and the colour noise are none."""
    return _looks(settings) != _looks(None)


def _mark(settings) -> str:
    return hashlib.sha1(json.dumps(_looks(settings), sort_keys=True).encode()).hexdigest()[:12]


def _touched(doc: dict, edits: dict) -> set:
    """The frames something is kept of; every other one is as it came and goes with the strip."""
    return {str(n) for part in (edits, doc.get("stay") or {}, *(doc.get("cmy") or {}).values(), *(doc.get("tone") or {}).values()) for n in part}


def arranged(doc: dict, edits: dict, roll: str, stay: dict) -> tuple:
    """(doc, {frame: the settings that change}) with the strip on the start `roll` and the frames of `stay` on theirs: the filters of every frame
    whose start is another now are put by under the old one, those once set on the new one come back (none the first time); its brightness
    and contrast likewise when the other start is of the other develop."""
    new = {**doc, "version": VERSION, "roll": roll, "stay": {n: k for n, k in stay.items() if k != roll}, "cmy": {k: dict(v) for k, v in (doc.get("cmy") or {}).items()}}
    tone, changes = {k: dict(v) for k, v in (doc.get("tone") or {}).items()}, {}
    for n in _touched(doc, edits) | set(stay):
        was, now = label(doc, n), label(new, n)
        if was == now:
            continue
        have = (edits.get(n) or {}).get("cmy") or [0.0, 0.0, 0.0]
        back = new["cmy"].get(now, {}).pop(n, [0.0, 0.0, 0.0])
        if any(have):
            new["cmy"].setdefault(was, {})[n] = have
        if have != back:
            changes[n] = {"cmy": back}
        was, now = develops(new, was), develops(new, now)
        if was != now:
            have = {k: (edits.get(n) or {}).get(k, usual) for k, usual in TONE.items()}
            back = tone.get(now, {}).pop(n, TONE)
            if have != TONE:
                tone.setdefault(was, {})[n] = have
            if have != back:
                changes[n] = {**changes.get(n, {}), **back}
    new["cmy"] = {k: v for k, v in new["cmy"].items() if v}
    new["tone"] = {k: v for k, v in tone.items() if v}
    if not new["tone"]:
        del new["tone"]
    return new, changes


def on_own(doc: dict, edits: dict, own) -> tuple:
    """(doc, {frame: {"cmy": filters}}) with the strip's own start for Classic Measured (`own` True) or Standard, as Scan.set_own_line does it. doc["line"]
    is film-line.json (`_change` puts it there). Only the filters set on that start change places with those of the other one, wherever they are: in
    `edits` for a frame that is on it, put by in doc["cmy"] for one on a start of the roll or on Natural."""
    line = doc["line"]
    if own is None or own == line["own"]:  # None: noted before "own" was
        return doc, {}
    before, put, packs, changes = line.get("cmy") or {}, dict((doc.get("cmy") or {}).get("", {})), {}, {}
    for n in _touched(doc, edits) | set(before):
        there = not label(doc, n)
        have, back = (edits.get(n) or {}).get("cmy") if there else put.pop(n, None), before.get(n, [0.0, 0.0, 0.0])
        if any(have or []):
            packs[n] = have
        if there and (n in packs or n in before):
            changes[n] = {"cmy": back}
        elif any(back):
            put[n] = back
    return {**doc, "line": {"own": own, "cmy": packs}, "cmy": {**{k: v for k, v in (doc.get("cmy") or {}).items() if k}, **({"": put} if put else {})}}, changes


def _with(edits: dict, changes: dict) -> dict:
    return {**edits, **{n: {**(edits.get(n) or {}), **change} for n, change in changes.items()}}


def renumbered(doc: dict, place: dict) -> dict:
    """The file of a strip whose frame n is frame place[n] now: after another cut, or in a scan that grew (joins.carry)."""
    def moved(of):
        return {str(place[int(n)]): v for n, v in (of or {}).items() if int(n) in place}

    def state(of):
        return {**of, **{k: moved(of[k]) for k in ("stay", "after") if k in of}, **{k: state(of[k]) for k in ("back", "undo", "left") if of.get(k)}}
    return {**state(doc), **{k: {of: moved(v) for of, v in (doc.get(k) or {}).items()} for k in ("cmy", "tone") if k == "cmy" or k in doc}}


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
        """The key of the start of frame `n` (None: of the strip); "" for the strip's own, which a slide and a film fed by hand always have.
        A black and white film has no Natural either."""
        if not self.doc or scan.positive or scan.by_hand:
            return ""
        key = label(self.doc, n) if n is not None else label({**self.doc, "stay": {}}, 0)
        return "" if key and (scan.film != "colour" and develops(self.doc, key) == NATURAL or not self.doc["starts"][key]["numbers"]) else key

    def named(self, scan, n=None) -> str:
        """The same for the names of cache files: a strip's own start keeps its key when it is measured anew, its numbers are others."""
        key = self.label(scan, n)
        return key if key != OWN else f"{key}-" + key_of(NATURAL, natural.VERSION, self.doc["starts"][key]["numbers"])

    def is_natural(self, scan, n=None) -> bool:
        return develops(self.doc, self.label(scan, n)) == NATURAL

    def wants_natural(self, scan) -> bool:
        """Whether a frame is on Natural, or would be were the film a colour negative: its pictures are others then."""
        return any(develops(self.doc, label(self.doc, n)) == NATURAL for n in range(1, len(scan.windows) + 1)) or not self.doc and jsonfile.read(self.dir / "scan.json").get("develop") == NATURAL

    def settle(self, scan, previews: dict) -> None:
        """Before any frame can be shown: the strip's own start for Natural, measured when it is needed and not there, or of another cut. For a new scan
        that begins with it (scan.json "develop"), its first opening."""
        if scan.film != "colour" or scan.by_hand or not previews:
            return
        doc = self.doc or first(self.dir)
        used, of = {label(doc, n) for n in range(0, len(scan.windows) + 1)}, f"{scan.tag()}-{natural.VERSION}"
        if OWN not in used or doc["starts"][OWN].get("of") == of and doc["starts"][OWN]["numbers"]:
            return
        try:
            pictures = scan.film_pictures() or [_about_300(scan._measured_on(n, p)(), scan, n) for n, p in sorted(previews.items())]
            entry = {**_blank(), "numbers": natural.numbers_of(natural.measure_roll(pictures)), "of": of}
        except ValueError as e:  # nothing to measure: the strip opens as Classic, and is asked again the next time
            print(f"{self.dir.name}: not developed as Natural: {e}", file=sys.stderr, flush=True)
            return
        with _writing:
            doc = read(self.dir) or doc  # as it is by now
            doc = {**doc, "starts": {**doc["starts"], OWN: entry}}
            if not scan.dropped:
                atomic.write(self.dir / FILE, json.dumps(doc, indent=1))
        _same(self, doc)

    def offer(self, scan, n: int, picture) -> None:
        """Before frame `n` can be shown: its own three numbers and shift under the start of the roll, from `picture()`, or as the
        cache has them."""
        key = self.label(scan, n)
        if not key:
            return
        head = self.head(key)
        f = self._kept(scan).get(f"{self.named(scan, n)}-{n}") or self._measure(scan, key, n, picture)
        self.of[n] = {**head, "frames": [None] * (n - 1) + [f]}
        if "pivot" in f:  # Natural has none of the three
            scan.stats[n] = (f["black"], f["white"], f["pivot"])

    def head(self, key: str) -> dict:
        """The numbers of the start `key` as develop takes them, without its frames."""
        numbers = self.doc["starts"][key]["numbers"]
        return dict(numbers) if develops(self.doc, key) == NATURAL else {k: numbers[k] for k in NUMBERS}

    def _measure(self, scan, key: str, n: int, picture) -> dict:
        head = self.head(key)
        f = natural.measure_frame(picture(), head) if develop.natural_of(head) else develop.measure([picture()], head, False, auto=True)["frames"][0]
        self.cached[f"{self.named(scan, n)}-{n}"] = f
        self.new = True
        return f

    def ahead(self, scan, pictures: dict) -> None:
        """The frames the cache does not know yet, measured on threads (0.6 s each): {frame: a function that gives its picture}."""
        import openscan
        todo = [(self.label(scan, n), n) for n in pictures]
        todo = [(key, n) for key, n in todo if key and f"{self.named(scan, n)}-{n}" not in self._kept(scan)]
        if todo:
            with _measuring, openscan.ThreadPoolExecutor(openscan.workers(8.0 * 24e6)) as pool:
                list(pool.map(lambda kn: self._measure(scan, *kn, pictures[kn[1]]), todo))

    def _kept(self, scan) -> dict:
        with self.lock:
            if self.cached is None:
                doc = jsonfile.read(self._path(scan))
                self.cached = {k: f for k, f in (doc.get("frames") or {}).items() if isinstance(f, dict) and (set(f) >= {"black", "white", "shift", "pivot"} or set(f) == {"shift", "slope"})} if doc.get("version") == VERSION else {}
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
        if not key:
            return scan.numbers
        head = {**self.head(key), "frames": []}
        if develop.natural_of(head):  # one frame that stands for all: between them
            mine = [of["frames"][-1] for of in list(self.of.values()) if develop.natural_of(of)]
            head["frames"] = [{k: float(np.mean([f[k] for f in mine])) for k in ("shift", "slope")}] if mine else [{"shift": 0.0, "slope": 1.0}]
        return head

    def tag(self, scan) -> str:
        """In the names of the pictures of the pass: "" without a start of a roll."""
        used = [self.named(scan)] + [self.named(scan, n) for n in range(1, len(scan.windows) + 1)]
        return "-r" + hashlib.sha1("|".join(used).encode()).hexdigest()[:8] if any(used) else ""

    def noted(self, scan, n: int) -> dict:
        """For the darkroom notes (parcel.of_frame)."""
        key = self.label(scan, n)
        return {"roll_start": {"key": key, **self.doc["starts"][key]}} if key else {}

    def about(self, scan) -> dict | None:
        """For the page (Scan.info): the start of the strip and of each frame that is one of its roll, "" for the strip's own in either develop;
        None when it never had any but its own for Classic."""
        of_roll = lambda key: "" if key == OWN else key  # noqa: E731
        return {"on": of_roll(self.label(scan)), "frames": {n: of_roll(self.label(scan, n)) for n in range(1, len(scan.windows) + 1)}} if self.doc else None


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


def _edits(folder: Path, read=jsonfile.read) -> dict:
    kept = read(folder / "edit.json").get("frames")
    return kept if isinstance(kept, dict) else {}


def _change(folder: Path, does) -> bool:
    """`does(doc, edits)` -> the roll-start.json of the strip as `arranged` gives it, None for no change. Written together with the filters
    of edit.json: the new ones stand in roll-start.json until edit.json has them, so a stop in between loses none (`mend`). A strip
    that is open is opened anew with them."""
    scan = opened(folder)
    lock = scan.lock if scan is not None else threading.Lock()
    with lock:
        there = scan is not None and getattr(scan, "unread", None) is None  # one that could not be read when it was opened has none of its settings
        doc, edits = read(folder, jsonfile.kept) or first(folder), scan.edits if there else _edits(folder, jsonfile.kept)
        line = jsonfile.kept(folder / LINE)
        if not isinstance(line.get("own"), bool):  # not kept yet: as Scan._own_line has it
            line = {"own": not any(any(s.get("cmy") or []) for s in edits.values() if isinstance(s, dict))}
        said = does({**doc, "line": line}, edits)
        if said is None:
            return False
        new, cmy = said
        new = dict(new)
        now = new.pop("line")
        loose = {"undo": None, "back": None, "left": None, "with_roll": None}
        if {**new, **loose} == {**doc, **loose} and not cmy and now == line:  # no picture changes: noted, and that is all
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


def _set(folder: Path, edits: dict, changes: dict, line: dict | None = None) -> None:
    if line:
        atomic.write(folder / LINE, json.dumps(line, indent=1))
    for n, change in changes.items():
        edits[n] = {**(edits.get(n) or {}), **(change if isinstance(change, dict) else {"cmy": change})}  # filters alone: written before 2026-12-26
    atomic.write(folder / "edit.json", json.dumps({"frames": edits}, indent=1))


def mend(folder: Path) -> None:
    """The program stopped between the two files of a change: it is brought to its end before the strip is read."""
    if "set" not in read(folder):
        return
    with _writing:  # it may be at work just now: its end is waited for
        doc = read(folder, jsonfile.kept)
        if "set" in doc:
            _set(folder, _edits(folder, jsonfile.kept), doc["set"], doc.get("line"))
            atomic.write(folder / FILE, json.dumps({k: v for k, v in doc.items() if k not in ("set", "line")}, indent=1))


def _labels(of: dict) -> dict:
    return {"roll": of.get("roll") or "", "stay": dict(of.get("stay") or {})}


def _state(doc: dict) -> dict:
    return {**_labels(doc), "own": doc["line"]["own"]}


def _merged(first: dict, more: dict) -> dict:
    return {**first, **{n: {**first.get(n, {}), **change} for n, change in more.items()}}


def first(folder: Path) -> dict:
    """What roll-start.json would say of a strip that has none yet: something for a new scan that begins with Natural alone."""
    if jsonfile.read(folder / "scan.json").get("develop") != NATURAL:
        return {}
    return {"version": VERSION, "roll": OWN, "stay": {}, "starts": {OWN: _blank()}, "cmy": {}} if filmkind.of(folder) == "colour" else {}


def _blank() -> dict:
    """A strip's own start for Natural before it is measured (`Start.settle`)."""
    return {"method": NATURAL, "version": natural.VERSION, "own": True, "numbers": None, "of": ""}


def _entries(start: dict) -> dict:
    """What a strip keeps of the start of its roll: {key: numbers}, both when it has a twin."""
    pair = [start] + ([start["twin"]] if start.get("twin") else [])
    return {s["key"]: {**{k: s[k] for k in ("method", "version", "numbers")}, **({"twin": pair[1 - i]["key"]} if len(pair) == 2 else {})} for i, s in enumerate(pair)}


def _facing(start: dict, to: str) -> dict:
    """The start of a roll with the one of its twins first that is of the develop `to`; as it is when it has none (`_fits`)."""
    if _fits(start, to) or not start.get("twin"):
        return start
    mine = ("key", "method", "version", "numbers")
    return {**start, **{k: start["twin"][k] for k in mine}, "twin": {k: start[k] for k in mine}}


def _fits(start: dict, to: str) -> bool:
    return (start["method"] == NATURAL) == (to == NATURAL)


def developed(doc: dict) -> str:
    """The develop of the strip: that of all its frames."""
    return develops(doc, doc.get("roll") or "")


# ---- the two develops of one strip ----
def _view(doc: dict) -> dict:
    """What a strip has for each develop by itself, beside the filters and tones, which are put by under their start and develop."""
    return {**_labels(doc), **{k: doc[k] for k in ("back", "undo") if doc.get(k)}}


def _new_view(starts: dict, doc: dict, to: str, edits: dict, after: dict) -> dict:
    """That of a strip that comes to the develop `to` for the first time: for every start its twin, or the strip's own where it has none. `edits`: its
    settings, `after`: the same in the other develop."""
    def other(key: str) -> str:
        key = key if key in starts else ""
        if develops({"starts": starts}, key) == to:
            return key
        twin = starts.get(key, {}).get("twin")
        return twin if twin in starts else OWN if to == NATURAL else ""

    def state(of: dict) -> dict:
        roll = other(of.get("roll") or "")
        out = {**of, "roll": roll, "stay": {n: k for n, k in ((n, other(k)) for n, k in (of.get("stay") or {}).items()) if k != roll}}
        if "after" in of:  # nobody has corrected a frame in this develop yet, but for what belongs to both
            none = _mark(None)
            now = {n: m if (m := of["after"].get(n, none)) != _mark(edits.get(n)) and corrected(after.get(n)) else _mark(after.get(n)) for n in {*of["after"], *edits, *after}}
            out["after"] = {n: m for n, m in now.items() if m != none}
        return {**out, **({"back": state(of["back"])} if of.get("back") else {})}
    return {**state(_labels(doc)), **{k: state(doc[k]) for k in ("back", "undo") if doc.get(k)}}


def _turned(doc: dict, edits: dict, to: str, more: dict) -> tuple | None:
    """The strip with every frame in the develop `to`, as it was left there; None when it is in it. There and back without anything between gives the
    very same "roll", "stay", "back" and "undo". `more`: starts of the roll it may not have yet (`_entries`)."""
    if developed(doc) == to:
        return None
    starts, was = {OWN: _blank(), **doc.get("starts", {}), **more}, _view(doc)
    doc = {**doc, "starts": starts}
    at = _labels(doc["left"] if doc.get("left") else _new_view(starts, _labels(doc), to, {}, {}))
    new, changes = arranged(doc, edits, at["roll"], at["stay"])
    there = doc.get("left") or _new_view(starts, doc, to, edits, _with(edits, changes))
    return {**{k: v for k, v in new.items() if k not in ("back", "undo", "with_roll")}, **there, "left": was}, changes


def _with_roll(said: tuple | None, doc: dict | None = None) -> tuple | None:
    """What `_turned` gives, of a strip that goes with its roll. `doc`: the strip as it is, when a press for the whole roll finds it in that develop already: put
    there by a press for it alone, it goes with the roll from now on like the others."""
    if said is None and doc and doc.get("left") and doc.get("with_roll") is not True:
        said = doc, {}
    return said and ({**said[0], "with_roll": True}, said[1])


def untouched(doc: dict, edits: dict) -> bool:
    """Whether nobody worked on the strip: no frame corrected, no start chosen for it, and it is in the develop it came with or its roll gave it."""
    sides = [doc, doc.get("left") or {}]
    return (not any(corrected(s) for s in edits.values()) and not any(side.get("stay") or side.get("back") for side in sides)
            and not any((doc.get(k) or {}) for k in ("cmy", "tone")) and (not doc.get("left") or doc.get("with_roll") is True))


def _act(does):
    """An act on a strip for `_change`: `does(doc, edits)` in the develop the strip is in, and the same thought through in the other one if it has ever
    been there, where other frames may be corrected: so the way back to it, by a turn or by the undo after one, is as if the act had been done there.
    `does` gives None for a side it changes nothing of; the other one is asked all the same.
    Which of Measured and Standard the strip is on (film-line.json) is Classic's alone: its side says it, in use or not (`_own_too`)."""
    def twice(doc: dict, edits: dict) -> tuple | None:
        said = does(doc, edits)
        if OWN not in (doc.get("starts") or {}):
            return said
        there, changes = _turned(doc, edits, CLASSIC if developed(doc) == NATURAL else NATURAL, {})
        other = does(there, _with(edits, changes))
        if said is None and other is None:
            return None
        (there, _), (new, changes) = other or (there, {}), said or (doc, {})
        if developed(new) == NATURAL:
            new, _ = on_own(new, _with(edits, changes), there["line"]["own"])  # no frame is on Classic's own start here: what is put by changes over
        return {**new, "starts": {**there["starts"], **new["starts"]}, "left": _view(there)}, changes
    return twice


def _own_too(doc: dict, edits: dict, own) -> tuple:
    """`on_own` by an act on the side of Classic; Natural knows nothing of the two."""
    return (doc, {}) if developed(doc) == NATURAL else on_own(doc, edits, own)


def _give(doc: dict, edits: dict, start: dict, act: str, every: bool = False, only=None) -> tuple:
    """The strip on the roll's `start`, on the one of its twins that is of the develop the strip is in: the frames nobody has corrected; `every`: all;
    `only`: this frame alone. Without one of that develop no frame takes it. What was is kept for the undo `act`."""
    start = _facing(start, developed(doc))
    key = start["key"] if _fits(start, developed(doc)) else None
    doc = {**doc, "starts": {**doc.get("starts", {}), **_entries(start)}}
    before, back, first = _state(doc), doc.get("back"), {}
    if back and only is None:  # the strip was put on Measured or Standard: first as it was before that
        doc, first = _own_too(doc, edits, back.get("own"))
        edits = _with(edits, first)
        doc, more = arranged(doc, edits, back["roll"], back["stay"])
        edits, first = _with(edits, more), _merged(first, more)
    if key is None:
        roll, stay = doc.get("roll") or "", dict(doc.get("stay") or {})
    elif only is not None:
        roll, stay = before["roll"], {**before["stay"], str(only): key}
    else:
        roll, stay = key, {} if every else {n: label(doc, n) for n in _touched(doc, edits) if corrected(edits.get(n))}
    new, cmy = arranged(doc, edits, roll, stay)
    cmy = _merged(first, cmy)
    if only is None:
        new.pop("back", None)
    after = {n: _mark({**(edits.get(n) or {}), **cmy.get(n, {})}) for n in set(edits) | set(cmy)}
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
            new, more = _own_too(new, _with(edits, cmy), undo.get("own"))
            new, cmy = {**new, "back": undo["back"]}, _merged(cmy, more)
        return new, cmy
    return _act(does)


def leave(folder: Path) -> bool:
    """The strip back on its own start (Measured or Standard was pressed), every frame of it, in both develops; `use` brings back what was. Nothing when
    the develop in use is on it already: a button that is lit changes nothing, also not where nobody sees it."""
    def there(doc):
        return (doc.get("roll") or "") == (OWN if developed(doc) == NATURAL else "") and not doc.get("stay")

    def does(doc, edits):
        if there(doc):
            return None
        own = OWN if developed(doc) == NATURAL else ""
        new, cmy = arranged({"starts": {}, **doc}, edits, own, {})
        return {**new, "back": _state(doc), **({"undo": {**doc["undo"], "left": True}} if doc.get("undo") else {})}, cmy
    with _acting:
        return _change(folder, lambda doc, edits: None if there(doc) else _act(does)(doc, edits))


def show(picture: Path) -> None:
    """The list of the Rolls page shows the newest small picture of a strip (strips.picture): this one, which was kept from before, after the strip
    came back from another develop, start or kind of film."""
    if any(p.stat().st_mtime > picture.stat().st_mtime for p in picture.parent.glob("strip-*.jpg")):
        os.utime(picture)


def follows(folder: Path, roll: dict) -> bool:
    """Whether a frame of the strip starts from the start its roll has now, by either of its keys, or would after Roll, the undo or a turn."""
    doc, start = read(folder), roll.get("start")
    states = [of for side in (doc, doc.get("left") or {}) for of in (side, side.get("back"), side.get("undo"), (side.get("undo") or {}).get("back")) if of]
    return bool(start) and any(key in _entries(start) for of in states for key in (of.get("roll"), *(of.get("stay") or {}).values()))


def turn(scans: Path, folders: list, to: str, roll: dict | None = None, every: bool = False) -> bool:
    """The strips of `folders` in the develop `to`, every frame of them; each develop has its own filters, brightness and contrast. `roll`: the
    one they are in; `every`: all of it, as it is by now, and strips that join it later: the roll remembers it (app/rollkeeps.py). A film that is not a colour negative has no Natural: it stays as it is, also
    one that was on it when its film was called another. Whether anything changed."""
    import rolls
    with _acting:
        every = every and roll is not None
        if every:
            roll = _now(scans, roll)
            folders = _folders(scans, roll)
        start = roll.get("start") if roll else None
        folders = [f for f in folders if _takes(f, turn=True)]
        _ready(folders)
        if every:
            start = _facing(start, to) if start else start
            rolls.note(scans, roll["id"], develop=to, start=start)
        of_roll = _with_roll if every else lambda said, doc: said
        return any([_change(f, lambda doc, edits: of_roll(_turned(doc, edits, to, _entries(start) if start else {}), doc)) for f in folders])


def _now(scans: Path, roll: dict) -> dict:
    """The roll as its file says by now, asked with `_acting` held: a strip that joined since is in it."""
    import rolls
    return next((r for r in rolls.listed(scans) if r["id"] == roll["id"]), roll)


def both(scans: Path, roll: dict, desk) -> None:
    """The start of a roll with both develops in it: one from before there were two is measured once more for the other, from the same frames. It
    stays as it is when these frames are not there any more. Opens strips: not to be called while Handler.cut_lock is held."""
    import rolls
    start = roll.get("start")
    if not start or start.get("twin") or not any(_takes(f) for f in _folders(scans, roll)):
        return
    try:
        other = measure(scans, roll, start["frames"], METHOD_OF[CLASSIC if start["method"] == NATURAL else NATURAL], desk)
    except (KeyError, ValueError, OSError) as e:
        print(f"{roll.get('name')}: the start of the roll was not measured for the other develop: {e}", file=sys.stderr, flush=True)
        return
    start = {**start, "twin": {k: other[k] for k in ("key", "method", "version", "numbers")}}
    with _acting:
        now = next((r for r in rolls.listed(scans) if r["id"] == roll["id"]), None)
        if now and (now.get("start") or {}).get("key") == start["key"]:
            rolls.note(scans, now["id"], start=start)


def use(scans: Path, roll: dict, name: str, only=None) -> bool:
    """The strip `name` on the start of its roll: as it was before Measured or Standard was pressed, then the roll's start for the frames
    nobody has corrected. `only`: this one frame, also a corrected one. The develop stays (ValueError when the start has none for it)."""
    import rolls
    start, folder, act = _start(roll), scans / name, f"{time.time_ns():x}"
    with _acting:
        _ready([folder])
        to = developed(read(folder) or first(folder))
        if not _fits(_facing(start, to), to):
            raise ValueError(f"The start of this roll could not be measured for {to.capitalize()}. Choose its frames again.")
        rolls.note(scans, roll["id"], **{"start-undo": {"act": act, "start": start, "what": "strip" if only is None else "frame"}})
        return _change(folder, _act(lambda doc, edits: _give(doc, edits, start, act, False, only)))


def _start(roll: dict) -> dict:
    start = roll.get("start")
    if not isinstance(start, dict) or not isinstance(start.get("numbers"), dict) or not start.get("key"):
        raise ValueError("This roll has no start of its own yet.")
    return start


def _folders(scans: Path, roll: dict, names=None) -> list:
    return [scans / n for n in roll["strips"] if (names is None or n in names) and (scans / n / "pass.raw").is_file()]


def _takes(folder: Path, turn: bool = False) -> bool:
    """A slide and a film fed by hand keep their own start. `turn`: whether it may go to the other develop, which a colour negative alone has."""
    import openscan
    kept = opened(folder) or openscan.Scan(folder, bool(jsonfile.read(folder / "scan.json").get("mirror")))
    return not kept.positive and not kept.by_hand and (kept.film == "colour" or not turn)


def give(scans: Path, roll: dict, start: dict, every: bool, what: str) -> None:
    """`start` for the roll and its strips; the act before it can no longer be undone. The roll's file is written first: a stop in between
    leaves strips on the start they had, never one on half of it. No strip changes its develop by it: each takes the twin of its own, and one the
    start could not be measured for stays as it is."""
    import rolls
    with _acting:
        roll = _now(scans, roll)
        folders = [f for f in _folders(scans, roll) if _takes(f)]
        _ready(folders)
        act = f"{time.time_ns():x}"
        rolls.note(scans, roll["id"], start=start, **{"start-undo": {"act": act, "start": roll.get("start"), "what": what}})
        for folder in folders:
            _change(folder, lambda doc, edits: _act(lambda *a: _give(*a, start, act, every))(doc, edits) if _fits(_facing(start, developed(doc)), developed(doc)) else None)


def undo(scans: Path, roll: dict) -> None:
    import rolls
    with _acting:
        roll = _now(scans, roll)
        last = roll.get("start-undo")
        if not isinstance(last, dict):
            raise ValueError("There is nothing to undo.")
        folders = _folders(scans, roll)
        _ready(folders)
        for folder in folders:
            _change(folder, _take_back(last["act"]))
        rolls.note(scans, roll["id"], start=last["start"], **{"start-undo": None})


WAITS, FOR = 3.0, 1200.0  # seconds between two tries when a strip that joined is at work, and until it is given up


def joined(scans: Path, roll_id: str, names: list, again: dict | None = None) -> None:
    """Strips that came into a roll take its start, but for frames corrected already, and one that nobody worked on yet takes the develop said for the whole
    roll (rollkeeps.develop). Of a roll for which nothing was said a strip keeps the one it has: a new scan the one all of them begin with, an older one goes to
    Natural only when the start of the roll is of that. Never an error: the strip is in the roll, and both can be chosen in Edit. One that is repaired or
    exported just now follows when that has ended (`again`: {strip: what it was then}), unless its start or develop was changed by hand meanwhile. The roll
    has such strips in its file till then ("late", as in `again`), so that they follow after the program was closed too (`late`)."""
    import rollkeeps
    import rolls
    try:
        with _acting:
            roll = next((r for r in rolls.listed(scans) if r["id"] == roll_id), None)
            if roll is None or not roll.get("start") and not rollkeeps.develop(roll):
                return
            start, act = _start(roll) if roll.get("start") else None, (roll.get("start-undo") or {}).get("act", "")
            to = rollkeeps.develop(roll) or (NATURAL if start["method"] == NATURAL else None)

            def takes(doc, edits):  # a side that has it already (the strip was in this roll before) keeps all as it is
                return None if doc.get("roll") in _entries(start) else _give(doc, edits, start, act)

            def comes(doc, edits, colour):
                there = colour and to and untouched(doc, edits) and _with_roll(_turned(doc, edits, to, _entries(start) if start else {})) or None
                doc, turned = there or (doc, {})
                if start is None or not _fits(_facing(start, developed(doc)), developed(doc)):
                    return there
                said = _act(takes)(doc, _with(edits, turned))
                return (said[0], _merged(turned, said[1])) if said else there
            later = {}
            for folder in _folders(scans, roll, names):
                if again is not None and again["of"].get(folder.name) != read(folder):
                    continue
                if _takes(folder):
                    try:
                        _ready([folder])
                    except Busy:
                        later[folder.name] = read(folder)
                        continue
                    colour = _takes(folder, turn=True)
                    _change(folder, lambda doc, edits: comes(doc, edits, colour))
            waiting = roll["late"] if isinstance(roll.get("late"), dict) else {}
            still = {**{n: of for n, of in waiting.items() if n in roll["strips"] and n not in names}, **later}
            if still != waiting:
                rolls.note(scans, roll_id, late=still)
        until = again["until"] if again is not None else time.time() + FOR
        if later and time.time() < until:
            timer = threading.Timer(WAITS, joined, (scans, roll_id, list(later), {"of": later, "until": until}))
            timer.daemon = True
            timer.start()
    except Exception as e:
        print(f"{', '.join(names)}: does not follow its roll: {type(e).__name__}: {e}", file=sys.stderr, flush=True)


def late(scans: Path) -> None:
    """When the program begins: the strips that joined a roll while they were at work, and it was closed before they could follow."""
    import rolls
    for roll in rolls.listed(scans):
        if isinstance(roll.get("late"), dict) and roll["late"]:
            joined(scans, roll["id"], list(roll["late"]), {"of": roll["late"], "until": time.time() + FOR})


# ---- measuring ----
def pictures(scan, wanted: list) -> list:
    """The frames of a strip to measure a roll on, one after another (a preview is 24 MB), about 300 per inch."""
    return [_about_300(scan._preview_again(n), scan, n) for n in wanted]


def _about_300(p: np.ndarray, scan, n: int) -> np.ndarray:
    k = max(1, round(p.shape[1] * scan.dpi / max(1, scan.windows[n - 1][1] - scan.windows[n - 1][0]) / 300))
    return negative.film_only(negative.binned(p, k)).astype(np.float32)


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


def measure(scans: Path, roll: dict, chosen: list, method: str, desk, twin: bool = False, plot: bool = False) -> dict:
    """The start of the roll from the frames `chosen` ([[strip, frame], ...]). `twin`: with the one for the other develop beside it; `plot`: the
    line of it instead (`line`, `grey_line`)."""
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
    numbers = how.numbers(head)
    if plot:
        return line(numbers) if method != NATURAL else grey_line(head, used)
    other = {}
    if twin:
        name = METHOD_OF[CLASSIC if method == NATURAL else NATURAL]
        try:
            also = METHODS[name].numbers(METHODS[name].measure(got))
            other["twin"] = {"key": key_of(name, METHODS[name].version, also), "method": name, "version": METHODS[name].version, "numbers": also}
        except ValueError as e:  # the start asked for does not need it; it is tried again when a strip goes to the other develop (both)
            print(f"{roll.get('name')}: the start of the roll was not measured for the other develop: {e}", file=sys.stderr, flush=True)
    return {"key": key_of(method, how.version, numbers), "method": method, "version": how.version, "numbers": numbers, "frames": used, "strips": list(roll["strips"]), "made": time.strftime("%Y-%m-%d %H:%M:%S"), **other}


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


def grey_line(head: dict, used: list) -> dict:
    """The same of the Natural develop (natural.measure_roll): the bent line through the greys found, "plain" the film's own line, which Auto neutral at 0
    keeps to, "anchors": the greys found in the shadows, the mids and the lights as densities ("sure": 0 to 1), and "left_out": the
    frames whose light is so different that the line was drawn without them."""
    green = 2.2 * np.linspace(0.0, 1.0, 33) ** 1.5
    bent, plain = (natural.axis(head, green, s) for s in (1.0, 0.0))
    said = lambda a: np.round(a, 4).tolist()  # noqa: E731
    at = np.array([a["green"] for a in head["anchors"]])
    there = {name: natural.axis(head, at + [a[name] for a in head["anchors"]], 0.0)[name] if len(at) else at for name in ("red", "blue")}
    return {"base": np.round(1000 * np.log10(head["base"])).astype(int).tolist(), "green": said(green), "red": said(bent["red"]), "blue": said(bent["blue"]),
            "plain": {k: said(v) for k, v in plain.items()},
            "anchors": [{"green": round(a["green"], 4), "red": round(float(r), 4), "blue": round(float(b), 4), "sure": round(a["sure"], 2)} for a, r, b in zip(head["anchors"], there["red"], there["blue"])],
            "left_out": [used[i] for i in head["left_out"]]}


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
    """The start of a roll for the page. Nothing is opened or written for it. "turns": whether a strip can go to the other develop; "begins": the one the strips
    that come later have."""
    import rollkeeps
    import rollstate
    start, strips_ = roll.get("start") if isinstance(roll.get("start"), dict) else None, {}
    keys = list(_entries(start)) if start else []
    folders = _folders(scans, roll)
    for folder in folders:
        scan = opened(folder)
        doc, edits = (scan.start.doc, scan.edits) if scan is not None else (read(folder) or first(folder), _edits(folder))
        mine = [n for n in edits if corrected(edits[n])]
        strips_[folder.name] = {"on": label({**doc, "stay": {}}, 0), "corrected": len(mine), "other": sorted(int(n) for n in mine if start and label(doc, n) not in keys),
                                "turns": not rollstate.film_of(folder, scan), "develop": develops(doc, label({**doc, "stay": {}}, 0)), "apart": sorted(int(n) for n in doc.get("stay") or {} if develops(doc, label(doc, n)) != develops(doc, label({**doc, "stay": {}}, 0)))}
    last = roll.get("start-undo")
    return {"id": roll["id"], "name": roll["name"], "start": {**{k: start[k] for k in ("key", "method", "version", "frames", "made")}, "keys": keys, "strips": start.get("strips") or [], "called": METHODS[start["method"]].name if start["method"] in METHODS else start["method"]} if start else None,
            "begins": rollkeeps.develop(roll) or NEW_DEVELOP, "strips": strips_, "far": far({f.name: base_of(f) for f in folders}), "undo": last.get("what") if isinstance(last, dict) else None}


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
            start = measure(scans, roll, chosen, how, handler.desk, twin=not parts, plot=bool(parts))
            if parts:
                return handler.json(start)
            with handler.cut_lock:
                give(scans, find(), start, body.get("every") is True, "measure")
        else:
            asked = _folders(scans, roll, [body.get("strip")]) if parts == ["use"] else _folders(scans, roll) if parts == ["every"] else []
            if not all(_fits(_start(roll), developed(read(f) or first(f))) for f in asked):
                both(scans, roll, handler.desk)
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
