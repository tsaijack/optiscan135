"""The marks and the dial of the Tone cells (app/static/tonemarks.js), run with node. Local addition (Film-scanner), not upstream."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

try:
    from optiscan.picture import chain
except ImportError:
    chain = None

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


@unittest.skipUnless(chain and shutil.which("node"), "needs numpy and node")
class ToneMarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        secs = [{"angle": a, "name": n, "cmy": list(c), "brightness": b, "contrast": k} for a, n, c, b, k in chain.TONE_SECTORS]
        code = f"""
import {{ dial, mark, place, stands }} from {json.dumps((STATIC / "tonemarks.js").as_uri())};
import {{ cellAt, clean, geometry, sectorSettings }} from {json.dumps((STATIC / "ring.js").as_uri())};
const secs = {json.dumps(secs)}, s = clean({{}}), out = {{ marks: secs.map((c) => mark(c).svg), dial: dial(secs) }};
out.tiny = secs.map((c, k) => place({{ tiles: false, sc: [20, 15], hw: 12, hh: 9 }}, c, k, 48, 20));
out.now = stands(s, "all");
out.steps = secs.map((c) => stands(sectorSettings(s, c, 10), "all"));
out.shadows = stands(sectorSettings(s, secs[2], 10, "shadows"), "shadows");
out.far = Math.hypot(...stands(clean({{ brightness: 60, contrast: 3 }}), "all"));
out.cells = [];
for (const [w, h] of [[1700, 1133], [1133, 1700]]) for (const look of ["large", "tiles", "ring"]) {{
  const g = geometry(1100, 760, w, h, true, 8, [0.5, 0.5, 0.66], "whole", look);
  out.cells.push(secs.map((c, k) => {{ const m = mark(c).width + 8, [x, y] = place(g, c, k, m, 20); return cellAt(g, x + m / 2, y + 10); }}));
}}
console.log(JSON.stringify(out));"""
        done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        cls.got = json.loads(done.stdout)

    def test_every_sector_shows_what_it_does_and_no_two_the_same(self):
        for (_, name, _, brightness, contrast), svg in zip(chain.TONE_SECTORS, self.got["marks"]):
            self.assertEqual(("rays" in svg, "moon" in svg), (brightness > 0, brightness < 0), name)
            self.assertEqual("half" in svg, contrast != 0, name)
            self.assertEqual("V3" in svg, contrast > 0, name)  # the upright of the plus
        self.assertEqual(len(set(self.got["marks"])), 8)

    def test_the_dial_has_eight_sectors_and_a_sign_at_each_end_of_the_contrast(self):
        paths = re.findall(r"<path[^>]*>", self.got["dial"])
        self.assertEqual(sum('class="sector"' in p for p in paths), 8)
        self.assertEqual(['V' in p for p in paths if 'class="sign"' in p], [True, False])  # + to the right, - to the left
        page = (STATIC / "main.js").read_text(encoding="utf-8")
        self.assertIn('querySelectorAll("path.sector")', page)  # what lights up is found by its class
        self.assertEqual(page.count('<path class="sector"'), 1)  # the wheel of the colours has it too

    def test_in_a_very_small_window_no_mark_of_the_ring_goes_to_the_other_side(self):
        for (angle, name, *_), (x, y) in zip(chain.TONE_SECTORS, self.got["tiny"]):
            self.assertEqual([round(x + 24, 3), round(y + 10, 3)], [20, 15], name)  # the middle, not beyond it

    def test_a_mark_lies_on_its_own_cell_in_every_layout(self):
        for cells in self.got["cells"]:
            self.assertEqual(cells, list(range(8)))

    def test_the_dot_goes_the_way_of_the_sector_that_was_chosen(self):
        self.assertEqual([round(v, 6) for v in self.got["now"]], [0, 0])
        for (angle, name, _, brightness, contrast), (x, y) in zip(chain.TONE_SECTORS, self.got["steps"]):
            self.assertAlmostEqual(x, contrast * 46 / 6, 3, name)
            self.assertAlmostEqual(y, -brightness * 46 / 6, 3, name)
        self.assertAlmostEqual(self.got["shadows"][1], -46 / 6, 3)
        self.assertLessEqual(self.got["far"], 46.001)


if __name__ == "__main__":
    unittest.main()
