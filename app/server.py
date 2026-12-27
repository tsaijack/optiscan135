"""The editing screen of the film scanner application.

    python3 app/server.py [<scan dir>] [--mirror] [--port 8135] [--simulate PASS_RAW]

Serves 127.0.0.1 only. Scans live in scanner.SCANS (the application: ~/OptiScan, or OPTISCAN_SCANS, or --scans). Needs numpy and Pillow (the system python3 has them).
Serves the scan open (app/openscan.py): its frames as balanced densities for the
WebGL page in app/static, and full-size frames written on request (POST
/api/export; GET says how far a running one is; app/exports.py), with the dust
marked in them repaired (app/dust.py). The list of the scans: app/projects.py.

The scanner is driven from the page through app/scanner.py. Nothing opens USB
until the person presses Connect (the driver is made then), and every other
button sends exactly what its name says. --simulate PASS_RAW replaces the
scanner with a simulation that replays that stored pass: no USB at all."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from optiscan import atomic, frames, models  # noqa: E402
from optiscan.picture import chain, defects, infrared, threads  # noqa: E402
import desk  # noqa: E402  (app/desk.py)
import desktop  # noqa: E402  (app/desktop.py)
import dust  # noqa: E402  (app/dust.py)
import finish  # noqa: E402  (app/finish.py)
import framelist  # noqa: E402  (app/framelist.py)
import handover  # noqa: E402  (app/handover.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import memory  # noqa: E402  (app/memory.py)
import rollfolder  # noqa: E402  (app/rollfolder.py)
import places  # noqa: E402  (app/places.py)
import rolls  # noqa: E402  (app/rolls.py)
import rollstart  # noqa: E402  (app/rollstart.py)
import rollwork  # noqa: E402  (app/rollwork.py)
import scanner  # noqa: E402  (app/scanner.py)
import simulated  # noqa: E402  (app/simulated.py)
import strips  # noqa: E402  (app/strips.py)
import support  # noqa: E402  (app/support.py)
from exports import PREVIEW, export_options  # noqa: E402  (app/exports.py)
from openscan import FILMS, Scan, Superseded, colours_aligned, crop_window, jpeg  # noqa: E402  (app/openscan.py)
from projects import delete_project, folder_text, link_inside, linked, project_info, scan_list  # noqa: E402  (app/projects.py)

STATIC = Path(__file__).resolve().parent / "static"
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}


BODY_LIMIT = 1 << 20  # largest JSON body a request may carry
MARKS_LIMIT = 32 << 20  # and the one with the dust marks of a frame (PUT /api/dust/marks/N): every point of every stroke
PAGE_ERROR_LIMIT = 16 << 10  # and one with an error of the page (POST /api/page-error)


def kept(query: dict) -> dict:
    """The headers of a small picture. The page puts into its address, as `v`, what the picture was made from: one with it
    never changes and the browser keeps it, one without is asked for anew."""
    return {"Cache-Control": "max-age=3600"} if "v" in query else {}


def qint(query: dict, key: str, default: int | None, lo: int, hi: int) -> int:
    """An integer query value, clamped to lo..hi; a ValueError that names the key when it is not a number."""
    if key not in query and default is not None:
        return default
    try:
        return min(hi, max(lo, int(query[key])))
    except (KeyError, ValueError):
        raise ValueError(f"bad or missing '{key}': a whole number is wanted") from None


def qfloat(query: dict, key: str, default: float | None) -> float:
    """A number from the query; a ValueError that names the key when it is not one."""
    if key not in query and default is not None:
        return default
    try:
        v = float(query[key])
    except (KeyError, ValueError):
        raise ValueError(f"bad or missing '{key}': a number is wanted") from None
    if v != v or v in (float("inf"), float("-inf")):
        raise ValueError(f"bad '{key}': a finite number is wanted")
    return v


SETTINGS_FILE: Path | None = None  # where the scans folder the person chose is kept (the Mac app sets it); None: not kept
DEFAULT_SCANS: Path | None = None  # the scans folder when none was chosen (the Mac app's), for "Default"
PREFS_LIMIT = 65536


def at_work() -> str | None:
    """Why the place of the scans cannot be changed now: something reads or writes the strips there. None when nothing does. The archive of a
    roll is asked for in Handler.scans_folder. Local addition."""
    with Handler.desk.lock:
        opened = [s for s in {*Handler.desk.scans.values(), *([Handler.scan] if Handler.scan is not None else [])} if desk.busy(s)]
    if opened or rollwork.work.state["running"] or dust.mouldwork.pressing.locked():
        return "A strip is being opened, repaired or exported: choose the folder when that is done."
    return None


def carry_choices(old: Path, new: Path) -> list:
    """The page's choices and the scanner's calibration copied from one scans folder to another that has none of its own.
    Returns the names that could not be copied."""
    missed = []
    for name in (scanner.PREFS_FILE, scanner.CALIBRATION_FILE):
        if (old / name).is_file() and not (new / name).exists():
            tmp = new / (name + ".tmp")
            try:
                shutil.copy2(old / name, tmp)
                tmp.replace(new / name)
            except OSError:
                missed.append(name)
    return missed


def choices() -> dict | None:
    """What the person chose (editor.json); None when it cannot be read now. The page then keeps none of what is chosen in it (prefs.js):
    it would write its own over those that are there. Local addition."""
    try:
        return None if scanner.away(scanner.SCANS) else jsonfile.look(scanner.SCANS / scanner.PREFS_FILE) if scanner.SCANS.is_dir() else {}
    except OSError:
        return None


LOOKS = ("mac", "contrast")  # app/static/look.css


def look_chosen() -> str:
    """The look of the page the person chose in the settings (editor.json, "look"); "mac" when not said."""
    look = jsonfile.read(scanner.SCANS / scanner.PREFS_FILE).get("look")
    return look if look in LOOKS else LOOKS[0]


def infrared_offer(model: str | None, scan) -> dict:
    """What the settings show of infrared (scanner.infrared_choice): "offered" when the connected scanner has the
    infrared light (`model`, its name in the snapshot, also a simulated one's) or the open scan has an infrared picture;
    never for an OpticFilm 135 alone."""
    choice = scanner.infrared_choice(scanner.SCANS, (model or "").removesuffix(" (simulated)"))
    has = scan is not None and infrared.stored(scan.dir, scan.width, scan.pass_lines() if (scan.dir / "pass.raw").exists() else 0) is not None
    return scanner.infrared_choice(scanner.SCANS) if has and not choice["offered"] else choice  # with such a scan open the choice is told whatever is connected


def without_infrared(scan) -> dict:
    """{"no_infrared": the numbers on the film of the frames whose infrared pass was asked for and not made} of a scan of
    frames fed by hand (scan.json, Station._frame), for the page to say so; {} for any other scan."""
    if not scan.by_hand:
        return {}
    listed = jsonfile.read(scan.dir / "scan.json").get("frames")
    return {"no_infrared": [f.get("number") for f in listed if isinstance(f, dict) and f.get("infrared") == "missing"] if isinstance(listed, list) else []}


def lines_in(out: Path) -> None:
    """The station's word that every line of a pass is in pass.raw: the scan is made ready in the background while the
    holder comes back, and `Handler.open` takes it when the page asks for that scan. Called from the thread that reads
    the scanner, so nothing is done here but starting the work."""
    def work():
        try:
            about = jsonfile.read(out / "scan.json")
            if not about:
                return
            scan = Scan(out.resolve(), bool(about.get("mirror")))
        except Exception:
            return  # opened the usual way when the pass is over
        Handler.early = scan
        scan.load()
    threading.Thread(target=work, daemon=True).start()


class BodyTooLarge(ValueError):
    """A request body outside the allowed size (answered 413)."""


# Below /api, about no strip (or about one its body names): asked with the name of a strip that is gone, they answer all the
# same. Local addition: Handler.strip
NO_STRIP = {"frames", "scans", "prefs", "update", "link", "report", "reveal", "open", "open-folder", "export-folder", "page-error"}
NO_STRIP_TOO = {("strips", "delete"), ("strips", "clear"), ("strips", "previews"), ("strips", "picture.jpg")}


class Handler(BaseHTTPRequestHandler):
    scan: Scan | None = None  # the one opened last; of a handler, while it answers: the one the request is about (route)
    station: scanner.Station
    mirror = False  # the default for an opened scan that has no scan.json
    earlier = None  # the folder of the scan open when it was chosen among those made before (Path, resolved)
    early = None    # the scan of a pass whose lines are all in, made while the holder is on its way back (lines_in)
    handed = None   # (key, Scan) opened for GET /api/scanner/negative (app/handover.py), not shown by the page
    handed_lock = threading.Lock()
    cut_lock = threading.Lock()  # a change of the cut and the scan opened for it: one at a time (cut_route)
    place_lock = threading.Lock()  # a change of the scans folder: one at a time, and taken before every other lock (another_place); local addition
    desk = desk.Desk(lambda: Handler.scan)  # the strips open at the same time; local addition

    def log_message(self, *args):
        pass

    def send(self, body: bytes, kind: str, status: int = 200, headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (headers or {}):
            self.send_header("Cache-Control", "no-cache")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, status: int = 200):
        self.send(json.dumps(obj).encode(), "application/json", status)

    def body(self, most: int = BODY_LIMIT) -> dict:
        """The JSON object a request carries ({} for none), of `most` bytes at the longest."""
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            raise ValueError("bad Content-Length") from None
        limit = MARKS_LIMIT if self.command == "PUT" and urlparse(self.path).path.startswith("/api/dust/marks/") else most
        if length < 0 or length > limit:
            self.close_connection = True  # the body is not read: the connection cannot be reused
            raise BodyTooLarge(f"the body must be 0 to {limit} bytes")
        obj = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(obj, dict):
            raise ValueError("the body must be a JSON object")
        return obj

    # ---- which strip a request is about (app/desk.py; local addition) ----
    def strip(self, method: str, query: dict) -> "Scan | None":
        """The strip a request is about: the one it names (`scan`), else the one opened last. desk.Closed when the one named
        is not open, and for a change that names none while several are: it could be of any of them."""
        on = query.get("scan")
        if on == desk.NOTHING:
            return None
        if on:
            last = self.scan  # looked at once: another request may open another strip between two looks, and a change would land in that one
            return last if last is not None and last.id == on else Handler.desk.find(on, not self.path.startswith("/api/dust/states"))
        if method != "GET" and Handler.desk.others():
            raise desk.Closed("", "Not saved: several strips are open and this page does not say which one it shows. Load the page anew.")
        return self.scan

    @staticmethod
    def now(scan: "Scan | None") -> "Scan | None":
        """The scan open now of the strip `scan` is of: it may have been opened anew since the request came. None when it was
        put away."""
        if scan is None or scan is Handler.scan:
            return scan
        return Handler.desk.of(scan.dir) or (None if scan.dropped else scan)

    @staticmethod
    def put(scan: "Scan") -> None:
        """`scan` in place of the one open of the same folder, whichever strip was opened last."""
        with Handler.desk.lock:
            Handler.desk.look()
            if Handler.scan is not None and Handler.scan.dir == scan.dir:
                Handler.scan = scan
            Handler.desk.hold(scan)

    @staticmethod
    def reopen(scan: "Scan") -> None:
        """The strip `scan` opened anew, with what was chosen for it since."""
        new = Scan(scan.dir, scan.mirror)
        Handler.put(new)
        threading.Thread(target=new.load, daemon=True).start()

    def route(self, method: str):
        url = urlparse(self.path)
        parts = url.path.strip("/").split("/")
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if parts[0] != "api":
            return self.page(url.path)
        if parts[1:2] == ["scanner"]:
            return self.scanner_route(method, parts[2:], query)
        if tuple(parts[1:3]) in NO_STRIP_TOO or parts[1] == "rolls" and parts[2:]:  # what it is about it names itself; self.scan is the strip the page shows
            try:
                self.scan = Handler.strip(self, "GET", query)
            except desk.Closed:
                self.scan = None
        elif parts[1] not in NO_STRIP and query.get("source") != "live":
            try:
                self.scan = Handler.strip(self, method, query)
            except desk.Closed as e:  # static/strip.js opens the strip again and asks once more
                with contextlib.suppress(ValueError):
                    self.body()  # read, and not used: an answer sent over a body still coming can be lost
                return self.json({"error": str(e), "closed": e.on}, 409)
        if parts[1:2] == ["strips"]:  # the strips scanned before, and a holder that swung (app/strips.py)
            return strips.route(self, method, parts[2:], query, self.scan, scanner.SCANS, lambda: scan_list(scanner.SCANS)[0], self.recut)
        if parts[1:2] == ["rolls"]:  # which strips belong together (app/rolls.py)
            return rolls.route(self, method, parts[2:], query, scanner.SCANS, lambda: scan_list(scanner.SCANS)[0])
        if parts[1:] == ["raw", "crop.jpg"] and method == "GET":
            return self.raw_crop(query)
        if parts[1:2] == ["dust"]:
            scan = self.scan
            if scan is not None and method == "POST" and getattr(scan, "straightening", False):
                return self.json({"error": "The strip is being straightened."}, 409)
            return dust.route(self, method, parts[2:], self.scan)
        answer = PROGRAM.get((method, *parts[1:]))
        return answer(self, query) if answer else self.scan_route(method, parts, query)

    def page(self, name: str):
        """A file of the page (app/static)."""
        path = (STATIC / ("index.html" if name == "/" else name.lstrip("/"))).resolve()
        if STATIC not in path.parents or not path.is_file():
            return self.json({"error": "not found"}, 404)
        body = path.read_bytes()
        if path.suffix == ".html":  # the look the person chose is in the page from its first paint
            body = body.replace(b'data-look="mac"', f'data-look="{look_chosen()}" data-place="{places.key(scanner.SCANS)}"'.encode(), 1)  # the place: prefs.js; local addition
            # and so are the person's choices, for prefs.js; "<" is escaped so that no value can end the script element
            chosen = json.dumps(choices()).replace("<", "\\u003c")
            body = body.replace(b'id="prefs">{}<', b'id="prefs">' + chosen.encode() + b"<", 1)
        return self.send(body, TYPES.get(path.suffix, "application/octet-stream"))

    # ---- what the page asks whether a scan is open or not (PROGRAM) ----
    def project(self, query: dict):
        if self.scan is None:
            return self.json({"error": "No scan is open."}, 404)
        return self.json(project_info(self.scan.dir, scanner.SCANS, Handler.earlier == self.scan.dir))

    def project_deleted(self, query: dict):
        scan = self.scan
        if scan is not None and strips.in_use(scan):  # it may have been started before another strip was looked at
            return self.json({"error": "An export or a dust repair of this strip is running."}, 409)
        another = scan is not None and Handler.station.holds_other(scan.dir)  # asked while the folder is there
        status, doc = delete_project(scan.dir if scan is not None else None, self.body().get("confirm"), scanner.SCANS,
                                     Handler.station.snapshot().get("busy"))
        if status == 200:
            rolls.forget(scanner.SCANS, doc["deleted"])
            Handler.put_away(scan.dir)
            if not another:  # the preview of the next strip and what was scanned of it stay
                Handler.station.new_strip()
        return self.json(doc, status)

    @staticmethod
    def put_away(folder: Path) -> None:
        """The scan in `folder` closed wherever the editor has it open, before its folder goes (app/strips.py). Local addition."""
        for name in ("scan", "early"):
            scan = getattr(Handler, name)
            if scan is not None and scan.dir == folder:
                scan.dropped = True  # what still works on it stops at the next frame
                setattr(Handler, name, None)
        kept = Handler.desk.of(folder)
        if kept is not None:
            kept.dropped = True
            Handler.desk.forget(folder)
        with Handler.handed_lock:
            if Handler.handed and Handler.handed[1].dir.resolve() == folder:
                Handler.handed = None

    def infrared(self, query: dict):
        """For the settings: whether infrared is offered here, and the choice."""
        station = getattr(Handler, "station", None)
        return self.json(infrared_offer(station.snapshot().get("model") if station else None, self.scan))

    def where_scans(self, query: dict):
        before = jsonfile.read(SETTINGS_FILE).get("scans_before") if SETTINGS_FILE and DEFAULT_SCANS else None
        moved = isinstance(before, str) and before and scanner.SCANS.resolve() == DEFAULT_SCANS.resolve()
        return self.json({"path": folder_text(scanner.SCANS), "full": str(scanner.SCANS), "reveal": True,
                          "before": folder_text(Path(before)) if moved else None, "manager": desktop.FILE_MANAGER,
                          "problem": scan_list(scanner.SCANS)[1], "cloud": desktop.cloud_of(scanner.SCANS),
                          "default": folder_text(DEFAULT_SCANS) if DEFAULT_SCANS else None, "kept": SETTINGS_FILE is not None or places.FILE is not None,
                          **places.about(scanner.SCANS, DEFAULT_SCANS)})

    def link(self, query: dict):
        """One of the project's own pages in the person's browser."""
        return self.json({"ok": True}) if support.open_link(str(self.body().get("which"))) else self.json({"error": "no such link"}, 400)

    def report_contents(self, query: dict):
        """What the zip of `report` would hold now, for the page to show before it is made."""
        return self.json(support.contents(scanner.SCANS))

    def report(self, query: dict):
        """A zip for an issue, shown in the Finder; nothing is sent."""
        path = support.report(Handler.station.snapshot(), scans=scanner.SCANS)
        support.reveal(path)
        return self.json({"path": folder_text(path), "name": path.name})

    def page_error(self, query: dict):
        """An error of the page's JavaScript, for the log: {"message", "where", "stack"} (support.page_error)."""
        try:
            said = self.body(PAGE_ERROR_LIMIT)
        except BodyTooLarge as e:  # answered here: reply_error would write each one into the log
            return self.json({"error": str(e)}, 413)
        return self.json({"written": support.page_error(said)})

    def film(self, query: dict):
        film = self.body().get("film")
        if film not in FILMS:
            return self.json({"error": "film: one of " + ", ".join(FILMS)}, 400)
        scan = Handler.now(self.scan)
        anew = scan is not None and scan.set_film(film)
        if anew:  # the numbers of a positive are not those of a negative: the scan is opened anew with them
            Handler.reopen(scan)
        return self.json({"film": film, "anew": anew})

    def film_line(self, query: dict):
        """Which grey line the colours start from: the film's own or the standard one. Local addition: Scan.set_own_line."""
        own = self.body().get("own") is True
        with Handler.cut_lock:  # as cut_route: from the scan in force, and nothing reads it meanwhile
            scan = Handler.now(self.scan)
            if scan is None or not scan.ready:
                return self.json({"error": "Open a scan first."}, 409)
            if strips.in_use(scan):
                return self.json({"error": "An export or a dust repair is running."}, 409)
            scan.settled()  # the turns of a scan just opened are written first
            left = rollstart.leave(scan.dir)  # the start of its roll, which opens the strip anew
            if left:
                scan = Handler.now(scan)
            # the two grey lines are Classic's; what edit.json holds counts, not what is shown: the film may be called black and white for now
            anew = rollstart.developed(scan.start.doc or rollstart.first(scan.dir)) != rollstart.NATURAL and scan.set_own_line(own)
            if anew:
                self.recut(scan)
            anew = anew or left
        return self.json({"anew": anew})

    def develop(self, query: dict):
        """Natural or Classic for the strip open, or for all of its roll ("roll"). Local addition: rollstart.turn."""
        body, scans = self.body(), scanner.SCANS.resolve()
        to, scan = body.get("develop"), Handler.now(self.scan)
        if to not in (rollstart.CLASSIC, rollstart.NATURAL):
            return self.json({"error": "develop: natural or classic"}, 400)
        if scan is None or not scan.ready:
            return self.json({"error": "Open a scan first."}, 409)
        if scan.film != "colour" or scan.by_hand:
            return self.json({"error": "Only for a colour negative."}, 400)
        roll = lambda: next((r for r in rolls.listed(scans) if scan.dir.name in r["strips"]), None) if scan.dir.parent == scans else None  # noqa: E731
        if (of := roll()) and (body.get("roll") is True or rollstart.follows(scan.dir, of)):
            rollstart.both(scans, of, self.desk)
        with Handler.cut_lock:
            scan = Handler.now(self.scan)
            if scan is None or not scan.ready or strips.in_use(scan):
                return self.json({"error": "An export or a dust repair is running."}, 409)
            of, every = roll(), body.get("roll") is True
            try:
                anew = rollstart.turn(scans, rollstart._folders(scans, of) if every and of else [scan.dir], to, of, every)
            except rollstart.Busy as e:
                return self.json({"error": str(e)}, 409)
        return self.json({"anew": anew})

    # ---- what it asks of the scan open ----
    def scan_route(self, method: str, parts: list, query: dict):
        scan = self.scan
        if scan is None:
            return self.json({"error": "no scan"}, 503)
        if parts[1:] == ["scan"] and method == "GET":
            return self.json({**scan.info(), **without_infrared(scan)})
        # a frame that can be shown (Scan.info) answers what the Edit window asks of it while the others are made
        frame = len(parts) == 4 and parts[1] == "frame" and parts[2].isdigit() and int(parts[2]) in scan.density
        # a cut changed again while the last one is still made: taken at once, the newer opening takes the other's place
        early = frame or (parts[1:] == ["cut"] and method == "POST" and scan.total > 0 and not scan.error)
        if not scan.ready and not early:
            return self.not_ready(scan)
        if parts[1:2] == ["cut"] and len(parts) <= 3:
            return self.cut_route(method, parts[2:])
        if parts[1:] == ["upright"] and method == "POST":
            return self.json(scan.turn_upright(undo=self.body().get("undo") is True))
        if parts[1:] == ["strip.jpg"]:
            return self.send(scan.table_jpg(query.get("look") == "raw") if query.get("size") == "table" else scan.strip_jpg, "image/jpeg", headers=kept(query))
        if frame:
            return self.frame_route(method, scan, int(parts[2]), parts[3], query)
        if parts[1:] == ["export"] and method == "GET":  # how far the running export is
            return self.json(scan.export_progress())
        if parts[1:] == ["export", "preview"] and method == "GET":
            return self.export_preview(scan, query)
        if parts[1:] == ["export"] and method == "POST":
            return self.export(scan)
        if parts[1:] == ["export", "stop"] and method == "POST":  # after the frame in work; local addition
            return self.json({"stopping": scan.export_stop()})
        return self.json({"error": "not found"}, 404)

    def frame_route(self, method: str, scan: Scan, n: int, what: str, query: dict):
        if what == "density" and "crop" in query:  # a part at full size: crop=u0,v0,u1,v1
            try:
                d, rect = scan.density_crop(n, *(float(v) for v in query["crop"].split(",")[:4]), quiet=scan.quiet_of(n, query.get("noise")))
            except (TypeError, ValueError) as e:
                return self.json({"error": str(e)}, 400)
            body, said = scan.packed(n, d)
            return self.send(body, "application/octet-stream", headers={**said, "X-Rect": ",".join(repr(v) for v in rect)})
        if what == "density":  # noise: how far the colour noise is taken out of it (without: as the settings of the frame say)
            quiet = scan.quiet_of(n, query.get("noise"))
            d = scan.level(n, qint(query, "level", 0, 0, 3), quiet)
            body, said = scan.packed(n, d)
            return self.send(body, "application/octet-stream", headers={**said, "X-Noise": quiet})
        if what == "sharpness":
            return self.json(scan.sharpness(n))
        if what == "optisave":  # how large OptiSave would write the frame
            return self.json(scan.optisave(n))
        if what == "noise":
            return self.json(scan.noise(n))
        if what == "thumb.jpg":
            return self.send(scan.thumb(n, qint(query, "size", 240, 60, 4096)), "image/jpeg", headers=kept(query))
        if what == "settings":
            if method == "PUT":  # ?was=: the turn the page had (put_frame_settings)
                return self.json(scan.put_frame_settings(n, self.body(), int(query["was"]) if query.get("was", "").isdigit() else None))
            return self.json(scan.settings(n))
        if what == "detail.jpg":
            try:
                settings = json.loads(query["settings"]) if "settings" in query else scan.settings(n)
                kind = query.get("for")  # the view that asks: a newer request of the same view takes this one's place
                if "fit" in query:
                    body = scan.detail_fit(n, settings, qint(query, "fit", None, 16, 16384), kind)
                else:
                    body = scan.detail_crop(n, settings, qfloat(query, "x", 0.5), qfloat(query, "y", 0.5),
                                            qint(query, "w", 900, 16, 4096), qint(query, "h", 900, 16, 4096), kind)
            except Superseded:  # the page has asked for another picture since, and dropped this request
                return self.json({"error": "superseded"}, 409)
            except (ValueError, KeyError) as e:
                return self.json({"error": str(e)}, 400)
            return self.send(body, "image/jpeg")
        if what == "pixel":
            settings = json.loads(query["settings"]) if "settings" in query else None  # instead of the saved ones
            d = scan.level(n, qint(query, "level", 0, 0, 3), scan.quiet_of(n, settings and settings.get("colour_noise", 0)))
            # x, y in texel units of that level, a texel's centre at +0.5: bilinear, as the GPU samples
            x, y = qfloat(query, "x", None), qfloat(query, "y", None)
            if not (0 <= y <= d.shape[0] and 0 <= x <= d.shape[1]):
                return self.json({"error": "outside"}, 400)
            x, y = x - 0.5, y - 0.5
            x0, y0 = int(np.floor(x)), int(np.floor(y))
            fx, fy = x - x0, y - y0
            at = lambda yy, xx: d[min(max(yy, 0), d.shape[0] - 1), min(max(xx, 0), d.shape[1] - 1)]
            top = at(y0, x0) * (1 - fx) + at(y0, x0 + 1) * fx
            bottom = at(y0 + 1, x0) * (1 - fx) + at(y0 + 1, x0 + 1) * fx
            space = query.get("space", "srgb")
            if space not in ("srgb", "p3", "p3proof"):
                return self.json({"error": "space: srgb, p3 or p3proof"}, 400)
            rgb = chain.to_bytes(scan.render(n, top * (1 - fy) + bottom * fy, settings, space)).tolist()
            return self.json({"x": x + 0.5, "y": y + 0.5, "rgb": rgb})
        return self.json({"error": "not found"}, 404)

    def export_preview(self, scan: Scan, query: dict):
        try:
            options = export_options(query)
            n = qint(query, "frame", None, 1, 1 << 30)
            if n not in scan.density:
                raise ValueError("no such frame")
            size = qint(query, "size", PREVIEW, 0, 1 << 16)
        except ValueError as e:
            return self.json({"error": str(e)}, 400)
        body, state = scan.preview(n, options["format"], options["border"], options["fit"], options["margin"], options["margin_colour"], size)
        return self.send(body, "image/jpeg", headers={"X-Dust": state} if state else None)

    def export(self, scan: Scan):
        options = self.body()
        scan.settled()  # an export asked for in the first seconds of a scan: its frames are turned first
        try:
            opts = export_options(options)
        except ValueError as e:
            return self.json({"error": str(e)}, 400)
        fmt = opts["format"]
        wanted = options.get("frames") or sorted(scan.density)
        wanted = [int(n) for n in wanted]
        if any(n not in scan.density for n in wanted):
            return self.json({"error": "no such frame"}, 400)
        into = None
        if options.get("folder"):
            into = Path(str(options["folder"])).expanduser()
            if not into.is_absolute() or not into.is_dir():
                return self.json({"error": f"The export folder is not there: {options['folder']}. Choose another."}, 400)
        started = time.time()
        if "targets" in options:  # every format in one go: a frame is developed once for all of them (Scan.export_many)
            targets = options["targets"]
            try:
                if not isinstance(targets, list) or not targets or not all(isinstance(t, dict) for t in targets):
                    raise ValueError("targets: a list of formats with their options")
                many = [{**export_options(t), "into": None} for t in targets]
            except ValueError as e:
                return self.json({"error": str(e)}, 400)
            for t, m in zip(targets, many):
                if t.get("folder"):
                    m["into"] = Path(str(t["folder"])).expanduser()
                    if not m["into"].is_absolute() or not m["into"].is_dir():
                        return self.json({"error": f"The export folder is not there: {t['folder']}. Choose another."}, 400)
            try:
                roll = rollfolder.Files.of(scan, many, wanted, Handler.desk)  # a strip in a roll: into the folder of the roll; local addition
            except strips.No as e:
                return self.json({"error": str(e)}, e.status)
            results = scan.export_many(wanted, many, roll)
            if results is None:
                return self.json({"error": "an export is running"}, 409)
            out = {"results": results, "seconds": round(time.time() - started, 1)}
            if scan.export_dust["repaired"] or scan.export_dust["unrepaired"]:
                out["dust"] = scan.export_dust
            return self.json(out)
        scan.export_note = ""
        files = scan.export(wanted, fmt, opts["border"], into, opts["fit"], opts["margin"], opts["margin_colour"], opts["optisave"])
        if files is None:
            return self.json({"error": "an export is running"}, 409)
        out = {"files": files, "seconds": round(time.time() - started, 1)}
        if scan.export_note:
            out["note"] = scan.export_note
        if opts["optisave"]:
            out["optisave"] = scan.export_saved
        if scan.export_dust["repaired"] or scan.export_dust["unrepaired"]:
            out["dust"] = scan.export_dust
        return self.json(out)

    @staticmethod
    def asked(what: str, options: dict | None = None) -> dict | None:
        """A job of the scanner asked for, with its options, into the log (support.note): what the person chose is said
        nowhere else once the program is closed. Returns the options."""
        support.note(f"asked: {what}" + (f" {json.dumps(options)}" if options else ""))
        return options

    def scanner_route(self, method: str, parts: list, query: dict):
        station = self.station
        if method == "GET" and parts == []:
            return self.json(station.snapshot())  # what is stored; never touches USB
        if method == "GET" and parts == ["plan"] and scanner.plain_name(query.get("scan")) and query["scan"] != desk.NOTHING:  # the frames of the preview named (NegPy's backend)
            if not scanner.plain_name(query["scan"]):
                return self.json({"error": "Which preview?"}, 400)
            plan = station.plan(station.scans / query["scan"])
            return self.json({**plan, "mirror": handover.side(station.scans / query["scan"])})
        if method == "GET" and parts == ["negative"]:  # a frame as a linear 16-bit TIFF for another program (NegPy)
            return self.negative(query)
        if method == "GET" and parts == ["plan"]:  # the frames of the open scan, when it is a preview; reads its file only
            scan = Handler.strip(self, method, query)
            return self.json(station.plan(scan.dir) if scan is not None else {"error": "No scan is open."})
        if method == "GET" and parts == ["strip"]:
            fine = query.get("fine") == "1"  # the picture the Scan window shows large
            if "changed_after" in query:  # the rows a later pass of a frame rewrote after that revision: one span
                revision, first, rows = station.strip_changes(int(query["changed_after"]), fine)
            else:
                first, rows, revision = station.strip_view(int(query.get("since", 0)), fine)
            body = rows.astype("<u2").tobytes()
            return self.send(body, "application/octet-stream",
                             headers={"X-First": first, "X-Rows": len(rows), "X-Width": rows.shape[1], "X-Revision": revision})
        if method == "GET" and parts == ["hand"]:  # the pass of a scanner fed by hand under way, at 300 dpi (scanner.HandPicture)
            picture, first, rows = station.hand_rows(int(query.get("id", 0)), int(query.get("since", 0)))
            return self.send(rows.astype("<u2").tobytes(), "application/octet-stream",
                             headers={"X-Id": picture.id if picture else 0, "X-First": first, "X-Rows": len(rows), "X-Width": rows.shape[1]})
        if method == "POST" and len(parts) == 1:
            if parts[0] == "cancel":  # {"eject": true}: the holder comes out after the stopped pass (the Eject button)
                taken = station.cancel(eject=(self.asked("cancel", self.body()) or {}).get("eject") is True)
                return self.json(station.snapshot(), 202 if taken else 409)  # 409: too late to stop it (Station.cancel)
            if parts[0] == "new-strip":  # the scan open is put away too: the windows start empty
                self.asked("new-strip")
                if not station.new_strip():
                    return self.json({"error": "The scanner is busy: try again when it is done."}, 409)
                with Handler.desk.lock:  # it stays open for a page that edits it (app/desk.py)
                    Handler.desk.look()
                    Handler.scan = Handler.early = None
                return self.json(station.snapshot())
            if parts[0] == "same-strip":  # {"same": the strip that was ejected goes in again}, before its Preview; local addition
                taken = station.same_strip((self.asked("same-strip", self.body()) or {}).get("same") is not False)
                return self.json(station.snapshot(), 200 if taken else 409)
            jobs = {"connect": station.connect, "prepare": station.prepare, "start": station.start, "load": station.load, "eject": station.eject,
                    "calibrate": station.calibrate}
            if parts[0] == "scan":
                options = self.body()
                if isinstance(options, dict) and "mirror" not in options:  # another program (NegPy): the side chosen last here
                    options["mirror"] = handover.last_side(station.scans)
                accepted = station.scan(self.asked("scan", options))
            elif parts[0] == "frames":
                options = self.body()
                if isinstance(options, dict) and "mirror" not in options and scanner.plain_name(options.get("name")):
                    found = handover.side(station.scans / options["name"])  # the frames lie as on their preview
                    options["mirror"] = handover.last_side(station.scans) if found is None else found
                accepted = station.scan_frames(self.asked("frames", options))
            elif parts[0] == "frame":  # an 8200i or 8300i: the frame the holder was pushed to (Station.frame)
                options = self.body()
                if not isinstance(options, dict):
                    return self.json({"error": "Which resolution?"}, 400)
                options.setdefault("mirror", handover.last_side(station.scans, hand=True))
                accepted = station.frame(self.asked("frame", options))
            elif parts[0] in jobs:
                self.asked(parts[0])
                accepted = jobs[parts[0]]()
            else:
                return self.json({"error": "not found"}, 404)
            if not accepted:
                support.note(f"{parts[0]}: not taken, the scanner is busy")
            return self.json(station.snapshot(), 202 if accepted else 409)
        return self.json({"error": "not found"}, 404)

    def negative(self, query: dict):
        """GET /api/scanner/negative?scan=NAME&frame=N: frame N on the film of the scan NAME as a linear 16-bit TIFF
        (app/handover.py), for another program that develops it itself (NegPy). A preview is cut from its plan; a scan of
        frames as the DNG export cuts it. 409 while a job still writes into that scan."""
        station = self.station
        name, number = query.get("scan"), query.get("frame", "")
        if not scanner.plain_name(name) or not number.isdigit() or int(number) < 1:
            return self.json({"error": "scan=NAME&frame=N (from 1) are needed"}, 400)
        folder, number = station.scans / name, int(number)
        if not (folder / "pass.raw").is_file():
            return self.json({"error": f"There is no scan {name}."}, 404)
        link = link_inside(folder)
        if link:
            return self.json({"error": linked(link)}, 400)
        now = station.snapshot()
        if now["busy"] and now["folder"] and Path(now["folder"]).resolve() == folder.resolve():
            return self.json({"error": "The scanner is still writing this scan."}, 409)
        about = jsonfile.read(folder / "scan.json")
        try:
            if about.get("dpi") == scanner.meter.PRESCAN_DPI and "frames" not in about:
                plan = station.plan(folder)
                if "error" in plan:
                    return self.json({"error": plan["error"]}, 409)
                words, dpi = handover.frame_of_preview(folder, plan, number)
            else:
                words, dpi = handover.frame_of_scan(self.handed_scan(folder), number)
        except KeyError as e:
            return self.json({"error": str(e.args[0])}, 404)
        except RuntimeError as e:
            return self.json({"error": str(e)}, 500)
        return self.send(handover.tiff_bytes(words, dpi), "image/tiff", headers={"X-Dpi": dpi, "X-Frame": number})

    def handed_scan(self, folder: Path) -> "Scan":
        """The scan in `folder`, opened and ready: the one the page has open when it is that one, else one opened here
        (kept while its files stay as they are). RuntimeError when it does not open."""
        shown = Handler.desk.of(folder.resolve())
        if shown is not None and shown.ready:
            shown.settled()
            return shown
        key = tuple((folder / f).stat().st_mtime_ns if (folder / f).exists() else 0 for f in ("pass.raw", "scan.json", "cut.json"))
        with Handler.handed_lock:
            if Handler.handed and Handler.handed[0] == (str(folder.resolve()), key):
                return Handler.handed[1]
            scan = Scan(folder, bool(handover.side(folder)))
            scan.load()
            if not scan.ready:
                raise RuntimeError(scan.error or f"The scan {folder.name} did not open.")
            scan.settled()  # its frames are handed on turned, as when the turn came before `ready`
            Handler.handed = ((str(folder.resolve()), key), scan)
            return scan

    def raw_crop(self, query: dict):
        """GET /api/raw/crop.jpg?source=live|scan&line=L&pixel=P&lines=N&pixels=M&step=S[&v=...]: a part of the raw negative (the
        pass as the sensor read it) at full resolution, a JPEG ceil(pixels/step) x ceil(lines/step), lines running down.
        line/lines are lines of the pass, pixel/pixels columns as displayed (turned over unless the film is mirrored: Scan.flipped), so a crop lies
        over the same place of the raw base picture. Clamped to the pass (X-Line, X-Pixel, X-Lines, X-Pixels say what came back);
        400 for a bad parameter or more than 2048 output pixels a side.
        source=scan: the open scan, in the look of strip.jpg?size=table&look=raw (gains, same white, colours from their own
        lines); 409 when none is open or it is not ready. source=live: the pass the scanner is making or made last, value/65535 with
        gamma 1/2.2, each colour from its own line (frames.shift, colours_aligned); 404 when there is no such
        pass or the region has no lines yet. Cacheable only for a scan, and only with `v`."""
        try:
            source = query["source"]
            numbers = {k: int(query.get(k, default)) for k, default in
                       (("line", 0), ("pixel", 0), ("lines", 256), ("pixels", 256), ("step", 1))}
        except KeyError:
            return self.json({"error": "source=live|scan is needed"}, 400)
        if source not in ("live", "scan"):
            return self.json({"error": "source must be live or scan"}, 400)
        line, pixel, lines, pixels, step = (numbers[k] for k in ("line", "pixel", "lines", "pixels", "step"))
        if source == "scan":
            scan = self.scan
            if scan is None or not scan.ready:
                return self.json({"error": "No scan is open." if scan is None else "The scan is not ready."}, 409)
            body, got = scan.raw_crop(line, pixel, lines, pixels, step)
            if body is None:
                return self.json({"error": "That region holds no lines of the pass."}, 404)
            headers = {"X-Have-Lines": scan.pass_lines(), "X-Dpi": scan.dpi, "X-Width": scan.width,
                       "Cache-Control": "max-age=3600" if "v" in query else "no-store"}
        else:
            live = self.station.raw_pass()
            if live is None:
                return self.json({"error": "There is no pass whose raw lines can be served."}, 404)
            have = self.station.raw_window(0, 0)[3]
            window = crop_window(line, pixel, lines, pixels, step, have, live["width"])
            rows, more = None, False
            lag = frames.shift(live["dpi"])  # red and green lag behind blue: the lines below the region are read with it
            if window is not None:
                rows, at, more, have = self.station.raw_window(window[0], window[2] + max(lag), step)
            if rows is None or not len(rows):
                return self.json({"error": "The region holds no lines yet.", "have_lines": have}, 404)
            line, pixel, lines, pixels = window
            lines = min(lines - (at - line), len(rows) * step)  # the part of the region that has its lines (raw_window)
            if lines < 1:
                return self.json({"error": "The region holds no lines yet.", "have_lines": have}, 404)
            line, count = at, -(-lines // step)
            cols = np.arange(pixel, pixel + pixels, step)
            cols = cols if live["mirror"] else live["width"] - 1 - cols  # as openscan.Scan.flipped
            picture = colours_aligned(rows[:, cols], lag, step, count)
            body = jpeg(np.clip(picture.astype(np.float32) / 65535, 0, 1) ** (1 / 2.2), 90)
            got = {"line": line, "pixel": pixel, "lines": lines, "pixels": pixels}
            headers = {"X-Have-Lines": have, "X-Dpi": live["dpi"], "X-Width": live["width"], "Cache-Control": "no-store",
                       **({"X-More": 1} if more else {})}  # lines of the region are still to come: the page asks again
        headers.update({"X-Line": got["line"], "X-Pixel": got["pixel"], "X-Lines": got["lines"], "X-Pixels": got["pixels"]})
        return self.send(body, "image/jpeg", headers=headers)

    def prefs(self, method: str, place: str | None = None):
        """What the person chose in the page (keys, panels, the options of the scanner): one JSON object, kept in the scans
        folder, because the page's own storage does not outlive the address the application serves it from."""
        path = scanner.SCANS / scanner.PREFS_FILE
        if scanner.away(scanner.SCANS):
            return self.json({"error": scanner.GONE}, 503)
        if place is not None and place != places.key(scanner.SCANS):  # local addition: of another window, made before the place was changed
            return self.json({"error": "The scans are kept in another place now. Load this page again."}, 409)
        if method == "PUT":
            text = json.dumps(self.body(), indent=1)
            if len(text) > PREFS_LIMIT:
                return self.json({"error": "too large"}, 400)
            path.parent.mkdir(parents=True, exist_ok=True)
            jsonfile.kept(path)  # one that cannot be read now is not written over, a damaged one is put aside
            atomic.write(path, text)
            places.chose(scanner.SCANS, text)
            return self.json({"ok": True})
        return self.json(jsonfile.read(path))

    def scans_folder(self, body: dict):
        """Another folder for the scans: body["path"], or "default" (DEFAULT_SCANS), or the folder the person picks in
        the dialog of the system; or "place", one used before, or "here", the one of this computer (app/places.py). The editor's
        choices go along, and the scanner's calibration when the new folder has none; the scans and the rolls stay where they
        are. Kept in SETTINGS_FILE or places.FILE for the next start. Not while the scanner or anything else works on a strip."""
        no = Handler.not_now()
        if no:
            return self.json({"error": no}, 409)
        chosen = None
        if not any(body.get(k) for k in ("place", "here", "default", "path")):
            try:
                chosen = desktop.choose_folder("Folder for the scans")
            except desktop.NoDialog as e:
                return self.json({"error": str(e)}, 501)
            if chosen is None:
                return self.json({"cancelled": True})
        with Handler.place_lock:  # not while the dialog is open: another window may change it meanwhile, and this one then goes on from there
            said, status = Handler.another_place(body, chosen)
        return self.json(said, status)

    @staticmethod
    def not_now() -> str | None:
        """Why the place of the scans cannot be changed now; None when it can. Local addition."""
        if Handler.station is not None and Handler.station.snapshot()["busy"]:
            return "The scanner is busy: choose the folder when it is done."
        if finish.finish.state["running"]:
            return "A roll is being archived or brought back: choose the folder when that is done."
        return at_work()

    @staticmethod
    def another_place(body: dict, chosen: Path | None) -> tuple[dict, int]:
        """`scans_folder` with the folder known (`chosen`: picked in the dialog), one at a time (place_lock): the answer and its status. A
        refusal leaves everything as it was, also what is known of the folder. Local addition."""
        station, was = Handler.station, scanner.SCANS
        no = Handler.not_now()  # begun while the dialog was open
        if no:
            return {"error": no}, 409
        try:
            if body.get("place"):
                folder = next((Path(e["full"]) for e in places.others(was) if e["full"] == body["place"] and e["there"]), None)
                if folder is None and body["place"] == str(was) and scanner.holds(was):  # another window was there first
                    folder = was
                if folder is None:
                    return {"error": "These scans cannot be reached now: is their disk connected?"}, 409
            elif body.get("here"):
                folder = places.this_computer(DEFAULT_SCANS)
            elif body.get("default"):
                if DEFAULT_SCANS is None:
                    return {"error": "no default folder here"}, 400
                folder = DEFAULT_SCANS
            else:
                folder = chosen or Path(str(body["path"])).expanduser()
                if not folder.is_absolute():
                    return {"error": "not a folder: " + str(folder)}, 400
                folder = folder.resolve()  # as `was` is
                if chosen:
                    folder = places.picked(folder, was)
                else:  # taken by its word: no folder of its own is made in it
                    places.fits(folder, was)
            folder = folder.resolve()
            places.refused(folder)
        except places.No as e:
            return {"error": str(e)}, 400
        anew = bool(body.get("here") or body.get("default") or folder.is_dir() and not scanner.holds(folder))  # taken as it is, whatever was in it before
        if not anew and not folder.is_dir() and (places.was_used(folder) or scanner.away(folder)):  # not made anew: it would be on another disk
            return {"error": scanner.GONE}, 409
        made = [p for p in (folder, *folder.parents) if not p.exists()]

        def refuse(text: str, status: int) -> tuple[dict, int]:
            for p in made:  # empty, or it stays
                with contextlib.suppress(OSError):
                    p.rmdir()
            return {"error": text}, status
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".optiscan-write-test"
            probe.write_bytes(b"")
            probe.unlink()
        except OSError as e:
            return refuse(f"Cannot write into {folder_text(folder)}: {e.strerror or e}", 400)
        missed = []
        with finish.finish.lock:  # no roll begins to be archived from here on
            no = Handler.not_now()
            if no or station is not None and not station.set_scans(folder):  # begun since; the station takes it only while it has no job
                return refuse(no or "The scanner is busy: choose the folder when it is done.", 409)
            if anew:
                places.anew(folder)
            if folder != was:
                try:
                    places.along(was, folder)
                except OSError as e:  # the settings there stay as they are
                    print(f"the settings did not go along to {folder}: {e}", file=sys.stderr, flush=True)
                    places.now(folder)
                    missed = [scanner.PREFS_FILE]
            missed += [n for n in carry_choices(was, folder) if n not in missed]
            with Handler.desk.lock:  # no strip of the new place is opened before those of the old one are put away
                scanner.SCANS = folder
                if folder != was:
                    Handler.none_open()
        if folder != was:
            with Handler.handed_lock:  # held while a strip is read, which looks at the desk: never waited for with the locks above
                Handler.handed = None
            rollstart.late(folder)
        kept = places.written(folder)
        if SETTINGS_FILE is not None:
            try:
                SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
                doc = json.loads(SETTINGS_FILE.read_text()) if SETTINGS_FILE.is_file() else {}
                doc = doc if isinstance(doc, dict) else {}
                doc["scans"] = str(folder)
                atomic.write(SETTINGS_FILE, json.dumps(doc, indent=1))
                kept = True
            except (OSError, ValueError):
                pass
        return {"path": folder_text(folder), "full": str(folder), "kept": kept, "not_copied": missed}, 200

    @staticmethod
    def none_open() -> None:
        """No strip is open any more: those that were lie in the place left behind. Local addition."""
        with Handler.desk.lock:
            for scan in {*Handler.desk.scans.values(), *(s for s in (Handler.scan, Handler.early) if s is not None)}:
                scan.dropped = True
                Handler.desk.forget(scan.dir)
            Handler.scan = Handler.early = Handler.earlier = None

    def reveal(self, body: dict | None = None):
        """Shows a folder in the file manager: body["path"] (a scan, a folder of the export), else the scans folder. With "inside"
        what is in it (a local addition)."""
        if (body or {}).get("path"):
            d = Path(str(body["path"])).expanduser()
            if not d.is_absolute() or not d.is_dir():
                return self.json({"error": "not there (yet): " + str(body["path"])}, 404)
            if (d / "Contents" / "Info.plist").exists():  # an application or another bundle: open would start it
                return self.json({"error": "not a folder to show: " + str(d)}, 400)
        else:
            d = scanner.SCANS
            if not d.is_dir():
                return self.json({"error": "the scans folder does not exist yet"}, 404)
        (desktop.show_inside if (body or {}).get("inside") else desktop.show_folder)(d)
        return self.json({"path": folder_text(d)})

    def calibration(self) -> dict:
        """The stored calibration of the scanner ({} when there is none) and, as "applied", the date of the one the open scan uses."""
        doc = defects.load(scanner.SCANS / scanner.CALIBRATION_FILE)
        if not doc:
            return {}
        scan = self.scan
        return {**doc, "applied": scan.calibration["date"] if scan is not None and scan.calibration else None,
                "scan": scan.dir.name if scan is not None else None}

    def holder_changed(self):
        """POST /api/cut/holder: the holder was named anew on the page (editor.json "holder"). The open scan is opened
        again, so its frames are found with that holder at once, unless its windows were set in Cut (a cut of the
        person's, Auto crop included): those stay. {"recut": true} when the scan is opened again."""
        scan = Handler.now(getattr(self, "scan", Handler.scan))
        if scan is None or scan.cut or scan.holder == scanner.holder_choice(scanner.SCANS):
            return self.json({"recut": False, "kept": scan is not None and bool(scan.cut)})
        Handler.reopen(scan)
        return self.json({"recut": True, "kept": False})

    def not_ready(self, scan: "Scan | None"):
        """503: the scan is being opened, ask again. 500: it could not be opened, and asking again is no use."""
        if scan is not None and scan.error and not scan.dropped:
            return self.json({"error": scan.error}, 500)
        return self.json({"error": "not ready"}, 503)

    def cut_route(self, method: str, parts: list):
        """GET /api/cut: the windows in force; POST /api/cut {"windows", "origin"?}: the person's windows; DELETE /api/cut or
        POST /api/cut/reset: the found ones. A change opens the scan again, which makes the pictures of the new windows."""
        scan = self.scan
        if method == "GET" and not parts:
            return self.json(scan.cut_info())
        moved = None
        body = self.body() if method == "POST" and (not parts or parts == ["auto"]) else None
        # One change at a time, from the scan in force when its turn comes: two that crossed would each open a scan of
        # their own, and the one left behind (not dropped) would go on, write its cache and take the other's away.
        with Handler.cut_lock:
            scan = Handler.now(self.scan)
            if scan is None or not scan.total or scan.error:  # opened anew since this request came: asked again (cut.js)
                return self.not_ready(scan)
            # An export or a dust job reads this scan's windows and frame settings while it runs; a cut would change them under it
            marks = getattr(scan, "dust_marks", None)
            if scan.export_lock.locked() or (marks is not None and (marks.job["running"] or marks.mending.locked())):
                return self.json({"error": "An export or a dust repair is running: the cut can change once it has ended."}, 409)
            if method == "POST" and not parts:
                try:
                    was = [tuple(w) for w in scan.windows]
                    scan.put_cut(body.get("windows"), body.get("origin"))
                    now = Scan.cut_of(scan.dir) or []
                    moved = [n for n, w in enumerate(now, 1) if n > len(was) or w != was[n - 1]]  # the frames whose picture is another now
                except ValueError as e:
                    return self.json({"error": str(e)}, 400)
            elif method == "POST" and parts == ["auto"]:
                if not scan.ready:
                    return self.json({"error": "not ready"}, 503)
                try:
                    said = scan.auto_cut(body.get("trim", 0))
                except ValueError as e:
                    return self.json({"error": str(e)}, 400)
                self.recut(scan)
                return self.json({"ok": True, **said})
            elif (method == "DELETE" and not parts) or (method == "POST" and parts == ["reset"]):
                if not scan.ready:
                    return self.json({"error": "not ready"}, 503)
                scan.reset_cut()
            else:
                return self.json({"error": "not found"}, 404)
            self.recut(scan, moved)
        return self.json({"ok": True})

    @staticmethod
    def recut(scan: "Scan", moved: list | None = None) -> None:
        """The scan opened again after its cut was changed: what is left of the old opening is given up (Scan.dropped),
        the new one reads back the previews of the windows that stayed (Scan(prior=)) and begins with the frames in
        `moved`."""
        scan.dropped = True
        new = Scan(scan.dir, scan.mirror, prior=scan)
        new.first = list(moved or [])
        Handler.put(new)
        threading.Thread(target=new.load, daemon=True).start()

    def calibrate_from(self, body: dict):
        """Makes the calibration from the dark and white lines of a stored scan and opens the scan again with it."""
        d, bad = self.folder_of(body)
        if bad:
            return self.json({"error": bad[0]}, bad[1])
        name = d.name if body.get("path") else str(body["name"])
        if not d.is_dir():
            return self.json({"error": "no such scan"}, 404)
        raw = d / "pass.raw"
        if raw.is_file() and frames.pass_width(raw) != defects.WIDTH:
            return self.json({"error": "This pass has lines of another width; the calibration is for 5184 pixels."}, 400)
        try:
            doc = self.station.store_calibration(d, name)
        except ValueError as e:
            return self.json({"error": str(e)}, 400)
        scan = Handler.now(self.scan)
        if scan is not None:  # the open scan is made again with the new columns left out
            Handler.reopen(scan)
        return self.json({**doc, "applied": None})

    @staticmethod
    def folder_of(body: dict):
        """(directory, None) for the scan a request names: "name" is a folder of scanner.SCANS, "path" any folder; (None, (message, status))
        when it names nothing usable."""
        if body.get("path"):
            d = Path(str(body["path"])).expanduser()
            if not d.is_absolute() or not d.is_dir():
                return None, ("not a folder: " + str(body["path"]), 400)
            return d, None
        name = str(body.get("name", ""))
        if not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name:
            return None, ("bad name", 400)
        return scanner.SCANS / name, None

    def open_folder(self, body: dict):
        """Opens a folder that need not be in the scans folder: the one in body["path"], or, without it, the one the person picks
        in a dialog (a cancelled dialog is a quiet answer, not an error)."""
        if not body.get("path"):
            try:
                picked = desktop.choose_folder("Folder of a scan (with pass.raw)")
            except desktop.NoDialog as e:
                return self.json({"error": str(e)}, 501)
            if picked is None:
                return self.json({"cancelled": True})
            body = {**body, "path": str(picked)}
        return self.open(body)

    def export_folder(self, body: dict):
        """A dialog for choosing a folder for the exports: {"path", "text"} of the folder picked,
        {"cancelled": true} when the dialog was closed."""
        try:
            d = desktop.choose_folder("Folder for the exported frames")
        except desktop.NoDialog as e:
            return self.json({"error": str(e)}, 501)
        if d is None:
            return self.json({"cancelled": True})
        return self.json({"path": str(d), "text": folder_text(d)})

    def open(self, body: dict):
        """Makes the named scan (or the folder at "path") the one the editor serves. "beside": it is only held open, and the
        one opened last stays that (static/manystrips.js; local addition)."""
        d, bad = self.folder_of(body)
        if bad:
            return self.json({"error": bad[0]}, bad[1])
        try:
            places.refused(d, places.STRIP_OF_ONE)  # before anything in it is read or written; local addition
        except places.No as e:
            return self.json({"error": str(e)}, 409)
        if d.resolve() in finish.GOING:  # local addition
            return self.json({"error": "This strip is on its way to the Recycle Bin."}, 409)
        if not (d / "pass.raw").is_file():
            if (d / "sensor.raw").is_file():
                return self.json({"error": "This folder holds a wide pass that was not developed (sensor.raw, no pass.raw). That kind is not opened yet."}, 404)
            if (d / "strip.tif").is_file():
                return self.json({"error": "This folder holds only strip.tif. That kind is not opened yet."}, 404)
            return self.json({"error": "no pass.raw in that scan"}, 404)
        link = link_inside(d)
        if link:  # before anything in the folder is read or written
            return self.json({"error": linked(link)}, 400)
        mirror = body.get("mirror")
        if mirror is None:
            about = jsonfile.read(d / "scan.json")
            mirror = bool(about.get("mirror")) if about else Handler.mirror
        else:  # the person turned the film over in the page: the scan keeps it
            if jsonfile.read(d / "scan.json").get("mirror") != bool(mirror):
                jsonfile.change(d / "scan.json", mirror=bool(mirror))
        beside = body.get("beside") is True
        if not beside:
            if body.get("earlier"):  # chosen among the scans made before; it stays one when it is only turned over
                Handler.earlier = d.resolve()
            elif Handler.earlier != d.resolve():
                Handler.earlier = None
        new = Scan(d.resolve(), bool(mirror))
        with Handler.desk.lock:
            early, kept = Handler.early, Handler.desk.of(new.dir)
            if early is not None and early.dir == new.dir:
                Handler.early = None
            else:  # of another strip, which is opened later: it waits
                early = None
            if early is not None and early.start.mark != new.start.mark:  # its roll has given it a start since
                new.prior, early = early, None
            if early is not None and early.mirror == new.mirror and not early.error:
                scan = early  # made while the holder was on its way back: ready, or nearly
            elif kept is not None and desk.same(kept, new):  # open already, with the export or the repair that runs on it
                scan = kept
            else:
                scan = new
                threading.Thread(target=scan.load, daemon=True).start()
            Handler.desk.look()
            if not beside:
                Handler.scan = scan
            Handler.desk.hold(scan)
        return self.json({**scan.named(), "name": d.name, "path": str(d.resolve()), "mirror": bool(mirror)})

    def do_GET(self):
        self.guarded("GET")

    def do_POST(self):
        self.guarded("POST")

    def do_DELETE(self):
        self.guarded("DELETE")

    def do_PUT(self):
        self.guarded("PUT")

    def guarded(self, method):
        # Only this machine's own page: a page of another site open in a browser could otherwise post to the scanner.
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        port = self.server.server_address[1]
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}") or (origin and urlparse(origin).netloc != host):
            return self.json({"error": "not from this page"}, 403)
        try:
            self.route(method)
        except BodyTooLarge as e:
            self.reply_error(str(e), 413)
        except desk.Closed as e:  # of a question to the scanner about a strip (its plan)
            self.json({"error": str(e), "closed": e.on}, 409)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError) as e:  # what the request carried was not usable
            if not isinstance(e, ValueError):  # a ValueError is how a handler refuses; the others may be a fault of the server's own
                traceback.print_exc()          # code as well: the trace goes to the log, so one is not taken for a bad request
            self.reply_error(str(e) or type(e).__name__, 400)
        except ConnectionError:  # the page went away before the answer (a reload): nothing to say, nobody to say it to
            pass
        except OSError as e:  # a folder that cannot be written or read: said, not a connection dropped
            self.reply_error(scanner.GONE if scanner.away(scanner.SCANS) else f"{e.strerror or type(e).__name__}: {e.filename or e}", 500)
        except Exception as e:  # a fault of the server: answered and written to stderr, not a dropped connection
            traceback.print_exc()
            self.reply_error(f"{type(e).__name__}: {e}", 500)

    def reply_error(self, message: str, status: int):
        # into the log (support.start_log): what was asked and why it was refused or failed
        print(f"{time.strftime('%H:%M:%S')} {self.command} {self.path.split('?')[0]} -> {status} {message}", file=sys.stderr, flush=True)
        try:
            self.json({"error": message}, status)
        except OSError:
            pass  # the page went away


