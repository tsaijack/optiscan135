// Where the export of a strip in a roll goes: a folder with the name of the roll, outside the scans folder (app/rollfolder.py). The box
// "Folder of the roll" of the Export window: the whole path, another place for the rolls, the names of the files. export.js asks `place`;
// for a strip in no roll it is null, the box is not there and everything is as before. Local addition (Film-scanner, 2026-12-24), not upstream.
import { pref, setPref } from "./prefs.js";

const KEY = "roll-exports";  // as rollfolder.PREF
const make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
document.head.append(make("link", { rel: "stylesheet", href: "finish.css" }));

let now = null;  // {roll, name, folder, chosen, numbers, cloud, problem} of the server
let asked = 0, strip = null, changed = () => {};
/** {name, folder, problem} of the roll the strip shown is in; null: in none. */
export const place = () => now;
/** The folder of one format in it, written out. */
export const inPlace = (sub) => (now?.folder ? `${now.folder}${now.folder.includes("\\") ? "\\" : "/"}${sub}` : "");

const say = make("div", { className: "note warn" }), path = make("div", { className: "place" }), title = make("b");
const show = make("button", { textContent: "Open folder", title: "Open this folder" });
const other = make("button", { textContent: "Change…", title: "Choose the folder in which the folders of all rolls are made" });
const usual = make("button", { textContent: "Default", title: "Back to the folder beside the scans folder" });
const through = make("input", { type: "checkbox" });
const box = make("div", { hidden: true }, make("div", { className: "row" }, make("span", { className: "lab", textContent: "Roll" }), title, make("span", { className: "gap" }), show, other, usual), path, say,
  make("label", { title: "The files are named by strip and by the number of the frame on it, which stay the same when the strips are put in another order. Ticked: the number of the frame in the roll comes before that, as in 05_20261223-233244-frame-5" }, through, " Begin the file names with the number of the frame in the roll"));
box.id = "ex-roll";
document.getElementById("ex-targets").after(box);

function draw() {
  box.hidden = !now;
  if (!now) return;
  title.textContent = now.name;
  path.textContent = now.folder || "";
  path.title = "The exported frames of this roll go here, a folder for each format. Files that are there are never written over";
  say.textContent = now.problem || (now.cloud ? `${now.cloud} copies this folder to the internet.` : "");
  say.hidden = !say.textContent;
  usual.hidden = !now.chosen;
  show.disabled = !now.folder;
  through.checked = now.numbers === "roll";
}
/** Asked anew for the strip `of`; `then` is called when something is otherwise. */
export async function look(of, then = changed) {
  changed = then;
  strip = of;
  const mine = ++asked, before = JSON.stringify(now);
  const got = of ? await fetch(`/api/rolls/exports?strip=${encodeURIComponent(of)}`).then((r) => (r.ok ? r.json() : null)).catch(() => null) : null;
  if (mine !== asked) return;
  now = got?.roll ? got : null;
  draw();
  if (before !== JSON.stringify(now)) changed();
}
async function choose(values) {
  await setPref(KEY, { ...pref(KEY, {}), ...values });
  await look(strip);
}
other.onclick = async () => {
  try {
    const r = await fetch("/api/rolls/exports/choose", { method: "POST", body: "{}" }), out = await r.json();
    if (!r.ok) throw new Error(out.error || r.status);
    if (!out.cancelled) await choose({ folder: out.path });
  } catch (e) { say.hidden = false; say.textContent = e.message; }
};
usual.onclick = () => choose({ folder: null });
through.onchange = () => choose({ numbers: through.checked ? "roll" : "strip" });
/** What is in the folder `at`, in the file manager; or in the nearest one above it that is there. True when one was opened. */
export async function reveal(at) {
  for (let p = at; p && /[\\/]/.test(p); p = p.replace(/[\\/]+[^\\/]*$/, "")) {
    const r = await fetch("/api/reveal", { method: "POST", body: JSON.stringify({ path: p, inside: true }) }).catch(() => null);
    if (!r || r.ok || r.status !== 404) return !!r?.ok;
  }
  return false;
}
show.onclick = () => reveal(now.folder);
