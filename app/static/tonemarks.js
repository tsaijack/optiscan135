// What the cells of Tone do, seen without reading: a mark on every cell (a sun: lighter, a moon: darker, a disc half black half
// white with + or −: more or less contrast), and the dial in the corner, up lighter, right more contrast, with a dot where the
// photo stands now. main.js (updateGuides) puts them in the place of the dots and the wheel of Colour.
// Local addition (Film-scanner, 2026-12-26), not upstream.
import { DEFAULTS } from "./ring.js";

const FULL = 60;           // brightness that puts the dot on the rim of the dial, as main.js has it for the colours
const FULL_CONTRAST = 1.2; // and contrast: what the same number of steps changes (chain.sector_settings: 0.1 for 5)
const RIM = 46, EDGE = 17; // px: the rim of the dial; how far the middle of a mark of the ring lies inside the picture

// Each drawn round 0, 0, about 14 wide.
const SUN = `<circle r="3.4" fill="#fff"/><path class="rays" d="${Array.from({ length: 8 }, (_, i) => {
  const c = Math.cos((i * Math.PI) / 4), s = Math.sin((i * Math.PI) / 4);
  return `M${(5 * c).toFixed(2)} ${(5 * s).toFixed(2)}L${(7 * c).toFixed(2)} ${(7 * s).toFixed(2)}`;
}).join("")}" fill="none" stroke="#fff" stroke-width="1.5" stroke-linecap="round"/>`;
const MOON = '<path class="moon" d="M1.8 -5.8A6 6 0 1 0 5.8 2.2A5 5 0 0 1 1.8 -5.8Z" fill="#9db4d6"/>';
const disc = (light, dark, edge) => `<circle r="5.4" fill="${dark}" stroke="${edge}" stroke-width="1.2"/><path class="half" d="M0 -5.4A5.4 5.4 0 0 0 0 5.4Z" fill="${light}"/>`;
const SIGN = { more: "M9 0H15M12 -3V3", less: "M9 0H15" };
const halves = (up) => (up ? disc("#fff", "#000", "#fff") : disc("#a8a8a8", "#7c7c7c", "#bbb"));
const contrast = (up) => `${halves(up)}<path class="sign" d="${up ? SIGN.more : SIGN.less}" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>`;

// The mark of a sector as SVG; none for a sector that changes neither.
export function mark(sec) {
  const parts = [];
  if (sec.brightness) parts.push([16, sec.brightness > 0 ? SUN : MOON]);
  if (sec.contrast) parts.push([24, contrast(sec.contrast > 0)]);
  let x = 0;
  const drawn = parts.map(([w, body]) => { const at = `<g transform="translate(${x + 8} 8)">${body}</g>`; x += w; return at; });
  return { width: x, svg: `<svg viewBox="0 0 ${x} 16" width="${x}" height="16" aria-hidden="true">${drawn.join("")}</svg>` };
}

// Where the mark of sector k lies, [left, top] in CSS pixels: the upper left corner of its tile; in the ring the outer edge of its
// wedge, so that it is not over the middle of the photo. `w`, `h`: the size of the mark.
export function place(g, sec, k, w, h) {
  if (g.tiles) return [g.sc[0] + g.off[k][0] - g.sw / 2 + 5, g.sc[1] + g.off[k][1] - g.sh / 2 + 5];
  const a = (sec.angle * Math.PI) / 180, c = Math.cos(a), s = -Math.sin(a), hw = Math.max(0, g.hw - EDGE - (w - h) / 2), hh = Math.max(0, g.hh - EDGE);
  const far = Math.min(Math.abs(c) > 1e-6 ? hw / Math.abs(c) : Infinity, Math.abs(s) > 1e-6 ? hh / Math.abs(s) : Infinity);
  return [g.sc[0] + c * far - w / 2, g.sc[1] + s * far - h / 2];
}

export function marks(g, secs) {
  return secs.map((sec, k) => {
    const el = document.createElement("b"), m = mark(sec), [x, y] = place(g, sec, k, m.width + 8, 20);
    el.innerHTML = m.svg;
    Object.assign(el.style, { left: `${x}px`, top: `${y}px` });
    return el;
  });
}

// The dial: a sector for every cell, as light as what it does, and what the two axes are at their ends.
export const TITLE = "Where the photo stands now: up lighter, down darker, right more contrast, left less; the sector lit is the cell under the pointer";
export function dial(secs) {
  const at = (deg, r) => [r * Math.cos((deg * Math.PI) / 180), -r * Math.sin((deg * Math.PI) / 180)].map((v) => v.toFixed(1)), half = 180 / secs.length;
  const wedge = (sec) => {
    const a = sec.angle - half, b = sec.angle + half;
    return `<path class="sector" fill="hsl(0 0% ${46 + 26 * sec.brightness}%)" d="M${at(a, 16)} L${at(a, RIM)} A${RIM} ${RIM} 0 0 0 ${at(b, RIM)} L${at(b, 16)} A16 16 0 0 1 ${at(a, 16)} Z"/>`;
  };
  const end = (x, y, body) => `<g class="end" transform="translate(${x} ${y})">${body}</g>`;
  const sign = (d) => `<path class="sign" transform="translate(0 12)" d="${d}"/>`; // under the disc: beside it there is no room
  return secs.map(wedge).join("") + `<path class="cross" d="M${-RIM} 0H${RIM}M0 ${-RIM}V${RIM}"/>`
    + end(0, -59, SUN) + end(0, 59, MOON) + end(55, 0, halves(true) + sign("M-2.5 0H2.5M0 -2.5V2.5")) + end(-55, 0, halves(false) + sign("M-2.5 0H2.5"))
    + '<circle class="at" r="4"/>';
}

// The place of the settings `s` on the dial. With a range of the tones chosen: of what that range has been given.
export function stands(s, range) {
  const light = range === "all" ? s.brightness : s.ranges[range].brightness;
  const x = (s.contrast - DEFAULTS.contrast) / FULL_CONTRAST, y = -light / FULL, far = Math.max(1, Math.hypot(x, y));
  return [(x / far) * RIM, (y / far) * RIM];
}