# What route answers without a scan open: (method, the path below /api) -> the answer of a handler to a query.
PROGRAM = {
    ("GET", "frames"): framelist.route,  # the frames of several strips in one row; local addition
    ("GET", "project"): Handler.project,
    ("POST", "project", "delete"): Handler.project_deleted,
    ("GET", "prefs"): lambda h, query: h.prefs("GET"),
    ("PUT", "prefs"): lambda h, query: h.prefs("PUT", query.get("place")),
    ("GET", "infrared"): Handler.infrared,
    ("GET", "memory"): lambda h, query: h.json(memory_now()),
    ("GET", "scans"): lambda h, query: h.json(scan_list(scanner.SCANS)[0]),
    ("GET", "scans", "folder"): Handler.where_scans,
    ("GET", "scans", "there"): lambda h, query: h.json({"there": not scanner.away(scanner.SCANS), "place": places.key(scanner.SCANS)}),  # asked again and again (places.js); local addition
    ("POST", "scans", "folder"): lambda h, query: h.scans_folder(h.body()),
    ("POST", "reveal"): lambda h, query: h.reveal(h.body()),
    ("GET", "update"): lambda h, query: h.json(support.check_update(force=query.get("force") == "1")),  # the newest release on GitHub against this program
    ("POST", "link"): Handler.link,
    ("GET", "report"): Handler.report_contents,
    ("POST", "report"): Handler.report,
    ("POST", "page-error"): Handler.page_error,
    ("GET", "calibration"): lambda h, query: h.json(h.calibration()),
    ("POST", "calibration", "from-scan"): lambda h, query: h.calibrate_from(h.body()),
    ("POST", "film"): Handler.film,
    ("POST", "film-line"): Handler.film_line,
    ("POST", "develop"): Handler.develop,
    ("POST", "open"): lambda h, query: h.open(h.body()),
    ("POST", "open-folder"): lambda h, query: h.open_folder(h.body()),
    ("POST", "export-folder"): lambda h, query: h.export_folder(h.body()),
    ("POST", "cut", "holder"): lambda h, query: h.holder_changed(),
}


