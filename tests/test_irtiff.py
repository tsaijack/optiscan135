"""optiscan/picture/irtiff.py: lossless 16-bit infrared TIFF round-trips, TIFF 6.0 directory layout, interoperability with Pillow and
OpenCV, corruption/truncation/zip-bomb refusal, metadata round-trip, and atomic write refusal. Local addition (Film-scanner, 2026-12-27),
not upstream. No scanner."""

import hashlib
import io
import json
import random
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

import numpy as np
from PIL import Image

from optiscan import tiff
from optiscan.picture import irtiff

try:
    import cv2
except ImportError:
    cv2 = None

TYPE_SIZE = {2: 1, 3: 2, 4: 4, 5: 8}


def parse(data: bytes) -> tuple[list[int], dict]:
    """(tag order, {tag: (type, count, offset_or_None, value)}) of the first directory, independently of irtiff.read."""
    order, magic, first = struct.unpack_from("<2sHL", data, 0)
    assert (order, magic) == (b"II", 42)
    (n,) = struct.unpack_from("<H", data, first)
    order_tags, tags, at = [], {}, first + 2
    for _ in range(n):
        tag, kind, count = struct.unpack_from("<HHL", data, at)
        raw = data[at + 8 : at + 12]
        size = TYPE_SIZE[kind] * count
        where = struct.unpack("<L", raw)[0] if size > 4 else None
        body = data[where : where + size] if where is not None else raw[:size]
        if kind == 2:
            value = body
        elif kind == 3:
            value = struct.unpack(f"<{count}H", body)
        elif kind == 5:
            value = struct.unpack(f"<{2 * count}L", body)
        else:
            value = struct.unpack(f"<{count}L", body)
        order_tags.append(tag)
        tags[tag] = (kind, count, where, value)
        at += 12
    assert struct.unpack_from("<L", data, at) == (0,)
    return order_tags, tags


class Format(unittest.TestCase):
    def test_single_strip_directory_and_inline_entries(self):
        rng = np.random.default_rng(1)
        arr = rng.integers(0, 65536, (10, 17), dtype=np.uint16)
        data = irtiff.encoded(arr, 3600, 1800, of="frame-1")
        order, tags = parse(data)
        self.assertEqual(order, [256, 257, 258, 259, 262, 270, 273, 277, 278, 279, 282, 283, 284, 296, 305, 317, 339])
        self.assertEqual(order, sorted(order))
        self.assertEqual(tags[256][3], (17,))
        self.assertEqual(tags[257][3], (10,))
        self.assertEqual(tags[258][3], (16,))
        self.assertEqual(tags[259][3], (8,))
        self.assertEqual(tags[262][3], (1,))
        self.assertEqual(tags[277][3], (1,))
        self.assertEqual(tags[278][3], (256,))
        self.assertEqual(tags[282][3], (3600, 1))
        self.assertEqual(tags[283][3], (1800, 1))
        self.assertEqual(tags[284][3], (1,))
        self.assertEqual(tags[296][3], (2,))
        self.assertEqual(tags[317][3], (2,))
        self.assertEqual(tags[339][3], (1,))
        self.assertEqual(tags[305][3], irtiff.SOFTWARE.encode("ascii") + b"\x00")
        # One strip: offset and byte count stand inside the directory entry itself (where is None)
        self.assertIsNone(tags[273][2])
        self.assertIsNone(tags[279][2])
        (strip_off,), (strip_cnt,) = tags[273][3], tags[279][3]
        self.assertEqual(strip_off % 2, 0)
        self.assertEqual(strip_off + strip_cnt, len(data))
        # Every out-of-line value starts on an even offset
        for tag, (_, _, where, _) in tags.items():
            if where is not None:
                self.assertEqual(where % 2, 0, f"tag {tag} not on even offset")
        # ImageDescription is pure ASCII JSON with terminating zero and exact SHA-256 of little-endian samples
        desc = tags[270][3]
        self.assertTrue(desc.endswith(b"\x00"))
        self.assertNotIn(b"\x00", desc[:-1])
        parsed = json.loads(desc[:-1].decode("ascii"))
        self.assertEqual(parsed["of"], "frame-1")
        self.assertEqual(parsed["sha256"], hashlib.sha256(arr.astype("<u2").tobytes()).hexdigest())

    def test_multi_strip_alignment_for_even_and_odd_description(self):
        rng = np.random.default_rng(2)
        arr = rng.integers(0, 65536, (513, 19), dtype=np.uint16)
        for tag_text in ("a", "ab"):  # one gives odd ImageDescription length, the other even
            with self.subTest(tag_text=tag_text):
                data = irtiff.encoded(arr, 3600, 1800, note=tag_text)
                _, tags = parse(data)
                self.assertEqual(tags[273][1], 3)
                self.assertEqual(tags[279][1], 3)
                self.assertIsNotNone(tags[273][2])
                self.assertIsNotNone(tags[279][2])
                for tag, (_, _, where, _) in tags.items():
                    if where is not None:
                        self.assertEqual(where % 2, 0, f"tag {tag} not on even offset")
                offsets, counts = tags[273][3], tags[279][3]
                for off in offsets:
                    self.assertEqual(off % 2, 0)
                self.assertEqual(offsets[-1] + counts[-1], len(data))


