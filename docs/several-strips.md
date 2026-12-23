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

## Left as it was

- Straighten, and deleting a strip, still wait until the scanner is at rest.
- The scanner adds frames to the strip before until **New strip** is pressed (`Station._strip_root`).
