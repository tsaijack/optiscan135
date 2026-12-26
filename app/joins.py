"""The files of a scan of frames once its passes are read: joined, placed on the strip, cut, and carried from scan to scan.

What the Station (app/scanner.py) does with the folder of a job after the scanner is done with it: the passes of a frame
joined by tools/merge.py (infrared passes too), the frames put into one pass.raw of the strip, the windows of the cut, and
the settings and the dust marks of the scan before taken over. No USB, no HTTP.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import traceback
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic, frames, framescan, meter, models, scan, session, stored  # noqa: E402
from optiscan.driver import develop_whole  # noqa: E402
from optiscan.picture import drift, fill, infrared, irmarks, negative, threads  # noqa: E402
import jsonfile  # noqa: E402  (app/jsonfile.py)

ROOT = Path(__file__).resolve().parent.parent
CUT_FILE = "cut.json"  # the frame windows beside pass.raw (app/openscan.py reads it)
EXPOSURES = (1, 2, 3)

PREVIEW_JOIN = (24, 64, 24)  # for passes at 300 dpi: tools/backtest.py's SKIP_LINES, BLOCK and BLOCK_REACH (made for 3600: 100, 200, 130)
PREVIEW_REACH = 32  # lines of the preview either way within which a frame of a strip is looked for in it (384 lines of 3600 dpi: a backward pass from the far end lay 227 lines late against its cut, 2026-12-13)
PLACE_REACH = 24  # lines either way within which a frame of a preview is looked for in the preview before (PREVIEW_MARGIN is more)


def table_level(folder: Path) -> list | None:
    """The shading table's level the pass in `folder` was made with, as the driver noted it (driver.table_level: passes.json
    of a run of frames, pass.json of a preview); None where nothing says it."""
    for name in ("scan.json", "passes.json", "pass.json"):
        level = jsonfile.read(folder / name).get("table_level")
        if isinstance(level, list) and len(level) == 3 and all(isinstance(v, (int, float)) and v > 0 for v in level):
            return level
    return None


def model_of(folder: Path) -> models.Model:
    """The scanner that made the scan in `folder`: as scan.json names it ("model"), else by the level of the shading
    table its pass was made with (the 135i has its own, scan.flat), else the 135, whose scans say nothing of it."""
    named = meter.model_named(jsonfile.read(folder / "scan.json").get("model"))
    if named is not None:
        return named
    level = table_level(folder)
    return next((m for m in models.MODELS.values() if level == list(scan.flat(m)[1])), models.OF135)


def station_model(station) -> models.Model:
    """The scanner the station is connected to, a simulated one (app/simulated.py) by the model it plays; the 135 where
    nothing says it."""
    driver = getattr(station, "_driver", None)
    model = getattr(getattr(driver, "io", None), "model", None)
    if model is None and getattr(driver, "by_hand", False):
        model = models.TRIAL_MODELS.get(driver.of.product_id)
    elif model is None and hasattr(driver, "_model"):
        model = driver._model()
    return model if isinstance(model, models.Model) else models.OF135


def scale_for(model, *folders) -> fill.Scale:
    """What the samples of `model`'s passes are reckoned with (fill.scale_of): the level and the white line from the
    first of `folders` that has them."""
    if model.key in models.BY_HAND:
        return fill.OF135  # not reckoned with it: their samples are plain levels (openscan.Scan._reckoned)
    white = next((f / meter.WHITE_LINE for f in folders if (f / meter.WHITE_LINE).exists()), None)
    return fill.scale_of(model, next(filter(None, map(table_level, folders)), None), white, model.profile.across)


def made_at(model, dpi: int, exposure):
    """The exposure a pass planned with `exposure` was made with: a 135i makes no preview pass shorter than 1.5
    (models.Profile.preview_exposure), and scan.json has the plan's 1."""
    return max(exposure, model.profile.preview_exposure) if exposure and dpi == framescan.PREVIEW_DPI else exposure


# The film's own two ends for the frames of a film that comes frame by frame. A dense frame scanned first has no clear film
# to go by and is stretched to the whole scale (a mean of 155, 83, 61 where the same frame in its strip comes to 175, 112,
# 81), and with the ends measured over all the frames there are, every new frame moved the pictures of those before it. So
# they are kept with the film (scan.json "base") and move only when a frame shows them wrong: by more than BASE_CLEARER or
# BASE_DENSER, past what the frames of one strip differ by (3 per cent of the base, the scan of 2026-12-09).
BASE_CLEARER, BASE_DENSER = 1.05, 0.9
OPEN_LIGHT = 0.95  # of the scale: a negative's base lets through half of the light in red at the most; this is no film
# How far the densest place of a strip of colour negative lies above its base, as density of red, green, blue: 0.88, 1.00,
# 1.06 (a 135's strip, 2026-12-09) and 0.85, 1.05, 1.19 (an owner's 135i, 2026-12-21). A film is taken to reach that
# far until a frame goes further: with the six frames of either strip coming in any order, a frame seen first was 2 of
# 255 off its place in the strip on the average and 10 at the most, against 24.
FILM_RANGE = (0.87, 1.0, 1.06)


def _sound_base(kept, positive: bool) -> bool:
    """Whether `kept` is a base film_base left, of a film of this kind (scan.json may be someone else's file)."""
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0  # noqa: E731
    three = lambda v: isinstance(v, list) and len(v) == 3 and all(map(number, v))  # noqa: E731
    return (isinstance(kept, dict) and three(kept.get("low")) and three(kept.get("high")) and isinstance(kept.get("frames"), list)
            and number(kept.get("exposure", 1)) and bool(kept.get("positive")) == positive)


def film_base(kept: dict | None, pictures: dict, positive: bool = False) -> dict | None:
    """The ends of a film after the frames of `pictures` ({number on the film, or the folder's name of a preview:
    picture}, samples of the film only, either way round): {"low": densest, "high": base, both per channel, "frames":
    those that were asked, "positive" for a slide, "exposure" of `kept` while the ends stand}. `kept`: what was found
    before; the frames named in it are not asked again, so a cut moved a little moves nothing. None when no picture
    shows a base (open light in the window) and none is kept. The exposure is added by who shows the frames
    (openscan.Scan._hand_numbers)."""
    kept = kept if _sound_base(kept, positive) else None
    asked, ends = list(kept["frames"]) if kept else [], {}
    for name, picture in pictures.items():
        if name not in asked:
            low, high = negative.levels([negative.film_only(picture)])
            if positive:
                high = np.full(3, float(high.max()))  # develop.measure_slide: one white for the three colours
            elif (high >= OPEN_LIGHT * 65535).any():
                continue
            ends[name] = low, high
    if not ends:
        return kept
    if kept is None:
        low, high, moved = np.min([e[0] for e in ends.values()], axis=0), np.max([e[1] for e in ends.values()], axis=0), True
    else:
        low, high, moved = np.array(kept["low"], float), np.array(kept["high"], float), False
        for a, b in ends.values():
            if (b > BASE_CLEARER * high).any():
                high, moved = np.maximum(high, b), True
            if (a < BASE_DENSER * low).any():
                low, moved = np.minimum(low, a), True
    if moved and not positive:
        low = np.minimum(low, high * 10.0 ** -np.array(FILM_RANGE))
    return {**({} if moved else {"exposure": kept["exposure"]} if "exposure" in kept else {}), "low": low.tolist(), "high": high.tolist(),
            "frames": asked + list(ends), **({"positive": True} if positive else {})}


