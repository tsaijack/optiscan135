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
const cards = () => rows.flatMap((r) => [...r.querySelectorAll("[data-n]")]);
const seen = () => app.style.display !== "none" && (app.classList.contains("tab-edit") || app.classList.contains("tab-export"));
let states = {}, read = {}, timer = 0, asked = 0;

function paint() {
  for (const card of cards()) {
    const sign = SIGNS[states[card.dataset.n]];
    let el = card.querySelector(".mended");
    if (!sign) { el?.remove(); continue; }
    if (!el) { el = document.createElement("em"); card.append(el); }
    const name = `mended ${states[card.dataset.n]}`;
    if (el.className !== name) { el.className = name; [el.textContent, el.title] = sign; }
  }
}
function tell() {
  const line = document.getElementById("ex-unread");
  const out = [...rows[1].querySelectorAll(".ex-card.on")].filter((c) => read[c.dataset.n] === false).map((c) => window.optiscanLabel?.(c.dataset.n) ?? c.dataset.n);
  const text = !out.length ? "" : `Infrared not read in frame${out.length > 1 ? "s" : ""} ${out.join(", ")}: dust is not repaired there, except where you marked it. To have it repaired, read it in the Dust window first.`;
  if (line.textContent !== text) line.textContent = text;
  line.hidden = !text;
}
async function ask() {
  if (!seen() || !cards().length) return;
  const turn = ++asked;
  const got = await fetch("/api/dust/states").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (turn !== asked) return;
  states = got?.states || {};
  read = got?.infrared_read || {};
  paint();
  tell();
  if (!got || got.running) later(2000);  // the scan is still being opened, or a repair goes on: looked at again
}
function later(ms = 300) { clearTimeout(timer); timer = setTimeout(ask, ms); }

for (const r of rows) new MutationObserver((changes) => { if (changes.some((c) => c.target === r)) { paint(); later(); } }).observe(r, { childList: true });  // cards made anew
new MutationObserver(tell).observe(rows[1], { subtree: true, childList: true, attributes: true, attributeFilter: ["class"] });  // ticked or not
new MutationObserver(() => later(0)).observe(app, { attributes: true, attributeFilter: ["class", "style"] });  // another window is shown
for (const name of ["optiscan:opened", "optiscan:frame"]) window.addEventListener(name, () => later());  // another scan; a correction was saved
later();
