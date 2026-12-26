"""The colour noise taken out of a colour negative (optiscan/picture/chroma.py) and which scans have it (app/colournoise.py).
Local addition (Film-scanner), not upstream."""

import io
import json
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import test_several_strips as several  # it sets the path to app/
import clearing
import colournoise
import dust
import rollfolder
import rollstart
import server
import sheets
from optiscan import samepicture
from optiscan.picture import chain, chroma, colour, develop

A, B = several.OLD, several.NEW
FILM = ({"cast": {"red": [0.01, 0.03, 0.0], "blue": [-0.02, 0.05, 0.0], "from": 0.0, "to": 1.0}}, {"shift": -1.0, "slope": 1.4})  # the numbers of a roll and of a frame of the Natural develop


def words(lab_like, seed=1, noise=0.0):
    """sRGB 0..1 (H, W, 3) with noise that differs from colour to colour, as 16 bit."""
    out = np.asarray(lab_like, dtype=np.float64)
    if noise:
        out = out + np.random.default_rng(seed).normal(0, noise, out.shape)
    return np.round(np.clip(out, 0, 1) * 65535).astype("<u2")


def lab(w, space=None):
    """(L*, a*, b*) of 16-bit words, reckoned here in full."""
    v = w / 65535.0
    lin = v**colour.PROPHOTO_GAMMA if space == "prophoto" else np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
    t = lin @ chroma._matrix(space).astype(np.float64).T
    f = np.where(t > 216 / 24389, np.cbrt(t), t * 841 / 108 + 4 / 29)
    return 116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])


def trembles(w):
    _, a, b = lab(w)
    return float(np.hypot(a.std(), b.std()))


