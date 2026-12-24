# Several strips open at once

Local addition (Film-scanner, 2026-12-24), not upstream. Tried with the simulated driver only, not yet with a real strip.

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
- **Frames of several strips in one row**: `app/framelist.py` (`GET /api/frames?strips=a,b,c`) and `static/framelist.js`. A frame is its strip and
  its number there; the number in the row, 1 to 42, is only for showing, since it moves when a strip before it is cut anew.

## Several strips on the page

`?strips=a,b,c` in the address of the page (each name percent-encoded) shows the frames of these strips together, numbered 1 to 42
(`static/manystrips.js`). Without it nothing of this is there. The page still works on one strip at a time, that of the frame
chosen: a click on a frame of another strip, or an arrow key past the last frame, saves everything, waits for a cut on its way and
brings that strip in place (`optiscanStrip.swap`). So every function of the windows stays as upstream wrote it, and none can reach
another strip. Export takes the whole row and sends a request for each strip, one after another.

Not over the whole row, but for the strip of the frame chosen: **Copy to all frames**, **Repair all**, **Read all frames**, the kind of
film, **Start colours**, Auto crop. Dust shows its signs (repaired, infrared read) for that strip only. Files are named by the
number on the strip, not the number in the row. An export over several strips goes on from strip to strip only while the page is open.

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
- The scanner adds frames to the strip before until **New strip** is pressed (`Station._strip_root`).