class RoundTrip(unittest.TestCase):
    def assert_roundtrip(self, samples: np.ndarray, across=3600, along=1800, **about):
        data = irtiff.encoded(samples, across, along, **about)
        got, got_about = irtiff.read(data)
        self.assertEqual(got.dtype, np.dtype("<u2"))
        self.assertTrue(got.flags.owndata)
        self.assertEqual(got.shape, samples.shape)
        self.assertTrue(np.array_equal(got, samples))
        self.assertEqual(got_about, about)
        irtiff.check(data, samples)

    def test_sample_patterns(self):
        rng = np.random.default_rng(42)
        noise = rng.integers(0, 65536, (300, 64), dtype=np.uint16)
        ramp = np.linspace(0, 65535, 300 * 64, dtype=np.uint16).reshape(300, 64)
        zeros = np.zeros((300, 64), dtype=np.uint16)
        maxed = np.full((300, 64), 65535, dtype=np.uint16)
        jumps = ((np.indices((300, 64)).sum(axis=0) & 1) * 65535).astype(np.uint16)
        for name, arr in (("noise", noise), ("ramp", ramp), ("all_zero", zeros), ("all_65535", maxed), ("jumps", jumps)):
            with self.subTest(name=name):
                self.assert_roundtrip(arr)

    def test_edge_shapes_and_strip_boundaries(self):
        rng = np.random.default_rng(7)
        for shape in ((1, 1), (1, 53), (300, 1), (17, 1), (255, 13), (256, 13), (257, 13), (513, 13)):
            with self.subTest(shape=shape):
                self.assert_roundtrip(rng.integers(0, 65536, shape, dtype=np.uint16))

    def test_memory_layouts_and_big_endian(self):
        rng = np.random.default_rng(9)
        base = rng.integers(0, 65536, (600, 90), dtype=np.uint16)
        for name, arr in (
            ("strided_view", base[::2, ::3]),
            ("reversed_strided", base[::-3, ::-2]),
            ("fortran", np.asfortranarray(base[:270, :41])),
            ("big_endian", base[:270, :41].astype(">u2")),
            ("big_endian_strided", base.astype(">u2")[::2, 1::3]),
        ):
            with self.subTest(name=name):
                self.assert_roundtrip(arr)

    def test_about_metadata_non_ascii_and_nested(self):
        arr = np.arange(12, dtype=np.uint16).reshape(3, 4)
        about = {
            "of": "frame-01",
            "note": "膠卷 — 富士 400 / Übung / 日本語",
            "nested": {"list": [1, 2.5, True, False, None, {"deep": "漢字"}], "empty": {}},
            "備註": "ok",
        }
        data = irtiff.encoded(arr, 3600.0, 1800.5, **about)
        got, got_about = irtiff.read(data)
        self.assertTrue(np.array_equal(got, arr))
        self.assertEqual(got_about, about)
        # Re-encoding with the returned metadata works cleanly
        got2, got_about2 = irtiff.read(irtiff.encoded(got, 3600, 1800, **got_about))
        self.assertTrue(np.array_equal(got2, arr))
        self.assertEqual(got_about2, about)

    def test_write_matches_encoded_and_reads_back(self):
        rng = np.random.default_rng(11)
        arr = rng.integers(0, 65536, (260, 31), dtype=np.uint16)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ir.tif"
            irtiff.write(path, arr, 3600, 1800, of="frame-2")
            raw = path.read_bytes()
            self.assertEqual(raw, irtiff.encoded(arr, 3600, 1800, of="frame-2"))
            irtiff.check(raw, arr)


