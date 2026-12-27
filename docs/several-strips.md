# Several strips open at once

Local addition (Film-scanner, 2026-12-24), not upstream. Made and measured with the simulated driver.

## How it works

- **Several strips are open** (`app/desk.py`, `Handler.desk`): at most `KEEP`, the one asked for longest ago is let go first,
  never one that is being opened, repaired, searched or exported. The pictures of a strip nobody asked for in `REST`
  seconds go from memory (`Scan.rest`) and are read back from its cache when they are wanted. `Handler.scan` is the strip opened last.
- **Every request says which strip**: `scan=` in its address, the key upstream used for its own guard, now looked at in one place
  (`Handler.strip`, called by `route`; `self.scan` is the strip of the request from there on). The page adds it to every request by
  itself (`static/strip.js`). It is the folder's name, or the whole path for a strip kept elsewhere (`Scan.id`).
- **A save carries the strip it was made on** (`state.scan.id`, `cutOf` in cut.js, the address of `dust.html`), not the one the page
  shows by then. A strip that is not open is answered 409 with `closed` and nothing is written; the page opens it again and asks
  once more. A request that names none is about the strip opened last, as other programs send it; a *change* that names none is refused while several are open.
- **Opening a strip that is open already gives the same object** (`desk.same`), so its export and its repair are found again.
- **The marks of every strip that is open** are kept (`dust.open_still`): one record, one set of locks and one job for a folder.
- **A pass that ends** while another strip is edited only shows a line in the bar at the top, with a button. In the Scan window it opens in place, as before.
- **New strip** no longer closes the strip that was scanned: it stays open for editing.
- **After an Eject the next Preview begins a new strip** (`app/nextstrip.py`, `Station._film_now`; 2026-12-26). Until that preview is made *Same strip again*, below Preview,
  says that it is the same one: its frames then add to the strip as before. It holds for every way out of the scanner: the button of the page or of the scanner, a holder
  found gone, a holder loaded anew. Only what the next frames add to changes; no strip is closed and the page is not loaded anew. A scanner fed by hand has no part in it.
- **The windows follow the scanner's roll** (`follow` in rolls.js): a strip shown that is in the roll of "New strips go to" brings that whole roll, but not over a roll, or a
  strip alone, that was chosen on the Rolls page. Back from Scan the frame looked at before is shown again (`optiscanStrip.place`).
- **The bar says what the scanner does** (`static/nextstrip.js`); its button shows Scan and brings the strip in the scanner in place (`optiscanStrip.come`).
- **Frames of several strips in one row**: `app/framelist.py` (`GET /api/frames?strips=a,b,c`) and `static/framelist.js`. A frame is its strip and
  its number there; the number in the row, 1 to 42, is only for showing, since it moves when a strip before it is cut anew.

## A roll in the windows

A roll chosen on the Rolls page is worked on whole: Cut, Edit, Dust and Export show the frames of all its strips in one row, numbered through. A
strip chosen there is worked on alone, as before, and without a roll nothing of this is on the page. `rolls.js` (`row`) says which strips
(`setRow` of `static/manystrips.js`), also when the roll changes while its row is shown: a strip joins it, leaves it or is
deleted, or the roll is undone. The strip whose frame is worked on is never exchanged by that; one that is taken out of the roll goes on alone.

- **One strip at a time underneath.** The page works on the strip of the frame chosen. A click on a frame of another strip, or an arrow key past
  the last frame, saves everything, waits for a cut on its way and brings that strip in place (`optiscanStrip.swap`). So every
  function of the windows stays as upstream wrote it, and none can reach another strip.
- **The frame clicked last is the one shown.** Clicks made while a strip is on its way are kept (`swap`, `missed`); a strip that was passed over is not shown at all.
- **Two strips for a moment.** While the next one comes, the frames in the page are still those of the one before: `optiscanShows()` (main.js) is
  the strip of the frames there, `optiscanStrip.id` the one that comes. Pictures, numbers and boxes go by the first, and a request for a
  frame says its strip itself. Code that asks for a frame by its number alone gets that of the wrong strip here.
