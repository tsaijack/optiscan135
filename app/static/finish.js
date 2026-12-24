// "Archive roll…" of the menu of a roll: which frames are exported, which are not and which were changed since; then the archive ("parcel" here) is made and
// read again; then the one question, whether the scans go to the Recycle Bin. What is done is done by the program (app/finish.py), and goes on
// when the page is loaded anew. Local addition (Film-scanner, 2026-12-24), not upstream; opened by rolls.js.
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

async function request(what, more = {}) {
  await window.optiscanSave?.();  // a correction made a moment ago counts
  const r = await fetch("/api/rolls/finish", { method: "POST", body: JSON.stringify({ what, id: roll.id, ...more }) }).catch(() => null), out = await r?.json().catch(() => ({}));
  if (!r?.ok) throw new Error(out?.error || "The program does not answer");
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
      text.textContent = s.stopping ? "Stopping after this frame…" : s.text || "One moment…";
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

// ---------- 1: what is exported ----------
function choose(l) {
  const out = new Set(), of = (state) => l.frames.filter((f) => f.state === state && !out.has(f)).map((f) => f.number);
  const list = make("ul"), chips = make("div", { className: "finish-frames" });
  const go = ["Create archive", () => step("make", `Archiving ${l.name}`, { leave: [...out].map((f) => [f.strip, f.n]) }), "primary"];
  const draw = () => {
    const [done, changed, none] = ["exported", "changed", "none"].map(of), where = [...new Set(l.frames.filter((f) => f.state === "exported").flatMap((f) => f.where))];
    const left = l.frames.filter((f) => out.has(f)).map((f) => f.number);
    list.replaceChildren(...[
      done.length && li(`Exported: ${spoken(done)}, in ${where.join(" and ")}`),
      changed.length && li(`Changed after the export: ${spoken(changed)}. Exported again now, the older file stays`, true),
      none.length && li(`Not exported: ${spoken(none)}. Exported now`, true),
      left.length && li(`Left out: ${spoken(left)}. Nothing of ${left.length === 1 ? "it" : "them"} is kept`, true),
    ].filter(Boolean));
    for (const c of chips.children) { const f = l.frames[+c.dataset.i]; c.classList.toggle("out", out.has(f)); c.setAttribute("aria-pressed", String(!out.has(f))); }
    if (row.firstElementChild) row.firstElementChild.disabled = out.size === l.frames.length;
  };
  l.frames.forEach((f, i) => {
    const c = make("button", { textContent: f.number, className: f.state, title: `Frame ${f.number}: frame ${f.label} of ${f.strip}. Click to leave it out, or to take it in again`, onclick: () => { if (!out.delete(f)) out.add(f); draw(); } });
    c.dataset.i = i;
    chips.append(c);
  });
  show(`Archive ${l.name}`, [list, chips, note("Click a number to leave that frame out."),
    note("Pictures (JPEG), negatives (DNG), infrared pictures, darkroom notes and a contact sheet go into:"), place(l.folder),
    ...(l.cloud ? [note(`${l.cloud} copies this folder to the internet.`, true)] : []),
    ...(l.earlier.files ? [note(`${count(l.earlier.files, "earlier export")} (${size(l.earlier.bytes)}) inside the strips ${l.earlier.files === 1 ? "is" : "are"} copied there too.`)] : []),
    ...(l.previews.length ? [note(`${count(l.previews.length, "preview")} in this roll ${l.previews.length === 1 ? "is" : "are"} left alone.`)] : []),
    note(`About ${size(l.need)} more on the disk. The scans stay until you are asked.`)], [go, ["Cancel", () => ask.close()]]);
  draw();
}

// ---------- 2: the question ----------
function question(p) {
  const lines = [li(`${count(p.frames, "frame")}, ${count(p.files, "file")}, ${size(p.bytes)}. Every file was read again from the disk`)];
  if (p.left.length) lines.push(li(`Left out: ${spoken(p.left)}. ${p.left.length === 1 ? "It goes" : "They go"} with the scans`, true));
  if (p.without_infrared.length) lines.push(li(`Scanned without infrared: ${spoken(p.without_infrared)}`));
  for (const why of new Set(p.unrepaired.map((u) => u[1]))) {
    const them = p.unrepaired.filter((u) => u[1] === why).map((u) => u[0]);
    lines.push(li(`Dust marked but not repaired in ${them.length === 1 ? "frame" : "frames"} ${spoken(them)}: ${why}`, true));
  }
  const inside = [note("Archive created:"), place(p.folder), make("ul", {}, ...lines)], look = ["Open folder", () => reveal(p.folder)];
  if (p.refused) { show(`${p.name}: the scans stay`, [...inside, note(p.refused, true)], [look, close]); return; }
  inside.push(make("div", { className: "note finish-question", textContent: `Move the scans of ${count(p.strips.length, "strip")} (${size(p.scans)}) to the Recycle Bin?` }),
    note("Only the archive stays then. It cannot be edited here any more; until the Recycle Bin is emptied the scans can be put back."));
  if (p.crowded) inside.push(note("The Recycle Bin is nearly full: Windows will remove the oldest things in it for good to make room.", true));
  show(`${p.name}: move the scans away?`, inside, [["Move to Recycle Bin", () => step("remove", `Archiving ${p.name}`, { confirm: p.strips }, false), "primary"], look, ["Keep the scans", () => ask.close()]]);
}
function gone(g) {
  over = () => {  // as after a strip is deleted (strips.js): every window anew, with nothing open
    sessionStorage.removeItem("optiscan-frame-picks");
    sessionStorage.removeItem("optiscan-row");
    for (const k of ["", "-edit", "-before", "-scanner", "-ready"]) {  // what strip.js remembers of the strips that went
      try { if (g.strips.includes(JSON.parse(sessionStorage.getItem(`optiscan-strip${k}`))?.id)) sessionStorage.removeItem(`optiscan-strip${k}`); } catch { /* nothing remembered */ }
    }
    sessionStorage.setItem("optiscan-tab", "rolls");
    sessionStorage.setItem("optiscan-strips-said", `${roll.name} is archived: ${g.folder}`);
    location.reload();
  };
  show(`${roll.name} is archived`, [note(`${count(g.strips.length, "strip")} went to the Recycle Bin. Empty it to get the room back. The pictures and the negatives are in:`), place(g.folder)],
    [["Open folder", () => reveal(g.folder)], close]);
}

export function askFinish(of) {
  roll = { id: of.id, name: of.name };
  return step("look", `Archive ${of.name}`, {});
}
/** The page was loaded anew while a roll is being finished: `rolls` are those there are. */
export async function goOn(rolls) {
  const s = await fetch("/api/rolls/finish").then((r) => (r.ok ? r.json() : null)).catch(() => null), of = s?.running && rolls.find((r) => r.id === s.roll);
  if (!of || ask.open) return;
  roll = { id: of.id, name: of.name };
  try { await answered(s.what, await follow(`Archiving ${of.name}`, s.what !== "remove")); } catch (e) { show(`Archiving ${of.name}`, [note(e.message)], [close]); }
}
