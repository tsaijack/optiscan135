// Which strip this page shows. The program holds several strips open (app/desk.py): one is edited, repaired and exported
// while the scanner makes the next. Every request says which strip it is about (`scan` in its address), so a save or a
// picture of one never becomes one of another, whatever was opened meanwhile. Two strips are told apart for the windows:
// the one being edited (Cut, Edit, Dust, Export) and the one in the scanner (Scan); going from one window to the other
// brings its strip. A line in the bar at the top says when the next strip is ready and offers the way to it: the page is
// never taken away from a strip being edited. Loaded before every other script, by index.html and by dust.html (whose
// strip is the one in its address). Local addition (Film-scanner, 2026-12-24), not upstream: docs/several-strips.md.
(() => {
  const NOTHING = "-";  // no strip, after New strip (desk.NOTHING)
  const KEY = { mine: "optiscan-strip", edit: "optiscan-strip-edit", before: "optiscan-strip-before", scanner: "optiscan-strip-scanner", ready: "optiscan-strip-ready", seen: "optiscan-strip-seen" };
  const read = (k) => { try { return JSON.parse(sessionStorage.getItem(KEY[k])); } catch { return null; } };
  const write = (k, v) => { try { v ? sessionStorage.setItem(KEY[k], JSON.stringify(v)) : sessionStorage.removeItem(KEY[k]); } catch { /* until the page is left */ } };
  const fixed = location.pathname.endsWith("dust.html"), named = new URLSearchParams(location.search).get("scan");
  let mine = fixed ? named && { id: named } : read("mine");  // {id, preview, label}, as the server names a strip (Scan.named)
  const real = (s) => !!s && s.id !== NOTHING;
  const scanned = (s) => real(s) && !s.preview;
  const tab = () => sessionStorage.getItem("optiscan-tab") || "scan";
  const about = (s) => ({ id: s.id, preview: !!s.preview, label: s.label });

  function url(u, on = mine?.id) {
    return !on || !u.startsWith("/api/") || /[?&]scan=/.test(u) ? u : `${u}${u.includes("?") ? "&" : "?"}scan=${encodeURIComponent(on)}`;
  }
  function pin(s) {
    if (fixed) return;
    mine = s && about(s);
    write("mine", mine);
    if (s && read("ready")?.id === s.id) { write("ready", null); if (!s.preview) write("scanner", null); }  // the one in the scanner is this one now
    settle();
  }
  // The strip shown in a window of the editing is the one being edited from then on; the one before is offered.
  function settle() {
    const was = read("edit");
    if (tab() !== "scan" && scanned(mine) && was?.id !== mine.id) { write("before", was); write("edit", mine); }
    paint();
  }

  // ---------- the requests ----------
  const plain = window.fetch.bind(window);
  const folder = (id) => (/[\\/]/.test(id) ? { path: id } : { name: id });
  const openIt = (id) => plain("/api/open", { method: "POST", body: JSON.stringify(folder(id)) });
  const opening = new Map();  // strips being opened again: one time for all the requests that found them closed
  function again(id) {  // the program was started anew, or let the strip go: it is read from its folder again
    if (!opening.has(id)) opening.set(id, openIt(id).then((r) => r.ok, () => false).finally(() => setTimeout(() => opening.delete(id), 1000)));
    return opening.get(id);
  }
  async function loaded(id) {
    for (let i = 0; i < 400; i++) {
      const s = await plain(url("/api/scan", id)).then((r) => r.json()).catch(() => ({}));
      if (s.ready || s.error) return;
      await new Promise((f) => setTimeout(f, 150));
    }
  }
  window.fetch = async (u, init) => {
    if (typeof u !== "string" || !u.startsWith("/api/")) return plain(u, init);
    const path = u.split("?")[0], method = init?.method || "GET", asked = mine?.id;
    let r = await plain(url(u), init);
    if (r.status === 409) {
      const closed = (await r.clone().json().catch(() => null))?.closed;
      if (closed && await again(closed)) {
        if (path !== "/api/scan") await loaded(closed);
        r = await plain(url(u, closed), init);
      } else if (closed && !fixed && method === "GET" && closed === asked) {  // its folder is gone: what the program has open instead
        const first = mine?.id === closed;
        if (first) pin(null);
        if (path === "/api/scan") r = await plain(u, init);
        else if (first) window.dispatchEvent(new CustomEvent("optiscan:opened", { detail: { frame: 1 } }));  // and all of it: no frame of that one in the place of one of this
      } else if (closed && method !== "GET") say("Not saved: that strip is not there any more");
    }
    if (!fixed && r.ok) await heard(path, method, r);
    return r;
  };
  async function heard(path, method, r) {
    const said = () => r.clone().json().catch(() => ({}));
    if (method === "POST" && (path === "/api/open" || path === "/api/open-folder")) {
      const s = await said();
      if (s.id) pin(s);
    } else if (path === "/api/scan" && method === "GET") {
      const s = await said();
      if (s.id && (!mine || (mine.id === s.id && mine.label !== s.label))) pin(s);
    } else if (method === "POST" && path === "/api/scanner/new-strip") {  // the strip scanned last can be edited while the next one is made
      if (scanned(mine) && read("edit")?.id !== mine.id) { write("before", read("edit")); write("edit", mine); }
      write("ready", null);
      pin({ id: NOTHING });
    } else if (method === "POST" && path === "/api/project/delete") {
      for (const k of ["edit", "before", "scanner", "ready"]) if (read(k)?.id === mine?.id) write(k, null);
      pin({ id: NOTHING });
    }
  }

  // ---------- from one strip to the other ----------
  // Everything changed on this page is with the server first; the page is then loaded anew with the other strip.
  async function saved() {
    const dust = document.getElementById("dust-tab")?.contentWindow;
    return (await window.optiscanSave?.()) !== false && (await dust?.optiscanSettled?.()) !== false;
  }
  async function settled() {  // a cut on its way ends first: what comes after it is of the strip it was made on
    while (window.optiscanCutting?.()) await new Promise((f) => setTimeout(f, 100));
    return saved();
  }
  // Another strip into the page without loading it anew, `frame` of it shown (manystrips.js, rolls.js). Asked again while one is on
  // its way (a click on a third frame), the one asked for last is the one shown. Its answer: true once the page has `id`; false when
  // that could not be, and `why` says it; null when another was asked for after it. `aside`: the strip shown now is the
  // next one, in the scanner: the Scan window brings it back.
  const UNSAVED = "Not saved yet: the program did not take the last change. Try again.";
  let last = null, bringing = null, going = false;
  let arriving = 0;  // 2: the strip is open and its frames are not in the page yet; 1: they are, and the Dust page is not there yet. Till then a click is asked of `swap`
  const arrived = () => { if (arriving === 1) arriving = 0; };  // tabs.js: Dust is shown, or left
  function swap(id, frame, aside = false) {
    if (going) return Promise.resolve(false);
    const mineOne = last = { id, frame, aside };
    bringing ??= bring().finally(() => { bringing = null; });
    return bringing.then((ok) => (last === mineOne ? ok : null));
  }
  async function bring() {
    const tell = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail }));
    let was = shown(), apart = false, to;  // apart: no correction is taken until the frames of a strip are there
    const no = (text) => { say(text); if (apart) tell("optiscan:opened", { frame: was }); return false; };
    try {
      do {
        to = last;
        if (!apart) {
          if (!(await settled())) return no(UNSAVED);
          if (to !== last) continue;
          tell("optiscan:opening");
          apart = true;
          await window.optiscanSave?.();  // one made while the last was sent
          if (to !== last) continue;
        }
        const r = await openIt(to.id), now = await r.json();
        if (to !== last) continue;  // open in the program and not shown
        if (!r.ok) return no(`Strip ${to.id}: ${now.error || "it could not be opened"}`);
        if (to.aside && mine && !scanned(mine)) write("scanner", mine);
        if ((to.aside || tab() !== "scan") && !now.preview) write("edit", about(now));  // of one roll: the one before is not offered
        pin(now);
        const come = (e) => {  // its first frame is shown: the Dust page is loaded for it
          if (e.detail?.saved) return;
          window.removeEventListener("optiscan:frame", come);
          if (to !== last) return;
          arriving = tab() === "dust" ? 1 : 0;
          if (arriving) document.querySelector('#tabs [data-tab="dust"]').click();
        };
        window.addEventListener("optiscan:frame", come);
        apart = false;
        arriving = 2;
        was = to.frame;
        tell("optiscan:opened", { frame: to.frame });
      } while (to !== last);
      return true;
    } catch { return no("The program does not answer."); }
  }
  const shown = () => +(document.querySelector("#filmstrip .card.on")?.dataset.n || 1);
  async function go(s, to) {
    if (going) return;
    going = true;
    try {
      await bringing;
      if (!(await saved())) { say(UNSAVED); return; }
      let now = s;
      if (real(s)) {
        const r = await openIt(s.id);
        now = await r.json();
        if (!r.ok) {
          for (const k of ["edit", "before", "scanner", "ready"]) if (read(k)?.id === s.id) write(k, null);
          say(`Strip ${s.label || s.id}: ${now.error || "it could not be opened"}`);
          return;
        }
        if (to === "dust") await loaded(s.id);  // the Dust page wants a strip that is ready
      }
      write("scanner", to !== "scan" && mine && !scanned(mine) ? mine : to === "scan" ? null : read("scanner"));
      sessionStorage.setItem("optiscan-tab", to);
      pin(now);
      location.reload();
    } catch { say("The program does not answer."); } finally { going = false; }
  }
  // A click on a window: true when it brings another strip, and the page is loaded anew for it.
  function turn(to, from) {
    if (to === from) return false;
    if (to === "scan") {
      const s = read("ready") || read("scanner");
      if (!s || s.id === mine?.id) return false;
      go(s, to);
      return true;
    }
    const s = read("edit");
    if (from !== "scan" || !s || scanned(mine) || s.id === mine?.id) return false;
    go(s, to);
    return true;
  }
  // The scanner has made `name`: true when the page stays with its strip and the line offers the new one.
  function made(name, preview) {
    write("seen", name);
    if (tab() === "scan" || !scanned(mine) || name === mine.id) return false;
    write("ready", { id: name, preview, label: "" });
    paint();
    return true;
  }

  // The first word of the scanner to a page just loaded: a pass that ended while it was being loaded is told of too.
  function missed(name, preview) {
    if (!name) return;
    if (read("seen") && read("seen") !== name) made(name, preview); else write("seen", name);
  }

  // ---------- the line in the bar ----------
  let line = null, words = "", why = "";  // why: the last of them, for a window that says it in a place of its own (rolls.js)
  function say(text) { why = words = text; paint(); setTimeout(() => { if (words === text) { words = ""; paint(); } }, 8000); }
  function paint() {
    if (fixed || !line) return;
    const to = tab(), ready = read("ready"), edit = read("edit"), before = read("before");
    let text = words, name = "", act = null, drop = null;
    if (!text && ready && to !== "scan") {
      [text, name] = ready.preview ? ["The preview of the next strip is ready", "Choose its frames"] : ["The new strip is ready", "Open it"];
      act = () => go(ready, "scan");
      drop = "ready";
    } else if (!text && to === "scan" && edit && edit.id !== mine?.id) {
      [text, name, act, drop] = [`Strip ${edit.label} is open too`, "Go on editing it", () => go(edit, "edit"), "edit"];
    } else if (!text && to !== "scan" && read("scanner") && scanned(mine)) {
      text = `Editing strip ${mine.label}. The next one is in Scan`;
    } else if (!text && to !== "scan" && before && before.id !== mine?.id) {
      [text, name, act, drop] = [`Strip ${before.label} is open too`, "Back to it", () => go(before, to), "before"];
    }
    line.hidden = !text;
    line.replaceChildren();
    if (!text) return;
    line.append(Object.assign(document.createElement("span"), { textContent: text }));
    if (act) line.append(Object.assign(document.createElement("button"), { textContent: name, onclick: act }));
    if (drop) line.append(Object.assign(document.createElement("button"), { textContent: "\u00d7", className: "drop", title: "Hide this. The strip stays in the Strips list", onclick: () => { write(drop, null); paint(); } }));
  }
  if (!fixed) document.addEventListener("DOMContentLoaded", () => {
    line = document.createElement("div");
    line.id = "strip-line";
    line.hidden = true;
    line.setAttribute("role", "status");
    document.getElementById("tabs").append(line);
    settle();
  });

  // A strip held open beside the one shown, and ready: its pictures can be asked for.
  async function hold(id) {
    const r = await plain("/api/open", { method: "POST", body: JSON.stringify({ ...folder(id), beside: true }) }).catch(() => null);
    if (r?.ok) await loaded(id);
    return !!r?.ok;
  }

  window.optiscanStrip = { swap, hold, url, turn, made, missed, settle, get id() { return mine?.id; }, get why() { return why; }, arrived, get busy() { return !!bringing || arriving > 0; }, get settling() { return bringing; } };
})();
