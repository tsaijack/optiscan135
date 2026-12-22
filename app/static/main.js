// The Edit window's entry point: the picture of the frame (renderer, textures, close view, navigator),
// its corrections and controls, the canvas gestures, the strip and the filmstrip. The other windows
// live in their own modules: scanner.js and scanview.js (Scan), cut.js (Cut table), export.js (Export).
import { createRenderer } from "./gl.js";
import { buildCurves, drawCurves } from "./curves.js";
import { createDetail } from "./detail.js";
import { count, noteOf, paint } from "./histogram.js";
import { pref, setPref } from "./prefs.js";
import { action } from "./settings.js";
import { clampPatch, clean, CURVES, curveTable, displayed, fullText, geometry, hitSector, isIdentity, modeText, mono, slide, normalizeCmy, panPatch, patchAtScale, PATCH_SIZE, RANGES, rangeDelta, scaleOf, sectorSettings, shownRect, sourceUv, zoomPatch } from "./ring.js";

const $ = (id) => document.getElementById(id);
const canvas = $("gl");
const STEPS = [2.5, 5, 10, 20];
const DETAIL = ["sharpen", "grain", "microcontrast"];
const ZOOMS = [0.25, 0.5, 1];  // the scale buttons: screen pixels for a pixel of the full-size frame
const state = { scan: null, frame: 1, settings: {}, mode: "colour", step: STEPS.includes(pref("step")) ? pref("step") : 10, cells: true, layout: pref("layout") === "ring" ? "ring" : "tiles", view: "whole", range: "all", dprev: "off", preview: "display", hover: -1, lod: -1, plain: false };
const textures = new Map(); // frame number -> {tex, promise}
let renderer, detailView, geom, redrawPending = false, saveTimer = 0, version = Date.now();
const dirty = new Set();
const known = {};  // frame number -> the turn the server last said: sent back with a save, so that a turn made there meanwhile stays (takeTurn)

