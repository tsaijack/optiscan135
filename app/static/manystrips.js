// The frames of a whole roll in one row: its strips one after another, frame 1 to 42. rolls.js says which strips (setRow);
// with none there is no row, and nothing of this is on the page. The page still works on one strip at a time, the one of the
// frame chosen: every function of the windows is of that strip, as with one alone, and nothing here can send a correction to
// another. This draws the frames of the other strips before and after its own, in Edit and Cut (#filmstrip) and in Dust
// (whose page loads this too), and brings their strip in place when one is clicked, or when the arrow keys go past the last
// frame. Export takes the whole row from here (`places`). Which frame lies where: framelist.js. Local addition
// (Film-scanner, 2026-12-24), not upstream: docs/several-strips.md.
import { frameList } from "./framelist.js";

const inDust = location.pathname.endsWith("dust.html"), page = inDust ? parent : window;
const $ = (id) => document.getElementById(id), box = $(inDust ? "cards" : "filmstrip");
const ROW = "optiscan-row";  // sessionStorage: {strips, name}, for the Dust page and for this one loaded anew
const kept = () => { try { return JSON.parse(sessionStorage.getItem(ROW)) || {}; } catch { return {}; } };
const stamp = {};  // strip -> the version of its small pictures: another one once it was edited
const opened = new Set();  // strips the program holds: their pictures can be asked for
let asked = [], name = "", list = frameList([]);

// The strip whose frames the page has now. While another comes it is still the one before (main.js), and so are the numbers.
const here = () => (inDust ? undefined : window.optiscanShows?.()) || optiscanStrip.id;
const active = () => list.strips.some((s) => s.id === here());  // another strip is shown (one just scanned): the page is of that one alone
const own = (n) => { const at = active() && list.of(here(), n); return at === false ? undefined : at ? list.text(at) : "\u2026"; };  // undefined: no row

