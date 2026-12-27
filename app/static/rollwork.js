// The Dust window with a roll chosen: "Repair all" and "Read all frames" are of the whole roll, one strip after the other, with
// one bar and one Stop, and the frames of the other strips have their signs too. The work is the program's (app/rollwork.py):
// it goes on whichever strip is looked at. The two buttons say how many frames are left to do, with a strip alone too: the program
// passes over what is done, and that is seen before the press. With one strip nothing else here does anything. Local addition (Film-scanner,
// 2026-12-24), not upstream: docs/several-strips.md.
const el = (name) => document.getElementById(name), id = optiscanStrip.id;  // of dust.html
const many = () => (window.optiscanMany?.active ? window.optiscanMany : null);
const POLL = 600;  // ms
const SIGNS = { current: ["✓ Repaired", "repaired"], changed: ["↻ Repair again", "repaired before, but its marks or settings have changed since"] };
const plural = (n) => (n === 1 ? "" : "s");
let work = null, seen = "", timer = 0, asking = false;  // work: what the program said last
let states = {}, telling = 0, again = 0;  // strip -> {states, infrared_read} of its frames

const box = document.createElement("div");
box.id = "roll-work";
box.innerHTML = '<div class="roll-bar" hidden><i></i></div><div class="text note" role="status"></div><div class="row" hidden><button class="big" title="End in a few seconds. The frames already done are kept, and the strips after this one are not begun">Stop</button></div>';
el("all-note").after(box);
const [bar, line, stopRow] = box.children;

const own = { repair: el("repair-all"), read: el("ir-read-all") }, only = {};
for (const [what, b] of Object.entries(own)) {  // below it, when what is left lies on more strips than the one shown
  const row = document.createElement("div");
  row.className = "row only-this";
  row.hidden = true;
  row.innerHTML = "<button></button>";
  row.firstChild.onclick = () => begin(what, [id]);
  b.parentNode.after(row);
  only[what] = row;
}
const told = (s) => (s === id && window.optiscanDust?.info()) || states[s];
/** The frames left to read or to repair, those not read yet with them: {strip: [numbers], or null while it is not known}. The page knows its own strip best. */
function left(what) {
  const strips = many()?.list.strips.filter((s) => !s.missing).map((s) => s.id) || [id];
  return Object.fromEntries(strips.map((s) => {
    const now = told(s);
    return [s, !now ? null : what === "repair" ? now.to_repair : Object.keys(now.infrared_read).filter((n) => now.infrared_read[n] === false)];
  }));
}
const sum = (of) => Object.values(of).reduce((all, frames) => all + (frames?.length || 0), 0);
const listed = (a) => (a.length < 2 ? a.join() : `${a.slice(0, -1).join(", ")} and ${a[a.length - 1]}`);
const place = (strip) => many()?.strips().indexOf(strip) + 1 || strip;
const WORDS = {
  read: { some: "Read new frames", left: (n) => `Read ${n} new frame${plural(n)}`, about: (n, of) => `The infrared of ${n} of ${of} has not been read yet`, does: "It is looked through for dust, one frame after the other. The other frames, and what you set in them, stay as they are" },
  repair: { some: "Repair frames", left: (n) => `Repair ${n} frame${plural(n)}`, about: (n, of) => `${n} of ${of} ${n === 1 ? "is" : "are"} not read yet, marked and not repaired yet, or changed since the repair`, does: "The infrared is read first where nobody has, Repair mould is used as it is set above, then they are repaired one after the other; the other frames stay as they are" },
};
/** Nothing is left: [what the button says, its hint]. "All repaired" is not said of frames in which nobody has looked for dust yet. */
function nothing(what, of) {
  if (what === "read") return ["All frames read", `The infrared of ${of} has been read, as far as there is one`];
  const wait = sum(left("read")), repaired = Object.keys(left("repair")).some((s) => Object.values(told(s)?.states || {}).includes("current"));
  if (wait || !repaired) return ["Nothing to repair", `Nothing is marked in ${of} that is not repaired.${wait ? ` The infrared of ${wait} frame${plural(wait)} has not been read: the marks there are of another cut. Open the frame and press Read this frame to put them aside` : ""}`];
  return ["All frames repaired", `Everything that is marked in ${of} is repaired`];
}
/** What the two buttons say and whether they can be pressed; after every drawing of the page (dust.html). */
function buttons() {
  const roll = many(), busy = asking || !!(roll && work?.running) || !!window.optiscanDust?.running();
  const count = roll ? roll.list.length : el("cards").children.length, of = `the ${count} frame${plural(count)} of ${roll ? `the roll${roll.name ? ` "${roll.name}"` : ""}` : "this strip"}`;
  window.optiscanMould?.busy(!!window.optiscanDust?.working() || !!(roll && (asking || work?.running && work.strips.some((s) => roll.strips().includes(s)))));
  document.querySelector("#whole h2").textContent = roll ? "Whole roll" : "Whole strip";
  for (const [what, b] of Object.entries(own)) {
    const words = WORDS[what], now = left(what), n = sum(now), known = Object.values(now).every(Boolean);
    const on = Object.keys(now).filter((s) => now[s]?.length), here = now[id]?.length || 0;
    const where = roll ? `, on strip${plural(on.length)} ${listed(on.map(place))}` : "";
    if (!known) say(b, words.some, "How many frames are left is not known yet: the strips are being opened. Frames that are done stay as they are");
    else if (n) say(b, words.left(n), `${words.about(n, of)}${where}. ${words.does}`);
    else say(b, ...nothing(what, of));
    b.disabled = busy || (known && !n);
    only[what].hidden = !(known && here && on.length > 1);
    only[what].firstChild.disabled = busy;
    if (here) say(only[what].firstChild, `This strip only (${here})`, `Only what is left on strip ${place(id)}, the strip of the frame shown: ${here} frame${plural(here)}`);
    if (what === "read") el("ir-read-all-row").hidden = known && !Object.keys(now).some((s) => Object.values(told(s).infrared_read).some((v) => v !== null));  // no infrared picture in any of them
    else b.classList.toggle("primary", !!n && !busy);
  }
  labels();
}
/** The word on the label of each strip in the grid (manystrips.js): its part of the number on the button. No tick where a frame was not read, or where nobody
    could look for dust and nothing is repaired; no word while it is not known. */
