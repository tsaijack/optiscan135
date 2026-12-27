"""What is kept of a roll when its scans go: the files of the parcel, made and read again. Ordinary folders with the name of the roll, one at
the place of the pictures and one at the place of the archives, which is the same one when the person chose no other (rollfolder.py):

    pictures:  jpeg/NAME.jpg        the finished pictures, as Export writes them
               contact-sheet.jpg    the whole roll, with the numbers of the frames (with the pictures, and with the negatives when these have another place)
               earlier exports/     what was exported into the folders of the scans before
    archive:   dng/NAME.dng         the negative: the samples of the scan, linear, not developed (optiscan/dng.py)
               infrared/NAME.tif    the infrared samples as they were scanned, with the numbers that lay them on the negative (optiscan/picture/irtiff.py)
               darkroom-notes.txt   what was done to each frame, in words and numbers
               darkroom/, scans/, archive.json    the settings and marks, the scans, the list of all files (app/scankeep.py)

NAME is the same for the three files of a frame. Nothing is written over: another picture gets another name (-v2). Each `check_...` is
given the bytes as they were read from the disk and raises ValueError with the reason, in words for the person. app/finish.py puts it
together. Until 2026-12-27 the infrared was a JPEG, laid on the negative (optiscan/picture/irjpeg.py reads it). Local addition (Film-scanner, 2026-12-24), not upstream."""

from __future__ import annotations

import io
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic, dng, frames  # noqa: E402
from optiscan.picture import chain, develop, irmarks, irtiff, negative  # noqa: E402
import dust  # noqa: E402  (app/dust.py)
import jsonfile  # noqa: E402  (app/jsonfile.py)
import rollstart  # noqa: E402  (app/rollstart.py)

NOTES, SHEET, EARLIER = "darkroom-notes.txt", "contact-sheet.jpg", "earlier exports"
KINDS = {"jpeg": ("jpeg", "jpg"), "dng": ("dng", "dng"), "infrared": ("infrared", "tif")}  # kind: its folder and its ending
STEP = 15  # lines from one number of the bend to the next: irmarks.bend is straight between them


# ---- what a frame is made of ----
def samples(scan, n: int, s: dict) -> np.ndarray:
    """The samples of frame `n` as a DNG of it has to hold them, taken from the pass anew."""
    window = scan.windows[n - 1]
    picture = scan.with_pass(lambda _, data: negative.window(data, *window, scan.dpi, False, scan.gains))
    return develop.orient(np.clip(np.round(picture), 0, 65535).astype("<u2"), scan.mirror, s["rotation"])


def has_infrared(scan, n: int) -> bool:
    """Whether the infrared of frame `n` was read: a frame scanned without it has nothing but zeros."""
    ir = dust.marks_of(scan).infrared_map()
    l0, l1, p0, p1 = scan.windows[n - 1]
    return ir is not None and bool(np.asarray(ir[l0:l1:16, p0:p1:16]).any())


def infrared_samples(scan, n: int) -> tuple[np.ndarray, list]:
    """The infrared of frame `n` as it is stored, neither moved nor turned, with as much around the window as it may lie off the
    colours (irmarks.REACH); and the line and the pixel of the pass that its first sample is."""
    ir, (l0, l1, p0, p1), (ry, rx) = dust.marks_of(scan).infrared_map(), scan.windows[n - 1], irmarks.REACH
    top, left = max(0, l0 - ry), max(0, p0 - rx)
    return np.array(ir[top:l1 + ry, left:p1 + rx], "<u2"), [int(top), int(left)]


