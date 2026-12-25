"""Where the model of the repair runs (dust.session_of, dust.lama) and the lean model (tools/lean_lama.py). Local addition."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))

import dust  # noqa: E402


class Session:
    def __init__(self, on, fails=None):
        self.on, self.fails, self.asked = on, fails, 0

    def get_providers(self):
        return [self.on]

    def run(self, _, asked):
        self.asked += 1
        if self.fails == "raises":
            raise RuntimeError("device removed")
        out = np.full((1, 3, 512, 512), 51.0, np.float32)
        return [out * np.nan if self.fails == "nan" else out]


class Where(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        model = Path(self.t.name) / "lama_fp32.onnx"
        model.write_bytes(b"x")
        for p in (mock.patch.object(dust, "MODEL", model), mock.patch.object(dust, "_lama", None)):
            p.start()
            self.addCleanup(p.stop)

    def runtime(self, dml=True, start=None):
        made = []

        def session(path, options=None, providers=()):
            first = providers[0] if isinstance(providers[0], str) else providers[0][0]
            if first == start:
                raise RuntimeError("no such device")
            made.append((Path(path).name, first))
            return Session(first)
        return mock.Mock(InferenceSession=session, get_available_providers=lambda: (["DmlExecutionProvider"] if dml else []) + ["CPUExecutionProvider"]), made

    def lean(self):
        dust.MODEL.with_name("lama_lean.onnx").write_bytes(b"y")

    def test_the_graphics_only_with_the_lean_model_and_the_right_runtime(self):
        o, made = self.runtime()
        dust.session_of(o, dust.model_file())
        self.lean()
        dust.session_of(o, dust.model_file())
        dust.session_of(self.runtime(dml=False)[0], dust.model_file())
        with mock.patch.dict(os.environ, {"OPTISCAN_REPAIR": "cpu"}):
            dust.session_of(o, dust.model_file())
        self.assertEqual(made, [("lama_fp32.onnx", "CPUExecutionProvider"), ("lama_lean.onnx", "DmlExecutionProvider"), ("lama_lean.onnx", "CPUExecutionProvider")])

    def test_graphics_that_do_not_start_leave_it_to_the_processor(self):
        self.lean()
        o, made = self.runtime(start="DmlExecutionProvider")
        self.assertEqual(dust.session_of(o, dust.model_file()).get_providers(), ["CPUExecutionProvider"])

    def test_graphics_that_give_up_on_the_way_are_left_for_good(self):
        self.lean()
        for fails in ("raises", "nan"):
            o, made = self.runtime()
            dust._lama = bad = Session("DmlExecutionProvider", fails)
            fill = dust.lama()
            with mock.patch.dict(sys.modules, {"onnxruntime": o}):
                for _ in range(2):
                    got = fill(np.zeros((512, 512, 3), np.float32), np.ones((512, 512), bool))
                    self.assertAlmostEqual(float(got.mean()), 0.2, 5)
            self.assertEqual((bad.asked, made), (1, [("lama_lean.onnx", "CPUExecutionProvider")]))


@unittest.skipUnless((ROOT / "local/models/lama_lean.onnx").exists() and (ROOT / "local/models/lama_fp32.onnx").exists(), "no models here")
class Same(unittest.TestCase):
    def test_the_lean_model_says_what_the_model_says(self):
        try:
            import onnxruntime
        except ImportError:
            self.skipTest("no onnxruntime")
        rng = np.random.default_rng(1)
        x = {"image": rng.random((1, 3, 512, 512), np.float32), "mask": (rng.random((1, 1, 512, 512)) > 0.97).astype(np.float32)}
        a, b = (onnxruntime.InferenceSession(str(ROOT / "local/models" / n), providers=["CPUExecutionProvider"]).run(None, x)[0] for n in ("lama_fp32.onnx", "lama_lean.onnx"))
        self.assertLess(np.abs(a - b).max(), 0.05)  # of 255


if __name__ == "__main__":
    unittest.main()
