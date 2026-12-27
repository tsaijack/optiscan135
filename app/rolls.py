"""The rolls: which strips belong together, in which order and under which name. One small file for each, rolls/<id>.json in the
scans folder, for the Rolls page (static/rolls.js). Local addition (Film-scanner, 2026-12-24), not upstream; server.py calls
`route` for /api/rolls/..., the station tells `Joining` when a job is done, strips.py and server.py call `forget` for a scan deleted.

    {"version": 1, "id", "name", "notes", "strips": [names of scan folders, in order], "start": null, "order": place among the rolls,
     "develop", "mould": what its new strips take, once a person has said it for the whole roll (app/rollkeeps.py)}

A roll only names its strips: undoing one, or losing its file, takes nothing from a scan. A strip is in one roll at most (of two
files that name it, the first in order counts). One whose folder is gone stays named, and the page shows it as missing. What this
program does not know in a file is kept when it is written; "start" is the start of the colours its strips share (app/rollstart.py)."""

from __future__ import annotations

import json
import re
import sys
import threading
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic, frames  # noqa: E402
import clearing  # noqa: E402  (app/clearing.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import rollstart  # noqa: E402  (app/rollstart.py)
import rollwork  # noqa: E402  (app/rollwork.py)
import scanner  # noqa: E402  (app/scanner.py)
import sheets  # noqa: E402  (app/sheets.py)
import strips  # noqa: E402  (app/strips.py)
from clearing import No  # noqa: E402
from openscan import Scan, film_numbers  # noqa: E402  (app/openscan.py)

FOLDER, VERSION, NAME_LIMIT, NOTES_LIMIT = "rolls", 1, 80, 4000
ID = re.compile(r"[A-Za-z0-9-]{1,40}")
# The page and the station change rolls; a file is read and written whole under it. THE ORDER OF THE LOCKS of all that has to do with a roll: who holds one takes
# only those after it. mouldwork.pressing (Repair mould is switched for all of a roll), Handler.cut_lock, rollstart._acting (the start or the develop of strips),
# dust._open_lock, the lock of the marks of a strip, and this one last. So nothing that waits for another is called with this one held: `_joined` comes after it.
_changing = threading.RLock()


# ---- the files ----
def listed(scans: Path) -> list:
    """Every roll, in order, with its strips as they count: plain names, each once in all."""
    found = []
    for path in sorted((scans / FOLDER).glob("*.json")):
        doc = jsonfile.read(path)
        if doc and ID.fullmatch(path.stem):  # a file that cannot be read is left alone: it may be put right by hand
            found.append({"name": path.stem, "notes": "", "start": None, "order": 0, **doc, "id": path.stem})
    number = lambda r: r["order"] if isinstance(r["order"], (int, float)) and not isinstance(r["order"], bool) else 0  # noqa: E731
    found.sort(key=lambda r: (number(r), r["id"]))
    seen: set = set()
    for r in found:
        r["name"], mine = str(r["name"]), []
        for name in r.get("strips") if isinstance(r.get("strips"), list) else []:
            if scanner.plain_name(name) and name not in seen:
                seen.add(name)
                mine.append(name)
        r["strips"] = mine
    return found


def _write(scans: Path, roll: dict, **values) -> None:
    folder = scans / FOLDER
    if scanner.away(scans):
        raise No(scanner.GONE, 503)
    folder.mkdir(parents=True, exist_ok=True)
    with _changing:
        atomic.write(folder / f"{roll['id']}.json", json.dumps({**roll, **values, "version": VERSION}, indent=1))


def note(scans: Path, roll: str, **values) -> None:
    """These values into the file of the roll as it is at this moment: a strip that joined since the caller read it stays in it."""
    with _changing:
        _write(scans, _roll(listed(scans), roll), **values)


def _roll(rolls: list, wanted) -> dict:
    """The roll with the id the page names, looked for among those there are."""
    found = next((r for r in rolls if r["id"] == wanted), None)
    if found is None:
        raise No("There is no such roll any more.", 404)
    return found


def _named(text) -> str:
    text = " ".join(text.split())[:NAME_LIMIT] if isinstance(text, str) else ""
    if not text:
        raise No("A roll needs a name.", 400)
    return text


