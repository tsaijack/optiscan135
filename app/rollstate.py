"""What every control that acts on a whole roll says of itself, for as long as the roll is shown: on how many of its frames it holds, and which
of them it does not hold for and why. "On for 30 of 36 frames", "Strip 6: infrared not read yet". One place for all of them, so that no two count
differently; the page (static/rollstate.js) shows the words as they come. Local addition (Film-scanner, 2026-12-26), not upstream: docs/roll-state.md.

It is worked out from the files of the strips, each time it is asked: nothing remembers that a button was pressed. So it is right after the page
is loaded anew, after the program was started again and when a strip joins. Nothing is written and no strip is opened for it: one that is open is
asked, of any other the files are read (`at_rest`). What takes long, the keys of the repairs and of the exports, is kept until a file it hangs on is another
(`_kept`). The judgements are not made here: Repair all's is dust.Marks.repair_state, that of Archive roll rollfolder.judged."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import colournoise  # noqa: E402  (app/colournoise.py)
import dust  # noqa: E402  (app/dust.py)
import framelist  # noqa: E402  (app/framelist.py)
import joins  # noqa: E402  (app/joins.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import mouldwork  # noqa: E402  (app/mouldwork.py)
import openscan  # noqa: E402  (app/openscan.py)
import rollfolder  # noqa: E402  (app/rollfolder.py)
import rollkeeps  # noqa: E402  (app/rollkeeps.py)
import rolls  # noqa: E402  (app/rolls.py)
import rollstart  # noqa: E402  (app/rollstart.py)
from clearing import No  # noqa: E402
from optiscan import models  # noqa: E402
from optiscan.picture import chain  # noqa: E402

YES = "yes"  # the control holds for the frame; any other word is why it does not, in the order in which they are said
BY_HAND = "by hand"  # Repair: repaired, but only what the person marked: said, and counted
FILM = {"bw": "black and white, not for this film", "positive": "slides, not for this film", "hand": "not for this scanner"}
WAIT = "still being opened"
FAILED = "could not be opened"
FEW, FEW_OFF = "too few threads, the ordinary repair is used", "few, and off"  # the page switches it off by itself in the frame it shows, once that is found
WHY = {
    "natural": {"classic": "Classic", **FILM},
    "classic": {"natural": "Natural", **FILM},
    "colours": {"measured": "on Measured", "own": "corrected by you, keeps its own start colours", **FILM, "bw": "black and white, not for Natural"},
    "copy": {"differs": "corrected differently", "other": "keeps its own brightness, contrast and filters"},
    "mould": {"unread": "infrared not read yet", "new": "not switched on", "off": "you switched it off", "few": FEW, FEW_OFF: FEW, "dpi": "only for scans at 3600 dpi",
              "none": "no infrared picture", "bw": FILM["bw"], "positive": FILM["positive"], "cannot": "not on this computer"},
    "repair": {"failed": "failed", "changed": "colours or cut changed since", "mould": "Repair mould changed since", "marks": "marks changed since", "cut": "its marks are of another cut", "unread": "not repaired yet. Repair reads the infrared first", "yet": "not yet",
               BY_HAND: "only what you marked: infrared not read yet", "clean": "nothing marked"},
    "export": {"dng": "only the DNG, no picture", "changed": "changed since", "yet": "not yet"},
}
SAYS = {"natural": "Natural:", "classic": "Classic:", "colours": "Roll colours:", "copy": "Same corrections as this frame:", "mould": "On for", "repair": "Repaired:", "export": "Exported:"}
PARTS = {"develop": ("natural", "classic"), **{k: (k,) for k in ("colours", "copy", "mould", "repair", "export")}}
NEVER = ("dpi", "none", "bw", "positive", "cannot", FAILED)  # Repair mould is not for such a frame, whatever is pressed
MANY = {"own": "corrected by you, keep their own start colours", "other": "keep their own brightness, contrast and filters", "cut": "their marks are of another cut"}
_kept: dict = {}  # (folder, part) -> (what it was worked out from, the words of its frames)
_working = threading.Lock()  # two pages that ask for the same: it is worked out once


class Waits(Exception):
    """Not to be told from the files yet: nobody has opened the strip, or it is being opened."""


# ---- a strip that is not open ----
def at_rest(folder: Path) -> openscan.Scan:
    """The strip as its files say, with all that its keys hang on (Scan.frame_key, rollfolder.key) and none of its pictures. `Scan._cached` would read
    these too, 22 MB a frame, and measure and write what is missing; here that is `Waits`."""
    if "set" in rollstart.read(folder):  # cut off in the middle of a change: to be mended by an opening
        raise Waits
    scan = rolls._unloaded(folder)
    if scan is None:
        raise Waits
    try:
        meta = json.loads((scan.cache / f"meta-{scan.ktag()}.json").read_text())
        if meta["cache"] != openscan.CACHE_VERSION or meta["width"] != scan.width or meta["lines"] != scan.pass_lines():
            raise Waits
        gains = scan._no_streaks() if scan.by_hand else np.load(scan.streaks_path())
        scan._adopt(meta)
    except openscan.UNREADABLE:
        raise Waits from None
    scan.gains, scan.labels = scan._with_defects(gains), openscan.film_numbers(scan.windows, scan._listed())
    if not scan.start.doc and rollstart.first(folder):  # its start for Natural is measured at its first opening
        raise Waits
    for n in range(1, len(scan.windows) + 1):
        key = scan.start.label(scan, n)
        own = scan.start._kept(scan).get(f"{scan.start.named(scan, n)}-{n}") if key else None
        if key and own is None:
            raise Waits
        if key:
            scan.start.of[n] = {**scan.start.head(key), "frames": [None] * (n - 1) + [own]}
    return scan


class Look(dust.Marks):
    """The record of the marks of a strip, to look at: it writes nothing and changes nothing of what the program works with."""

    def __init__(self, scan):
        folder = Path(scan.dir).resolve()
        known = (dust._open or {}).get(folder)
        self.scan, self.dir, self.out, self.count = scan, scan.dir, scan.dir / "dust-marks", len(scan.windows)
        self.fill = self.remember = None
        self.makings, self.shared, self.job = {}, {"latest": self}, {"running": False}
        self.lock = threading.Lock()
        if known:  # as it is at this moment: a repair or a reading may write it meanwhile
            with known.lock:
                self.data = {"frames": {n: dict(e) for n, e in known.data["frames"].items()}}
        else:
            self.data = self._read()
        self._infrared = super().has_infrared()
        if not known:
            self.rehome()
            mouldwork.follow(self)  # as its opening does

    def _read(self) -> dict:
        try:
            data = json.loads((self.out / "marks.json").read_text())
        except OSError:
            return {"frames": {}}
        except ValueError:
            raise Waits from None
        if not isinstance(data, dict) or not isinstance(data.get("frames", {}), dict) or not all(isinstance(e, dict) for e in [*data.get("frames", {}).values(), *(data.get("aside") or [])]):
            raise Waits  # an opening puts such a file aside
        return data

    def save(self) -> None:
        pass

    def has_infrared(self) -> bool:
        return self._infrared

    def cut_since(self, n: int) -> bool:
        """Whether the marks of frame n are of another cut."""
        window = self.entry(n).get("window")
        return window is not None and dust.marked_in(self.entry(n)) and list(window) != self.geometry(n)["window"]

    def fit(self, n: int, s=None) -> None:
        """As Marks.fit, which turns the marks with their frame: a repair of the frame before the turn is not of the frame of now in any case."""
        if self.cut_since(n):
            raise dust.Misfit("cut anew")


# ---- the word of every frame of a strip, for each control ----
def film_of(folder: Path, scan) -> str:
    """"" for a colour negative that can go from one develop to the other, else why not (rollstart._takes)."""
    film = scan.film if scan is not None else openscan.Scan._film(SimpleNamespace(dir=folder))
    if (scan.by_hand if scan is not None else joins.model_of(folder).key in models.BY_HAND):
        return "hand"
    return "" if film == "colour" else film


def _starts(folder: Path, scan) -> dict:
    """What says where the frames start: of an open strip what its pictures are made with."""
    return scan.start.doc if scan is not None else rollstart.read(folder) or rollstart.first(folder)


def _develops(folder: Path, scan, count: int) -> list:
    if scan is not None:
        return [rollstart.NATURAL if scan.start.is_natural(scan, n) else rollstart.CLASSIC for n in range(1, count + 1)]
    doc = _starts(folder, scan)
    return [rollstart.develops(doc, rollstart.label(doc, n)) for n in range(1, count + 1)]


def _develop(folder: Path, scan, count: int, to: str) -> list:
    film = film_of(folder, scan)
    return [film] * count if film else [YES if d == to else d for d in _develops(folder, scan, count)]


def _colours(folder: Path, scan, count: int, start: dict) -> list:
    doc, keys, film = _starts(folder, scan), rollstart._entries(start), film_of(folder, scan)
    if film in ("positive", "hand"):
        return [film] * count
    strip = rollstart.label({**doc, "stay": {}}, 0)

    def word(n):
        key = rollstart.label(doc, n)
        if key in keys:
            return "bw" if film and rollstart.develops(doc, key) == rollstart.NATURAL else YES
        return "own" if strip in keys else "measured"
    return [word(n) for n in range(1, count + 1)]


BY_DEVELOP = ("brightness", "contrast", "cmy")  # what Copy leaves alone in a frame that is on the other develop (static/rollcopy.js)
OF_THE_FRAME = ("patch", "rotation")  # and in every frame


def _settings(folder: Path, scan, count: int) -> list:
    if scan is not None:
        return [scan.settings(n) for n in range(1, count + 1)]
    edits, came = rollstart._edits(folder), {colournoise.KEY: colournoise.came(folder)}
    return [chain.clean({**came, **(edits.get(str(n)) or {})}) for n in range(1, count + 1)]


def _raw_develops(folder: Path, scan, count: int) -> list:
    """The develops as Copy asks for them (rollstart.about): of the files, whatever the film is called."""
    doc = _starts(folder, scan)
    return [rollstart.develops(doc, rollstart.label(doc, n)) for n in range(1, count + 1)]


def _copy(folder: Path, scan, count: int, chosen: dict, develop: str) -> list:
    def word(s, d):
        apart = d != develop
        rest = lambda of: {k: v for k, v in of.items() if k not in OF_THE_FRAME and not (apart and k in BY_DEVELOP)}  # noqa: E731
        return "differs" if rest(s) != rest(chosen) else "other" if apart else YES
    return [word(s, d) for s, d in zip(_settings(folder, scan, count), _raw_develops(folder, scan, count))]


def _mould(m: Look) -> list:
    if not mouldwork.able(m):
        scan = m.scan
        why = "bw" if scan.bw else "positive" if scan.positive else "none" if not m.has_infrared() else "dpi" if scan.dpi != 3600 else "cannot"
        return [why] * m.count

    def word(n):
        on, touched = mouldwork.setting(m, n)["on"], "mould" in m.entry(n)
        if touched and mouldwork.few(m, n):
            return "few" if on else FEW_OFF
        return YES if on else "off" if not mouldwork.of_roll(m.entry(n)) else "new" if m.infrared_read(n) else "unread"
    return [word(n) for n in range(1, m.count + 1)]


def _repair(m: Look) -> list:
    def word(n):
        unread = m.infrared_read(n) is False
        if m.cut_since(n):
            return "cut"
        failed = m.entry(n).get("repair_failed")
        if isinstance(failed, dict) and (unread or m.marked(n) and not m.is_current(n)) and failed.get("of") == m.to_do_key(n):
            return f"failed: {failed.get('why') or 'no reason was given'}"
        if not m.marked(n):
            return "unread" if unread else "clean"
        if m.is_current(n):
            return BY_HAND if unread and not mouldwork.on(m, n) else YES
        s, done = m.settings(n), m.entry(n).get("repaired")
        frame, of = m.scan.frame_key(n, s), m.patch_key(n, s)[1]
        if not isinstance(done, dict):
            return "yet"
        if done.get("frame") != frame:
            return "changed"
        now = mouldwork.setting(m, n)["strength"] if mouldwork.on(m, n) and not mouldwork.few(m, n) else None
        return "yet" if done.get("of") == of else "mould" if done.get("mould") != now else "marks"
    return [word(n) for n in range(1, m.count + 1)]


def _export(m: Look, files: list) -> list:
    def word(n):
        now = rollfolder.judged(m.scan, n, files, m)
        if now["state"] == "exported":
            return YES
        return "dng" if any(f["format"] == "dng" and f["key"] == now["key"] for f in files) else "changed" if now["state"] == "changed" else "yet"
    return [word(n) for n in range(1, m.count + 1)]


# ---- kept while no file of it changed ----
FILES = ("pass.raw", "infrared.raw", "scan.json", "cut.json", "edit.json", "film-line.json", "roll-start.json")
MADE = re.compile(r"marks\.json|(patch|mould)-\d+\.npz|repaired-\d+\.jpg")


def _stamp(folder: Path, scan) -> tuple:
    of = [] if scan is None else [id(scan), scan.start.mark, scan.film, bool(scan.mirror)]
    for path in [*(folder / n for n in FILES), scan_prefs(), openscan.scanner.SCANS / openscan.scanner.CALIBRATION_FILE]:
        try:
            s = path.stat()
            of.append((s.st_mtime_ns, s.st_size))
        except OSError:
            of.append(None)
    for sub, wanted in (("dust-marks", MADE.fullmatch), ("app-cache", lambda n: scan is None and n.startswith(("meta-", "gains")))):
        try:
            with os.scandir(folder / sub) as there:
                of += sorted((e.name, e.stat().st_mtime_ns, e.stat().st_size) for e in there if wanted(e.name))
        except OSError:
            pass
    return tuple(of)


def scan_prefs() -> Path:
    return openscan.scanner.SCANS / openscan.scanner.PREFS_FILE  # the film of a scan that does not say it


def _of_marks(folder: Path, scan, part: str) -> list:
    """The words of `part` that hang on the marks of the strip: "mould", "repair" or "export"."""
    files = rollfolder.there(folder) if part == "export" else None
    with _working:
        stamp = (_stamp(folder, scan), rollkeeps.mould_for(folder), None if files is None else [(f["path"], f["key"]) for f in files])  # before anything is read: a change meanwhile gives another
        if _kept.get((folder, part), (None,))[0] != stamp:
            m = Look(scan if scan is not None else at_rest(folder))
            try:
                got = _mould(m) if part == "mould" else _repair(m) if part == "repair" else _export(m, files)
            except RuntimeError as e:
                if "during iteration" not in str(e):
                    raise
                raise Waits from None  # something of the open strip was written at this very moment: asked again
            _kept[folder, part] = (stamp, got)
        return _kept[folder, part][1]


# ---- the words ----
def spoken(numbers: list) -> str:
    """[1, 2, 3, 5] -> "1-3, 5"."""
    import finish
    return finish.spoken(numbers)


def _where(rows: list, frames: list) -> tuple[str, bool]:
    """What `frames`, some of `rows`, are called: whole strips of a roll together, single frames by their numbers in it; and whether that is one thing, a
    strip or a frame, so that the words go with "it"."""
    if len(frames) == len(rows) and len(rows) > 1:
        return "All frames", False
    several, whole, single = len({r[0] for r in rows}) > 1, set(), []
    for k in sorted({f[0] for f in frames}):
        mine = [f for f in frames if f[0] == k]
        if several and len(mine) == sum(1 for r in rows if r[0] == k):
            whole.add(k)
        else:
            single += mine
    called = lambda name, numbers: f"{name}{'s' if len(numbers) > 1 else ''} {spoken(sorted(numbers))}"  # noqa: E731
    out, sure = [called("strip", whole)] if whole else [], [f[2] for f in single if f[2]]
    if sure:
        out.append(called("frame", sure))
    for k in sorted({f[0] for f in single if not f[2]}):  # a strip before it is not known yet: its number in the roll neither
        out.append(f"strip {k}, " + called("frame", [f[1] for f in single if f[0] == k and not f[2]]))
    text = " and ".join(out)
    return text[0].upper() + text[1:], len(whole) + len(single) == 1


def line(what: str, rows: list, waits=(), failed=(), later=False, note="") -> dict:
    """What the page writes for the control `what`: {"text", "why": [...], "state": "all", "some" or "none"}. `rows`: (strip, frame of it, its number in the
    roll or None, its word) of every frame; `waits`: the strips nothing is known of yet; `failed`: those that could not be opened. `later`, for "mould": the
    roll uses it, so the frames that are not read get it with their infrared; `note`: what is said of the strips that come later, "note" of the answer."""
    of, words = len(rows), WHY[what]
    yes = sum(1 for r in rows if r[3] in (YES, BY_HAND))
    frames = "" if what == "copy" else " frame" if of == 1 else " frames"  # that line says the word already
    why, order = [], [*words]
    if what == "mould" and not later and not yes and not any(r[3] == "few" for r in rows) and not waits and not failed:  # nobody uses it: why is no question
        return {"text": f"Off for all {of}{frames}" if of > 1 else "Off", "why": [], "state": "none"}
    given = {r[3] for r in rows} - {YES, WAIT, FAILED}
    for word in sorted(given, key=lambda w: (order.index(w.partition(":")[0]) if w.partition(":")[0] in order else -1, w)):
        there = [r for r in rows if words.get(r[3], r[3]) == words.get(word, word)]
        if word == "yet" and len(there) == of or word == FEW_OFF and "few" in given:  # the first line says it all; said already
            continue
        if later and word == "unread":  # said below: of the others, when some have been named
            continue
        where, one = _where(rows, there)
        if what == "repair" and word == "unread" and len(there) == of:
            why.append(words[word][0].upper() + words[word][1:])
            continue
        why.append(f"{where}: {MANY.get(word) if not one and word in MANY else words.get(word, word)}")
    for strips, said in ((sorted(failed), FAILED), (sorted(waits), WAIT)):
        if strips:
            why.append(f"Strip{'s' if len(strips) > 1 else ''} {spoken(strips)}: {said}")
    if later and "unread" in given:
        some, one = given - {"unread"} or failed, sum(1 for r in rows if r[3] in ("unread", YES)) == 1
        said = "Used in each frame when it is repaired" if not some else f"Used in the other frame{'' if one else 's'} when {'it is' if one else 'they are'} repaired"
        why.insert(len(why) if some else 0, said)
    whole = yes == of and not waits and not failed
    if later and "unread" in given:  # it is on for all of them, though a frame has it only with its infrared: "0 of 6" would read as if nothing had happened
        return {"text": "On for the whole roll", "why": why, "state": "some" if given - {"unread"} or waits or failed else "all", **({"note": note} if note else {})}
    return {"text": f"{SAYS[what]} " + (f"all {of}{frames}" if whole and of > 1 else f"{yes} of {of}{frames}"), "why": why,
            "state": "all" if whole and BY_HAND not in given and of else "some" if yes or later and "unread" in given else "none", **({"note": note} if note else {})}


COMES = "Also for strips that come later."


def _coming(what: str, roll: dict) -> str:
    """What the strips that come later have of the control `what`, where that is not a matter of course."""
    if what == "mould":
        return COMES if rollkeeps.mould(roll) else ""
    if what in ("natural", "classic"):
        begins = rollkeeps.develop(roll) or rollstart.NEW_DEVELOP
        return f"Strips that come later: {begins.capitalize()}." if begins != what else COMES if rollkeeps.develop(roll) else ""
    return ""


def _again(row: list, to: str, failed: list) -> dict:
    """What `Natural for the whole roll` or its fellow would cost: {"repaired": the frames in the other develop that are repaired and would have to be again, "wait"}."""
    out = {"repaired": 0, "wait": False}
    for k, name, folder, scan, count, first in row:
        if count is None or k in failed or film_of(folder, scan):
            continue
        develops = _develops(folder, scan, count)
        if all(d == to for d in develops):
            continue
        try:
            words = _of_marks(folder, scan, "repair")
            out["repaired"] += sum(1 for d, w in zip(develops, words) if d != to and w in (YES, BY_HAND))
        except (Waits, OSError):
            out["wait"] = True
    return out


# ---- the whole roll ----
def refused(folder: Path, opened) -> bool:
    """Whether the strip could not be opened, so that waiting for it is no use: its opening failed (`opened`, the scan the program has of it; one given up for
    a newer cut did not fail), or it is not opened at all because of a link in its folder."""
    return bool(opened.error and not opened.dropped) if opened is not None else bool(openscan.link_inside(folder))


def about(scans: Path, roll: dict, desk, parts: list, strip: str | None = None, frame: int | None = None) -> dict:
    """{"id", "lines": {what: `line`}, "mould": {strip: the frames it is used for}, "wait": something is not known yet}. `strip`, `frame`: the frame shown, for "copy".
    With "develop" also "again": `_again` for the develop of the strip shown; with "mould" "keeps", what the roll says (None: nothing), and "able", whether
    there is a frame of the roll it is for, and "todo", how many are read and were not switched on."""
    row, before, failed, coming = [], 0, [], False  # (its place in the roll, folder, the scan open of it or None, its frames or None, the number of the frame before its first or None)
    for k, name in enumerate(roll["strips"], 1):
        folder = (scans / name).resolve()
        opened = desk.of(folder)
        scan = opened if opened is not None and opened.ready and not opened.error and not opened.dropped else None
        said = framelist.about(name, scan)
        if said["missing"]:
            continue
        count = None if said["frames"] is None else len(said["frames"])
        if scan is None and refused(folder, opened):
            failed.append(k)
        elif scan is None and opened is not None:  # being opened, after a change to the whole roll perhaps: whether it can be is asked again
            coming = True
        row.append((k, name, folder, scan, count, before))
        before = None if before is None or count is None else before + count
    lines, used, more, wait = {}, {}, {}, coming or any(r[4] is None and r[0] not in failed for r in row)
    chosen = next((r for r in row if r[1] == strip and r[4] and frame and 1 <= frame <= r[4]), None)
    for what in [w for part in parts for w in PARTS[part]]:
        if what == "colours" and not (isinstance(roll.get("start"), dict) and roll["start"].get("key")) or what == "copy" and chosen is None:
            continue
        rows, waits, coming_ = [], [], what == "mould" and rollkeeps.mould(roll) is True
        for k, name, folder, scan, count, first in row:
            words = None
            try:
                if count is None or k in failed:
                    pass
                elif what in ("natural", "classic"):
                    words = _develop(folder, scan, count, what)
                elif what == "colours":
                    words = _colours(folder, scan, count, roll["start"])
                elif what == "copy":
                    words = _copy(folder, scan, count, _settings(*chosen[2:5])[frame - 1], _raw_develops(*chosen[2:5])[frame - 1])
                else:
                    words = _of_marks(folder, scan, what)
            except (Waits, OSError):
                pass
            if words is None or len(words) != count:  # cut anew at this very moment
                if k not in failed:
                    waits.append(k)
                rows += [(k, n, None if first is None else first + n, FAILED if k in failed else WAIT) for n in range(1, (count or 0) + 1)]
                continue
            rows += [(k, n, None if first is None else first + n, w) for n, w in enumerate(words, 1)]
            if what == "mould":
                used[name] = [n for n, w in enumerate(words, 1) if w == YES]
        lines[what], wait = line(what, rows, waits, failed, coming_, _coming(what, roll)), wait or bool(waits)
        if what == "mould":
            more = {"mould": used, "keeps": rollkeeps.mould(roll), "able": any(r[3] not in NEVER for r in rows), "todo": sum(1 for r in rows if r[3] == "new")}
    shown = next((r for r in row if r[1] == strip and r[4]), None)
    if "develop" in parts and shown is not None and not film_of(*shown[2:4]):
        more["again"] = _again(row, _develops(*shown[2:5])[0], failed)
        wait = wait or more["again"]["wait"]
    return {"id": roll["id"], "lines": lines, **more, "wait": wait}


def route(handler, method: str, query: dict, scans: Path) -> None:
    """GET /api/rolls/state?strip=&of=develop,colours,copy,mould,repair,export&frame=: `about` for the roll the strip is in, {"id": null} when it is in none."""
    parts = [p for p in query.get("of", "").split(",") if p]
    if method != "GET" or not parts or not all(p in PARTS for p in parts):
        raise No("Which lines?", 400)
    roll = rollfolder.roll_of(scans, query.get("strip"))
    if roll is None:
        return handler.json({"id": None})
    return handler.json(about(scans, roll, handler.desk, parts, query["strip"], int(query["frame"]) if query.get("frame", "").isdigit() else None))
