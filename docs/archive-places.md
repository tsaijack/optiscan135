# The archive of a roll: two places, the original scans, and opened again

Local addition (Film-scanner, 2026-12-27), not upstream. "Archive roll…" on the Rolls page; the program is `app/finish.py`, the files `app/parcel.py`,
the scans `app/scankeep.py`, the page `app/static/finish.js` and `archived.js`.

## Two places

| Place | Setting in editor.json | What goes there |
|---|---|---|
| Pictures | `roll-exports` `{"folder"}` | the finished pictures, the contact sheet, earlier exports. The same folder as in the Export window |
| Archive | `roll-archive` `{"folder"}` | everything else, and the contact sheet once more. None chosen: the folder of the pictures, all in one as before |

```
<pictures>/<Roll>/  jpeg/NAME.jpg   contact-sheet.jpg   earlier exports/<strip>/...
<archive>/<Roll>/   dng/NAME.dng    infrared/NAME.tif   darkroom-notes.txt   contact-sheet.jpg
                    darkroom/<strip>/   scan.json, cut.json, edit.json, dust-marks/marks.json ... byte for byte
                    scans/              the original scans, when "Keep the original scans too" is ticked (it is, each time)
                    archive.json        the list: every file, its size, its SHA-256; of the scans the time too (nanoseconds)
```

Nothing is written over. Another state of the same roll gets `NAME-v2`, `darkroom-notes-v2.txt`, `archive-v2.json`, `darkroom (2)`, `scans (2)`; a pass that is
the same in `scans (2)` is a second name of the same file (hard link) and takes no room. The list with the highest number is the newest. A list is
written last: an archive that was not finished has none, or its earlier one.

## What of the scans is kept

Every file of the strips and of the previews they need (`clearing.needed_by`), but not what the program makes again (`clearing.remakeable`, about a third)
and not `export/`, which is in "earlier exports". With `rolls/<id>.json`, `editor.json` and the calibration beside them, `scans` is a scans folder of its own: a
program without "Open archived roll" can open it as it is.

A copy is written under another name, forced to the disk, given the time of the source and renamed; then source and copy are both read from the disk
itself (not from the memory of Windows) and their checksums compared. The repairs hang on the exact times of the passes, so a disk that rounds times (exFAT,
FAT) is refused for the scans, with the reason; without the tick it can be used. While the scanner is busy the copying waits.

## Before the scans go to the Recycle Bin

All that `finish.py` asked before, and: every file of the archive, the scans too, is read again from the disk; its checksum and, for a scan, its time must be
those written down. Every file of the strips, and of the previews when they were copied, must have the size and time it had when the archive was made, none more and none
less, whether the scans are kept or not: so a repair, a mark or a frame looked at since is noticed too. A change in `app-cache` and in `dust-marks/infrared-N.*` does not
count, these are made anew whenever they do not fit; but `auto-crop*` does, and `meta-*` and `preview-*` where they would come out otherwise (a strip whose preview is
gone, `clearing.remakeable`). The file of the roll (name, notes, order of the strips...) must say what it said when it was archived. It is asked once more before the roll is
taken from the list: changed while the strips went, it stays, with what came into it since.

The previews that were copied go with the strips, after them. One stays when another scan needs it, when the scanner may still scan from it (`Station.built_on`, or it is the newest
one), when it is in another roll, or when exported files lie in it; the page says which and why. When the original scans are not kept, no preview goes: it is in no archive.
"Delete old previews" takes it later, as before.

A file that cannot be read just now (something holds it, its disk is away) is not an empty one (`jsonfile.look`, `jsonfile.kept`). The chosen folders in `editor.json`:
nothing is exported or archived to another place instead. The file of a roll: no preview goes that may be in it. `exports.json`: it is not written over.

## Opened again

"Open archived roll…" lists the archives at the two places, or takes another folder. The scans are put together in `.from-archive-…` inside the scans folder, checked by the
list, and only then renamed to their places, previews first. A strip that is there already is taken when it is the same to the byte, else the whole is refused; a
preview that is there with the same pass is taken as it is, and the page says when it was worked on since. While this goes on nobody can delete a preview or strip of the
archive, and all have to be there at the end. A strip that is in another roll by now is not taken out of it: the opening is refused and names the roll. When the roll itself is still in the
list, since only a part of its strips had gone, they come into it, and its name and notes stay as they are now. The roll says "from the archive" (`"archived"` in its file).
When the newest `archive….json` cannot be read just now, the one before it is not taken instead; nor is a roll opened while the file of any roll cannot be read, since a strip might be in it.
A single strip in an archive is not opened, by `Folder…`, by its path or for the repair of a roll (`places.refused`): edits, marks and repairs would be written into the archive.
The archive is only read. Archived again, what is the same is only checked. While a roll is archived or brought back, another scans folder cannot be chosen.

## The infrared

`infrared/NAME.tif`: 16 bits, one channel, without loss (`optiscan/picture/irtiff.py`), about 16 MB a frame. The samples are those of `infrared.raw`, rows are lines of the
pass, neither moved nor turned: the window of the frame with up to 300 lines and 60 pixels around it. In ImageDescription (JSON):

| Name | What |
|---|---|
| `window` | first line, line after, first pixel, pixel after of the frame in the pass |
| `first` | line and pixel of the pass that the first sample is |
| `mirror`, `rotation` | how the DNG is turned over and turned |
| `colour_lines` | how many lines later red, green and blue of a line come in the pass |
| `place`, `bent`, `laid_on` | where the infrared lies on the colours (`irmarks.place`, `irmarks.bend` at every 15th line, and the lines and pixels they count over); `null`: too little dust to tell |
| `scanned` | `infrared.json` of the strip |

`parcel.laid(bytes)` gives the infrared on the window of the frame. Archives from before 2026-12-27 have a JPEG instead; `irjpeg.read` reads it.
