// The Rolls window: the rolls in work, each a page of a negative binder with its strips one under the other, and the strips in no
// roll; at the right what is chosen, as a contact sheet. Local addition (Film-scanner, 2026-12-24), not upstream: the window, its
// menus and the choice "New strips go to" of the Scan window are made here; the server's part is app/rolls.py, what is asked before a strip goes is in strips.js.
//   Choosing only marks. What is chosen is what Cut, Edit, Dust and Export work on: a strip alone, or a roll, all of whose frames
// they then show in one row (manystrips.js). It is opened when one of them is entered (window.optiscanEnter, asked by tabs.js), or when
// a view here needs it open.
//   The views at the right: Sheet, the frames small, made by the server from the cache of a strip that need not be open; Frame, the
// view of the Cut window (cutview.js) with the filmstrip under it; Negative, the view of the Scan window (scanview.js) with its column.
import { pref, setPref } from "./prefs.js";
import { LOUPE, MAGS, loupeSpot, loupeStepper, loupeSwitch } from "./viewbar.js";
import { setRow } from "./manystrips.js";
import { askFinish, goOn } from "./finish.js";
import { reveal } from "./rollplace.js";
import { askClear, askClearAll, askDelete, askPreviews, frames as framesOf, page, straighten } from "./strips.js";

const $ = (id) => document.getElementById(id), app = $("app");
const make = (tag, id, props = {}, ...inside) => {  // `id`: "" for an element without one
  const e = Object.assign(document.createElement(tag), id && { id }, props);
  e.append(...inside);
  return e;
};
const button = (text, title, onclick, props = {}) => make("button", "", { textContent: text, title, onclick, ...props });
const count = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;
document.head.append(make("link", "", { rel: "stylesheet", href: "rolls.css" }));

// ---------- what there is, and what is chosen ----------
let rolls = [], strips = [], rows = new Map(), open = null, scans = "", loaded = false, begins = {};  // begins: roll -> what its new strips start with (rollkeeps.begins)
const KEPT = "optiscan-rolls";
// strip: the one chosen last; roll: the roll chosen, null when a strip is; of: {roll: the strip of it chosen last}; at: the scan that was open then
let chosen = { strip: null, roll: null, of: {}, at: null };
try { chosen = { ...chosen, ...JSON.parse(sessionStorage.getItem(KEPT)) }; } catch (e) { /* as at the first start */ }
const keep = () => { chosen.at = open; try { sessionStorage.setItem(KEPT, JSON.stringify(chosen)); } catch (e) { /* only a convenience */ } };
const marked = new Set();  // several strips, to move together
let naming = null, view = "sheet";

const rollOf = (name) => rolls.find((r) => r.strips.includes(name)) || null;
const rollNow = () => rolls.find((r) => r.id === chosen.roll) || null;
const there = (r) => r.strips.filter((n) => rows.has(n));
const when = (name) => (rows.get(name)?.label || name).split(" · ")[0].replace(/ (\d{4}) (?=\d\d:)/, (_, y) => (+y === new Date().getFullYear() ? " " : ` ${y} `));

/** What Cut, Edit, Dust and Export work on: {roll, strip}. Of a roll they show the frames of all its strips (`row`), and `strip` is
    the one whose frame is chosen: the one worked on last. */
function worksOn() {
  const roll = rollNow();
  if (!roll) return { roll: null, strip: rows.has(chosen.strip) ? chosen.strip : null };
  const mine = there(roll);
  return { roll, strip: [chosen.of[roll.id], open, mine[0]].find((n) => mine.includes(n)) || null };
}
function choose({ strip = null, roll = null }, held = true) {  // `held`: by hand, on this page
  if (strip) { const r = rollOf(strip); if (r) chosen.of[r.id] = strip; }
  Object.assign(chosen, { strip, roll, held });
  keep();
  view = "sheet";
  mark(); right();
}

/** The windows have the frames of the roll chosen in one row, or of no roll. On this page that waits until a window or a view with the
    row is entered (`now`): choosing only marks. Where the frames are worked on, the strip shown there is never exchanged by it. */
function row(now = !app.classList.contains("tab-rolls") || view === "frame") {
  if (!now || !loaded) return;
  const { roll } = worksOn();
  setRow(roll ? roll.strips : [], roll?.name);
}
const working = () => !["tab-rolls", "tab-scan"].some((c) => app.classList.contains(c));  // Cut, Edit, Dust or Export is shown
/** The strip shown is in the roll that new strips go to: the windows have that whole roll, and those that come later are seen there. What
    was chosen here by hand stays: a roll, or that strip alone. */
function follow() {
  const r = open && rollOf(open), byHand = chosen.held && (!rollNow() || there(rollNow()).length > 0 || app.classList.contains("tab-rolls"));
  if (!r || r.id !== pref("rolls", {})?.into || byHand || chosen.roll === r.id) return;
  Object.assign(chosen, { strip: null, roll: r.id, held: false });
  keep();
}
/** The page shows the strip `name` now (null: none). */
function shows(name) {
  if (name === open) return false;
  open = name;
  const r = open && rollOf(open);
  if (r) chosen.of[r.id] = open;
  // the next strip of the roll is on its way through the scanner: the roll stays chosen, and is worked on meanwhile
  if (!(rollNow() && (chosen.held || !open || rows.get(open)?.preview)) && (!r || chosen.roll !== r.id)) {
    Object.assign(chosen, { strip: open, roll: null, held: !!chosen.held && !chosen.roll && chosen.strip === open });  // chosen by hand, and opened now
  }
  keep();
  follow();
  return true;
}
const shownStrip = (told) => (rows.has(optiscanStrip.id) ? optiscanStrip.id : told);  // the page may have gone on to another since the server was asked

