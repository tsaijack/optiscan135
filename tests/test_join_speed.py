"""Local addition: what lays the infrared of a frame on its colour by the dust (infrared.dust_place), and a frame on its preview
(joins.late_by_preview), works in bands on several threads and gives the very bits of the way it was written first, kept here."""

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app")]
import joins  # noqa: E402
from optiscan import frames, framescan  # noqa: E402
from optiscan.picture import infrared, threads  # noqa: E402

_box = infrared._box


def pairs(a):
    h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
    a = np.asarray(a[:h, :w], np.float32)
    return (a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2]) / 4


def specks(a, least):
    def mean(v, n):
        return _box(_box(v, n, 0), n, 1)

    box, wide = 2 * infrared.DUST_BOX + 1, 41
    lit = a > np.percentile(a, 90) * 0.02
    film = mean(lit.astype(np.float32), box) > 0.999
    if not film.any():
        return np.zeros(a.shape, np.float32)
    v = np.log(np.maximum(a, np.float32(infrared.FLOOR)))
    d = np.where(film, np.clip(mean(v, box) - v, -0.3, 0.3), 0).astype(np.float32)
    d /= np.maximum(np.sqrt(mean(d * d, wide) / np.maximum(mean(film.astype(np.float32), wide), 0.05)), np.float32(0.004))
    grain = 1.4826 * float(np.median(np.abs(d[film][::7])))
    d = np.where(film, np.clip(d - least * grain, 0, 6), 0).astype(np.float32)
    return d - d.mean(axis=0)


def alike(a, b, along, across):
    shape = (a.shape[0] + along + 1, a.shape[1] + across + 1)
    c = np.fft.irfft2(np.fft.rfft2(a, shape) * np.conj(np.fft.rfft2(b, shape)), shape)
    return c[np.ix_(np.arange(-along, along + 1) % shape[0], np.arange(-across, across + 1) % shape[1])]


