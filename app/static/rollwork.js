// The Dust window with a roll chosen: "Repair all" and "Read all frames" are of the whole roll, one strip after the other, with
// one bar and one Stop, and the frames of the other strips have their signs too. The work is the program's (app/rollwork.py):
// it goes on whichever strip is looked at. The two buttons have the same words with a strip alone, and say of how many frames
// they are; with one strip nothing else here does anything. Local addition (Film-scanner,
// 2026-12-24), not upstream: docs/several-strips.md.
const el = (name) => document.getElementById(name), id = optiscanStrip.id;  // of dust.html
const many = () => (window.optiscanMany?.active ? window.optiscanMany : null);
const POLL = 600;  // ms
const SIGNS = { current: ["✓ Repaired", "repaired"], changed: ["↻ Repair again", "repaired before, but its marks or settings have changed since"] };
const plural = (n) => (n === 1 ? "" : "s");
let work = null, seen = "", timer = 0, asking = false;  // work: what the program said last
let states = {}, telling = 0;  // strip -> {states, infrared_read} of its frames

const box = document.createElement("div");
box.id = "roll-work";
box.innerHTML = '<div class="roll-bar" hidden><i></i></div><div class="text note" role="status"></div><div class="row" hidden><button class="big" title="End in a few seconds. The frames already done are kept, and the strips after this one are not begun">Stop</button></div>';
el("all-note").after(box);
const [bar, line, stopRow] = box.children;

const own = { repair: el("repair-all"), read: el("ir-read-all") };
const unread = () => Object.values(states).reduce((sum, s) => sum + Object.values(s?.infrared_read || {}).filter((v) => v === false).length, 0);
/** What the two buttons say and whether they can be pressed; after every drawing of the page (dust.html). */
function buttons() {
  const roll = many(), n = roll?.strips().length, count = roll ? roll.list.length : el("cards").children.length, few = count ? ` (${count})` : "";
  const of = `every frame of ${roll ? `the roll${roll.name ? ` "${roll.name}"` : ""}, ${count} frame${plural(count)} on ${n} strip${plural(n)}` : `this strip${count ? `, ${count} frame${plural(count)}` : ""}`}, one after the other`;
  say(own.repair, `Repair all${few}`, `Repair ${of}. Frames that are repaired as they are marked now are passed over. Only what is marked is repaired: the infrared is not read by it`);
  say(own.read, `Read all frames${few}`, `Look for dust in the infrared picture of ${of}. Frames that were read, and what you set in them, are left as they are`);
  if (!roll) return;
  own.repair.disabled = asking || !!work?.running;
  own.read.disabled = own.repair.disabled || !unread();
  if (unread()) el("ir-read-row").hidden = false;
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
    signs();
    if (work.running && work.strips[work.at - 1] === id && job?.running) window.optiscanDust?.follow();  // this very strip: its frame shows the pieces as they come
    else window.optiscanDust?.told();
  }
  show();
}
const STEP = { looking: "looking which frames are left", infrared: "finding dust in infrared", developing: "developing the frame", waiting: "waiting for the export that is running", model: "getting the repair ready", mending: "repairing", writing: "writing the repaired frame" };
function show() {
  const roll = many(), on = work.running;
  bar.hidden = stopRow.hidden = !on;
  document.body.classList.toggle("roll-works", on);  // one Stop on the page, not two
  if (on) {
    const b = work.job?.batch, n = work.strips.length, frame = b?.of && b.at ? (b.at - 1) / b.of : 0, strip = work.strips[work.at - 1];
    const row = work.job?.frame && roll?.list.of(strip, work.job.frame);
    bar.firstChild.style.width = `${(100 * (Math.max(0, work.at - 1) + frame)) / n}%`;
    stopRow.firstChild.disabled = work.stopping;
    line.textContent = work.stopping ? "Stopping…" : `${work.what === "repair" ? "Repairing" : "Reading"} the roll: strip ${work.at} of ${n}${row ? `, frame ${roll.list.text(row)}` : b?.of && b.at ? `, its frame ${b.at} of ${b.of}` : ""}${STEP[work.job?.step] ? `, ${STEP[work.job.step]}` : ""}`;
  } else line.textContent = roll && work.strips.includes(id) ? ended(roll) : "";
  buttons();
}
function ended(roll) {
  const all = (kind) => work.done.reduce((sum, d) => sum + (d.batch?.[kind]?.length || 0), 0), some = (n, words) => (n ? [`${n} ${words}`] : []);
  const parts = work.what === "repair" ? [...some(all("repaired"), "repaired"), ...some(all("already"), "repaired before"), ...some(all("unmarked"), "with nothing marked"), ...some(all("failed"), "failed")]
    : [...some(all("read"), "read"), ...some(all("already"), "read before"), ...some(all("failed"), "failed")];
  const called = (strip) => `Strip ${roll.strips().indexOf(strip) + 1 || strip}`, left = work.strips.length - work.done.length;
  const wrong = work.done.flatMap((d) => [...(d.error ? [`${called(d.strip)}: ${d.error}.`] : []), ...(d.batch?.failed || []).map((f) => `Frame ${roll.list.text(roll.list.of(d.strip, f.frame))}: ${f.why}.`)]);
  const not = work.what === "repair" ? unread() : 0;
  return [`${work.what === "repair" ? "Repair all" : "Read all"}${work.stopped ? " was stopped" : ""}: ${parts.join(", ") || "nothing to do"}${left > 0 ? `; ${left} strip${plural(left)} not begun` : ""}.`, ...wrong,
    ...(not ? [`The infrared of ${not} frame${plural(not)} has not been read: only what you marked is repaired there.`] : [])].join(" ");
}

// ---------- the signs on the frames of the other strips ----------
async function signs() {
  const strips = many()?.strips();
  if (!strips) return;
  const mine = ++telling;
  const got = await Promise.all(strips.map((s) => fetch(optiscanStrip.url("/api/dust/states", s)).then((r) => (r.ok ? r.json() : null)).catch(() => null)));
  if (mine !== telling) return;
  states = Object.fromEntries(strips.map((s, i) => [s, got[i]]));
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
window.optiscanRollWork = { buttons };
window.addEventListener("optiscan:row", () => { paint(); buttons(); window.optiscanMany?.ready.then(signs); });  // the row was drawn anew
window.optiscanMany?.ready.then(signs);
look();