async function ask(path, body) {  // the answer of the server, or null and its words on the page
  try {
    const r = await fetch(`/api/rolls${path}`, body ? { method: "POST", body: JSON.stringify(body) } : {});
    const doc = await r.json();
    if (r.ok) return doc;
    say(doc.error || "Not done", true);
  } catch (e) { say("The program does not answer", true); }
  return null;
}
let again = 0;
async function load() {
  const got = await ask("");
  if (!got) return;
  clearTimeout(again);
  ({ rolls, strips, begins } = got);
  scans = got.folder;
  rows = new Map(strips.map((s) => [s.name, s]));
  if (!loaded) open = chosen.at;
  shows(shownStrip(got.open));  // another one: opened by another window (a scan just made), or put away by New strip
  loaded = true;
  again640(null);
  const now = rows.get(open);
  if (now && !now.picture) again = setTimeout(load, 1500);  // its small picture is still being made
  draw();
}
async function changed(what, body) {
  const got = await ask(`/${what}`, body);
  if (got) { ({ rolls, begins } = got); draw(); }
  return got;
}
const move = async (names, roll, before = null) => { marked.clear(); await changed("move", { strips: names, roll, before }); };

// ---------- a strip opened, in place: the page stays as it is and takes the frames of it ----------
async function openStrip(name, frame = 1, aside = false) {
  if (open === name && !optiscanStrip.busy && window.optiscanShows?.() === name) return true;
  // strip.js: what was changed on the strip shown is with the server first, or that strip stays; then this one takes its place
  const ok = await optiscanStrip.swap(name, frame, aside);
  if (ok === null) return false;  // another was asked for since: that one is told of there
  if (!ok) {
    say(optiscanStrip.why || "Could not open that strip", true);
    const { roll } = worksOn();  // the windows still work on that one, and the bar at the top says so
    if (roll?.strips.includes(open)) { chosen.of[roll.id] = open; keep(); mark(); right(); } else if (rows.has(open)) choose({ strip: open }, false);
    row();
  }
  window.dispatchEvent(new Event("optiscan:strip"));
  return ok;
}
async function ready() {  // the scan open can be worked on
  for (;;) {
    const scan = await fetch("/api/scan").then((r) => r.json()).catch(() => ({ error: "The program does not answer" }));
    if (scan.ready) return true;
    if (scan.error) { say(scan.error, true); return false; }
    await new Promise((r) => setTimeout(r, 200));
  }
}
let inExport = sessionStorage.getItem("optiscan-tab") === "export";  // it works on no strip of a roll more than on another
window.optiscanEnter = async (tab) => {
  inExport = tab === "export";
  if (!loaded) await first;
  mark();
  await optiscanStrip.settling;  // the frame clicked last is the one the next window begins with
  if (tab === "rolls") { await window.optiscanSave?.(); load(); return; }  // with the colours as they are now
  if (tab === "scan") return;
  const { roll, strip } = worksOn(), left = roll && app.classList.contains("tab-scan") && optiscanStrip.place;
  const to = left && there(roll).includes(left.id) ? left : { id: strip, frame: 1 };  // back from Scan: the picture the person was at
  row(true);
  if (to.id && to.id !== open) await openStrip(to.id, to.frame, !!roll);
};
window.optiscanAway = () => rolls.length > 0 && !app.classList.contains("tab-scan");  // scanner.js: a finished scan waits, and takes nobody off the window he works in

// ---------- the window ----------
const note = make("div", "rolls-note", { className: "note" });
const say = (text, bad = false) => { note.textContent = text; note.classList.toggle("err", bad); };
Object.assign(page, { say, load });
Object.defineProperty(page, "strips", { get: () => strips });
const add = button("New roll", "A new roll, with the strips marked in it when there are several", () => newRoll(marked.size > 1 ? inOrder(marked) : []));
add.id = "rolls-new";
const binder = make("div", "rolls-list", {}), loose = make("div", "", { className: "film-rows" });
const all = make("input", "rolls-all", { type: "checkbox", checked: pref("rolls-all", false) === true, onchange: () => { setPref("rolls-all", all.checked); draw(); } });
const left = make("section", "rolls-left", {},
  make("div", "", { className: "rolls-bar" }, add, make("span", "", { className: "note", textContent: "Click to choose · Ctrl-click for several · drag to move or sort" })),
  note, binder,
  make("section", "", { className: "rolls-loose" }, make("h3", "", { textContent: "Not in a roll" }), loose),
  make("div", "rolls-quiet", {}, make("label", "", { title: "Previews, and scans that a later scan of the same strip holds too" }, all, " Show previews and earlier scans"),
    button("Delete old previews…", "Move the previews that no scan needs any more to the Recycle Bin. Asks first", () => askPreviews()),
    button("Free space of all strips…", "Remove the large files of every strip that the program can make again. Asks first", () => askClearAll())));
left.dataset.fit = "scroll-y";
const title = make("h2"), sub = make("span", "rolls-sub", { className: "note" }), works = make("div", "rolls-works", { className: "note" });
sub.dataset.fit = "elide";
const views = make("span", "rolls-views", { className: "seg" }, ...[["sheet", "Sheet", "The frames side by side, as they are edited"], ["frame", "Frame", "One frame large, as Cut shows it. Opens the strip"], ["raw", "Negative", "The strip as the scanner read it, large. Opens the strip"]]
  .map(([v, text, tip]) => { const b = button(text, tip, () => look(v)); b.dataset.v = v; return b; }));
