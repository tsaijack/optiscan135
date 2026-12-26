# A line that stays: on which frames of the roll a control holds

Local addition (Film-scanner, 2026-12-26), not upstream. Code: `app/rollstate.py`, `app/static/rollstate.js`; tests: `tests/test_roll_state.py`.

What was said after a press on a control for the whole roll was gone with the next click, and a frame that was left out was left out without a word. Now each of
these controls has one line below it for as long as a roll is shown: a dot, on how many frames it holds, and which frames it does not hold for and why.

| Where | Line |
|---|---|
| Edit, below `Develop` | `Natural: all 36 frames` / `Classic: 30 of 36 frames`, of the develop the frame shown has |
| Edit, below `Start colours` | `Roll colours: 34 of 36 frames`; not there while the roll has no start |
| Edit, below the copy buttons | `Same corrections as this frame: 36 of 36` |
| Dust, below `Repair mould` | `On for 30 of 36 frames`, or `On for the whole roll` while some are not read yet (`docs/roll-remembers.md`), and a blue `M` on the pictures of those frames, of every strip |
| Dust, below `Repair all` | `Repaired: 34 of 36 frames` |
| Export, above `Export` | `Exported: 34 of 36 frames` |

Dot: green, all frames; amber, some; grey, none. Below it one line for each reason: `Strips 1-3 and frame 22: not yet`. The words of the reasons are in `WHY`, in the order
in which they are said. A strip alone, without a roll, has none of this.

## Where it comes from
- `GET /api/rolls/state?strip=&of=develop,colours,copy,mould,repair,export&frame=` works it out from the files each time. **Nothing remembers that a button was pressed**, so
  it is right after the page is loaded anew, after the program was started again and when a strip joins. The page shows the words as they come and counts nothing itself.
- **Nothing is written and no strip is opened.** One that is open is asked; of any other the files are read (`at_rest`), with the numbers its last opening left in `app-cache`. One
  nobody has opened yet is `still being opened`, and the page asks again after two seconds. One whose opening failed is `could not be opened`: its frames count as not done, and the page does
  not go on asking for it. `Look` is a copy of the record of the marks, made under its lock, with a `save` that does nothing.
- The judgements are not made anew: whether a repair counts is `dust.Marks.is_current`, as for `Repair all`; whether an export does is `rollfolder.judged`, as in the window `Archive roll`.
- The keys of the repairs and exports take long the first time (7 strips, 39 frames: 0.5 s and 0.2 s). They are kept until a file they hang on has another time or size (`_stamp`): 8 ms.
- The page asks when a frame or a strip comes, a correction was saved (not while a slider is dragged), a repair, a reading or an export went on, and when a window is shown again; only for the lines of
  the window shown. While the answer is on its way the words are pale.

## What is not a matter of course
- **Black and white film and slides are not counted as Classic**: they have no choice (`film_of`). The button `Natural for the whole roll` counts only strips it turns (`turns` in `rollstart.about`).
- `too few threads, the ordinary repair is used`: said of such a frame whether the switch is still on or was moved off since. The page moves it off by itself only right after the person switched it on in that frame.
- `Repair mould changed since`, `marks changed since` and `colours or cut changed since` are told apart by what was noted with the repair. The last can also be a newer version of the develop.
- `only what you marked`: repaired, but the infrared of the frame was not read. It is counted, and the dot is amber.
- **A repair that failed is noted in the frame's record** (`repair_failed` in `marks.json`: why, and the key of what was to be repaired), so the reason is still there after a restart. It goes with a repair that
  works, and does not count once the marks are others.
- `Exported` knows of the files the program wrote for this roll and that are still where they were. The DNG alone is `only the DNG, no picture`: a changed picture does not make it old.
- `Copy` leaves brightness, contrast and filters alone in a frame on the other develop: `keep their own brightness, contrast and filters`. The question before it says so too.
