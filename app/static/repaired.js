// A sign on the small pictures of Edit and Export: this frame is repaired (its dust, in the Dust window), or was and has to be
// again. The server says it by what "Repair all" goes by (app/dust.py Marks.repair_state). Its contact with main.js and
// export.js is the DOM: their cards carry the number of the frame (data-n), and a frame that goes out has the class "on" in Export;
// main.js says besides which strip is shown (optiscanShows) and what a frame is called (optiscanLabel).
// Above the Export button it says which of those have an infrared picture nobody read (Dust window, Repair … frames or Read): what dust it would show
// is not known, so it is not repaired in the files. Nothing is held back for it. Local addition (Film-scanner), not upstream.
const SIGNS = {
  current: ["✓ Repaired", "The dust of this frame is repaired"],
  changed: ["↻ Repair again", "Repaired before, but the marks or the settings of this frame have changed since: repair it again in the Dust window"],
};
const app = document.getElementById("app"), rows = ["filmstrip", "ex-frames"].map((id) => document.getElementById(id));
const cards = () => rows.flatMap((r) => [...r.querySelectorAll("[data-n], .mate:has(img[src])")]);
const seen = () => app.style.display !== "none" && (app.classList.contains("tab-edit") || app.classList.contains("tab-export"));
const here = () => window.optiscanShows?.() || optiscanStrip.id, stripOf = (card) => card.dataset.strip || here();  // cards of other strips too (manystrips.js)
const known = {}, fails = {};  // strip -> what the server said of it; consecutive failed polls per strip
const said = (what, card) => known[stripOf(card)]?.[what]?.[card.dataset.own || card.dataset.n];
let timer = 0, asked = 0, wanted = 1, had = 0;  // wanted, had: how often every strip was to be asked for, and up to which of these it was
const due = new Set();  // else only these are asked for: what is still opening, running or failing, and the strip shown after a correction
let asking = null;  // the strip whose answer is on its way

function paint() {
  for (const card of cards()) {
    const state = said("states", card), sign = SIGNS[state];
    let el = card.querySelector(".mended");
    if (!sign) { el?.remove(); continue; }
    if (!el) { el = document.createElement("em"); card.append(el); }
    const name = `mended ${state}`;
    if (el.className !== name) { el.className = name; [el.textContent, el.title] = sign; }
  }
}
function tell() {
  const line = document.getElementById("ex-unread");
  const out = [...rows[1].querySelectorAll(".ex-card.on")].filter((c) => said("infrared_read", c) === false).map((c) => (c.dataset.strip ? c.dataset.n : window.optiscanLabel?.(c.dataset.n)) ?? c.dataset.n);
  const text = !out.length ? "" : `Infrared not read in frame${out.length > 1 ? "s" : ""} ${out.join(", ")}: dust is not repaired there, except where you marked it. To have it repaired, press Repair … frames in the Dust window first: it reads the infrared too.`;
  if (line.textContent !== text) line.textContent = text;
  line.hidden = !text;
}
async function ask() {
  timer = 0;
  if (!seen() || !cards().length) return;
  const turn = ++asked, whole = wanted, every = whole > had;
  if (asking !== null) due.add(asking);  // overtaken: that answer will not be looked at
  // One after another, the one shown first: all at once took every connection the browser has to the program, and the picture waited behind them.
  const strips = [...new Set([...(every || due.has(here()) ? [here()] : []), ...(every ? cards().map(stripOf) : due)])];
  if (every) due.clear();  // of a row that may be gone; one of these that is still to be waited for comes in again below
  for (const id of strips) {
    let status = 0;
    due.delete(id);  // before it is asked for: a correction saved while the answer is on its way puts it in again
    asking = id;
    const got = await fetch(optiscanStrip.url("/api/dust/states", id)).then((r) => { status = r.status; return r.ok ? r.json() : null; }).catch(() => null);
    if (turn !== asked) return;
    asking = null;
    known[id] = got;
    if (got) {
      fails[id] = 0;
      if (got.running) due.add(id);
    } else {
      const n = (fails[id] = (fails[id] || 0) + 1);
      if (n <= (status === 409 ? 150 : 3)) due.add(id);  // 409: not open yet, and a long roll is opened one strip after another
    }
    paint();
    tell();
  }
  if (every) had = whole;
  if (due.size && !timer) later(2000, false);
}
function later(ms = 300, all = true) {
  if (all) wanted++;
  clearTimeout(timer);
  timer = setTimeout(ask, ms);
}

for (const r of rows) new MutationObserver((changes) => { if (changes.some((c) => c.target === r)) { paint(); later(); } }).observe(r, { childList: true });  // cards made anew
new MutationObserver(tell).observe(rows[1], { subtree: true, childList: true, attributes: true, attributeFilter: ["class"] });  // ticked or not
new MutationObserver(() => { for (const k of Object.keys(fails)) delete fails[k]; later(0); }).observe(app, { attributes: true, attributeFilter: ["class", "style"] });  // another window is shown
window.addEventListener("optiscan:opened", () => { for (const k of Object.keys(fails)) delete fails[k]; later(); });  // another scan
window.addEventListener("optiscan:frame", () => { due.add(here()); later(300, false); });  // a correction was saved: of the strip shown
later();