const glassOn = make("button", "rolls-loupe-on", { textContent: "Loupe", title: "Loupe: a window by the pointer shows the picture under it closer. Alt and the wheel change its size. Click a picture for full size" });
const head = make("div", "rolls-head", {}, title, sub, make("span", "", { className: "gap" }), make("span", "rolls-glass", { className: "seg" }, glassOn), views, works);
const cover = make("div", "rolls-cover", { hidden: true });  // over Frame and Negative until they have the strip chosen
const sheet = make("div", "rolls-sheet", {}), loupe = make("div", "rolls-loupe", { hidden: true }, make("canvas"), make("span"));
sheet.dataset.fit = "scroll-y"; sheet.dataset.tip = ""; loupe.dataset.fit = "float";
app.append(left, head, sheet, cover);
document.body.append(loupe);
const nowIs = make("span", "rolls-now", { title: "What Cut, Edit, Dust and Export work on. Chosen on the Rolls page" });
nowIs.dataset.fit = "elide";
$("update-note").before(nowIs);

// ---------- left: the binder ----------
// The picture of a strip stands upright, the first frame on top. A cell shows one frame of it, laid down a quarter to the left:
// the first frame of the strip at the left, a picture taken upright lying as it does on the film.
function cell(src, p) {
  const img = make("img", "", { src, alt: "", loading: "lazy", draggable: false });
  Object.assign(img.style, { width: `${100 / (p.w * p.shape)}%`, height: `${(100 * p.shape) / p.h}%`, left: `${50 - (100 * (p.y + p.h / 2 - 0.5)) / p.h}%`, top: `${50 + (100 * (p.x + p.w / 2 - 0.5)) / p.w}%` });
  const c = make("span", "", { className: "film-frame" }, img);
  Object.assign(c.style, { aspectRatio: p.shape, flexGrow: p.shape, maxWidth: `calc((100% - 15px) / 9 * ${p.shape})` });  // a common frame, 3 : 2, is a sixth of the film
  return c;
}
const small = (s) => `/api/strips/picture.jpg?name=${encodeURIComponent(s.name)}&at=${s.picture}`;
const drawn = new Map();  // name -> {key, el}: kept while it is the same, so that no picture is read again for a click
function strip(name) {
  const s = rows.get(name), key = s ? JSON.stringify([s.label, s.preview, s.picture, s.at, s.edited, s.exported, s.straightened]) : "missing";
  if (drawn.get(name)?.key === key) return drawn.get(name).el;
  const film = make("div", "", { className: "film" }), el = make("div", "", { className: "film-strip", tabIndex: 0, draggable: true }, film, button("⋯", "More", null, { className: "rolls-more" }));
  el.dataset.s = name;
  if (!s) {
    el.classList.add("missing");
    film.append(make("span", "", { className: "film-says", textContent: `Missing: ${name}` }));
    el.title = "The folder of this strip is not in the scans folder any more. It can be taken out of the roll by its menu";
  } else {
    const kind = s.preview ? "Preview" : "Scan", more = [!s.preview && kind, s.dpi && `${s.dpi} dpi`, s.edited && "edited", s.exported && "exported", s.straightened.length && `frame ${s.straightened.join(", ")} straightened`];
    el.title = [when(name), framesOf(s), ...more.filter(Boolean)].join(" · ");
    if (s.picture && s.places.length) film.append(...s.places.map((p) => cell(small(s), p)));
    else film.append(make("span", "", { className: "film-says", textContent: `${when(name)} · ${framesOf(s)} · no picture yet` }));
    el.append(make("span", "", { className: `film-kind${s.preview ? " preview" : ""}`, textContent: kind }));
  }
  drawn.set(name, { key, el });
  return el;
}
const isLoose = (s) => !rollOf(s.name) && (all.checked || s.name === open && !s.preview || s.name === chosen.strip || s.first && !s.preview);
const inOrder = (names) => [...left.querySelectorAll(".film-strip")].map((e) => e.dataset.s).filter((n) => names.has(n));
const framesIn = (r) => there(r).reduce((sum, n) => sum + (rows.get(n).places.length || rows.get(n).frames.length), 0);

