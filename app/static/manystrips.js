// The frames of several strips in one row (?strips=a,b,c in the address of the page; without it this does nothing): the strips
// of a roll one after another, frame 1 to 42. The page still works on one strip at a time, the one of the frame chosen: every
// function of the windows is of that strip, as with one alone, and nothing here can send a correction to another. This
// draws the frames of the other strips before and after its own, in Edit and Cut (#filmstrip) and in Dust (whose page
// loads this too), and brings their strip in place when one is clicked, or when the arrow keys go past the last
// frame. Export takes the whole row from here (`places`). Which frame lies where: framelist.js. Local addition
// (Film-scanner, 2026-12-24), not upstream: docs/several-strips.md.
import { frameList, stripsAsked } from "./framelist.js";

const inDust = location.pathname.endsWith("dust.html"), page = inDust ? parent : window;
const asked = stripsAsked(page.location.search), $ = (id) => document.getElementById(id);
const ROW = "optiscan-row";  // sessionStorage: the strips asked for last
const stamp = {};  // strip -> the version of its small pictures: another one once it was edited
let list = frameList([]), box = $(inDust ? "cards" : "filmstrip");

const here = () => page.optiscanStrip.id;
const active = () => list.strips.some((s) => s.id === here());  // another strip is shown (one just scanned): the page is of that one alone
const own = (n) => (active() && list.of(here(), n)) || undefined;
const strips = () => list.strips.map((s) => s.id);

async function read() {
  const got = await fetch(`/api/frames?strips=${asked.map(encodeURIComponent).join(",")}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (got) list = frameList(got.strips);
}

// ---------- the frames of the other strips ----------
function picture(img, p, again = true) {
  img.onerror = async () => {  // the program let that strip go
    if (!again) return;
    await optiscanStrip.hold(p.strip);
    picture(img, p, false);
  };
  img.src = optiscanStrip.url(`/api/frame/${p.number}/thumb.jpg?v=${stamp[p.strip] ||= Date.now()}`, p.strip);
}
function mate(p, i, after) {
  const b = document.createElement("button"), strip = list.strips.find((s) => s.id === p.strip);
  b.className = "mate";
  b.style.order = after ? 1 : -1;
  Object.assign(b.dataset, { strip: p.strip, own: p.number, row: i + 1 });
  b.title = `Frame ${i + 1}: frame ${p.label} of the strip of ${strip.label}`;
  b.innerHTML = `<img alt=""><span>${i + 1}</span>`;
  if (opened.has(p.strip)) picture(b.firstChild, p);
  b.onclick = () => go(p);
  return b;
}
const opened = new Set();
function draw() {
  for (const old of document.querySelectorAll(".mate, .mate-gone")) old.remove();
  if (active()) {
    const first = list.row.findIndex((p) => p.strip === here());
    const at = list.strips.findIndex((s) => s.id === here());
    const before = [], after = [];
    list.strips.forEach((s, k) => {
      if (!s.missing || k === at) return;
      const gone = Object.assign(document.createElement("div"), { className: "mate-gone", textContent: `Strip ${s.label} is not there` });
      gone.style.order = k > at ? 1 : -1;
      (k > at ? after : before).push(gone);
    });
    list.row.forEach((p, i) => { if (p.strip !== here()) (i > first && first >= 0 ? after : before).push(mate(p, i, i > first && first >= 0)); });
    if (inDust) { $("mates-before").replaceChildren(...before); $("mates-after").replaceChildren(...after); document.querySelector(".fcard.on")?.scrollIntoView({ block: "nearest" }); }
    else box.append(...before, ...after);
  }
  number();
}
// The strip's own frames say their number in the row; which frame of the strip they are stays in what they carry (data-n).
function number() {
  if (inDust) return;  // its cards take it from `row`
  const scan = $("app").classList.contains("tab-scan");  // there the frames are those of the strip, as in the table of the scanner
  for (const card of document.querySelectorAll("#filmstrip .card, #strip-box .win")) {
    const span = card.querySelector("span"), n = own(card.dataset.n), old = span && (span.dataset.own ??= span.textContent);
    if (!span) continue;
    const text = n && !(scan && card.classList.contains("win")) ? String(n) : old;
    if (span.textContent !== text) span.textContent = text;
  }
}

// ---------- another strip in the place of this one ----------
async function go(p) {
  if (inDust) return page.optiscanMany.go(p);
  stamp[here()] = Date.now();  // it may have been edited
  $("strip-img").addEventListener("load", () => document.querySelector(".cut-box.on")?.scrollIntoView({ block: "center" }), { once: true });  // the cut table on the frame chosen
  return optiscanStrip.swap(p.strip, p.number);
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

if (asked.length) {
  window.optiscanMany = { row: own, beyond, go, places, strips, get ready() { return ready; } };
  if (inDust) {
    box.insertAdjacentHTML("beforebegin", '<div id="mates-before" class="mates"></div>');
    box.insertAdjacentHTML("afterend", '<div id="mates-after" class="mates"></div>');
    for (const id of ["repair-all", "ir-read-all"]) $(id).title += ". Of the strip of this frame only: the other strips by themselves";
  } else {
    new MutationObserver((changes) => { if (changes.some((c) => [...c.addedNodes, ...c.removedNodes].some((e) => e.classList?.contains("card") || e.classList?.contains("win")))) number(); })
      .observe($("app"), { childList: true, subtree: true });
    new MutationObserver(number).observe($("app"), { attributes: true, attributeFilter: ["class"] });
    window.addEventListener("optiscan:opened", () => read().then(draw));  // another strip, or this one cut into other frames
  }
}
const ready = !asked.length ? Promise.resolve() : (async () => {
  await read();
  draw();
  if (!inDust && sessionStorage.getItem(ROW) !== asked.join()) {  // these strips were only just asked for: their first frame. Not when a page is loaded anew that shows another strip by now
    sessionStorage.setItem(ROW, asked.join());
    if (list.length && !active() && !["scan", "rolls"].includes(sessionStorage.getItem("optiscan-tab") || "scan")) await go(list.at(1));
  }
  const unknown = list.strips.some((s) => !s.frames);
  for (const s of list.strips) {  // one after another: opening takes memory and the processor
    if (s.missing) continue;
    if (s.id !== here()) await optiscanStrip.hold(s.id);
    opened.add(s.id);
    for (const b of document.querySelectorAll(".mate")) if (b.dataset.strip === s.id && !b.firstChild.src) picture(b.firstChild, { strip: s.id, number: +b.dataset.own });
  }
  if (unknown) { await read(); draw(); }
})();
