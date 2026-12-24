"""Files written whole or not at all: through a file of their own beside them, renamed when complete.

A quit, a crash or a full disk in the middle leaves the old file (or none), never half of a new one. The name of
the file in between carries the process and the thread, so two writers (two threads, two copies of the app on one
scans folder) never write into the same one; the last rename wins.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import threading
import time
from pathlib import Path


WAITS = (0.02, 0.05, 0.1, 0.2, 0.4, 0.8) if os.name == "nt" else ()  # seconds between the tries of `patiently`


def _waits(seconds: float | None):
    """WAITS, or as many short ones as `seconds` take (local addition); none where WAITS has none."""
    if seconds is None:
        yield from WAITS
        return
    end = time.monotonic() + seconds
    while WAITS and time.monotonic() < end:
        yield 0.05


def patiently(step, seconds: float | None = None):
    """What step() gives. Windows refuses to rename over a file or to remove it while anything has it open (the page being
    sent it, a virus scanner), which is over in a moment: there it is tried again for a second and a half, or for `seconds`.
    Elsewhere an open file is no hindrance and a refusal is meant."""
    for wait in _waits(seconds):
        try:
            return step()
        except PermissionError:
            time.sleep(wait)
    return step()


def replace(tmp: Path, path: Path, seconds: float | None = None) -> None:
    """`tmp` renamed to `path`, over what is there."""
    patiently(lambda: os.replace(tmp, path), seconds)


def remove(path: Path, missing_ok: bool = False, seconds: float | None = 5.0) -> bool:
    """The file `path` removed. Local addition: tried for `seconds`, then a file still in use is left and said so, because a
    file too many must not cost a scan. False when it is left."""
    try:
        patiently(lambda: Path(path).unlink(missing_ok=missing_ok), seconds)
        return True
    except PermissionError as e:
        if not WAITS:
            raise
        print(f"not removed, still in use: {path} ({e.strerror})", file=sys.stderr, flush=True)
        return False


def carry(src: Path, path: Path, seconds: float | None = None) -> None:
    """`src` made into `path`, as `replace` does, where something may still read `src` (local addition). Windows renames no file
    that is open, but it lets it be read: refused for longer than `replace` waits, `src` is copied, and removed when it is let
    go (`remove`). With a `path` there already, which may be what is in use, the refusal is raised."""
    src, path = Path(src), Path(path)
    try:
        return replace(src, path, seconds)
    except PermissionError:
        if not WAITS or path.exists():
            raise
    tmp = _beside(path.with_name(path.name + ".copy"))  # `path` is there whole or not at all, copied too
    try:
        shutil.copyfile(src, tmp)
        replace(tmp, path, seconds)
    except BaseException:
        remove(tmp, missing_ok=True, seconds=0)
        raise
    remove(src, missing_ok=True)


def _beside(path: Path) -> Path:
    return path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")


@contextlib.contextmanager
def writing(path: Path, mode: str = "wb"):
    """An open file that becomes `path` when the block ends without an exception; otherwise it is removed."""
    path = Path(path)
    tmp = _beside(path)
    try:
        with open(tmp, mode) as fh:
            yield fh
        carry(tmp, path)  # a virus scanner may look into the new file: that must not cost what was written
    except BaseException:
        remove(tmp, missing_ok=True, seconds=0)
        raise


@contextlib.contextmanager
def changing(base: Path, path: Path, copy=shutil.copyfile):
    """An open copy of the file `base` (made by `copy(base, tmp)`) that becomes `path` when the block ends without an
    exception; otherwise it is removed."""
    path = Path(path)
    tmp = _beside(path)
    try:
        copy(base, tmp)
        with open(tmp, "r+b") as fh:
            yield fh
        carry(tmp, path)
    except BaseException:
        remove(tmp, missing_ok=True, seconds=0)
        raise


def write(path: Path, data: str | bytes) -> None:
    """`data` (text or bytes) into `path`, whole or not at all."""
    with writing(path, "w" if isinstance(data, str) else "wb") as fh:
        fh.write(data)