const json = (url, init) => fetch(url, init).then((r) => r.json());
const cur = () => state.settings[state.frame];
// What the film is: "colour" (a colour negative), "bw" (a black and white negative: the pictures without colour, the
// colour corrections put away, kept but not applied) or "positive" (a slide, E6: the light the film lets through,
// nothing turned over; contrast and saturation counted from the film's own). The choice stays with the open scan (the
// server keeps it in scan.json) and is the one a new scan starts with.
const FILMS = ["colour", "bw", "positive"];
const filmOf = (v, old) => (FILMS.includes(v) ? v : old === true ? "bw" : "colour");
let film = filmOf(pref("film"), pref("bw"));
let bw = film === "bw";
const look = (s) => (bw ? mono(s) : film === "positive" ? slide(s) : s);
function showBw() {
  $("app").classList.toggle("bw", bw);
  $("app").classList.toggle("positive", film === "positive");
  document.querySelectorAll("#film button").forEach((b) => b.classList.toggle("on", b.dataset.v === film));
  if (!bw) return;
  state.mode = "tone";
  const which = $("curve-which");
  if (which.value !== "master") { which.value = "master"; which.dispatchEvent(new Event("change")); }
}
function setFilm(to) {
  if (to === film || !FILMS.includes(to)) return;
  film = to;
  bw = film === "bw";
  setPref("film", film);
  fetch("/api/film", { method: "POST", body: JSON.stringify({ film }) })
    .then((r) => { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
    .then((said) => { if (said.anew) location.reload(); })  // a positive has its own numbers: the server opens the scan anew
    .catch(() => { $("message").textContent = "The server did not take the kind of film"; });
  showBw();
  if (!state.scan?.ready) return;
  state.hover = -1;
  updateUi(); requestRedraw();
  if (detailView) detailView.request(0);
}
// Where the colours start: the film's own grey line or a fresh film's (Scan.set_own_line on the server). Local addition.
function showFilmLine() {
  $("film-line").hidden = film !== "colour" || !state.scan;
  document.querySelectorAll("#film-line button").forEach((b) => b.classList.toggle("on", !!state.scan && (b.dataset.own === "1") === (state.scan.own === true)));
}
document.querySelectorAll("#film-line button").forEach((b) => b.addEventListener("click", () => {
  if (!state.scan?.ready || (b.dataset.own === "1") === (state.scan.own === true)) return;
  fetch("/api/film-line", { method: "POST", body: JSON.stringify({ own: b.dataset.own === "1" }) })
    .then((r) => r.json()).then((said) => { if (said.error) $("message").textContent = said.error; else if (said.anew) location.reload(); })
    .catch(() => { $("message").textContent = "The server did not take the start of the colours"; });
}));
const frameInfo = () => state.scan.frames[state.frame - 1];
const sectors = () => state.scan.sectors[state.mode];

// ---------- drawing: only when something changed ----------
function requestRedraw() {
  if (redrawPending) return;
  redrawPending = true;
  requestAnimationFrame(() => { redrawPending = false; draw(); });
}

// The canvas output: 0 sRGB, 1 Display P3 (a wide-gamut buffer), 2 the sRGB burn shown in a P3 buffer ("proof").
function outputMode() {
  if (renderer.space !== "p3") return 0;
  return state.preview === "proof" ? 2 : 1;
}

// The curves go to the renderer when they change; true when any is not the diagonal.
let curvesKey = "";
function uploadCurves(s) {
  const key = JSON.stringify(s.curves);
  if (key !== curvesKey) {
    curvesKey = key;
    const data = new Float32Array(1024), tables = CURVES.map((c) => curveTable(s.curves[c]));  // master, red, green, blue
    for (let i = 0; i < 256; i++) data.set([tables[1][i], tables[2][i], tables[3][i], tables[0][i]], i * 4);
    renderer.setCurves(data);
  }
  return CURVES.some((c) => !isIdentity(s.curves[c]));
}

// The layout for the present state, in CSS pixels.
function layout() {
  const s = cur(), [dw, dh] = displayed(frameInfo(), s.rotation);
  // the stored patch may be looser than the frame allows: the page tightens it (the view never leaves the photo)
  const tight = (g) => { if (g.patch && g.patch.some((v, i) => v !== s.patch[i])) s.patch = g.patch; return g; };
  // Space: the plain look, the frame fitted into the working rectangle, no cells (not saved, state.cells and the view stay)
  if (state.plain) return geometry(canvas.clientWidth, canvas.clientHeight, dw, dh, false, sectors().length, s.patch, "whole");
  return tight(geometry(canvas.clientWidth, canvas.clientHeight, dw, dh, state.cells, sectors().length, s.patch, state.view, state.layout));
}

// Columns of the full-size frame as it is displayed (turned).
const fullWidth = () => frameInfo().full[cur().rotation % 180 ? 1 : 0];
const pixelRatio = () => canvas.width / canvas.clientWidth;
// The scale of the present view (1: 100 %); 0 when the whole frame is shown.
const scaleNow = () => (geom && geom.patch && state.view === "zoom" && !state.plain ? scaleOf(geom, geom.patch[2], fullWidth(), pixelRatio()) : 0);

// ---------- a close view: the shown part of the frame at full size ----------
// The reduced picture of the editor is a third of the frame; closer than that the page asks the server for the
// part on screen at full size (a little wider, so that a small drag needs no new one) and the shader reads it there.
const fine = { frame: 0, rect: null, tex: null, wanted: "", timer: 0, serial: 0 };
// The part of the source picture (the texture's own coordinates) a rectangle of the displayed frame covers.
function sourceRect([u0, v0, u1, v1]) {
  const rot = cur().rotation, [a, b] = sourceUv(rot, u0, v0), [c, d] = sourceUv(rot, u1, v1);
  return [Math.min(a, c), Math.min(b, d), Math.max(a, c), Math.max(b, d)];
}
// The full-size part for this draw, or null; asks for a new one when the view has left the one at hand.
function fineFor() {
  const [dw] = displayed(frameInfo(), cur().rotation);
  if (state.lod >= 0 || (geom.frame.w * pixelRatio()) / dw <= 1.05) return null;
  // the whole frame when all of it is on screen (a small frame, such as one of a preview pass, is enlarged even then)
  const whole = !geom.patch, need = whole ? [0, 0, 1, 1] : sourceRect(shownRect(geom)), have = fine.frame === state.frame && fine.tex ? fine.rect : null;
  const covered = have && need[0] >= have[0] - 1e-6 && need[1] >= have[1] - 1e-6 && need[2] <= have[2] + 1e-6 && need[3] <= have[3] + 1e-6;
  if (!covered) {
    const want = whole ? need : sourceRect(shownRect(geom, 1.6)), key = `${state.frame}:${want.map((v) => v.toFixed(4))}`;
    if (key !== fine.wanted) {
      fine.wanted = key;
      clearTimeout(fine.timer);
      const n = state.frame, mine = ++fine.serial;
      fine.timer = setTimeout(async () => {
        const r = await fetch(`/api/frame/${n}/density?crop=${want.join(",")}`);
        if (!r.ok || mine !== fine.serial) return;
        const w = +r.headers.get("X-Width"), h = +r.headers.get("X-Height"), rect = r.headers.get("X-Rect").split(",").map(Number);
        const u16 = new Uint16Array(await r.arrayBuffer());
        if (mine !== fine.serial) return;
        const data = new Float32Array(u16.length);
        for (let i = 0; i < u16.length; i++) data[i] = u16[i] / 65535;
        if (fine.tex) renderer.free(fine.tex);
        Object.assign(fine, { frame: n, rect, tex: renderer.makePlain(w, h, data) });
        requestRedraw();
      }, 120);
    }
  }
  return have ? { tex: fine.tex, rect: have } : null;
}

function draw() {
  if (!state.scan || !state.scan.ready) return;
  const entry = textures.get(state.frame);
  if (!entry || !entry.tex) return;
  const t0 = performance.now();
  const dpr = canvas.width / canvas.clientWidth;
  const s = look(cur()), info = frameInfo(), scan = state.scan;
  const [dw, dh] = displayed(info, s.rotation);
  geom = layout();
  const cmy = new Float32Array(27), br = new Float32Array(9), con = new Float32Array(9);
  const rd = new Float32Array(81);
  const put = (i, o) => {
    cmy.set(o.cmy, i * 3); br[i] = o.brightness; con[i] = o.contrast;
    RANGES.forEach((r, j) => rd.set(rangeDelta(o.ranges[r]), (i * 3 + j) * 3));
  };
  sectors().forEach((sec, k) => put(k, look(sectorSettings(cur(), sec, state.step, state.range))));
  put(8, s);
  const f = geom.frame, off = new Float32Array(16);
  // A chosen tile slides to the middle, a step over the board: the board starts moved so that the new middle stands
  // where the tile was, sets off and arrives gently, and the tiles round the chosen one are shaded on the way and
  // come up again as it arrives (gl.js lays the board again round itself, so the place it leaves is not empty).
  let shift = [0, 0], dim = 0;
  if (state.sliding && geom.tiles) {
    const t = Math.min(1, (t0 - state.sliding.at) / SLIDE), e = 1 - t * t * t * (t * (6 * t - 15) + 10);
    const u = Math.min(1, Math.max(0, (t - 0.5) / 0.5));
    shift = [state.sliding.from[0] * e * dpr, state.sliding.from[1] * e * dpr];
    dim = 1 - u * u * (3 - 2 * u);
    if (t < 1) requestRedraw(); else state.sliding = null;
  }
  // the dots of the corrections' colours travel with their tiles, shaded as they are
  const tags = $("cell-tags");
  tags.style.transform = shift[0] || shift[1] ? `translate(${shift[0] / dpr}px, ${shift[1] / dpr}px)` : "";
  tags.style.opacity = dim ? 1 - 0.7 * dim : "";
  geom.off.forEach((o, k) => off.set([o[0] * dpr, o[1] * dpr], k * 2));
  const [u0, v0] = sourceUv(s.rotation, 0, 0);
  const [ux, vx] = sourceUv(s.rotation, 1 / f.w, 0), [uy, vy] = sourceUv(s.rotation, 0, 1 / f.h);
  renderer.draw({
    tex: entry.tex, frame: { x: f.x * dpr, y: f.y * dpr, w: f.w * dpr, h: f.h * dpr },
    dx: [(ux - u0) / dpr, (vx - v0) / dpr], dy: [(uy - u0) / dpr, (vy - v0) / dpr],
    sq: [geom.sc[0] * dpr, geom.sc[1] * dpr, geom.hw * dpr, geom.hh * dpr], r0: geom.r0 * dpr, off, gap: geom.gap * dpr, n: geom.n,
    lod: state.lod, px: dpr, rot: s.rotation, cells: geom.cells, tiles: !!geom.tiles, tile: [(geom.tw || 0) / 2 * dpr, (geom.th || 0) / 2 * dpr], slide: shift, dim, fine: fineFor(),
    area: [geom.ahw * dpr, geom.ahh * dpr], period: [(2 * geom.hw + geom.gap) * dpr, (2 * geom.hh + geom.gap) * dpr],
    hover: state.hover, cmy, br, con, rd, curved: uploadCurves(s),
    out: outputMode(), toP3: new Float32Array(scan.colour.to_p3.flat()), lumaS: scan.colour.luma_srgb, lumaP3: scan.colour.luma_p3, sat: s.saturation, exposure: scan.strip.exposure, black: info.black, white: info.white,
    pivot: info.pivot, range: scan.strip.range, purity: scan.strip.purity,
  });
  const scale = scaleNow();
  document.querySelectorAll("#zoom button").forEach((b) => b.classList.toggle("on", b.dataset.z === "fit" ? state.view === "whole" : Math.abs(scale / +b.dataset.z - 1) < 0.01));
  $("zoom-now").textContent = scale ? `${Math.round(scale * 100)} %` : "";
  updateStatus();
  updateGuides(s);
  if (detailView) detailView.layout();
  state.lastDraw = performance.now() - t0;
  histogramSoon();
}

// The histogram of the picture in the middle as the canvas shows it (not of the cells round it); read back a moment
// after the last draw, so that dragging a slider does not wait for it.
let histogramTimer = 0;
function histogramSoon() {
  clearTimeout(histogramTimer);
  histogramTimer = setTimeout(histogram, 120);
}
function histogram() {
  if (!geom || !canvas.width) return;
  const dpr = canvas.width / canvas.clientWidth, f = geom.frame;
  const hw = geom.cells ? (geom.tiles ? geom.tw / 2 : geom.hw) : Infinity, hh = geom.cells ? (geom.tiles ? geom.th / 2 : geom.hh) : Infinity;
  const x0 = Math.max(f.x, geom.sc[0] - hw, 0), x1 = Math.min(f.x + f.w, geom.sc[0] + hw, canvas.clientWidth);
  const y0 = Math.max(f.y, geom.sc[1] - hh, 0), y1 = Math.min(f.y + f.h, geom.sc[1] + hh, canvas.clientHeight);
  const x = Math.ceil(x0 * dpr) + 1, y = Math.ceil(y0 * dpr) + 1, w = Math.floor(x1 * dpr) - x - 1, h = Math.floor(y1 * dpr) - y - 1;
  if (w < 8 || h < 8) return;
  const bins = count(renderer.readRect(x, y, w, h), Math.max(1, Math.floor(w * h / 400000)) | 1);  // an odd step: no column pattern
  paint($("histogram"), bins);
  $("histogram-note").textContent = noteOf(bins);
}

function resize() {
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (!w || !h) return;  // the Edit window is hidden: nothing to draw, and its size is asked again when it is shown
  if (canvas.width === w && canvas.height === h) return;  // setting the size clears the canvas: only when it changed
  canvas.width = w;
  canvas.height = h;
  requestRedraw();
}

// ---------- status line: the correction of the frame, and what a click would do ----------
function updateStatus() {
  const s = cur();
  let text = bw ? `black and white · brightness ${Math.round(s.brightness)} · contrast ×${s.contrast.toFixed(2)}` : fullText(s);
  if (state.cells && !state.plain && state.hover >= 0) {
    const sec = sectors()[state.hover];
    const where = state.range === "all" ? "" : ` in ${state.range}`;
    text = `→ ${sec.name}${where}: ${modeText(s, state.mode, state.range)} → ${modeText(sectorSettings(s, sec, state.step, state.range), state.mode, state.range)}`;
  }
  text += ` · ${renderer.space === "p3" ? "display P3" : "sRGB"}${state.preview === "proof" ? ", sRGB proof" : ""}${state.plain ? " · Space: back to corrections" : ""}`;
  if ($("status").textContent !== text) $("status").textContent = text;
}

// ---------- textures: the density with a mip chain, the last few frames kept ----------
function loadFrame(n) {
  let entry = textures.get(n);
  if (entry) { textures.delete(n); textures.set(n, entry); return entry.promise; }
  entry = { tex: null, whole: null };
  const level = (l) =>
    fetch(`/api/frame/${n}/density?level=${l}`).catch(() => { throw new Error(`Frame ${n}: the server did not answer`); }).then(async (r) => {
      if (!r.ok) throw new Error(`Frame ${n}: the server answered ${r.status}`);
      const w = +r.headers.get("X-Width"), h = +r.headers.get("X-Height");
      const u16 = new Uint16Array(await r.arrayBuffer());
      const data = new Float32Array(u16.length);
      for (let i = 0; i < u16.length; i++) data[i] = u16[i] / 65535;
      return { w, h, data };
    });
  // The two small levels first, a sixteenth of the bytes: the frame is on the screen with them at once (a little soft
  // where it is shown large). `whole`: the two large ones have come too, and the texture of all four has taken the
  // small one's place; the picture is then the same as when the four were waited for.
  entry.promise = Promise.all([2, 3].map(level)).then((small) => {
    entry.tex = renderer.makeTexture(small);
    entry.whole = Promise.all([0, 1].map(level)).then((large) => {
      if (textures.get(n) !== entry) return;  // dropped meanwhile, and its small texture freed there
      const before = entry.tex;
      entry.tex = renderer.makeTexture([...large, ...small]);
      renderer.free(before);
      if (state.frame === n) requestRedraw();
    });
    entry.whole.catch(() => {  // the small picture must not stay as if it were the frame: tried again next time
      if (textures.get(n) !== entry) return;
      textures.delete(n);
      renderer.free(entry.tex);
      entry.tex = null;
    });
    return entry;
  });
  entry.promise.catch(() => { if (textures.get(n) === entry) textures.delete(n); });  // a failed load is tried again next time
  textures.set(n, entry);
  while (textures.size > 4) {
    const [old, e] = textures.entries().next().value;
    if (old === state.frame) break;
    textures.delete(old);
    if (e.tex) renderer.free(e.tex);
  }
  return entry.promise;
}

async function show(n) {
  n = Math.min(state.scan.frames.length, Math.max(1, n));
  state.frame = n;
  undo = null;
  $("message").textContent = textures.get(n)?.tex ? "" : "Loading frame…";
  updateUi();
  window.dispatchEvent(new CustomEvent("optiscan:frame", { detail: { frame: n } }));
  const entry = await loadFrame(n);
  if (state.frame !== n) return;
  $("message").textContent = "";
  requestRedraw();
  detailView.request(0);
  await entry.whole;  // the neighbours only after all of this frame: their bytes do not hold up the one on the screen
  if (state.frame !== n) return;
  for (const m of [n + 1, n - 1]) if (m >= 1 && m <= state.scan.frames.length) loadFrame(m);
}

// ---------- settings, saved by themselves ----------
// One step back for Reset frame and Copy to all frames: the settings of every frame as they were. Any other change, or
// another frame, ends it.
let undo = null;
function undoLast() {
  const { before } = undo;
  for (const n of Object.keys(before).map(Number)) if (JSON.stringify(before[n]) !== JSON.stringify(state.settings[n])) { state.settings[n] = before[n]; dirty.add(n); }
  changed(true);  // saves them and draws the frame the same way as any edit
  undo = null;
  updateUi();
}
function changed(flush = false) {
  undo = null;
  state.settings[state.frame] = clean(cur());
  dirty.add(state.frame);
  $("saved").textContent = "Saving…";
  clearTimeout(saveTimer);
  saveTimer = setTimeout(save, flush ? 0 : 400);
  updateUi();
  requestRedraw();
  detailView.request();
}

// `dirty` is emptied as soon as a save is sent: `saving` is what is still on its way to the server.
let saving = Promise.resolve();
function save() {
  const sent = send();
  saving = Promise.allSettled([saving, sent]);
  return sent;
}

async function send() {
  const todo = [...dirty];
  dirty.clear();
  try {
    await Promise.all(todo.map(async (n) => {
      const turn = state.settings[n].rotation, was = known[n];
      const r = await fetch(`/api/frame/${n}/settings${was == null ? "" : `?was=${was}`}`, { method: "PUT", body: JSON.stringify(state.settings[n]) });
      if (!r.ok) throw new Error(String(r.status));
      const kept = (await r.json()).rotation;  // not the turn sent: the server had turned the frame, and the page had not heard
      if (kept == null) return;
      if (kept !== turn && state.settings[n]?.rotation === turn) {
        state.settings[n].rotation = kept;
        if (n === state.frame) { updateUi(); requestRedraw(); }
      }
      known[n] = kept;
    }));
  } catch {
    for (const n of todo) dirty.add(n);
    $("saved").textContent = "Not saved";
    return;
  }
  if (!dirty.size) $("saved").textContent = "Saved";
  version = Date.now();
  for (const n of todo) {
    refreshThumb(n);
    window.dispatchEvent(new CustomEvent("optiscan:frame", { detail: { frame: n } }));
  }
}

function refreshThumb(n) {
  const src = `/api/frame/${n}/thumb.jpg?v=${version}`;
  const card = document.querySelector(`.card[data-n="${n}"] img`);
  if (card) card.src = src;
  if (n === state.frame) $("nav-img").src = src;
}

// ---------- controls ----------
function updateUi() {
  const s = cur();
  showFilmLine();
  for (const [id, kind, off, now, tip] of [["reset", "reset", "Reset frame", "Undo reset", ["Reset every correction of this frame", "Put back the corrections this frame had before the reset"]], ["copy", "copy", "Copy to all frames", "Undo copy", ["Copy the corrections of this frame to all frames", "Put back the corrections every frame had before the copy"]]]) {
    const on = undo?.kind === kind;
    $(id).setAttribute("aria-label", on ? now : off);  // the button shows an icon only: its name is read from here and the title
    $(id).title = tip[on ? 1 : 0];
    $(id).style.boxShadow = on ? "inset 0 -2px 0 var(--accent)" : "";  // lit while the next click takes the step back
  }
  $("frame-title").textContent = `Frame ${label(state.frame)}`;
  for (const k of ["brightness", "contrast", "saturation", ...DETAIL]) {
    $(k).value = s[k];
    $(k).nextElementSibling.textContent = k === "brightness" ? String(Math.round(s[k])) : DETAIL.includes(k) ? String(Math.round(s[k])) : s[k].toFixed(2);
  }
  document.querySelectorAll("#dprev button").forEach((b) => b.classList.toggle("on", b.dataset.v === state.dprev));
  $("preview").classList.toggle("on", state.preview === "proof");
  document.querySelectorAll("#pack .f b").forEach((b, i) => { b.textContent = `${["Cyan", "Magenta", "Yellow"][i]} ${+s.cmy[i].toFixed(2)}`; });
  document.querySelectorAll("#step button").forEach((b) => b.classList.toggle("on", +b.dataset.v === state.step));
  document.querySelectorAll("#mode button").forEach((b) => b.classList.toggle("on", b.dataset.v === state.mode));
  $("cells").classList.toggle("on", state.cells);
  document.querySelectorAll("#layout button").forEach((b) => b.classList.toggle("on", state.cells && b.dataset.v === state.layout));
  document.querySelectorAll("#range button").forEach((b) => b.classList.toggle("on", b.dataset.v === state.range));
  drawCurves();
  document.querySelectorAll(".win, .card").forEach((el) => el.classList.toggle("on", +el.dataset.n === state.frame));
  document.querySelector(`.card[data-n="${state.frame}"]`)?.scrollIntoView({ block: "nearest", inline: "nearest" });
  updateNavigator();
}

function buildControls() {
  document.querySelectorAll("#dprev button").forEach((b) => (b.onclick = () => { state.dprev = b.dataset.v; updateUi(); requestRedraw(); detailView.request(0); }));
  $("preview").onclick = () => { state.preview = state.preview === "proof" ? "display" : "proof"; updateUi(); requestRedraw(); };
  for (const k of ["brightness", "contrast", "saturation", ...DETAIL]) {
    $(k).addEventListener("input", () => { cur()[k] = +$(k).value; changed(); });
    $(k).addEventListener("change", () => $(k).blur());
    // anywhere on the row: the name, the slider, the number; the clicks before it have moved the slider already
    $(k).parentElement.addEventListener("dblclick", () => { cur()[k] = clean({})[k]; changed(); });
  }
  const pack = $("pack");
  [0, 1, 2].forEach((i) => {
    const f = document.createElement("span");
    f.className = "f";
    const name = ["cyan", "magenta", "yellow"][i];
    f.innerHTML = `<button title="Less ${name}, by the step">−</button><b title="${name[0].toUpperCase() + name.slice(1)} of the frame"></b><button title="More ${name}, by the step">+</button>`;
    const bump = (d) => { const s = cur(); s.cmy[i] += d * state.step; s.cmy = normalizeCmy(s.cmy); changed(); };
    f.children[0].onclick = () => bump(-1);
    f.children[2].onclick = () => bump(1);
    pack.append(f);
  });
  for (const v of STEPS) {
    const b = document.createElement("button");
    b.textContent = v; b.dataset.v = v; b.dataset.act = `step-${v}`;
    b.title = `Step ${v}; hold its key to use it only while held`;
    b.onclick = () => { state.step = v; updateUi(); requestRedraw(); };
    $("step").append(b);
  }
  document.querySelectorAll("#film button").forEach((b) => (b.onclick = () => setFilm(b.dataset.v)));
  document.querySelectorAll("#mode button").forEach((b) => (b.onclick = () => { if (bw) return; state.mode = b.dataset.v; state.hover = -1; updateUi(); requestRedraw(); }));
  document.querySelectorAll("#range button").forEach((b) => (b.onclick = () => { state.range = b.dataset.v; updateUi(); requestRedraw(); }));
  $("reset-ranges").onclick = () => { cur().ranges = clean({}).ranges; changed(true); };
  buildCurves({ cur, changed });
  document.querySelectorAll("#layout button").forEach((b) => (b.onclick = () => {
    state.layout = b.dataset.v; state.cells = true; state.hover = -1;
    setPref("layout", state.layout);
    updateUi(); requestRedraw();
  }));
  $("zoom").insertAdjacentHTML("beforeend", ZOOMS.map((z) => `<button data-z="${z}" data-act="zoom-${z * 100}" title="${z === 1 ? "One pixel of the frame on one pixel of the screen" : `${z * 100} % of the full size`}">${z * 100} %</button>`).join(""));
  document.querySelectorAll("#zoom button").forEach((b) => (b.onclick = () => (b.dataset.z === "fit" ? setView("whole") : setScale(+b.dataset.z))));
  $("cells").onclick = () => { state.cells = !state.cells; state.hover = -1; updateUi(); requestRedraw(); };
  $("rot-left").onclick = () => { cur().rotation = (cur().rotation + 270) % 360; changed(true); };
  $("rot-right").onclick = () => { cur().rotation = (cur().rotation + 90) % 360; changed(true); };
  $("reset").onclick = () => {
    if (undo?.kind === "reset") { undoLast(); return; }
    const before = structuredClone(state.settings);
    state.settings[state.frame] = clean({ patch: cur().patch });
    changed(true);
    undo = { kind: "reset", before, frame: state.frame };
    updateUi();
  };
  $("copy").onclick = () => {
    if (undo?.kind === "copy") { undoLast(); return; }
    const before = structuredClone(state.settings);
    for (let n = 1; n <= state.scan.frames.length; n++) {
      if (n === state.frame) continue;
      state.settings[n] = clean({ ...cur(), patch: state.settings[n].patch, rotation: state.settings[n].rotation });
      dirty.add(n);
    }
    changed(true);
    undo = { kind: "copy", before, frame: state.frame };
    updateUi();
  };
  buildCanvasInput();
  buildKeys();
  window.addEventListener("blur", () => { held = null; });
  window.addEventListener("resize", () => { resize(); updateNavigator(); detailView.request(); });
}

// The keys, each an action the settings window lists and the person can move to another key or switch off.
// The step keys: a short press sets the step; a key held down sets it only while it is held (for a look at a
// finer or a coarser step, or a click or two with it) and the step from before comes back.
const SLIDE = 420;  // ms a chosen tile takes to reach the middle
const calm = window.matchMedia?.("(prefers-reduced-motion: reduce)");
const HOLD = 350;  // ms: longer than this is holding
let held = null;   // {step, before, at}
function stepKey(step, down) {
  if (down) {
    held = { step, before: held ? held.before : state.step, at: performance.now() };
    state.step = step;
  } else {
    if (!held || held.step !== step) return;
    if (performance.now() - held.at > HOLD) state.step = held.before;
    held = null;
  }
  updateUi();
  requestRedraw();
}
function buildKeys() {
  const click = (selector) => () => document.querySelector(selector)?.click();
  const other = (id, now) => () => [...document.querySelectorAll(`#${id} button`)].find((b) => b.dataset.v !== String(now()))?.click();
  action("frame-next", "Next frame", "ArrowRight", () => show(state.frame + 1), { repeat: true });
  action("frame-prev", "Previous frame", "ArrowLeft", () => show(state.frame - 1), { repeat: true });
  STEPS.forEach((v, i) => action(`step-${v}`, `Step ${v} (held: only while held)`, `Digit${i + 1}`, () => stepKey(v, true), { up: () => stepKey(v, false) }));
  action("plain", "Plain look, no cells", "Space", () => setPlain(!state.plain));
  action("fit", "Whole frame", "Digit0", () => setView("whole"));
  ZOOMS.forEach((z) => action(`zoom-${z * 100}`, `Zoom ${z * 100} %`, z === 1 ? "KeyZ" : "", () => setScale(z)));
  action("cells", "Cells on or off", "KeyC", click("#cells"));
  action("layout", "Tiles or ring", "KeyT", other("layout", () => state.layout));
  action("bw", "Black and white film on or off", "", () => setFilm(bw ? "colour" : "bw"));
  action("mode", "Colour or tone steps", "KeyM", other("mode", () => state.mode));
  for (const r of RANGES) action(`range-${r}`, `Range: ${r}`, "", click(`#range button[data-v="${r}"]`));
  action("range-all", "Range: all", "", click('#range button[data-v="all"]'));
  action("rotate-left", "Rotate left", "BracketLeft", click("#rot-left"));
  action("rotate-right", "Rotate right", "BracketRight", click("#rot-right"));
  action("reset", "Reset frame", "", click("#reset"));
  action("export", "Export this frame", "", () => window.optiscanExport?.([state.frame]));
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && state.plain && !document.querySelector("dialog[open]")) setPlain(false); });
}

