// "Archive roll…" of the menu of a roll: which frames are exported, which are not and which were changed since; then the archive ("parcel" here) is made and
// read again; then the one question, whether the scans go to the Recycle Bin. What is done is done by the program (app/finish.py), and goes on
// when the page is loaded anew. The pictures and the archive have a place each, chosen here once; the original scans go into the archive too unless the
// tick is taken out. "Open archived roll…" (archived.js) uses the same dialog. Local addition (Film-scanner, 2026-12-24), not upstream; opened by rolls.js.
import { opener } from "./archived.js";
import { pref, setPref } from "./prefs.js";
import { reveal } from "./rollplace.js";

const make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const size = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`);
const count = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;
const title = make("h3", { id: "finish-title" }), body = make("div"), wrong = make("div", { className: "note err" }), row = make("div", { className: "row" });
const ask = make("dialog", { className: "strips-ask" }, title, body, wrong, row);
ask.id = "finish-ask";
ask.setAttribute("aria-labelledby", "finish-title");
document.body.append(ask);

let roll = null, busy = false, over = null;  // over: what closing does once the scans are gone
let out = new Set(), keep = true;  // the frames left out, as "strip n", and whether the scans are kept: what stays while the places are changed
ask.addEventListener("cancel", (e) => { if (busy) e.preventDefault(); });
ask.addEventListener("close", () => { over?.(); });

/** 1, 2, 3, 5 as "1-3, 5" (finish.spoken). */
function spoken(numbers) {
  const runs = [];
  for (const n of numbers) if (runs.length && n === runs.at(-1)[1] + 1) runs.at(-1)[1] = n; else runs.push([n, n]);
  return runs.map(([a, b]) => (a === b ? a : b === a + 1 ? `${a}, ${b}` : `${a}-${b}`)).join(", ");
}
const li = (text, warn = false) => make("li", { textContent: text, className: warn ? "warn" : "" });
const note = (text, warn = false) => make("div", { className: `note${warn ? " warn" : ""}`, textContent: text });
const place = (folder) => make("div", { className: "place", textContent: folder });
/** `buttons`: [text, what it does, "primary"?]; the first one has the focus when it changes nothing. */
function show(heading, inside, buttons) {
  title.textContent = heading;
  body.replaceChildren(...inside);
  wrong.textContent = "";
  row.replaceChildren(...buttons.map(([text, does, kind]) => make("button", { textContent: text, onclick: does, className: kind || "" })));
  if (!ask.open) ask.showModal();
  row.lastElementChild?.focus();
}
const close = ["Close", () => ask.close()];

async function post(way, body, to = "/api/rolls/finish") {
  const r = await fetch(`${to}${way}`, { method: "POST", body: JSON.stringify(body) }).catch(() => null), got = await r?.json().catch(() => ({}));
  if (!r?.ok) throw new Error(got?.error || "The program does not answer");
  return got;
}
async function request(what, more = {}) {
  await window.optiscanSave?.();  // a correction made a moment ago counts
  await post("", { what, id: roll.id, ...more });
}
/** What Stop does at this moment. */
function stopping(s) {
  if (s.what === "back") return "Stopping. What was copied back so far is removed again; the archive stays as it is.";
  if (s.what === "look") return "Stopping…";
  return s.copying ? "Stopping now, in the middle of a scan file. The files copied so far stay in the archive, and the next time goes on from there." : "Stopping after this frame…";
}
/** Waits for the program, with a bar; gives its last answer. */
async function follow(heading, stoppable) {
  busy = true;
  const bar = make("progress", { max: 1, value: 0 }), text = note("One moment…"), dust = note("");
  const stop = ["Stop", (e) => { e.target.disabled = true; fetch("/api/rolls/finish/stop", { method: "POST", body: "{}" }).catch(() => {}); }];
  show(heading, [bar, text, dust], stoppable ? [stop] : []);
  try {
    for (;;) {
      const s = await fetch("/api/rolls/finish").then((r) => r.json()).catch(() => null);
      if (!s) throw new Error("The program does not answer");
      if (!s.running) return s;
      bar.value = s.part;
      text.textContent = s.stopping ? stopping(s) : s.text || "One moment…";
      dust.textContent = s.now?.what === "dust" && s.now.total ? `Repairing dust: ${Math.round((100 * s.now.done) / s.now.total)} %` : "";
      await new Promise((r) => setTimeout(r, 300));
    }
  } finally { busy = false; }
}
async function step(what, heading, more, stoppable = true) {
  try {
    await request(what, more);
    await answered(what, await follow(heading, stoppable));
  } catch (e) { show(heading, [note(e.message)], [close]); }
}
async function answered(what, s) {
  if (s.error) show(what === "remove" ? "The scans stay" : `${roll.name} is not archived`, [note(s.error)], [close]);
  else if (s.stopped) show("Stopped", [note("What was written stays, and is used when you archive the roll again. The scans were not touched.")], [close]);
  else if (s.gone) gone(s.gone);
  else if (s.parcel) question(s.parcel);
  else if (s.look) choose(s.look);
  else ask.close();
}

// ---------- 1: what is exported, and where it goes ----------
/** One of the two places: its words, its folder, and another folder for all rolls. `key`: its name among the choices (rollfolder.py). */
function where(words, at, key, usual, l) {
  const again = async (folder) => { await setPref(key, { ...pref(key, {}), folder }); await step("look", `Archive ${l.name}`, {}); };
  const other = make("button", { textContent: "Change…", title: "Choose the folder in which the folders of all rolls are made", onclick: async () => {
    try {
      const got = await post("", key === "roll-archive" ? { for: "archive" } : {}, "/api/rolls/exports/choose");
      if (!got.cancelled) await again(got.path);
    } catch (e) { wrong.textContent = e.message; }
  } });
  return make("div", { className: "finish-place" }, make("div", { className: "row" }, make("span", { className: "note", textContent: words }), other, ...(at.chosen ? [make("button", { textContent: usual[0], title: usual[1], onclick: () => again(null) })] : [])),
    ...(at.folder ? [place(at.folder)] : []), ...(at.problem ? [note(at.problem, true)] : []), ...(at.cloud ? [note(`${at.cloud} copies this folder to the internet.`, true)] : []));
}
function choose(l) {
  const id = (f) => `${f.strip} ${f.n}`, of = (state) => l.frames.filter((f) => f.state === state && !out.has(id(f))).map((f) => f.number);
  const list = make("ul"), chips = make("div", { className: "finish-frames" }), room = note(""), s = l.scans, bad = l.problem || l.archive.problem, one = l.folder === l.archive.folder;
  const tick = make("input", { type: "checkbox", id: "finish-keep", checked: keep && !!s && !s.refused, disabled: !s || !!s.refused, onchange: () => { keep = tick.checked; draw(); } });
  const go = ["Create archive", () => step("make", `Archiving ${l.name}`, { leave: l.frames.filter((f) => out.has(id(f))).map((f) => [f.strip, f.n]), scans: tick.checked }), "primary"];
  const draw = () => {
    const [done, changed, none] = ["exported", "changed", "none"].map(of), at = [...new Set(l.frames.filter((f) => f.state === "exported").flatMap((f) => f.where))];
    const left = l.frames.filter((f) => out.has(id(f))).map((f) => f.number);
    list.replaceChildren(...[
      done.length && li(`Exported: ${spoken(done)}, in ${at.join(" and ")}`),
      changed.length && li(`Changed after the export: ${spoken(changed)}. Exported again now, the older file stays`, true),
      none.length && li(`Not exported: ${spoken(none)}. Exported now`, true),
      left.length && li(`Left out: ${spoken(left)}. ${tick.checked ? "Only their scan is kept" : `Nothing of ${left.length === 1 ? "it" : "them"} is kept`}`, true),
    ].filter(Boolean));
    for (const c of chips.children) { const f = l.frames[+c.dataset.i]; c.classList.toggle("out", out.has(id(f))); c.setAttribute("aria-pressed", String(!out.has(id(f)))); }
    if (row.firstElementChild) row.firstElementChild.disabled = left.length === l.frames.length || !!bad;
    const pictures = l.need.pictures, archive = l.need.archive + (tick.checked ? s.more : 0);
    room.textContent = `${one ? `About ${size(pictures + archive)} more on the disk.` : `About ${size(pictures)} more for the pictures and ${size(archive)} for the archive.`} The scans stay until you are asked.`;
  };
  l.frames.forEach((f, i) => {
    const c = make("button", { textContent: f.number, className: f.state, title: `Frame ${f.number}: frame ${f.label} of ${f.strip}. Click to leave it out, or to take it in again`, onclick: () => { if (!out.delete(id(f))) out.add(id(f)); draw(); } });
    c.dataset.i = i;
    chips.append(c);
  });
  show(`Archive ${l.name}`, [list, chips, note("Click a number to leave that frame out."),
    where("Pictures, to look at and to share: JPEG files and a contact sheet", l, "roll-exports", ["Default", "Back to the folder beside the scans folder"], l),
    where("Archive, to keep for later: the negatives (DNG), the infrared, the notes, the settings and a contact sheet", l.archive, "roll-archive", ["Same as the pictures", "The archive goes into the folder of the pictures"], l),
    make("label", { className: "finish-keep" }, tick, ` Keep the original scans too${s?.bytes ? ` (${size(s.bytes)}, in the archive)` : ""}`),
    ...(s ? [s.refused ? note(s.refused, true) : note("With them the roll can be opened and edited here again.")] : []),
    ...(s?.missing.length ? [note(`The preview ${s.missing.join(", ")} is not there any more and cannot be kept: the colours of its scan may begin otherwise.`, true)] : []),
    ...(s?.unknown.length ? [note(`Nobody can say which preview ${s.unknown.join(", ")} needs: its scan.json cannot be read.`, true)] : []),
    ...(l.earlier.files ? [note(`${count(l.earlier.files, "earlier export")} (${size(l.earlier.bytes)}) inside the strips ${l.earlier.files === 1 ? "is" : "are"} copied to the pictures too.`)] : []),
    ...(l.previews.length ? [note(`${count(l.previews.length, "preview")} in this roll ${l.previews.length === 1 ? "is" : "are"} not exported.`)] : []),
    ...(bad ? [] : [room])], [go, ["Cancel", () => ask.close()]]);
  draw();
}

// ---------- 2: the question ----------
/** A button for each folder there is: the archive has no JPEG in it, and the pictures no negative. */
const looks = (pictures, archive, kind) => (pictures === archive ? [["Open folder", () => reveal(archive), kind]] : [["Open pictures", () => reveal(pictures)], ["Open archive", () => reveal(archive), kind]]);
const folders = (p) => (p.folder === p.archive ? [place(p.folder)] : [note("Pictures:"), place(p.folder), note("Archive:"), place(p.archive)]);
function question(p) {
  const lines = [li(`${count(p.frames, "frame")}, ${count(p.files, "file")}, ${size(p.bytes)}. Every file was read again from the disk`)], k = p.kept;
  if (k) lines.push(li(`The original scans are in it too: ${count(p.strips.length, "strip")}${k.previews.length ? ` and ${count(k.previews.length, "preview")}` : ""}, ${count(k.files, "file")}, ${size(k.bytes)}. Every file was compared with the scan`));
  if (k?.missing.length) lines.push(li(`Not kept, since it is not there any more: the preview ${k.missing.join(", ")}`, true));
  if (p.left.length) lines.push(li(`Left out: ${spoken(p.left)}. ${k ? "Only their scan is in the archive" : p.left.length === 1 ? "It goes with the scans" : "They go with the scans"}`, true));
  if (p.without_infrared.length) lines.push(li(`Scanned without infrared: ${spoken(p.without_infrared)}`));
  for (const why of new Set(p.unrepaired.map((u) => u[1]))) {
    const them = p.unrepaired.filter((u) => u[1] === why).map((u) => u[0]);
    lines.push(li(`Dust marked but not repaired in ${them.length === 1 ? "frame" : "frames"} ${spoken(them)}: ${why}`, true));
  }
  const inside = [note("Archive created:"), ...folders(p), make("ul", {}, ...lines)], look = looks(p.folder, p.archive, "primary");
  if (p.refused) { show(`${p.name}: the scans stay`, [...inside, note(p.refused, true)], [...look, close]); return; }
  const them = `${count(p.strips.length, "strip")}${p.going.length ? ` and ${count(p.going.length, "preview")}` : ""}`;
  inside.push(make("div", { className: "note finish-question", textContent: `Move the scans of ${them} (${size(p.scans)}) to the Recycle Bin?` }),
    ...(k && p.again ? [note(`${size(p.again)} of it is not in the archive: working files, which the program makes again from the scans when it needs them.`)] : []),
    ...p.staying.map(([name, why]) => note(`The preview ${name} stays in the scans folder: ${why}.`)),
    ...(k ? [] : [note("Their previews stay in the scans folder, since they are in no archive. Delete old previews takes them away later.")]),
    note(k ? "The archive is checked once more before. To edit the roll again later: Open archived roll…, at the bottom of this page." : "Only the archive stays then. It cannot be edited here any more; until the Recycle Bin is emptied the scans can be put back."));
  if (p.crowded) inside.push(note("The Recycle Bin is nearly full: Windows will remove the oldest things in it for good to make room.", true));
  show(`${p.name}: move the scans away?`, inside, [["Move to Recycle Bin", () => step("remove", `Archiving ${p.name}`, { confirm: p.strips, previews: p.going }, false)], ...look, ["Keep the scans", () => ask.close()]]);
}
function gone(g) {
  over = () => {  // as after a strip is deleted (strips.js): every window anew, with nothing open
    sessionStorage.removeItem("optiscan-frame-picks");
    sessionStorage.removeItem("optiscan-row");
    for (const k of ["", "-edit", "-before", "-scanner", "-ready"]) {  // what strip.js remembers of the strips that went
      try { if ([...g.strips, ...g.previews].includes(JSON.parse(sessionStorage.getItem(`optiscan-strip${k}`))?.id)) sessionStorage.removeItem(`optiscan-strip${k}`); } catch { /* nothing remembered */ }
    }
    sessionStorage.setItem("optiscan-tab", "rolls");
    sessionStorage.setItem("optiscan-strips-said", `${roll.name} is archived: ${g.folder}`);
    location.reload();
  };
  show(`${roll.name} is archived`, [note(`${count(g.strips.length, "strip")}${g.previews.length ? ` and ${count(g.previews.length, "preview")}` : ""} went to the Recycle Bin. Empty it to get the room back. The archive${g.kept ? ", with the original scans," : ""} is in:`), place(g.folder),
    ...(g.pictures === g.folder ? [] : [note("The pictures are in:"), place(g.pictures)]),
    ...g.stayed.map(([name, why]) => note(`The preview ${name} stays in the scans folder: ${why}.`)),
    ...(g.roll ? [note(`${roll.name} is still among the rolls: ${g.roll}. Its name, its notes and what came into it since are there.`, true)] : [])],
    [...looks(g.pictures, g.folder), close]);
}

// ---------- 3: a roll opened again ----------
const archived = opener({ make, note, place, size, count, show, follow, close, post });

export function askFinish(of) {
  roll = { id: of.id, name: of.name };
  out = new Set();
  keep = true;
  return step("look", `Archive ${of.name}`, {});
}
/** The page was loaded anew, maybe while a roll is being finished: `rolls` are those there are. */
export async function goOn(rolls) {
  document.getElementById("rolls-quiet")?.append(make("button", { textContent: "Open archived roll…", title: "Bring a roll that was archived with its original scans back into the scans folder", onclick: archived.ask }));
  const s = await fetch("/api/rolls/finish").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (s?.running && s.what === "back" && !ask.open) {
    try { archived.answered(await follow("Open an archived roll", true)); } catch (e) { show("Open an archived roll", [note(e.message)], [close]); }
    return;
  }
  const of = s?.running && rolls.find((r) => r.id === s.roll);
  if (!of || ask.open) return;
  roll = { id: of.id, name: of.name };
  try { await answered(s.what, await follow(`Archiving ${of.name}`, s.what !== "remove")); } catch (e) { show(`Archiving ${of.name}`, [note(e.message)], [close]); }
}
