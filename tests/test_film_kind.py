"""What the film of a scan is stays with the scan (app/filmkind.py): said when it begins, and never changed by what is chosen in the Scan window for the
one that comes. Local addition (Film-scanner, 2026-12-27), not upstream."""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app"), str(ROOT / "tests")]
import filmkind  # noqa: E402
import jsonfile  # noqa: E402
import newscan  # noqa: E402
import openscan  # noqa: E402
import rollstart  # noqa: E402
import rollstate  # noqa: E402
import scanner  # noqa: E402
import test_next_strip as strips  # noqa: E402
import test_several_strips as several  # noqa: E402
import test_station_models as models  # noqa: E402
from optiscan import framescan  # noqa: E402

OLD, NEW = several.OLD, several.NEW
wait = strips.wait


def choose(scans: Path, film: str) -> None:
    """As the page does it: the choice is in editor.json."""
    scans.mkdir(parents=True, exist_ok=True)
    jsonfile.change(scans / scanner.PREFS_FILE, film=film)


class NewScans(strips.Strips):
    def film(self, folder) -> str:
        return json.loads((self.scans / folder / "scan.json").read_text())["film"]

    def meanwhile(self, station, name, film):
        """While the job is at work, right after `name` of the station was called, another film is chosen."""
        real = getattr(station, name)

        def then(*a, **k):
            choose(self.scans, film)
            return real(*a, **k)
        return mock.patch.object(station, name, then)

    def test_a_preview_and_its_frames_are_the_film_chosen_when_each_began(self):
        station = self.station()
        for film, other in (("colour", "bw"), ("bw", "positive"), ("positive", "colour")):
            with self.subTest(film):
                choose(self.scans, film)
                with self.meanwhile(station, "_call", other):
                    preview = self.preview(station)
                choose(self.scans, film)
                with self.meanwhile(station, "_run_frames", other):
                    scan = self.scan(station, preview)
                choose(self.scans, other)
                self.assertEqual((self.film(preview), self.film(scan), openscan.Scan(scan, False).film), (film, film, film))
                self.out_and_in(station)

    def test_with_nothing_chosen_it_is_colour_and_says_so(self):
        station = self.station()
        preview = self.preview(station)
        self.assertEqual((self.film(preview), self.film(self.scan(station, preview))), ("colour", "colour"))

    def test_every_other_way_to_scan(self):
        station = self.station()
        choose(self.scans, "bw")
        preview = self.preview(station)
        for more in ({"ultra": True}, {"half": True}, {"colours": True}):
            with self.subTest(more):
                frames = [{"exposure": 3, "colours": more.pop("colours", False)}, {"exposure": 0}, {"exposure": 2}]
                self.assertTrue(station.scan_frames({"name": preview, "frames": frames, "mirror": False, **more}))
                s = wait(station)
                self.assertIsNone(s["error"])
                self.assertEqual(self.film(s["last_scan"]), "bw")
        self.out_and_in(station)
        for more in ({"dpi": 3600}, {"dpi": 300}):  # a pass of the whole holder
            with self.subTest(more), mock.patch.object(station, "one_way", False):
                self.assertTrue(station.scan({**strips.PREVIEW, **more}))
                s = wait(station)
                self.assertIsNone(s["error"])
                self.assertEqual(self.film(s["last_scan"]), "bw")

    def test_frames_added_to_a_strip_are_what_the_strip_is(self):
        station = self.station()
        preview = self.preview(station)
        first = self.scan(station, preview, (1,))
        openscan.Scan(first, False).set_film("bw")  # put right in Edit
        before = (first / "scan.json").read_bytes()
        choose(self.scans, "positive")  # for the next strip
        second = self.scan(station, preview, (2,))
        self.assertEqual((self.film(second), self.about(second)[1]), ("bw", [(1, True), (2, False)]))
        self.assertEqual((first / "scan.json").read_bytes(), before)
        said = jsonfile.read(second / "scan.json")
        (second / "scan.json").write_text(json.dumps({k: v for k, v in said.items() if k != "film"}))  # scanned before this was written
        self.assertEqual(self.film(self.scan(station, preview, (3,))), "colour")

    def test_a_scan_that_was_stopped(self):
        station = self.station()
        choose(self.scans, "bw")
        preview = self.preview(station)
        with self.meanwhile(station, "_keep_whole", "positive"), mock.patch.object(scanner, "whole_frames", lambda out, passes, chosen: (passes, chosen)):
            real = station._run_frames
            with mock.patch.object(station, "_run_frames", lambda job: real(job) and None):  # read whole, and then no result, as after a Stop
                self.assertTrue(station.scan_frames({"name": preview, "exposures": [2, 0, 0], "mirror": False}))
                s = wait(station)
        self.assertEqual((self.film(s["last_scan"]), filmkind.chosen(self.scans)), ("bw", "positive"))


