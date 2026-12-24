// "Roll" beside Measured and Standard: the strips of the roll chosen on the Rolls page start from the same colours, measured from the
// frames that are ticked in the filmstrip (app/rollstart.py). Frames corrected by hand keep the start they were corrected on until the person
// says otherwise, and the last step can be undone. With no roll nothing of this is on the page. Local addition (Film-scanner,
// 2026-12-24), not upstream: docs/roll-start.md.
const $ = (id) => document.getElementById(id), make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const many = () => (window.optiscanMany?.active ? window.optiscanMany : null), scan = () => window.debug?.state.scan, shown = () => window.debug.state.frame;
const TITLE = "The same start for every strip of the roll, measured from the frames you tick. Frames you have corrected keep theirs";
const seg = document.querySelector("#film-line .seg"), roll = make("button", { textContent: "Roll", title: TITLE, hidden: true });
seg.append(roll);
const box = make("div", { hidden: true });
box.id = "roll-start";
$("film-line").after(box);

let now = null, asked = 0;  // what the server says of the roll of the strip shown (rollstart.about)
let out = null;             // while frames are chosen: those without a tick, "strip/frame"
let working = false, wrong = "";
const id = (strip, n) => `${strip}/${n}`, count = (n, one = "frame") => `${n} ${one}${n === 1 ? "" : "s"}`;
const mine = () => scan()?.start?.frames?.[shown()] || "";  // the key of the start of the frame shown; "": its strip's own

async function look() {
  const strip = scan()?.id, turn = ++asked;
  if (!strip) return;
  const got = await fetch(`/api/rolls/start?strip=${encodeURIComponent(strip)}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (turn !== asked) return;
  now = got?.id ? got : null;
  paint();
}
async function ask(what, body) {
  if (working) return;
  wrong = "";
  for (let tries = 0; (await window.optiscanSave()) === false; tries++) if (tries > 3) { wrong = "Not saved yet: the program did not take the last change."; paint(); return; }  // the filters set just now belong to the start they were set on
  if (optiscanStrip.busy || !now) return;
  const frame = shown(), strips = many()?.strips() || [];
  working = true;
  paint();
  window.dispatchEvent(new Event("optiscan:opening"));  // no correction is taken until the frames are here with their new start
  try {
    const r = await fetch(`/api/rolls/start${what}`, { method: "POST", body: JSON.stringify({ id: now.id, ...body }) }), said = await r.json();
    if (!r.ok) throw new Error(said.error || r.status);
    now = said;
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
function ticks() {
  $("filmstrip").classList.toggle("ticking", !!out);
  if (out) for (const c of document.querySelectorAll("#filmstrip .card, #filmstrip .mate")) c.classList.toggle("unticked", out.has(nameOf(c)));
}

// ---------- the line under the choice ----------
const button = (text, title, onclick, disabled = false) => make("button", { textContent: text, title, onclick, disabled: disabled || working });
const listed = (names) => names.map((s) => many()?.strips().indexOf(s) + 1 || s).join(", ");
function lines() {
  const start = now?.start, keep = Object.values(now?.strips || {}).reduce((sum, s) => sum + s.corrected, 0), other = Object.values(now?.strips || {}).reduce((sum, s) => sum + s.other.length, 0), far = Object.keys(now?.far || {}), all = [];
  const film = far.length ? (far.length === 2 && Object.keys(now.strips).length === 2 ? "The two strips have a different film base: perhaps two films." : `Strip ${listed(far)}: the film base is far from the others'. Perhaps another film.`) : "";
  if (out) {
    const row = frames(), chosen = row.filter(([s, n]) => !out.has(id(s, n)));
    const go = (every) => ask("", { frames: chosen, every });
    all.push([working ? "Measuring…" : `${chosen.length} of ${count(row.length)} ticked. Click those with very different light (sunset, lamps) to leave them out.`,
      button("Use these", keep ? `Measure the ticked frames. The ${count(keep)} you have corrected stay${keep === 1 ? "s" : ""} as ${keep === 1 ? "it is" : "they are"}` : "Measure the ticked frames", () => go(false), !chosen.length),
      ...(keep ? [button(`All frames, ${keep} corrected too`, `${count(keep)} with corrections will look different: their filters are put by with the start they were set on. Undo brings all back`, () => go(true), !chosen.length)] : []),
      button("Cancel", "Leave everything as it is", () => { out = null; paint(); })]);
  } else if (start && scan()?.start?.on) {
    const this_ = mine() !== start.key;
    all.push([this_ ? "This frame keeps the start it was corrected on." : `${start.called}, from ${count(start.frames.length)} of the roll.${other ? ` ${count(other)} you corrected keep${other === 1 ? "s its" : " their"} own start.` : ""}`,
      ...(this_ ? [button("Take the roll's", "This frame alone. Its filters are put by with the start they were set on", () => ask("/use", { strip: scan().id, frame: shown() }))]
        : other ? [button(`Change ${other} corrected too`, `${count(other)} will look different: ${other === 1 ? "its" : "their"} filters are put by with the start they were set on. Undo brings all back`, () => ask("/every", {}))] : []),
      ...(many() ? [button("Measure again", "Choose the frames once more, also those of strips that came later", choose)] : [])]);
  }
  if (now?.undo && !out) (all.at(-1) || all[all.push([""]) - 1]).push(button("Undo", { measure: "Back to the start the roll had before it was measured", every: "The corrected frames back on their own start", strip: "This strip back on the start it had", frame: "That frame back on the start it had" }[now.undo] || "", () => ask("/undo", {})));
  if (film && (out || start)) all.push([film]);
  if (wrong) all.push([wrong]);
  return all;
}
function paint() {
  const s = scan(), on = !!mine();
  if (out && !many()) out = null;
  roll.hidden = !on && !(many() && now);
  roll.classList.toggle("on", on);
  roll.classList.toggle("asked", !!out);
  roll.disabled = working;
  box.hidden = $("film-line").hidden || roll.hidden;
  box.replaceChildren(...(box.hidden || !s ? [] : lines()).map(([text, ...buttons]) => make("div", {}, ...(text ? [make("span", { textContent: text })] : []), ...buttons)));
  ticks();
}
roll.onclick = () => {
  if (!now || working) return;
  if (out) { out = null; paint(); } else if (!now.start) choose();
  else if (!scan().start?.on) ask("/use", { strip: scan().id });
  else if (mine() !== now.start.key) ask("/use", { strip: scan().id, frame: shown() });
};
let of = "";
window.addEventListener("optiscan:frame", (e) => {  // another frame, or a correction was saved
  if (!e.detail?.saved && of === scan()?.id) { paint(); return; }
  of = scan()?.id;
  look();
});
window.addEventListener("optiscan:row", () => { paint(); look(); });