function draw() {
  follow();
  for (const n of [...marked]) if (!rows.has(n)) marked.delete(n);
  if (chosen.roll && (!rollNow() || (working() && rows.has(open) && !rows.get(open).preview && !rollNow().strips.includes(open)))) {  // undone, or the strip that is worked on was taken out of it
    Object.assign(chosen, { strip: rows.has(open) ? open : null, roll: null });
    keep();
  }
  if (chosen.strip && !rows.has(chosen.strip)) { chosen.strip = null; keep(); }
  binder.replaceChildren(...rolls.map((r) => {
    const name = naming === r.id ? nameField(r) : make("strong", "", { textContent: r.name, title: "Click to choose the roll, click again to change its name" });
    const lost = r.strips.length - there(r).length;
    const tab = make("div", "", { className: "roll-tab", tabIndex: 0, draggable: naming !== r.id }, name,
      make("span", "", { className: "note", textContent: `${count(framesIn(r), "frame")}${lost ? ` · ${count(lost, "strip")} missing` : ""}${r.archived ? " · from the archive" : ""}`, title: r.archived ? `Opened again from its archive: ${r.archived.folder}` : "" }), make("span", "", { className: "gap" }), button("⋯", "More", null, { className: "rolls-more" }));
    const page_ = make("section", "", { className: "roll" }, tab, make("div", "", { className: "film-rows" }, ...r.strips.map(strip)),
      ...(r.strips.length ? [] : [make("div", "", { className: "roll-empty note", textContent: "Drag strips here, or scan into this roll" })]));
    page_.dataset.r = r.id;
    return page_;
  }));
  const rest = strips.filter(isLoose).map((s) => strip(s.name));
  loose.replaceChildren(...(rest.length ? rest : [make("span", "", { className: "note", textContent: strips.length ? "Every strip is in a roll." : "No strip scanned yet." })]));
  for (const n of drawn.keys()) if (!rows.has(n) && !rollOf(n)) drawn.delete(n);
  const field = binder.querySelector("input");
  if (field && document.activeElement !== field) { field.focus(); field.select(); }
  destination();
  mark(); right(); row();
  optiscanStrip.paint();  // the line at the top says the number of the strip in its roll
}
/** For that line (nextstrip.js): where the scan `name` lies, or one still to come: a scan more of the preview `of`, else the next strip.
    {number, roll, shown: the windows have that roll}; null: in no roll. */
window.optiscanInRoll = (name, of) => {
  const here = (n) => (name ? n === name : !!of && rows.get(n)?.of === of), r = rolls.find((r) => r.strips.some(here));
  if (r) return { number: r.strips.findIndex(here) + 1, roll: r.name, shown: chosen.roll === r.id };
  const to = !name && rolls.find((r) => r.id === pref("rolls", {})?.into);
  return to ? { number: to.strips.length + 1, roll: to.name, shown: chosen.roll === to.id } : null;
};
/** What is chosen, shown: the classes at the left and the name in the bar at the top. Nothing is made anew. */
function mark() {
  const { roll, strip: now } = worksOn();
  for (const e of left.querySelectorAll(".film-strip")) {
    e.classList.toggle("on", marked.size ? marked.has(e.dataset.s) : !roll && e.dataset.s === now);
    e.classList.toggle("works", e.dataset.s === now && (!!roll || marked.size > 0));
  }
  for (const e of binder.querySelectorAll(".roll")) e.classList.toggle("on", e.dataset.r === chosen.roll);
  add.textContent = marked.size > 1 ? `New roll with ${marked.size} strips` : "New roll";
  const of = roll || (now && rollOf(now));
  nowIs.textContent = roll && !now && rows.has(open) ? when(open)  // nothing in the roll yet: the windows have the strip that is open
    : roll && now && inExport ? `${roll.name} · ${count(there(roll).length, "strip")}`
    : [of?.name, now ? (of ? `strip ${of.strips.indexOf(now) + 1}${roll ? ` of ${of.strips.length}` : ""}, ${when(now)}` : when(now)) : roll ? "no strip" : ""].filter(Boolean).join(" · ");
}
async function newRoll(names) {
  const got = await ask("/new", { strips: names });
  if (!got) return;
  ({ rolls, begins } = got); naming = got.id;
  marked.clear();
  choose({ roll: got.id });
  draw();
  binder.lastElementChild?.scrollIntoView({ block: "nearest" });
}
function nameField(r) {
  const field = make("input", "", { value: r.name, maxLength: 80 });
  field.setAttribute("aria-label", "Name of the roll");
  const done = (take) => {
    if (naming !== r.id) return;
    naming = null;
    const name = field.value.trim();
    if (take && name && name !== r.name) changed("change", { id: r.id, name }).then((got) => got || draw()); else draw();
  };
  field.onblur = () => done(true);
  field.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") done(true); if (e.key === "Escape") done(false); };
  return field;
}

// ---------- the mouse and the keys on it ----------
left.addEventListener("click", (e) => {
  if (e.target.closest("input, label, #rolls-new, #rolls-quiet")) return;
  if (e.target.closest(".rolls-more")) { menuOf(e.target, e.clientX, e.clientY); return; }
  const s = e.target.closest(".film-strip"), tab = e.target.closest(".roll-tab");
  if (s) {
    const name = s.dataset.s;
    if (!rows.has(name)) return;
    if (e.ctrlKey || e.metaKey) {
      const { roll, strip: now } = worksOn();
      if (!marked.size && now && !roll) marked.add(now);
      if (!marked.delete(name)) marked.add(name);
      if (marked.size === 1) { const [last] = marked; marked.clear(); choose({ strip: last }); return; }
    } else marked.clear();
    choose({ strip: name });
  } else if (tab) {
    const id = tab.parentElement.dataset.r;
    marked.clear();
    if (chosen.roll === id && e.target.tagName === "STRONG") { naming = id; draw(); } else choose({ roll: id });
  } else if (marked.size) { marked.clear(); mark(); }
});
left.addEventListener("contextmenu", (e) => {
  if (!e.target.closest(".film-strip, .roll-tab") || e.target.tagName === "INPUT") return;
  e.preventDefault();
  const r = e.target.getBoundingClientRect(), keys = e.clientX === 0 && e.clientY === 0;
  menuOf(e.target, keys ? r.left + 20 : e.clientX, keys ? r.top + 20 : e.clientY);
});
left.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && e.target.matches(".film-strip, .roll-tab")) {
    e.preventDefault(); e.stopPropagation();
    e.target.dispatchEvent(new MouseEvent("click", { bubbles: true, ctrlKey: e.ctrlKey }));
  } else if (e.key === "F2" && e.target.matches(".roll-tab")) { naming = e.target.parentElement.dataset.r; draw(); }
});

