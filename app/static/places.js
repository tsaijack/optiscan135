// Where the scans are kept: the line in the Scan window (the folder, room for about how many strips, Change…), the other places under the
// rolls, and what is said while the disk of the scans is away. The server says what there is (app/places.py); the page asks every few
// seconds whether the folder can be reached, and goes on by itself when it can again. While it cannot, #app has the class
// "scans-away": no pass can be asked for (scanner.js), and the list of the rolls is not shown empty (rolls.css).
// Local addition (Film-scanner, 2026-12-27), not upstream: docs/scan-place.md.
import { again, unread } from "./prefs.js";
import { chooseScans, leaveStrips, middleOf } from "./settings.js";
import "./rolls.js";

const $ = (id) => document.getElementById(id);
const make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const count = (n, one) => `${n.toLocaleString("en")} ${one}${n === 1 ? "" : "s"}`;
const EVERY = 5000, FEW = 5;  // ms between two looks; so few strips that it is said in colour

const path = make("span", { className: "path" }), room = make("span", { className: "room" });
const change = make("button", { textContent: "Change…", title: "Keep new scans in another folder. The scans and rolls made so far stay where they are", onclick: () => go({}) });
const here = make("button", { hidden: true, onclick: () => go({ here: true }) });
const line = make("div", {}, path, make("div", { className: "place" }, room, change), here);
line.id = "sc-place";
$("rolls-begin").after(line);
const gone = make("div", { hidden: true }), also = make("div", { hidden: true });
gone.id = "rolls-away";
also.id = "rolls-places";
$("rolls-list").before(gone);
$("rolls-quiet").before(also);

const PLACE = document.documentElement.dataset.place;  // the one this page shows
let info = null, asked = false;
async function go(body) {
  if (asked) return;  // the dialog is open
  asked = true;
  change.disabled = here.disabled = true;
  try { await window.optiscanSave?.(); await chooseScans(body); } finally { asked = false; change.disabled = here.disabled = false; }
}

function draw() {
  if (!info) return;
  const away = !info.there;
  $("app").classList.toggle("scans-away", away);
  path.textContent = middleOf(info.path, path);
  path.title = away ? info.full : `New scans are kept in ${info.full}`;
  room.textContent = away ? "Its disk is not connected." : info.room === null ? "" : info.room ? `Room for about ${count(info.room, "strip")}` : "No room for another strip";
  room.classList.toggle("warn", away || (info.room !== null && info.room < FEW));
  here.hidden = !info.here;
  here.textContent = "Scan to this computer";
  here.title = info.here ? `New scans go to ${info.here}, into rolls of their own` : "";
  gone.hidden = !away;
  gone.textContent = away ? `The rolls in ${info.path} cannot be seen now: its disk is not connected. They come back with it.` : "";
  also.hidden = !info.others.length;
  also.replaceChildren(...info.others.map((o) => make("div", { className: "place", title: o.full },
    make("span", { textContent: `Also in ${o.path}: ${!o.there ? "not connected" : o.rolls ? count(o.rolls, "roll") : "strips in no roll"}` }),
    ...(o.there ? [make("button", { textContent: "Open", title: "Show the rolls there. New scans are kept there too, until you go back", onclick: () => go({ place: o.full }) })] : []))));
}
async function load() {
  try {
    const r = await fetch("/api/scans/folder");
    if (r.ok) { info = await r.json(); draw(); }
  } catch { /* the program is closed */ }
}

async function look() {
  let now;
  try { const r = await fetch("/api/scans/there"); if (!r.ok) return; now = await r.json(); } catch { return; }
  if (now.place !== PLACE) {  // changed in another window: what is shown here lies in the place left behind
    if (!asked) { leaveStrips(); location.reload(); }
    return;
  }
  if (!info) { await load(); return; }
  if (now.there === info.there) {
    if (info.others.some((o) => !o.there)) await load();  // whether one of them is back
    return;
  }
  if (now.there && unread) { await window.optiscanSave?.(); location.reload(); return; }  // the settings were not there for this page
  await load();
  if (now.there) again();
  window.dispatchEvent(new Event("optiscan:rolls"));
}
(async () => { for (;;) { await new Promise((f) => setTimeout(f, EVERY)); await look(); } })();

let busy = false;
window.addEventListener("optiscan:snapshot", (e) => {  // a scan has been written: less room
  if (busy && !e.detail?.busy) load();
  busy = !!e.detail?.busy;
});
window.addEventListener("resize", draw);
load();
