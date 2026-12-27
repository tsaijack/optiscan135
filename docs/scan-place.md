# Where the scans are kept

Local addition (Film-scanner, 2026-12-27), not upstream. Code: `app/places.py`, `scanner.away`, `Handler.scans_folder`; page: `static/places.js`, `prefs.js`. Tests: `tests/test_places.py`, `test_disk_away.py`.

**A place is a whole scans folder** (strips, `rolls/`, `editor.json`, calibration) and the editor works in one at a time. So a roll lies in one place only.

## Another place
- `Change…` in the Scan window, or `Open` beside a place used before. Nothing is moved or copied: a roll stays where it was begun, and the next strip goes into a roll of the new place.
- Refused while the scanner works, and while a strip is opened, repaired or exported.
- A folder picked in the dialog that holds other things gets a folder `OptiScan` of its own in it.
- Refused: the archive of a roll and every folder in it (a list `archive….json` with `darkroom/` beside it). `Open archived roll…` brings its scans back instead. The program does not start with such a folder either (`--scans`, `--scans-file`).
- Refused, however it is named: the folder of one strip, and a folder inside the scans folder in use.
- A refusal changes nothing: what is known of the folder is forgotten (`places.anew`) only when the change is made, and a folder made to try it is taken away again.
- One change at a time (`Handler.place_lock`): of two windows the second goes on from where the first one went. No lock is held while the dialog is open. The order: `place_lock`, `finish.lock`, then the lock of the station, of `places` or of the desk, one after the other; `handed_lock` only when those are given back.
- The settings go along, but for the roll that new strips go to. What was there is kept as `editor-before.json`. A window made before the change writes nothing into the new place (`?place=` of `PUT /api/prefs`), and loads itself again.
- The frames found by the last preview are forgotten: it lies in the place left behind.

## The disk is away
- Away: a folder that was in use and is not there, or is there without `editor.json` and `rolls/` (another disk under the same letter). Nothing is made in it, and no pass begins.
- The editor starts all the same. The Scan window says it and offers `Scan to this computer`; it never goes there by itself, for a roll would then go on as another roll elsewhere unnoticed.
- The page looks every 5 seconds and goes on by itself when the disk is back.
- The settings are kept a second time beside the list of places, at the start and with every change, for this case. Without that copy a place begins with settings of its own, and those do not go along to the others.
- A file that cannot be read is never taken for empty and written over (`jsonfile.kept`).

## What keeps it
| started with | the folder | the places used |
|---|---|---|
| `--scans-file FILE` | `FILE`, one path; written by `Change…` | `<FILE>-places.json` and `<FILE>-choices.json` beside it |
| `--scans DIR` | `DIR` at every start; `Change…` holds until the program is closed | in memory |
| the application | `settings.json` | `settings-places.json`, `settings-choices.json` |

The room is a guess: what is free less 5 GB, by the mean size of the last 8 strips there (3.1 GB when there are none).