// ---------- the menus: all that dragging does, and what is rare ----------
let menu = null, menuFrom = null;
function closeMenu() { menu?.remove(); menu = null; menuFrom?.focus?.(); menuFrom = null; }
/** `items`: a text (a heading), null (a line), or [text, what it does, "danger" or false for one that cannot be chosen now]. */
function showMenu(x, y, items, from) {
  closeMenu();
  menuFrom = from;
  menu = make("div", "rolls-menu", {}, ...items.map((i) => (i === null ? make("hr") : typeof i === "string" ? make("div", "", { className: "note", textContent: i })
    : button(i[0], "", () => { closeMenu(); i[1](); }, { className: i[2] || "", disabled: i[2] === false }))));
  menu.setAttribute("role", "menu");
  menu.dataset.fit = "scroll-y";
  document.body.append(menu);
  menu.style.left = `${Math.max(4, Math.min(x, innerWidth - menu.offsetWidth - 8))}px`;
  menu.style.top = `${Math.max(4, Math.min(y, innerHeight - menu.offsetHeight - 8))}px`;
  menu.querySelector("button:not(:disabled)")?.focus();
}
window.addEventListener("pointerdown", (e) => { if (menu && !menu.contains(e.target)) { menuFrom = null; closeMenu(); } }, true);
window.addEventListener("keydown", (e) => {  // before the keys of the page
  if (!menu) return;
  const all_ = [...menu.querySelectorAll("button:not(:disabled)")], at = all_.indexOf(document.activeElement);
  if (e.key === "Escape") closeMenu();
  else if (e.key === "ArrowDown" || e.key === "ArrowUp") all_.at((at + (e.key === "ArrowDown" ? 1 : -1)) % all_.length)?.focus();
  else return;
  e.preventDefault(); e.stopImmediatePropagation();
}, true);
window.addEventListener("resize", () => closeMenu());
left.addEventListener("scroll", () => { closeMenu(); });

const withThem = (name) => (marked.has(name) ? inOrder(marked) : [name]);  // a strip that is marked goes with the others
function menuOf(target, x, y) {
  const s = target.closest(".film-strip"), id = target.closest(".roll")?.dataset.r;
  if (s) showMenu(x, y, ofStrip(s.dataset.s), s);
  else if (id) showMenu(x, y, ofRoll(rolls.find((r) => r.id === id)), target.closest(".roll-tab"));
}
function ofStrip(name) {
  const names = withThem(name), s = rows.get(name), mine = rollOf(name), k = mine?.strips.indexOf(name), last = mine && mine.strips.length - 1;
  const them = names.length > 1 ? `with these ${names.length} strips` : "with this strip";
  const items = [names.length > 1 ? count(names.length, "strip") : s ? `${when(name)} · ${framesOf(s)}` : `Missing: ${name}`, null];
  if (mine && names.length === 1) items.push(["Move up", () => move([name], mine.id, mine.strips[k - 1]), k > 0 ? "" : false], ["Move down", () => move([name], mine.id, mine.strips[k + 2] ?? null), k < last ? "" : false], null);
  if (s) items.push("Move to", ...rolls.filter((r) => !names.every((n) => r.strips.includes(n))).map((r) => [r.name, () => move(names, r.id)]), [`New roll ${them}`, () => newRoll(names)]);
  if (names.some(rollOf)) items.push(["Remove from the roll", () => move(names, null)]);
  if (!s || names.length > 1) return items;
  items.push(null, ["Open folder", () => reveal(`${scans}/${name}`).then((ok) => { if (!ok) say("The folder could not be opened", true); })]);
  if (!s.preview) items.push([s.undo ? "Undo straightening" : "Straighten", () => straight(name, s.undo ? "undo" : "straighten")], ["Free space…", () => askClear(s)]);
  items.push(["Delete…", () => askDelete(s), "danger"]);
  return items;
}
function ofRoll(r) {
  const k = rolls.indexOf(r);
  return [r.name, null, ["Scan into this roll", () => { into(r.id); $("tabs").querySelector('[data-tab="scan"]').click(); }], ["Rename", () => { naming = r.id; draw(); }], null,
    ["Move up", () => changed("order", { id: r.id, before: rolls[k - 1].id }), k > 0 ? "" : false], ["Move down", () => changed("order", { id: r.id, before: rolls[k + 2]?.id ?? null }), k < rolls.length - 1 ? "" : false], null,
    ["Archive roll…", () => askFinish(r), r.strips.length ? "" : false], ["Ungroup (keeps the strips)", () => changed("undo", { id: r.id })]];
}
async function straight(name, what) {  // of the strip that is open (app/strips.py): this one is opened first
  choose({ strip: name });
  say("Opening the strip…");
  if (await openStrip(name) && await ready()) await straighten(what);
}

