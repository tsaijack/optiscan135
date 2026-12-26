// "Roll" beside Measured: the strips of the roll chosen on the Rolls page start from the same colours, measured from the
// frames that are ticked in the filmstrip (app/rollstart.py). Frames corrected by hand keep the start they were corrected on until the person
// says otherwise, and the last step can be undone. With no roll nothing of this is on the page. Local addition (Film-scanner,
// 2026-12-24), not upstream: docs/roll-start.md.
const $ = (id) => document.getElementById(id), make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const many = () => (window.optiscanMany?.active ? window.optiscanMany : null), scan = () => window.debug?.state.scan, shown = () => window.debug.state.frame;
const TITLE = "The same start colours for every strip of the roll, measured from the frames you tick. Frames you have corrected keep theirs";
const seg = document.querySelector("#film-line .seg"), roll = make("button", { textContent: "Roll", title: TITLE, hidden: true });
seg.append(roll);
const box = make("div", { hidden: true });
box.id = "roll-start";
$("film-line").after(box);
const banner = make("div", { hidden: true });
banner.id = "roll-start-banner";
banner.setAttribute("role", "status");
$("filmstrip").before(banner);
const turning = make("div", { hidden: true });  // the other develop for the whole roll, below the line that says how many frames have it (rollstate.js)
turning.id = "develop-roll";
$("develop-line").after(turning);

let now = null, asked = 0;  // what the server says of the roll of the strip shown (rollstart.about)
let out = null;             // while frames are chosen: those without a tick, "strip/frame"
let working = false, wrong = "";
const id = (strip, n) => `${strip}/${n}`, count = (n, one = "frame") => `${n} ${one}${n === 1 ? "" : "s"}`;
const natural = () => !!scan()?.frames?.[shown() - 1]?.natural, method = () => (natural() ? "natural" : "measured");  // the roll is measured for the develop of the frame shown
const isRolls = (key) => (now?.start?.keys || []).includes(key);
const mine = () => scan()?.start?.frames?.[shown()] || "";  // the key of the start of the frame shown; "": its strip's own