// ---------- which way a correction lies: a dot of its colour on every cell, the wheel of the colours ----------
const LETTER = { "1,0,0": "R", "-1,0,0": "C", "0,1,0": "G", "0,-1,0": "M", "0,0,1": "B", "0,0,-1": "Y" };
const WHEEL_FULL = 60;  // CC of correction that puts the dot on the rim of the wheel
let guidesFor = "";
function updateGuides(s) {
  const tags = $("cell-tags"), wheel = $("compass"), secs = sectors(), colour = state.mode === "colour" && !bw;
  const shown = geom.cells && state.dprev === "off";
  tags.hidden = !(shown && geom.tiles);
  wheel.style.display = shown && colour ? "" : "none";
  if (!shown) return;
  const hue = (sec) => (colour ? `hsl(${sec.angle} 85% 55%)` : `hsl(0 0% ${50 + 30 * sec.brightness}%)`);
  const key = [state.mode, bw, geom.tiles, geom.tw, geom.th, geom.sc, geom.off].join();
  if (key !== guidesFor) {
    guidesFor = key;
    if (geom.tiles) {
      const dot = (o, fill) => {
        const el = document.createElement("i");
        Object.assign(el.style, { background: fill, left: `${geom.sc[0] + o[0] - geom.tw / 2 + 7}px`, top: `${geom.sc[1] + o[1] - geom.th / 2 + 7}px` });
        return el;
      };
      tags.replaceChildren(...secs.map((sec, k) => dot(geom.off[k], hue(sec))));
    }
    if (colour) {
      const at = (deg, r) => [r * Math.cos((deg * Math.PI) / 180), -r * Math.sin((deg * Math.PI) / 180)].map((v) => v.toFixed(1));
      const half = 180 / secs.length;
      wheel.innerHTML = wheel.querySelector("title").outerHTML + secs.map((sec) => {
        const a = sec.angle - half, b = sec.angle + half;
        return `<path fill="${hue(sec)}" d="M${at(a, 16)} L${at(a, 46)} A46 46 0 0 0 ${at(b, 46)} L${at(b, 16)} A16 16 0 0 1 ${at(a, 16)} Z"/><text x="${at(sec.angle, 58)[0]}" y="${at(sec.angle, 58)[1]}">${LETTER[sec.cmy.join()] || ""}</text>`;
      }).join("") + `<circle class="mid" r="14"/><circle class="at" r="4"/>`;
    }
  }
  if (!colour) return;
  wheel.querySelectorAll("path").forEach((p, k) => p.classList.toggle("on", k === state.hover));
  // the correction of the frame as a place on the wheel: each sector pulls its own way by its share of the cmy
  let x = 0, y = 0;
  for (const sec of secs) {
    const d = sec.cmy.reduce((sum, v, i) => sum + Math.max(0, v * s.cmy[i]), 0), a = (sec.angle * Math.PI) / 180;
    x += d * Math.cos(a); y -= d * Math.sin(a);
  }
  const far = Math.hypot(x, y), k = far > WHEEL_FULL ? 46 / far : 46 / WHEEL_FULL;
  const dot = wheel.querySelector(".at");
  dot.setAttribute("cx", (x * k).toFixed(1)); dot.setAttribute("cy", (y * k).toFixed(1));
}

