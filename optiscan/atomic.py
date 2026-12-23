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


def _beside(path: Path) -> Path:
    return path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")


def move(tmp: Path, path: Path, seconds: float = 2.0) -> None:
    """`tmp` renamed to `path`. Windows refuses while another thread or a virus scanner has `path` open: tried again
    for `seconds`, then the refusal is raised."""
    end = time.monotonic() + seconds
    while True:
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() >= end:
                raise
            time.sleep(0.02)


def remove(path: Path, seconds: float = 5.0) -> bool:
    """A file that has done its work, removed. Windows refuses while another thread (the live picture) has it open: tried
    again for `seconds`, then the file is left and said so; a file too many must not cost a scan. False when it is left."""
    end = time.monotonic() + seconds
    while True:
        try:
            Path(path).unlink(missing_ok=True)
            return True
        except PermissionError as e:
            if sys.platform != "win32":
                raise
            if time.monotonic() >= end:
                print(f"not removed, still in use: {path} ({e.strerror})", file=sys.stderr, flush=True)
                return False
            time.sleep(0.05)


def carry(src: Path, path: Path, seconds: float | None = None) -> None:
    """`src` made into `path`, as `move` does, where something may still read `src`. Windows renames no file that is open, but it
    lets it be read: refused for longer than `move` waits, `src` is copied, and removed when it is let go (`remove`). With a
    `path` there already, which may be what is in use, the refusal is raised."""
    src, path = Path(src), Path(path)
    more = () if seconds is None else (seconds,)
    try:
        return move(src, path, *more)
    except PermissionError:
        if sys.platform != "win32" or path.exists():
            raise
    tmp = _beside(path.with_name(path.name + ".copy"))  # `path` is there whole or not at all, copied too
    try:
        shutil.copyfile(src, tmp)
        move(tmp, path, *more)
    except BaseException:
        remove(tmp, 0)
        raise
    remove(src)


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
        remove(tmp, 0)
        raise


def write(path: Path, data: str | bytes) -> None:
    """`data` (text or bytes) into `path`, whole or not at all."""
    with writing(path, "w" if isinstance(data, str) else "wb") as fh:
        fh.write(data)
