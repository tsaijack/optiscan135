# What a roll keeps for the strips that come, and one button that repairs

Local addition (Film-scanner, 2026-12-27), not upstream. Code: `app/rollkeeps.py`, `app/rollstart.py`, `app/mouldwork.py`, `app/dust.py`; page: `static/rolls.js`, `rollstart.js`, `mould.js`,
`rollwork.js`, `dust.html`. Tests: `tests/test_roll_remembers.py`, `test_read_infrared.py`, `test_mould.py`, `test_natural_switch.py`.

A strip scanned after the roll was set up came with the settings of a new scan, and had to be set up again by hand. Now the roll keeps what was said for all of it.

## In the file of the roll
`rolls/<id>.json` has two more keys, `"develop": "natural" | "classic"` and `"mould": true | false`. Not there: nobody said it, and new strips have what every new scan has (Natural, Repair mould off).
- **Written only by a press on a control for the whole roll**: `Natural for the whole roll` / `Classic for the whole roll` in Edit, `Use for whole roll` / `Turn off whole roll` in Dust. Never by trying it
  on one strip or one frame, never by looking, and never "as the strip before".
- An older program keeps the keys it does not know, and works on such a roll as before.
- Every act on a roll writes its values into the file as it is at that moment (`rolls.note`). It may have waited a minute for the open strips: a strip that joined meanwhile stays in the roll.

## Who follows
| | takes from the roll | unless |
|---|---|---|
| a strip that joins | Natural or Classic, with the start of the roll of that develop | a frame was corrected, or the strip was put on another develop or start by hand (`rollstart.untouched`) |
| a frame whose infrared has just been read, and the frames read before in a strip that joins | Repair mould, on or off | the person moved the switch in that frame |

- `"with_roll": true` in `roll-start.json`: the develop came from the roll, or the strip was in it already, tried by itself, when it was said for the whole roll, so the strip still counts as one nobody worked on, and goes with the next roll it comes into.
- `"roll": true` in the `mould` of a frame (`marks.json`): the switch is as the roll had it. The page always sends the switch along with the marks; `mould_set` says what the person did
  (`mouldwork.put`): `false` nothing, so a page that was opened before the press does not switch it back; `true` moved the switch; `"strength"` moved the strength alone, the switch stays as it is kept;
  `"none"`, `"roll"` an Undo gave the switch back to nobody or to the roll, which then has it as it says by now. The page is told whose it is (`"by"` in `marks/N`), and takes the switch anew whenever it
  is shown again, the row of strips changed or the whole roll was switched; the steps before that in its Undo then have it as it is now. Where only an Undo gave it back, the steps in which the person had set it keep that, for Redo.
- A search for the threads that is stopped is no word of the person: only a switch they had just turned on goes back to how it was, also in the steps of Undo made while it ran (the strength, a mark).
- A strip that is repaired or exported at the moment it joins follows when that has ended (tried every 3 s for 20 minutes), unless it was changed by hand meanwhile.
  Till then the file of the roll has it under `"late"`, with what its `roll-start.json` was, and the next start of the program looks there first (`rollstart.late`): so it follows after the program was closed too.
- Black and white and slides have no Natural and no Repair mould. A film that is called colour only after it joined does not go to the develop of the roll by itself.
- A strip that joins while its frames are read or repaired: the frames read from then on have Repair mould as the new roll, the others follow when the work has ended, and those that were repaired the
  other way are said to be repaired again. All of them the old way till the end would be no gain: then every one would have to be repaired again. The page takes the switch anew when the work has ended.
- `Use for whole roll` and `Turn off whole roll` cannot be pressed while frames of the roll are read or repaired, and the program refuses it too (409): one half would be done one way and one half the other.
  Nor does a reading or repair begin while they are at work (`mouldwork.pressing`).
- Order of the locks: written at `rolls._changing`, the last of them. A press writes the roll first and then takes the marks of each strip; a reading asks the roll with its marks held. So none of the two
  misses the other, and with the lock of the rolls held nothing waits for another: a strip joins (`rolls._joined`) after it was given back.
- Brightness, contrast, filters, detail, colour noise, the cut, the marks and the strength of Repair mould stay with the frame.

## What the page says
- Scan, below `New strips go to`: `They start with: Natural · roll colours · Repair mould`, only what is the case; nothing for slides, and no Repair mould where no infrared is scanned.
- Edit: the button for the whole roll is there when a strip differs or the roll has not been told yet, so also with one strip. Below it, before the press: `6 repaired frames will have to be repaired again.`
- The lines of state (`docs/roll-state.md`) end with `Also for strips that come later.`, and Repair mould says `On for the whole roll`, `Used in each frame when it is repaired`, or, below the frames that are named because they do not have it, `Used in the other frames when they are repaired`, as long as frames of it are not read: a count of those that have it already would read
  as if the press had done nothing. Of frames that are not read `Repaired` says `Not repaired yet. Repair reads the infrared first`, so that nobody thinks `Read` has to be pressed before.

## One button repairs
`Repair N frames` reads the infrared of the frames nobody has read, which also gives them Repair mould as the roll has it, and repairs them, frame after frame. N counts the unread ones. `Read N new frames` stays, for
who wants to look at the marks first. Nothing begins without a press, and a strip that joins after it is not taken in.
- `Stop` works in every step; what was read stays read and files are whole or not there.
- A frame that cannot be read or repaired is noted with its reason and the next one is gone on to.
- Marks made by hand on another cut of the frame are not put aside by it: that frame is left, and says so.
- `Repair this frame` is as before: it reads nothing.
- In Dust everything for the whole roll stands in one box at the top, the tools for one frame below. A strip that is in no roll has the same box as `Whole strip`; there Repair mould is for the frames that are read, as nothing could keep it for the others.