dust.open_still = lambda folder: Handler.desk.has(folder)  # the marks of every strip that is open are kept; local addition
rollstart.opened, rollstart.anew = (lambda folder: Handler.desk.of(folder.resolve())), (lambda scan: Handler.recut(scan))  # a strip whose start changed; local addition


def memory_now() -> dict:
    """For the slider in Settings: what the program takes, in bytes, and the bounds of its limit and the usual one, in GB."""
    least, most, usual = memory.bounds()
    return {"used": memory.used(), "least": least, "most": most, "usual": usual}


def let_pictures_go(short: bool) -> bool:
    """Short of memory: the pictures kept of the strips that are open (app/desk.py), the one asked for longest ago first, those at
    work left alone; one strip a look, so that no more goes than has to. Local addition: upstream has one scan open."""
    if not short:
        return False
    with Handler.desk.lock:
        Handler.desk.look()
        held = [scan for scan in Handler.desk.scans.values() if not desk.busy(scan)]
    return any(scan.let_go() for scan in held)


def let_model_go(short: bool) -> bool:
    """The model of the dust repair (dust.let_lama_go), but not while the scanner works: a repair begun during the pass would load it
    again, and that keeps the thread that takes the lines waiting (docs/several-strips.md). Local addition."""
    station = getattr(Handler, "station", None)
    return not (station is not None and station.at_work()) and dust.let_lama_go(short)


