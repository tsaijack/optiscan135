// The frames of several strips as one row: frame 1 to 42 of a roll, and back. What a frame is called for good is its strip
// and its number in that strip; the number in the row only says where it is shown, and is another one as soon as a strip
// before it is cut into more frames. So nothing is ever saved under it. app/framelist.py is the same for the server. Local
// addition (Film-scanner, 2026-12-24), not upstream: docs/several-strips.md.
/** `strips`: [{id, frames: [the numbers on the film] or null when not known yet, ...}] in the order of the film. */
export function frameList(strips) {
  const row = strips.flatMap((s) => (s.frames || []).map((label, i) => ({ strip: s.id, number: i + 1, label })));
  return {
    strips, row, length: row.length,
    at: (n) => row[n - 1] || null,  // {strip, number, label} of frame n of the row
    of: (strip, number) => row.findIndex((p) => p.strip === strip && p.number === +number) + 1,  // and back; 0: not in it
  };
}
/** The strips a page is asked to show together, of its address (?strips=a,b,c, each name percent-encoded); [] for none. */
export const stripsAsked = (search) => [...new Set((/[?&]strips=([^&]*)/.exec(search)?.[1] || "").split(",").filter(Boolean).map(decodeURIComponent))];