// ---------- navigator: the frame small, with the test patch ----------
function updateNavigator() {
  if (!state.scan || !state.scan.ready) return;
  const s = cur();
  const [dw, dh] = displayed(frameInfo(), s.rotation);
  // the longer side of the frame is `most` pixels: the navigator stays in its corner
  const most = Math.max(110, Math.min(180, canvas.clientWidth * 0.17));
  const nw = (most * dw) / Math.max(dw, dh), nh = (most * dh) / Math.max(dw, dh);
  Object.assign($("navigator").style, { width: `${nw}px`, height: `${nh}px` });
  // the marker is the place the view shows, in navigator pixels. Zoom with cells: the circle, `size` of the
  // frame width across its diameter. Zoom, cells off: the rectangle at that scale. 100 %: the rectangle of
  // full-size pixels, as the detail preview shows it (turned: the frame's sides swap).
  let [cx, cy, size] = s.patch;
  const turned = s.rotation % 180, [fcols, frows] = frameInfo().full;
  let mw = 0, mh = 0, round = false;
  const show = state.plain || state.dprev === "fit" ? false : state.dprev === "100" || state.view === "zoom";
  if (show && geom) {
    if (state.dprev === "100") {
      const c = detailView.crop();
      mw = (c.w / (turned ? frows : fcols)) * nw; mh = (c.h / (turned ? fcols : frows)) * nh;
      cx = c.cx; cy = c.cy;
    } else if (geom.tiles) {
      mw = size * nw; mh = mw * geom.th / geom.tw;
    } else {
      mw = (size * 2 * geom.hw / geom.ref) * nw; mh = (size * 2 * geom.hh / geom.ref) * nw;
    }
  }
  Object.assign($("nav-patch").style, { display: show ? "" : "none", left: `${cx * nw - mw / 2}px`, top: `${cy * nh - mh / 2}px`, width: `${mw}px`, height: `${mh}px`, borderRadius: round ? "50%" : "" });
  const src = `/api/frame/${state.frame}/thumb.jpg?v=${version}`;
  if (!$("nav-img").src.endsWith(src)) $("nav-img").src = src;
}

