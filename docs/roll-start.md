# One start of the colours for a roll

Local addition (Film-scanner, 2026-12-24), not upstream. Code: `app/rollstart.py`, `app/static/rollstart.js`; tests: `tests/test_roll_start.py`.

Every strip measures where its colours start by itself (`develop.measure_auto`): its base, its densest place, the grey line of the film and
the exposure. Two strips of one film with other pictures on them start differently. Edit has a third choice, **Roll**, beside Measured and Standard when a
roll is chosen: one start for all its strips, measured from the frames ticked in the filmstrip.

## Which frame starts from what
- The roll's file says which start its strips take. **Each strip keeps what its frames are developed with** in `roll-start.json` in its own folder. So a
  strip taken out of the roll, a roll undone or a roll measured again elsewhere changes no picture.
- A frame that was corrected (any slider, filter, range or curve; not a turn, a cut or the place looked at) stays on the start it was corrected on. The frames of
  one strip can so start from different ones: `Scan.numbers_of(n)` instead of `Scan.numbers`. Everything that develops a frame asks for that.
- Filters (CMY) belong to the start they were set on. They are put by when the frame gets another one and come back with the old one.
- Measured or Standard takes the whole strip off the start of the roll. Roll brings back what was: also which of the two the frames were on that never had
  the roll's start (`back`, with `own`). Filters set meanwhile on Standard or Measured stay with that one.
- A strip that joins the roll takes its start when it joins, but for the corrected frames.
- Without `roll-start.json` nothing is different, to the byte.

## A start
`{"key", "method", "version", "numbers", "frames", "strips", "made"}`. The key is a hash of method, version and numbers: the same frames give the same key, and
nothing changes. **Another way to measure is one more entry in `rollstart.METHODS`**: a name, a version, and a function from the pictures to the numbers
`develop.measure` takes for a strip (`auto`, `low`, `high`, `balance`, `exposure`). One whose picture is not made from such numbers needs a change in
`develop` and `gl.js` too. The page asks for `DEFAULT_METHOD`; it has no choice of method yet.

The frames of all strips are put together as they are: a scan's samples are reckoned back to one exposure already (base of the same film at exposure 3.1 to 8 and in its
preview at 1 to 1.5: within 4 %). Bringing each strip to its own base first was tried and left out: a strip without a clear place reads its base up to 0.35 of density wrong.

## The plots while frames are ticked
Red against green and blue against green, as density above the film base: up to 240 places of each ticked frame (4000 in all), and the line on which a place
comes out grey. The line is the table `balance` of the start that Apply gives (`rollstart.line`), not a fit of its own: `measure` does both, and Apply takes what was measured for the
line (`Samples`). Each frame is read once while the person chooses (1.4 MB a frame) and let go at Cancel or Apply, or after five minutes without a question.
A tick redraws the points at once (5 ms); the line follows in 0.25 s with 6 frames, 0.45 with 12, about 1.2 with 36, and is pale until then. Ticks made meanwhile are measured
together. The line of red need not go through the middle of the points: `develop.own_line` takes red halfway only.

## Undo
One step back for the roll: the last of Measure, Apply to all frames, Roll for a strip and for one frame. It is kept in the files, so it works after the program was started
anew. Frames corrected since stay as they are. Two files of a strip change together (`edit.json`, `roll-start.json`): the new filters stand in the
second until the first has them, and `mend` ends a change that was cut off.

## When it is given
`_change` writes a strip and has it opened anew (`Handler.recut`). Strips at work (export, repair, being opened) refuse the whole act before anything is written. The first opening
after it measures black, white, shift and pivot of each frame (about 2 s for six); then they are in `app-cache/meta-roll-*.json`.
