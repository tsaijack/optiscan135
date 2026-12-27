"""One strip is edited, repaired and exported while the scanner makes the next (app/desk.py, app/static/strip.js; docs/several-strips.md):
every request says which strip it is about, and nothing of one lands in the other. The scanner is the simulated one."""

import http.client
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import test_dustexport as bed  # it sets the path to app/
import desk
import dust
import scanner
import server
import simulated
import strips

STATIC = bed.ROOT / "app" / "static"
OLD, NEW = "20261222-170000", "20261222-180000"
SETTINGS = {"brightness": 0.25}


class Several(bed.Bed):
    """The editor's server over HTTP, with the strip OLD open in it."""

    with_film = False

    def setUp(self):
        super().setUp()
        for target, name, value in ((server.Handler, "scan", None), (server.Handler, "early", None),
                                    (server.Handler, "desk", desk.Desk(lambda: server.Handler.scan)),
                                    (server.Handler, "station", None)):
            p = mock.patch.object(target, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)
        self.stored = Path(self.tmp.name) / "stored.raw"
        self.station = scanner.Station(self._driver, self.scans)
        self.httpd = server.editor(self.station)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.make(OLD)
        self.open_strip(OLD)

    def _driver(self, report):
        if not self.stored.exists():
            self.stored.write_bytes(bed.dusty_pass())
        return simulated.SimulatedDriver(self.stored, report, 0.4, 0.05)

    def make(self, name):
        (self.scans / name).mkdir()
        (self.scans / name / "pass.raw").write_bytes(bed.dusty_pass())
        (self.scans / name / "scan.json").write_text(json.dumps({"dpi": 3600, "mirror": False}))

    def ask(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            c.request(method, path, body=None if body is None else json.dumps(body), headers={"Host": f"127.0.0.1:{self.port}"})
            r = c.getresponse()
            data = r.read()
            return r.status, json.loads(data) if "json" in r.getheader("Content-Type", "") else data
        finally:
            c.close()

    def until(self, asked, what, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            got = asked()
            if what(got):
                return got
            time.sleep(0.02)
        self.fail(f"it did not come: {got}")

    def open_strip(self, name):
        status, said = self.ask("POST", "/api/open", {"name": name})
        self.assertEqual((status, said.get("id")), (200, name))
        return self.until(lambda: self.ask("GET", f"/api/scan?scan={name}")[1], lambda s: s.get("ready") or s.get("error"))

    def kept(self, name, file="edit.json"):
        path = self.scans / name / file
        return json.loads(path.read_text()) if path.exists() else None

    def mark(self, name, n=1):
        return self.ask("PUT", f"/api/dust/marks/{n}?scan={name}", {"marks": [bed.MARK], "checked": []})

    def job(self, name):
        return self.ask("GET", f"/api/dust/repair?scan={name}")[1]

    def scanner_does(self, what, body=None):
        self.assertEqual(self.ask("POST", f"/api/scanner/{what}", body or {})[0], 202)
        s = self.until(lambda: self.ask("GET", "/api/scanner")[1], lambda s: not s["busy"])
        self.assertIsNone(s["error"])
        return s


class Saves(Several):
    def test_a_late_save_lands_in_the_strip_it_was_made_on(self):
        self.make(NEW)
        self.open_strip(NEW)
        self.assertEqual(self.ask("PUT", f"/api/frame/1/settings?scan={OLD}", SETTINGS)[0], 200)
        self.assertEqual(self.mark(OLD), (200, {"kept": 1}))
        self.assertEqual(self.kept(OLD)["frames"]["1"]["brightness"], 0.25)
        self.assertEqual(len(self.kept(OLD, "dust-marks/marks.json")["frames"]["1"]["marks"]), 1)
        self.assertIsNone(self.kept(NEW))
        self.assertFalse((self.scans / NEW / "dust-marks" / "marks.json").exists())
        self.assertEqual(self.ask("GET", f"/api/frame/1/settings?scan={NEW}")[1].get("brightness", 0), 0)

    def test_a_save_for_a_strip_that_is_not_open_is_refused_and_writes_nothing(self):
        for path, body in (("/api/frame/1/settings", SETTINGS), ("/api/dust/marks/1", {"marks": [bed.MARK]})):
            status, said = self.ask("PUT", f"{path}?scan={NEW}", body)
            self.assertEqual((status, said["closed"]), (409, NEW))
        self.assertIsNone(self.kept(OLD))
        self.assertFalse((self.scans / OLD / "dust-marks" / "marks.json").exists())

    def test_a_save_that_names_no_strip_is_taken_only_while_one_is_open(self):
        self.assertEqual(self.ask("PUT", "/api/frame/1/settings", SETTINGS)[0], 200)
        self.make(NEW)
        self.open_strip(NEW)
        for path in ("/api/frame/1/settings", "/api/dust/marks/1"):
            self.assertEqual(self.ask("PUT", path, {"marks": []})[0], 409)
        self.assertIsNone(self.kept(NEW))

    def test_a_cut_and_the_film_change_the_strip_named(self):
        self.make(NEW)
        self.open_strip(NEW)
        self.assertEqual(self.ask("POST", f"/api/film?scan={OLD}", {"film": "positive"})[1]["anew"], True)
        self.until(lambda: self.ask("GET", f"/api/scan?scan={OLD}")[1], lambda s: s["ready"])
        windows = self.ask("GET", f"/api/cut?scan={OLD}")[1]["windows"]
        self.assertEqual(self.ask("POST", f"/api/cut?scan={OLD}", {"windows": windows[:2]})[0], 200)
        old = self.until(lambda: self.ask("GET", f"/api/scan?scan={OLD}")[1], lambda s: s["ready"])
        new = self.ask("GET", f"/api/scan?scan={NEW}")[1]
        self.assertEqual((len(old["frames"]), old["film"]), (2, "positive"))
        self.assertEqual((len(new["frames"]), new["film"]), (len(windows), "colour"))
        self.assertEqual(server.Handler.scan.id, NEW)  # the one opened last stays that


class Jobs(Several):
    def slow(self):
        """The fill waits: a repair is at work until `go` is set."""
        self.go, self.began = threading.Event(), threading.Event()
        self.addCleanup(self.go.set)

        def fill(tile, hidden):
            self.began.set()
            self.go.wait(60)
            return self.fill(tile, hidden)
        dust.marks_of(server.Handler.scan).fill = fill

    def test_a_repair_goes_on_in_its_own_strip_while_the_next_is_scanned(self):
        self.slow()
        self.mark(OLD)
        self.assertEqual(self.ask("POST", f"/api/dust/repair?scan={OLD}")[0], 200)
        self.assertTrue(self.began.wait(30))
        for step in ("new-strip",):  # as the person does it: the old strip is out, the next one goes in
            self.assertEqual(self.ask("POST", f"/api/scanner/{step}", {})[0], 200)
        self.assertEqual(self.ask("GET", "/api/scan")[0], 503)  # nothing is open for a page that names nothing
        for step, body in (("connect", None), ("start", None), ("load", None), ("scan", {"dpi": 300, "exposure": 1, "mirror": False})):
            s = self.scanner_does(step, body)
        new = Path(s["last_scan"]).name
        said = self.ask("POST", "/api/open", {"name": new})[1]
        self.assertEqual((said["id"], said["preview"]), (new, True))
        plan = self.until(lambda: self.ask("GET", f"/api/scanner/plan?scan={new}")[1], lambda p: p.get("frames"))
        self.assertEqual(plan["name"], new)
        self.assertNotIn("frames", self.ask("GET", f"/api/scanner/plan?scan={OLD}")[1])  # not the film in the scanner
        self.assertTrue(self.job(OLD)["running"])
        self.assertEqual(self.ask("PUT", f"/api/frame/2/settings?scan={OLD}", SETTINGS)[0], 200)
        self.until(lambda: self.ask("GET", f"/api/scan?scan={new}")[1], lambda s: s["ready"])
        self.assertFalse(self.job(new)["running"])
        self.assertEqual(self.ask("POST", f"/api/dust/stop?scan={new}")[1], {"stopping": False})  # not the other strip's
        self.go.set()
        self.until(lambda: self.job(OLD), lambda j: not j["running"])
        self.assertEqual((self.job(OLD)["error"], self.job(OLD)["batch"]["repaired"]), (None, [1]))
        self.assertTrue((self.scans / OLD / "dust-marks" / "repaired-1.jpg").exists())
        self.assertEqual(self.kept(OLD)["frames"]["2"]["brightness"], 0.25)
        self.assertFalse(list((self.scans / new).glob("dust-marks/repaired-*")))
        self.assertIsNone(self.kept(new))

    def test_a_strip_opened_again_is_the_one_its_repair_and_export_run_on(self):
        self.slow()
        self.mark(OLD)
        first = server.Handler.scan
        said = []
        export = threading.Thread(target=lambda: said.append(self.ask("POST", f"/api/export?scan={OLD}", {"frames": [1], "format": "jpeg"})))
        export.start()
        self.assertTrue(self.began.wait(30))
        self.make(NEW)
        self.open_strip(NEW)
        self.assertFalse(self.ask("GET", f"/api/export?scan={NEW}")[1]["running"])
        self.open_strip(OLD)
        self.assertIs(server.Handler.scan, first)
        self.assertTrue(self.ask("GET", f"/api/export?scan={OLD}")[1]["running"])
        self.go.set()
        export.join(60)
        self.assertEqual(said[0][0], 200)
        self.assertEqual(said[0][1]["dust"]["repaired"], [1])
        self.assertTrue(list((self.scans / OLD / "export").rglob("*.jpg")))
        self.assertFalse((self.scans / NEW / "export").exists())


class Held(Several):
    def test_a_strip_changed_on_the_disk_or_turned_over_is_opened_anew(self):
        first = server.Handler.scan
        self.open_strip(OLD)
        self.assertIs(server.Handler.scan, first)
        self.ask("POST", "/api/open", {"name": OLD, "mirror": True})
        self.assertIsNot(server.Handler.scan, first)
        second = server.Handler.scan
        self.until(lambda: second.ready, bool)
        with open(self.scans / OLD / "pass.raw", "r+b") as f:
            f.write(b"\1\0")
        self.open_strip(OLD)
        self.assertIsNot(server.Handler.scan, second)

    def test_only_a_few_are_held_but_never_without_one_at_work(self):
        names = [OLD, *(f"2026122{i}-190000" for i in range(3, 7))]
        job = dust.marks_of(server.Handler.scan).job
        job["running"] = True
        with mock.patch.object(desk, "KEEP", 3):
            for name in names[1:]:
                self.make(name)
                self.open_strip(name)
        held = [s.id for s in server.Handler.desk.scans.values()]
        self.assertIn(OLD, held)
        self.assertEqual(len(held), 3)
        self.assertEqual(self.ask("GET", f"/api/scan?scan={names[1]}")[1]["closed"], names[1])
        job["running"] = False

    def test_deleting_a_strip_leaves_the_other(self):
        self.make(NEW)
        self.open_strip(NEW)
        self.assertEqual(self.ask("POST", f"/api/project/delete?scan={OLD}", {"confirm": NEW})[0], 400)
        self.assertEqual(self.ask("POST", f"/api/project/delete?scan={OLD}", {"confirm": OLD})[0], 200)
        self.assertFalse((self.scans / OLD).exists())
        self.assertEqual(self.ask("GET", f"/api/scan?scan={NEW}")[1]["id"], NEW)
        self.assertEqual(self.ask("GET", f"/api/scan?scan={OLD}")[0], 409)

    def test_a_strip_deleted_from_the_list_is_closed_and_the_other_stays(self):
        """The Strips list deletes by name: also a strip that is open and is not the one this page shows (app/strips.py)."""
        self.make(NEW)
        self.open_strip(NEW)
        gone = server.Handler.desk.of(self.scans.resolve() / OLD)
        self.assertEqual(self.mark(OLD)[0], 200)
        with mock.patch.object(strips.recycle, "trash", shutil.rmtree), mock.patch.object(strips.recycle, "room", return_value={"why": None, "crowded": False}):
            with gone.export_lock:
                self.assertEqual(self.ask("POST", f"/api/strips/delete?scan={NEW}", {"confirm": OLD})[0], 409)
            status, said = self.ask("POST", f"/api/strips/delete?scan={NEW}", {"confirm": OLD})
            self.assertEqual((status, said.get("open")), (200, False), said)
            self.make(OLD)  # and the one the page shows, when another was opened last: the page is told
            self.open_strip(OLD)
            self.open_strip(NEW)
            self.assertIs(self.ask("POST", f"/api/strips/delete?scan={OLD}", {"confirm": OLD})[1].get("open"), True)
        self.assertEqual(server.Handler.scan.id, NEW)
        self.assertTrue(gone.dropped)
        self.assertEqual(self.mark(OLD)[0], 409)
        self.assertFalse((self.scans / OLD).exists())  # and no late save makes the folder anew
        self.assertEqual(self.ask("PUT", f"/api/frame/1/settings?scan={NEW}", SETTINGS)[0], 200)

    def test_straightening_is_of_the_strip_named_and_opens_that_one_anew(self):
        self.make(NEW)
        self.open_strip(NEW)
        old, new = (server.Handler.desk.of(self.scans.resolve() / n) for n in (OLD, NEW))
        done = []
        with mock.patch.object(strips.drift, "straighten", lambda folder: done.append(folder.name) or [{"number": 1}]):
            self.assertEqual(self.ask("POST", f"/api/strips/straighten?scan={OLD}", {})[0], 200)
        self.assertEqual(done, [OLD])
        self.assertIs(server.Handler.scan, new)
        self.assertIsNot(server.Handler.desk.of(old.dir), old)
        self.assertEqual(self.ask("POST", "/api/strips/straighten", {})[0], 409)  # of which?
        self.until(lambda: self.ask("GET", f"/api/scan?scan={OLD}")[1], lambda s: s["ready"])

    def test_two_pages_each_with_its_strip_and_one_strip_in_two_pages(self):
        self.make(NEW)
        self.open_strip(NEW)
        wrong = []

        def page(name, n, value):
            for i in range(6):
                self.ask("PUT", f"/api/frame/{n}/settings?scan={name}", {"brightness": value})
                if self.ask("GET", f"/api/frame/{n}/settings?scan={name}")[1]["brightness"] != value:
                    wrong.append((name, n))
                if i == 2:
                    self.ask("POST", "/api/open", {"name": name})
        pages = [threading.Thread(target=page, args=a) for a in ((OLD, 1, 0.1), (OLD, 2, 0.2), (NEW, 1, 0.3))]
        for p in pages:
            p.start()
        for p in pages:
            p.join(60)
        self.assertEqual(wrong, [])
        got = {name: {n: s["brightness"] for n, s in self.kept(name)["frames"].items()} for name in (OLD, NEW)}
        self.assertEqual(got, {OLD: {"1": 0.1, "2": 0.2}, NEW: {"1": 0.3}})

    def test_a_strip_opened_while_a_request_looks_for_its_own_does_not_take_its_place(self):
        """Handler.scan is changed by the request of another page at any moment: here between two looks at it."""
        self.make(NEW)
        old = server.Handler.scan
        self.open_strip(NEW)
        new = server.Handler.scan
        self.assertEqual((old.id, new.id), (OLD, NEW))

        class Asked:
            path = "/api/frame/2/settings"
            looks = 0

            @property
            def scan(self):
                self.looks += 1
                return old if self.looks <= at else new
        for at in range(5):
            self.assertIs(server.Handler.strip(Asked(), "PUT", {"scan": OLD}), old)

    def test_marks_drawn_in_turn_on_two_strips_all_stay(self):
        self.make(NEW)
        self.open_strip(NEW)
        records = [dust.marks_of(server.Handler.desk.of(self.scans.resolve() / n)).shared for n in (OLD, NEW)]
        for n in (1, 2, 3):
            for name in (OLD, NEW):
                self.assertEqual(self.mark(name, n)[0], 200)
        for name, record in zip((OLD, NEW), records):
            self.assertEqual(sorted(self.kept(name, "dust-marks/marks.json")["frames"]), ["1", "2", "3"])
            self.assertIs(dust.marks_of(server.Handler.desk.of(self.scans.resolve() / name)).shared, record)  # one record of a folder, with its locks and its job

    def test_a_strip_at_rest_gives_the_same_pictures(self):
        scan = server.Handler.scan
        asked = [f"/api/frame/2/density?level={k}&scan={OLD}" for k in (0, 2)] + [f"/api/frame/2/thumb.jpg?scan={OLD}"]
        before = [self.ask("GET", u) for u in asked]
        scan.kept.wait(20)
        for clear in (False, True):
            scan.rest()
            self.assertEqual((scan.density._made, scan.levels), ({}, {}))
            scan.thumbs.clear()
            if clear:  # "Free space" took the previews of the cache meanwhile: made of the pass again
                for p in scan.cache.glob("preview-2-*.npy"):
                    p.unlink()
            self.assertEqual([self.ask("GET", u) for u in asked], before)

    def test_only_strips_nobody_asks_for_go_to_rest(self):
        for name in (NEW, "20261223-190000"):
            self.make(name)
            self.open_strip(name)
        old = server.Handler.desk.of(self.scans.resolve() / OLD)
        with mock.patch.object(old, "rest") as rest:
            server.Handler.desk.tidy()
            rest.assert_not_called()
            server.Handler.desk.asked[old.dir] -= desk.REST + 1
            with old.export_lock:
                server.Handler.desk.tidy()
            rest.assert_not_called()
            self.ask("GET", f"/api/dust/states?scan={OLD}")  # the signs of a whole roll are asked for after every save
            rest.assert_called_once()
            self.ask("GET", f"/api/frame/1/thumb.jpg?scan={OLD}")
            server.Handler.desk.tidy()
            rest.assert_called_once()

    def test_another_program_asks_as_before(self):
        """NegPy names no strip, or the scan it wants in the address of the negative (app/handover.py)."""
        self.make(NEW)
        self.open_strip(NEW)
        self.assertEqual(self.ask("GET", "/api/scan")[1]["id"], NEW)
        first = self.ask("GET", f"/api/scanner/negative?scan={OLD}&frame=1")
        self.assertEqual(first[0], 200)
        self.assertIsNone(server.Handler.handed)  # of the strip that is open, not opened twice

    def test_the_strip_made_ready_behind_the_scanner_waits_for_its_own_page(self):
        self.make(NEW)
        early = server.Handler.early = server.Scan(self.scans.resolve() / NEW, False)
        early.load()
        self.open_strip(OLD)
        self.assertIs(server.Handler.early, early)
        self.open_strip(NEW)
        self.assertIs(server.Handler.scan, early)

    def test_a_page_that_shows_nothing_and_requests_about_no_strip(self):
        self.assertEqual(self.ask("GET", "/api/scan?scan=-"), (503, {"error": "no scan"}))
        self.assertEqual(self.ask("GET", "/api/scans?scan=gone")[0], 200)
        self.assertEqual(self.ask("GET", "/api/scanner?scan=gone")[0], 200)


class Warm(unittest.TestCase):
    """What would keep the thread that takes the lines from the scanner waiting longest is done before a pass (docs/several-strips.md)."""

    def test_the_model_is_run_before_it_is_wanted_and_its_absence_is_no_fault(self):
        ran, there = mock.Mock(return_value=None), mock.Mock(**{"exists.return_value": True})
        with mock.patch.object(dust, "model_file", return_value=there), mock.patch.object(dust, "lama", mock.Mock(return_value=ran)) as lama:
            dust.warm()
            self.assertEqual([a.shape for a in ran.call_args.args], [(dust.SIDE, dust.SIDE, 3), (dust.SIDE, dust.SIDE)])
            with mock.patch.dict("os.environ", {"OPTISCAN_WARM": "0"}):
                dust.warm()
            there.exists.return_value = False
            dust.warm()
            self.assertEqual(lama.call_count, 1)
            there.exists.return_value = True
            lama.side_effect = dust.NotRepaired("no model")
            with mock.patch("sys.stderr"):
                dust.warm()

    def test_the_model_does_not_go_while_the_scanner_works_however_short_memory_is(self):
        station = scanner.Station(lambda report: None, Path("."))
        with mock.patch.object(server.Handler, "station", station, create=True), mock.patch.object(dust, "_lama", object()), \
                mock.patch.object(dust, "_lama_used", dust.time.monotonic() - dust.LAMA_RESTS - 1), mock.patch.object(dust, "_lama_stays", False):
            for job in ("load", "scan"):
                station._busy = job
                self.assertEqual((server.let_model_go(True), server.let_model_go(False)), (False, False), job)
                self.assertIsNotNone(dust._lama)
            station._busy = None
            self.assertTrue(server.let_model_go(True))
            self.assertIsNone(dust._lama)


PAGE = """
const store = new Map(JSON.parse(process.argv[2])), calls = [], reloads = [];
const answers = JSON.parse(process.argv[3]);
globalThis.sessionStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
globalThis.location = { pathname: process.argv[4], search: process.argv[5], reload: () => reloads.push(1) };
globalThis.document = { addEventListener() {}, getElementById: () => null };
globalThis.window = globalThis;
globalThis.dispatchEvent = () => true;
globalThis.fetch = async (u, init) => {
  calls.push([init?.method || "GET", u, init?.body ?? null]);
  const i = answers.findIndex(([m, p]) => m === (init?.method || "GET") && u.startsWith(p));
  const [, , status, doc] = i < 0 ? [0, 0, 200, {}] : answers[i][4] ? answers[i] : answers.splice(i, 1)[0];
  return new Response(JSON.stringify(doc), { status });
};
"""


@unittest.skipIf(shutil.which("node") is None, "node is not installed")
class Page(unittest.TestCase):
    A, B, P = ({"id": OLD, "preview": False, "label": "old"}, {"id": NEW, "preview": False, "label": "new"}, {"id": "p", "preview": True, "label": "p"})

    def run_page(self, does, kept=None, answers=(), path="/", search="", slow_open=0):
        """strip.js in node, then `does`; {"calls", "reloads", "kept", "said"}. An answer: [method, path, status, document, again?]."""
        store = [[k if k == "optiscan-tab" else "optiscan-strip" + k, v if isinstance(v, str) else json.dumps(v)] for k, v in (kept or {}).items()]
        with tempfile.TemporaryDirectory() as t:
            js = Path(t) / "page.js"
            js.write_text(PAGE.replace("const i = answers", f'if ({slow_open} && u === "/api/open") await new Promise((r) => setTimeout(r, {slow_open}));\n  const i = answers') + (STATIC / "strip.js").read_text(encoding="utf-8") + "\n(async () => { const said = [];\n" + does
                          + "\nawait new Promise((r) => setTimeout(r, 60));\nconsole.log(JSON.stringify({ calls, reloads: reloads.length, kept: Object.fromEntries(store), said })); process.exit(0); })();", encoding="utf-8")
            r = subprocess.run(["node", str(js), json.dumps(store), json.dumps([list(a) for a in answers]), path, search], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_every_request_names_the_strip_of_the_page(self):
        got = self.run_page('await fetch("/api/scan"); await fetch("/api/frame/1/detail.jpg?x=1"); await fetch(optiscanStrip.url("/api/frame/1/settings", "p"), { method: "PUT", body: "{}" }); said.push(optiscanStrip.url("/api/strip.jpg"), optiscanStrip.url("style.css"));', {"": self.A})
        self.assertEqual([c[1] for c in got["calls"]], [f"/api/scan?scan={OLD}", f"/api/frame/1/detail.jpg?x=1&scan={OLD}", "/api/frame/1/settings?scan=p"])
        self.assertEqual(got["said"], [f"/api/strip.jpg?scan={OLD}", "style.css"])

    def test_a_page_with_no_strip_yet_takes_the_one_that_is_open(self):
        got = self.run_page('await fetch("/api/scan"); await fetch("/api/cut");', answers=[["GET", "/api/scan", 200, self.A]])
        self.assertEqual([c[1] for c in got["calls"]], ["/api/scan", f"/api/cut?scan={OLD}"])

    def test_the_dust_page_is_of_the_strip_in_its_address(self):
        got = self.run_page('await fetch("/api/dust/info"); said.push(optiscanStrip.id);', {"": self.B}, path="/dust.html", search=f"?123&scan={OLD}")
        self.assertEqual((got["calls"][0][1], got["said"], json.loads(got["kept"]["optiscan-strip"])["id"]), (f"/api/dust/info?scan={OLD}", [OLD], NEW))

    def test_a_strip_that_was_let_go_is_opened_again_and_the_save_sent_once_more(self):
        got = self.run_page('const r = await fetch("/api/dust/marks/1", { method: "PUT", body: "{}" }); said.push(r.status);', {"": self.A},
                            [["PUT", "/api/dust/marks", 409, {"closed": OLD}], ["POST", "/api/open", 200, self.A], ["GET", "/api/scan", 200, {"ready": True}]])
        self.assertEqual([c[:2] for c in got["calls"]], [["PUT", f"/api/dust/marks/1?scan={OLD}"], ["POST", "/api/open"], ["GET", f"/api/scan?scan={OLD}"], ["PUT", f"/api/dust/marks/1?scan={OLD}"]])
        self.assertEqual(got["said"], [200])

    def test_a_save_for_a_strip_that_is_gone_stays_refused(self):
        got = self.run_page('const r = await fetch("/api/dust/marks/1", { method: "PUT", body: "{}" }); said.push(r.status);', {"": self.A},
                            [["PUT", "/api/dust/marks", 409, {"closed": OLD}, True], ["POST", "/api/open", 404, {}, True]])
        self.assertEqual(got["said"], [409])
        self.assertEqual(sum(c[0] == "PUT" for c in got["calls"]), 1)

    def test_a_finished_pass_leaves_the_page_with_the_strip_being_edited(self):
        made = f'said.push(optiscanStrip.made("{NEW}", false));'
        for tab, mine, stays in (("edit", self.A, True), ("export", self.A, True), ("dust", self.A, True), ("scan", self.A, False), ("edit", self.P, False), ("edit", {"id": "-"}, False)):
            got = self.run_page(made, {"": mine, "optiscan-tab": tab})
            self.assertEqual((got["said"], got["reloads"], "optiscan-strip-ready" in got["kept"]), ([stays], 0, stays), (tab, mine))

    def test_a_pass_that_ended_while_the_page_was_loaded_is_told_of_too(self):
        for seen, told in (("p", True), (NEW, False), (None, False)):  # the first word of the scanner to a new page says nothing new by itself
            got = self.run_page(f'optiscanStrip.missed("{NEW}", false); optiscanStrip.missed(undefined, false);', {"": self.A, "optiscan-tab": "edit", **({"-seen": json.dumps(seen)} if seen else {})})
            self.assertEqual(("optiscan-strip-ready" in got["kept"], json.loads(got["kept"]["optiscan-strip-seen"])), (told, NEW), seen)

    def test_the_windows_bring_their_strip(self):
        """In place: the page is not loaded anew, and the frame that was looked at is the one shown again."""
        ids = lambda got, *keys: [(json.loads(got["kept"].get(f"optiscan-strip{k}", "null")) or {}).get("id") for k in keys]  # noqa: E731
        # from the preview of the next strip to Edit: the strip being edited, where it was left; the preview is kept for the way back
        for place, frame in (({"id": OLD, "frame": 5}, 5), ({"id": "other", "frame": 5}, 1)):
            got = self.run_page(self.LISTEN + 'said.push(await optiscanStrip.turn("edit", "scan"), told.at(-1));', {"": self.P, "-edit": self.A, "-place": place, "optiscan-tab": "scan"}, [["POST", "/api/open", 200, self.A]])
            self.assertEqual((got["said"], got["reloads"], ids(got, "", "-scanner")), ([True, ["optiscan:opened", {"frame": frame}]], 0, [OLD, "p"]))
        # and back; a scan made meanwhile comes first, and is not one of those made before
        for ready, to in ((None, "p"), (self.B, NEW)):
            got = self.run_page(self.LISTEN + 'said.push(await optiscanStrip.turn("scan", "edit")); sessionStorage.setItem("optiscan-tab", "scan"); await optiscanStrip.come(); said.push(told.at(-1)[0]);',
                                {"": self.A, "-edit": self.A, "-scanner": self.P, **({"-ready": ready} if ready else {}), "optiscan-tab": "edit"}, [["POST", "/api/open", 200, ready or self.P]])
            self.assertEqual((got["said"], got["calls"][0][2], got["reloads"]), ([True, "optiscan:strip"], json.dumps({"name": to}, separators=(",", ":")), 0))
            self.assertEqual((ids(got, "", "-edit", "-ready"), json.loads(got["kept"]["optiscan-strip-place"])), ([to, OLD, None], {"id": OLD, "frame": 4}))
        # a scan shown there before comes back only while its strip is in the scanner
        for inside, now in (("true", NEW), ("false", OLD)):
            got = self.run_page(self.LISTEN + f'optiscanStrip.scanner = {{ inside: () => {inside}, says: () => null }}; await optiscanStrip.come();', {"": self.A, "-scanner": self.B, "optiscan-tab": "scan"}, [["POST", "/api/open", 200, self.B]])
            self.assertEqual(ids(got, "")[0], now)
        # a strip just scanned is edited, not the one before it; with one strip nothing changes
        for mine, edit in ((self.B, self.A), (self.P, None), (self.A, self.A)):
            got = self.run_page('said.push(await optiscanStrip.turn("edit", "scan"));', {"": mine, **({"-edit": edit} if edit else {}), "optiscan-tab": "scan"})
            self.assertEqual((got["said"], got["calls"]), ([True], []))
        # after New strip nothing is open: the page is loaded anew with the strip
        got = self.run_page('said.push(await optiscanStrip.turn("edit", "scan"));', {"": {"id": "-"}, "-edit": self.A, "optiscan-tab": "scan"}, [["POST", "/api/open", 200, self.A]])
        self.assertEqual((got["said"], got["reloads"], ids(got, "")), ([False], 1, [OLD]))

    def test_new_strip_keeps_the_strip_just_scanned_for_editing(self):
        got = self.run_page('await fetch("/api/scanner/new-strip", { method: "POST", body: "{}" });', {"": self.A, "optiscan-tab": "scan"})
        self.assertEqual((json.loads(got["kept"]["optiscan-strip"])["id"], json.loads(got["kept"]["optiscan-strip-edit"])["id"]), ("-", OLD))

    def test_another_strip_is_not_opened_over_a_change_that_was_not_saved(self):
        got = self.run_page(self.LISTEN + 'globalThis.optiscanSave = async () => false; await optiscanStrip.come(); said.push(optiscanStrip.id);', {"": self.A, "-ready": self.B, "optiscan-tab": "scan"})
        self.assertEqual((got["calls"], got["reloads"], got["said"]), ([], 0, [OLD]))


    def test_another_strip_comes_in_place_only_after_everything_is_saved(self):
        opened = [["POST", "/api/open", 200, self.B]]
        listen = "const told = []; globalThis.dispatchEvent = (e) => told.push([e.type, e.detail ?? null]); globalThis.CustomEvent = class { constructor(type, o) { this.type = type; this.detail = o?.detail; } }; globalThis.addEventListener = () => {}; globalThis.document.querySelector = () => ({ dataset: { n: '4' }, click() {} });"
        for before in ("globalThis.optiscanSave = async () => false;", "globalThis.optiscanSave = async () => { throw new Error('gone'); };"):
            got = self.run_page(f'{listen} {before} said.push(await optiscanStrip.swap("{NEW}", 2)); said.push(told.filter(([n, d]) => d?.frame === 2));', {"": self.A, "optiscan-tab": "edit"}, opened)
            self.assertEqual((got["said"], got["calls"], json.loads(got["kept"]["optiscan-strip"])["id"]), ([False, []], [], OLD))
        cut = "let n = 0; globalThis.optiscanCutting = () => ++n < 3; globalThis.optiscanSave = async () => { said.push(n); return true; };"
        got = self.run_page(f'{listen} {cut} said.push(await optiscanStrip.swap("{NEW}", 2), told);', {"": self.A, "-edit": self.A, "optiscan-tab": "edit"}, opened)
        self.assertEqual(got["said"], [3, 3, True, [["optiscan:opening", None], ["optiscan:opened", {"frame": 2}]]])  # a cut on its way ended first
        self.assertEqual((json.loads(got["kept"]["optiscan-strip"])["id"], got["reloads"], "optiscan-strip-before" in got["kept"]), (NEW, 0, False))
        # it cannot be opened: the strip that was there comes back, on its frame
        got = self.run_page(f'{listen} said.push(await optiscanStrip.swap("{NEW}", 2), told);', {"": self.A, "optiscan-tab": "edit"}, [["POST", "/api/open", 404, {"error": "no pass.raw in that scan"}]])
        self.assertEqual((got["said"], json.loads(got["kept"]["optiscan-strip"])["id"]), ([False, [["optiscan:opening", None], ["optiscan:opened", {"frame": 4}]]], OLD))

    LISTEN = ("const told = []; const heard = {}; globalThis.dispatchEvent = (e) => { told.push([e.type, e.detail ?? null]); for (const f of [...(heard[e.type] || [])]) f(e); };"
              "globalThis.CustomEvent = class { constructor(type, o) { this.type = type; this.detail = o?.detail; } }; globalThis.addEventListener = (n, f) => (heard[n] ||= []).push(f); globalThis.removeEventListener = (n, f) => { heard[n] = (heard[n] || []).filter((g) => g !== f); };"
              "const clicked = []; globalThis.document.querySelector = (q) => ({ dataset: { n: '4' }, click: () => clicked.push(q) }); const until = (ms) => new Promise((r) => setTimeout(r, ms));")
    C = {"id": "20261222-190000", "preview": False, "label": "third"}

    def test_the_frame_clicked_last_is_the_one_shown(self):
        """A click on a third frame while the strip of the second is on its way: at every moment of the way."""
        b, c = [["POST", "/api/open", 200, s] for s in (self.B, self.C)]
        ask = f'const first = optiscanStrip.swap("{NEW}", 2); WAIT; const second = optiscanStrip.swap("{self.C["id"]}", 5); said.push(await first, await second, optiscanStrip.busy, told.slice()); dispatchEvent(new CustomEvent("optiscan:frame", {{ detail: {{ frame: 5 }} }})); said.push(optiscanStrip.busy);'
        shown = [["optiscan:opening", None], ["optiscan:opened", {"frame": 5}]]
        for wait, slow, opens, told in (("0", "", 1, shown),  # nothing was sent yet: the strip between is not opened at all
                                        ("await until(20)", "globalThis.optiscanSave = async () => { await until(40); return true; };", 1, shown),  # while the change is being saved
                                        ("await until(15)", "", 2, shown)):  # while the program opens the strip between: it is not shown
            js = self.LISTEN + slow + ask.replace("WAIT", wait)
            got = self.run_page(js, {"": self.A, "-edit": self.A, "optiscan-tab": "edit"}, [b, c] if opens == 2 else [c], slow_open=30 if opens == 2 else 0)
            self.assertEqual(got["said"], [None, True, True, told, False], wait)  # it is over once the frame is in the page
            self.assertEqual(sum(x[1] == "/api/open" for x in got["calls"]), opens)
            self.assertEqual([json.loads(got["kept"][k])["id"] for k in ("optiscan-strip", "optiscan-strip-edit")], [self.C["id"]] * 2)

    def test_a_click_back_on_the_first_strip_counts_too(self):
        opened = [["POST", "/api/open", 200, self.B], ["POST", "/api/open", 200, self.A]]
        got = self.run_page(self.LISTEN + f'const first = optiscanStrip.swap("{NEW}", 2); await until(20); said.push(await optiscanStrip.swap("{OLD}", 3), await first, told.at(-1));',
                            {"": self.A, "-edit": self.A, "optiscan-tab": "edit"}, opened, slow_open=30)
        self.assertEqual((got["said"], json.loads(got["kept"]["optiscan-strip"])["id"]), ([True, None, ["optiscan:opened", {"frame": 3}]], OLD))

    def test_the_dust_page_is_loaded_once_for_the_strip_shown_at_the_end(self):
        opened = [["POST", "/api/open", 200, self.B], ["POST", "/api/open", 200, self.C]]
        js = self.LISTEN + f'await optiscanStrip.swap("{NEW}", 2); await optiscanStrip.swap("{self.C["id"]}", 5); dispatchEvent(new CustomEvent("optiscan:frame", {{ detail: {{ frame: 5, saved: true }} }})); said.push(clicked.length); dispatchEvent(new CustomEvent("optiscan:frame", {{ detail: {{ frame: 5 }} }})); said.push(clicked.length);'
        got = self.run_page(js + 'await optiscanStrip.swap("x", 1); sessionStorage.setItem("optiscan-tab", "edit"); dispatchEvent(new CustomEvent("optiscan:frame", { detail: { frame: 1 } })); said.push(clicked.length);', {"": self.A, "optiscan-tab": "dust"}, [*opened, ["POST", "/api/open", 200, self.B]])
        self.assertEqual(got["said"], [0, 1, 1])  # not by a save, and nobody is taken back to Dust who has left it

    def test_the_next_strip_in_the_scanner_is_found_again_after_the_roll_was_worked_on(self):
        for aside, kept in (("true", "p"), ("false", None)):  # with a strip alone chosen all is as it was
            got = self.run_page(self.LISTEN + f'said.push(await optiscanStrip.swap("{OLD}", 1, {aside}));', {"": self.P, "optiscan-tab": "scan"}, [["POST", "/api/open", 200, self.A]])
            self.assertEqual((got["said"], (json.loads(got["kept"].get("optiscan-strip-scanner", "null")) or {}).get("id")), ([True], kept))

    def test_no_frame_of_another_strip_is_given_for_one_that_is_gone(self):
        js = self.LISTEN + 'const r = await fetch("/api/frame/3/density?level=2"); said.push(r.status, told, optiscanStrip.id ?? null); await fetch("/api/scan"); said.push(optiscanStrip.id);'
        got = self.run_page(js, {"": self.A}, [["GET", "/api/frame", 409, {"closed": OLD}, True], ["POST", "/api/open", 404, {}, True], ["GET", "/api/scan", 200, self.B]])
        self.assertEqual(got["said"], [409, [["optiscan:opened", {"frame": 1}]], None, NEW])  # the page reads all of the strip there is instead

    def test_a_strip_held_beside_leaves_the_page_with_its_own(self):
        got = self.run_page(f'said.push(await optiscanStrip.hold("{NEW}"), optiscanStrip.id);', {"": self.A}, [["POST", "/api/open", 200, self.B], ["GET", "/api/scan", 200, {"ready": True}]])
        self.assertEqual((got["said"], json.loads(got["calls"][0][2])), ([True, OLD], {"name": NEW, "beside": True}))


class Row(Several):
    """The frames of several strips in one row, and back (static/framelist.js, app/framelist.py)."""

    @unittest.skipIf(shutil.which("node") is None, "node is not installed")
    def test_there_and_back(self):
        strips = [("a", 6), ("b", 0), ("c,\u00e9 1", 3), ("d", None), ("e", 6)]
        js = f"""import {{ frameList }} from {json.dumps((STATIC / 'framelist.js').as_uri())};
            const strips = {json.dumps([{"id": s, "frames": None if n is None else [k + 2 for k in range(n)]} for s, n in strips])}, l = frameList(strips);
            console.log(JSON.stringify([l.row.map((p) => [p.strip, p.number]), l.row.map((p) => l.of(p.strip, p.number)), l.of("b", 1), l.at(0), l.at(16), l.at(7).label,
              [1, 9, 10, 15].map(l.text), frameList(strips.filter((s) => s.frames)).text(15)]));"""
        r = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        row, back, none, before, after, label, text, all_known = json.loads(r.stdout)
        self.assertEqual(row, [[s, n] for s, count in strips for n in range(1, (count or 0) + 1)])
        self.assertEqual(back, list(range(1, 16)))
        self.assertEqual((none, before, after, label), (0, None, None, 2))
        self.assertEqual((text, all_known), (["1", "9", "\u2026", "\u2026"], "15"))  # no number is told that may be another one once strip d is open

    def test_the_frames_are_told_before_a_strip_is_open(self):
        self.make(NEW)
        ask = lambda: self.ask("GET", f"/api/frames?strips={NEW},{OLD},gone,{OLD}")[1]["strips"]
        new, old, gone = ask()
        self.assertEqual((new["id"], new["frames"], old["frames"], gone["missing"]), (NEW, None, [1, 2, 3, 4, 5, 6], True))
        self.assertIsNone(self.ask("GET", f"/api/scan?scan={NEW}")[1].get("ready"))  # it was not opened for it
        self.open_strip(NEW)
        windows = self.ask("GET", f"/api/cut?scan={NEW}")[1]["windows"]
        self.assertEqual(self.ask("POST", f"/api/cut?scan={NEW}", {"windows": windows[:4]})[0], 200)
        self.until(lambda: self.ask("GET", f"/api/scan?scan={NEW}")[1], lambda s: s["ready"])
        self.assertEqual([len(s["frames"]) for s in ask()[:2]], [4, 6])
        server.Handler.scan = None
        server.Handler.desk.forget(self.scans.resolve() / NEW)
        self.assertEqual([len(s["frames"]) for s in ask()[:2]], [4, 6])  # from its files

    def test_a_correction_goes_by_the_strip_when_the_row_has_moved(self):
        """Frame 8 of the row is frame 2 of the second strip. The first is then cut into 4: the page that has not heard of it saves
        by strip and number, and the correction is where it was made."""
        self.make(NEW)
        self.open_strip(NEW)
        windows = self.ask("GET", f"/api/cut?scan={OLD}")[1]["windows"]
        self.ask("POST", f"/api/cut?scan={OLD}", {"windows": windows[:4]})
        self.assertEqual(self.ask("PUT", f"/api/frame/2/settings?scan={NEW}", SETTINGS)[0], 200)
        self.assertEqual(list(self.kept(NEW)["frames"]), ["2"])
        self.until(lambda: self.ask("GET", f"/api/scan?scan={OLD}")[1], lambda s: s["ready"])
        self.assertNotIn("2", {n for n, s in self.kept(OLD)["frames"].items() if s.get("brightness")})

    def test_the_rolls_window_is_told_the_strip_of_its_own_page(self):
        """Two pages, each with its strip: "open" of /api/rolls is that of the page that asks, not the one opened last."""
        self.make(NEW)
        self.open_strip(NEW)
        opened = lambda on: self.ask("GET", f"/api/rolls{on}")[1]["open"]
        self.assertEqual([opened(on) for on in (f"?scan={OLD}", f"?scan={NEW}", "", "?scan=-")], [OLD, NEW, NEW, None])
        self.assertEqual(self.ask("GET", "/api/rolls?scan=gone")[1]["closed"], "gone")  # opened again by the page (strip.js)
        status, said = self.ask("POST", "/api/rolls/new?scan=gone", {"name": "R", "strips": [NEW, OLD]})  # a change of a roll is of no strip
        self.assertEqual((status, said["rolls"][0]["strips"]), (200, [NEW, OLD]))
        self.assertEqual(self.ask("POST", "/api/rolls/change", {"id": said["id"], "notes": "x"})[0], 200)  # nor has it to name one
        # a picture of a strip that is open is that of the strip as it is edited now, whichever page shows it
        before = self.ask("GET", f"/api/rolls/frame.jpg?name={OLD}&n=1")[1]
        self.ask("PUT", f"/api/frame/1/settings?scan={OLD}", {"brightness": 40})
        self.assertNotEqual(self.ask("GET", f"/api/rolls/frame.jpg?name={OLD}&n=1")[1], before)

    def test_a_strip_deleted_for_good_leaves_its_roll_and_the_others_open(self):
        self.make(NEW)
        self.open_strip(NEW)
        self.ask("POST", "/api/rolls/new", {"name": "R", "strips": [OLD, NEW]})
        self.assertEqual(self.ask("POST", f"/api/project/delete?scan={OLD}", {"confirm": OLD})[0], 200)
        got = self.ask("GET", f"/api/rolls?scan={NEW}")[1]
        self.assertEqual((got["rolls"][0]["strips"], got["open"]), ([NEW], NEW))

    def test_held_beside_is_not_the_one_opened_last(self):
        self.make(NEW)
        self.assertEqual(self.ask("POST", "/api/open", {"name": NEW, "beside": True})[0], 200)
        self.assertEqual((server.Handler.scan.id, self.ask("GET", "/api/scan")[1]["id"]), (OLD, OLD))
        self.until(lambda: self.ask("GET", f"/api/scan?scan={NEW}")[1], lambda s: s["ready"])


class Sources(unittest.TestCase):
    def test_what_is_saved_names_the_strip_it_was_made_on(self):
        main, dust_page = (STATIC / "main.js").read_text(encoding="utf-8"), (STATIC / "dust.html").read_text(encoding="utf-8")
        send = main[main.index("async function send()"):main.index("function refreshThumb")]
        self.assertIn("open = state.scan", send)
        self.assertRegex(send, r"fetch\(`/api/frame/\$\{n\}/settings\?scan=\$\{encodeURIComponent\(open\.id\)\}.*\{ method: \"PUT\"")
        self.assertLess(dust_page.index('src="strip.js"'), dust_page.index('type="module"'))

    def test_no_picture_is_asked_for_without_the_strip(self):
        for path in [*STATIC.glob("*.js"), STATIC / "dust.html"]:
            for line in path.read_text(encoding="utf-8").splitlines():
                if re.search(r"/api/frame/[^ ]*thumb\.jpg", line) and not line.lstrip().startswith("//"):
                    self.assertRegex(line, r"optiscanStrip\.url\(|load\(", f"{path.name}: {line.strip()[:120]}")

    def test_without_several_strips_asked_for_nothing_is_added(self):
        many = (STATIC / "manystrips.js").read_text(encoding="utf-8")
        self.assertIn("if (asked.length) { window.optiscanMany = many; watch(); } else delete window.optiscanMany;", many)
        self.assertIn("if (start.strips?.length) {", many)
        for name in ("main.js", "export.js", "dust.html", "rollwork.js", "rollcopy.js"):  # and the windows ask for it with a way out
            for use in re.findall(r"optiscanMany.", (STATIC / name).read_text(encoding="utf-8")):
                self.assertIn(use[-1], "? )", name)

    def test_an_export_of_the_edit_window_is_of_the_strip_shown_there(self):
        js = (STATIC / "export.js").read_text(encoding="utf-8")
        self.assertIn("!places ? [{ on: optiscanStrip.id, frames: numbers }]", js)  # not of the strip the Export window saw last
        self.assertIn("run(null, scan.frames.filter((f) => ticked.has(f.number)).map((f) => placeOf(f.number)))", js)
