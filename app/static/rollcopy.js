// "Copy to all frames of the roll", beside "Copy to all frames" (which stays of the one strip): the corrections of the frame chosen for every
// frame of the roll chosen on the Rolls page. Asks first and says how many corrected frames it goes over; the same button
// takes it back, until the next copy or until the page is loaded anew. Every frame is read and written under the name of its
// own strip, and how it lies and the place looked at stay its own. Local addition (Film-scanner, 2026-12-24), not upstream.
import { clean } from "./ring.js";
import { icon } from "./icons.js";

const $ = (id) => document.getElementById(id), make = (tag, props, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const many = () => (window.optiscanMany?.active ? window.optiscanMany : null);
const COPY = ["Copy to all frames of the roll", "Copy the corrections of this frame to all frames of the roll. Asks first"];
const BACK = ["Undo copy to the roll", "Put back the corrections the frames of the roll had before the copy. A frame corrected since keeps what it has"];
const button = make("button", { hidden: true, innerHTML: icon("copyroll") });
button.id = "copy-roll";
$("copy").after(button);
const title = make("h3", {}), about = make("div", {}), wrong = make("div", { className: "note err" }), go = make("button", {}), leave = make("button", { textContent: "Cancel" });
const ask = make("dialog", { className: "strips-ask" }, title, about, make("div", { className: "row" }, go, leave), wrong);
document.body.append(ask);

let undo = null, working = false;  // undo: {row: the strips it was of, frames: [{strip, number, before, after}]}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const looks = ({ patch, rotation, ...s }) => clean(s);  // the corrections, without how the frame lies and where it is looked at
const at = (p) => optiscanStrip.url(`/api/frame/${p.number}/settings`, p.strip);
async function answer(r) { const doc = await r.json().catch(() => ({})); if (!r.ok) throw new Error(doc.error || r.status); return doc; }
const get = async (p) => clean(await answer(await fetch(at(p))));
const put = async (p, settings) => answer(await fetch(`${at(p)}&was=${settings.rotation}`, { method: "PUT", body: JSON.stringify(settings) }));

const ofThis = (roll) => !!undo && undo.row.every((s) => roll.strips().includes(s));  // a strip may have joined since
function paint() {
  const roll = many(), back = !!roll && ofThis(roll);
  button.hidden = !roll || roll.strips().length < 2;
  const [says, hint] = back ? BACK : COPY;
  button.setAttribute("aria-label", says);
  button.title = hint;
  button.style.boxShadow = back ? "inset 0 -2px 0 var(--accent)" : "";  // lit while the next click takes the step back, as Copy beside it (main.js)
}
/** Nothing else can be pressed meanwhile: the dialog lies over the page until every frame has its answer. */
async function run(does) {
  go.disabled = leave.disabled = working = true;
  wrong.textContent = "";
  const strips = many()?.strips() || [], frame = +(document.querySelector("#filmstrip .card.on")?.dataset.n || 1);
  let ok = false;
  try { await does(); ok = true; } catch (e) { wrong.textContent = `Not all of it was done: ${e.message}`; }
  go.disabled = leave.disabled = working = false;
  if (ok) ask.close(); else Object.assign(leave, { textContent: "Close" });
  paint();
  window.dispatchEvent(new CustomEvent("optiscan:opened", { detail: { frame } }));  // the frames of the strip shown are read again
  window.optiscanMany?.changed(strips);
}
function show(heading, lines, text, does) {
  title.textContent = heading;
  about.replaceChildren(make("ul", {}, ...lines.map((l) => make("li", { textContent: l }))));
  wrong.textContent = "";
  Object.assign(go, { textContent: text, onclick: () => run(does), hidden: !does });
  leave.textContent = "Cancel";
  ask.showModal();
  leave.focus();
}
leave.onclick = () => ask.close();
ask.addEventListener("cancel", (e) => { if (working) e.preventDefault(); });

button.onclick = async () => {
  const roll = many(), from = { strip: window.optiscanShows?.(), number: +(document.querySelector("#filmstrip .card.on")?.dataset.n || 0) };
  if (!roll || !from.number || optiscanStrip.busy || (await window.optiscanSave?.()) === false) return;
  await roll.ready;
  if (ofThis(roll)) { back(); return; }
  const chosen = await get(from), frames = [], apart = [], n = roll.list.text(roll.list.of(from.strip, from.number));
  try {
    const { strips = {} } = await answer(await fetch(`/api/rolls/start?strip=${encodeURIComponent(from.strip)}`));  // which frames are Natural (rollstart.about)
    const natural = (p) => (strips[p.strip]?.develop === "natural") !== !!strips[p.strip]?.apart?.includes(p.number);
    for (const p of roll.list.row) if (p.strip !== from.strip || p.number !== from.number) {
      if (natural(p) !== natural(from)) apart.push(strips[p.strip]?.turns === false ? "" : natural(p) ? "Natural" : "Classic");
      const before = await get(p), { brightness, contrast, cmy } = before;
      const after = clean({ ...chosen, ...(natural(p) === natural(from) ? {} : { brightness, contrast, cmy }), patch: before.patch, rotation: before.rotation });  // as Copy in main.js
      if (!same(before, after)) frames.push({ strip: p.strip, number: p.number, before, after });
    }
  } catch (e) { show("Copy to all frames of the roll?", [`The frames could not be read: ${e.message}`], "", null); return; }
  const lost = frames.filter((f) => !same(looks(f.before), looks({}))).length;
  show("Copy to all frames of the roll?", [`The corrections of frame ${n} go to the other ${roll.list.length - 1} frames of ${roll.name || "the roll"}, in ${roll.strips().length} strips`,
    lost ? `${lost} of them ${lost === 1 ? "has" : "have"} corrections of ${lost === 1 ? "its" : "their"} own, which are replaced` : "None of them has corrections of its own yet",
    ...(apart.length ? [`Brightness, contrast and filters do not go to ${apart.length} of them${apart.every((d) => d && d === apart[0]) ? `, which ${apart.length === 1 ? "is" : "are"} ${apart[0]}` : ""}: ${apart.length === 1 ? "it keeps its" : "they keep their"} own`] : []), "The same button takes it back afterwards"], "Copy", async () => {
    undo = { row: roll.strips(), frames: [] };
    for (const f of frames) { await put(f, f.after); undo.frames.push(f); }
  });
};
function back() {
  const { frames } = undo;
  show("Undo the copy to the roll?", [`${frames.length} frame${frames.length === 1 ? "" : "s"} get back the corrections from before it. One corrected since keeps what it has`], "Undo", async () => {
    while (frames.length) {
      const f = frames.at(-1), now = await get(f);
      if (same(looks(now), looks(f.after))) await put(f, { ...f.before, patch: now.patch, rotation: now.rotation });
      frames.pop();
    }
    undo = null;
  });
}
window.addEventListener("optiscan:row", paint);
paint();