// ---------- dragging: into, between and out of rolls, and the order of both ----------
const ins = make("div", "rolls-ins", { hidden: true });
document.body.append(ins);
let drag = null, drop = null;
function noDrop() { ins.hidden = true; drop = null; for (const o of left.querySelectorAll(".over")) o.classList.remove("over"); }
const lineAt = (box, y) => { ins.hidden = false; Object.assign(ins.style, { left: `${box.left}px`, width: `${box.width}px`, top: `${y - 2}px` }); };
const mid = (box) => box.top + box.height / 2;
left.addEventListener("dragstart", (e) => {
  const s = e.target.closest?.(".film-strip"), tab = e.target.closest?.(".roll-tab");
  if (!s && !tab) return;
  closeMenu();
  drag = s ? { strips: withThem(s.dataset.s) } : { roll: tab.parentElement.dataset.r };
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", "");  // some browsers begin no drag without something in it
});
left.addEventListener("dragover", (e) => {
  if (!drag) return;
  e.preventDefault();
  noDrop();
  if (drag.roll) {
    const pages = [...binder.children], k = pages.findIndex((p) => e.clientY < mid(p.getBoundingClientRect())), box = pages.at(k).getBoundingClientRect();  // -1: the last
    lineAt(box, k < 0 ? box.bottom + 9 : box.top - 9);
    drop = { before: k < 0 ? null : pages[k].dataset.r };
    return;
  }
  const to = e.target.closest(".roll");
  if (!to) { if (e.target.closest(".rolls-loose")) { left.querySelector(".rolls-loose").classList.add("over"); drop = { roll: null }; } return; }
  to.classList.add("over");
  const here = [...to.querySelectorAll(".film-strip")], k = here.findIndex((s) => e.clientY < mid(s.getBoundingClientRect()));
  if (here.length) { const box = here.at(k).getBoundingClientRect(); lineAt(box, k < 0 ? box.bottom : box.top); }
  drop = { roll: to.dataset.r, before: k < 0 ? null : here[k].dataset.s };
});
left.addEventListener("dragleave", (e) => { if (!left.contains(e.relatedTarget)) noDrop(); });
left.addEventListener("drop", (e) => {
  if (!drag) return;
  e.preventDefault();
  const from = drag, to = drop;
  drag = null; noDrop();
  if (!to) return;
  if (from.roll) changed("order", { id: from.roll, before: to.before });
  else if (to.roll || from.strips.some(rollOf)) move(from.strips, to.roll, to.before);
});
left.addEventListener("dragend", () => { drag = null; noDrop(); });

// ---------- right: what is chosen ----------
const whole = () => document.querySelector('#cut-zoom [data-v="whole"]')?.click();  // Frame begins with all of the picture; closer from there
function look(v) {
  const { strip: name } = worksOn();
  view = name ? v : "sheet";
  right(); row();
  if (view === "frame") whole();
  if (view !== "sheet" && name !== open) openStrip(name);
}
async function showFrame(name, n) {
  const roll = rollNow();
  asked = { name, n };
  if (roll) { chosen.of[roll.id] = name; keep(); } else if (chosen.strip !== name) choose({ strip: name });
  view = "frame";
  mark(); right(); row();
  whole();
  if (open !== name || optiscanStrip.busy) await openStrip(name, n); else document.querySelector(`#filmstrip .card[data-n="${n}"]`)?.click();
}
let shownSheet = "";
function right() {
  const { roll, strip: name } = worksOn(), names = roll ? there(roll) : name ? [name] : [], s = rows.get(name);
  title.textContent = roll ? roll.name : name ? `${rows.get(name).preview ? "Preview" : "Strip"} ${when(name)}` : loaded ? "Nothing chosen" : "";
  sub.textContent = roll ? `${count(names.length, "strip")}, ${count(framesIn(roll), "frame")}` : s ? [framesOf(s), s.dpi && `${s.dpi} dpi`].filter(Boolean).join(" · ") : "";
  works.textContent = roll && name ? `Cut, Edit, Dust and Export show ${names.length > 1 ? `all ${names.length} strips` : "the strip"} of this roll in one row, beginning at strip ${roll.strips.indexOf(name) + 1}. Click a picture to begin there.`
    : marked.size > 1 && name ? `${marked.size} strips are marked, to move them together. Cut, Edit, Dust and Export work on the one clicked last: ${when(name)}.` : "";
  for (const b of views.children) { b.classList.toggle("on", b.dataset.v === view); b.disabled = !name; }
  $("rolls-glass").hidden = view !== "sheet" || !names.length;
  const before = app.classList.contains("rolls-frame") || app.classList.contains("rolls-raw");
  app.classList.toggle("rolls-frame", view === "frame");
  app.classList.toggle("rolls-raw", view === "raw");
  covered();
  if (view !== "sheet") { window.dispatchEvent(new Event("resize")); return; }  // the views measure themselves
  if (before) sheet.scrollTop = 0;
  const key = JSON.stringify([roll?.id, roll?.strips, names.map((n) => [n, rows.get(n).at, rows.get(n).picture])]);
  if (key === shownSheet) return;
  shownSheet = key;
  let before_ = 0;  // frames of the strips before: a frame of a roll has the number it has in the row of the windows, once those are known
  const cells = names.flatMap((n) => {
    const s = rows.get(n), at = before_;
    before_ += s.places.length || NaN;
    return figures(s, roll ? roll.strips.indexOf(n) + 1 : 0, at);
  });
  sheet.style.setProperty("--across", roll ? (cells.length > 18 ? 6 : cells.length > 6 ? 4 : 3) : cells.length > 1 ? 2 : 1);
  sheet.replaceChildren(...cells);
  sheet.scrollTop = 0;
  if (!roll && s && !s.preview && app.classList.contains("tab-rolls") && !(s.picture && s.places.length) && name !== open) openStrip(name).then(() => load());  // never opened: no other way to a picture of it
}
/** A frame: `rough`, for `cutOut` to draw on, until the frame as it is edited has come. */
function figure(s, p) {
  const rough = make("canvas"), img = make("img", "", { alt: "", loading: "lazy", draggable: false }), f = make("figure", "", {}, rough, img);
  let tried = 0;
  f.of = { s, p };
  /** Asked again: a strip just scanned has none for some seconds, one whose large files were cleared long ago has none until it is opened. */
  f.again = (anew = true) => {
    if (anew) tried = 0;
    f.lacks = false;
    img.src = `${frameUrl(s, p.n, 640)}${anew || tried ? `&again=${Date.now()}` : ""}`;
  };
  img.style.visibility = "hidden";
  img.onload = () => { img.style.visibility = ""; rough.remove(); };
  img.onerror = () => {
    f.lacks = true;
    if (tried < 5) setTimeout(() => { if (f.isConnected && f.lacks && app.classList.contains("tab-rolls")) f.again(false); }, 1500 * 2 ** tried++);
  };
  f.again(false);
  return { f, rough };
}
/** The strip `name` can give its pictures now (null: any of them may): those the sheet lacks are asked for again. */
function again640(name) {
  for (const f of sheet.children) if (f.lacks && (!name || f.of.s.name === name)) f.again();
  for (const [url, img] of near) if (img.complete && !img.naturalWidth) near.delete(url);
}
window.addEventListener("optiscan:held", (e) => again640(e.detail));  // held open beside the one shown (strip.js)
window.addEventListener("optiscan:frame", () => { if (loaded) again640(window.optiscanShows?.()); });

