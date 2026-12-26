"""What a roll remembers for its strips, beside the start of its colours (rollstart.py): whether it is Natural or Classic, and whether Repair mould is
used. Local addition (Film-scanner, 2026-12-27), not upstream: docs/roll-remembers.md.

    rolls/<id>.json: "develop": "natural" or "classic", "mould": true or false. Not there: nobody has said it for this roll.

Only a press on a control for the whole roll writes them, never what is tried on one strip or one frame, and never a look. A roll without them has what
every new scan has: `rollstart.NEW_DEVELOP`, and Repair mould off. A strip that joins takes the develop (`rollstart.joined`); a frame takes the switch as soon as
its infrared is read (`mouldwork.follow`). What a person set in a frame is not changed by either."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import dust  # noqa: E402  (app/dust.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import mouldwork  # noqa: E402  (app/mouldwork.py)
import rolls  # noqa: E402  (app/rolls.py)
import rollstart  # noqa: E402  (app/rollstart.py)
import rollwork  # noqa: E402  (app/rollwork.py)
import scanner  # noqa: E402  (app/scanner.py)
from clearing import No  # noqa: E402

_pressing = threading.Lock()  # one press on the switch of a roll at a time, to its end


def develop(roll: dict) -> str | None:
    """What the person said for the whole roll; None: nothing."""
    said = roll.get("develop")
    return said if said in (rollstart.CLASSIC, rollstart.NATURAL) else None


def mould(roll: dict) -> bool | None:
    said = roll.get("mould")
    return said if isinstance(said, bool) else None


def mould_for(folder: Path) -> bool | None:
    """What was said of Repair mould for the roll of the strip in `folder`. Asked with the lock of its marks held, so that no press comes between: `use_mould`
    writes the roll first and then takes that lock."""
    folder = Path(folder)
    with rolls._changing:
        return next((mould(r) for r in rolls.listed(folder.parent) if folder.name in r["strips"]), None)


def joined(scans: Path, roll: str, names: list) -> None:
    """Strips that came into a roll have what it keeps: the start and the develop (rollstart.joined), and Repair mould in the frames nobody set it in, of an
    open strip now, of another as soon as it is opened (dust.Marks). Never an error."""
    rollstart.joined(scans, roll, names)
    for name in names:
        there = (dust._open or {}).get((scans / name).resolve())
        if there is not None:
            with there.lock:
                there.shared["latest"].follow_roll()


def begins(scans: Path, roll: dict) -> str:
    """What new strips of the roll start with, for the Scan window. "" for slides, which have none of it."""
    film = jsonfile.read(scans / scanner.PREFS_FILE).get("film")  # the one chosen last is that of the next scan
    if film == "positive":
        return ""
    to = rollstart.CLASSIC if film == "bw" else develop(roll) or rollstart.NEW_DEVELOP
    start = roll.get("start")
    of_roll = isinstance(start, dict) and start.get("key") and rollstart._fits(rollstart._facing(start, to), to)
    parts = [*([to.capitalize()] if film != "bw" else []), *(["roll colours"] if of_roll else []), *(["Repair mould"] if mould(roll) and film != "bw" else [])]
    return f"They start with: {' · '.join(parts)}" if parts else ""


def use_mould(scans: Path, roll: str, on: bool, desk) -> dict:
    """Repair mould on or off for the whole roll, and kept for what comes: on in every frame that is read and nobody has set, and in the others when they are
    read; off in every frame. {"frames": how many it was switched in, "later": how many get it when they are read, "not": strips it is not for,
    "wrong": [[place in the roll, why], ...] of the strips that could not be asked}."""
    with _pressing:
        rolls._roll(rolls.listed(scans), roll)
        rolls.note(scans, roll, mould=on)
        said = {"frames": 0, "later": 0, "not": 0, "wrong": []}
        for at, name in enumerate(rolls._roll(rolls.listed(scans), roll)["strips"], 1):  # one that joins from here on has it from the roll
            if not (scans / name).is_dir():
                continue
            try:
                marks = dust.marks_of(rollwork.ready((scans / name).resolve(), desk))
            except rollwork.Skipped as e:
                said["wrong"].append([at, str(e)])
                continue
            if not mouldwork.able(marks):
                said["not"] += 1
            elif on:
                said["frames"] += len(mouldwork.for_all(marks, None, True))
                said["later"] += mouldwork.unread_count(marks, None)
            else:
                said["frames"] += len(mouldwork.off_all(marks, None))
        return said


def route(handler, method: str, scans: Path) -> None:
    """POST /api/rolls/mould {"strip", "on"}: `use_mould` for the roll the strip is in."""
    body = handler.body() if method == "POST" else {}
    roll = next((r for r in rolls.listed(scans) if body.get("strip") in r["strips"]), None)
    if roll is None or not isinstance(body.get("on"), bool):
        raise No("Which roll, and on or off?", 400)
    return handler.json(use_mould(scans, roll["id"], body["on"], handler.desk))
