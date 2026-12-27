// The next strip. In the Scan window, once a strip was out of the scanner: whether Preview begins a new one or goes on with the same, and the
// button that changes it (app/nextstrip.py). In the bar at the top: what the scanner does and what is next there, whichever window is
// shown (strip.js draws it). Nothing here moves the scanner. Local addition (Film-scanner, 2026-12-26), not upstream.
import { lastPart } from "./paths.js";
import { press } from "./scanner.js";

const $ = (id) => document.getElementById(id);
const make = (tag, props, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
let snap = null;

// ---------- Scan: a new strip, or the same again ----------
const says = make("span", { className: "note" }), other = make("button", {}), box = make("div", { className: "row", hidden: true }, says, other);
box.id = "next-strip";
box.setAttribute("role", "status");
$("sc-where").after(box);  // beside Preview, in the place of the line about the last pass
other.onclick = () => press("same-strip", { same: snap.next_strip !== "same" });
function choice() {
  const s = snap, same = s.next_strip === "same", shown = window.debug?.state.scan;
  // without a choice (the program was started anew) it is said all the same while a scan is shown: the next one does not add to it
  box.hidden = !(s.may_be_same || (s.next_strip === "new" && shown && shown.id === optiscanStrip.id && !shown.preview));
  const text = same ? "Next: the same strip" : "Next: a new strip", word = same ? "It is a new strip" : "Same strip again";
  if (says.textContent !== text) says.textContent = text;
  if (other.textContent !== word) {
    other.textContent = word;
    other.title = same ? "Another strip is in the holder after all: it becomes a strip of its own" : "The strip that was ejected goes in again: its frames scanned next take the place of the ones it has";
  }
  other.hidden = !s.may_be_same;
  other.disabled = s.busy === "scan";
}

// ---------- the bar at the top ----------
/** {text, name: of the button to Scan, state: "run", "done" or "", tip}, or null: nothing to say. `ready`: the scan this page has not shown yet. */
function line(tab, ready) {
  const s = snap, there = tab === "scan";
  if (!s || s.by_hand || !(s.connected || s.busy)) return null;
  const name = there ? "" : "Scan", goesOn = s.next_strip === "new" ? null : s.strip, in_ = (of) => window.optiscanInRoll?.(null, of);
  if (s.busy === "scan") {
    const at = in_(goesOn), n = s.pass?.frames_total;
    if (there && !at) return null;
    // how far it is, by the lines read: after a preview the last frame of the strip is scanned first, and its number would count down
    const k = n && Math.min(n, 1 + Math.floor((n * (s.pass.got || 0)) / (s.pass.total || Infinity)));
    const does = s.activity?.stage === "joining" ? "putting the frames together" : s.activity?.stage === "ejecting" || s.finishing && s.activity?.stage === "returning" ? "holder coming out"
      : !s.pass || s.pass.before ? "getting ready"  // the pass is still that of the job before
      : s.pass.dpi === 300 ? "preview" : n ? `frame ${k} of ${n}` : s.pass.got ? "scanning" : "getting ready";
    return { text: `Scanner: ${at ? `strip ${at.number}, ` : ""}${does}`, name, state: "run" };
  }
  const made = s.last_scan && lastPart(s.last_scan), preview = s.pass?.dpi === 300, at = made && !preview && window.optiscanInRoll?.(made);
  if (!at && !in_(goesOn)) return null;  // no roll: as before
  if (s.busy) return { text: `Scanner: ${{ eject: "ejecting", home: "holder going home" }[s.busy] || "getting ready"}`, name, state: "run" };
  if (s.error) return { text: `Scanner: ${s.error.text}`, name, state: "bad", tip: s.error.text };
  if (s.holder !== true) return at ? { text: `Strip ${at.number} is in ${at.shown ? "the roll" : at.roll}. Holder out`, name, state: "done" } : { text: "Scanner: holder out", name, state: "" };
  if (s.next_strip || !made) return { text: "Scanner: holder in. Next: Preview", name, state: "" };
  if (preview) return { text: `The preview of strip ${in_(goesOn).number} is ready. Next: Scan`, name: name && "Choose frames", state: "done" };
  if (at) return { text: `Strip ${at.number} is in ${at.shown ? "the roll" : at.roll}. Next: Eject`, name, state: "done" };
  return null;
}

optiscanStrip.scanner = { says: line, inside: (id) => !!snap && snap.next_strip === null && !!snap.last_scan && lastPart(snap.last_scan) === id };
const look = () => { if (snap) { choice(); optiscanStrip.paint(); } };
window.addEventListener("optiscan:snapshot", (e) => { snap = e.detail; look(); });
for (const e of ["optiscan:frame", "optiscan:strip", "optiscan:row"]) window.addEventListener(e, look);