async function look() {
  const strip = scan()?.id, turn = ++asked;
  if (!strip) return;
  const got = await fetch(`/api/rolls/start?strip=${encodeURIComponent(strip)}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (turn !== asked) return;
  now = got?.id ? got : null;
  paint();
}
async function ask(what, body, url = `/api/rolls/start${what}`) {
  if (working) return;
  wrong = "";
  for (let tries = 0; (await window.optiscanSave()) === false; tries++) if (tries > 3) { wrong = "Not saved yet: the program did not take the last change."; paint(); return; }  // the filters set just now belong to the start they were set on
  if (optiscanStrip.busy || !now) return;
  const frame = shown(), strips = many()?.strips() || [];
  working = true;
  paint();
  window.dispatchEvent(new Event("optiscan:opening"));  // no correction is taken until the frames are here with their new start
  try {
    const r = await fetch(url, { method: "POST", body: JSON.stringify({ id: now.id, ...body }) }), said = await r.json();
    if (!r.ok) throw new Error(said.error || r.status);
    if (said.id) now = said;
    out = null;
  } catch (e) { wrong = e.message; }
  working = false;
  window.dispatchEvent(new CustomEvent("optiscan:opened", { detail: { frame } }));
  if (strips.length) window.optiscanMany?.changed(strips);
  paint();
}

// ---------- the ticks ----------
const frames = () => (many()?.list.row || []).map((p) => [p.strip, p.number]);
function choose() {  // all of them; at another time those left out then stay out
  const { frames: used = [], strips = [] } = now?.start || {}, had = new Set(used.map(([s, n]) => id(s, n)));
  out = new Set(frames().filter(([s, n]) => strips.includes(s) && !had.has(id(s, n))).map(([s, n]) => id(s, n)));
  wrong = "";
  paint();
}
const cardOf = (e) => e.target.closest?.("#filmstrip .card, #filmstrip .mate"), nameOf = (c) => (c.classList.contains("mate") ? id(c.dataset.strip, c.dataset.own) : id(scan()?.id, c.dataset.n));
$("filmstrip").addEventListener("click", (e) => {
  const card = out && cardOf(e);
  if (!card) return;
  e.stopPropagation();  // a tick, and the frame shown stays
  e.preventDefault();
  if (working) return;
  if (!out.delete(nameOf(card))) out.add(nameOf(card));
  paint();
}, true);
const APART = "Marked !: taken in so different a light from the rest of the roll that it does not count for the line of the greys. Click to leave it out altogether";
function ticks() {
  $("filmstrip").classList.toggle("ticking", !!out);
  const apart = new Set((out && plots?.line?.left_out || []).map(([s, n]) => id(s, n)));
  for (const c of document.querySelectorAll("#filmstrip .card, #filmstrip .mate")) {
    if (out) c.classList.toggle("unticked", out.has(nameOf(c)));
    const is = apart.has(nameOf(c)) && !out.has(nameOf(c));
    if (is !== c.classList.contains("apart")) [c.dataset.said, c.title] = is ? [c.title, APART] : ["", c.dataset.said];
    c.classList.toggle("apart", is);
  }
}

// ---------- the plots, while frames are chosen ----------
// Red against green and blue against green, as density above the film base: a few points of every ticked frame, and the line on which a place is
// taken as grey. The points follow a tick at once; the line is measured by the program as Apply measures it, and pale until it is that of the ticks.
const SIDE = 122, MOST = 4000, INKS = ["#e8645a", "#5a8ae8"], AXES = ["Red", "Blue"];  // the colours of histogram.js
const HINT = "Each point is a place in a ticked frame, as density above the film base. The line is what will be shown as grey. A frame taken in very different light lies beside the others: leave it out";
const HINT_NATURAL = "Each point is a place in a ticked frame, as density above the film base. The white line runs through the greys that were found, the dots, in the shadows, the mids and the lights; the thin one is the film's own. Auto neutral at 100 follows the white line, at 0 the thin one. A frame marked ! was taken in so different a light that it does not count for the line";
let plots = null;  // {points: frame -> [red, green, blue, ...], read: strips, line, of: the ticks it was measured from, ...}
const ticked = () => frames().filter(([s, n]) => !out.has(id(s, n)));
const post = (what, body) => fetch(`/api/rolls/start${what}`, { method: "POST", body: JSON.stringify({ id: now?.id, ...body }) }).then(async (r) => { const said = await r.json(); if (!r.ok) throw new Error(said.error || r.status); return said; });
function plotted() {  // called at every paint: begins with the ticks, and ends with them
  if (!out) {
    if (plots) { plots = null; post("/done").catch(() => {}); }
    return null;
  }
  if (!plots) {
    const drawn = AXES.map((name) => { const c = make("canvas", { width: 2 * SIDE, height: 2 * SIDE }); c.style.cssText = `width:${SIDE}px;height:${SIDE}px`; c.setAttribute("aria-label", `${name} against green`); return c; });
    plots = { points: {}, read: new Set(), line: null, of: "", at: false, wrong: "", drawn, note: make("span"), box: make("div", { title: HINT }, ...drawn) };
    plots.box.style.cssText = "display:flex;justify-content:space-between";
    plots.whole = make("div", {}, plots.box, plots.note);
  }
  if (!working) follow(plots);
  draw(plots);
  return plots.whole;
}
async function follow(p) {  // one question at a time; ticks made meanwhile are asked for together after it
  if (p.at) return;
  p.at = true;
  while (p === plots && !working) {
    const strip = frames().map(([s]) => s).find((s) => !p.read.has(s)), chosen = ticked(), how = method(), of = JSON.stringify([how, chosen]);
    if (!strip && (of === p.of || !chosen.length)) break;
    try {
      if (strip) {
        p.read.add(strip);
        for (const [n, some] of Object.entries((await post("/points", { strip })).points)) p.points[id(strip, n)] = some;
      } else {
        p.of = of;
        p.wrong = "";
        p.line = await post("/line", { frames: chosen, method: how });
        ticks();
      }
    } catch (e) { p.wrong = e.message; }
    if (p === plots && out) draw(p);
  }
  p.at = false;
}
function draw(p) {
  const chosen = ticked(), strips = new Set(frames().map(([s]) => s)), { base, green } = p.line || {}, current = p.of === JSON.stringify([method(), chosen]) && !p.wrong;
  p.box.title = p.line?.anchors ? HINT_NATURAL : HINT;
  p.note.textContent = p.wrong || (p.line ? "" : `Reading the frames… ${Math.min(p.read.size, strips.size)} of ${count(strips.size, "strip")}`);
  p.box.style.visibility = p.line ? "" : "hidden";
  if (!p.line) return;
  let top = 1000;  // the same scale whatever is ticked, in both
  for (const some of Object.values(p.points)) for (let i = 0; i < some.length; i++) top = Math.max(top, base[i % 3] - some[i]);
  const each = 3 * Math.floor(MOST / Math.max(1, chosen.length)), left = 26, foot = 26, room = 2 * SIDE - left - 4, at = (d) => (room * d) / top;
  p.drawn.forEach((canvas, k) => {
    const c = canvas.getContext("2d"), x = (d) => left + at(d), y = (d) => 2 * SIDE - foot - at(d) * ((2 * SIDE - foot - 4) / room), dim = getComputedStyle(box).color;
    c.clearRect(0, 0, canvas.width, canvas.height);
    c.fillStyle = "#161616";
    c.fillRect(left, 4, room, 2 * SIDE - foot - 4);
    c.font = "20px system-ui, sans-serif";
    c.strokeStyle = "#333";
    c.lineWidth = 1;
    for (let d = 1000; d < top; d += 1000) { c.beginPath(); c.moveTo(x(d), 4); c.lineTo(x(d), y(0)); c.moveTo(left, y(d)); c.lineTo(2 * SIDE - 4, y(d)); c.stroke(); }
    c.save();
    c.beginPath();
    c.rect(left, 4, room, 2 * SIDE - foot - 4);
    c.clip();
    c.fillStyle = INKS[k];
    c.globalAlpha = 0.45;
    for (const [s, n] of chosen) {
      const some = p.points[id(s, n)] || [];
      for (let i = 0; i < Math.min(each, some.length); i += 3) c.fillRect(x(base[1] - some[i + 1]) - 1, y(base[2 * k] - some[i + 2 * k]) - 1, 2.5, 2.5);
    }
    if (chosen.length) {
      c.globalAlpha = current ? 1 : 0.35;
      c.strokeStyle = "#fff";
      c.lineWidth = 3;
      c.beginPath();
      const name = k ? "blue" : "red";
      p.line[name].forEach((d, i) => c.lineTo(x(1000 * green[i]), y(1000 * d)));
      c.stroke();
      if (p.line.anchors) {  // Natural: the film's own line, and the greys found
        c.lineWidth = 1.5;
        c.setLineDash([6, 6]);
        c.beginPath();
        p.line.plain[name].forEach((d, i) => c.lineTo(x(1000 * green[i]), y(1000 * d)));
        c.stroke();
        c.setLineDash([]);
        for (const a of p.line.anchors) {  // hollow: hardly any grey there, not counted (natural.TRUST)
          c.beginPath();
          c.arc(x(1000 * a.green), y(1000 * a[name]), 6, 0, 2 * Math.PI);
          c.fillStyle = a.sure < 0.5 ? "#161616" : "#fff";
          c.lineWidth = 2;
          c.strokeStyle = a.sure < 0.5 ? "#fff" : "#161616";
          c.fill();
          c.stroke();
        }
      }
    }
    c.restore();
    c.fillStyle = dim;
    c.textAlign = "center";
    c.fillText("Green", left + room / 2, 2 * SIDE - 6);
    c.save();
    c.translate(18, y(0) / 2);
    c.rotate(-Math.PI / 2);
    c.fillText(AXES[k], 0, 0);
    c.restore();
  });
}

// ---------- the line under the choice ----------
const button = (text, title, onclick, disabled = false) => make("button", { textContent: text, title, onclick, disabled: disabled || working });
const listed = (names) => names.map((s) => many()?.strips().indexOf(s) + 1 || s).join(", ");
const called = (develop) => (develop === "natural" ? "Natural" : "Classic");
const turn = (develop, other) => button(`${called(develop)} for the whole roll`, `${other ? "Every strip of the roll as this one is developed, and strips that come later" : `Strips that come later begin with ${called(develop)} too: those that are here have it already`}. The filters, brightness and contrast of the other develop are kept: they come back with it`, () => ask("", { develop, roll: true }, `/api/develop?scan=${encodeURIComponent(scan().id)}`));
function lines() {
  const start = now?.start, keep = Object.values(now?.strips || {}).reduce((sum, s) => sum + s.corrected, 0), other = Object.values(now?.strips || {}).reduce((sum, s) => sum + s.other.length, 0), far = Object.keys(now?.far || {}), all = [];
  const film = far.length ? (far.length === 2 && Object.keys(now.strips).length === 2 ? "The two strips have a different film base: perhaps two films." : `Strip ${listed(far)}: the film base is far from the others'. Perhaps another film.`) : "";
  const others = (n) => `${count(n)} you corrected will look different: ${n === 1 ? "its" : "their"} filters (CMY) are set aside with the start colours ${n === 1 ? "it" : "they"} had. Undo brings everything back`;
  if (out) {
    const row = frames(), chosen = ticked(), go = (every) => ask("", { frames: chosen, every, method: method() });
    all.push([working ? "Applying…" : `${chosen.length} of ${count(row.length)} ticked. Click those with very different light (sunset, lamps) to leave them out.`, plots.whole,
      ...(keep ? [button("Apply to uncorrected frames", `New start colours from the ${count(chosen.length)} ticked. The ${count(keep)} you corrected stay${keep === 1 ? "s as it is" : " as they are"}. Undo brings everything back`, () => go(false), !chosen.length),
        button("Apply to all frames", `New start colours from the ${count(chosen.length)} ticked, for all ${row.length}. ${others(keep)}`, () => go(true), !chosen.length)]
        : [button("Apply to roll", `New start colours from the ${count(chosen.length)} ticked, for all ${row.length} of the roll. Undo brings everything back`, () => go(false), !chosen.length)]),
      button("Cancel", "Leave everything as it is", () => { out = null; paint(); })]);
  } else if (start && scan()?.start?.on) {
    const this_ = !isRolls(mine());
    all.push([this_ ? "This frame keeps the start colours it was corrected on." : `Measured from ${count(start.frames.length)} of the roll.${many() ? "" : other ? ` ${count(other)} you corrected keep${other === 1 ? "s its" : " their"} own start colours.` : ""}`,
      ...(this_ ? [button("Use roll colours", "This frame only. Its filters (CMY) are set aside with the start colours it had. Undo brings them back", () => ask("/use", { strip: scan().id, frame: shown() }))]
        : other ? [button("Apply to all frames", others(other), () => ask("/every", {}))] : []),
      ...(many() ? [button("Choose frames again…", `Tick the frames to measure once more, also in strips that came later. Now ${count(start.frames.length)}. Nothing changes until you apply`, choose)] : [])]);
  }
  if (now?.undo && !out) (all.at(-1) || all[all.push([""]) - 1]).push(button("Undo", { measure: "Back to the start colours the roll had before", every: "The corrected frames back to their own start colours", strip: "This strip back to the start colours it had", frame: "That frame back to the start colours it had" }[now.undo] || "", () => ask("/undo", {})));
  if (film && (out || start)) all.push([film]);
  if (wrong) all.push([wrong]);
  return all;
}
function paint() {
  const s = scan(), on = !!mine();
  if (out && !many()) out = null;
  roll.hidden = !on && !(now && (many() || now.start));  // a strip chosen alone can go back to the start its roll has; to measure one takes the row
  roll.classList.toggle("on", on);
  roll.classList.toggle("asked", !!out);
  roll.disabled = working;
  box.hidden = $("film-line").hidden || roll.hidden;
  $("film-line").classList.toggle("alone", roll.hidden && document.querySelector("#film-line button[data-own].on") !== null);  // nothing to choose
  banner.hidden = !out;
  if (out) {
    const row = frames(), chosen = ticked();
    banner.replaceChildren(
      make("span", { textContent: working ? "Applying new roll start colours…" : `Picking frames for roll start colours — click thumbnails to include or leave out (${chosen.length} of ${row.length} ticked)` }),
      button("Cancel", "Leave everything as it is", () => { out = null; paint(); }),
    );
  }
  const here = now?.strips?.[s?.id], other = here?.turns ? Object.values(now.strips).filter((o) => o.turns && o.develop !== here.develop).length : 0;  // black and white film and slides have neither
  turning.hidden = $("develop-line").hidden || !many() || !here?.turns || !(other || now.begins !== here.develop) || !!out;  // also where the roll does not know it yet
  const again = (other && window.optiscanRollState?.again()) || 0;
  turning.replaceChildren(...(turning.hidden ? [] : [turn(here.develop, other), ...(again ? [make("small", { textContent: `${count(again, "repaired frame")} will have to be repaired again.` })] : [])]));
  plotted();
  box.replaceChildren(...(box.hidden || !s ? [] : lines()).map(([text, ...buttons]) => make("div", {}, ...(text ? [make("span", { textContent: text })] : []), ...buttons)));
  ticks();
}
roll.onclick = () => {
  if (!now || working) return;
  if (out) { out = null; paint(); } else if (!now.start) choose();
  else if (!scan().start?.on) ask("/use", { strip: scan().id });
  else if (!isRolls(mine())) ask("/use", { strip: scan().id, frame: shown() });
};
let of = "";
window.addEventListener("optiscan:frame", (e) => {  // another frame, or a correction was saved
  if (!e.detail?.saved && of === scan()?.id) { paint(); return; }
  of = scan()?.id;
  look();
});
window.addEventListener("optiscan:opened", () => look());  // opened anew: on another start perhaps
window.addEventListener("optiscan:row", () => { paint(); look(); });
window.addEventListener("optiscan:again", paint);  // how many repairs it would cost is known now (rollstate.js)
