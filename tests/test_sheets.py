"""The pictures of the Rolls page kept in the folder of a strip (app/sheets.py): there without the strip being open, right or not shown,
and still there when the large previews were cleared. Local addition (Film-scanner, 2026-12-24), not upstream."""

import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "tests")]
import openscan  # noqa: E402
import rolls  # noqa: E402
import server  # noqa: E402
import sheets  # noqa: E402
import test_several_strips as several  # noqa: E402

A, B = several.OLD, "20261222-180000"


class Kept(several.Several):
    def setUp(self):
        super().setUp()
        for of in (rolls._quiet, rolls._light, rolls._known):
            of.clear()
        self.make(B)
        self.open_strip(B)  # A is held beside it

    def files(self, name):
        return sorted(p.name.split("-")[0] for p in (self.scans / name / "app-cache" / "sheet").glob("*"))

    def close(self, name):
        server.Handler.desk.scans[self.scans.resolve() / name].kept.wait(20)
        server.Handler.desk.forget(self.scans.resolve() / name)

    def picture(self, name, n=1):
        return self.ask("GET", f"/api/rolls/frame.jpg?name={name}&n={n}&size=640")

    def test_a_look_at_a_closed_strip_keeps_its_pictures_and_the_next_reads_them(self):
        shown = self.ask("GET", f"/api/frame/1/thumb.jpg?size=640&scan={A}")[1]
        self.close(A)
        self.assertEqual(self.picture(A), (200, shown))
        self.assertEqual(self.files(A), ["1"])
        with mock.patch.object(rolls, "quiet", side_effect=AssertionError("the strip was read")):
            self.assertEqual(self.picture(A), (200, shown))

    def test_after_a_change_the_picture_of_before_is_not_shown(self):
        self.close(A)
        before = self.picture(A)[1]
        self.open_strip(A)
        self.open_strip(B)
        self.assertEqual(self.ask("PUT", f"/api/frame/1/settings?scan={A}", several.SETTINGS)[0], 200)
        after = self.ask("GET", f"/api/frame/1/thumb.jpg?size=640&scan={A}")[1]
        self.assertNotEqual(after, before)
        self.close(A)
        self.assertEqual(self.picture(A)[1], after)
        self.assertEqual(self.files(A), ["1"])  # the one before went

    def test_they_stay_when_the_large_previews_are_cleared(self):
        self.ask("POST", "/api/cut", {"windows": [list(w) for w in server.Handler.scan.windows]})  # B, with a cut of its own: its views can be made again
        self.until(lambda: self.ask("GET", f"/api/scan?scan={B}")[1], lambda s: s.get("ready"))
        self.open_strip(A)
        shown = self.ask("GET", f"/api/frame/2/thumb.jpg?size=640&scan={B}")[1]
        self.assertEqual(self.ask("POST", "/api/strips/clear", {"confirm": B})[0], 200)
        self.assertEqual(list((self.scans / B / "app-cache").glob("preview-*")), [])
        self.close(B)
        self.assertEqual(self.picture(B, 2), (200, shown))

    def test_a_look_does_not_put_aside_edits_that_cannot_be_read(self):
        self.close(A)
        path = self.scans / A / "edit.json"
        path.write_text("{ half")
        self.assertEqual(self.picture(A)[0], 404)
        self.assertEqual((path.read_text(), list((self.scans / A).glob("edit-unreadable*"))), ("{ half", []))

    def test_none_is_made_up_where_there_is_none(self):
        self.close(A)
        shutil.rmtree(self.scans / A / "app-cache")
        self.assertEqual(self.picture(A)[0], 404)
        self.assertFalse((self.scans / A / "app-cache").exists())

    def test_they_are_written_once_a_strip_is_open_and_after_a_change(self):
        with mock.patch.object(openscan, "BACKGROUND", True), mock.patch.object(sheets, "REST", 0.05):
            scan = server.Handler.desk.of(self.scans.resolve() / A)
            sheets.later(scan)
            every = [str(n) for n in sorted(scan.density)]
            self.until(lambda: self.files(A), lambda f: f == every)
            name = next((scan.cache / "sheet").glob("1-*")).name
            self.ask("PUT", f"/api/frame/1/settings?scan={A}", several.SETTINGS)
            self.until(lambda: [p.name for p in (scan.cache / "sheet").glob("1-*")], lambda f: len(f) == 1 and f[0] != name)
            self.until(lambda: sheets._due, lambda d: not d)

    def test_a_date_of_the_cache_folder_is_not_moved_by_them(self):
        """rolls.pictured looks at it: the page would take every picture for another one."""
        scan = server.Handler.desk.of(self.scans.resolve() / A)
        sheets.write(scan, 1)
        at = (scan.cache).stat().st_mtime_ns
        sheets.write(scan, 2)
        self.assertEqual(scan.cache.stat().st_mtime_ns, at)
        self.assertLess(sum(p.stat().st_size for p in (scan.cache / "sheet").iterdir()), 1 << 20)


if __name__ == "__main__":
    unittest.main()
