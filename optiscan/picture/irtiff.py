"""The infrared picture of one frame kept without loss as a 16-bit deflate TIFF, so that when a roll's scans go every sample comes back
as it was scanned. Film cannot be scanned again for ever: the file carries a SHA-256 of the plain samples, and one of all that is said
beside them, in its ImageDescription JSON, and `read` refuses anything it did not write or anything that has been damaged. Local addition (Film-scanner, 2026-12-27), not upstream.

Format: classic little-endian TIFF 6.0, one image, single-channel unsigned 16-bit, Adobe deflate (compression 8) with horizontal
differencing modulo 65536 (predictor 2) in strips of 256 rows. Tags stand in ascending order, values of up to 4 bytes inside the entry,
everything else on even offsets. Python standard library and numpy only."""

from __future__ import annotations

from fractions import Fraction
import hashlib
import json
import math
import struct
import zlib

import numpy as np

from .. import atomic

_ASCII, _SHORT, _LONG, _RATIONAL = 2, 3, 4, 5
_TYPE_SIZE = {_ASCII: 1, _SHORT: 2, _LONG: 4, _RATIONAL: 8}

ROWS_PER_STRIP = 256
ZLIB_LEVEL = 6
MAX_SIDE = 12000                  # samples along either edge: a frame fits inside 12000 x 12000
MAX_DESCRIPTION = 1 << 20         # bytes: upper bound on the JSON in ImageDescription
SOFTWARE = "NordicLab OptiScan 135 irtiff 1"
_SOFTWARE_BYTES = SOFTWARE.encode("ascii") + b"\x00"
_RESERVED = frozenset({"sha256", "note_sha256"})
_HEX = frozenset("0123456789abcdef")
_MOST_UINT32 = 0xFFFFFFFF

_EXPECTED_TAGS = (
    (256, _LONG),      # ImageWidth
    (257, _LONG),      # ImageLength
    (258, _SHORT),     # BitsPerSample
    (259, _SHORT),     # Compression
    (262, _SHORT),     # PhotometricInterpretation
    (270, _ASCII),     # ImageDescription
    (273, _LONG),      # StripOffsets
    (277, _SHORT),     # SamplesPerPixel
    (278, _LONG),      # RowsPerStrip
    (279, _LONG),      # StripByteCounts
    (282, _RATIONAL),  # XResolution
    (283, _RATIONAL),  # YResolution
    (284, _SHORT),     # PlanarConfiguration
    (296, _SHORT),     # ResolutionUnit
    (305, _ASCII),     # Software
    (317, _SHORT),     # Predictor
    (339, _SHORT),     # SampleFormat
)
_IFD_AT = 8
_IFD_END = _IFD_AT + 2 + 12 * len(_EXPECTED_TAGS) + 4


def _as_samples(samples) -> np.ndarray:
    if not isinstance(samples, np.ndarray):
        raise ValueError("samples must be a 2-D uint16 numpy array")
    if samples.ndim != 2:
        raise ValueError(f"samples must be 2-D, not {samples.ndim}-D")
    if samples.dtype.kind != "u" or samples.dtype.itemsize != 2:
        raise ValueError(f"samples must be uint16, not {samples.dtype}")
    height, width = samples.shape
    if height < 1 or width < 1:
        raise ValueError(f"samples cannot be empty ({width} x {height})")
    if height > MAX_SIDE or width > MAX_SIDE:
        raise ValueError(f"samples of {width} x {height} exceed the {MAX_SIDE} x {MAX_SIDE} limit")
    return np.ascontiguousarray(samples, dtype="<u2")


def _rational(value, name: str) -> tuple[int, int]:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} must be a positive number")
    if isinstance(value, (int, np.integer)):
        num, den = int(value), 1
    else:
        f = float(value)
        if not math.isfinite(f) or f <= 0:
            raise ValueError(f"{name} must be a finite positive number")
        frac = Fraction(f).limit_denominator(10000)
        num, den = frac.numerator, frac.denominator
    if num < 1 or num > _MOST_UINT32 or den < 1 or den > _MOST_UINT32:
        raise ValueError(f"{name} does not fit a TIFF rational: {value}")
    return num, den


def _sha256(arr: np.ndarray) -> str:
    return hashlib.sha256(arr.ravel().view(np.uint8)).hexdigest()


def _note_sha256(note: dict, across: tuple, along: tuple) -> str:
    """The checksum of all that is said beside the samples: the numbers that lay the infrared on the picture must not change unseen either."""
    said = json.dumps([note, across, along], ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False)
    return hashlib.sha256(said.encode("ascii")).hexdigest()


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"invalid JSON constant: {token}")