def infrared_tiff(scan, n: int, s: dict, name: str) -> bytes:
    """The infrared of frame `n` for the parcel: its samples, and beside them the numbers by which `laid` puts them on the negative."""
    window, dpi, (got, first) = [int(v) for v in scan.windows[n - 1]], scan.dpi, infrared_samples(scan, n)
    about = {"program": "NordicLab OptiScan 135", "infrared": 2, "of": name, "scan": scan.dir.name, "frame": scan.labels[n - 1], "dpi": dpi, "window": window, "first": first,
             "mirror": bool(scan.mirror), "rotation": int(s["rotation"]), "colour_lines": [int(v) for v in frames.shift(dpi)], "place": None, "bent": None, "scanned": jsonfile.read(scan.dir / "infrared.json") or None}
    if irmarks.usable(dpi, scan.width):
        ir = dust.marks_of(scan).infrared_map()
        where = scan.with_pass(lambda _, data: irmarks.look(data, ir, window, dpi, frames.shift(dpi)))
        lines = min(scan.pass_lines() - max(frames.shift(dpi)), len(ir))
        top, left = max(0, window[0] - irmarks.MARGIN), max(0, window[2] - irmarks.MARGIN)
        about["laid_on"] = [top, min(lines, window[1] + irmarks.MARGIN), left, min(scan.width, window[3] + irmarks.MARGIN)]  # `place` and `bent` count from the middle of it
        about["place"] = where["place"]  # none: too little dust to lay it by
        if where["bent"] is not None:
            at = sorted({*range(0, len(where["bent"]), STEP), len(where["bent"]) - 1})
            about["bent"] = [[k, *(round(float(v), 4) for v in where["bent"][k])] for k in at]
    return irtiff.encoded(got, 3600 * scan.width / 5184, dpi, **about)


