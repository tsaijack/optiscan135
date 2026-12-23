// The "Strips" side tab of the Scan window: the strips scanned before, newest first, each with its small picture. A click
// opens one, so that a whole roll can be scanned first and edited after. For the strip that is open: the straightening of
// a frame during which the holder swung, and its undo. Local addition (Film-scanner, 2026-12-22), not upstream: the tab
// and the panel are made here, the server's part is app/strips.py.
const SIDE = "optiscan-side", ALL = "optiscan-strips-all", ME = "strips";
const app = document.getElementById("app"), seg = document.getElementById("side-tabs"), $ = (id) => document.getElementById(id);
const make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const kept = (key) => { try { return localStorage.getItem(key); } catch (e) { return null; } };
const keep = (key, value) => { try { localStorage.setItem(key, value); } catch (e) { /* only a convenience */ } };

document.head.append(make("link", { rel: "stylesheet", href: "strips.css" }));
const tab = make("button", { textContent: "Strips", title: "The strips scanned before: open one to edit or export it" });
tab.dataset.v = ME;
seg.querySelector('[data-v="calibration"]').before(tab);
const all = make("input", { type: "checkbox", id: "strips-all", checked: kept(ALL) === "1" });
const list = make("div", { className: "strips-list" }), note = make("div", { id: "strips-note", className: "note" });
const panel = make("section", { id: ME, className: "strips-panel" }, list, note,
  make("label", { className: "note", title: "Previews, and scans that a later scan of the same strip holds too" }, all, " Show previews and earlier scans"));
$("calibration").before(panel);

let strips = [], open = null, busy = false, working = false, again = 0;

const say = (text, bad = false) => { note.textContent = text; note.classList.toggle("err", bad); };
const frames = (s) => (s.frames.length ? `${s.frames.length === 1 ? "Frame" : "Frames"} ${s.frames.join(", ")}` : s.preview ? "Preview only" : "Whole strip");

function card(s) {
  const mine = open === s.name, [when, ...rest] = (s.label || s.name).split(" · ");
  const more = [rest.join(" · "), s.edited && "edited", s.exported && "exported", s.straightened.length && `frame ${s.straightened.join(", ")} straightened`];
  const words = make("span", { className: "strip-words" }, make("b", { textContent: when }), make("span", { textContent: frames(s) }),
    make("span", { className: "strip-more", textContent: more.filter(Boolean).join(" · ") }));
  const view = make("span", { className: "strip-view" });
  if (s.picture) view.append(make("img", { src: `/api/strips/picture.jpg?name=${encodeURIComponent(s.name)}&at=${s.picture}`, alt: "", loading: "lazy" }));
  const b = make("button", { className: "strip-card", title: mine ? "This strip is open: Cut, Edit and Export work on it" : `Open this strip (${s.name})` }, view, words);
  b.classList.toggle("on", mine);
  b.disabled = !mine && (busy || working);
  if (!mine) b.onclick = () => openStrip(s.name);
  const box = make("div", { className: "strip-box" }, b);
  if (mine && !s.preview) {
    const undo = s.straightened.length > 0;
    const act = make("button", { textContent: undo ? "Undo straightening" : "Straighten", disabled: busy || working,
      title: undo ? "Put the lines back as the scanner gave them" : "The holder can swing where it turns round, and the first frame scanned after that (usually the last of the strip) is then bent. This straightens it against the preview of the strip; it can be undone" });
    act.onclick = () => straighten(undo ? "undo" : "straighten");
    box.append(act);
  }
  return box;
}
function draw() {
  const shown = strips.filter((s) => all.checked || s.first || s.name === open);
  list.replaceChildren(...shown.map(card));
  if (!shown.length) list.append(make("div", { className: "note", textContent: "No strip scanned yet" }));
}
async function load() {
  try {
    const [found, now] = await Promise.all([fetch("/api/strips").then((r) => (r.ok ? r.json() : null)), fetch("/api/scan").then((r) => r.json())]);
    if (!found) { say("Close the program and start it again: it is older than this page.", true); return; }
    strips = found; open = now.name || null;
    clearTimeout(again);
    if (now.name && !now.ready && !now.error) again = setTimeout(load, 1500);  // its small picture is still being made
  } catch (e) { return; }
  draw();
}
async function openStrip(name) {
  if (working) return;
  working = true; draw();
  try {
    await Promise.resolve(window.optiscanSave?.()).catch(() => {});  // a change of the strip open now that is not sent yet
    const r = await fetch("/api/open", { method: "POST", body: JSON.stringify({ name }) });
    if (r.ok) { location.reload(); return; }
    say((await r.json()).error || "Could not open that strip", true);
  } catch (e) { say("The program does not answer", true); }
  working = false; draw();
}
async function straighten(what) {
  working = true; draw(); say(what === "undo" ? "Putting the lines back…" : "Straightening: about ten seconds…");
  try {
    const r = await fetch(`/api/strips/${what}`, { method: "POST", body: "{}" }), said = await r.json();
    if (!r.ok) say(said.error || "Not done", true);
    else if (!said.frames.length) say("Nothing to straighten: no frame is bent, or there is no forward preview of this strip to compare with.");
    else {
      sessionStorage.setItem("optiscan-strips-said", `Frame ${said.frames.join(", ")}: ${what === "undo" ? "as scanned again" : "straightened"}.`
        + (said.marked.length ? ` Look at the dust marks of frame ${said.marked.join(", ")}: they were made on the picture before.` : ""));
      location.reload();
      return;
    }
  } catch (e) { say("The program does not answer", true); }
  working = false; draw();
}
function choose(v) { app.classList.toggle(`side-${ME}`, v === ME); if (v === ME) load(); }

seg.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) choose(b.dataset.v); });
all.onchange = () => { keep(ALL, all.checked ? "1" : "0"); draw(); };
let last;
window.addEventListener("optiscan:snapshot", (e) => {
  const was = busy; busy = !!e.detail?.busy;
  if (e.detail?.last_scan !== last) { last = e.detail?.last_scan; load(); } else if (was !== busy) draw();
});
window.addEventListener("optiscan:opened", load);
if (kept(ME + "-shown") === "1") seg.querySelector(`[data-v="${ME}"]`).click();  // scanner.js put the tab back on Scanner before this one was made
seg.addEventListener("click", () => keep(ME + "-shown", app.classList.contains(`side-${ME}`) ? "1" : "0"));
say(sessionStorage.getItem("optiscan-strips-said") || "");
sessionStorage.removeItem("optiscan-strips-said");
load();