function buildNavigator() {
  const nav = $("navigator");
  const move = (e) => {
    const r = nav.getBoundingClientRect(), s = cur();
    s.patch = clampPatch(geom, [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, s.patch[2]]);
    changed();
  };
  nav.addEventListener("pointerdown", (e) => { nav.setPointerCapture(e.pointerId); ensureZoom(); move(e); });
  nav.addEventListener("pointermove", (e) => { if (nav.hasPointerCapture(e.pointerId)) move(e); });
  nav.addEventListener("dblclick", () => setView("whole"));  // back to the whole frame with the mouse alone
  nav.addEventListener("wheel", (e) => {
    e.preventDefault();
    ensureZoom();
    const s = cur(), size = s.patch[2] * Math.exp(-e.deltaY * 0.002);
    s.patch = clampPatch(geom, [s.patch[0], s.patch[1], Math.min(PATCH_SIZE[1], Math.max(PATCH_SIZE[0], size))]);
    changed();
  }, { passive: false });
}

// Space: a plain look at the photo; back to exactly the previous state (the view, the cells, the patch are untouched)
function setPlain(on) {
  state.plain = on;
  state.hover = -1;
  canvas.style.cursor = "";
  updateUi();
  requestRedraw();
  detailView.request(0);
}

// Whole: the frame fitted into the working rectangle. Zoom: the patch. Moving the patch or its size goes to Zoom.
function setView(v) {
  state.view = v;
  updateUi();
  requestRedraw();
}
// The zoom view at a scale (1: 100 %), round the place of the patch.
function setScale(scale) {
  ensureZoom();
  geom = layout();  // the layout may have changed since the last draw
  cur().patch = patchAtScale(geom, cur().patch, fullWidth(), pixelRatio(), scale);
  changed();
}
function ensureZoom() {
  if (state.view === "zoom") return;
  state.view = "zoom";
  updateUi();
  geom = layout();
}