def laid(data: bytes) -> np.ndarray:
    """The infrared in the file as it lies on the window of the frame, lines x pixels as in the pass. As the DNG has it: `develop.orient(laid(data).T, ...)`
    with "mirror" and "rotation" of the note."""
    samples, note = irtiff.read(data)
    l0, l1, p0, p1 = note["window"]
    top, bottom, left, right = note.get("laid_on") or note["window"]
    size, reach, bent = (bottom - top, right - left), irmarks.REACH, note.get("bent")
    if bent is not None:
        bent = np.asarray(bent)
        bent = np.stack([np.interp(np.arange(size[0]), bent[:, 0], bent[:, c]) for c in range(1, 5)], 1).astype(np.float32)
    rows, cols = irmarks._places_of(note["place"], size, reach, bent)
    cut = slice(l0 - top, l1 - top), slice(p0 - left, p1 - left)
    rows, cols = rows[cut] + (top - reach[0] - note["first"][0]), cols[cut] + (left - reach[1] - note["first"][1])
    cv2 = irmarks._cv2()
    if cv2 is None:
        return samples[np.clip(np.rint(rows).astype(int), 0, len(samples) - 1), np.clip(np.rint(cols).astype(int), 0, samples.shape[1] - 1)].astype(np.float32)
    return cv2.remap(samples.astype(np.float32), cols, rows, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


# ---- read again ----
def _picture(data: bytes, size) -> np.ndarray:
    if not data:
        raise ValueError("the file is empty")
    try:
        with Image.open(io.BytesIO(data)) as picture:
            kind, found = picture.format, picture.size
            picture.load()  # to its last line: one cut short raises here
            pixels = np.asarray(picture)
    except (OSError, SyntaxError, ValueError, struct.error) as e:
        raise ValueError(f"the picture cannot be read to its end ({e})") from None
    if kind != "JPEG" or b"\xff\xd9" not in data[-64:]:
        raise ValueError("the picture is not whole")
    if tuple(found) != tuple(size):
        raise ValueError(f"the picture is {found[0]} x {found[1]} pixels and not {size[0]} x {size[1]}")
    return pixels


def check_jpeg(data: bytes, size) -> None:
    if int(np.ptp(_picture(data, size)[::4, ::4])) < 2:
        raise ValueError("the picture is empty: one colour only")


def check_infrared(data: bytes, expected: np.ndarray) -> None:
    """Every sample in the file is that of the scan, and the numbers beside them are whole."""
    irtiff.check(data, expected)
    if int(np.ptp(expected[::4, ::4])) < 2:
        raise ValueError("the infrared picture is empty: one value only")


def check_dng(data: bytes, expected: np.ndarray) -> None:
    """Every sample of the negative in the file is that of the scan."""
    height, width = expected.shape[:2]
    try:
        if data[:4] != b"II*\x00":
            raise ValueError("it does not begin as a DNG")
        top = _tags(data, struct.unpack_from("<L", data, 4)[0])
        raw = _tags(data, top[dng.SUB_IFDS])
        if (raw[256], raw[257], raw[277], raw[262]) != (width, height, 3, dng.LINEAR_RAW):
            raise ValueError(f"its picture is {raw[256]} x {raw[257]} and not {width} x {height}")
        at = raw[273]
        if raw[279] != width * height * 6 or len(data) < at + raw[279]:
            raise ValueError("it is cut short")
    except (struct.error, KeyError, IndexError):
        raise ValueError("the negative cannot be read" if data else "the file is empty") from None
    except ValueError as e:
        raise ValueError(f"the negative is not whole: {e}" if data else "the file is empty") from None
    found = np.frombuffer(data, "<u2", width * height * 3, at).reshape(height, width, 3)
    if not np.array_equal(found, expected):
        raise ValueError("the negative in the file is not that of the scan")
    if int(np.ptp(found[::4, ::4])) < 2:
        raise ValueError("the negative is empty: one value only")


def _tags(data: bytes, at: int) -> dict:
    """The tags of a directory of a DNG as optiscan/dng.py writes it: the number that stands in the entry."""
    out = {}
    for k in range(struct.unpack_from("<H", data, at)[0]):
        tag, kind, count, value = struct.unpack_from("<HHLL", data, at + 2 + 12 * k)
        out[tag] = value & 0xFFFF if kind == 3 and count == 1 else value
    return out


# ---- files that are of the whole roll ----
def put(folder: Path, name: str, data: bytes, same=None) -> Path:
    """`data` as `name` in `folder`: the file that holds it already (`same(bytes)`: whether it does), else a new one."""
    path, k = folder / name, 1
    while path.exists():
        there = path.read_bytes()
        if there == data or same and same(there):
            return path
        k += 1
        path = folder / f"{Path(name).stem}-v{k}{Path(name).suffix}"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.write(path, data)
    return path


def _font(size: int):
    for name in ("msjh.ttc", "msyh.ttc", "segoeui.ttf", "/System/Library/Fonts/PingFang.ttc", "NotoSansCJK-Regular.ttc", "DejaVuSans.ttf"):  # a name may be Chinese
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:  # an older Pillow
        return ImageFont.load_default()


ACROSS, CELL, GAP, HEAD, FOOT = 6, 480, 24, 110, 44


def contact_sheet(title: str, under: str, cells: list, of: str) -> bytes:
    """The whole roll on one JPEG. `cells`: [(words under the picture, its JPEG, whether it was left out)]; `of`: what it was made of, in short, for `same_sheet`."""
    pictures = [Image.open(io.BytesIO(data)).convert("RGB") for _, data, _ in cells]
    for p in pictures:
        p.thumbnail((CELL, CELL), Image.LANCZOS)
    across = min(ACROSS, max(3, len(cells)))
    lines = [range(k, min(k + across, len(cells))) for k in range(0, len(cells), across)]
    high = [max(pictures[i].height for i in line) + FOOT for line in lines]
    sheet = Image.new("RGB", (GAP + across * (CELL + GAP), HEAD + sum(high) + GAP * len(high)), (24, 24, 24))
    draw, words = ImageDraw.Draw(sheet), _font(24)
    draw.text((GAP, 20), title, (240, 240, 240), _font(42))
    draw.text((GAP, 74), under, (170, 170, 170), words)
    y = HEAD
    for line, h in zip(lines, high):
        for k, i in enumerate(line):
            text, _, left = cells[i]
            p, x = pictures[i], GAP + k * (CELL + GAP)
            sheet.paste(p, (x + (CELL - p.width) // 2, y + (h - FOOT - p.height) // 2))
            draw.text((x + 4, y + h - FOOT + 6), text + (" · left out" if left else ""), (224, 176, 112) if left else (220, 220, 220), words)
        y += h + GAP
    out = io.BytesIO()
    sheet.save(out, "JPEG", quality=90, dpi=(300, 300), icc_profile=develop.srgb_profile(), comment=of.encode())
    return out.getvalue()


def same_sheet(of: str):
    """Whether a contact sheet on the disk is whole and was made of the same frames, as they are now."""
    def same(there: bytes) -> bool:
        try:
            with Image.open(io.BytesIO(there)) as sheet:
                sheet.load()
                return sheet.info.get("comment") == of.encode()
        except (OSError, SyntaxError, ValueError):
            return False
    return same


# ---- the darkroom notes ----
def method(scan) -> str:
    """How the start of the colours of the strip was found, as the page calls it."""
    if scan.positive:
        return "Slide (the film's own white)"
    if scan.start.is_natural(scan) and scan.start.label(scan) == rollstart.OWN:
        return "Natural, measured (the greys in this very strip)"
    if scan.numbers.get("auto"):
        return "Measured (the grey of this very film)" if scan.own else "Standard (the grey of a fresh Kodak film)"
    return "Matched on the pictures of the strip"


def _n(v) -> str:
    return f"{v:.4g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else ", ".join(f"({_n(x)})" if isinstance(x, (list, tuple)) else _n(x) for x in v) if isinstance(v, (list, tuple)) else str(v)


def corrections(s: dict, came: float = 0.0) -> list[str]:
    """What the person set of a frame, where it is not as it came: ["brightness 0.25", ...]. `came`: with what the colour noise was taken out."""
    usual, out = chain.clean({"colour_noise": came}), []
    for k, v in s.items():
        if k in ("patch", "ranges", "curves", "rotation") or v == usual.get(k):
            continue
        out.append(f"filters C {_n(v[0])}, M {_n(v[1])}, Y {_n(v[2])}" if k == "cmy" else f"{k.replace('_', ' ')} {_n(v)}")
    for name, r in s["ranges"].items():
        if r != usual["ranges"][name]:
            out.append(f"{name}: filters {_n(r['cmy'])}, brightness {_n(r['brightness'])}")
    for name, c in s["curves"].items():
        if c != usual["curves"][name]:
            out.append(f"curve {name}: " + " ".join(f"({_n(p)})" for p in c))
    if s["rotation"]:
        out.append(f"turned {s['rotation']}° to the right")
    return out


def of_strip(scan) -> dict:
    """What the notes say of a strip: read while it is open."""
    numbers = {k: v for k, v in scan.numbers.items() if k not in ("frames", "auto", "positive")}
    return {"film": {"colour": "colour negative", "bw": "black and white negative", "positive": "slide"}.get(scan.film, scan.film), "dpi": scan.dpi, "scanner": scan.scanner_name(),
            "mirror": bool(scan.mirror), "method": method(scan), "code": develop.code(), "numbers": numbers}


def of_frame(scan, n: int) -> dict:
    marks = dust.marks_of(scan).entry(n).get("marks") or []
    return {"corrections": corrections(scan.settings(n), scan.quiet_from), "dust": len(marks), "by_hand": sum(1 for m in marks if not m.get("ir")), "numbers": scan.numbers_of(n)["frames"][n - 1], **scan.start.noted(scan, n)}


def notes(roll: dict, strips: list, made: str, where: dict | None = None) -> str:
    """The text a person reads. `strips`: [{"name", "label", **of_strip, "frames": [{"number", "label", "name": of its files or None: left
    out, "infrared", "unrepaired", **of_frame}]}]. `made`: the time, on a line of its own. `where`: {"pictures": their folder when it is another one,
    "earlier": there are earlier exports, "scans": what of the scans is in the archive, scankeep.py, or None}."""
    left = [f["number"] for s in strips for f in s["frames"] if not f["name"]]
    count = sum(len(s["frames"]) for s in strips)
    out = [f"{roll['name']}", "=" * max(4, len(roll["name"])), "", f"Made: {made}, with NordicLab OptiScan 135",
           f"{count} frames on {len(strips)} strip{'' if len(strips) == 1 else 's'}" + (f". Left out: {', '.join(map(str, left))}" if left else "")]
    if roll.get("notes"):
        out += ["", str(roll["notes"])]
    where = where or {}
    kept, apart = where.get("scans"), where.get("pictures")
    pictures = ["  jpeg       the finished pictures", f"  {SHEET}   the whole roll, with the numbers used below", *([f"  {EARLIER}   what was exported before"] if where.get("earlier") else [])]
    out += ["", "What is in this folder", *([f"  {SHEET}   the whole roll, with the numbers used below; the same as with the pictures"] if apart else pictures), "  dng        the negatives as they were scanned: linear, 16 bit, not developed, without dust repair",
            "  infrared   the infrared pictures, for finding the dust again: every sample as it was scanned, 16 bit, without loss. They are not turned, and lie a few lines off",
            "             the negatives; the numbers that lay them on the DNG with the same file name are inside each file (ImageDescription)",
            "  darkroom   the settings, the cut and the marks of the dust of each strip, as OptiScan reads them",
            *([f"  {kept['folder']}      the original scans" + (" with the previews they need" if kept["previews"] else "") + ". Open them again with OptiScan: Rolls, Open archived roll. A whole scans folder; leave it as it is"] if kept else ["  The original scans were not kept"]),
            *([f"             A preview is missing, it was not there any more: {', '.join(kept['missing'])}"] if kept and kept["missing"] else []),
            "  archive.json   every file with its size and its checksum (SHA-256)",
            *(["", f"The finished pictures are in another folder: {apart}", *pictures] if apart else []),
            "", "  The numbers below are rounded; in full they are inside each DNG, with the corrections of its frame (XMP, optiscan:Settings)"]
    for k, s in enumerate(strips, 1):
        out += ["", "", f"Strip {k}: scanned {s['label']} ({s['name']})", f"  {s['film']}, {s['dpi']} dpi, {s['scanner']}" + (", film lay the other side up" if s["mirror"] else ""),
                f"  Start of the colours: {s['method']}, way {s['code']}"]
        out += [f"    {name}: {_n(v)}" for name, v in s["numbers"].items()]
        for key, start in {f["roll_start"]["key"]: f["roll_start"] for f in s["frames"] if f.get("roll_start")}.items():
            out.append(f"  Start of the {'strip' if start.get('own') else 'roll'}, {key}: {start['method']}, version {start['version']}")
            out += [f"    {name}: {_n(v)}" for name, v in start["numbers"].items() if name not in ("auto", "pipeline")]
        for f in s["frames"]:
            out += ["", f"  Frame {f['number']}" + (f" (frame {f['label']} of the strip)" if f["label"] != f["number"] else "") + (f": {f['name']}" if f["name"] else ": left out, nothing of it is kept")]
            out.append("    corrections: " + ("; ".join(f["corrections"]) or "none"))
            out.append("    start: " + (f"of the {'strip' if f['roll_start'].get('own') else 'roll'} ({f['roll_start']['key']}), " if f.get("roll_start") else "") + ", ".join(f"{name} {_n(v)}" for name, v in f["numbers"].items()))
            if f["dust"]:
                out.append(f"    dust: {f['dust']} places marked, {f['by_hand']} by hand" + (f". NOT repaired in the picture: {f['unrepaired']}" if f.get("unrepaired") else ""))
            if f["name"] and not f["infrared"]:
                out.append("    no infrared picture was scanned")
    return "\r\n".join(out) + "\r\n"


def same_notes(text: bytes):
    """Whether notes on the disk say the same as `text`, but for the time they were made."""
    rest = lambda data: [line for line in data.split(b"\r\n") if not line.startswith(b"Made: ")]  # noqa: E731
    return lambda there: rest(there) == rest(text)
