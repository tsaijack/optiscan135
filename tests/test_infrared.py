"""Dust from an infrared pass (optiscan/picture/infrared.py), on synthetic film."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from optiscan.picture import infrared  # noqa: E402

H, W, BLOCK = 1200, 600, 300
SHIFT = (5, 1)  # ir[y + 5, x + 1] belongs to rgb[y, x]
SCRATCH = (620, 1000, 450)  # first line, line after the last, pixel


def make(seed=2):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W]
    base = 20000 * (1.2 + 0.4 * np.sin(yy / 90.0) * np.cos(xx / 70.0))
    tint = 1 + 0.05 * np.cos(xx[..., None] / 25.0 + np.array([0, 1, 2]))
    rgb = base[..., None] * np.array([1.0, 0.8, 0.5]) * tint
    rgb = rgb * rng.normal(1, 0.02, rgb.shape)
    rgb[:, 300:] *= 0.4  # a dark edge of the picture, rgb only (and through the crosstalk a little in ir)
    clear = 20000 * (1 + 0.2 * np.cos(np.arange(W) / 200.0))
    ir = clear * (rgb[..., 0] / 20000.0) ** 0.1 * rng.normal(1, 0.01, (H, W))
    specks = []
    for b in range(H // BLOCK):  # a dozen in every block, off the edge and the block borders
        while sum(1 for y, _ in specks if y // BLOCK == b) < 12:
            y, x = rng.integers(b * BLOCK + 30, (b + 1) * BLOCK - 30), rng.integers(20, 280) if rng.random() < 0.5 else rng.integers(330, 580)
            if all((y - y2) ** 2 + (x - x2) ** 2 > 400 for y2, x2 in specks) and abs(x - SCRATCH[2]) > 15:
                specks.append((y, x))
    dust = np.zeros((H, W), bool)
    for y, x in specks:
        dust |= (yy - y) ** 2 + (xx - x) ** 2 <= 9
    dust[SCRATCH[0]:SCRATCH[1], SCRATCH[2]] = True
    rgb[dust] *= 0.3
    ir[dust] *= 0.4
    ir = np.roll(ir, SHIFT, axis=(0, 1))
    return rgb, ir, specks, dust


class Infrared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rgb, cls.ir, cls.specks, cls.dust = make()
        cls.ir_a, cls.shifts = infrared.aligned(cls.ir, cls.rgb, block=BLOCK)
        cls.t = infrared.transmission(cls.ir_a, cls.rgb)
        cls.mask = infrared.dust_mask(cls.t)

    def test_clear_level_follows_the_light_across(self):
        level = infrared.clear_level(self.ir)
        self.assertEqual(level.shape, (W,))
        expect = 1 + 0.2 * np.cos(np.arange(W) / 200.0)
        self.assertLess(np.abs(level[5:280] / level[5:280].mean() - expect[5:280] / expect[5:280].mean()).max(), 0.15)

    def test_shift_found_in_every_block(self):
        self.assertTrue((self.shifts == SHIFT).all(), self.shifts)

    def test_a_block_without_dust_takes_its_neighbours_shift(self):
        rgb, ir = self.rgb.copy(), self.ir.copy()
        rgb[300:600] = rgb[300:600].mean()
        ir[300:600] = ir[300:600].mean()
        _, shifts = infrared.aligned(ir, rgb, block=BLOCK)
        self.assertTrue((shifts == SHIFT).all(), shifts)

    def test_specks_and_scratch_in_mask(self):
        for y, x in self.specks:
            self.assertEqual(self.mask[y, x], 255, (y, x))
        self.assertTrue((self.mask[SCRATCH[0] + 5:SCRATCH[1] - 5, SCRATCH[2]] == 255).all())

    def test_clean_picture_detail_is_not(self):
        self.assertEqual(self.mask[:, 280:320][~infrared._dilate(self.dust.astype(np.uint8), 5)[:, 280:320].astype(bool)].sum(), 0)
        near = infrared._dilate(self.dust.astype(np.uint8), 6).astype(bool)
        self.assertLess((self.mask[~near] > 0).mean(), 1e-3)

    def test_fit_does_not_learn_the_dust(self):
        self.assertLess(self.t[self.dust].mean(), 0.6)
        self.assertAlmostEqual(float(np.median(self.t[~self.dust])), 1.0, delta=0.03)

    def test_hysteresis_needs_a_sure_place(self):
        t = np.ones((20, 40))
        t[5, 5:15] = 0.95          # maybe only
        t[10, 5:15] = 0.95
        t[10, 5] = 0.5             # one sure pixel
        m = infrared.dust_mask(t, grow=0)
        self.assertEqual(m[10, 5], 255)
        self.assertTrue((m[10, 6:15] == 128).all())
        self.assertTrue((m[5] == 0).all())

    def test_the_holder_round_the_film_is_not_dust(self):
        ir = self.ir.copy()
        ir[:40] = ir[-40:] = 400        # the holder: about 2 % of the clear level
        ir[:, :30] = 400
        area = infrared.film_area(ir)
        self.assertFalse(area[:40].any() or area[-40:].any() or area[:, :30].any())
        self.assertGreater(area.mean(), 0.8)
        mask = infrared.dust_mask(infrared.transmission(ir, area=area))
        near = infrared._dilate(area.astype(np.uint8), 1).astype(bool)   # a place is grown by a pixel
        self.assertEqual(mask[~near].sum(), 0)
        inside = [(y + SHIFT[0], x + SHIFT[1]) for y, x in self.specks if area[y + SHIFT[0], x + SHIFT[1]]]
        self.assertGreater(len(inside), 30)
        for y, x in inside:             # the infrared alone, not laid on the colour: specks where it has them
            self.assertEqual(mask[y, x], 255, (y, x))

    def test_a_defect_wider_than_the_local_box_is_marked_all_over(self):
        # the plain mean of 31 pixels took the middle of anything wider for clean film: a strip of 60 x 200 had a
        # fifth of its pixels in the mask (code review of 2026-12-18)
        rng = np.random.default_rng(5)
        ir = 30000 * rng.normal(1, 0.008, (600, 500))
        ir[:30] = ir[-30:] = 600                      # the holder
        strip, disc = np.zeros(ir.shape, bool), np.zeros(ir.shape, bool)
        strip[150:350, 100:160] = True
        yy, xx = np.mgrid[0:600, 0:500]
        disc |= (yy - 420) ** 2 + (xx - 350) ** 2 <= 40 ** 2
        ir[strip | disc] *= 0.3
        ir[200:204, 400:404] *= 0.3                   # and a speck, as before
        area = infrared.film_area(ir)
        mask = infrared.dust_mask(infrared.transmission(ir, area=area)) > 0
        self.assertGreater(mask[strip].mean(), 0.999)
        self.assertGreater(mask[disc].mean(), 0.999)
        self.assertTrue(mask[200:204, 400:404].all())
        grown = infrared._dilate((strip | disc).astype(np.uint8), 2).astype(bool)
        grown[198:206, 398:406] = True
        self.assertEqual(mask[~grown].sum(), 0)       # and nothing beside them
        old = infrared.dust_mask(infrared.transmission(ir, area=area, wide=0)) > 0   # the plain mean: the rim only
        self.assertFalse(old[240:260, 125:135].any())
        self.assertLess(old[strip].mean(), 0.7)

    def test_a_defect_wider_than_the_wide_box_keeps_its_rim(self):
        ir = np.full((700, 700), 30000.0)
        ir[150:550, 150:550] *= 0.3                   # 400 pixels: no clean film within reach of its middle
        mask = infrared.dust_mask(infrared.transmission(ir)) > 0
        self.assertTrue(mask[150:550, 150:160].all() and mask[150:160, 150:550].all())
        self.assertFalse(mask[340:360, 340:360].any())  # known: the middle is left, as it was before

    def test_in_bands_the_mask_is_that_of_the_whole_picture(self):
        ir = self.ir_a.copy()
        ir[:40] = ir[-40:] = 400
        ir[500:700, 100:160] *= 0.3                   # a wide strip across the borders of the bands
        ir[90:99, 200:400] *= 0.5                     # and a hair along one
        channels = [self.rgb[..., c] for c in range(3)]
        for wide in (127, 0):
            whole = infrared.dust_mask(infrared.transmission(ir, self.rgb, area=infrared.film_area(ir), wide=wide))
            self.assertGreater((whole > 0).sum(), 5000)
            for band in (None, 8, 96, 400):
                np.testing.assert_array_equal(infrared.mask_in_bands(ir, channels, band=band, wide=wide), whole, str(band))
        whole = infrared.dust_mask(infrared.transmission(ir, area=infrared.film_area(ir)))
        np.testing.assert_array_equal(infrared.mask_in_bands(ir, band=96), whole)  # without the colour

    def test_dilate_in_blocks_of_lines(self):
        rng = np.random.default_rng(3)
        a = (rng.random((70, 40)) > 0.97).astype(np.uint8) * 255
        for n in (0, 1, 3):
            for block in (1, 2, 16, 512):
                np.testing.assert_array_equal(infrared._dilate_rows(a.copy(), n, block), infrared._dilate(a, n))

    def test_places(self):
        found = infrared.places(self.mask)
        for y, x in self.specks:
            self.assertTrue(any(abs(p["y"] - y) < 3 and abs(p["x"] - x) < 3 for p in found), (y, x))
        self.assertTrue(all(p["pixels"] >= 3 and p["r"] > 0 for p in found))
        self.assertEqual(infrared.places(np.zeros((9, 9), np.uint8)), [])


class Stored(unittest.TestCase):
    """The stored infrared picture: infrared.raw beside pass.raw, made from the lines of a Toggle pass."""

    SHIFT, LATE, PAIRS, WIDTH = (24, 12, 0), 1, 90, 40

    def toggle(self):
        rng = np.random.default_rng(5)
        picture = rng.integers(40000, 50000, (self.PAIRS, self.WIDTH)).astype("<u2")  # the infrared on the lines of the picture
        picture[30:33, 10:13] = 9000
        lines = np.zeros((2 * self.PAIRS, self.WIDTH, 3), "<u2")
        lines[1::2] = rng.integers(1000, 60000, (self.PAIRS, self.WIDTH, 3))
        for c, s in enumerate(self.SHIFT):  # the chip leaves the three rows where the sensor has them
            lines[2 * (s + self.LATE)::2, :, c] = picture[:self.PAIRS - s - self.LATE]
        return lines, picture

    def test_the_shift_is_that_of_the_frames(self):
        from optiscan import frames
        self.assertEqual(infrared.SHIFT, frames.SHIFT)

    def test_a_toggle_pass_gives_the_colour_lines_as_they_came_and_infrared_on_the_lines_of_the_picture(self):
        lines, picture = self.toggle()
        colour, infra = infrared.toggle_split(lines, self.SHIFT, self.LATE)
        np.testing.assert_array_equal(colour, lines[1::2])
        self.assertEqual((infra.shape, infra.dtype), ((self.PAIRS, self.WIDTH), np.dtype("<u2")))
        whole = self.PAIRS - max(self.SHIFT) - self.LATE  # below that every row has its line
        np.testing.assert_array_equal(infra[:whole], picture[:whole])
        self.assertTrue((infra[whole:] > 0).all())  # the end of the pass holds the last lines

    def test_written_in_blocks_it_is_the_same_and_opens_only_at_the_size_of_the_pass(self):
        import tempfile
        from pathlib import Path
        lines, _ = self.toggle()
        colour, infra = infrared.toggle_split(lines[:-1], self.SHIFT, self.LATE)  # an odd line at the end is dropped
        self.assertEqual(len(colour), self.PAIRS - 1)
        colour, infra = infrared.toggle_split(lines, self.SHIFT, self.LATE)
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(infrared.write_toggle(lines, t, self.SHIFT, self.LATE, block=7), self.PAIRS)
            self.assertEqual((Path(t) / "pass.raw").read_bytes(), colour.tobytes())
            np.testing.assert_array_equal(infrared.stored(t, self.WIDTH, self.PAIRS), infra)
            self.assertIsNone(infrared.stored(t, self.WIDTH, self.PAIRS + 1))
            self.assertIsNone(infrared.stored(Path(t) / "none", self.WIDTH, self.PAIRS))

    def test_a_toggle_pass_is_laid_across_by_the_holders_edges(self):
        x = np.arange(1024, dtype=np.float64)

        def line(left, right, film):
            return film * np.clip((x - left) / 2 + 0.5, 0, 1) * np.clip((right - x) / 2 + 0.5, 0, 1) + 300

        lines = np.empty((2400, 1024, 3), "<u2")                         # infrared and colour lines in turn
        lines[0::2], lines[1::2] = line(200.0, 800.0, 52000)[None, :, None], line(199.4, 801.6, 20000)[None, :, None]
        with tempfile.TemporaryDirectory() as t:
            infrared.write_toggle(lines, t, (0, 0, 0), 0)
            kept = json.loads((Path(t) / "infrared.json").read_text())["across"]
            self.assertAlmostEqual(kept[1][1], 1.6, delta=0.1)
            colour = np.memmap(Path(t) / "pass.raw", dtype="<u2", mode="r").reshape(-1, 1024, 3)
            after = infrared.across_shifts(infrared.stored(t, 1024, 1200), colour)
            self.assertLess(max(abs(after[0][1]), abs(after[1][1])), 0.1)
            self.assertIsNone(infrared.lay_across(Path(t) / "none", 1024))

    def test_the_mask_of_a_window_has_the_specks_of_the_window(self):
        rgb, ir, specks, dust = make()
        ir = np.roll(ir, (-SHIFT[0], -SHIFT[1]), axis=(0, 1))  # stored: already on the lines of the picture
        window = (300, 900, 100, 500)
        mask = infrared.window_mask(rgb.astype("<u2"), ir.astype("<u2"), window, shift=(0, 0, 0))
        self.assertEqual(mask.shape, (600, 400))
        inside = [(y, x) for y, x in specks if 300 <= y < 900 and 100 <= x < 500]
        self.assertGreater(len(inside), 5)
        for y, x in inside:
            self.assertTrue(mask[y - 300, x - 100], (y, x))
        self.assertLess((mask > 0).sum(), 3 * dust[300:900, 100:500].sum() + 200)


class Shapes(unittest.TestCase):
    """infrared.shapes: what a brush would paint over each defect."""

    @staticmethod
    def painted(shapes, size):
        from PIL import Image, ImageDraw
        picture = Image.new("L", (size[1], size[0]), 0)
        draw = ImageDraw.Draw(picture)
        for s in shapes:
            r, points = s["r"], [(x + 0.5, y + 0.5) for x, y in s["points"]]
            if len(points) > 1:
                draw.line(points, fill=255, width=round(2 * r))
            for x, y in points:
                draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
        return np.asarray(picture) > 0

    def test_a_speck_is_a_point_and_a_hair_a_line_along_it(self):
        mask = np.zeros((200, 300), np.uint8)
        mask[40:46, 50:56] = 255                      # a speck
        for i in range(120):                          # a hair, three pixels wide, slanting
            mask[100 + i // 3:103 + i // 3, 60 + i] = 255
        speck, hair = sorted(infrared.shapes(mask, pad=2.0), key=lambda s: s["pixels"])
        self.assertEqual(len(speck["points"]), 1)
        self.assertAlmostEqual(speck["points"][0][0], 52.5, delta=0.01)
        self.assertAlmostEqual(speck["points"][0][1], 42.5, delta=0.01)
        self.assertLess(speck["r"], 7.5)
        self.assertGreater(len(hair["points"]), 5)
        self.assertLess(hair["r"], 6)                 # half its width and the pad, not half its length
        self.assertFalse((mask > 0)[~self.painted([speck, hair], mask.shape)].any())

    def test_a_hair_that_folds_back_is_cut_into_lines(self):
        mask = np.zeros((300, 300), np.uint8)
        mask[50:250, 60:63] = 255
        mask[50:250, 160:163] = 255
        mask[248:251, 60:163] = 255                   # a U
        shapes = infrared.shapes(mask, pad=2.0)
        self.assertGreater(len(shapes), 1)
        painted = self.painted(shapes, mask.shape)
        self.assertFalse((mask > 0)[~painted].any())
        self.assertLess(painted.sum(), 8 * (mask > 0).sum())  # along the hair, not a disc over the whole U

    def test_a_scratch_along_the_film_stays_narrow_where_it_touches_something_wide(self):
        """As one line with a spur it became one brush of 135 pixels over the whole frame (issue 5, 2026-12-23)."""
        mask = np.zeros((4000, 700), np.uint8)
        mask[:, 400:406] = 255
        mask[3990:, 100:600] = 255                    # the end of the film, across the frame
        shapes = infrared.shapes(mask)
        self.assertLess(max(s["r"] for s in shapes), 20)
        self.assertGreater(((mask > 0) & self.painted(shapes, mask.shape)).sum() / (mask > 0).sum(), 0.99)

    def test_nothing_gives_nothing_and_small_places_are_left_out(self):
        mask = np.zeros((20, 20), np.uint8)
        self.assertEqual(infrared.shapes(mask), [])
        mask[5, 5] = 255
        self.assertEqual(infrared.shapes(mask, min_pixels=3), [])


class ByTheDust(unittest.TestCase):
    """The infrared laid on the colour by the dust in both, with no bar of a holder in sight (a panorama holder)."""

    @staticmethod
    def film(late=120, drift=0.0, dust=60, seed=5, lines=2400, width=512):
        """(infrared, colour as the scanner sends it with red 24 lines late) of one stretch of film."""
        rng = np.random.default_rng(seed)
        ys, xs = rng.integers(40, lines - 40, dust), rng.integers(20, width - 20, dust)
        yy, xx = np.mgrid[0:lines, 0:width]
        picture = 15000 * (1.3 + 0.5 * np.sin(yy / 40.0) * np.cos(xx / 30.0)) * np.where((xx // 90 + yy // 170) % 2, 1.0, 0.5)
        ir = np.full((lines, width), 45000.0)
        for y, x in zip(ys, xs):
            picture[y:y + 5, x:x + 5] *= 0.5
            at = int(round(y + late + drift * y))
            ir[max(0, at):max(0, at + 5), x:x + 5] *= 0.7
        ir[:, 200:206] *= 0.9                          # a scratch along the film tells nothing of the lines
        picture[:, 200:206] *= 0.6
        colour = np.zeros((lines, width, 3))
        for c, s in enumerate((24, 12, 0)):
            colour[s:, :, c] = picture[:lines - s]
        grain = lambda a: np.clip(a * rng.normal(1, 0.02, a.shape), 0, 65535).astype(np.uint16)  # noqa: E731
        return grain(ir), grain(colour)

    def test_found_with_the_drift_of_the_film(self):
        place = infrared.dust_place(*self.film(late=110, drift=0.005), red=24)
        for y in (200, 1200, 2200):
            self.assertAlmostEqual(place["late"][0] + place["late"][1] * y, 110 + 0.005 * y, delta=2)
        self.assertLess(max(abs(d) for _, d in place["shifts"]), 1.5)

    def test_another_frames_dust_and_clean_film_are_not_believed(self):
        ir, colour = self.film()
        self.assertIsNone(infrared.dust_place(self.film(seed=6)[0], colour, red=24))
        self.assertIsNone(infrared.dust_place(self.film(dust=0)[0], colour, red=24))
        self.assertIsNone(infrared.dust_place(ir[:900], colour[:900], red=24))  # too short to look 400 lines either way

    def test_the_editor_lays_every_frame_and_a_clean_one_as_its_neighbours(self):
        import joins

        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            for n, (late, dust) in enumerate(((118, 60), (126, 60), (122, 0)), 1):
                ir, colour = self.film(late=late, dust=dust, seed=n)
                ir.tofile(out / (joins.INFRARED_PART % n))
                colour.tofile(out / f"part-{n}.raw")
            late = joins.infrared_place(out, 3, 512)
            self.assertEqual((late[1], late[2]), (0, 0))   # their parts were rewritten on the lines of the picture
            self.assertAlmostEqual(late[3], 122, delta=2)
            again = infrared.dust_place(np.fromfile(out / (joins.INFRARED_PART % 1), "<u2").reshape(-1, 512), self.film(late=118, seed=1)[1], red=24)
            self.assertLess(abs(again["late"][0]), 2)
            said = json.loads((out / "infrared.json").read_text())["frames"]
            self.assertEqual(said["2"]["by"], "dust")

    def test_a_scratch_of_the_films_whole_length_is_not_the_level_of_clean_film(self):
        rng = np.random.default_rng(3)
        ir = 45000 * (1 + 0.15 * np.cos(np.arange(400) / 200.0)) * rng.normal(1, 0.008, (1500, 400))
        ir[:, 200:209] *= 0.91
        mask = infrared.mask_in_bands(ir.astype(np.uint16)) > 0
        self.assertGreater(mask[100:-100, 200:209].any(axis=1).mean(), 0.95)
        self.assertLess(mask[100:-100, 30:180].mean(), 0.001)


if __name__ == "__main__":
    unittest.main()