def look_after_memory() -> None:
    """The memory limit of the settings held (app/memory.py): the pictures kept of the open scans go first, then the model."""
    keeper = memory.keeper
    keeper.chosen = lambda: jsonfile.read(scanner.SCANS / scanner.PREFS_FILE).get("memory")
    keeper.spares = [let_pictures_go, let_model_go]
    threads.tight = lambda: keeper.short
    keeper.start()


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # the page asks for ~30 modules at once; with the 5 of the standard library some were refused


def editor(station, port: int = 0) -> Server:
    """The editor's server on `port` (0: a free one) with its scanner, bound and not yet serving. Everything the
    application (packaging/optiscan_app.py) and the editor run from a checkout (main) set up alike is set up here, so
    that neither lacks what the other has."""
    from optiscan import moves
    moves.select = moves.DEFAULT  # fast holder moves in eighth steps, as the commands make them
    moves.percent = moves.FAST_PERCENT  # and at the commands' top speed (before 2026-12-11 the app's were at the vendor's 80 %)
    station.on_lines_in = lines_in
    station.on_job_done = rolls.Joining(station)  # a finished scan joins its roll
    rollstart.late(scanner.SCANS)  # local addition
    station.awake = desktop.Awake().keep
    station.comes_out = True  # after a scan of frames, unless "Eject when the scan is done" is unticked; local addition
    desktop.full_speed()  # local addition
    scanner.away(scanner.SCANS)  # local addition: seen from the start
    station.note = support.note  # every message of the station into the log file
    Handler.station = station
    look_after_memory()
    desktop.no_nap()
    return Server(("127.0.0.1", port), Handler)