// ---------- the canvas: hover, click on a cell, drag to pan, wheel and pinch to zoom ----------
function buildCanvasInput() {
  let down = null;  // {id, x, y, lx, ly, moved}
  const hover = (x, y) => {
    const k = state.cells && geom ? hitSector(geom, x, y) : -1;
    if (k !== state.hover) { state.hover = k; canvas.style.cursor = k >= 0 ? "pointer" : ""; requestRedraw(); }
  };
  canvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !geom || state.plain) return;
    canvas.setPointerCapture(e.pointerId);
    down = { id: e.pointerId, x: e.offsetX, y: e.offsetY, lx: e.offsetX, ly: e.offsetY, moved: false };
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!geom || state.plain) return;
    if (!down) { hover(e.offsetX, e.offsetY); return; }
    if (!down.moved && Math.hypot(e.offsetX - down.x, e.offsetY - down.y) < 4) return;
    down.moved = true;
    canvas.style.cursor = "grabbing";
    ensureZoom();
    const s = cur();
    s.patch = panPatch(geom, s.patch, e.offsetX - down.lx, e.offsetY - down.ly);
    down.lx = e.offsetX; down.ly = e.offsetY;
    changed();
    draw();
  });
  canvas.addEventListener("pointerup", (e) => {
    if (!down || e.pointerId !== down.id) return;
    const moved = down.moved;
    down = null;
    canvas.style.cursor = "";
    hover(e.offsetX, e.offsetY);
    if (moved || !geom || !state.cells) return;
    const k = hitSector(geom, e.offsetX, e.offsetY);
    if (k < 0) return;
    state.sliding = geom.tiles && !calm?.matches ? { from: geom.off[k].slice(), at: performance.now() } : null;
    state.settings[state.frame] = sectorSettings(cur(), sectors()[k], state.step, state.range);
    changed();
  });
  canvas.addEventListener("pointercancel", () => { down = null; });
  canvas.addEventListener("pointerleave", () => { if (!down) hover(-1, -1); });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    if (!geom || state.plain) return;
    const [dw, dh] = displayed(frameInfo(), cur().rotation);
    const dy = e.deltaY * (e.deltaMode === 1 ? 16 : 1);
    const factor = Math.exp(dy * (e.ctrlKey ? -0.01 : -0.002));  // the pinch of a trackpad comes as ctrl + wheel
    ensureZoom();
    cur().patch = zoomPatch(geom, cur().patch, dw, dh, e.offsetX, e.offsetY, factor);
    changed();
    draw();
  }, { passive: false });
  // a double click outside the wedges (those would have been clicked twice) shows the whole frame
  canvas.addEventListener("dblclick", (e) => {
    if (geom && !state.plain && (!state.cells || hitSector(geom, e.offsetX, e.offsetY) < 0)) setView("whole");
  });
}