class Maths(unittest.TestCase):
    grey = np.full((150, 200, 3), (0.55, 0.45, 0.4))

    def test_at_0_the_very_picture_is_given_back(self):
        w = words(self.grey, noise=0.05)
        before = w.copy()
        self.assertIs(chroma.smooth(w, 0, 3600), w)
        self.assertTrue(np.array_equal(w, before))
        d = np.random.default_rng(2).random((40, 40, 3), np.float32)
        self.assertIs(chroma.density(d, 0, 1200, 1.0, 0.0, 1.0, 0.4), d)

    def test_even_places_lose_more_than_half_and_no_lightness_changes(self):
        for space in (None, "prophoto"):
            before = words(self.grey, noise=0.05)
            after = chroma.smooth(before.copy(), 60, 3600, space)
            self.assertLess(np.abs(lab(after, space)[0] - lab(before, space)[0]).max(), 0.01)
            self.assertLess(trembles(after), 0.4 * trembles(before))
        more, less = (trembles(chroma.smooth(words(self.grey, noise=0.05), v, 3600)) for v in (100, 25))
        self.assertLess(more, less)

    def test_the_border_of_two_colours_and_a_small_coloured_thing_stay(self):
        picture = np.full((120, 160, 3), (0.5, 0.5, 0.5))
        picture[:, 80:] = (0.75, 0.2, 0.15)
        y, x = np.mgrid[:120, :160]
        dot = np.hypot(y - 60, x - 40) <= 3  # 7 pixels wide: 0.05 mm on the film
        picture[dot] = (0.75, 0.2, 0.15)
        before = words(picture, noise=0.02)
        after = chroma.smooth(before.copy(), 60, 3600)
        a0, a1 = lab(before)[1], lab(after)[1]
        self.assertGreater(a1[:, 80].mean(), 0.9 * a0[:, 80].mean())  # the first column of the red
        self.assertLess(abs(a1[:, 79].mean() - a0[:, 79].mean()), 0.1 * a0[:, 80].mean())  # and the last of the grey
        self.assertGreater(a1[dot].mean(), 0.8 * a0[dot].mean())

    def test_blocks_leave_no_seam_and_a_turned_frame_is_the_same_frame(self):
        picture = np.random.default_rng(3).random((2 * chroma.BLOCK + 60, 2 * chroma.BLOCK + 90, 3)) * 0.5 + 0.2
        whole = chroma.smooth(words(picture), 60, 3600)
        m = chroma.margin(chroma.radius(60, 3600))
        for top, left in ((chroma.BLOCK - 40, 2 * chroma.BLOCK - 50), (100, 100)):
            part = chroma.smooth(words(picture)[top - m : top + 80 + m, left - m : left + 80 + m].copy(), 60, 3600)
            self.assertLessEqual(np.abs(part[m:-m, m:-m].astype(int) - whole[top : top + 80, left : left + 80]).max(), 2)
        turned = words(picture)
        chroma.smooth(np.rot90(turned, -1), 60, 3600)  # in place, as export_frame hands it over
        self.assertLessEqual(np.abs(turned.astype(int) - whole).max(), 2)

    def test_a_wide_radius_leaves_no_seam_either(self):
        """At 7200 dpi with the slider over 72 the radius is over 6: each way in, in blocks, against the whole in one piece."""
        rng = np.random.default_rng(5)
        picture = np.full((chroma.BLOCK + 90, 2 * chroma.BLOCK + 70, 3), (0.55, 0.45, 0.4))
        picture[200:300, 180:560] = (0.7, 0.35, 0.3)  # borders over the edges of the blocks
        picture = words(picture + rng.normal(0, 0.08, picture.shape))
        d = (picture / 65535.0).astype(np.float32)
        numbers = 1.0, 0.0, 1.0, 0.4
        for amount in (80, 100):
            r = chroma.radius(amount, 7200)
            self.assertGreater(r, 6)
            file, page = chroma.smooth(picture.copy(), amount, 7200), chroma.density(d, amount, 7200, *numbers)
            natural = chroma.film(2 * d, amount, 7200, *FILM)
            self.assertGreater(np.abs(natural - 2 * d).max(), 0.05)
            with mock.patch.object(chroma, "BLOCK", 4096):
                self.assertLessEqual(np.abs(chroma.smooth(picture.copy(), amount, 7200).astype(int) - file).max(), 2)
                self.assertLess(np.abs(chroma.density(d, amount, 7200, *numbers) - page).max(), 2 / 65535)
                self.assertLess(np.abs(chroma.film(2 * d, amount, 7200, *FILM) - natural).max(), 1e-4)
            m, top, left = chroma.margin(r), 101, 203  # and a crop that starts anywhere, as the page asks for one
            crop = np.s_[top - m : top + 90 + m, left - m : left + 90 + m]
            inner = np.s_[top : top + 90, left : left + 90]
            self.assertLessEqual(np.abs(chroma.smooth(picture[crop].copy(), amount, 7200)[m:-m, m:-m].astype(int) - file[inner]).max(), 2)
            self.assertLess(np.abs(chroma.density(d[crop], amount, 7200, *numbers)[m:-m, m:-m] - page[inner]).max(), 2 / 65535)
            self.assertLess(np.abs(chroma.film(2 * d[crop], amount, 7200, *FILM)[m:-m, m:-m] - natural[inner]).max(), 1e-4)

    def test_a_picture_one_pixel_high_or_wide(self):
        for shape in ((1, 300), (300, 1), (1, 1), (2, 2)):
            before = words(np.full((*shape, 3), (0.55, 0.45, 0.4)), noise=0.05)
            d = (before / 65535.0).astype(np.float32)
            for pitch in (3600, 7200):
                after = chroma.smooth(before.copy(), 100, pitch)
                page = chroma.density(d, 100, pitch, 1.0, 0.0, 1.0, 0.4)
                natural = chroma.film(2 * d, 100, pitch, *FILM)
                self.assertEqual((after.shape, page.shape, natural.shape), (before.shape, d.shape, d.shape))
                self.assertTrue(np.isfinite(natural).all())
                self.assertLess(np.abs(lab(after)[0] - lab(before)[0]).max(), 0.02)
                self.assertTrue(np.isfinite(page).all())
                if max(shape) > 2:
                    self.assertLess(trembles(after), 0.6 * trembles(before))

    def test_the_radius_goes_with_the_film_not_with_the_scan(self):
        self.assertAlmostEqual(chroma.radius(60, 3600), 2.5)
        self.assertAlmostEqual(chroma.radius(60, 7200), 5.0)
        self.assertEqual(chroma.radius(60, 300), 0)  # a preview: smaller than its pixels

    def test_colours_at_the_ends_stay_in_the_file(self):
        picture = np.zeros((90, 90, 3))
        picture[:, 30:] = (1, 1, 1)
        picture[:, 60:] = (0, 0, 1)
        before = words(picture)
        after = chroma.smooth(before.copy(), 100, 3600)
        self.assertLess(np.abs(lab(after)[0] - lab(before)[0]).max(), 0.02)
        self.assertTrue((after[:, 5] < 40).all() and (after[:, 45] > 65000).all())

    def test_the_density_for_the_page_shows_what_the_file_has(self):
        rng = np.random.default_rng(4)
        d = np.empty((180, 240, 3), np.float32)
        d[:] = np.linspace(0.45, 0.85, 240)[None, :, None] + np.array([0.02, 0.0, -0.03])
        d[60:120, 100:160] += np.array([0.10, -0.04, -0.06], np.float32)
        d += rng.normal(0, 0.02, d.shape).astype(np.float32)
        numbers = 1.0, 0.0, 1.0, 0.4
        for s in ({}, {"contrast": 1.4, "brightness": -10, "cmy": [0, 8, 4]}):
            shown = lambda v, s=s: words(chain.render(v, chain.clean(s), *numbers))  # noqa: E731
            plain, page = shown(d), shown(chroma.density(d, 60, 3600, *numbers))
            file = chroma.smooth(plain.copy(), 60, 3600)
            far = lambda p, q: float(np.sqrt(sum(np.square(x - y) for x, y in zip(lab(p), lab(q)))).mean())  # noqa: E731
            self.assertLess(far(page, file), 0.25 * far(plain, file))

    def test_only_a_colour_negative_has_it(self):
        s = chain.clean({"colour_noise": 60})
        self.assertEqual((s["colour_noise"], chain.mono(s)["colour_noise"], chain.slide(s)["colour_noise"]), (60, 0, 0))
        self.assertEqual((chain.clean(None)["colour_noise"], chain.clean({"colour_noise": 300})["colour_noise"]), (0, 100))