function labels() {
  const repair = left("repair"), read = left("read");
  for (const edge of document.querySelectorAll(".strip-edge")) {
    const s = edge.dataset.strip, n = repair[s]?.length, now = told(s);
    const done = n === 0 && !read[s].length && (Object.values(now.states).includes("current") || Object.values(now.infrared_read).includes(true));
    const text = n ? ` \u00b7 ${n} to repair` : done ? " \u00b7 \u2713" : "", old = edge.querySelector("b");
    if ((old?.textContent || "") === text) continue;
    old?.remove();
    if (text) edge.append(Object.assign(document.createElement("b"), { textContent: text, title: n ? "" : "Nothing is left to repair", ...(done ? { role: "img", ariaLabel: "nothing left to repair" } : {}) }));
  }
}
function say(b, text, title) { if (b.textContent !== text) b.textContent = text; if (b.title !== title) b.title = title; }
for (const [what, b] of Object.entries(own)) b.addEventListener("click", (e) => {  // before the page's own answer to it
  const roll = many();
  if (!roll) return;
  e.stopImmediatePropagation();
  begin(what, roll.strips());
}, true);
async function begin(what, strips) {
  if (asking || work?.running) return;
  asking = true;
  buttons();
  let wrong = "";
  if ((await window.optiscanSettled?.()) === false) wrong = "The marks of this frame are not saved yet: nothing was begun.";
  else {
    const r = await fetch("/api/rolls/work", { method: "POST", body: JSON.stringify({ what, strips }) }).catch(() => null);
    if (!r?.ok) wrong = (await r?.json().catch(() => null))?.error || "The program does not answer.";
  }
  asking = false;
  if (wrong) { window.optiscanDust?.say(wrong); buttons(); return; }
  look();
}
stopRow.firstChild.onclick = async () => {
  stopRow.firstChild.disabled = true;
  await fetch("/api/rolls/work/stop", { method: "POST", body: "{}" }).catch(() => {});
  look();
};

