# Mould threads: lifted instead of painted over

Local addition of this fork (2026-12-25), not upstream. Code: `optiscan/mould.py` (what is found in a frame),
`app/mouldwork.py` (the record, the repair, the requests), `app/static/mould.js` (the page). Not in `optiscan/picture`: the files
there that develop a frame are part of the key it is kept under, and a frame repaired before stays "Repaired" as long as its switch is off. Hooks in `app/dust.py`, `app/static/dust.html`,
`rollfolder.key`, `clearing.py`.

## Why
A web of threads is one place for `irmarks.py`, taken as dark as its darkest point and out to where it holds back 3 %. On an old mouldy
negative that was 44 % of a pearl necklace for the model to invent, while 10 % of its pixels hold back 7 % or more. The threads let most of
the light through: the picture under them can be brought back.

## What is done
1. The infrared says where. The threads hold back the same share of red, green and blue, 1.17 to 1.27 times what the infrared loses (log)
   on four frames of three strips; it is measured on every frame. Too few threads to measure: the ordinary repair.
2. Every pixel gets back what the infrared says, not beyond the clearest film within 4 pixels.
3. What is left of a thread is measured in the colours: darker on the negative than both sides, within 2 pixels of a thread of the infrared, at
   most twice what the infrared says.
   Beside a small spot nothing is made clearer than the clearest film near: else its rim is lifted too much and a brown dot stays.
4. The model paints what is thick, holds back 30 % or more, is a spot (darker than the film around in every direction), or is still off after
   the lifting. Mould and dust are not told apart. Where the web is dense the limits are higher: there the model would invent the picture.

## Measured
How much of the middling threads was still seen, as scanned = 100 %:

| | ordinary repair | lifted | painted by the model, before and now |
|---|---|---|---|
| face | 87 % | 30 % | 9.5 -> 1.2 % |
| necklace | 61 % | 24 % | 44.5 -> 8.9 % |
| wall | 83 % | 15 % | 8.2 -> 2.1 % |
| three pieces of another strip, settings frozen | 85 to 93 % | 19 to 28 % | 0.5 to 10.8 -> 0.3 to 2.6 % |
| two whole frames of two more strips | 38 and 74 % | 22 and 23 % | 5.5 -> 1.0 % |

That was the trial. As it is built (threads looked at along their own direction, not in twelve), on two whole frames:

| | threads seen, faint / middling / strong: before | now | specks left, before and now |
|---|---|---|---|
| the frame of the necklace | 97 / 73 / 18 % | 17 / 16 / 4 % | 2 and 5 of 347 |
| a group of six | 32 / 22 / 6 % | 25 / 19 / 5 % | 2 and 1 of 300 |

Real mould and 112 real specks laid over clean film: off by 7.2 of 255 against 8.8 and 10.1; specks missed 17 against 19.
From 125 % of the measured strength dark threads begin to show; at 150 % they are plain.

## What it does not do
- Dye that mould has eaten (yellow spots): the infrared hardly shows it.
- In the densest web a red place may lie on something that matters: Erase it once, and it is lifted only.
- The faintest threads stay to a third or a half. The grain on a thread is a little coarser.
- Offered for colour negatives at 3600 dpi with infrared only. 1800 dpi, slides and black and white film were not tried.

## Time and room
The threads are found once for a frame, when the switch is moved or at its Repair: 3 to 6 s, 7 s where the web is densest (half of what it was at first). After that a preview of
the part in the window takes half a second, and only the pixels that get light back are developed again (1 to 2 s). The model has less to paint, so a
whole repair, from nothing, takes about as long or less (seconds; one run each, with the slower search of the first version):

| | ordinary | lifted |
|---|---|---|
| the frame of the necklace, model on the graphics chip | 44 | 52 |
| a group of six, the same | 50 | 25 |
| the same frame, 4 cores and no graphics chip | 844 | 461 |

The bend of the infrared, which was nearly half of the search in the densest frame, is taken from its reading (`bent` in `infrared-N.npz`); a frame
read before that was kept has it looked for again. `mould-N.npz` is a few MB, the patch of such a frame some 30 MB.