def _strips(scans: Path, rolls: list, names) -> list:
    """The strips the page names: folders there are (clearing.folder_of), or those a roll names already (a missing one can be moved too)."""
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise No("Which strips?", 400)
    known = {n for r in rolls for n in r["strips"]}
    return [n if n in known else clearing.folder_of(scans, n).name for n in dict.fromkeys(names)]


def new(scans: Path, name=None, names=()) -> str:
    """A roll at the end, with these strips (taken out of the rolls they were in): its id."""
    with _changing:
        rolls = listed(scans)
        mine = _strips(scans, rolls, list(names))
        taken = {r["name"] for r in rolls}
        name = _named(name) if name is not None else next(f"Roll {n}" for n in range(1, 10 ** 6) if f"Roll {n}" not in taken)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        roll = next(i for i in (stamp, *(f"{stamp}-{k}" for k in range(2, 10 ** 6))) if not (scans / FOLDER / f"{i}.json").exists())
        _write(scans, {"id": roll, "name": name, "notes": "", "strips": [], "start": None, "order": max([len(rolls), *(int(r["order"]) + 1 for r in rolls if isinstance(r["order"], (int, float)))])})
    if mine:  # with the lock given back: a strip that joins waits for others (`_changing`)
        move(scans, mine, roll)
    return roll


def change(scans: Path, roll, name=None, notes=None) -> None:
    with _changing:
        found, values = _roll(listed(scans), roll), {}
        if name is not None:
            values["name"] = _named(name)
        if notes is not None:
            if not isinstance(notes, str) or len(notes) > NOTES_LIMIT:
                raise No("These notes are too long.", 400)
            values["notes"] = notes
        _write(scans, found, **values)


def move(scans: Path, names: list, roll=None, before=None) -> None:
    """The strips `names`, in this order, into `roll` in front of its strip `before` (None: at its end), or out of any (`roll` None).
    The roll that gets them is written first: a stop in between leaves a strip in two files, not in none."""
    with _changing:
        rolls = listed(scans)
        names, to = _strips(scans, rolls, names), _roll(rolls, roll) if roll is not None else None
        after = {}
        for r in rolls:
            rest = [n for n in r["strips"] if n not in names]
            if r is to:
                at = r["strips"].index(before) if before in r["strips"] else len(r["strips"])
                at = sum(1 for n in r["strips"][:at] if n not in names)
                rest[at:at] = names
            after[r["id"]] = rest
        for r in sorted(rolls, key=lambda r: r is not to):
            if after[r["id"]] != r["strips"]:
                _write(scans, r, strips=after[r["id"]])
        came = [n for n in names if to is not None and n not in to["strips"]]
    if came:
        _joined(scans, to["id"], came)


def _joined(scans: Path, roll: str, names: list) -> None:
    """Not with `_changing` held."""
    import rollkeeps
    rollkeeps.joined(scans, roll, names)


def order(scans: Path, roll, before=None) -> None:
    """The roll in front of the roll `before` (None: the last)."""
    with _changing:
        rolls = listed(scans)
        found = _roll(rolls, roll)
        rest = [r for r in rolls if r is not found]
        rest.insert(rest.index(_roll(rest, before)) if before is not None and before != roll else len(rest), found)
        if before == roll:
            return
        for at, r in enumerate(rest):
            if r["order"] != at:
                _write(scans, r, order=at)


def undo(scans: Path, roll) -> None:
    """The roll is no more; its strips stay as they are, in no roll."""
    with _changing:
        if not atomic.remove(scans / FOLDER / f"{_roll(listed(scans), roll)['id']}.json", missing_ok=True):
            raise No("The file of this roll is in use: try again in a moment.")


def forget(scans: Path, name: str) -> None:
    """The scan `name` was deleted: no roll names it any more. Never an error: the scan is gone already."""
    try:
        with _changing:
            for r in listed(scans):
                if name in r["strips"]:
                    _write(scans, r, strips=[n for n in r["strips"] if n != name])
    except OSError as e:
        print(f"{name} is still named by its roll: {e}", file=sys.stderr, flush=True)


# ---- the strips nobody has looked at yet ----
UNSEEN = "new-strips.json"  # in the scans folder: {"strips": [names]}. Of no scan and of no roll: an archive of either stays right when one is looked at
_looking = threading.Lock()


