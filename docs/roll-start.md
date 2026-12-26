# One start of the colours for a roll, and Natural beside Classic

Local addition (Film-scanner, 2026-12-24; Natural 2026-12-26), not upstream. Code: `app/rollstart.py`, `app/static/rollstart.js`; tests: `tests/test_roll_start.py`,
`tests/test_natural_switch.py`.

Every strip measures where its colours start by itself (`develop.measure_auto`): its base, its densest place, the grey line of the film and
the exposure. Two strips of one film with other pictures on them start differently. Edit has a second choice, **Roll**, beside Measured when a
roll is chosen: one start for all its strips, measured from the frames ticked in the filmstrip.

## Which frame starts from what
- The roll's file says which start its strips take. **Each strip keeps what its frames are developed with** in `roll-start.json` in its own folder. So a
  strip taken out of the roll, a roll undone or a roll measured again elsewhere changes no picture.
- A frame that was corrected (any slider, filter, range or curve; not a turn, a cut or the place looked at) stays on the start it was corrected on. The frames of
  one strip can so start from different ones: `Scan.numbers_of(n)` instead of `Scan.numbers`. Everything that develops a frame asks for that.
- Filters (CMY) belong to the start they were set on. They are put by when the frame gets another one and come back with the old one.
- Measured takes the whole strip off the start of the roll. Roll brings back what was (`back`, with `own`). Filters set meanwhile on Measured stay with that.
- **Standard is not in the page any more** (upstream has it; its calculation, `Scan.own` and `set_own_line`, is untouched). A strip that was on it (`film-line.json`
  with `own: false`; or without that file and with a filter set on a frame) opens as it was, with nothing lit in Start colours. Measured moves it, and there is no button back; the
  filters set on Standard stay in `film-line.json`. The row is not shown when Measured is the only choice and the strip is on it.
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

## Natural and Classic
`Develop` in Edit says which of the two makes the picture: Classic (`chain.py`) or Natural (`natural.py`, made from `design/natural-develop.md` of the project). It is not a
setting of its own: **the method of a frame's start says it** (`METHOD_OF`), so everything that asks `Scan.numbers_of(n)` is right by itself. `numbers["pipeline"] == "natural"`
is what `develop` looks at.
- `""` is the strip's own start in Classic, `own-natural` its own in Natural. The numbers of the second are measured when the strip is opened (`Start.settle`) and again when its
  cut or `natural.VERSION` changed. A start of a roll has a `twin`, the other develop measured from the same frames; a roll from before gets one when it is first needed.
- `turn` changes a strip, or every strip of the roll. Filters are put by for each start as before, **brightness and contrast for each develop** (`tone`). Saturation, ranges,
  curves and Detail belong to both.
- **A strip has two sides, and every act is done to both.** `left` holds what `roll`, `stay`, `back` and `undo` are in the other develop. The first turn makes it: for each start
  its twin, or the strip's own where it has none (`_new_view`). After that a turn only changes the two over, so there and back is exactly what it was; and Measured, Roll, the
  frames chosen again and Undo are worked out a second time for the other side (`_act`). A frame corrected in Classic alone keeps its start there and not in Natural.
- **No act on a start changes the develop of a strip**: of a roll whose strips are not all in one develop each takes the twin of its own. One the start could not be measured
  for stays as it is. A strip that joins the roll and was not worked on yet takes the develop that was said for the whole roll; any other keeps its own (`docs/roll-remembers.md`).
- A film that is not a colour negative is never turned. One that was on Natural and is then called black and white or a slide is shown as Classic, but `edit.json` goes on
  holding Natural's settings: what is corrected meanwhile is Natural's when it is a colour film again. So `developed(doc)`, not what is shown, says whose filters these are.
- The filters of Measured and Standard (`film-line.json`) are Classic's. When Roll or Undo changes which of the two it is while the strip is on Natural, `on_own` changes over what
  is put by for Classic and leaves the filters in use alone.
- Nothing is written for a strip nobody has turned: Classic without `roll-start.json` is the same to the byte, and so are the names of what is kept (`frame_key`, `Scan.read_by`).
- `Auto neutral` (0 to 100, 50) is a setting of the frame like the others, for Natural only.
- **What a new scan starts with is one constant, `rollstart.NEW_DEVELOP`** (Natural since 2026-12-26). `scan.json` of a new scan says so (`newscan.py`), whatever film it is; only a colour
  negative is developed with it (`first`). A scan without that line is Classic: all those from before stay as they are.
- Slides and black and white film take neither: the row is not shown, and what was chosen is kept for when the film is colour again.
- On how many frames of the roll each of the two, and the start of the roll, holds is said by a line below the control (`docs/roll-state.md`). `Natural for the whole roll` stands below that line
  and counts only the strips it can turn: black and white film and slides were counted as Classic before, and the button then did nothing.
- The page gets the density of Natural as 16 bit over `natural.SENT` with the place of the frame in it (`Scan.packed`, header `X-Span`); `gl.js` does the rest, checked by `/?check`.
- The plots show the three greys the line was drawn through (a hollow one had hardly any grey and was not counted), the line of the film without them (dashed), and a `!` on frames that stand apart from the others.

## Undo
One step back for the roll: the last of Measure, Apply to all frames, Roll for a strip and for one frame. It is kept in the files, so it works after the program was started
anew. Frames corrected since stay as they are. Two files of a strip change together (`edit.json`, `roll-start.json`): the new filters stand in the
second until the first has them, and `mend` ends a change that was cut off.

## When it is given
`_change` writes a strip and has it opened anew (`Handler.recut`). Strips at work (export, repair, being opened) refuse the whole act before anything is written. The first opening
after it measures black, white, shift and pivot of each frame (about 2 s for six); then they are in `app-cache/meta-roll-*.json`.
