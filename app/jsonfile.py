"""The small JSON files the app keeps (scan.json, cut.json, pass.json beside a pass, editor.json in the scans folder),
read and changed in one place."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic  # noqa: E402


_changing = threading.Lock()  # the station writes a frame's entry while the page has the same file's other names changed


def read(path: Path) -> dict:
    """What the file says; {} when it is not there, cannot be read or holds something else than names and values.
    Someone else may have made it, so what is in it is still to be looked at."""
    try:
        doc = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def text(path: Path, home: Path | None = None) -> str | None:
    """What is in the file; None only when it is not there while the folder `home` (its own when not said) is. A file that cannot be
    read now raises OSError: its disk is gone, or something holds it. Who writes a file again after reading it asks here or through
    `kept`: taken for empty, all the person made would be written over. Local addition."""
    path = Path(path)
    try:
        return atomic.patiently(path.read_text)
    except FileNotFoundError:
        if (home or path.parent).is_dir() and not path.exists():
            return None
        raise


def look(path: Path) -> dict:
    """As `read`, but a file that cannot be read now raises OSError (`text`). Local addition."""
    try:
        said = text(path)
        doc = {} if said is None else json.loads(said)
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def kept(path: Path) -> dict:
    """What the file says, for who writes it again with a change: {} when there is none, OSError when it cannot be read now (`text`).
    One that holds something else is put aside first: it may be put right by hand. Local addition."""
    path = Path(path)
    try:
        said = text(path)
        doc = {} if said is None else json.loads(said)
    except ValueError:
        doc = None
    if isinstance(doc, dict):
        return doc
    aside = path.with_name(f"{path.stem}-unreadable-{int(time.time())}{path.suffix}")
    atomic.replace(path, aside)
    print(f"{path} cannot be read; kept as {aside.name}", file=sys.stderr, flush=True)
    return {}


def change(path: Path, *drop: str, **values) -> None:
    """`values` written into the file, the names in `drop` taken out, everything else in it kept; whole or not at all."""
    with _changing:
        was = {k: v for k, v in kept(path).items() if k not in drop}
        atomic.write(path, json.dumps({**was, **values}, indent=1))