def of_pass(lines, shift, per=1, backward=False):
    lines = np.asarray(lines)[::-1] if backward else np.asarray(lines)
    count = lines.shape[0]
    total = np.zeros((count, lines.shape[1]), np.uint32)
    for c, s in enumerate(shift):
        total += lines[np.minimum(np.arange(count) + s, count - 1), :, c]
    one = ((total + len(shift) // 2) // len(shift)).astype("<u2")
    return np.repeat(one, per, axis=0) if per > 1 else one


def moved_across(infra, shifts):
    (x0, d0), (x1, d1) = shifts
    width = infra.shape[1]
    x = np.arange(width, dtype=np.float64)
    source = np.clip(x - (d0 + (d1 - d0) * (x - x0) / (x1 - x0)), 0, width - 1)
    lo = np.minimum(source.astype(np.int64), width - 2)
    part = (source - lo).astype(np.float32)
    return np.rint(infra[:, lo] * (1 - part) + infra[:, lo + 1] * part).astype("<u2")


def late_by_preview(part, preview, at, reach=joins.PREVIEW_REACH, per=1):
    scale, pixels = frames.DPI // framescan.PREVIEW_DPI, preview.shape[1]
    g = joins._preview_green(part, pixels, per)
    if (len(g) - scale) // scale < 4 * reach:
        return 0
    seen = np.asarray(preview[:, pixels // 5:pixels * 4 // 5:8, 1], dtype=np.float64)
    best, late = 0.5, 0
    for sub in range(scale):
        first = (sub - at) % scale
        count = (len(g) - first) // scale
        x = g[first:first + count * scale].reshape(count, scale, -1).mean(axis=1)[reach:count - reach]
        x = x - x.mean()
        xx = (x * x).sum()
        row = (at + first - sub) // scale + reach
        for s in range(-reach, reach + 1):
            if s * scale + sub > reach * scale:
                break
            lo = row - s
            if lo < 0 or lo + len(x) > len(seen):
                continue
            y = seen[lo:lo + len(x)]
            y = y - y.mean()
            c = float((x * y).sum() / np.sqrt(xx * (y * y).sum() + 1e-12))
            if c > best:
                best, late = c, s * scale + sub
    return 0 if abs(late) == reach * scale else late


class SameBits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """A frame of 2400 lines with 400 specks, its infrared 61 lines late and drifting by 6, 3 pixels aside; the holder left and right."""
        cls.rng = rng = np.random.default_rng(5)
        lines, width = 2400, 1801
        film = np.zeros((lines + 200, width), np.float32)
        film[:, 150:-140] = 1
        dust = np.ones_like(film)
        for y, x in zip(rng.integers(0, lines + 190, 400), rng.integers(160, width - 160, 400)):
            dust[y:y + rng.integers(2, 9), x:x + rng.integers(2, 9)] = rng.uniform(0.3, 0.8)
        noise = lambda much: rng.normal(1, much, film.shape).astype(np.float32)  # noqa: E731
        picture = 1 + 0.3 * np.sin(np.arange(lines + 200) / 90)[:, None] * np.cos(np.arange(width) / 70)[None]
        colour, infra = 20000 * film * dust * noise(0.02) * picture, 40000 * film * np.roll(dust, 3, 1) * noise(0.01)
        y = np.arange(lines)
        cls.infra = infra[np.clip(np.rint(100 + y - 61 - 0.0025 * y).astype(int), 0, None)].astype("<u2")
        cls.colour = np.repeat(colour[100:100 + lines, :, None], 3, 2).astype("<u2")

    def same(self, got, want):
        self.assertEqual((got.dtype, got.shape), (want.dtype, want.shape))
        self.assertEqual(got.tobytes(), want.tobytes())

    def test_the_means_of_a_box(self):
        for shape in ((700, 1500), (64, 90), (30, 41), (129, 1297), (1, 50)):
            v = self.rng.normal(size=shape).astype(np.float32)
            for along, across in ((41, 41), (13, 13), (5, 3)):
                with self.subTest(shape=shape, box=(along, across)):
                    self.same(infrared._mean(v, along, across), _box(_box(v, along, 0), across, 1))
                    self.same(infrared._mean(v > 0, along, across), _box(_box(v > 0, along, 0), across, 1))

    def test_the_specks_of_a_picture(self):
        for least, v in ((5, self.infra), (3, self.colour[:, :, 0])):
            self.same(infrared._pairs(v), pairs(v))
            self.same(infrared._specks(pairs(v), least), specks(pairs(v), least))
        self.same(infrared._specks(np.zeros((200, 300), np.float32), 5), np.zeros((200, 300), np.float32))

    def test_how_well_two_pictures_lie_on_each_other(self):
        a, b = specks(pairs(self.infra), 5), specks(pairs(self.colour[:, :, 0]), 3)
        for piece, reach in ((np.s_[:], (200, 6)), (np.s_[:400], (12, 6)), (np.s_[:, 75:351], (12, 6)), (np.s_[300:500, 75:452], (20, 30))):
            with self.subTest(piece=piece):
                self.same(infrared._alike(a[piece], b[piece], *reach), alike(a[piece], b[piece], *reach))

    def test_the_place_of_a_frame(self):
        got = infrared.dust_place(self.infra, self.colour, 24)
        self.assertIsNotNone(got)
        put = {"_pairs": pairs, "_specks": specks, "_alike": alike, "_mean": lambda v, m, n: _box(_box(v, m, 0), n, 1),
               "_on_threads": lambda work, items: [work(item) for item in items]}
        was = {name: getattr(infrared, name) for name in put}
        try:
            for name, work in put.items():
                setattr(infrared, name, work)
            want = infrared.dust_place(self.infra, self.colour, 24)
        finally:
            for name, work in was.items():
                setattr(infrared, name, work)
        self.assertEqual(repr(got), repr(want))

    def test_the_lines_of_an_infrared_pass(self):
        lines = self.rng.integers(0, 65536, (333, 200, 3)).astype("<u2")
        for backward in (False, True):
            for per in (1, 2):
                self.same(infrared.of_pass(lines, (12, 6, 0), per, backward), of_pass(lines, (12, 6, 0), per, backward))
        shifts = ((20.0, -3.3), (180.0, 1.7))
        self.same(infrared.moved_across(lines[:, :, 0], shifts), moved_across(lines[:, :, 0], shifts))

    def test_a_frame_in_its_preview(self):
        scale = frames.DPI // framescan.PREVIEW_DPI
        whole = np.cumsum(self.rng.normal(size=(500 * scale, 400)), axis=0)
        whole = (30000 + 9000 * whole / np.abs(whole).max())[:, :, None].repeat(3, 2)
        preview = whole.reshape(500, scale, 400, 3).mean(1).astype("<u2")
        for at, late in ((1200, 0), (1207, 114), (1200, -83), (1190, 700), (0, -30)):
            part = whole[max(0, at - late):at - late + 3000].astype("<u2")
            with self.subTest(at=at, late=late):
                self.assertEqual(joins.late_by_preview(part, preview, at), late_by_preview(part, preview, at))
        self.assertEqual(joins.late_by_preview(whole[1200 + 83:4200].astype("<u2"), preview, 1200), -83)

    def test_one_thread_gives_the_same(self):
        want, was = infrared.dust_place(self.infra, self.colour, 24), threads.WORKERS
        try:
            threads.WORKERS = 1
            self.assertEqual(repr(infrared.dust_place(self.infra, self.colour, 24)), repr(want))
        finally:
            threads.WORKERS = was


if __name__ == "__main__":
    unittest.main()
