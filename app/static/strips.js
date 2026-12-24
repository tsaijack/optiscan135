// What is asked and done to a strip beyond choosing it: moved to the Recycle Bin, its large files cleared, old previews cleared,
// a frame during which the holder swung straightened, and its undo. Each asks first and says what goes. The Rolls page (rolls.js)
// lists the strips and calls these from its menus. Local addition (Film-scanner, 2026-12-22; the list moved to rolls.js
// 2026-12-24), not upstream: the dialog is made here, the server's part is app/strips.py and app/clearing.py.
const make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
export const page = { say() {}, load() {}, get strips() { return []; } };  // of the page that lists the strips (rolls.js): a line for the person, the list read again, the list

document.head.append(make("link", { rel: "stylesheet", href: "strips.css" }));
const ask = make("dialog", { id: "strips-ask", className: "strips-ask" }), asked = make("h3", { id: "strips-ask-title" }), about = make("div"), wrong = make("div", { className: "note err" });
const go = make("button"), keepIt = make("button", { autofocus: true });
ask.setAttribute("aria-labelledby", "strips-ask-title");
ask.append(asked, about, make("div", { className: "row" }, go, keepIt), wrong);
document.body.append(ask);

let working = false;
const say = (...a) => page.say(...a);
export const frames = (s) => (s.frames.length ? `${s.frames.length === 1 ? "Frame" : "Frames"} ${s.frames.join(", ")}` : s.preview ? "Preview only" : "Whole strip");

/** The strip that is open: "straighten" or "undo". */
export async function straighten(what) {
  say(what === "undo" ? "Putting the lines back…" : "Straightening: about ten seconds…");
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
  page.load();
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
    try {
      const text = await does();
      ask.close();
      if (text) say(text);
    } catch (e) { wrong.textContent = e.message; }
    go.disabled = keepIt.disabled = working = false;
    page.load();
  };
  ask.showModal();
  keepIt.focus();
}
ask.addEventListener("cancel", (e) => { if (working) e.preventDefault(); });  // Esc while the files are being moved
const failed = (e) => say(e.message, true);
const name = (s) => make("div", { className: "strip-what" }, make("b", { textContent: (s.label || s.name).split(" · ")[0] }), ` · ${frames(s)} · ${s.dpi || "?"} dpi`, make("span", { textContent: s.name }));

export async function askDelete(row) {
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
    sessionStorage.setItem("optiscan-tab", "rolls");
    sessionStorage.setItem("optiscan-strips-said", text);
    location.reload();
  }, !inside);
}

export async function askClear(row) {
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
export async function askPreviews() {
  let s;
  try { s = await said("previews"); } catch (e) { failed(e); return; }
  const stay = Object.entries(s.stay).map(([why, n]) => line(`${n} stay${n === 1 ? "s" : ""}, ${STAY[why]}`)), total = s.go.reduce((sum, p) => sum + p.bytes, 0);
  if (!s.go.length || s.refused) { show("No previews to clear", [make("ul", {}, ...stay), make("div", { className: "note", textContent: s.go.length ? s.refused : "" })], ""); return; }
  show("Clear old previews?", [make("ul", {}, line(`${count(s.go.length, "preview")}, ${size(total)}, that no scan needs`), ...stay), make("div", { className: "note", textContent: BIN }),
    ...(s.crowded ? [make("div", { className: "note warn", textContent: CROWDED })] : [])], "Move to Recycle Bin", async () => {
    const done = await said("previews", { confirm: s.go.map((p) => p.name) });
    return `${count(done.deleted.length, "preview")} in the Recycle Bin (${size(done.bytes)}). Empty it to get the room back.${done.kept ? ` ${done.kept} stayed. ${done.problem || ""}` : ""}`;
  });
}

/** Free space of every strip: what each could free is asked for first (the same question as for one). */
export async function askClearAll() {
  const names = page.strips.filter((s) => !s.preview).map((s) => s.name), able = [];
  let bytes = 0;
  for (const n of names) {
    say(`Looking at the strips: ${able.length} of ${names.length}…`);
    try { const s = await said(`clear?name=${encodeURIComponent(n)}`); if (s.files) { able.push(n); bytes += s.bytes; } } catch (e) { /* one that cannot be read is left out */ }
  }
  say("");
  if (!able.length) { show("Nothing to free", [make("div", { className: "note", textContent: "No strip holds large files that the program could make again." })], ""); return; }
  show("Free space of all strips?", [make("ul", {}, line(`${size(bytes)} in ${count(able.length, "strip")}: pictures and repaired frames that the program makes again. Opening these strips then takes longer the first time`)),
    make("div", { className: "note", textContent: "The scans themselves, your edits, cuts, dust marks, repairs and exported files all stay. These files are removed at once, not moved to the Recycle Bin." })],
  `Free ${size(bytes)}`, async () => {
    let freed = 0;
    const not = [];
    for (const n of able) try { freed += (await said("clear", { confirm: n })).bytes; } catch (e) { not.push(e.message); }
    return `${size(freed)} freed.${not.length ? ` ${count(not.length, "strip")} left as before: ${not[0]}` : ""}`;
  });
}