def unseen(scans: Path, read=jsonfile.read) -> list:
    """The scans made since there is such a file, of which no window has shown a frame. One that is older is not in it."""
    said = read(scans / UNSEEN).get("strips")
    return [n for n in said if scanner.plain_name(n)] if isinstance(said, list) else []


def _made(scans: Path, name: str) -> None:
    """The scan `name` was just made. Never an error: it is only a word on its label."""
    try:
        with _looking:
            there = [n for n in unseen(scans, jsonfile.look) if n != name and (scans / n).is_dir()]
            jsonfile.change(scans / UNSEEN, strips=[*there, name])
    except OSError as e:
        print(f"{name} is not marked as new: {e}", file=sys.stderr, flush=True)


def looked(scans: Path, name) -> None:
    """A frame of the scan `name` was shown. Nothing is written for one that is not new."""
    if scanner.away(scans):
        raise No(scanner.GONE, 503)
    with _looking:
        new = unseen(scans, jsonfile.look)
        if name in new:
            jsonfile.change(scans / UNSEEN, strips=[n for n in new if n != name])


# ---- a finished scan joins its roll ----
def join(scans: Path, name: str) -> str | None:
    """The scan `name` into the roll chosen on the Scan page (editor.json "rolls": {"into": id}): the id of its roll, None when it
    is in none. A strip scanned further is a new folder with the frames of the one before in it: it takes that one's place in its roll.
    A preview is no strip."""
    about, made = jsonfile.read(scans / name / "scan.json"), jsonfile.read(scans / name / "pass.json")
    if not (scans / name / "pass.raw").is_file() or (made.get("dpi") or about.get("dpi")) == scanner.meter.PRESCAN_DPI:
        return None
    _made(scans, name)
    with _changing:
        rolls = listed(scans)
        dpi_of = lambda n: jsonfile.read(scans / n / "pass.json").get("dpi") or jsonfile.read(scans / n / "scan.json").get("dpi")  # noqa: E731
        for r in rolls:
            if name in r["strips"]:
                return r["id"]
            for n in r["strips"]:
                if about.get("of") and jsonfile.read(scans / n / "scan.json").get("of") == about["of"] and dpi_of(n) == dpi_of(name):
                    _write(scans, r, strips=[name if x == n else x for x in r["strips"]])
                    return r["id"]
        chosen = jsonfile.read(scans / scanner.PREFS_FILE).get("rolls")
        into = next((r for r in rolls if isinstance(chosen, dict) and r["id"] == chosen.get("into")), None)
        if into is None:
            return None
        _write(scans, into, strips=[*into["strips"], name])
    _joined(scans, into["id"], [name])
    return into["id"]


class Joining:
    """What the station calls when a job is done (Station.on_job_done): the scan it made last joins its roll, once; one that the
    person takes out again stays out."""

    def __init__(self, station):
        self.station, self.seen = station, None

    def __call__(self) -> None:
        last = self.station._last_scan
        if last is None or last == self.seen:
            return
        self.seen = last
        try:
            if Path(last).parent.resolve() == Path(self.station.scans).resolve():
                join(Path(self.station.scans), Path(last).name)
        except Exception as e:  # the scan is done and whole: it can be put into the roll by hand
            print(f"{last} did not join a roll: {type(e).__name__}: {e}", file=sys.stderr, flush=True)


# ---- what the page shows of a strip ----
_known: dict = {}  # folder -> (what it was read from, its frames)


