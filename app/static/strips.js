// The "Strips" side tab of the Scan window: the strips scanned before, newest first, each with its small picture. A click
// opens one, so that a whole roll can be scanned first and edited after. For the strip that is open: the straightening of
// a frame during which the holder swung, and its undo. A strip can be moved to the Recycle Bin from here, old previews too,
// and the files that the program makes again can be cleared (2026-12-24): each asks first and says what goes. Local addition
// (Film-scanner, 2026-12-22), not upstream: the tab, the panel and the dialog are made here, the server's part is app/strips.py.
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
const list = make("div", { className: "strips-list" }), note = make("div", { id: "strips-note", className: "note strips-note" });
const panel = make("section", { id: ME, className: "strips-panel" }, note, list,
  make("label", { className: "note", title: "Previews, and scans that a later scan of the same strip holds too" }, all, " Show previews and earlier scans"));
$("calibration").before(panel);
const old = make("button", { id: "strips-previews", className: "strips-old", textContent: "Clear old previews…", title: "Move the previews that no scan needs any more to the Recycle Bin. Asks first" });
panel.append(old);
const ask = make("dialog", { id: "strips-ask", className: "strips-ask" }), asked = make("h3", { id: "strips-ask-title" }), about = make("div"), wrong = make("div", { className: "note err" });
const go = make("button"), keepIt = make("button", { autofocus: true });
ask.setAttribute("aria-labelledby", "strips-ask-title");
ask.append(asked, about, make("div", { className: "row" }, go, keepIt), wrong);
document.body.append(ask);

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
  const acts = make("div", { className: "strip-acts" }), box = make("div", { className: "strip-box" }, b, acts);
  if (mine && !s.preview) {
    const undo = s.undo;
    const act = make("button", { textContent: undo ? "Undo straightening" : "Straighten", disabled: busy || working,
      title: undo ? "Put the lines back as the scanner gave them" : "The holder can swing where it turns round, and the first frame scanned after that (usually the last of the strip) is then bent. This straightens it against the preview of the strip; it can be undone" });
    act.onclick = () => straighten(undo ? "undo" : "straighten");
    acts.append(act);
  }
  const more_ = (text, title, does) => acts.append(Object.assign(make("button", { textContent: text, title, disabled: busy || working }), { onclick: () => does(s) }));
  if (!s.preview) more_("Free space…", "Remove the large files of this strip that the program can make again. Asks first", askClear);
  more_("Delete…", "Move this strip to the Recycle Bin. Asks first", askDelete);
  return box;
}
function draw() {
  const shown = strips.filter((s) => all.checked || s.first || s.name === open);
  list.replaceChildren(...shown.map(card));
  old.hidden = !strips.some((s) => s.preview);
  old.disabled = busy || working;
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

// ---------- strips taken away (app/clearing.py says what goes) ----------
const size = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes >= 1e6 ? `${Math.round(bytes / 1e6)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} kB`);
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const BIN = "What goes can be put back from the Recycle Bin. The disk has more room only after the Recycle Bin is emptied.";
const CROWDED = "The Recycle Bin is nearly full: Windows will remove the oldest things in it for good to make room.";
const line = (text, warn = false) => make("li", { textContent: text, className: warn ? "warn" : "" });
const tick = (text, checked, title = "") => { const box = make("input", { type: "checkbox", checked }); return [box, make("label", { className: "strip-tick", title }, box, make("span", { textContent: text }))]; };

async function said(path, body) {  // the answer of the server, or an Error with its words
  let r, doc;
  try {
    r = await fetch(`/api/strips/${path}`, body ? { method: "POST", body: JSON.stringify(body) } : {});
    doc = await r.json();
  } catch (e) { throw new Error("The program does not answer"); }
  if (!r.ok) throw new Error(doc.error || r.status);
  return doc;
}
/** The dialog: `does()` is what its first button runs; an empty `button` leaves only Close. */
function show(title, inside, button, does, ready = true) {
  asked.textContent = title;
  about.replaceChildren(...inside);
  wrong.textContent = "";
  Object.assign(go, { textContent: button, hidden: !button, disabled: !ready });
  Object.assign(keepIt, { textContent: button ? "Keep" : "Close", disabled: false });
  keepIt.onclick = () => ask.close();
  go.onclick = async () => {
    go.disabled = keepIt.disabled = working = true;
    draw();
    try {
      const text = await does();
      ask.close();
      if (text) say(text);
    } catch (e) { wrong.textContent = e.message; }
    go.disabled = keepIt.disabled = working = false;
    load();
  };
  ask.showModal();
  keepIt.focus();
}
ask.addEventListener("cancel", (e) => { if (working) e.preventDefault(); });  // Esc while the files are being moved
const failed = (e) => say(e.message, true);
const name = (s) => make("div", { className: "strip-what" }, make("b", { textContent: (s.label || s.name).split(" · ")[0] }), ` · ${frames(s)} · ${s.dpi || "?"} dpi`, make("span", { textContent: s.name }));