class Interop(unittest.TestCase):
    def _cases(self):
        rng = np.random.default_rng(123)
        return (
            ("single_strip_noise", rng.integers(0, 65536, (40, 55), dtype=np.uint16)),
            ("multi_strip_noise", rng.integers(0, 65536, (300, 37), dtype=np.uint16)),
            ("jumps_0_65535", ((np.indices((260, 29)).sum(axis=0) & 1) * 65535).astype(np.uint16)),
            ("one_by_one", np.array([[43210]], dtype=np.uint16)),
            ("one_row", rng.integers(0, 65536, (1, 41), dtype=np.uint16)),
            ("one_col", rng.integers(0, 65536, (270, 1), dtype=np.uint16)),
        )

    def test_pillow_reads_exact_samples(self):
        for name, arr in self._cases():
            with self.subTest(name=name):
                data = irtiff.encoded(arr, 3600, 1800, of=name)
                with Image.open(io.BytesIO(data)) as im:
                    got = np.asarray(im)
                self.assertEqual(got.shape, arr.shape)
                self.assertTrue(np.array_equal(got, arr))

    @unittest.skipIf(cv2 is None, "cv2 is not installed")
    def test_cv2_reads_exact_samples(self):
        for name, arr in self._cases():
            with self.subTest(name=name):
                data = irtiff.encoded(arr, 3600, 1800, of=name)
                got = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
                self.assertIsNotNone(got)
                self.assertEqual(got.dtype, np.uint16)
                self.assertEqual(got.shape, arr.shape)
                self.assertTrue(np.array_equal(got, arr))