SIMULATED = {"135": "SimulatedDriver", "135i": "SimulatedDriver135i", "8200i": "SimulatedDriver8200i", "8300i": "SimulatedDriver8300i"}  # of app/simulated.py


def simulation(model: str, pass_raw: Path, preview_raw: Path | None = None):
    """A maker of drivers for a Station (scanner.Station, make_driver) that simulates `model` (a key of SIMULATED) on the
    stored pass. LookupError when app/simulated.py has no such driver. The models whose holder is pushed by hand take
    their preview from the same pass and have no way back to wait for."""
    kind = getattr(simulated, SIMULATED[model], None)
    if kind is None:
        raise LookupError(f"there is no simulated {model} here: app/simulated.py has no {SIMULATED[model]}")
    if model in models.BY_HAND:
        return lambda report: kind(pass_raw, report=report)

    def make(report):
        driver = kind(pass_raw, report=report, preview_raw=preview_raw)
        driver.return_seconds = 8.0
        return driver
    return make


def leave(server: Server, station) -> None:
    """Ctrl+C in the terminal: the scanner is brought to rest first, as the application does it (Station.release: a pass is stopped, the frames
    read whole are put together, the holder comes out), and the page goes on showing it. A second Ctrl+C ends at once. Local addition."""
    try:
        s = station.snapshot()
        if s["busy"] or s["connected"] and s["holder"] and not s["by_hand"]:
            now = f" ({s['activity']['text']})" if s["activity"] else ""
            print(f"Closing{now}: the frames read are put together first, and the holder comes out. Please wait. "
                  "Ctrl+C again ends at once, and the holder may stay inside.", flush=True)
            threading.Thread(target=server.serve_forever, daemon=True, name="last looks").start()
        station.release()
        s = station.snapshot()
        if s["holder"] and not s["by_hand"]:
            print(f"The holder is still inside. {(s['error'] or {}).get('text') or s['to_do'] or s['message']}", flush=True)
    except KeyboardInterrupt:
        print("Ended at once.", flush=True)
        os._exit(1)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("scan", type=Path, nargs="?", help="scan directory with pass.raw (none: the page offers a list)")
    parser.add_argument("--mirror", action="store_true", help="the film lay the other side up (for a scan without scan.json)")
    parser.add_argument("--port", type=int, default=8135)
    parser.add_argument("--simulate", type=Path, metavar="PASS_RAW", help="no scanner: replay this stored pass instead")
    parser.add_argument("--simulate-model", choices=tuple(SIMULATED), default="135",
                        help="with --simulate: the scanner simulated; an 8200i and an 8300i take their frames from the stored pass")
    parser.add_argument("--simulate-preview", type=Path, metavar="PASS_RAW", help="with --simulate: the stored 300 dpi pass that a Preview replays")
    parser.add_argument("--scans", type=Path, metavar="DIR", help="keep and list the scans in this folder instead of the default scans folder (scanner.SCANS, OPTISCAN_SCANS) (for a simulation: its scans are copies)")
    parser.add_argument("--scans-file", type=Path, metavar="FILE", help="as --scans, with the folder named in this text file; another folder chosen in the editor is written into it. The editor starts also while that folder cannot be reached")
    args = parser.parse_args(argv)
    try:  # local addition: nothing is written into the archive of a roll
        for folder in filter(None, (args.scan, args.scans)):
            places.refused(folder)
    except places.No as e:
        print(f"{folder}: {e}", file=sys.stderr)
        return 2
    if args.scans_file:  # local addition
        try:
            folder = places.named(args.scans_file)
            places.refused(folder)
            scanner.SCANS = places.begin(folder, args.scans_file.resolve(), args.scans_file.resolve())
        except (OSError, ValueError, places.No) as e:
            print(f"--scans-file: {e}", file=sys.stderr)
            return 2
        if scanner.away(scanner.SCANS):
            print(f"{scanner.SCANS}: {scanner.GONE} The editor starts without them.", file=sys.stderr, flush=True)
    elif args.scans:
        args.scans.mkdir(parents=True, exist_ok=True)
        scanner.SCANS = places.begin(args.scans.resolve())
    Handler.mirror = args.mirror
    if args.simulate:
        if not args.simulate.is_file():
            print(f"no such file: {args.simulate}", file=sys.stderr)
            return 2
        try:
            station = scanner.Station(simulation(args.simulate_model, args.simulate, args.simulate_preview), scanner.SCANS)
        except LookupError as e:
            print(e.args[0], file=sys.stderr)
            return 2
    else:
        station = scanner.Station(scans=scanner.SCANS)
    server = editor(station, args.port)
    if args.scan:
        scan = Scan(args.scan.resolve(), args.mirror)
        if not (scan.dir / "pass.raw").exists() and not (scan.cache / f"meta-{scan.ktag()}.json").exists():
            print(f"no pass.raw in {scan.dir}", file=sys.stderr)
            server.server_close()
            return 2
        Handler.scan = scan
        threading.Thread(target=scan.load, daemon=True).start()
    threading.Thread(target=dust.warm, daemon=True, name="optiscan-bg-model").start()  # before a pass runs, not in one; local addition
    print(f"http://127.0.0.1:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        leave(server, station)
    return 0


if __name__ == "__main__":
    sys.exit(main())