async function askDelete(row) {
  let s;
  try { s = await said(`delete?name=${encodeURIComponent(row.name)}`); } catch (e) { failed(e); return; }
  const title = s.preview ? "Delete this preview?" : "Delete this strip?";
  if (s.refused) { show(title.replace("Delete this", "This").replace("?", " stays"), [name(s), make("div", { className: "note", textContent: s.refused })], ""); return; }
  const { files, bytes, inside } = s.exports, m = s.marks, lines = [line(`${size(s.bytes)} in all`)];
  if (inside) lines.push(line(files ? `${count(files, "exported file")} (${size(bytes)}) ${files === 1 ? "lies" : "lie"} inside this folder and ${files === 1 ? "goes" : "go"} with it` : "A folder you chose for exports lies inside and goes with it", true));
  else lines.push(line("No exported files in this folder. Files exported to another folder stay"));
  lines.push(line(s.edited ? "Edited: your colours and settings go with it" : s.cut && s.preview ? "Cut, not edited" : "Not edited", s.edited));
  lines.push(line(m.marks ? `Dust marks: ${m.marks} in ${count(m.frames, "frame")}, ${m.by_hand || "none"} drawn by hand` : m.aside ? "Dust marks of an earlier cut" : "No dust marks", m.by_hand > 0 || m.aside));
  const inform = [name(s), make("ul", {}, ...lines)], w = s.with;
  let too = null, sure = null;
  if (w?.stays) inform.push(make("div", { className: "note", textContent: `Its preview stays: ${w.stays}.` }));
  else if (w) {
    let label;
    [too, label] = tick(`Its preview too (${size(w.bytes)}): no other scan needs it${w.work ? ". You worked on it (edits, a cut, marks or exports)" : ""}`, !w.work, w.name);
    inform.push(label);
  }
  if (inside) {
    let label;
    [sure, label] = tick("Delete the exported files as well", false, "To keep them, copy them to another folder first");
    sure.onchange = () => { go.disabled = !sure.checked; };
    label.classList.add("warn");
    inform.push(label);
  }
  inform.push(make("div", { className: "note", textContent: BIN }));
  if (s.crowded) inform.push(make("div", { className: "note warn", textContent: CROWDED }));
  show(title, inform, "Move to Recycle Bin", async () => {
    const done = await said("delete", { confirm: s.name, exports: !!sure?.checked, preview: too?.checked ? w.name : null });
    const text = done.problem || `${(s.label || s.name).split(" · ")[0]} is in the Recycle Bin. Empty it to get the room back.`;
    if (!done.open) return text;
    sessionStorage.removeItem("optiscan-frame-picks");  // as after Delete project (export.js): every window anew, with nothing open
    sessionStorage.setItem("optiscan-tab", "scan");
    sessionStorage.setItem("optiscan-strips-said", text);
    location.reload();
  }, !inside);
}

async function askClear(row) {
  let s;
  try { s = await said(`clear?name=${encodeURIComponent(row.name)}`); } catch (e) { failed(e); return; }
  const stays = s.views_stay ? [line("The pictures of the frames stay: the preview of this strip is gone or was changed since, and they would come out in other colours")] : [];
  if (!s.files) { show("Nothing to free", [name(s), stays.length ? make("ul", {}, ...stays) : make("div", { className: "note", textContent: "This strip holds no large files that the program could make again." })], ""); return; }
  const { views, developed, repaired } = s.parts;
  const lines = [views && line(`${size(views)}: the pictures of the frames. Made again when you open the strip`),
    developed && line(`${size(developed)}: the frames as Dust shows them. Made again there, some seconds each`),
    repaired && line(`${size(repaired)}: repaired frames as TIFF, and what the repair remembers. Repair makes them again`), ...stays];
  show("Free space?", [name(s), make("ul", {}, ...lines.filter(Boolean)),
    make("div", { className: "note", textContent: "The scan itself, your edits, cuts, dust marks, repairs, the undo of the straightening and exported files all stay. These files are removed at once, not moved to the Recycle Bin." })],
  `Free ${size(s.bytes)}`, async () => {
    const done = await said("clear", { confirm: s.name });
    return `${size(done.bytes)} freed.${done.left.length ? ` ${count(done.left.length, "file is", "files are")} in use and stayed.` : ""}`;
  });
}

const STAY = { needed: "needed by a scan, for its colours and to straighten it", scanner: "the newest, or in use by the scanner", open: "open now",
  work: "with work of yours inside: edits, a cut, marks or exports", unknown: "since a scan.json cannot be read, and that scan may need any of them", link: "with a link to another place inside" };
old.onclick = async () => {
  let s;
  try { s = await said("previews"); } catch (e) { failed(e); return; }
  const stay = Object.entries(s.stay).map(([why, n]) => line(`${n} stay${n === 1 ? "s" : ""}, ${STAY[why]}`)), total = s.go.reduce((sum, p) => sum + p.bytes, 0);
  if (!s.go.length || s.refused) { show("No previews to clear", [make("ul", {}, ...stay), make("div", { className: "note", textContent: s.go.length ? s.refused : "" })], ""); return; }
  show("Clear old previews?", [make("ul", {}, line(`${count(s.go.length, "preview")}, ${size(total)}, that no scan needs`), ...stay), make("div", { className: "note", textContent: BIN }),
    ...(s.crowded ? [make("div", { className: "note warn", textContent: CROWDED })] : [])], "Move to Recycle Bin", async () => {
    const done = await said("previews", { confirm: s.go.map((p) => p.name) });
    return `${count(done.deleted.length, "preview")} in the Recycle Bin (${size(done.bytes)}). Empty it to get the room back.${done.kept ? ` ${done.kept} stayed. ${done.problem || ""}` : ""}`;
  });
};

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