// ---------- strip and filmstrip ----------
// The number on the film of frame n of the scan (its window): a scan of frames 2, 3 and 5 shows 2, 3, 5, not 1, 2, 3.
const label = (n) => state.scan?.frames?.find((f) => f.number === +n)?.label ?? n;
window.optiscanLabel = label;
// `from`: the frames before this one have their cards (a scan still being opened gives its frames one after another).
// The picture of the strip and the boxes on it come when the scan is whole: the strip is made of all its frames.
function buildStrips(from = 0) {
  const { width, height } = state.scan.strip;
  for (const old of document.querySelectorAll(from ? "#strip-box .win" : "#strip-box .win, #filmstrip .card")) old.remove();
  if (!state.scan.partial) $("strip-img").src = `/api/strip.jpg?v=${version}`;  // tabs.js picks the picture of the window shown; v: another scan is another picture
  for (const f of state.scan.partial ? [] : state.scan.frames) {
    const w = f.window, el = document.createElement("div");
    el.className = "win"; el.dataset.n = f.number; el.dataset.label = f.label ?? f.number; el.title = `Frame ${f.label ?? f.number}`;
    Object.assign(el.style, { left: `${(w.x / width) * 100}%`, top: `${(w.y / height) * 100}%`, width: `${(w.w / width) * 100}%`, height: `${(w.h / height) * 100}%` });
    el.innerHTML = `<span>${f.label ?? f.number}</span>`;
    el.onclick = () => show(f.number);
    $("strip-box").append(el);
  }
  for (const f of state.scan.frames.slice(from)) {
    const card = document.createElement("div");
    card.className = "card"; card.dataset.n = f.number; card.title = `Frame ${f.label ?? f.number}`;
    card.innerHTML = `<img alt="" src="/api/frame/${f.number}/thumb.jpg?v=${version}"><span>${f.label ?? f.number}</span>`;
    card.onclick = () => show(f.number);
    $("filmstrip").append(card);
  }
}

// ---------- start ----------
async function start() {
  buildControls();
  buildNavigator();
  renderer = createRenderer(canvas);
  detailView = createDetail({ state, cur, geom: () => geom, canvas, frameInfo, changed });
  resize();
  await openScan();
}

