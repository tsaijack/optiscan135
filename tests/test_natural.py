"""The Natural develop (optiscan/picture/natural.py): what is measured of a roll and of a frame, and the steps of one pixel. On film made
here, of which the greys are known. Local addition (Film-scanner, 2026-12-26), not upstream."""

import json
import unittest
from unittest import mock

import numpy as np

from optiscan.picture import chain, colour, develop, natural

BASE = np.array([34000.0, 16000.0, 9000.0])
OLD = (1.03, 0.0, 0.48, 0.0)  # the greys of a faded film of 1985: red and blue densities for one of green


def film(g, line=develop.AUTO_LINE):
    """Samples of places whose three densities in green's measure are `g`: natural.on_line backwards."""
    a, b, c, e = line
    red, blue = a * g[..., 0], c * g[..., 2]
    for _ in range(40):
        red = a * g[..., 0] + b * (1 - np.exp(-red / natural._FADE))
        blue = c * g[..., 2] + e * (1 - np.exp(-blue / natural._FADE))
    return (BASE * 10.0 ** -np.stack([red, g[..., 1], blue], axis=-1)).astype(np.float32)


def scene(seed=0, low=0.0, high=0.9, tint=(0.0, 0.0), colours=0.06, size=(288, 432)):
    """Green's measure of a frame: patches from `low` to `high`, a corner of clear film, about grey but for `colours`, red and blue `tint` denser."""
    r = np.random.default_rng(seed)
    n = 12
    tone = r.uniform(low, high, (n, n * 3 // 2, 1))
    tone[0, :3] = low
    off = np.concatenate([r.normal(0, colours, tone.shape), np.zeros(tone.shape), r.normal(0, colours, tone.shape)], axis=2)
    off = off + np.array([tint[0], 0.0, tint[1]])
    k = size[0] // n
    g = np.repeat(np.repeat(tone + off * np.minimum(tone / 0.2, 1.0), k, axis=0), k, axis=1)
    return g + r.normal(0, 0.004, g.shape)


def grey(level):
    return np.full((4, 4, 3), level)


def shown(picture, roll, frame, settings=None):
    return colour.to_srgb(natural.render(picture, roll, frame, settings))


def tint_of(v):
    """How far red and blue lie over green in a picture."""
    m = v.reshape(-1, 3).mean(axis=0)
    return m[0] - m[1], m[2] - m[1]


class Roll(unittest.TestCase):
    def test_numbers_go_through_json(self):
        roll = natural.measure_roll([film(scene(i)) for i in range(3)])
        self.assertEqual(json.loads(json.dumps(roll)), roll)
        np.testing.assert_allclose(roll["base"], BASE, rtol=0.05)
        self.assertEqual(roll["left_out"], [])

    def test_a_film_as_it_should_be_keeps_its_line_and_its_greys(self):
        roll = natural.measure_roll([film(scene(i)) for i in range(4)])
        self.assertEqual(roll["line"], list(develop.AUTO_LINE))
        for a in roll["anchors"]:
            self.assertLess(abs(a["red"]) + abs(a["blue"]), 0.03)

    def test_a_faded_film_comes_out_grey(self):
        pics = [film(scene(i, 0.05, 1.05), OLD) for i in range(4)]
        roll = natural.measure_roll(pics)
        frame = natural.measure_frame(pics[0], roll)
        for level in (0.3, 0.6, 0.9):
            red, blue = tint_of(shown(film(grey(level), OLD), roll, frame))
            self.assertLess(max(abs(red), abs(blue)), 0.06, level)

    def test_a_cast_is_taken_off_by_the_strength(self):
        pics = [film(scene(i, tint=(0.05, 0.05))) for i in range(4)]  # magenta: neither a warm light nor a sky
        roll = natural.measure_roll(pics)
        frame = natural.measure_frame(pics[0], roll)
        there = film(grey(0.45) + np.array([0.05, 0.0, 0.05]))
        off = [sum(tint_of(shown(there, roll, frame, {"auto_neutral": 100 * s}))) for s in (0.0, 0.5, 1.0)]
        self.assertGreater(off[0], off[1])
        self.assertGreater(off[1], off[2])
        self.assertLess(abs(off[2]), 0.35 * off[0])

    def test_a_sunset_keeps_most_of_its_warmth(self):
        pics = [film(scene(i, tint=(0.10, -0.16))) for i in range(4)]
        roll = natural.measure_roll(pics)
        frame = natural.measure_frame(pics[0], roll)
        there = film(grey(0.45) + np.array([0.10, 0.0, -0.16]))
        full, half = (tint_of(shown(there, roll, frame, {"auto_neutral": 100 * s})) for s in (0.0, natural.AUTO_NEUTRAL))
        self.assertGreater(half[0] - half[1], 0.6 * (full[0] - full[1]))

    def test_a_frame_of_another_colour_is_left_out(self):
        pics = [film(scene(i)) for i in range(5)] + [film(scene(9, tint=(0.5, 0.5)))]
        roll = natural.measure_roll(pics)
        self.assertEqual(roll["left_out"], [5])
        self.assertEqual(natural.measure_roll([pics[0], film(scene(9, tint=(0.9, 0.9)))])["left_out"], [])  # of two, neither is the odd one

    def test_the_axis_never_turns_back(self):
        u = np.linspace(-0.2, 2.0, 400)
        for seed in range(30):
            r = np.random.default_rng(seed)
            x = np.array([0.1, 0.45, 0.8])
            q = natural._parabola(x, r.uniform(-natural.CAST_LIMIT, natural.CAST_LIMIT, 3), 0.02, 0.9)
            g = np.stack([u] * 3, axis=-1)
            out = natural.neutral(g, {"red": q, "blue": q, "from": 0.02, "to": 0.9}, 1.0)
            self.assertGreater(np.diff(out[:, 0]).min(), 0)

    def test_lights_without_grey_take_the_axis_of_the_mids(self):
        pics = []
        for i in range(4):  # greys from 0.3 to 0.9 with blue 0.08 off, a third of the frame strongly coloured and far denser
            g = scene(i, 0.3, 0.9, tint=(0.0, 0.08), colours=0.01)
            r = np.random.default_rng(i)
            def patches(v):
                return np.repeat(np.repeat(v, 24, axis=0), 24, axis=1)
            tone, there = patches(r.uniform(1.8, 2.0, (12, 18, 1))), patches(r.random((12, 18, 1)) < 0.33)  # in patches: whole columns so dense pass for the holder
            pics.append(film(np.where(there, tone + np.array([-0.6, 0.0, 0.6]), g)))
        roll = natural.measure_roll(pics, BASE)
        self.assertLess(roll["anchors"][2]["sure"], natural.TRUST)
        def off(u):
            return u - natural.neutral(np.full((1, 3), u), roll["cast"], 1.0)[0, 2]
        self.assertGreater(off(0.7), 0.04)
        for u in (1.0, 1.4, 1.9):
            self.assertAlmostEqual(off(u), off(0.85), delta=0.02)

    def test_a_tone_without_any_grey_and_a_roll_without_any(self):
        g = np.concatenate([np.repeat(np.random.default_rng(0).uniform(0.3, 0.9, (4000, 1)), 3, axis=1) + np.array([0.0, 0.0, 0.08]),
                            np.random.default_rng(1).uniform(1.8, 2.0, (2000, 1)) + np.array([[2.0, 0.0, -2.0]])])  # weight 0 there
        cast, _ = natural._cast([g])
        u = np.linspace(0.3, 2.0, 50)
        out = natural.neutral(np.stack([u] * 3, axis=-1), cast, 1.0)
        self.assertGreater((u - out[:, 2]).min(), 0.03)
        self.assertLessEqual(cast["from"], cast["to"])
        cast, anchors = natural._cast([g[4000:] + np.linspace(0, 0.5, 2000)[:, None]])
        self.assertIsNone(cast)
        greens = [a["green"] for a in anchors]  # empty, and still at the place of their tones in the plot
        self.assertEqual(greens, sorted(greens))
        self.assertGreater(greens[0], 1.8)

    def test_one_sure_tone_alone_holds_the_axis_from_and_to_the_same(self):
        rng = np.random.default_rng(2)
        far = lambda lo, hi: rng.uniform(lo, hi, (2000, 1)) + np.array([[1.5, 0.0, -1.5]])  # noqa: E731
        greys = np.repeat(rng.uniform(0.95, 1.05, (2000, 1)), 3, axis=1) + np.array([0.05, 0.0, 0.0])
        cast, anchors = natural._cast([np.concatenate([far(0.0, 0.3), greys, far(1.7, 2.0)])])
        self.assertLessEqual(cast["from"], cast["to"])
        self.assertTrue(all(np.isfinite([a["green"] for a in anchors])))

    def test_odd_input(self):
        self.assertTrue(np.isfinite(natural._tones(np.array([[0.0, 1.0]]))).all())
        roll = natural.measure_roll([film(scene(0))])
        for size in ((1, 2), (2, 1), (1, 1)):
            self.assertTrue(np.isfinite(list(natural.measure_frame(film(np.random.default_rng(0).random((*size, 3))), roll).values())).all())
        with self.assertRaises(ValueError):
            natural.measure_frame(np.zeros((0, 10, 3), dtype=np.float32), roll)
        broken = {**roll, "base": [0.0, 16000.0, 9000.0]}
        p = film(scene(0))
        self.assertTrue(np.isfinite(shown(p, broken, natural.measure_frame(p, broken))).all())

    def test_no_tones_to_tell_from(self):
        roll = natural.measure_roll([film(scene(0, 0.1, 0.15))])
        self.assertIsNone(roll["cast"])
        self.assertTrue(np.isfinite(shown(film(grey(0.1)), roll, natural.measure_frame(film(scene(0, 0.1, 0.15)), roll))).all())
        with self.assertRaises(ValueError):
            natural.measure_roll([])


class Frame(unittest.TestCase):
    def setUp(self):
        self.pics = [film(scene(i)) for i in range(5)]
        self.roll = natural.measure_roll(self.pics)

    def test_the_holder_does_not_count(self):
        p = self.pics[0]
        there = np.zeros((p.shape[0] + 30, p.shape[1] + 20, 3), dtype=np.float32) + 3.0
        there[15:-15, 10:-10] = p
        a, b = natural.measure_frame(p, self.roll), natural.measure_frame(there, self.roll)
        self.assertAlmostEqual(a["shift"], b["shift"], delta=0.03)
        self.assertAlmostEqual(a["slope"], b["slope"], delta=0.05)

    def test_a_fogged_end_does_not_darken_the_frame(self):
        g = scene(1, 0.05, 0.6)
        a = natural.measure_frame(film(g), self.roll)
        g[:, -80:] = 1.3
        b = natural.measure_frame(film(g), self.roll)
        self.assertLess(abs(a["shift"] - b["shift"]), 0.12)

    def test_a_face_by_flash_is_not_burned_out(self):
        g = scene(6, 0.0, 0.3)  # a dark room ...
        r = np.random.default_rng(0)
        g[60:240, 100:300] = 0.75 + 0.03 * np.sin(np.arange(200) / 40)[None, :, None]  # ... and skin, smooth, over three tenths of it
        p = film(g + r.normal(0, 0.003, g.shape))
        def face():
            return shown(p, self.roll, natural.measure_frame(p, self.roll))[80:220, 120:280].mean()
        with mock.patch.object(natural, "BROAD_MOST", 0.0):
            free = face()
        self.assertLess(face(), free - 0.02)
        self.assertGreater(face(), 0.5)

    def test_a_thin_frame_does_not_change_the_roll_and_is_not_blown_up(self):
        thin = film(scene(8, 0.0, 0.2))
        with_it = natural.measure_roll(self.pics + [thin])
        self.assertAlmostEqual(with_it["slope"], self.roll["slope"], delta=0.1)
        self.assertLessEqual(natural.measure_frame(thin, with_it)["slope"], with_it["slope"] * natural.STEEPER[1] + 1e-9)

    def test_a_thin_roll_gets_its_contrast(self):
        pics = [film(scene(i, 0.0, 0.42)) for i in range(4)]
        roll = natural.measure_roll(pics)
        self.assertGreater(roll["slope"], 1.4 * self.roll["slope"])
        v = shown(pics[0], roll, natural.measure_frame(pics[0], roll))
        self.assertLess(np.percentile(v, 2), 0.2)
        self.assertGreater(np.percentile(v, 98), 0.8)

    def test_the_same_at_any_size(self):
        g = scene(3, size=(1152, 1728))
        a = natural.measure_frame(film(g), self.roll)
        b = natural.measure_frame(film(g[::4, ::4]), self.roll)
        self.assertAlmostEqual(a["shift"], b["shift"], delta=0.02)
        self.assertAlmostEqual(a["slope"], b["slope"], delta=0.03)


class Pixel(unittest.TestCase):
    def setUp(self):
        self.pics = [film(scene(i)) for i in range(3)]
        self.roll = natural.measure_roll(self.pics)
        self.frame = natural.measure_frame(self.pics[0], self.roll)

    def test_the_curve_is_smooth_and_never_flat(self):
        e = np.linspace(-1.2, 1.2, 241)
        p = natural.curve(e, natural.SLOPE)
        step = np.diff(p)
        self.assertTrue((step < 0).all())
        self.assertGreaterEqual(p.min(), natural.D_MIN)
        self.assertLessEqual(p.max(), natural.D_MAX)
        self.assertLess(np.abs(np.diff(step)).max(), 1.2e-3)

    def test_nothing_is_cut_off(self):
        v = shown(self.pics[0], self.roll, self.frame)
        self.assertLess((v.max(axis=-1) <= 3 / 255).mean(), 0.001)
        self.assertLess((v.min(axis=-1) >= 252 / 255).mean(), 0.001)

    def test_the_controls_go_their_way(self):
        there = film(grey(0.4))
        def of(**s):
            return shown(there, self.roll, self.frame, s).reshape(-1, 3).mean(axis=0)
        plain = of()
        self.assertGreater(of(brightness=10).mean(), plain.mean())
        for c in range(3):  # more of a filter takes its colour out: its channel gets lighter against the others
            pack = [0.0, 0.0, 0.0]
            pack[c] = 20.0
            d = of(cmy=pack) - plain
            self.assertEqual(int(np.argmax(d)), c)
        a, b = (np.ptp(shown(film(scene(4)), self.roll, self.frame, {"contrast": k}).mean(axis=-1)) for k in (1.4, 2.2))
        self.assertGreater(b, a)

    def test_a_click_does_the_same_on_every_film(self):
        there = film(grey(0.4))
        def lighter(slope, **s):
            frame = {"slope": slope, "shift": -0.4}
            a, b = (shown(there, {**self.roll, "cast": None}, frame, x)[0, 0] for x in (None, s))
            return b - a
        for s in ({"brightness": 5}, {"cmy": [5, 0, 0]}):
            of = [lighter(slope, **s) for slope in (0.85, 1.0, 1.5, 2.2, 2.75)]
            step = [d.mean() if "brightness" in s else d[0] - d[1] for d in of]
            self.assertLess(max(step) - min(step), 0.004)
            self.assertTrue(0.02 < step[1] < 0.035, step)  # Classic: 0.026 to 0.030

    def test_no_saturation_is_grey_and_oklab_keeps_grey(self):
        v = shown(self.pics[0], self.roll, self.frame, {"saturation": 0.0})
        self.assertLess(np.ptp(v, axis=-1).max(), 0.004)
        x = np.repeat(np.linspace(0.01, 1, 20)[:, None], 3, axis=1).astype(np.float32)
        np.testing.assert_allclose(natural.saturate(x, 1.7), x, atol=2e-4)

    def test_each_pixel_is_alone(self):
        p = self.pics[0]
        whole = natural.render(p, self.roll, self.frame)
        np.testing.assert_allclose(whole[40:60, 70:90], natural.render(p[40:60, 70:90], self.roll, self.frame), rtol=0, atol=1e-6)
        self.assertEqual(whole.dtype, np.float32)
        self.assertEqual(json.loads(json.dumps(self.frame)), self.frame)

    def test_empty_places_stay_finite(self):
        p = np.zeros((4, 4, 3), dtype=np.float32)
        self.assertTrue(np.isfinite(shown(p, self.roll, self.frame, {"saturation": 2.0, "contrast": 3.0, "brightness": 60})).all())


if __name__ == "__main__":
    unittest.main()