// ---------- which strips ----------
/** The strips of the roll chosen, in their order ([]: none, one strip alone), and its name. The same ones again change nothing. */
export function setRow(strips, called = "") {
  const next = [...new Set(strips)], same = next.join("\n") === asked.join("\n");
  if (same && called === name) return;
  try { next.length ? sessionStorage.setItem(ROW, JSON.stringify({ strips: next, name: called })) : sessionStorage.removeItem(ROW); } catch { /* until the page is left */ }
  name = called;
  if (same) window.dispatchEvent(new Event("optiscan:row")); else take(next);
}
let turn = 0, reading = 0, ready = Promise.resolve();
function take(next) {
  const was = new Map(list.strips.map((s) => [s.id, s]));
  asked = next;
  list = frameList(asked.map((id) => was.get(id) || { id, label: id, frames: null }));  // at once: no frame of a strip that has left, and none under a number that is not sure
  if (asked.length) { window.optiscanMany = many; watch(); } else delete window.optiscanMany;
  draw();
  ready = asked.length ? fill(++turn) : Promise.resolve(++turn);
}
async function read() {
  const mine = ++reading;
  const got = await fetch(`/api/frames?strips=${asked.map(encodeURIComponent).join(",")}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (!got || mine !== reading) return;
  list = frameList(got.strips);
  draw();
}
/** Every strip of the row held open by the program, one after another: opening takes memory and the processor. */
async function fill(mine) {
  await read();
  await page.optiscanStrip.settling;  // the strip being brought comes first
  const unknown = list.strips.some((s) => !s.frames);
  for (const s of list.strips) {
    if (mine !== turn) return;
    if (s.missing || (s.id !== here() && !(await optiscanStrip.hold(s.id)))) continue;
    opened.add(s.id);
    for (const b of document.querySelectorAll(".mate")) if (b.dataset.strip === s.id && !b.firstChild.src) picture(b.firstChild, { strip: s.id, number: +b.dataset.own });
  }
  if (!unknown || mine !== turn) return;
  await read();
  if (mine !== turn || list.strips.every((s) => s.frames)) return;
  list = frameList(list.strips.map((s) => (s.frames ? s : { ...s, frames: [], missing: true })));  // it cannot be opened: the others have their numbers all the same
  draw();
}

// ---------- the frames of the other strips ----------
function picture(img, p, again = true) {
  img.onerror = async () => {  // the program let that strip go
    if (!again || !asked.includes(p.strip)) return;
    if (await optiscanStrip.hold(p.strip)) picture(img, p, false);
  };
  img.src = optiscanStrip.url(`/api/frame/${p.number}/thumb.jpg?v=${stamp[p.strip] ||= Date.now()}`, p.strip);
}
function mate(p, i, after) {
  const b = document.createElement("button"), strip = list.strips.find((s) => s.id === p.strip), text = list.text(i + 1);
  b.className = "mate";
  b.style.order = after ? 1 : -1;
  Object.assign(b.dataset, { strip: p.strip, own: p.number, row: i + 1 });
  b.title = `Frame ${text}: frame ${p.label} of the strip of ${strip.label}`;
  b.innerHTML = `<img alt=""><span>${text}</span>`;
  if (opened.has(p.strip)) picture(b.firstChild, p);
  b.onclick = () => go(p);
  return b;
}
let drawn = "";  // the strip whose frames were in the page at the last drawing
function draw() {
  for (const old of document.querySelectorAll(".mate, .mate-gone, .strip-edge")) old.remove();
  drawn = here();
  if (active()) {
    const at = list.strips.findIndex((s) => s.id === drawn), before = [], after = [];
    const plain = (className, textContent, later, title = "") => {
      const e = Object.assign(document.createElement("div"), { className, textContent, title });
      e.style.order = later ? 1 : -1;
      return e;
    };
    list.strips.forEach((s, k) => {
      const later = k > at, to = later ? after : before;
      if (list.strips.length > 1) {
        const edge = plain("strip-edge", inDust ? `Strip ${k + 1}` : k + 1, later, `Strip ${k + 1} of ${name || "the roll"}: ${s.label}`);
        edge.dataset.strip = s.id;
        if (!inDust && s.new && !s.missing && !looked.has(s.id)) edge.append(Object.assign(document.createElement("b"), { textContent: " new", title: "No frame of this strip has been looked at yet" }));
        to.push(edge);  // in Dust its word is what is left to repair (rollwork.js)
      }
      if (k === at) return;  // the page has these frames itself
      if (s.missing) to.push(plain("mate-gone", `Strip ${s.label} is missing`, later));
      list.row.forEach((p, i) => { if (p.strip === s.id) to.push(mate(p, i, later)); });
    });
    if (inDust) { $("mates-before").replaceChildren(...before); $("mates-after").replaceChildren(...after); document.querySelector(".fcard.on")?.scrollIntoView({ block: "nearest" }); }
    else box.append(...before, ...after);
  }
  if (!inDust) box.classList.toggle("of-roll", active() && list.strips.length > 1);
  number();
  if (inDust) window.optiscanDust?.cards();  // its cards take their numbers from `row`
  window.dispatchEvent(new Event("optiscan:row"));  // the windows that say a number say it anew
}
// The strip's own frames say their number in the row; which frame of the strip they are stays in what they carry (data-n).
function number() {
  if (inDust) return;
  const scan = $("app").classList.contains("tab-scan");  // there the frames are those of the strip, as in the table of the scanner
  for (const card of document.querySelectorAll("#filmstrip .card, #strip-box .win")) {
    const span = card.querySelector("span"), n = own(card.dataset.n), old = span && (span.dataset.own ??= span.textContent);
    if (!span) continue;
    const text = n && !(scan && card.classList.contains("win")) ? n : old;
    if (span.textContent !== text) span.textContent = text;
  }
}

// ---------- "new" on a strip nobody has looked at yet ----------
// The program keeps which ones are (app/rolls.py unseen). Looked at: a frame of it is shown large, in Edit, Cut, Dust or on the Rolls page. Not in Scan, where
// a scan just made comes by itself while the person may be at another strip.
const looked = new Map();  // strip -> whether the program knows it
function unmark() { for (const e of document.querySelectorAll(".strip-edge")) if (looked.has(e.dataset.strip)) e.querySelector("b")?.remove(); }
async function look() {
  const id = window.optiscanShows?.(), on = (c) => $("app").classList.contains(c);
  if (!id || looked.get(id) || on("tab-scan") || on("tab-export") || (on("tab-rolls") && !on("rolls-frame"))) return;
  looked.set(id, true);
  unmark();
  const r = await fetch("/api/rolls/looked", { method: "POST", body: JSON.stringify({ strip: id }) }).catch(() => null);
  if (r?.ok) windows.postMessage(id); else looked.set(id, false);  // told again with the next frame
}
const windows = inDust ? null : new BroadcastChannel("optiscan-looked");  // the other windows of the editor
if (!inDust) {
  windows.onmessage = (e) => { looked.set(e.data, true); unmark(); };
  window.addEventListener("optiscan:frame", look);
  new MutationObserver(look).observe($("app"), { attributes: true, attributeFilter: ["class"] });
}

// ---------- another strip in the place of this one ----------
async function go(p) {
  if (inDust) return page.optiscanMany?.go(p);
  stamp[here()] = Date.now();  // it may have been edited
  $("strip-img").addEventListener("load", () => document.querySelector(".cut-box.on")?.scrollIntoView({ block: "center" }), { once: true });  // the cut table on the frame chosen
  return optiscanStrip.swap(p.strip, p.number);
}
/** A click on frame `n` of `strip`, whose frames the page has, while a strip is on its way, this one or another: true when it is asked for now. */
function missed(strip, n) {
  if (!strip || !list.of(strip, n) || (!page.optiscanStrip.busy && page.optiscanStrip.id === strip)) return false;
  go({ strip, number: +n });
  return true;
}
// The frame before the first or after the last one of the strip (main.js show): true when there is one in the row.
function beyond(n) {
  const at = active() && list.of(here(), 1);
  const p = at && list.at(at + n - 1);
  if (!p || p.strip === here()) return false;
  go(p);
  return true;
}
/** For Export: every frame of the row, [{number: in the row, strip, own: its number in the strip, label, film: its number on the film, which the files are named by}]; null: one strip alone. */
const places = () => (active() ? list.row.map((p, i) => ({ number: i + 1, label: i + 1, strip: p.strip, own: p.number, film: p.label })) : null);

const many = {
  row: own, beyond, go, places, missed, strips: () => list.strips.map((s) => s.id),
  get name() { return name; }, get active() { return active(); }, get ready() { return ready; }, get list() { return list; },
  changed(ids) { for (const id of ids) stamp[id] = Date.now(); draw(); },  // these strips look otherwise now
};
// The picture of the pass of the strip before does not lie under the boxes of this one while its own is on its way.
function passOf() {
  const img = $("strip-img");
  let of = "";
  new MutationObserver(() => {
    const now = /[?&]scan=([^&]*)/.exec(img.getAttribute("src") || "")?.[1] || "";
    if (now === of) return;
    if (of && !$("app").classList.contains("tab-scan")) img.style.visibility = "hidden";
    of = now;
  }).observe(img, { attributes: true, attributeFilter: ["src"] });
  for (const e of ["load", "error"]) img.addEventListener(e, () => { img.style.visibility = ""; });
}
let watching = false;
function watch() {
  if (watching) return;
  watching = true;
  if (inDust) {
    box.insertAdjacentHTML("beforebegin", '<div id="mates-before" class="mates"></div>');
    box.insertAdjacentHTML("afterend", '<div id="mates-after" class="mates"></div>');
    return;
  }
  passOf();
  new MutationObserver((changes) => {  // the page took the frames of a strip: the others are laid round them before anything is painted
    if (changes.some((c) => [...c.addedNodes, ...c.removedNodes].some((e) => e.classList?.contains("card") || e.classList?.contains("win")))) (asked.length && here() !== drawn ? draw : number)();
  }).observe($("app"), { childList: true, subtree: true });
  new MutationObserver(number).observe($("app"), { attributes: true, attributeFilter: ["class"] });
  window.addEventListener("optiscan:opened", () => { if (asked.length) read(); });  // another strip, or this one cut into other frames
}
if (inDust) {  // it follows the page it is in
  const follow = () => {
    const now = kept(), next = now.strips || [];
    name = now.name || "";
    if (next.join("\n") !== asked.join("\n")) take(next); else if (asked.length) read();
  };
  page.addEventListener("optiscan:row", follow);
  window.addEventListener("pagehide", () => page.removeEventListener("optiscan:row", follow));
}
const start = kept();
if (start.strips?.length) { name = start.name || ""; take(start.strips); }
