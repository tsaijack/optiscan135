// With a roll chosen, every control that acts on all of it has a line that says on how many of its frames it holds, and which of them it does not
// hold for and why. It is there all the time, not only after the press. The words are the program's, worked out from the files (app/rollstate.py):
// so they are right after the page is loaded anew and when a strip joins. This only puts them beside their controls, in Edit and Export and, in
// the page of its own, in Dust, where the frames Repair mould is used for have a blue M besides. It asks for what the window shown needs, when
// something of it may have changed. Without a roll nothing of this is on the page. Local addition (Film-scanner, 2026-12-26), not upstream: docs/roll-state.md.
const $ = (id) => document.getElementById(id), make = (tag, props = {}, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const inDust = location.pathname.endsWith("dust.html"), SOON = 200, AGAIN = 2000;  // ms: after a change; while a strip is still being opened
const many = () => (window.optiscanMany?.active ? window.optiscanMany : null);

// Where each line stands: after this control, and only while that one is shown.
const beside = (what, after, control = after) => {
  const line = make("div", { className: "roll-state", hidden: true });
  line.id = `state-${what}`;
  line.setAttribute("role", "status");
  after.after(line);
  return { line, control };
};
const LINES = inDust ? { mould: beside("mould", $("mould-all-row"), $("mould-on")), repair: beside("repair", $("repair-all").parentNode) }
  : { develop: beside("develop", $("develop-line")), colours: beside("colours", $("film-line")), copy: beside("copy", $("copy").parentNode), export: beside("export", $("ex-go").parentNode.previousElementSibling, $("ex-go")) };
const WINDOWS = { edit: ["develop", "colours", "copy"], export: ["export"] };
const wanted = () => (inDust ? (innerWidth ? ["mould", "repair"] : []) : WINDOWS[Object.keys(WINDOWS).find((w) => $("app").classList.contains(`tab-${w}`))] || []);
const shown = () => window.debug?.state, strip = () => (inDust ? optiscanStrip.id : window.optiscanShows?.());

let said = {}, used = {}, again = 0, timer = 0, asked = 0;  // what the program said last: {line: ...}, {strip: its frames with Repair mould}, rollstate._again
/** The line of a control: of the two develops the one of the frame shown. */
const of = (what) => (what === "develop" ? said[shown()?.scan?.frames?.[shown().frame - 1]?.natural ? "natural" : "classic"] : said[what]);
function paint() {
  for (const [what, { line, control }] of Object.entries(LINES)) {
    const now = many() && !control.hidden ? of(what) : null, key = JSON.stringify(now || null);
    line.hidden = !now;
    if (!now || line.dataset.says === key) continue;
    line.dataset.says = key;
    line.className = `roll-state ${now.state}`;
    line.replaceChildren(make("span", { textContent: now.text }), ...(what === "mould" && now.state !== "none" ? [make("i", { textContent: "M", title: "The frames with this sign use Repair mould" })] : []), ...now.why.map((w) => make("small", { textContent: w })), ...(now.note ? [make("small", { className: "later", textContent: now.note })] : []));
  }
  if (!inDust) return;
  const sign = (card, on) => { if (on !== ("mould" in card.dataset)) if (on) card.dataset.mould = ""; else delete card.dataset.mould; };
  const roll = !!many();
  [...$("cards").children].forEach((c, i) => sign(c, roll && !!used[optiscanStrip.id]?.includes(i + 1)));
  document.querySelectorAll(".mates .mate").forEach((c) => sign(c, roll && !!used[c.dataset.strip]?.includes(+c.dataset.own)));
}
async function look() {
  timer = 0;
  const parts = wanted(), on = strip(), mine = ++asked;
  if (!many() || !on || !parts.length) { paint(); return; }
  const frame = inDust ? "" : `&frame=${shown()?.frame || ""}`;
  const got = await fetch(`/api/rolls/state?strip=${encodeURIComponent(on)}&of=${parts}${frame}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (mine !== asked) return;  // asked again meanwhile
  if (got) {
    for (const what of parts.flatMap((p) => (p === "develop" ? ["natural", "classic"] : [p]))) said[what] = got.lines?.[what] || null;
    used = got.mould || used;
    if (parts.includes("mould")) window.optiscanMould?.roll(got.id ? { keeps: got.keeps === true, able: got.able !== false || got.wait, todo: got.todo > 0, on: Object.values(got.mould || {}).some((n) => n.length) || got.wait } : null);
    if (parts.includes("develop") && again !== (got.again?.repaired || 0)) { again = got.again?.repaired || 0; window.dispatchEvent(new Event("optiscan:again")); }
  }
  document.body.classList.remove("states-old");
  paint();
  if ((!got || got.wait) && !timer) timer = setTimeout(look, AGAIN);
}
/** Something may have changed: asked for a moment later, once for all that changes together. */
function ask(ms = SOON) {
  if (!many()) { clearTimeout(timer); timer = 0; asked++; paint(); return; }
  document.body.classList.add("states-old");  // pale, should the answer take long: these are the words of before
  clearTimeout(timer);
  timer = setTimeout(look, ms);
}
window.optiscanRollState = { ask, again: () => again };
window.addEventListener("optiscan:row", () => { paint(); ask(0); });  // another roll, a strip more, the row drawn anew
if (inDust) {
  let there = innerWidth > 0;
  window.addEventListener("resize", () => { const now = innerWidth > 0; if (now && !there) ask(0); there = now; });  // the window is shown again
} else {
  window.addEventListener("optiscan:frame", (e) => { paint(); ask(e.detail?.saved ? SOON : 0); });
  window.addEventListener("optiscan:opened", () => ask());
  window.addEventListener("optiscan:exported", () => ask(0));
  new MutationObserver(() => ask(0)).observe($("app"), { attributes: true, attributeFilter: ["class"] });
  new MutationObserver(paint).observe($("develop-line"), { attributes: true, attributeFilter: ["hidden"] });  // slides and black and white have neither develop
}
ask(0);
