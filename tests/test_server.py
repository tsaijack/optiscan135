"""HTTP layer of the editor (app/server.py): static files, the Host check, body limit, query errors, 500 answers, prefs."""

import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import server  # noqa: E402
server.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
server.BACKGROUND = False  # and without work done ahead in a thread


class FakeScan:
    ready = True
    density = {1: None}

    def thumb(self, n, size):
        return b""

    def level(self, n, level):
        raise RuntimeError("boom")


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (server.SCANS, server.Handler.scan)
        server.SCANS = Path(self.tmp.name)
        server.Handler.scan = None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.SCANS, server.Handler.scan = self.old
        self.tmp.cleanup()

    def ask(self, method, path, body=None, headers=None):
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request(method, path, body=body, headers=h)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def test_static_and_missing(self):
        status, data = self.ask("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", data.lower())
        self.assertEqual(self.ask("GET", "/nothing.js")[0], 404)
        self.assertEqual(self.ask("GET", "/../server.py")[0], 404)

    def test_foreign_host_refused(self):
        self.assertEqual(self.ask("GET", "/", headers={"Host": "example.com"})[0], 403)
        self.assertEqual(self.ask("GET", "/", headers={"Host": "127.0.0.1:1"})[0], 403)
        self.assertEqual(self.ask("GET", "/", headers={"Origin": "http://evil.example"})[0], 403)

    def test_body_limit(self):
        for length in (server.BODY_LIMIT + 1, -5):  # the claim is refused before any body is read
            status, data = self.ask("PUT", "/api/prefs", headers={"Content-Length": str(length)})
            self.assertEqual(status, 413)
            self.assertIn("error", json.loads(data))
        self.assertEqual(self.ask("PUT", "/api/prefs", body=b"[]")[0], 400)  # not an object

    def test_bad_query_is_400_with_a_message(self):
        server.Handler.scan = FakeScan()
        status, data = self.ask("GET", "/api/frame/1/density?level=abc")
        self.assertEqual(status, 400)
        self.assertIn("level", json.loads(data)["error"])
        status, data = self.ask("GET", "/api/frame/1/thumb.jpg?size=x")
        self.assertEqual((status, "size" in json.loads(data)["error"]), (400, True))

    def test_body_of_the_wrong_shape_is_400(self):
        # a list where an object is expected: .get() on it is an AttributeError, a bad request and not a fault
        status, data = self.ask("POST", "/api/film", body=b"[1]", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(data))

    def test_internal_error_is_500_json(self):
        server.Handler.scan = FakeScan()
        err = sys.stderr
        sys.stderr = open(self.tmp.name + "/err.txt", "w")  # the traceback is meant to be printed
        try:
            status, data = self.ask("GET", "/api/frame/1/density")
        finally:
            sys.stderr.close()
            sys.stderr = err
        self.assertEqual(status, 500)
        self.assertIn("boom", json.loads(data)["error"])

    def test_prefs_round_trip(self):
        self.assertEqual(json.loads(self.ask("GET", "/api/prefs")[1]), {})
        self.assertEqual(self.ask("PUT", "/api/prefs", body=json.dumps({"a": 1}).encode())[0], 200)
        self.assertEqual(json.loads(self.ask("GET", "/api/prefs")[1]), {"a": 1})

    def test_infrared_is_a_setting_of_the_135i_only(self):
        """"Infrared capture" and how it is taken: on and "toggle" by default for an OpticFilm 135i, never offered for
        a 135; kept with the other choices (editor.json) and read by scanner.infrared_choice."""
        import scanner
        scans = Path(self.tmp.name)
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i"), {"offered": True, "capture": True, "mode": "toggle", "dpi": 3600})
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135"), {"offered": False, "capture": False, "mode": "toggle", "dpi": 3600})
        self.assertFalse(scanner.infrared_choice(scans, "")["offered"])  # no scanner connected
        self.assertFalse(json.loads(self.ask("GET", "/api/infrared")[1])["offered"])  # no scanner, no scan open
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared": False, "infrared_mode": "separate"}).encode())
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i"), {"offered": True, "capture": False, "mode": "separate", "dpi": 3600})
        self.assertEqual(scanner.infrared_choice(scans), {"offered": True, "capture": False, "mode": "separate", "dpi": 3600})  # a stored scan with infrared
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared": True, "infrared_mode": "sideways"}).encode())
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i"), {"offered": True, "capture": True, "mode": "toggle", "dpi": 3600})
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared_mode": "separate", "infrared_dpi": 1800}).encode())
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i")["dpi"], 1800)
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared_dpi": 1200}).encode())   # not a resolution of the pass
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i")["dpi"], 3600)
        self.assertEqual(server.infrared_offer("OpticFilm 135", None)["offered"], False)
        self.assertEqual(server.infrared_offer("OpticFilm 135i", None)["offered"], True)

    def test_a_scan_with_an_infrared_picture_offers_the_setting_without_a_scanner(self):
        from types import SimpleNamespace
        folder = Path(self.tmp.name) / "scan"
        folder.mkdir()
        (folder / "pass.raw").write_bytes(bytes(4 * 8 * 6))
        scan = SimpleNamespace(dir=folder, width=8, pass_lines=lambda: 4)
        self.assertFalse(server.infrared_offer(None, scan)["offered"])
        (folder / "infrared.raw").write_bytes(bytes(4 * 8 * 2))
        self.assertTrue(server.infrared_offer(None, scan)["offered"])
        self.assertTrue(server.infrared_offer("OpticFilm 135", scan)["offered"])  # a 135 connected, a 135i scan open


