// A sign on the small pictures of Edit and Export: this frame is repaired (its dust, in the Dust window), or was and has to be
// again. The server says it by what "Repair all" goes by (app/dust.py Marks.repair_state). Its only contact with main.js and
// export.js is the DOM: their cards carry the number of the frame (data-n), and a frame that goes out has the class "on" in Export.
// Above the Export button it says which of those have an infrared picture nobody read (Dust window, Read): what dust it would show
// is not known, so it is not repaired in the files. Nothing is held back for it. Local addition (Film-scanner), not upstream.
const SIGNS = {
  current: ["✓ Repaired", "The dust of this frame is repaired"],
  changed: ["↻ Repair again", "Repaired before, but the marks or the settings of this frame have changed since: repair it again in the Dust window"],
};
const app = document.getElementById("app"), rows = ["filmstrip", "ex-frames"].map((id) => document.getElementById(id));
const cards = () => rows.flatMap((r) => [...r.querySelectorAll("[data-n], .mate:has(img[src])")]);
const seen = () => app.style.display !== "none" && (app.classList.contains("tab-edit") || app.classList.contains("tab-export"));
const stripOf = (card) => card.dataset.strip || window.optiscanShows?.() || optiscanStrip.id, key = (card) => `${stripOf(card)}/${card.dataset.own || card.dataset.n}`;  // cards of other strips too (manystrips.js)
let states = {}, read = {}, timer = 0, asked = 0;  // both by `key`

function paint() {
  for (const card of cards()) {
    const sign = SIGNS[states[key(card)]];
    let el = card.querySelector(".mended");
    if (!sign) { el?.remove(); continue; }
    if (!el) { el = document.createElement("em"); card.append(el); }
    const name = `mended ${states[key(card)]}`;
    if (el.className !== name) { el.className = name; [el.textContent, el.title] = sign; }
  }
}
function tell() {
  const line = document.getElementById("ex-unread");
  const out = [...rows[1].querySelectorAll(".ex-card.on")].filter((c) => read[key(c)] === false).map((c) => (c.dataset.strip ? c.dataset.n : window.optiscanLabel?.(c.dataset.n)) ?? c.dataset.n);
  const text = !out.length ? "" : `Infrared not read in frame${out.length > 1 ? "s" : ""} ${out.join(", ")}: dust is not repaired there, except where you marked it. To have it repaired, read it in the Dust window first.`;
  if (line.textContent !== text) line.textContent = text;
  line.hidden = !text;
}
async function ask() {
  if (!seen() || !cards().length) return;
  const turn = ++asked;
  const strips = [...new Set(cards().map(stripOf))];
  const got = await Promise.all(strips.map((id) => fetch(optiscanStrip.url("/api/dust/states", id)).then((r) => (r.ok ? r.json() : null)).catch(() => null)));
  if (turn !== asked) return;
  const by = (what) => Object.fromEntries(got.flatMap((g, i) => Object.entries(g?.[what] || {}).map(([n, v]) => [`${strips[i]}/${n}`, v])));
  states = by("states");
  read = by("infrared_read");
  paint();
  tell();
  if (got.some((g) => !g || g.running)) later(2000);  // the scan is still being opened, or a repair goes on: looked at again
}
function later(ms = 300) { clearTimeout(timer); timer = setTimeout(ask, ms); }

for (const r of rows) new MutationObserver((changes) => { if (changes.some((c) => c.target === r)) { paint(); later(); } }).observe(r, { childList: true });  // cards made anew
new MutationObserver(tell).observe(rows[1], { subtree: true, childList: true, attributes: true, attributeFilter: ["class"] });  // ticked or not
new MutationObserver(() => later(0)).observe(app, { attributes: true, attributeFilter: ["class", "style"] });  // another window is shown
for (const name of ["optiscan:opened", "optiscan:frame"]) window.addEventListener(name, () => later());  // another scan; a correction was saved
later();