- **No number that is not sure.** After a strip whose frames nobody knows yet (never opened) the numbers are shown as "…" until it is open.
- **Repair 6 frames, Read 6 new frames** (Dust) are of the whole roll, with the same words as for one strip. The number is what is left to do (`to_repair`, `infrared_read` of
  `GET /api/dust/states`); what is done is passed over. Repair reads the infrared first where nobody has (`docs/roll-remembers.md`), and its number counts those frames. "This strip only" is there when what is left lies on more strips. `app/rollwork.py` does one strip after the other as the buttons do for one strip, in the program, so it goes on
  whichever strip is looked at and when the page is loaded anew; not when the program ends. `GET /api/rolls/work` says how far it is. Stop ends it, also the
  Stop of the strip in work.
- **A word on the label of each strip**, only what is next in that window. Dust: `6 to repair`, the part of that strip of the number on the button (`left` in `rollwork.js`), or a
  tick; no word where a frame was not read, or nothing is known. Edit: `new` till a frame of the strip was shown large, in any window but Scan, where a scan just made comes by itself.
  Which ones are new is in `new-strips.json` in the scans folder (`rolls.unseen`): only scans made since there is this file, and it is of no scan and no roll, so looking changes neither.
- **Export** sends a request for each strip, one after another, from the page; Stop ends it after the frame in work (`POST /api/export/stop`). A page loaded anew goes
  on with the strips left (`sessionStorage`), a page that is closed does not. A strip that cannot be exported stops no other: `FAILED: strip 2 (why)` is said at the end. Files are named by the number on the strip; a box in Export
  puts the number in the row before it. What has no folder of its own goes into one with the name of the roll (`app/rollfolder.py`).
- **Copy to all frames of the roll** (`static/rollcopy.js`), an icon, is beside "Copy to all frames", which stays of the one strip. It asks first and can be taken back.
- Of the strip of the frame chosen only: the kind of film, **Start colours** (but for Roll: `roll-start.md`), Auto crop.
- For a roll of more than `KEEP` - 2 strips the program holds as many as it has (`Desk.room`), up to `MOST`. Tried with a small `KEEP`, not with so long a roll.

## Memory and time

7 strips, 42 frames of 3600 dpi, Ryzen AI 9 HX 370, 2026-12-24, previews in the cache. Opening one: 0.3 to 0.6 s, all 3.2 s (4 s for a strip without a
cache); the 42 small pictures 2.8 s; to the next strip 0.2 to 0.9 s.

| the editor holds in RAM | MB |
|---|---|
| nothing open | 50 |
| 7 strips, every frame developed | 1000 (1400 while they open) |
| the same, 5 of them at rest | 330 |
| the repair model, on the display chip / on the processor | + 1100 / + 700 |

A frame of a strip at rest is there again in 0.3 s. So `KEEP` is 9 (a roll of 7, the next preview and its scan) and strips
rest after `REST` = 20 s, but the `AWAKE` = 2 asked for last. Not measured on an i5-1345U with 16 GB.

## Does heavy work hold the scanner up?

The thread that reads the scanner is in the same process, so whatever keeps Python to itself keeps that thread waiting. Simulated
driver at the fastest real rate (exposure 1, 16.7 MB/s), same PC, 2026-12-24, one run each. Longest wait in ms:

| work during the pass | 24 processors | after loading the model at the start | 4 processors, repair on the processor |
|---|---|---|---|
| none | 19 | 34 | 34 |
| Repair all | 1346 | 34 | 377 |
| infrared of a frame | 612 | 612 | 627 |
| crops at full size | 34 | 34 | 315 |
| export | 580 | 565 | 158 |
| between the phases, work still ending | 34 | 34 | 815 |

The model is therefore loaded and run once when the editor starts (`dust.warm`). 0.8 s at this rate is 14 MB; the registers lay
out about 32 MB for the scanner's line buffers (`session.buffer_layout`; worked out from them, not measured). No real pass
was run under this load.

## Left as it was

- Straighten, and deleting a strip, still wait until the scanner is at rest.