class RefusalAndCorruption(unittest.TestCase):
    def test_invalid_inputs_raise_value_error(self):
        bad_samples = (
            np.zeros((4, 4), dtype=np.uint8),
            np.zeros((4, 4), dtype=np.int16),
            np.zeros((4, 4), dtype=np.uint32),
            np.zeros((4, 4), dtype=np.float32),
            np.zeros((4,), dtype=np.uint16),
            np.zeros((4, 4, 1), dtype=np.uint16),
            np.zeros((0, 0), dtype=np.uint16),
            np.zeros((0, 4), dtype=np.uint16),
            np.zeros((4, 0), dtype=np.uint16),
            [[1, 2], [3, 4]],
            None,
        )
        for bad in bad_samples:
            with self.subTest(bad=type(bad).__name__, shape=getattr(bad, "shape", None), dtype=getattr(bad, "dtype", None)):
                with self.assertRaises(ValueError):
                    irtiff.encoded(bad, 3600, 1800)

        ok = np.ones((2, 2), dtype=np.uint16)
        for bad_res in (0, -1, False, float("nan"), float("inf"), "3600"):
            with self.subTest(bad_res=bad_res):
                with self.assertRaises(ValueError):
                    irtiff.encoded(ok, bad_res, 1800)
                with self.assertRaises(ValueError):
                    irtiff.encoded(ok, 3600, bad_res)

        with self.assertRaises(ValueError):
            irtiff.encoded(ok, 3600, 1800, sha256="0" * 64)

    def test_write_leaves_no_file_or_temp_when_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.tif"
            for bad in (np.zeros((4, 4), dtype=np.uint8), np.zeros((0, 4), dtype=np.uint16), [[1, 2]]):
                with self.assertRaises(ValueError):
                    irtiff.write(path, bad, 3600, 1800)
                self.assertEqual(list(Path(folder).iterdir()), [])

    def test_truncation_raises_value_error(self):
        rng = np.random.default_rng(99)
        arr = rng.integers(0, 65536, (300, 40), dtype=np.uint16)
        data = irtiff.encoded(arr, 3600, 1800, of="trunc")
        self.assertGreater(len(data), 300)
        cuts = sorted(set(range(0, 300)) | set(range(0, len(data), 97)))
        for cut in cuts:
            with self.subTest(cut=cut):
                with self.assertRaises(ValueError):
                    irtiff.read(data[:cut])

    def test_single_byte_flips_never_return_wrong_samples(self):
        rng = np.random.default_rng(101)
        arr = rng.integers(0, 65536, (300, 40), dtype=np.uint16)
        data = irtiff.encoded(arr, 3600, 1800, of="flip-test", note="same")
        picks = random.Random(20261227).sample(range(len(data)), 200)
        for pos in picks:
            mut = bytearray(data)
            mut[pos] ^= 0x5A
            try:
                got, _ = irtiff.read(bytes(mut))
            except ValueError:
                continue
            self.assertTrue(np.array_equal(got, arr), f"silent sample change when flipping byte {pos}")

    def test_no_changed_byte_goes_unseen(self):
        """Not in the samples, and not in the numbers beside them, which say how the infrared lies on the picture."""
        samples, about = np.random.default_rng(1).integers(0, 65536, (20, 15), dtype=np.uint16), {"shift": [1.25, -3.5], "name": "frame 3"}
        data, unused = irtiff.encoded(samples, 3600, 1800, **about), 0
        for i in range(len(data)):
            for bit in (1, 2, 16):
                broken = bytearray(data)
                broken[i] ^= bit
                try:
                    got, note = irtiff.read(bytes(broken))
                except ValueError:
                    continue
                unused += 1  # a bit that deflate leaves unused: all that is read is as it was
                self.assertTrue(np.array_equal(got, samples) and note == about, f"byte {i}")
        self.assertLess(unused, 4)

    def test_other_files_and_crafted_attacks_raise_value_error(self):
        arr = np.arange(16, dtype=np.uint16).reshape(4, 4)
        valid = irtiff.encoded(arr, 3600, 1800, of="ok")

        # Empty, garbage, trailing byte, non-bytes, another TIFF (optiscan.tiff and Pillow)
        other_tiff = tiff.header(2, 2, 3600) + bytes(2 * 2 * 6)
        pil_buf = io.BytesIO()
        Image.fromarray(arr).save(pil_buf, format="TIFF")
        for name, bad in (
            ("empty", b""),
            ("garbage", b"not a tiff at all" * 20),
            ("trailing_byte", valid + b"\x00"),
            ("non_bytes", "not bytes"),
            ("optiscan_tiff", other_tiff),
            ("pillow_tiff", pil_buf.getvalue()),
        ):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    irtiff.read(bad)

        # Tampered sha256 in ImageDescription
        _, tags = parse(valid)
        desc_at = tags[270][2]
        mut_sha = bytearray(valid)
        idx = valid.index(b'"sha256":"', desc_at) + 10
        mut_sha[idx] = ord("0") if mut_sha[idx] != ord("0") else ord("1")
        with self.assertRaises(ValueError):
            irtiff.read(bytes(mut_sha))

        # Huge dimensions in header (must fail before allocating)
        huge = bytearray(valid)
        struct.pack_into("<L", huge, 8 + 2 + 8, 20000)       # tag 256 ImageWidth
        struct.pack_into("<L", huge, 8 + 2 + 12 + 8, 20000)  # tag 257 ImageLength
        with self.assertRaises(ValueError):
            irtiff.read(bytes(huge))

        # Strip that unpacks to way more than header claims (mini zip-bomb) and strip that unpacks to too little
        strip_off = tags[273][3][0]
        for label, payload in (("too_much", zlib.compress(bytes(20 * 1024 * 1024), 9)), ("too_little", zlib.compress(bytes(6), 6))):
            with self.subTest(label=label):
                crafted = bytearray(valid[:strip_off]) + bytearray(payload)
                # Update inline StripByteCounts (tag 279 is index 9 in the 17-tag IFD)
                struct.pack_into("<L", crafted, 8 + 2 + 9 * 12 + 8, len(payload))
                with self.assertRaises(ValueError):
                    irtiff.read(bytes(crafted))

        # Strip offset beyond EOF
        oob = bytearray(valid)
        struct.pack_into("<L", oob, 8 + 2 + 6 * 12 + 8, len(valid) + 100)  # tag 273 StripOffsets (inline)
        with self.assertRaises(ValueError):
            irtiff.read(bytes(oob))

    def test_check_reports_mismatch_and_damage(self):
        arr = np.arange(20, dtype=np.uint16).reshape(4, 5)
        data = irtiff.encoded(arr, 3600, 1800)
        irtiff.check(data, arr)
        irtiff.check(data, arr.astype(">u2"))

        changed = arr.copy()
        changed[2, 3] ^= 1
        with self.assertRaisesRegex(ValueError, "do not match"):
            irtiff.check(data, changed)
        with self.assertRaisesRegex(ValueError, "5 x 4"):
            irtiff.check(data, np.zeros((5, 4), dtype=np.uint16))
        with self.assertRaisesRegex(ValueError, "empty"):
            irtiff.check(b"", arr)


if __name__ == "__main__":
    unittest.main()