def pictured(folder: Path) -> dict:
    """The frames of a strip for the page: {"places": of each frame, where it lies in the picture of the strip (shares: x, y, w, h), its
    size at full resolution before a turn, its shape, its number on the film and its turn; "at": another word when its pictures are others}."""
    raw = folder / "pass.raw"
    stamp = lambda p: p.stat().st_mtime_ns if p.exists() else 0  # noqa: E731
    key = tuple(stamp(folder / n) for n in ("pass.raw", "scan.json", "cut.json", "edit.json", "film-line.json", "roll-start.json", "app-cache"))
    if _known.get(folder, (None,))[0] == key:
        return _known[folder][1]
    about, windows = jsonfile.read(folder / "scan.json"), Scan.cut_of(folder)
    metas = sorted((folder / "app-cache").glob("meta-*.json"), key=stamp)
    if not windows and metas:
        windows = [w for w in jsonfile.read(metas[-1]).get("windows") or [] if isinstance(w, list) and len(w) == 4]
    width = frames.pass_width(raw)
    lines, dpi = raw.stat().st_size // (width * 6), jsonfile.read(folder / "pass.json").get("dpi") or about.get("dpi") or 3600
    kept, places = jsonfile.read(folder / "edit.json").get("frames"), []
    for n, (label, (x0, x1, y0, y1)) in enumerate(zip(film_numbers(windows or [], about.get("frames")), windows or []), 1):
        if x1 <= x0 or y1 <= y0 or not lines:
            continue
        s = kept.get(str(n)) if isinstance(kept, dict) else None
        turn = s.get("rotation") if isinstance(s, dict) else 0
        places.append({"n": n, "label": label, "x": (y0 if about.get("mirror") else width - y1) / width, "y": x0 / lines, "w": (y1 - y0) / width, "h": (x1 - x0) / lines,
                       "full": [x1 - x0, y1 - y0], "shape": round((x1 - x0) / dpi / ((y1 - y0) * frames.WIDTH / width / frames.DPI), 4), "turn": turn if turn in (90, 180, 270) else 0})
    out = {"places": places, "at": "%08x" % zlib.crc32(repr(key).encode())}
    _known[folder] = (key, out)
    return out


def everything(scans: Path, entries: list, open_name: str | None) -> dict:
    rows = strips.listed(scans, entries)
    for r in rows:
        try:
            r.update(pictured(scans / r["name"]))
        except (OSError, ValueError, TypeError) as e:  # a scan being written, or a file someone else made
            r.update({"places": [], "at": type(e).__name__})
    return {**_told(scans), "strips": rows, "open": open_name, "folder": str(scans)}


def _told(scans: Path) -> dict:
    """The rolls, and what new strips of each begin with (rollkeeps.begins)."""
    import rollkeeps
    there = listed(scans)
    return {"rolls": there, "begins": {r["id"]: rollkeeps.begins(scans, r) for r in there}}


_quiet: dict = {}  # folder -> (what it was read from, a Scan of its cache): the last KEEP of them
_reading = threading.Lock()
KEEP = 2
_light: dict = {}  # folder -> (what it was read from, a Scan that is not loaded): enough to know whether a kept picture is right


def _unloaded(folder: Path) -> Scan | None:
    """The scan of `folder`, not loaded. None where edit.json cannot be read: Scan puts such a file aside, which is for an opening to do
    and not for a look."""
    try:
        edits = json.loads((folder / "edit.json").read_text())
        if not isinstance(edits.get("frames", {}), dict):
            return None
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError):
        return None
    return Scan(folder, bool(jsonfile.read(folder / "scan.json").get("mirror")))


def quiet(folder: Path, at: str) -> Scan | None:
    """The scan in `folder` for its small pictures alone, from what an earlier opening left in its cache: not opened (nothing is
    turned or made from the pass) and not the one the editor works on. None when the cache does not hold it."""
    with _reading:
        if _quiet.get(folder, (None,))[0] != at:
            scan = _unloaded(folder)
            meta, previews = scan._cached() if scan is not None else (None, {})
            for n in sorted(previews):
                scan.offer(n, previews[n])
            _quiet.pop(folder, None)
            _quiet[folder] = (at, scan if meta else None)
            while len(_quiet) > KEEP:
                del _quiet[next(iter(_quiet))]
        return _quiet[folder][1]


def frame_picture(handler, folder: Path, n: int, size: int) -> bytes | None:
    """Frame n as Edit shows it, about `size` pixels along the film; None when that takes opening the scan."""
    scan = strips.held(handler, folder)  # any that is open, not only the one the page shows (app/desk.py)
    if scan is not None and scan.ready:
        return scan.thumb(n, size) if n in scan.density else None
    at = pictured(folder)["at"]
    if size == sheets.SIZE:
        if _light.get(folder, (None,))[0] != at:
            _light[folder] = (at, _unloaded(folder))
        data = _light[folder][1] and sheets.kept(_light[folder][1], n)
        if data:
            return data
    scan = quiet(folder, at)
    if scan is None or n not in scan.density:
        return None
    if size == sheets.SIZE:
        _keep(scan, n)
    return scan.thumb(n, size)


