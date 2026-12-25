"""The frames as the Rolls page shows them, about 640 pixels wide, kept in the folder of their strip so that a roll is sharp at the
first look, without a strip being opened: app-cache/sheet/<frame>-<key>-<picture>.jpg, about 40 kB each (1.5 MB for a roll of 36).
Written once a strip is open, after a frame of it was changed, and before the large previews they could be made of are cleared
(strips._clear); they stay then. <key> is made of what the files of the strip say (`key_of`), so whether one is still right is known
without opening anything; <picture> of what the open scan knows (Scan.frame_key), so that it is made once. One that is not right any more
is never shown: the page has the small picture of the whole strip until there is another. Local addition (Film-scanner, 2026-12-24),
not upstream."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
import time

from optiscan import atomic
from optiscan.picture import develop

SIZE = 640  # pixels across of a picture of the contact sheet
FOLDER = "sheet"  # below app-cache: a file there does not change the date of app-cache, which rolls.pictured looks at
REST = 1.5  # seconds without another change after which the pictures of a strip are written


def key_of(scan, n: int) -> str:
    """What frame `n` looks like, as far as the files say; `scan` need not be loaded (openscan.Scan of the folder is enough)."""
    about = (scan.dir / "pass.raw").stat()
    what = [1, develop.code(), about.st_mtime_ns, about.st_size, scan.ktag(), scan.film, scan.start.label(scan, n),
            {k: v for k, v in scan.settings(n).items() if k not in ("patch", "colour_noise")}]  # at this size there is no colour noise left
    return hashlib.sha1(json.dumps(what, sort_keys=True).encode()).hexdigest()[:12]


def kept(scan, n: int) -> bytes | None:
    """The picture of frame `n`, when there is one and it is right."""
    try:
        return next((scan.cache / FOLDER).glob(f"{n}-{key_of(scan, n)}-*.jpg")).read_bytes()
    except (StopIteration, OSError):
        return None


def write(scan, n: int) -> None:
    """The picture of frame `n` of a scan whose frames can be shown, unless it is there. Those of the frame as it was before go."""
    folder, key, look = scan.cache / FOLDER, key_of(scan, n), scan.look(scan.settings(n))
    path = folder / f"{n}-{key}-{scan.frame_key(n, look)[:8]}.jpg"
    if path.is_file():
        return
    data = scan.thumb(n, SIZE)
    if key_of(scan, n) != key:  # changed meanwhile: that change asks again
        return
    folder.mkdir(exist_ok=True)
    atomic.write(path, data)
    for old in folder.glob(f"{n}-*.jpg"):
        if old != path:
            atomic.remove(old, missing_ok=True, seconds=0.5)


def write_all(scan) -> None:
    for n in sorted(scan.density):
        if scan.dropped:
            return
        write(scan, n)


# ---- written behind the page's back ----
_due: dict = {}  # folder -> (when, scan)
_wake = threading.Condition()
_worker = None


def later(scan) -> None:
    """The pictures of `scan` are written in a moment: a slider that is dragged asks many times."""
    global _worker
    import openscan
    if not openscan.BACKGROUND:
        return
    with _wake:
        _due[scan.dir] = (time.monotonic() + REST, scan)
        if _worker is None:
            _worker = threading.Thread(target=_work, daemon=True, name="optiscan-bg-sheet")
            _worker.start()
        _wake.notify()


def _work() -> None:
    while True:
        with _wake:
            while not _due:
                _wake.wait()
            folder, (when, scan) = min(_due.items(), key=lambda of: of[1][0])
            left = when - time.monotonic()
            if left > 0:
                _wake.wait(left)
                continue
            del _due[folder]
        try:
            if not scan.dropped and scan.dir.is_dir():
                write_all(scan)
        except Exception as e:  # only a picture to look at: made again at the next opening
            print(f"{folder.name}: the pictures for the Rolls page were not kept: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        del scan  # not held in memory by who waits for the next