// ---------- Frame and Negative while their strip is on its way: its own small picture, never the strip before ----------
let asked = { name: "", n: 1 }, coverOf = "", coverSince = 0, coverTimer = 0;
const PATIENCE = 20000;  // then the view is shown as it is, with what it says itself
/** Whether the view chosen shows the strip `name` by now. */
function arrived(name) {
  if (optiscanStrip.busy || optiscanStrip.id !== name || window.optiscanShows?.() !== name) return false;
  const img = $(view === "frame" ? "cut-big" : "strip-img");
  return (img.getAttribute("src") || "").includes(`scan=${encodeURIComponent(name)}`) && img.complete && img.naturalWidth > 0 && img.style.visibility !== "hidden";
}
function covered() {
  clearTimeout(coverTimer);
  const { roll, strip: name } = worksOn(), key = view === "sheet" || !name ? "" : `${view} ${name}`;
  if (key && coverOf !== key) coverSince = performance.now();
  if (!key || arrived(name) || performance.now() - coverSince > PATIENCE) { cover.hidden = true; cover.replaceChildren(); coverOf = key; return; }
  if (coverOf !== key || cover.hidden) {
    const s = rows.get(name), p = s.places.find((q) => q.n === (asked.name === name ? asked.n : 1)), says = make("div", "", { className: "note", textContent: `Opening ${when(name)}…` });
    let what = [];
    if (s.picture && p && view === "frame") {
      const { f, rough } = figure(s, p), src = new Image();
      src.onload = () => cutOut(src, p, rough);
      src.src = small(s);
      what = [f];
    } else if (s.picture && view === "raw") what = [make("img", "", { alt: "", src: small(s) })];
    cover.replaceChildren(says, ...what);
  }
  coverOf = key;
  cover.classList.toggle("row", view === "frame" && !!roll);  // the frames of the roll below it are the right ones
  cover.hidden = false;
  coverTimer = setTimeout(covered, 80);
}

/** The frames of a strip for the sheet: at once cut from the small picture of the strip, then the frame as it is edited. */
function figures(s, k, at = 0) {
  if (!s.picture || !s.places.length) return [make("figure", "", { className: "blank" }, make("figcaption", "", { textContent: `${k ? `Strip ${k}: ` : ""}no pictures yet` }))].map((f) => { f.onclick = () => showFrame(s.name, 1); return f; });
  const src = new Image();
  const made = s.places.map((p) => {
    const { f, rough } = figure(s, p);
    f.append(make("figcaption", "", { textContent: !k ? p.label : at >= 0 ? at + p.n : `${k} · ${p.label}` }));
    f.setAttribute("aria-label", `${k ? `Strip ${k}, frame` : "Frame"} ${p.label}`);
    if (k) f.title = `Strip ${k}, frame ${p.label}`;
    f.onclick = () => showFrame(s.name, p.n);
    return { f, p, rough };
  });
  src.onload = () => made.forEach(({ p, rough }) => cutOut(src, p, rough));
  src.src = small(s);
  return made.map(({ f }) => f);
}
const frameUrl = (s, n, size) => `/api/rolls/frame.jpg?name=${encodeURIComponent(s.name)}&n=${n}&size=${size}&v=${s.at}`;
function cutOut(src, p, to) {
  const w = p.w * src.naturalWidth, h = p.h * src.naturalHeight, turn = (p.turn + 270) % 360, lies = turn % 180;
  to.width = Math.max(1, Math.round(lies ? h : w)); to.height = Math.max(1, Math.round(lies ? w : h));
  const c = to.getContext("2d");
  c.translate(to.width / 2, to.height / 2);
  c.rotate((turn * Math.PI) / 180);
  c.drawImage(src, p.x * src.naturalWidth, p.y * src.naturalHeight, w, h, -w / 2, -h / 2, w, h);
}