def _keep(scan, n: int | None = None) -> None:
    """The picture of frame `n`, or of every frame, into the folder of the strip (app/sheets.py). Never an error: it is only for a quick look."""
    try:
        sheets.write_all(scan) if n is None else sheets.write(scan, n)
    except Exception as e:
        print(f"{scan.dir.name}: a picture for the Rolls page was not kept: {type(e).__name__}: {e}", file=sys.stderr, flush=True)


def keep_pictures(handler, folder: Path) -> None:
    """Before the large previews of a strip are cleared (strips._clear): afterwards nothing could make its pictures without the pass."""
    scan = strips.held(handler, folder)
    if scan is None or not scan.ready:
        try:
            scan = quiet(folder, pictured(folder)["at"])
        except Exception:  # a cache that cannot be read: there is nothing to make them of
            scan = None
    if scan is not None:
        _keep(scan)


def _changed(scans: Path, what: str, body: dict) -> dict:
    made = None
    if what == "new":
        made = new(scans, body.get("name"), body.get("strips") or [])
    elif what == "change":
        change(scans, body.get("id"), body.get("name"), body.get("notes"))
    elif what == "move":
        move(scans, body.get("strips"), body.get("roll"), body.get("before"))
    elif what == "order":
        order(scans, body.get("id"), body.get("before"))
    else:
        undo(scans, body.get("id"))
    return {**_told(scans), **({"id": made} if made else {})}


def route(handler, method: str, parts: list, query: dict, scans: Path, entries) -> None:
    """GET /api/rolls: the rolls and the strips; "open" is the strip that the page which asks shows (`handler.scan`: of several that
    are open the one it names). GET frame.jpg?name=&n=&size=: a frame of a strip, 404 where its cache
    has none (the strip whole, small: /api/strips/picture.jpg). POST new, change, move, order, undo: the rolls after it. POST looked {"strip"}."""""
    scans = scans.resolve()
    if parts[:1] == ["work"]:  # the dust of a whole roll
        return rollwork.route(handler, method, parts[1:])
    try:
        if parts[:1] == ["start"]:  # the start of its colours
            return rollstart.route(handler, method, parts[1:], query, scans)
        if parts[:1] == ["exports"]:  # where its exported frames go
            import rollfolder
            return rollfolder.route(handler, method, parts[1:], query, scans)
        if parts == ["state"]:  # on how many of its frames each control holds
            import rollstate
            return rollstate.route(handler, method, query, scans)
        if parts == ["mould"]:  # Repair mould for all of it, and for what comes
            import rollkeeps
            return rollkeeps.route(handler, method, scans)
        if parts[:1] == ["finish"]:  # its parcel, and then its scans to the Recycle Bin
            import finish
            return finish.route(handler, method, parts[1:], scans, entries)
        if method == "GET" and not parts:
            return handler.json(everything(scans, entries(), handler.scan.dir.name if handler.scan is not None and handler.scan.dir.parent == scans else None))
        if method == "POST" and len(parts) == 1 and parts[0] in ("new", "change", "move", "order", "undo"):
            return handler.json(_changed(scans, parts[0], handler.body()))
        if method == "POST" and parts == ["looked"]:
            looked(scans, handler.body().get("strip"))
            return handler.json({})
        if method == "GET" and parts == ["frame.jpg"]:
            folder = clearing.folder_of(scans, query.get("name"))
            n, size = query.get("n", ""), query.get("size", str(sheets.SIZE))
            body = frame_picture(handler, folder, int(n), min(4096, max(60, int(size)))) if n.isdecimal() and size.isdecimal() else None
            if body is None:
                return handler.json({"error": "no picture"}, 404)
            return handler.send(body, "image/jpeg", 200, {"Cache-Control": "max-age=3600" if "v" in query else "no-cache"})
    except No as e:
        return handler.json({"error": str(e)}, e.status)
    return handler.json({"error": "not found"}, 404)