def encoded(samples, across, along, **about) -> bytes:
    """`samples` (2-D uint16, rows x columns) as a lossless 16-bit deflate TIFF in memory. `across` and `along`: pixels per inch along
    a row and down the rows. `about`: JSON metadata stored in ImageDescription beside the sample checksum."""
    arr = _as_samples(samples)
    x_num, x_den = _rational(across, "across")
    y_num, y_den = _rational(along, "along")
    clash = _RESERVED.intersection(about)
    if clash:
        raise ValueError(f"reserved metadata key: {', '.join(sorted(clash))}")
    note = {**about, "sha256": _sha256(arr)}
    try:
        note = json.loads(json.dumps(note, allow_nan=False))  # as it is read back
        note["note_sha256"] = _note_sha256(note, (x_num, x_den), (y_num, y_den))
        desc = json.dumps(note, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\x00"
    except (TypeError, ValueError) as e:
        raise ValueError(f"metadata cannot be encoded as JSON: {e}") from None
    if len(desc) > MAX_DESCRIPTION:
        raise ValueError(f"metadata exceeds {MAX_DESCRIPTION} bytes")

    height, width = arr.shape
    diff = np.empty((min(ROWS_PER_STRIP, height), width), "<u2") if width > 1 else None
    strips: list[bytes] = []
    for row in range(0, height, ROWS_PER_STRIP):
        chunk = arr[row : row + ROWS_PER_STRIP]
        if diff is not None:
            buf = diff[: len(chunk)]
            buf[:, 0] = chunk[:, 0]
            np.subtract(chunk[:, 1:], chunk[:, :-1], out=buf[:, 1:])  # horizontal differencing modulo 65536
            raw = buf
        else:
            raw = chunk
        strips.append(zlib.compress(raw.ravel().view(np.uint8), ZLIB_LEVEL))

    n_strips = len(strips)
    extra = bytearray()

    def place(blob: bytes) -> int:
        if len(extra) & 1:
            extra.append(0)
        at = _IFD_END + len(extra)
        extra.extend(blob)
        return at

    desc_val = desc if len(desc) <= 4 else place(desc)
    xres_at = place(struct.pack("<2L", x_num, x_den))
    yres_at = place(struct.pack("<2L", y_num, y_den))
    sw_val = _SOFTWARE_BYTES if len(_SOFTWARE_BYTES) <= 4 else place(_SOFTWARE_BYTES)

    if len(extra) & 1:
        extra.append(0)
    if n_strips > 1:
        offsets_at = _IFD_END + len(extra)
        counts_at = offsets_at + 4 * n_strips
        pos = counts_at + 4 * n_strips
    else:
        offsets_at = counts_at = 0
        pos = _IFD_END + len(extra)

    strip_offsets: list[int] = []
    strip_counts: list[int] = []
    for s in strips:
        if pos & 1:
            pos += 1
        strip_offsets.append(pos)
        strip_counts.append(len(s))
        pos += len(s)
    if pos > _MOST_UINT32:
        raise ValueError("TIFF exceeds the 4 GB 32-bit offset limit")
    if n_strips > 1:
        extra.extend(struct.pack(f"<{n_strips}L", *strip_offsets))
        extra.extend(struct.pack(f"<{n_strips}L", *strip_counts))

    entries = (
        (256, _LONG, 1, struct.pack("<L", width)),
        (257, _LONG, 1, struct.pack("<L", height)),
        (258, _SHORT, 1, struct.pack("<H", 16)),
        (259, _SHORT, 1, struct.pack("<H", 8)),
        (262, _SHORT, 1, struct.pack("<H", 1)),
        (270, _ASCII, len(desc), desc_val if isinstance(desc_val, bytes) else struct.pack("<L", desc_val)),
        (273, _LONG, n_strips, struct.pack("<L", strip_offsets[0] if n_strips == 1 else offsets_at)),
        (277, _SHORT, 1, struct.pack("<H", 1)),
        (278, _LONG, 1, struct.pack("<L", ROWS_PER_STRIP)),
        (279, _LONG, n_strips, struct.pack("<L", strip_counts[0] if n_strips == 1 else counts_at)),
        (282, _RATIONAL, 1, struct.pack("<L", xres_at)),
        (283, _RATIONAL, 1, struct.pack("<L", yres_at)),
        (284, _SHORT, 1, struct.pack("<H", 1)),
        (296, _SHORT, 1, struct.pack("<H", 2)),
        (305, _ASCII, len(_SOFTWARE_BYTES), sw_val if isinstance(sw_val, bytes) else struct.pack("<L", sw_val)),
        (317, _SHORT, 1, struct.pack("<H", 2)),
        (339, _SHORT, 1, struct.pack("<H", 1)),
    )

    out = bytearray(pos)
    struct.pack_into("<2sHLH", out, 0, b"II", 42, _IFD_AT, len(entries))
    at = _IFD_AT + 2
    for tag, kind, count, raw_val in entries:
        struct.pack_into("<HHL", out, at, tag, kind, count)
        out[at + 8 : at + 8 + len(raw_val)] = raw_val
        at += 12
    struct.pack_into("<L", out, at, 0)
    out[_IFD_END : _IFD_END + len(extra)] = extra
    for off, s in zip(strip_offsets, strips):
        out[off : off + len(s)] = s
    return bytes(out)


def write(path, samples, across, along, **about) -> None:
    """Write `samples` as a lossless 16-bit infrared TIFF at `path`, whole or not at all."""
    data = encoded(samples, across, along, **about)
    with atomic.writing(path) as fh:
        fh.write(data)


def read(data: bytes) -> tuple[np.ndarray, dict]:
    """Read back a TIFF written by this module: `(samples as '<u2' array of its own, about dict)`. Raises ValueError for anything else."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ValueError("expected bytes")
    try:
        buf = memoryview(data)
        if buf.ndim != 1 or buf.format != "B":
            buf = buf.cast("B")
    except (TypeError, ValueError):
        raise ValueError("expected a flat byte buffer") from None

    size = len(buf)
    if size == 0:
        raise ValueError("the file is empty")
    if size < _IFD_END:
        raise ValueError("the file is too short to be an infrared TIFF")

    order, magic, ifd_at = struct.unpack_from("<2sHL", buf, 0)
    if order != b"II" or magic != 42:
        raise ValueError("not a little-endian TIFF 6.0 file")
    if ifd_at != _IFD_AT:
        raise ValueError("unexpected TIFF directory offset")

    (n_tags,) = struct.unpack_from("<H", buf, ifd_at)
    if n_tags != len(_EXPECTED_TAGS):
        raise ValueError("not an infrared TIFF written by this module")
    (next_ifd,) = struct.unpack_from("<L", buf, _IFD_END - 4)
    if next_ifd != 0:
        raise ValueError("expected a single-image TIFF")

    raw_tags: dict[int, memoryview] = {}
    spans: list[tuple[int, int]] = []
    width = height = n_strips = 0

    at = ifd_at + 2
    for expected_tag, expected_kind in _EXPECTED_TAGS:
        tag, kind, count = struct.unpack_from("<HHL", buf, at)
        if tag != expected_tag or kind != expected_kind:
            raise ValueError(f"unexpected TIFF tag {tag} (type {kind})")
        if count < 1:
            raise ValueError(f"TIFF tag {tag} has empty count")
        if tag in (273, 279):
            if count != n_strips:
                raise ValueError(f"TIFF tag {tag} has {count} entries, not {n_strips}")
        elif tag == 270:
            if count > MAX_DESCRIPTION:
                raise ValueError(f"image description exceeds {MAX_DESCRIPTION} bytes")
        elif tag == 305:
            if count != len(_SOFTWARE_BYTES):
                raise ValueError("not written by this module")
        elif count != 1:
            raise ValueError(f"TIFF tag {tag} has count {count}, expected 1")

        byte_len = _TYPE_SIZE[kind] * count
        slot = buf[at + 8 : at + 12]
        if byte_len <= 4:
            if bytes(slot[byte_len:]) != b"\x00" * (4 - byte_len):
                raise ValueError(f"non-zero padding in TIFF tag {tag}")
            val_bytes = slot[:byte_len]
        else:
            (offset,) = struct.unpack_from("<L", slot, 0)
            if offset < _IFD_END or (offset & 1) or offset + byte_len > size:
                raise ValueError(f"TIFF tag {tag} value is out of range or misaligned")
            val_bytes = buf[offset : offset + byte_len]
            spans.append((offset, offset + byte_len))

        raw_tags[tag] = val_bytes
        if tag == 256:
            (width,) = struct.unpack_from("<L", val_bytes, 0)
            if width < 1 or width > MAX_SIDE:
                raise ValueError(f"image width {width} is out of range (1..{MAX_SIDE})")
        elif tag == 257:
            (height,) = struct.unpack_from("<L", val_bytes, 0)
            if height < 1 or height > MAX_SIDE:
                raise ValueError(f"image height {height} is out of range (1..{MAX_SIDE})")
            n_strips = (height + ROWS_PER_STRIP - 1) // ROWS_PER_STRIP
        at += 12

    for tag, fmt, want, label in (
        (258, "<H", 16, "BitsPerSample"),
        (259, "<H", 8, "Compression"),
        (262, "<H", 1, "PhotometricInterpretation"),
        (277, "<H", 1, "SamplesPerPixel"),
        (278, "<L", ROWS_PER_STRIP, "RowsPerStrip"),
        (284, "<H", 1, "PlanarConfiguration"),
        (296, "<H", 2, "ResolutionUnit"),
        (317, "<H", 2, "Predictor"),
        (339, "<H", 1, "SampleFormat"),
    ):
        (got,) = struct.unpack_from(fmt, raw_tags[tag], 0)
        if got != want:
            raise ValueError(f"unsupported {label}: {got}")

    if bytes(raw_tags[305]) != _SOFTWARE_BYTES:
        raise ValueError("not written by this module")

    resolution = []
    for tag, label in ((282, "XResolution"), (283, "YResolution")):
        num, den = struct.unpack_from("<2L", raw_tags[tag], 0)
        resolution.append((num, den))
        if num < 1 or den < 1:
            raise ValueError(f"invalid {label}: {num}/{den}")

    desc = bytes(raw_tags[270])
    if desc[-1] != 0 or b"\x00" in desc[:-1]:
        raise ValueError("image description is not a NUL-terminated string")
    try:
        note = json.loads(desc[:-1].decode("ascii"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise ValueError(f"image description is not valid ASCII JSON ({e})") from None
    if not isinstance(note, dict):
        raise ValueError("image description must be a JSON object")
    said_sha = note.pop("note_sha256", None)
    try:
        if said_sha != _note_sha256(note, *resolution):
            raise ValueError("the notes in the file do not match their checksum")
    except RecursionError:
        raise ValueError("image description is nested too deep") from None
    expected_sha = note.pop("sha256", None)
    if not isinstance(expected_sha, str) or len(expected_sha) != 64 or not set(expected_sha).issubset(_HEX):
        raise ValueError("missing or invalid sample checksum in image description")

    data_end = max((end for _, end in spans), default=_IFD_END)
    strip_offsets = struct.unpack(f"<{n_strips}L", raw_tags[273])
    strip_counts = struct.unpack(f"<{n_strips}L", raw_tags[279])
    prev_off = 0
    for i, (off, cnt) in enumerate(zip(strip_offsets, strip_counts)):
        if off < data_end or (off & 1) or cnt < 1 or off + cnt > size:
            raise ValueError(f"strip {i} offset or byte count is out of range")
        if off <= prev_off:
            raise ValueError(f"strip {i} is out of order")
        prev_off = off
        spans.append((off, off + cnt))

    cursor = _IFD_END
    for start, end in sorted(spans):
        pad = cursor & 1
        if start != cursor + pad:
            raise ValueError("TIFF layout has overlapping blocks or an unexpected gap")
        if pad and buf[cursor] != 0:
            raise ValueError("corrupt padding byte in TIFF")
        cursor = end
    if cursor != size:
        raise ValueError("unexpected trailing bytes at end of TIFF")

    samples = np.empty((height, width), "<u2")
    for i, (off, cnt) in enumerate(zip(strip_offsets, strip_counts)):
        row = i * ROWS_PER_STRIP
        strip_rows = min(ROWS_PER_STRIP, height - row)
        expected_bytes = strip_rows * width * 2
        dc = zlib.decompressobj()
        try:
            raw = dc.decompress(buf[off : off + cnt], expected_bytes + 1)
        except zlib.error as e:
            raise ValueError(f"strip {i} cannot be unpacked ({e})") from None
        if len(raw) > expected_bytes:
            raise ValueError(f"strip {i} unpacks to more than {expected_bytes} bytes")
        if not dc.eof or dc.unconsumed_tail or dc.unused_data:
            raise ValueError(f"strip {i} is cut short or has trailing bytes")
        if len(raw) != expected_bytes:
            raise ValueError(f"strip {i} unpacks to {len(raw)} bytes, not {expected_bytes}")
        view = np.frombuffer(raw, "<u2").reshape(strip_rows, width)
        if width > 1:
            np.cumsum(view, axis=1, dtype=samples.dtype, out=samples[row : row + strip_rows])
        else:
            samples[row : row + strip_rows] = view

    if _sha256(samples) != expected_sha:
        raise ValueError("the infrared samples do not match their checksum")
    return samples, note


def check(data: bytes, expected) -> None:
    """Raise ValueError with a short reason in words when `data` does not give back exactly `expected`."""
    want = _as_samples(expected)
    found, _ = read(data)
    if found.shape != want.shape:
        raise ValueError(f"the infrared picture is {found.shape[1]} x {found.shape[0]} and not {want.shape[1]} x {want.shape[0]}")
    if not np.array_equal(found, want):
        raise ValueError("the infrared samples in the file do not match what was scanned")