def across_window(window, across: int) -> list:
    """A window [line0, line1, pixel0, pixel1] of the plan (pixels of 5184 a line) in the pixels of a line `across` times as wide."""
    return [*window[:2], *(v * across for v in window[2:])]


SHOWN_CLIPPED = 0.001  # the share of a colour's samples at the top above which a pass is not that colour's own (quality.js: SHOW_CLIPPED)


SENSOR_FULL = 0.98  # the share of the pixel's well at the thinnest film from which a colour counts as run full in a pass


def ran_full(measured: dict, c: int, exposure: float) -> bool:
    """Colour `c` of a pass measured by optiscan/picture/fill.py ran full: the converter clipped, or the pixel's well
    was full, which the converter does not show at the gain of the long exposures (quality.js shows the bars the same
    way: red at exposure 10.7 read 94 % of the scale with no sample clipped and 108 % of the well, 2026-12-12)."""
    ch = measured["channels"][c]
    well = measured.get("well")
    share = max(1.0, well[1 if exposure > 2 else 0][c]) if well and measured.get("basis") == "film" else 1.0
    return ch.get("clipped", 0) > SHOWN_CLIPPED or ch["peak"] * share >= SENSOR_FULL


def own_fills(out: Path, passes: list, chosen: list, width: int, preview: bool, ultra: bool, across: int, seen=None,
              but: set = frozenset(), model: models.Model = models.OF135) -> dict:
    """For every frame of `chosen` (place from 1) scanned by several passes (OptiScan): how full the sensor was,
    each colour measured in its own pass, the longest one in which it did not run full. As optiscan/picture/fill.py
    measures a frame, on the passes themselves (frame-N.raw in `out`, before the join); "each" has the exposure of
    every colour's pass. Scan quality shows these: the joined picture is brought to the first pass and would show
    the same bars whatever the further passes gave. A frame that cannot be measured is left out. `seen`: the
    preview the frames of a strip are placed by (preview_place), each pass where its own picture lies in it (a
    pass that turned round lies some 80 lines off one that did not); else each pass at the frame's "first_line".
    `but`: the frames measured already (app/ahead.py). `model`: the scanner that made the passes."""
    said, scale = {}, scale_for(model, out)
    for n, f in enumerate(chosen, 1):
        mine = [(i, p) for i, p in enumerate(passes, 1) if p["frame"] == n and not p.get("crossing")]
        if len(mine) < 2 or n in but:
            continue
        window = list(f["window"]) if preview else across_window(f.get("cut", f["window"]), across)
        if ultra and not preview:
            window = [window[0] * 2, window[1] * 2, *window[2:]]
        got = []
        try:
            for i, p in mine:
                lines = stored.mapped(out / f"frame-{i}.raw").reshape(-1, width, 3)
                if p.get("reverse"):
                    lines = lines[::-1]
                at = f["first_line"] if seen is None else preview_place(lines, seen, f, ultra)
                inside = [max(0, window[0] - at), min(len(lines), window[1] - at), *window[2:]]
                if inside[1] - inside[0] < 8:
                    raise ValueError("the window is not in the pass")
                exposure = made_at(model, framescan.PREVIEW_DPI if preview else frames.DPI, p["exposure"])
                got.append((exposure, fill.measure_samples(fill.window_samples(lines, inside), exposure, "film", EXPOSURES, scale)))
                del lines
        except (OSError, ValueError):
            continue
        channels, each = [], []
        for c in range(3):
            exposure, measured = got[0]
            for e, m in got[1:]:
                if e > exposure and not ran_full(m, c, e):
                    exposure, measured = e, m
            channels.append(measured["channels"][c])
            each.append(exposure)
        said[n] = json.loads(json.dumps({**got[0][1], "channels": channels, "each": each}, default=float))
    return said


KEEP_VARIABLE = "OPTISCAN_KEEP_PASSES"  # set to 1: the passes of a frame of several are kept as they were read, in KEPT_PASSES
KEPT_PASSES = "passes-as-read"


def keep_passes(out: Path, numbers: list) -> None:
    """frame-N.raw of `out` for the passes `numbers` under a second name in KEPT_PASSES, with passes.json: tools/merge.py reads
    that folder. No copy where the disk can link: what is written later (straight passes, frames) are files of their own."""
    kept = out / KEPT_PASSES
    kept.mkdir(exist_ok=True)
    for n in numbers:
        try:
            os.link(out / f"frame-{n}.raw", kept / f"frame-{n}.raw")
        except OSError:
            shutil.copyfile(out / f"frame-{n}.raw", kept / f"frame-{n}.raw")
    shutil.copyfile(out / "passes.json", kept / "passes.json")


def several(passes: list) -> set:
    """The frames of `passes` with more than one colour pass."""
    colour = [p["frame"] for p in passes if not p.get("crossing")]
    return {f for f in colour if colour.count(f) > 1}


def forward_preview(folder: Path) -> bool:
    """Whether the preview in `folder` was made forward: only then it says where the holder belongs."""
    return (folder / "pass.raw").is_file() and not jsonfile.read(folder / "pass.json").get("reverse")