// ---------- how far it is ----------
async function look() {
  clearTimeout(timer);
  const now = await fetch("/api/rolls/work").then((r) => r.json()).catch(() => null);
  if (now) work = now;
  if (!work?.what) return;
  if (work.running) timer = setTimeout(look, POLL);
  const job = work.job, key = JSON.stringify([work.running, work.at, job?.batch?.at, work.done.length]);
  if (key !== seen) {
    seen = key;
    const counted = signs();
    if (!work.running) await counted;  // the buttons can be pressed again: with what is left now
    if (work.running && work.strips[work.at - 1] === id && job?.running) window.optiscanDust?.follow();  // this very strip: its frame shows the pieces as they come
    else window.optiscanDust?.told();
  }
  show();
}
const STEP = { looking: "looking which frames are left", infrared: "reading the infrared", mould: "finding the mould threads", developing: "developing the frame", waiting: "waiting for the export that is running", model: "getting the repair ready", mending: "repairing", writing: "writing the repaired frame" };
function show() {
  const roll = many(), on = work.running;
  bar.hidden = stopRow.hidden = !on;
  document.body.classList.toggle("roll-works", on);  // one Stop on the page, not two
  if (on) {
    const b = work.job?.batch, n = work.strips.length, frame = b?.of && b.at ? (b.at - 1) / b.of : 0, strip = work.strips[work.at - 1];
    const row = work.job?.frame && roll?.list.of(strip, work.job.frame);
    bar.firstChild.style.width = `${(100 * (Math.max(0, work.at - 1) + frame)) / n}%`;
    stopRow.firstChild.disabled = work.stopping;
    line.textContent = work.stopping ? "Stopping…" : `${work.what === "repair" ? "Repairing" : "Reading"} ${n > 1 ? `the roll: strip ${work.at} of ${n}` : `strip ${place(strip)}`}${row ? `, frame ${roll.list.text(row)}` : b?.of && b.at ? `, its frame ${b.at} of ${b.of}` : ""}${STEP[work.job?.step] ? `, ${STEP[work.job.step]}` : ""}`;
  } else line.textContent = roll && work.strips.includes(id) ? ended(roll) : "";
  buttons();
}
function ended(roll) {
  const all = (kind) => work.done.reduce((sum, d) => sum + (d.batch?.[kind]?.length || 0), 0), some = (n, words) => (n ? [`${n} ${words}`] : []);
  const parts = work.what === "repair" ? [...some(all("repaired"), "repaired"), ...some(all("already"), "repaired before"), ...some(all("unmarked"), "with nothing marked"), ...some(all("failed"), "failed"), ...some(all("read"), "read first")]
    : [...some(all("read"), "read"), ...some(all("already"), "read before"), ...some(all("failed"), "failed")];
  const called = (strip) => `Strip ${place(strip)}`, rest = work.strips.length - work.done.length;
  const wrong = work.done.flatMap((d) => [...(d.error ? [`${called(d.strip)}: ${d.error}.`] : []), ...(d.batch?.failed || []).map((f) => `Frame ${roll.list.text(roll.list.of(d.strip, f.frame))}: ${f.why}.`)]);
  return [`${work.what === "repair" ? "Repair" : "Reading"}${work.strips.length > 1 ? "" : ` of strip ${place(work.strips[0])}`}${work.stopped ? " was stopped" : ""}: ${parts.join(", ") || (work.stopped ? `nothing was ${work.what === "repair" ? "repaired" : "read"} yet` : "nothing to do")}${rest > 0 ? `; ${rest} strip${plural(rest)} not begun` : ""}.`, ...wrong].join(" ");
}

// ---------- the signs on the frames of the other strips ----------
async function signs() {
  clearTimeout(again);
  const strips = many()?.strips();
  if (!strips) return;
  const mine = ++telling;
  const got = await Promise.all(strips.map((s) => fetch(optiscanStrip.url("/api/dust/states", s)).then((r) => (r.ok ? r.json() : null)).catch(() => null)));
  window.optiscanRollState?.ask();
  if (mine !== telling) return;
  states = Object.fromEntries(strips.map((s, i) => [s, got[i]]));
  if (Object.values(left("repair")).includes(null)) again = setTimeout(signs, 2000);  // one is still being opened
  paint();
  if (work) show(); else buttons();
}
function paint() {
  for (const card of document.querySelectorAll(".mates .mate")) {
    const of = states[card.dataset.strip], sign = SIGNS[of?.states?.[card.dataset.own]], read = of?.infrared_read?.[card.dataset.own];
    card.querySelectorAll("em, b").forEach((e) => e.remove());
    if (sign) card.append(Object.assign(document.createElement("em"), { className: `mended ${of.states[card.dataset.own]}`, textContent: sign[0], title: sign[1] }));
    if (read === true || read === false) card.append(Object.assign(document.createElement("b"), { className: read ? "" : "unread", textContent: read ? "IR ✓" : "IR not read" }));
  }
}
window.optiscanRollWork = { buttons, signs };
window.addEventListener("optiscan:row", () => { paint(); buttons(); window.optiscanMany?.ready.then(signs); });  // the row was drawn anew
window.optiscanMany?.ready.then(signs);
buttons();
look();