class Scans(several.Several):
    """A is a scan from before the slider, B a new one."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(chroma, "RADIUS", chroma.RADIUS * 12)  # the made-up pass has 300 dpi, where there is nothing to do
        p.start()
        self.addCleanup(p.stop)
        self.make(B)
        path = self.scans / B / "scan.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **colournoise.NEW}))
        self.open_strip(B)
        self.a, self.b = (server.Handler.desk.scans[self.scans.resolve() / name] for name in (A, B))
        for scan in (self.a, self.b):
            dust.marks_of(scan).fill = self.fill
            scan.kept.wait(20)
            scan.settled()

    def files(self, scan, *formats):
        """What an export of frame 1 writes: {format: the picture}."""
        out = {}
        for f in formats:
            said = scan.export([1], f)
            path = scan.dir / said[0]
            out[f] = np.asarray(Image.open(path)) if f == "jpeg" else path.read_bytes()
        return out

    def test_an_old_scan_keeps_its_look_and_a_new_one_starts_with_the_default(self):
        self.assertEqual((self.a.settings(1)["colour_noise"], self.b.settings(1)["colour_noise"]), (0, 30))
        self.a.edits["1"] = {"brightness": 5.0}  # as an edit.json of before has it
        self.assertEqual(self.a.settings(1)["colour_noise"], 0)
        self.b.edits["1"] = {"cmy": [0, 5, 0]}  # as a start of a roll writes it (rollstart._set)
        self.assertEqual(self.b.settings(1)["colour_noise"], 30)
        self.assertEqual([s.info()["defaults"]["colour_noise"] for s in (self.a, self.b)], [0, 30])
        self.b.film = "bw"
        self.assertEqual(self.b.quiet_of(1), 0)

    def test_a_scan_that_says_60_keeps_it(self):
        """The default was 60 for a day."""
        path = self.b.dir / "scan.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "colour_noise": 60.0}))
        self.assertEqual((colournoise.came(self.b.dir), colournoise.scanned(self.b.dir)), (60, {"colour_noise": 60}))

    def test_what_was_kept_of_an_old_frame_is_still_right(self):
        """No key that something is kept under knows of the slider."""
        plain = self.a.look(self.a.settings(1))
        for of in (lambda s: self.a.frame_key(1, s), lambda s: sheets.key_of(self.a, 1)):
            before = of(plain)
            self.a.edits["1"] = {**plain, "colour_noise": 80.0}
            self.assertEqual(of({**plain, "colour_noise": 80.0}), before)
            self.a.edits.pop("1")
        self.assertNotIn("colour_noise", json.dumps(rollstart._looks({"colour_noise": 80})))
        self.assertNotEqual(rollfolder.key(self.a, 1, {**plain, "colour_noise": 80.0}), rollfolder.key(self.a, 1, plain))  # another file
        self.assertEqual(rollfolder.key(self.a, 1, {k: v for k, v in plain.items() if k != "colour_noise"}), rollfolder.key(self.a, 1, plain))
        self.assertEqual(develop.code(), samepicture.SAME["1d07d11bd9cd"])  # the stamp of upstream's 0.3.1 in the fork

    def test_a_frame_only_turned_is_not_edited(self):
        for scan in (self.a, self.b):
            scan.put_settings(1, {**scan.settings(1), "rotation": 90})
            (scan.dir / "turns.json").write_text('{"1": "auto"}')
            self.assertFalse(clearing.edited(scan.dir), scan.dir.name)
            self.assertFalse(rollstart.corrected(scan.edits["1"]))
            scan.put_settings(1, {**scan.settings(1), "colour_noise": 60})
            self.assertTrue(clearing.edited(scan.dir))

    def test_the_export_at_0_is_that_of_before_and_with_it_the_frame_is_done_last(self):
        scan = self.b
        with mock.patch.object(chroma, "smooth", side_effect=AssertionError("nothing to smooth")):
            scan.put_settings(1, {**scan.settings(1), "colour_noise": 0})
            none = self.files(scan, "tiff", "jpeg", "dng")
            old = self.files(self.a, "tiff", "jpeg")
        self.assertEqual(none["tiff"], old["tiff"])
        self.assertTrue(np.array_equal(none["jpeg"], old["jpeg"]))
        s = {**scan.settings(1), "colour_noise": 60}
        scan.put_settings(1, s)
        done = self.files(scan, "tiff", "jpeg", "dng")
        w = scan.with_pass(lambda _, data: develop.developed(data, scan.windows[0], scan.dpi, scan.mirror, scan.gains, scan.numbers_of(1), 1, s))
        said = develop.to_8bit(chroma.smooth(w.copy(), 60, develop.pitch_dpi(scan.dpi, scan.width)))
        self.assertGreater(np.abs(said.astype(int) - develop.to_8bit(w)).max(), 2)
        with io.BytesIO() as f:
            Image.fromarray(said).save(f, "JPEG", quality=95, subsampling=0)
            self.assertLess(np.abs(np.asarray(Image.open(f)).astype(int) - done["jpeg"]).mean(), 0.2)
        pixels = lambda dng: dng[-w.nbytes:]  # noqa: E731  (the samples come last)
        self.assertEqual(pixels(done["dng"]), pixels(none["dng"]))

    def test_the_repair_is_made_of_the_frame_before_it_and_stays_when_the_slider_moves(self):
        self.mark(B)
        marks = dust.marks_of(self.b)
        self.files(self.b, "tiff")
        patch = marks.kept_patch(1, self.b.look(self.b.settings(1)))
        self.assertIsNotNone(patch)
        self.b.put_settings(1, {**self.b.settings(1), "colour_noise": 20})
        with mock.patch.object(marks, "fill", side_effect=AssertionError("repaired again")):
            self.files(self.b, "tiff", "jpeg")
        self.assertEqual(self.b.export_dust, {"repaired": [1], "unrepaired": []})
        order = []
        with mock.patch.object(chroma, "smooth", side_effect=lambda *a: order.append("noise")):
            self.b._last(lambda words: order.append("dust"), self.b.settings(1), "srgb", 3600)(None)
        self.assertEqual(order, ["dust", "noise"])

    def test_the_page_asks_for_the_density_with_a_place_of_the_slider(self):
        get = lambda more, scan=B: self.ask("GET", f"/api/frame/1/density?scan={scan}&{more}")[1]  # noqa: E731
        self.assertEqual(get("level=0&noise=0"), get("level=0", A))
        self.assertEqual(get("level=0"), get("level=0&noise=30"))
        self.assertNotEqual(get("level=0"), get("level=0&noise=0"))
        self.assertEqual(get("level=2&noise=60"), get("level=2&noise=0"))
        rect = "crop=0.4,0.4,0.6,0.6"
        self.assertEqual(get(f"{rect}&noise=0"), get(rect, A))
        near, plain, d = (np.frombuffer(v, "<u2").astype(int) for v in (get(f"{rect}&noise=60"), get(f"{rect}&noise=0"), get("crop=0.39,0.38,0.63,0.61&noise=60")))
        self.assertEqual(near.shape, plain.shape)
        self.assertGreater(np.abs(near - plain).max(), 50)

    def test_a_frame_scanned_anew_into_an_old_scan_comes_as_its_neighbours(self):
        self.assertEqual((colournoise.scanned(None), colournoise.scanned(self.a.dir), colournoise.scanned(self.b.dir)), (colournoise.NEW, {}, colournoise.NEW))
        (self.a.dir / "scan.json").write_text('{"colour_noise": "much"}')
        self.assertEqual(colournoise.came(self.a.dir), 0)

    def test_the_station_writes_it_into_a_new_scan(self):
        self.ask("POST", "/api/scanner/new-strip", {})
        for step, body in (("connect", None), ("start", None), ("load", None), ("scan", {"dpi": 300, "exposure": 1, "mirror": False})):
            s = self.scanner_does(step, body)
        self.open_strip(Path(s["last_scan"]).name)
        self.assertEqual(self.ask("GET", "/api/frame/1/settings?scan=" + Path(s["last_scan"]).name)[1]["colour_noise"], 30)


if __name__ == "__main__":
    unittest.main()