class PreviewOfFrames(strips.bed.Frames):
    def test_it_is_the_film_chosen_as_every_preview(self):
        choose(self.scans, "bw")
        station = self.previewed()
        station._driver.strip_position = None  # as in test_scanner's test of such a preview: room for its margins, windows that are apart
        for film in ("bw", "positive"):
            choose(self.scans, film)
            with self.subTest(film), mock.patch.object(framescan, "preview_span", lambda window: (window[0], window[1])):
                self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False, "preview": True}))
                s = wait(station)
                self.assertIsNone(s["error"])
                self.assertEqual(json.loads((Path(s["last_scan"]) / "scan.json").read_text())["film"], film)


class FedByHand(models.Models):
    @models.on_both
    def test_a_film_scanned_frame_by_frame(self, station, key):
        choose(self.scans, "bw")
        self.assertEqual(self.doc(self.go(station, 600))["film"], "bw")
        s = self.go(station)
        self.assertEqual(self.doc(s)["film"], "bw")
        choose(self.scans, "positive")
        s = self.go(station)
        self.assertEqual((self.doc(s)["film"], len(self.doc(s)["frames"])), ("bw", 2))
        station.new_strip()
        self.assertEqual(self.doc(self.go(station))["film"], "positive")


for _name in [n for n in dir(models.Models) if n.startswith("test_")]:
    setattr(FedByHand, _name, None)


class OldScans(several.Several):
    """A scan of before says nothing of its film."""

    def files(self, name):
        return {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in (self.scans / name).iterdir() if p.is_file()}

    def test_it_is_colour_whatever_is_chosen_and_nothing_is_written_into_it(self):
        folder = self.scans / OLD
        jsonfile.change(folder / "scan.json", develop="natural")
        before = self.files(OLD)
        for said in ({}, {"film": "bw"}, {"film": "positive"}, {"bw": True}, {"film": "colour"}):
            (self.scans / scanner.PREFS_FILE).write_text(json.dumps(said))
            self.assertEqual((filmkind.of(folder), openscan.Scan(folder, False).film, rollstate.film_of(folder, None), bool(rollstart.first(folder))),
                             ("colour", "colour", "", True), said)
        self.assertEqual(self.files(OLD), before)

    def test_what_it_says_itself_stands(self):
        for said, film in (({"film": "positive"}, "positive"), ({"bw": True}, "bw"), ({"bw": False}, "colour"), ({"film": "sepia"}, "colour")):
            (self.scans / OLD / "scan.json").write_text(json.dumps(said))
            choose(self.scans, "bw" if film == "colour" else "colour")
            self.assertEqual(filmkind.of(self.scans / OLD), film, said)

    def test_the_film_of_a_strip_is_put_right_for_that_strip_alone(self):
        self.make(NEW)
        self.open_strip(NEW)
        before = self.files(NEW)
        self.assertEqual(self.ask("POST", f"/api/film?scan={OLD}", {"film": "bw"}), (200, {"film": "bw", "anew": False}))
        self.assertEqual((filmkind.of(self.scans / OLD), filmkind.of(self.scans / NEW), filmkind.chosen(self.scans)), ("bw", "colour", "colour"))
        self.assertEqual(self.files(NEW), before)

    def test_what_the_next_scan_is(self):
        for said, film in (({}, "colour"), ({"film": "bw"}, "bw"), ({"bw": True}, "bw"), ({"film": "sepia"}, "colour")):
            (self.scans / scanner.PREFS_FILE).write_text(json.dumps(said))
            self.assertEqual(filmkind.chosen(self.scans), film)
        self.assertEqual(newscan.said("bw")["film"], "bw")


for _name in [n for n in dir(several.Several) if n.startswith("test_")]:
    setattr(OldScans, _name, None)


if __name__ == "__main__":
    unittest.main()