// ---------- the loupe over the sheet ----------
const glass = loupe.firstChild, near = new Map(), stepLoupe = loupeStepper();  // near: the larger pictures looked at last
let mag = MAGS.includes(pref("rolls-loupe-mag")) ? pref("rolls-loupe-mag") : 1, pointer = null, rest = 0;
const sw = loupeSwitch(glassOn, "rolls-loupe", () => paintLoupe());
function paintLoupe() {
  const f = pointer && sw?.on && !menu ? document.elementFromPoint(pointer.x, pointer.y)?.closest?.("#rolls-sheet figure") : null;
  const base = f?.of && (f.querySelector("img")?.naturalWidth ? f.querySelector("img") : f.querySelector("canvas"));
  loupe.hidden = !base;
  if (!base) return;
  const { s, p } = f.of, url = frameUrl(s, p.n, 2048), big = near.get(url), pic = big?.naturalWidth ? big : base;
  if (!big) {
    clearTimeout(rest);
    rest = setTimeout(() => {
      const img = new Image();
      near.set(url, img);
      if (near.size > 12) near.delete(near.keys().next().value);
      img.onload = paintLoupe;
      img.src = url;
    }, 120);
  }
  const W = pic.naturalWidth || pic.width, H = pic.naturalHeight || pic.height, box = f.getBoundingClientRect(), k = Math.min(box.width / W, box.height / H);
  const fx = (pointer.x - box.left - (box.width - W * k) / 2) / (W * k), fy = (pointer.y - box.top - (box.height - H * k) / 2) / (H * k);
  if (fx < 0 || fy < 0 || fx > 1 || fy > 1) { loupe.hidden = true; return; }
  // its size: three times the picture on the sheet, or closer by twos; said in per cent of the full frame
  const d = Math.round(LOUPE * (window.devicePixelRatio || 1)), z = 3 * mag * k * (window.devicePixelRatio || 1), c = glass.getContext("2d");
  if (glass.width !== d) glass.width = glass.height = d;
  c.fillStyle = "#222"; c.fillRect(0, 0, d, d);
  c.imageSmoothingQuality = "high";
  c.drawImage(pic, d / 2 - fx * W * z, d / 2 - fy * H * z, W * z, H * z);
  const long = p.turn % 180 ? p.full[1] : p.full[0];
  loupe.lastChild.textContent = `${Math.round((100 * z * W) / long)} %${pic === big ? "" : near.get(url) ? " · soft" : " · loading…"}`;
  const at = sheet.getBoundingClientRect(), [x, y] = loupeSpot(pointer.x - at.left, pointer.y - at.top, at);
  loupe.style.transform = `translate(${at.left + x}px, ${at.top + y}px)`;
}
sheet.addEventListener("pointermove", (e) => { pointer = { x: e.clientX, y: e.clientY }; paintLoupe(); });
sheet.addEventListener("pointerleave", () => { pointer = null; clearTimeout(rest); paintLoupe(); });
sheet.addEventListener("scroll", () => paintLoupe());
sheet.addEventListener("wheel", (e) => {
  const m = e.altKey ? stepLoupe(e, mag) : null;
  if (e.altKey) e.preventDefault();
  if (m !== null) { mag = m; setPref("rolls-loupe-mag", mag); paintLoupe(); }
}, { passive: false });

// ---------- the Scan window: where new strips go ----------
const goes = make("select", "rolls-into", {});
$("sc-options").after(make("label", "rolls-into-row", { className: "field", title: "A strip that is scanned joins this roll by itself. A strip scanned further stays in the roll it is in. A preview joins none" }, make("span", "", { textContent: "New strips go to" }), goes));
const starts = make("div", "rolls-begin", { className: "note", hidden: true, title: "Natural or Classic, and Repair mould, as they were set for the whole roll in Edit and Dust" });
$("rolls-into-row").after(starts);
const into = (id) => {  // chosen after what was chosen on this page: the strips that come are followed
  setPref("rolls", { ...pref("rolls", {}), into: id });
  chosen.held = false;
  keep(); draw();
};
function destination() {
  const now = pref("rolls", {})?.into;
  goes.replaceChildren(new Option("No roll", ""), ...rolls.map((r) => new Option(r.name, r.id)), new Option("New roll", "new"));
  goes.value = rolls.some((r) => r.id === now) ? now : "";
  starts.textContent = (goes.value && begins[goes.value]) || "";
  starts.hidden = !starts.textContent;
}
goes.onchange = async () => {
  if (goes.value !== "new") { into(goes.value || null); return; }
  const got = await ask("/new", {});
  if (got) { ({ rolls, begins } = got); into(got.id); } else destination();
};

// ---------- what makes the lists anew ----------
let last, wasBusy = false;
window.addEventListener("optiscan:snapshot", (e) => {
  const d = e.detail || {};
  if (d.last_scan !== last || (wasBusy && !d.busy)) { last = d.last_scan; load(); }
  wasBusy = !!d.busy;
});
window.addEventListener("optiscan:rolls", () => load());  // something was set for a whole roll (mould.js in the page of Dust)
window.addEventListener("optiscan:opened", () => { if (loaded && rows.has(optiscanStrip.id) && shows(optiscanStrip.id)) mark(); load(); });
say(sessionStorage.getItem("optiscan-strips-said") || "");
sessionStorage.removeItem("optiscan-strips-said");
const first = load();
first.then(() => goOn(rolls));  // one that is being finished