def straight_passes(out: Path, passes: list, chosen: list, seen, but: set = frozenset()) -> dict:
    """The passes of `out` at 3600 dpi, and the infrared ones, each straightened by itself where a 135i's holder swung
    (drift.straighten_pass), before anything is made of them: the colour passes of the frames of several (the only pass
    of a frame is straightened once it is in pass.raw, where that can be undone: drift.straighten) and every
    infrared one. {number of the pass: what is said of it}; a fault here costs no scan, the pass counts as not known. `seen`: the preview of the same load, made forward; None, or
    no cv2: {}. `but`: frames made already (app/ahead.py). A pass that cannot be read is left to the join."""
    more = several(passes)
    if os.environ.get(KEEP_VARIABLE) == "1" and (mine := [n for n, p in enumerate(passes, 1) if p["frame"] in more - but
                                                         and (p.get("infrared") or not p.get("crossing")) and (out / f"frame-{n}.raw").exists()]):
        try:
            keep_passes(out, mine)
        except OSError:
            traceback.print_exc()  # a full disk: the scan itself goes on
    if seen is None or drift._cv2() is None:
        return {}
    said, gains = {}, {}
    shape = lambda p: (p["lines"], frames.WIDTH, 3)  # noqa: E731
    path = lambda n: out / f"frame-{n}.raw"  # noqa: E731
    whole = [(n, p) for n, p in enumerate(passes, 1) if path(n).exists() and path(n).stat().st_size == p["lines"] * frames.WIDTH * 6 and p["frame"] not in but]
    for n, p in whole:
        infra, dpi, f = bool(p.get("infrared")), p.get("dpi", frames.DPI), chosen[p["frame"] - 1]
        if not (infra and dpi in (1800, 3600) or p["frame"] in more and not p.get("crossing") and dpi == frames.DPI):
            continue
        same = [(m, q) for m, q in whole if q["frame"] == p["frame"] and bool(q.get("infrared")) == infra and (infra or not q.get("crossing"))]

        def of_frame() -> np.ndarray:
            key = p["frame"], infra  # the first asks before a pass of the frame is written anew
            if key not in gains:
                gains[key] = drift.pass_gains([stored.mapped(path(m)).reshape(shape(q)) for m, q in same], dpi, infra)
            return gains[key]
        # in the lines of the preview: a frame's cut lies that many lines after its window there (preview_place)
        off = f["cut"][0] - f["window"][0] if f.get("cut") else 0
        at = (lambda lines: (p["at_line"] - off) * dpi // frames.DPI) if infra else (lambda lines: preview_place(lines, seen, f) - off)
        try:
            said[n] = drift.straighten_pass(path(n), shape(p), bool(p.get("reverse")), at, seen, dpi, of_frame, infra)
        except Exception as e:
            traceback.print_exc()
            said[n] = {"state": drift.UNKNOWN, "why": f"{type(e).__name__}: {e}"}
    return said


def join_passes(out: Path, passes: list, count: int, dpi: int = frames.DPI, width: int = frames.WIDTH, made: dict | None = None,
                laid: dict | None = None) -> list:
    """The passes of `out` (frame-N.raw, N the place in `passes`) made into one file per frame, part-F.raw: the
    only pass of a frame as it is, several joined by tools/merge.py. Returns per frame what the join says: {} for
    one pass, else {"joined": passes used, "noise": {colour: noise of the dense film against the first pass alone}}.
    `made`: {frame: what this said of it} of the frames whose part-F.raw is there already (app/ahead.py). `laid`: what
    straight_passes said of the passes. A pass that could not be told to be straight is not laid over one that is, nor
    any pass over one it does not lie on: the frame is then made of the others, and "dropped" has the pass and why;
    "straightened": the most a pass of the frame lay aside, pixels ("infrared_straightened" the same of its infrared one)."""
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import merge  # numpy; tools/merge.py
    finally:
        sys.path.pop(0)
    recs, said, bt = merge.read_passes(out, width), [], merge.bt
    made_for = bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH
    if dpi == framescan.PREVIEW_DPI:  # a frame is some 450 lines there: the blocks of 3600 dpi would not fit three times
        bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = PREVIEW_JOIN
    try:
        return _join_passes(out, passes, count, merge, recs, made or {}, laid or {}, dpi == frames.DPI and width == frames.WIDTH)
    finally:
        bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = made_for


def _group(merge, frame: int, mine: list, laid: dict, whole: bool) -> tuple:
    """merge.join_group for the passes of a frame that may be laid over each other (join_passes): (merged, entry), all that
    were left out in entry["dropped"]."""
    state = lambda r: laid.get(r["number"], {}).get("state")  # noqa: E731
    # forward the holder runs true: a pass of which nothing is known counts, not one seen to have swung
    doubtful = [r for r in mine if state(r) == drift.UNKNOWN and (r["backward"] or "across" in laid[r["number"]])]
    if len(doubtful) == len(mine):
        doubtful = doubtful[1:]  # never laid over each other: the first, the shortest exposure, in which nothing is cut off
    out = [{"pass": r["number"], "reason": "not known to be straight: " + laid[r["number"]]["why"]} for r in doubtful]
    mine = [r for r in mine if r not in doubtful]
    # a pass written anew is as straight as it could be measured; the picture lies on the lines of one that needed nothing, if there is one
    sound = [r for r in mine if state(r) == drift.STRAIGHT]
    lines_of = (min(sound, key=lambda r: (r["backward"], r["exposure"]))["number"]
                if whole and sound and state(merge.reference_first(mine)[0]) == drift.STRAIGHTENED else None)
    merged, entry = merge.join_group(frame, mine, log=lambda text: None, whole=whole, lines_of=lines_of)[:2]  # the third holds the first pass open: Windows would not remove it
    first = next(r for r in mine if r["number"] == entry["reference"]["pass"])
    if entry["reference_only"] and entry["dropped"] and first["backward"] and state(first) is None and "does not lie" in entry["dropped"][0]["reason"]:
        # nothing said whether the backward pass is straight, and a forward one does not lie on it: the forward one is taken
        ahead = [r for r in mine if not r["backward"]]
        if ahead:
            out += [{"pass": first["number"], "reason": entry["dropped"][0]["reason"]}]
            merged, entry = merge.join_group(frame, ahead, log=lambda text: None, whole=whole)[:2]
    entry["dropped"] = out + entry["dropped"]
    return merged, entry


def _join_passes(out: Path, passes: list, count: int, merge, recs: list, made: dict, laid: dict | None = None, whole: bool = False) -> list:
    said, laid = [], laid or {}
    recs = [r for r in recs if r["number"] <= len(passes)]  # a file whole_frames could not remove is of no pass
    for frame in range(1, count + 1):
        if frame in made:
            said.append(made[frame])
            continue
        mine = [r for r in recs if passes[r["number"] - 1]["frame"] == frame and not passes[r["number"] - 1].get("crossing")]
        if len(mine) == 1:
            if mine[0].get("backward"):  # the only pass of the frame ran backwards: its lines turned round along the holder
                size = mine[0]["path"].stat().st_size // max(1, passes[mine[0]["number"] - 1]["lines"])
                lines = np.fromfile(mine[0]["path"], dtype="u1").reshape(-1, size)
                np.ascontiguousarray(lines[::-1]).tofile(out / f"part-{frame}.raw")  # tofile writes an array that is not in one piece value by value: 15 times as long
                atomic.remove(mine[0]["path"])
            else:
                atomic.carry(mine[0]["path"], out / f"part-{frame}.raw")
            said.append({})
            continue
        merged, entry = _group(merge, frame, mine, laid, whole)
        merged.astype("<u2").tofile(out / f"part-{frame}.raw")
        noise = entry["stats"].get("noise", {})
        said.append({"joined": 1 + sum(1 for p in entry["passes"] if p["used"]),
                     "noise": {c: round(v["ratio"], 3) for c, v in noise.items() if isinstance(v, dict) and v.get("ratio") is not None},
                     **({"dropped": [{"pass": passes[d["pass"] - 1].get("pass_of_frame", 0) + 1, "exposure": passes[d["pass"] - 1]["exposure"],
                                      "reason": d["reason"]} for d in entry["dropped"]]} if entry["dropped"] else {})})
        for r in mine:
            atomic.remove(r["path"])
    for r in recs:
        if passes[r["number"] - 1].get("crossing"):
            atomic.remove(r["path"], missing_ok=True)  # the holder only passed there
            atomic.remove(out / f"frame-{r['number']}-sensor.raw", missing_ok=True)  # kept by an ultra scan, not of a frame
    for n, lay in laid.items():
        infra, one = passes[n - 1].get("infrared"), said[passes[n - 1]["frame"] - 1]
        if not infra and any(d["pass"] == passes[n - 1]["pass_of_frame"] + 1 for d in one.get("dropped") or []):
            continue  # nothing of it is in the picture
        if lay["state"] == drift.STRAIGHTENED:
            key = "infrared_straightened" if infra else "straightened"
            said[passes[n - 1]["frame"] - 1] = {**one, key: max(one.get(key, 0), lay["across"], key=abs)}
        elif infra and "across" in lay and lay["state"] == drift.UNKNOWN:
            one["infrared_askew"] = lay["across"]
    return said


def told(number: int, exposures: list, said: dict) -> list:
    """What the person should know of how the passes of frame `number` were joined, a sentence each: `said` of join_passes."""
    out = []
    left = said.get("dropped") or []
    if left:
        which = " and ".join(f"{d['exposure']:g}" for d in left)
        why = ("it could not be made sure that the holder ran straight in it" if all(d["reason"].startswith("not known") for d in left)
               else "it did not lie exactly on the others" if len(exposures) - len(left) > 1 else "it did not lie exactly on the other")
        out.append(f"Frame {number}: the pass at exposure {which} was left out, because {why}. The picture is sharp but has a little more "
                   "noise; scan the frame again to try once more.")
    if said.get("infrared_askew"):
        out.append(f"Frame {number}: the infrared pass lies aslant and could not be straightened, so dust found in it may lie beside the dust of the picture.")
    return out


def join_hand(made: list, dpi: int) -> tuple:
    """The passes of one frame of an 8200i, [(exposure, frame as scanned)], joined by tools/merge.py on the lines and the
    scale of the first (the shortest): (the frame, {"joined", "noise", "dropped"} as join_passes says it). The carriage
    stops a fraction of a line off from pass to pass, which the join finds along the lines; across nothing moves."""
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import merge  # numpy; tools/merge.py
    finally:
        sys.path.pop(0)
    bt, middle = merge.bt, made[0][1].shape[1] // 2
    made_for = bt.STRIP, bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH
    bt.STRIP = slice(middle - 300, middle + 300)
    bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = (100, 200, 24) if dpi >= 3600 else (40, 100, 24)
    try:
        recs = [{"number": i, "raw": frame, "exposure": e, "backward": False, "frame": 1, "pass_of_frame": i - 1, "window": None}
                for i, (e, frame) in enumerate(made, 1)]
        merged, entry, _ = merge.join_group(1, recs, log=lambda text: None)
    finally:
        bt.STRIP, bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = made_for
    noise = entry["stats"].get("noise", {})
    return merged.astype("<u2"), {
        "joined": 1 + sum(1 for p in entry["passes"] if p["used"]), **({"dropped": len(entry["dropped"])} if entry["dropped"] else {}),
        "noise": {c: round(v["ratio"], 3) for c, v in noise.items() if isinstance(v, dict) and v.get("ratio") is not None}}


INFRARED_PART = "infrared-part-%d.raw"  # of a frame: its infrared lines on the lines of its part-F.raw, until laid


def anew(path: Path, lines: np.ndarray) -> None:
    """A part of a frame written anew in its place, by a file beside it: Windows writes no file from its start that something has
    mapped, and lets it be replaced once it is let go."""
    tmp = path.with_name(path.name + ".tmp")
    np.ascontiguousarray(lines).tofile(tmp)
    atomic.replace(tmp, path, 20.0)  # nothing waits for this but the scan itself


def infrared_parts(out: Path, passes: list, width: int) -> None:
    """The infrared passes of `out` (frame-N.raw of the passes with "infrared", N the place in `passes`: lines of
    `width` pixels at the pass's own dpi along) made into one picture per frame on the lines of the frame's colour
    part (optiscan.picture.infrared.of_pass), INFRARED_PART. A pass cut short gives none."""
    for n, p in enumerate(passes, 1):
        path = out / f"frame-{n}.raw"
        if not p.get("infrared") or not path.exists() or path.stat().st_size != p["lines"] * width * 6:
            continue
        lines = stored.mapped(path).reshape(p["lines"], width, 3)
        one = infrared.of_pass(lines, frames.shift(p["dpi"]), frames.DPI // p["dpi"], bool(p.get("reverse")))
        one.tofile(out / (INFRARED_PART % p["frame"]))


def infrared_by_dust(out: Path, count: int, width: int, dpi: int = frames.DPI, near: int | None = None, skip=(),
                     chosen: list | None = None, seen=None) -> dict:
    """The infrared parts of `out` laid on their colour parts by the dust both show (infrared.dust_place), along and across:
    INFRARED_PART is rewritten. {frame: what was found} for those where it was sure; the others are left as they are.
    `near`: only within NEIGHBOUR lines of being so late, which leaves less to be mistaken for the place.
    Local addition: so is a frame with too little dust to be sure of (DOUBTFUL) that the holder's bars put elsewhere (BARS_OFF),
    and one with next to none (TOO_SURE); `chosen` with `seen`: infrared_along."""
    found = {}
    for n in range(1, count + 1):
        if n in skip:
            continue
        try:
            one = np.fromfile(out / (INFRARED_PART % n), dtype="<u2").reshape(-1, width)
            part = stored.mapped(out / f"part-{n}.raw").reshape(-1, width, 3)
        except (OSError, ValueError):
            continue
        if near is None:
            place = infrared.dust_place(one, part, frames.shift(dpi)[0])
        else:
            place = infrared.dust_place(infrared.moved_along(one, (near, 0.0)), part, frames.shift(dpi)[0], NEIGHBOUR)
            if place:
                place["late"] = (place["late"][0] + near, place["late"][1])
        if place is None or place["sure"] > TOO_SURE:
            continue
        path = place.get("path") if followed(place.get("path"), dpi, width) else None
        laid = infrared.moved_across(infrared.moved_along(one, place["late"], path), place["shifts"])
        if place["sure"] < DOUBTFUL and any(abs(d) > BARS_OFF for _, d, _ in _bars_say(laid, part, n, width, dpi, chosen, seen)):
            continue
        anew(out / (INFRARED_PART % n), laid)
        middle = round(place["late"][0] + place["late"][1] * len(one) / 2)
        found[n] = {"shifts": place["shifts"], "late": middle, "drift": place["late"][1], "by": "dust", "sure": place["sure"],
                    **({"wander": round(max(float(np.abs(v).max()) for v in path["late"]), 1), "aside": round(float(np.abs(path["aside"]).max()), 1)} if path else {})}
    return found


def followed(path: dict | None, dpi: int, width: int) -> bool:
    """Whether the infrared is laid along `path` (infrared.dust_place), which takes whole lines, or by its straight place alone. Local
    addition: what a frame wanders by itself (0.9 to 7.6 lines on 35 frames of our 135i) is found finer when the infrared is read
    (irmarks.look): 90 % of the dust within 1.7 lines so, within 2.8 after both. Where the holder has swung (35 to 40 lines and
    47 pixels aside, the frame after it turned round) that finds too little: 64 % of the dust within 3 lines, 99 % after both
    (2026-12-26). Where irmarks cannot read the scan, always along the path."""
    if path is None or not irmarks.usable(dpi, width):
        return path is not None
    return max(float(np.abs(v).max()) for v in path["late"]) >= SWUNG or bool(np.any(path["aside"]))


SWUNG = 12.0  # lines
NEIGHBOUR = 40  # lines: how far the bars may put a frame from where the dust put the other frames of the run
# Local addition: "sure" of infrared.dust_place was 13 and more on 50 frames of our 135i, and 3.9 to 5.6 on five of a film with some
# 20 specks a frame, whose drift along the frame it told 15 lines wrong; the edges of the bars lay within 7.4 lines of the sure ones
DOUBTFUL, BARS_OFF = 8.0, 10.0
# "sure" is the best match against the next best one. Dust gives 74 at the most; on clean film one grain that happens to agree has
# no other to be held against, and came out at 1.6 million, 11 pixels beside the place
TOO_SURE = 1000.0


def infrared_ways(passes: list) -> dict:
    """{frame: whether its infrared pass ran the way of its first colour pass}, on which hangs how late the infrared lies: a
    pass the other way lies about a hundred lines off (framescan.ahead_of). Frames of one run differ in it when they were scanned with
    other numbers of exposures: the infrared pass goes the way the next exposure would have gone."""
    first, light = {}, {}
    for p in passes:
        if p.get("infrared"):
            light[p["frame"]] = bool(p.get("reverse"))
        elif not p.get("crossing") and p.get("pass_of_frame", 0) == 0:
            first.setdefault(p["frame"], bool(p.get("reverse")))
    return {n: way == first[n] for n, way in light.items() if n in first}


def infrared_place(out: Path, count: int, width: int, dpi: int = frames.DPI, ways: dict | None = None, chosen: list | None = None, seen=None) -> dict:
    """Every infrared part of `out` laid on its colour part: by the dust where it is sure (or sure near
    the place of the other frames of the run), else by the holder's bars
    (infrared_along, infrared_across). A holder without bars gives those nothing or something wrong: next to frames laid
    by their dust such a frame is laid as the middle one of them, of those that were scanned the same way (`ways`, infrared_ways;
    all, when not said). Returns {frame: lines it still lies late by}, and keeps
    what was done in infrared.json of `out`.

    Local addition (Film-scanner): the edges of the bars, where they are seen (infrared_along), are believed whatever the
    other frames say. Nothing of ours moves a frame that the dust has placed: tried on 55 stored frames, laying it by the
    bars once more made it worse (2026-12-24). What is left there is found speck by speck when the infrared is read
    (irmarks.look). `chosen` with `seen`: infrared_along."""
    dust = infrared_by_dust(out, count, width, dpi, chosen=chosen, seen=seen)
    way = lambda n: (ways or {}).get(n)  # noqa: E731
    usual = {w: round(float(np.median([d["late"] for n, d in dust.items() if way(n) == w]))) for w in {way(n) for n in dust}}
    for w, lines in usual.items():
        others = {n for n in range(1, count + 1) if way(n) != w}
        dust.update(infrared_by_dust(out, count, width, dpi, near=lines, skip=set(dust) | others, chosen=chosen, seen=seen))
    edges = set()
    late = infrared_along(out, count, width, dpi, chosen, seen, skip=dust, edges=edges)
    late = {n: d if n in edges or abs(d - usual.get(way(n), d)) <= NEIGHBOUR else usual[way(n)] for n, d in late.items()}
    laid = {**infrared_across(out, count, width, late), **dust}
    if laid:
        atomic.write(out / "infrared.json", json.dumps({"frames": {n: laid[n] for n in sorted(laid)}}, indent=1))
    return {**late, **{n: 0 for n in dust}}


INFRARED_BENT = 4.0  # lines the infrared may lie otherwise than it does as a whole, at an end or a side: what the dust finds by itself (irmarks.bend)


def _bars_say(one, part, n: int, width: int, dpi: int, chosen: list | None, seen) -> list:
    """drift.infrared_nodes of frame `n` of the chosen ones. Local addition."""
    if dpi != frames.DPI or width != frames.WIDTH:
        return []
    f = chosen[n - 1] if chosen and seen is not None else None
    at = f["first_line"] - (f["cut"][0] - f["window"][0] if f.get("cut") else 0) if f else 0
    return drift.infrared_nodes(one, part, green=frames.shift(dpi)[1], seen=seen if f else None, at=at)


def infrared_along(out: Path, count: int, width: int, dpi: int = frames.DPI, chosen: list | None = None, seen=None, skip=(), edges: set | None = None) -> dict:
    """{frame: lines by which its infrared part lies after its colour part} for the frames of `out` that have both
    (infrared.along_shift: by the holder's bars; a pass the other way, or at another speed, lies a little off).

    Local addition (Film-scanner, 2026-12-24): by the edges of the bars themselves first (drift.infrared_nodes), which are found
    beside a negative too; where these say that the infrared lies turned, or is longer, by more than INFRARED_BENT, its part is
    laid anew. `chosen` with `seen`: the frames as they were placed by that preview. `edges` is given the frames these said it of."""
    late = {}
    for n in range(1, count + 1):
        if n in skip:
            continue
        try:
            one = stored.mapped(out / (INFRARED_PART % n)).reshape(-1, width)
            part = stored.mapped(out / f"part-{n}.raw").reshape(-1, width, 3)
        except (OSError, ValueError):
            continue
        nodes = _bars_say(one, part, n, width, dpi, chosen, seen)
        if not nodes:
            late[n] = infrared.along_shift(one, part, green=frames.shift(dpi)[1])
            continue
        if edges is not None:
            edges.add(n)
        late[n] = round(sum(d for _, d, _ in nodes) / len(nodes))
        if max(abs(d - late[n]) + abs(turn) * drift.SIDE for _, d, turn in nodes) > INFRARED_BENT:
            laid = drift.infrared_laid(one, nodes, late[n])
            del one  # Windows replaces no mapped file
            anew(out / (INFRARED_PART % n), laid)
    return late


def infrared_across(out: Path, count: int, width: int, late: dict) -> dict:
    """The infrared parts of `out` moved across onto their colour parts where the pictures say by how much
    (infrared.across_shifts: by the two edges of the holder's window; no edges found, nothing moved). Rewrites
    INFRARED_PART; {frame: {"shifts", "late"}} is returned and kept in infrared.json of `out`."""
    seen = {}
    for n in range(1, count + 1):
        try:
            one = np.fromfile(out / (INFRARED_PART % n), dtype="<u2").reshape(-1, width)
            part = stored.mapped(out / f"part-{n}.raw").reshape(-1, width, 3)
        except (OSError, ValueError):
            continue
        if n not in late:
            continue
        d = late[n]
        a, b = max(0, -d), min(len(part), len(one) - d)
        if b - a < 64:
            continue
        shifts = infrared.across_shifts(one[a + d:b + d], part[a:b])
        seen[n] = {"shifts": shifts, "late": d}
        if shifts:
            anew(out / (INFRARED_PART % n), infrared.moved_across(one, shifts))
    if seen:
        atomic.write(out / "infrared.json", json.dumps({"frames": seen}, indent=1))
    return seen


def join_infrared(out: Path, base: Path | None, at: list, late: dict, dpi: int = frames.DPI, width: int = frames.WIDTH,
                  lines: list | None = None) -> bool:
    """infrared.raw in `out` beside its pass.raw: the infrared parts of the frames (INFRARED_PART, removed here),
    each on the lines its colour part was laid at (`at`, one per frame in order) less the lines it lies late by
    (`late`); the rest as `base` has it (the scan the frames were added to) or zeros (holes of the file). `lines`: how
    many lines each colour part has; those a frame has no infrared for are 65535 there, clear film, and not what the
    frame scanned before it at that place left (the 8200i's frames are kept so: Station._frame). Nothing is written,
    and False returned, when neither a frame nor `base` has infrared: a scan without infrared has no such file."""
    parts = {n: out / (INFRARED_PART % n) for n in range(1, len(at) + 1) if (out / (INFRARED_PART % n)).exists()}
    whole, size = session.pass_lines(dpi), width * 2
    before = base / infrared.FILE if base is not None else None
    there = before is not None and before.exists() and before.stat().st_size == whole * size
    if not there and not parts:
        return False
    with atomic.changing(before, out / infrared.FILE, copy) if there else atomic.writing(out / infrared.FILE) as dst:
        dst.truncate(whole * size)
        for n, first in enumerate(at, 1):
            one = np.fromfile(parts[n], dtype="<u2").reshape(-1, width) if n in parts else np.zeros((0, width), "<u2")
            rows = np.clip(np.arange(len(one)) + late.get(n, 0), 0, len(one) - 1)  # row i of the frame: infrared line i + late
            block = np.full((max(len(one), lines[n - 1] if lines else 0), width), 65535, dtype="<u2")
            block[: len(one)] = one[rows]
            lo, hi = max(0, -first), min(len(block), whole - first)
            if hi > lo:
                dst.seek((first + lo) * size)
                dst.write(block[lo:hi].tobytes())
    for path in parts.values():
        atomic.remove(path)
    return True


def write_width(out: Path, width: int, dpi: int) -> None:
    """pass.json beside a pass.raw made of frames: frames.pass_width reads the width of a line from it (5184 when it
    is missing, so a pass of 10368 pixels without it would be read as twice the lines)."""
    atomic.write(out / "pass.json", json.dumps({"line_pixels": width, "dpi": dpi, "lines": session.pass_lines(dpi)}, indent=1))


def join_frames(out: Path, chosen: list, dpi: int = frames.DPI, width: int = frames.WIDTH) -> None:
    """pass.raw in `out` from its part-F.raw files (one per entry of `chosen`, in order): a whole pass at `dpi`
    with each frame's lines at their place and zeros where no pass went (holes of the file: they take no room on the
    disk). The windows of the plan go to cut.json; the part files are removed, their bytes being in pass.raw."""
    size = width * 6
    with atomic.writing(out / "pass.raw") as dst:  # a pass.raw is there whole or not at all: the editor opens any it finds
        dst.truncate(session.pass_lines(dpi) * size)
        for n, f in enumerate(chosen, 1):
            dst.seek(f["first_line"] * size)
            room = (session.pass_lines(dpi) - f["first_line"]) * size  # lines past the end of the pass are left out
            with open(out / f"part-{n}.raw", "rb") as src:
                while room > 0 and (block := src.read(min(1 << 24, room))):
                    dst.write(block)
                    room -= len(block)
    atomic.write(out / CUT_FILE, json.dumps({"windows": [f["window"] for f in chosen]}))
    write_width(out, width, dpi)
    for n in range(1, len(chosen) + 1):
        atomic.remove(out / f"part-{n}.raw")


def late_lines(part, before, at: int, reach: int = PLACE_REACH) -> int:
    """Lines by which the picture of `part` (lines x pixels x 3) comes later than `before` (a whole pass) has it,
    were its first line put at line `at`: the best match of the green of every fourth pixel within `reach` lines
    either way. 0 when nothing matches well (another film, an empty frame), and when the best match is at the end of
    the reach: the picture lies further off, and a match there is no place (the author's scan 20261213-002819 was
    moved by 24, the reach, against a frame of the pass before that lay 113 lines early itself)."""
    n = len(part)
    if n < 4 * reach:
        return 0
    cols = slice(part.shape[1] // 5, part.shape[1] * 4 // 5, 4)
    x = part[reach : n - reach, cols, 1].astype(np.float64)
    x -= x.mean()
    best, late = 0.5, 0
    for s in range(-reach, reach + 1):
        lo = at + reach - s
        if lo < 0 or lo + len(x) > len(before):
            continue
        y = before[lo : lo + len(x), cols, 1].astype(np.float64)
        y -= y.mean()
        c = float((x * y).sum() / np.sqrt((x * x).sum() * (y * y).sum() + 1e-12))
        if c > best:
            best, late = c, s
    return 0 if abs(late) == reach else late


def _preview_green(part, pixels: int, per: int) -> np.ndarray:
    """The green of `part` at the pixels late_by_preview compares (every eighth of the middle three fifths of a line of
    `pixels`), as floats in lines of 3600 dpi: a part twice as wide as the preview (ultra resolution) has each pair of
    pixels (2i, 2i+1) averaged, and `per` lines of it (2 at 7200 dpi) are averaged into one."""
    lo, hi = pixels // 5, pixels * 4 // 5
    if part.shape[1] == 2 * pixels:
        g = (part[:, 2 * lo : 2 * hi : 16, 1].astype(np.float64) + part[:, 2 * lo + 1 : 2 * hi : 16, 1]) / 2
    else:
        g = part[:, lo:hi:8, 1].astype(np.float64)
    if per > 1:
        g = g[: len(g) // per * per].reshape(-1, per, g.shape[1]).mean(axis=1)
    return g


def late_by_preview(part, preview, at: int, reach: int = PREVIEW_REACH, per: int = 1) -> int:
    """Lines (of 3600 dpi) by which the picture of `part` (a frame at 3600 dpi, lines x pixels x 3) comes later than the
    preview (a whole pass at 300 dpi, lines of the same pixels) has it, were its first line put at line `at`: a pass
    that starts where the pass before stopped (the strip from the far end) is not at the line the arithmetic gives it,
    and one that ran backwards lies some 80 lines off a forward one. The best match of the green of every eighth
    pixel, of the frame thinned to the preview's lines at each of the 12 places within a line of it, `reach` lines of
    the preview either way. `per` 2: a part at 7200 dpi (ultra resolution, lines of 10368 pixels), its pairs of lines
    and of pixels averaged first; `at` and the answer are in lines of 3600 still. 0 when nothing matches well, and when
    the best match is at the end of the reach.

    For each lateness L = 12 s + sub the blocks of 12 lines of `part` start where a line of the preview begins once the
    part is moved by L: (at + first - sub) is a whole number of lines of the preview. (Before 2026-12-13 every place
    within a line compared the blocks of place 0 a line of the preview over and was told as another lateness: the
    places came out up to 9 lines off and in steps of 12; the author's scan 20261213-001225 read -129 for -114.)"""
    scale = frames.DPI // framescan.PREVIEW_DPI
    pixels = preview.shape[1]
    cols = slice(pixels // 5, pixels * 4 // 5, 8)
    g = _preview_green(part, pixels, per)
    if (len(g) - scale) // scale < 4 * reach:
        return 0
    seen = np.asarray(preview[:, cols, 1], dtype=np.float64)

    def of_sub(sub: int) -> tuple:
        best, late = 0.5, 0
        first = (sub - at) % scale  # the first line of `part` that begins a line of the preview when the part is sub lines late
        count = (len(g) - first) // scale
        x = g[first : first + count * scale].reshape(count, scale, -1).mean(axis=1)[reach : count - reach]
        x = x - x.mean()
        xx, y, product = (x * x).sum(), np.empty_like(x), np.empty_like(x)  # the same memory for every place
        row = (at + first - sub) // scale + reach  # the line of the preview the first of them would be, with no lateness
        for s in range(-reach, reach + 1):
            if s * scale + sub > reach * scale:  # the same reach either way
                break
            lo = row - s
            if lo < 0 or lo + len(x) > len(seen):
                continue
            there = seen[lo : lo + len(x)]
            np.subtract(there, there.mean(), out=y)
            c = float(np.multiply(x, y, out=product).sum() / np.sqrt(xx * np.multiply(y, y, out=product).sum() + 1e-12))
            if c > best:
                best, late = c, s * scale + sub
        return best, late

    best, late = 0.5, 0
    for c, lines in threads.in_order(of_sub, range(scale)):  # local addition: the places on the threads, the first of equals taken as ever
        if c > best:
            best, late = c, lines
    return 0 if abs(late) == reach * scale else late


def preview_place(part, preview, f: dict, ultra: bool = False) -> int:
    """The line of the pass made here at which the first line of `part` (a pass or the joined passes of frame `f` of a
    plan, sent to its "first_line") lies, by where its picture lies in the preview that found the frame
    (late_by_preview), in the lines of the frame's cut, which is its window in the pass made here. The plan puts the
    cut (cut - window) lines off 12 lines a line of the preview (its window there: meter.to_3600), so the part is
    looked for in the preview that much the other way from "first_line", and moved by what it comes late by from
    there: picture and window agree whatever that offset is. Nothing matching, the part stays at "first_line".
    `ultra`: `part` and "first_line" at 7200 dpi, the answer too."""
    per = 2 if ultra else 1
    at = f["first_line"] // per
    off = f["cut"][0] - f["window"][0] if f.get("cut") else 0
    return per * (at - late_by_preview(part, preview, at - off, per=per))


def copy(src: Path, dst: Path) -> None:
    """A copy of `src` (a pass of a gigabyte and more): a clone on APFS, which takes no time and no room until it is
    written to; a plain copy elsewhere."""
    import subprocess
    if sys.platform == "darwin" and subprocess.run(["cp", "-c", str(src), str(dst)], capture_output=True).returncode == 0:
        return
    shutil.copyfile(src, dst)


def frames_text(numbers: list, capital: bool = True) -> str:
    """The film numbers of frames as the page says them: "Frames 1-4", "Frame 3", "5 and 6" (`capital` False: the
    numbers alone, after frames were named already); three and more in a row as a range."""
    runs = []
    for n in sorted(numbers):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    said = [str(a) if a == b else f"{a}-{b}" if b - a > 1 else f"{a}|{b}" for a, b in runs]
    said = [part for text in said for part in text.split("|")]
    text = said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]
    if not capital:
        return text
    return ("Frame " if len(numbers) == 1 else "Frames ") + text


def whole_frames(out: Path, passes: list, chosen: list) -> tuple | None:
    """After a chain of frames cut short (Stop, Eject, a failure; the driver's record of it in passes.json of `out`,
    Driver._note_whole): the frames every pass of which was read to its last line (each exposure, each OptiScan pass,
    forward and backward, wherever in the chain it lies), as a chain of their own. Returns (passes, chosen) of these
    frames alone, the passes numbered anew with their files (frame-N.raw, developed first where only the sensor's
    lines are there) and passes.json, as if only they had been asked for; the files of the other passes (the frame
    that was being read, crossings) are removed. An infrared pass read whole stays with its frame; one that is not
    does not take the frame with it. None, and nothing touched, when no frame is whole or `out` holds no
    record of a run cut short. Nothing is sent to the scanner."""
    try:
        about = json.loads((out / "passes.json").read_text())
        whole = {int(n) for n in about["whole"]}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(about.get("passes"), list) or len(about["passes"]) != len(passes):
        return None
    of, light = {}, {}  # frame -> its passes (from 1), and its infrared ones: to the join these are crossings
    for n, p in enumerate(passes, 1):
        if p.get("infrared") and n in whole:
            light.setdefault(p["frame"], []).append(n)
        elif not p.get("crossing") and p.get("pass_of_frame", 0) >= 0:
            of.setdefault(p["frame"], []).append(n)
    frames_kept = [f for f in range(1, len(chosen) + 1) if of.get(f) and all(n in whole for n in of[f])]
    if not frames_kept:
        return None
    place = {f: i for i, f in enumerate(frames_kept, 1)}
    colour = {n for f in frames_kept for n in of[f]}
    keep = sorted(colour | {n for f in frames_kept for n in light.get(f, ())})
    files = lambda n: [out / f"frame-{n}.raw", out / f"frame-{n}.json", out / f"frame-{n}-sensor.raw"]  # noqa: E731
    for n in range(1, len(passes) + 1):
        if n not in keep:
            for path in files(n):
                atomic.remove(path, missing_ok=True)
    develop_whole(out, keep)  # frame-N.raw of the passes kept (the sensor files of the others are gone)
    keep = [n for n in keep if (out / f"frame-{n}.raw").exists()]
    if not colour <= set(keep):
        raise OSError("a pass read whole has no frame file")
    less = []
    for n in keep:  # down to the numbers free now, the lowest first
        while len(less) + 1 < n and any(path.exists() for path in files(len(less) + 1)):
            # Windows removed no file of that number, something has it open: to the join it is a crossing, which it drops
            less.append({k: v for k, v in passes[len(less)].items() if k != "infrared"} | {"frame": 1, "pass_of_frame": -1, "crossing": True})
        new = len(less) + 1
        if new != n:
            for src, dst in zip(files(n), files(new)):
                if src == files(n)[2] and about.get("averaged", True):
                    atomic.remove(src, missing_ok=True, seconds=0)  # its lines are in frame-N.raw: only a file still in use is there yet
                elif src.exists():
                    atomic.carry(src, dst)
        less.append({**passes[n - 1], "frame": place[passes[n - 1]["frame"]]})
    about.pop("whole", None)
    atomic.write(out / "passes.json", json.dumps({**about, "passes": less}, indent=1) + "\n")
    return less, [chosen[f - 1] for f in frames_kept]


def cut_windows(base: Path, before: dict) -> dict:
    """{film number: window} of the frames of the scan in `base` as the person cut them in the Cut tab (cut.json there,
    which the scan's own join wrote first and the Cut tab writes over; `before`: its scan.json). Empty when cut.json
    is missing or has another count of frames than the scan (a frame was taken out or put in on the Cut table: which
    window is whose is not known here)."""
    numbers = [f.get("number") for f in before.get("frames", []) if isinstance(f, dict)]
    try:
        windows = json.loads((base / CUT_FILE).read_text())["windows"]
        if len(windows) != len(numbers) or not all(len(w) == 4 for w in windows):
            return {}
        return {n: [int(v) for v in w] for n, w in zip(numbers, windows)}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def without(window: list, other) -> list:
    """What is left of a window (first line, line after, first pixel, pixel after) beside another: up to four windows."""
    lo, hi, left, right = max(window[0], other[0]), min(window[1], other[1]), max(window[2], other[2]), min(window[3], other[3])
    if lo >= hi or left >= right:
        return [window]
    out = [[window[0], lo, *window[2:]], [hi, window[1], *window[2:]], [lo, hi, window[2], left], [lo, hi, right, window[3]]]
    return [w for w in out if w[0] < w[1] and w[2] < w[3]]


def carry_settings(base: Path, out: Path, was: list, now: list, again=()) -> None:
    """edit.json and turns.json of the scan in `base` into `out`: the settings are kept by the place of a frame in the
    scan, which moves when a frame is added, so each goes to where its frame (film number) lies now. The frame
    scanned again keeps its settings too.

    The dust marked in the Dust tab (dust-marks/marks.json, app/dust.py) follows the same way, of the frames that
    stay only: a frame scanned again (`again`, film numbers) has other pixels and starts without marks, and the
    records put aside of an earlier cut stay behind (all of them are still in `base`), but not the marks that wait for a
    frame to reach them again ("left", dust.Marks.follow), and those of a frame of the Cut table that has no number in the
    scan wait too. The records say which windows were scanned again ("rescanned", dust.Marks.settle): nothing of the old pass
    is to come into those, whatever frame it was marked in, and no infrared was looked through there. A repair that was made goes
    along as carried-* files (carry_repair): the Dust page takes it for the frame of the new scan when that frame is
    developed to the very same picture (dust.Marks.adopt), else Repair makes it again from the marks."""
    place = {n: i for i, n in enumerate(now, 1)}
    try:  # where the frames scanned again lie now: a record of such a window is theirs whatever its number says
        cut = json.loads((out / CUT_FILE).read_text())["windows"]  # (the numbers of marks.json are those of the Cut table)
        anew, told = {tuple(int(v) for v in cut[place[n] - 1]) for n in again if n in place}, True
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        anew, told = set(), False
    try:
        doc = json.loads((base / "dust-marks" / "marks.json").read_text())
        moved = {int(i): place[was[int(i) - 1]] for i, e in doc["frames"].items()
                 if 0 < int(i) <= len(was) and was[int(i) - 1] in place and was[int(i) - 1] not in again and isinstance(e, dict)
                 and not (isinstance(e.get("window"), list) and tuple(e["window"]) in anew)}

        def since(e):
            w, said = e.get("window"), e.get("rescanned", [])
            new = [list(a) for a in sorted(anew) if isinstance(w, list) and list(a) not in said
                   and min(a[1], w[1]) > max(a[0], w[0]) and min(a[3], w[3]) > max(a[2], w[2])]
            e = {**e, "rescanned": said + new} if new else dict(e)
            found = e.get("infrared")  # the search may have been of a larger cut than the record is
            full = found.get("window", w) if isinstance(found, dict) else None
            if full and any(without(full, a) != [full] for a in anew):
                del e["infrared"]
                e["searched"] = [*e.get("searched", []), full]
            if e.get("searched"):
                for a in anew:
                    e["searched"] = [p for s in e["searched"] for p in without(s, a)]
            return e

        marks = {str(m): since(doc["frames"][str(i)]) for i, m in moved.items()}
        others = [{"frame": int(i), **e, "left": True} for i, e in doc["frames"].items() if told and int(i) not in moved and isinstance(e, dict)]
        waiting = [since(e) for e in others + (doc.get("aside") or []) if isinstance(e, dict) and e.get("left")
                   and isinstance(e.get("window"), list) and tuple(e["window"]) not in anew]
        if marks or waiting:
            (out / "dust-marks").mkdir(exist_ok=True)
            atomic.write(out / "dust-marks" / "marks.json", json.dumps({"frames": marks, **({"aside": waiting} if waiting else {})}))
            for i, m in moved.items():
                if marks[str(m)].get("repaired"):
                    carry_repair(base / "dust-marks", out / "dust-marks", i, m)
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    try:  # local addition: the start of the colours the filters were set on (app/server.py, Scan.set_own_line)
        line = json.loads((base / "film-line.json").read_text())
        packs = {str(place[was[int(i) - 1]]): v for i, v in (line.get("cmy") or {}).items() if 0 < int(i) <= len(was) and was[int(i) - 1] in place}
        atomic.write(out / "film-line.json", json.dumps({"own": line["own"], **({"cmy": packs} if packs else {})}))
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    import rollstart
    rollstart.carry(base, out, {i: place[label] for i, label in enumerate(was, 1) if label in place})  # local addition: and the start its roll gave it
    for file, key in (("edit.json", "frames"), ("turns.json", None)):
        try:
            doc = json.loads((base / file).read_text())
            kept = doc.get(key, {}) if key else doc
            moved = {str(place[was[int(i) - 1]]): v for i, v in kept.items() if 0 < int(i) <= len(was) and was[int(i) - 1] in place}
        except (OSError, ValueError, AttributeError, KeyError):
            continue
        if moved:
            atomic.write(out / file, json.dumps({key: moved} if key else moved, indent=1))


def carry_repair(src: Path, dst: Path, i: int, m: int) -> None:
    """The repair of frame `i` of an earlier scan beside the marks of frame `m` of the new one, as carried-* files: the
    frame it was made of with its key, the patch, and the pictures of the Check view. Links where the folders are on
    one disk (a developed frame is about 100 MB), copies otherwise. Only when the frame, its key and the patch are
    all there; dust.Marks.adopt decides whether they are still true and removes them."""
    names = {f"frame-{i}.npy": f"carried-{m}.npy", f"frame-{i}.json": f"carried-{m}.json", f"patch-{i}.npz": f"carried-patch-{m}.npz",
             f"repaired-{i}.jpg": f"carried-repaired-{m}.jpg", f"repaired-{i}.tif": f"carried-repaired-{m}.tif",
             f"fills-{i}.npz": f"fills-{m}.npz"}  # what the model gave, by the piece: of use when the marks are others by then
    if not all((src / name).exists() for name in list(names)[:3]):
        return
    for name, to in names.items():
        try:
            (dst / to).unlink(missing_ok=True)
            try:
                os.link(src / name, dst / to)
            except OSError:
                shutil.copy2(src / name, dst / to)
        except OSError:
            pass  # without one of them nothing is adopted, and Repair makes the repair again


def join_preview(out: Path, chosen: list, base: Path, windows: list, dpi: int = framescan.PREVIEW_DPI, width: int = frames.WIDTH,
                 placed: bool = False) -> list:
    """pass.raw in `out`: the preview in `base` with the frames of `chosen` (part-F.raw, as for join_frames) laid
    over it, each where its picture lies in `base` (late_lines: a pass after a move does not start to the line where
    the arithmetic puts it). `placed`: the frames were placed by the preview already (preview_place) and are laid at
    their "first_line": `base` may hold a frame laid off its picture, and a match against it would move the new one
    off too. `windows` (of every frame of the holder) go to cut.json. Returns the lines each frame came late by."""
    size, whole = width * 6, session.pass_lines(dpi)
    before = stored.mapped(base / "pass.raw").reshape(whole, width, 3)
    late = []
    with atomic.changing(base / "pass.raw", out / "pass.raw", copy) as dst:
        for n, f in enumerate(chosen, 1):
            part = np.fromfile(out / f"part-{n}.raw", dtype="<u2").reshape(-1, width, 3)
            late.append(0 if placed else late_lines(part, before, f["first_line"]))
            at = f["first_line"] - late[-1]
            lo, hi = max(0, -at), min(len(part), whole - at)
            dst.seek((at + lo) * size)
            dst.write(part[lo:hi].tobytes())
    atomic.write(out / CUT_FILE, json.dumps({"windows": windows}))
    write_width(out, width, dpi)
    for n in range(1, len(chosen) + 1):
        atomic.remove(out / f"part-{n}.raw")
    return late


# ---- simulation: the same methods, exceptions and events, no scanner ----