// The scan the server has open, into the page: at the start, and again when the scanner has made another one while
// the Scan window shows (scanner.js, "optiscan:opened"): the pass stays on the screen and the new scan takes its
// place, where loading the whole page anew made everything vanish and come back.
async function openScan() {
  undo = null;  // what was kept belongs to the scan that was open
  const mine = ++opening;
  let scan = await json("/api/scan");
  if (scan.error === "no scan") { $("message").textContent = "No scan is open. Scan, or open one from the list."; return; }
  // The frames the server has since the last look, into the page. Before the scan is ready these are its first frames,
  // each with the numbers it keeps (Scan.info): the first is shown while the others are made, and the filmstrip
  // grows as they come.
  let had = 0, first = null;
  const take = async () => {
    const news = scan.frames.slice(had), settings = {};
    const forget = () => {  // another scan in place of the open one: nothing of the old one may stay
      clearTimeout(saveTimer);  // the server has the new scan open already: an edit still unsent would land on its frames
      dirty.clear();
      for (const e of textures.values()) if (e.tex) renderer.free(e.tex);
      textures.clear();
      if (fine.tex) renderer.free(fine.tex);
      Object.assign(fine, { frame: 0, rect: null, tex: null, wanted: "" });
    };
    if (!had && state.scan) forget();  // before the first frame of the new scan is asked for: the old one's is not taken for it
    if (news.length && news[0].number === 1) loadFrame(1).catch(() => {});  // its bytes come while the settings are asked for
    await Promise.all(news.map(async (f) => { settings[f.number] = clean(await json(`/api/frame/${f.number}/settings`)); }));
    if (mine !== opening) return;
    if (!had) {
      clearTimeout(saveTimer);  // an edit made on the old scan while the settings were asked for
      dirty.clear();
      version = Date.now();
      state.settings = {};
      state.frame = 1;
      for (const n of Object.keys(known)) delete known[n];
      film = filmOf(scan.film, scan.bw);
      bw = film === "bw";
      showBw();
    }
    for (const f of news) { state.settings[f.number] = settings[f.number]; known[f.number] = settings[f.number].rotation; }
    state.scan = scan.ready ? scan : { ...scan, ready: true, partial: true };  // ready: the page draws the frames it has
    buildStrips(had);
    had = scan.frames.length;
    if (!first && had) { $("message").textContent = ""; first = show(1); }
  };
  while (!scan.ready) {
    if (scan.error) { busy(""); $("message").textContent = scan.error; return; }
    // not the scan whose frames were taken (another was opened meanwhile, or this one cut anew): all anew
    if (had && (state.scan?.name !== scan.name || (scan.frames?.length || 0) < had)) { had = 0; first = null; }
    if ((scan.frames?.length || 0) > had) await take();
    if (mine !== opening) return;
    const p = scan.progress, text = p ? `${p.stage} (${p.done}/${p.total})` : "Opening the scan…";
    if (had) busy(`Opening the scan: ${text}`); else $("message").textContent = text;  // with a frame on the screen the line at the top says it
    await new Promise((r) => setTimeout(r, 150));  // the question costs the server a millisecond
    scan = await json("/api/scan");
  }
  if (had && state.scan?.name !== scan.name) { had = 0; first = null; }  // not the scan whose frames were taken: all anew
  const early = had;  // frames taken before the scan was ready: their settings were read before any turn
  await take();
  if (mine !== opening) return;
  busy("");
  if (!first) $("message").textContent = "";
  if (scan.turning || (early && scan.turned?.length)) followTurn(mine);  // also a turn that ended before this look
  await first;
}
let opening = 0;  // which openScan is at work: one begun later ends the waiting of the one before

// The automatic turn works on after the scan is shown (Scan._warm): the frames it turns are taken as they come.
async function followTurn(mine) {
  const taken = new Set();
  for (let tries = 0; tries < 600; tries++) {
    await new Promise((r) => setTimeout(r, 300));
    if (mine !== opening) return;
    let info;
    try { info = await json("/api/scan"); } catch { continue; }
    if (mine !== opening || info.name !== state.scan?.name || !info.ready) return;
    for (const n of info.turned || []) if (!taken.has(n)) { taken.add(n); await takeTurn(n).catch(() => taken.delete(n)); }
    if (!info.turning) return;
  }
}
// The turn of frame n as the server has it now. Only the turn is taken: the other settings are the page's own, and a
// turn the person made meanwhile (not the one the server last said) stays and is saved as a turn by hand.
async function takeTurn(n) {
  const got = clean(await json(`/api/frame/${n}/settings`));
  if (!state.settings[n]) return;
  if (state.settings[n].rotation === known[n]) state.settings[n].rotation = got.rotation;
  known[n] = got.rotation;
  version = Date.now();
  refreshThumb(n);
  if (n !== state.frame) return;
  updateUi();
  requestRedraw();
  detailView.request();
  window.dispatchEvent(new CustomEvent("optiscan:frame", { detail: { frame: n } }));
}

// The line at the top that says the page is at work: while a scan is read into the page, and when the page loads anew.
const busy = (text) => { $("busy").textContent = text; $("busy").hidden = !text; };
window.addEventListener("optiscan:opened", () => { busy("Loading the scan…"); openScan().catch((e) => { console.error(e); location.reload(); }).finally(() => busy("")); });
window.addEventListener("beforeunload", () => busy("Loading…"));

showBw();
start()
  .finally(() => busy(""))
  .then(() => { if (new URLSearchParams(location.search).has("check")) runCheck(); })
  .catch((e) => { console.error(e); $("message").textContent = String(e); });

// ---------- export: the formats, folders and the work are export.js's; the corrections are saved first ----------
window.optiscanSave = async () => {
  clearTimeout(saveTimer);
  await saving;  // a save already sent: the server may not have it yet
  if (dirty.size) await save();  // the server develops with the saved settings
};

// ---------- the check of the shader against the server's numpy render ----------
async function runCheck() {
  $("message").textContent = "Checking the shader…";
  const result = await window.selfCheck();
  console.log(JSON.stringify(result));
  $("message").textContent = `Shader check: ${result.points} points, worst difference ${result.worst}, ${result.off_by_more_than_1} off by more than 1`;
  return result;
}
// check.js is loaded only when the check is asked for (the console, /?check, the app self-test).
window.selfCheck = async (count) => (await import("./check.js")).selfCheck(count);

// Debugging: the colour of a canvas pixel (CSS pixels), compared in the checks with /api/frame/<n>/pixel.
window.debugPixel = (x, y) => {
  draw();
  const dpr = canvas.width / canvas.clientWidth;
  return renderer.read(Math.round(x * dpr), Math.round(y * dpr));
};
window.debug = {
  state, textures, get geom() { return geom; }, draw, setLod: (l) => { state.lod = l; draw(); }, time: () => state.lastDraw,
  setMode: (m) => { state.mode = m; state.hover = -1; updateUi(); draw(); },
  setView: (v) => { state.view = v; updateUi(); draw(); },
  setPreview: (p) => { state.preview = p; updateUi(); draw(); },
  get outputMode() { return outputMode(); }, get space() { return renderer.space; },
  setRange: (r) => { state.range = r; updateUi(); draw(); },
  setPlain,
  setCells: (w) => { state.cells = w; state.hover = -1; updateUi(); draw(); },
  setLayout: (l) => { state.layout = l; state.hover = -1; updateUi(); draw(); },
  setScale, get scale() { return scaleNow(); }, fine,
};