if __name__ == "__main__":
    unittest.main()


def textured_pass(path: Path, seed: int = 3) -> None:
    """A 300 dpi pass: the holder dark, in each window of the holder a negative of three colours with some texture."""
    import numpy as np
    from optiscan import frames, session
    rng = np.random.default_rng(seed)
    w, tint = frames.WIDTH, np.array([1.0, 0.6, 0.35]) * np.array([1.0, 1.0 + 0.3 * (seed % 2), 1.0])
    data = np.full((session.pass_lines(300), w, 3), 600, "<u2")
    y0, y1 = frames.ACROSS
    for a, b in frames._windows(300):
        base = rng.uniform(3000, 40000, (b - a, y1 - y0))
        data[a:b, y0:y1] = np.minimum(base[..., None] * tint, 65535).astype("<u2")
    path.write_bytes(data.tobytes())


class StripNumbers(unittest.TestCase):
    """A scan of a preview's frames is developed by the numbers the preview itself shows, measured the same way at any
    resolution; the table's positive follows the numbers."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.preview, self.frames = root / "preview", root / "frames"
        for d in (self.preview, self.frames):
            d.mkdir()
        textured_pass(self.preview / "pass.raw")
        textured_pass(self.frames / "pass.raw", seed=4)  # as many frames as the preview has, of other colours
        (self.frames / "scan.json").write_text(json.dumps({"of": "preview"}))

    def opened(self, folder):
        s = server.Scan(folder, False)
        s.load()
        self.assertIsNone(s.error)
        return s

    def test_a_scan_of_as_many_frames_takes_the_numbers_of_its_preview(self):
        preview, scan = self.opened(self.preview), self.opened(self.frames)
        for k in ("low", "high", "balance", "exposure"):
            self.assertEqual(scan.numbers[k], preview.numbers[k])
        self.assertEqual(len(preview.numbers["frames"]), 6)
        self.assertEqual(len(scan.numbers["frames"]), 6)
        (self.frames / "scan.json").unlink()
        shutil.rmtree(self.frames / "app-cache")
        self.assertNotEqual(self.opened(self.frames).numbers["low"], preview.numbers["low"])  # its own colours

    def test_a_300_dpi_pass_is_measured_at_300_dpi(self):
        import numpy as np
        from optiscan.picture import develop, negative
        s = self.opened(self.preview)
        data = np.fromfile(self.preview / "pass.raw", "<u2").reshape(-1, s.width, 3)
        self.assertEqual(s.numbers, develop.measure([negative.window(data, *w, 300, False, s.gains) for w in s.windows], auto=True, own=s.own))

    def test_the_table_is_made_again_for_other_numbers(self):
        s = self.opened(self.preview)
        s.table_jpg(), s.table_jpg(raw=True)
        first = sorted(p.name for p in s.cache.glob("table2-*.jpg"))
        self.assertEqual(len(first), 2)
        s.numbers = dict(s.numbers, low=[v / 3 for v in s.numbers["low"]])  # numbers of another kind
        s.table_jpg()
        again = sorted(p.name for p in s.cache.glob("table2-*.jpg"))
        self.assertEqual(len(again), 2)
        self.assertNotEqual(first, again)
        self.assertIn("table2-raw-p.jpg", again)
