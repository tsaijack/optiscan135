// "Repair mould" of the Dust page (app/mouldwork.py): the switch, its strength, the frame with the light given back, and where
// Erase spares a place. Local addition (Film-scanner), not upstream. dust.html calls these at its hooks; `page` is what it lends.
const $ = id => document.getElementById(id), API = '/api/dust/', wait = ms => new Promise(f => setTimeout(f, ms));
const PLAIN = { on: false, strength: 100, by: 'none' }, FEW = 'Too few mould threads in this frame to measure: the ordinary repair is used.';

const BUSY = 'Not while frames are being read or repaired: one half of them would be done one way and one half the other. Press Stop, or wait till that has ended';

export function mouldPart(page) {
  const TITLES = Object.fromEntries(['mould-all', 'mould-off-all'].map(id => [id, $(id).title]));
  let set = PLAIN, spared = [], can = false, about = null, trial = null, view = null, places = null, turn = 0, timer = 0, asked = '', finding = false, applying = false;
  // touched: the person's changes of the switch or its strength that are not kept yet; moved: the switch is among them. `set.by`: whose the switch is, the
  // person's, the roll's or nobody's ('none'). roll: what the program says of it for the whole roll; busy: frames are being read or repaired.
  let touched = 0, moved = false, roll = null, busy = false;
  const on = () => can && set.on, works = () => on() && !!about?.ready && !about.few, strength = () => trial ?? set.strength;
  const near = (s, p) => page.near(s, p[0], p[1], 0);

  // ---- what is kept with the marks of the frame ----
  function take(kept) { touched = 0; moved = false; set = kept.mould || PLAIN; spared = kept.spared || []; can = kept.mould_can === true; about = trial = view = places = null; asked = ''; turn++; show(); }
  // Undo and Redo bring back whose the switch was, too. Where that is as it is now nothing is said of it.
  function back(was) { turned(was[0]); spared = was[1]; trial = null; show(); if (on() && !about) find(); }
  function turned(next) { const other = next.on != set.on || next.by != set.by; if (other || next.strength != set.strength) touched++; if (other) moved = true; set = next; }
  // The steps of Undo and Redo have the switch as it is by now, too. `own`: but for those in which the person had set it: only what an Undo gave back is another.
  const rewrite = (step, now) => { step[0] = { ...step[0], on: now.on, by: now.by }; };
  function rebase(now, own) { for (const step of page.steps().flat()) if (!own || step[0].by != 'person') rewrite(step, now); }
  // The switch the person had just turned on goes back to `next`, as nothing came of it: also in the steps made since then, as with the strength or a mark. An Undo
  // of these would switch it on again.
  function takenBack(next) { if (set.on) { const [before, after] = page.steps(); for (const step of [...before.slice(before.findLastIndex(s => !s[0].on) + 1), ...after]) if (step[0].on) rewrite(step, next); }
    turned({ ...set, on: next.on, by: next.by }); page.save(); }
  function change(next, strokes = spared) { page.remember(); turned(next); spared = strokes; trial = null; page.note(''); page.save(); show(); page.draw(); }
  function show() { $('mould').hidden = !can; $('mould-on').classList.toggle('on', set.on); $('mould-row').hidden = !on(); const many = !!window.optiscanMany?.active; $('mould-whole').hidden = many && roll ? !roll.able : !can;
    for (const id of ['ir-level', 'ir-grow']) $(id).closest('.row').hidden = works();
    $('ir-about').hidden = works(); $('mould-strength').value = strength(); $('mould-all').textContent = many ? 'Use for whole roll' : 'Use for all frames'; $('mould-off-all').textContent = many ? 'Turn off whole roll' : 'Turn off all';
    $('mould-all').disabled = applying || busy || many && !!roll?.keeps && !roll.todo; $('mould-off-all').disabled = applying || busy || many && !!roll && !roll.keeps && !roll.on;  // nothing left for it to do
    for (const id of ['mould-all', 'mould-off-all']) $(id).title = busy ? BUSY : TITLES[id];
    $('mould-all').classList.toggle('on', many && !!roll?.keeps); $('mould-share').textContent = strength() + ' %'; $('mould-auto').classList.toggle('on', strength() == 100);
    $('mould-note').textContent = !on() ? '' : finding ? 'Looking for the threads… (a few seconds, once for a frame)' : !about ? '' : about.few ? FEW
      : `100 % is what was measured in this frame (${about.measured}). Red: painted by Repair. Erase once (dashed white): lift only; erase again (dark): leave film as it is.`; }

  // ---- the threads are looked for when the switch is on and they were not yet ----
  // `pressed`: how the switch was before the person switched it on just now; what is only looked at is left as it is, also where it is of no use or was stopped.
  async function find(pressed) { if (finding || !on()) return; const n = page.frame(), mine = turn, here = () => mine == turn && n == page.frame();
    about = await page.get('mould/' + n).catch(() => null); if (!here()) return;
    if (about && !about.ready) {
      if (page.running()) { page.note('The threads of this frame are looked for when the work that is running has ended: press the switch again, or Repair.'); about = null; show(); page.draw(); return; }
      finding = true; show();
      await page.settled();
      const a = await fetch(API + 'mould/' + n + page.ofScan(), { method: 'POST' }).then(r => r.json()).catch(() => ({ error: 'The editor did not answer.' }));
      let job = null;
      if (!a.error) while (true) { job = await page.get('repair').catch(() => null); if (job) { page.job(job); page.draw(); if (!job.running) break; } await wait(400); }
      finding = false; const wrong = a.error || job?.error, stopped = !wrong && !!job?.stopped;
      if (!here()) { show(); if (on() && !about) find(); return; }  // another frame was opened meanwhile, and it waited for this
      if (stopped) { about = null; page.note('Stopped: the threads of this frame were not found' + (pressed ? ', and Repair mould is as it was before.' : ' yet. Repair looks for them itself.'));
        if (pressed) takenBack(pressed); show(); page.draw(); return; }
      about = wrong ? null : await page.get('mould/' + n).catch(() => null); if (!here()) return;
      if (wrong) page.note('The threads were not found: ' + wrong); }
    if (about?.few) { page.note(FEW); if (pressed && set.on) takenBack({ on: false, by: 'person' }); }
    show(); saved(); page.draw(); }

  // ---- the frame with the light given back: the part in the window, drawn anew when it or the strength changes ----
  function wanted() { const v = page.view(), d = v.size; if (!d) return null;
    const step = Math.max(1, Math.min(6, Math.floor(1 / v.zoom))), room = 100 * step;
    const at = (o, len, most) => { const a = Math.max(0, -o / v.zoom), b = Math.min(most, (len - o) / v.zoom); return [a, b]; };
    const [x0, x1] = at(v.ox, v.width, d[0]), [y0, y1] = at(v.oy, v.height, d[1]); if (x1 - x0 < 8 || y1 - y0 < 8) return null;
    if (view && view.strength == strength() && view.step == step && view.of == asked && x0 >= view.box[0] && y0 >= view.box[1] && x1 <= view.box[2] && y1 <= view.box[3]) return null;
    const whole = (a, up, most) => Math.max(0, Math.min(most, (up ? Math.ceil(a / 24) : Math.floor(a / 24)) * 24));
    return { strength: strength(), step, box: [whole(x0 - room, false, d[0]), whole(y0 - room, false, d[1]), whole(x1 + room, true, d[0]), whole(y1 + room, true, d[1])] }; }
  function soon(ms = 160) { clearTimeout(timer); timer = setTimeout(async () => { if (!works()) return; const w = wanted(); if (!w) return;
    const mine = ++turnOfView, n = page.frame(), of = asked, img = await page.load(`${API}mould-picture/${n}.${w.strength}.${w.step}.${w.box.join('.')}.jpg?${of}`).catch(() => null);
    if (img && mine == turnOfView && n == page.frame() && works()) { view = { ...w, img, of }; page.draw(); } }, ms); }
  let turnOfView = 0;
  // After every change that was kept: what the model paints and where light is given back, and the picture when places were spared.
  async function saved() { if (!works()) { places = view = null; return; } const n = page.frame(), mine = turn, of = asked = String(Date.now());
    soon(0); const img = await page.load(`${API}mould-places/${n}.png?${of}`).catch(() => null);
    if (img && mine == turn && of == asked) { places = parted(img); page.draw(); } }
  function parted(img) { const layer = keep => { const k = document.createElement('canvas'); k.width = img.width; k.height = img.height; const p = k.getContext('2d'); p.drawImage(img, 0, 0);
      if (!keep) return k; const d = p.getImageData(0, 0, k.width, k.height), v = new Uint32Array(d.data.buffer);
      for (let i = 0; i < v.length; i++) if (((v[i] & 255) > 150) != (keep == 'red')) v[i] = 0; p.putImageData(d, 0, 0); return k; };
    return { red: layer('red'), blue: layer('blue') }; }

  // ---- drawing, in pixels of the frame ----
  function picture(g) { if (!works()) return; soon(); if (view) g.drawImage(view.img, view.box[0], view.box[1], view.box[2] - view.box[0], view.box[3] - view.box[1]); }
  function marks(g, size, ratio) { if (!works()) return;
    if (places) { g.globalAlpha = .6; g.drawImage(places.red, 0, 0, size[0], size[1]); g.globalAlpha = 1; }
    const z = Math.max(page.view().zoom || 1, .05);
    for (const s of spared) { g.beginPath(); g.moveTo(s.points[0][0], s.points[0][1]); g.lineTo(s.points[0][0] + .01, s.points[0][1]); for (const p of s.points) g.lineTo(p[0], p[1]);
      if (s.all) { g.setLineDash([]); g.lineWidth = 2 * s.r + 3 / z; g.strokeStyle = 'rgba(255,214,10,.8)'; g.stroke(); g.lineWidth = 2 * s.r; g.strokeStyle = 'rgba(15,15,15,.65)'; g.stroke(); }
      else { g.setLineDash([]); g.lineWidth = 2 * s.r; g.strokeStyle = 'rgba(255,255,255,.35)'; g.stroke(); g.setLineDash([6 / z, 4 / z]); g.lineWidth = 1.6 / z; g.strokeStyle = 'rgba(255,255,255,.95)'; g.stroke(); g.setLineDash([]); } } }
  function lifted(g, size) { if (works() && places) { g.globalAlpha = .55; g.drawImage(places.blue, 0, 0, size[0], size[1]); g.globalAlpha = 1; } }

  // ---- Erase: a stroke that begins where one went before leaves the film as it is ----
  const stroke = (p, r) => ({ spare: true, r, points: [p], ...(spared.some(s => near(s, p)) ? { all: true } : {}) });
  const spare = s => change(set, spared.concat([{ r: s.r, points: s.points, ...(s.all ? { all: true } : {}) }]));

  $('mould-on').onclick = () => { if (!page.ready()) return; const was = set; change({ ...set, on: !set.on, by: 'person' }); if (set.on) find(was); else { about = view = places = null; show(); page.draw(); } };
  $('mould-strength').oninput = () => { trial = +$('mould-strength').value; show(); soon(60); };
  $('mould-strength').onchange = () => { const to = +$('mould-strength').value; if (to != set.strength) change({ ...set, strength: to }); else { trial = null; show(); } };
  $('mould-auto').onclick = () => { if (set.strength != 100) change({ ...set, strength: 100 }); };
  const post = (url, body) => fetch(url, { method: 'POST', body: JSON.stringify(body) }).then(async r => ({ ok: r.ok, data: await r.json().catch(() => ({})) })).catch(() => ({ ok: false, data: { error: 'The editor did not answer' } }));
  const some = (n, one) => `${n} ${one}${n == 1 ? '' : 's'}`;
  // The frame shown was switched with the others: the page shows what the program has, and an Undo of something else does not bring the switch of before back.
  // So too when this window is shown again or the roll has other strips: the strip may have come into a roll that has it another way.
  // `own`: an Undo gave the switch back, and the roll has had it another way since.
  async function anew(own) { const n = page.frame(), mine = turn; if (!n || touched) return;
    const kept = await page.get('marks/' + n).catch(() => null), now = kept?.mould;
    if (!now || mine != turn || n != page.frame() || touched) return;
    const other = now.on != set.on || now.by != set.by, seen = now.on != set.on || now.strength != set.strength;
    if (other) rebase(now, own);
    set = now; if (!seen) return;
    about = view = places = null; show(); page.draw(); find(); }
  window.addEventListener('optiscan:row', () => anew());
  // For the whole roll the program does it, and keeps it for the frames that are read and the strips that come later (app/rollkeeps.py); of a strip
  // without a roll it is for the frames that are read.
  async function all(state) { if (applying) return; applying = true; show();
    try { await page.settled(); await window.optiscanMany?.ready; const many = !!window.optiscanMany?.active;
      const { ok, data } = many ? await post('/api/rolls/mould', { strip: optiscanStrip.id, on: state }) : await post(API + 'mould-all/' + page.frame() + page.ofScan(), state ? { on: true, every: true } : { on: false, every: true, force: true });
      if (!ok) { page.note('Repair mould was not switched: ' + (data.error || 'failed')); return; }
      const n = data.frames.length ?? data.frames, more = data.later ?? 0, extra = [data.unread && `Skipped ${some(data.unread, 'unread frame')} (read infrared first).`, data.not && `It is not for ${some(data.not, 'strip')} of the roll.`, ...(data.wrong || []).map(([at, why]) => `Strip ${at}: ${why}.`)].filter(Boolean);
      if (many && state) roll = { ...roll, able: true, keeps: true, todo: false };
      page.note([state ? (n ? `Repair mould switched on for ${some(n, 'frame')}, each with its own strength.` : more ? 'Repair mould is on for the roll.' : 'Repair mould was on already wherever you have not set it yourself.') + (more ? ` ${n ? some(more, 'more frame') : some(more, 'frame')} get${more == 1 ? 's' : ''} it when ${more == 1 ? 'its' : 'their'} infrared is read.` : '')
        : n ? `Turned Repair mould off for ${some(n, 'frame')}.` : 'Repair mould was already off on all frames.', ...extra].join(' '));
      await anew(); page.told(); window.optiscanRollWork?.signs(); if (many) try { parent.dispatchEvent(new Event('optiscan:rolls')); } catch { /* this page alone */ } page.draw(); }
    finally { applying = false; show(); } }
  $('mould-all').onclick = () => all(true);
  $('mould-off-all').onclick = () => all(false);
  window.optiscanMould = { roll: now => { roll = now; show(); }, busy: now => { if (now != busy) { busy = now; show(); } } };
  // What the person did to it since it was kept last (mouldwork.put): false, 'strength', true, or to whom an Undo gave the switch back; that one has it as it is by now.
  const done = () => !touched ? false : !moved ? 'strength' : set.by == 'person' ? true : set.by;
  const sent = () => { const at = touched, ask = !!done() && done() !== true; return () => { if (touched != at) return; touched = 0; moved = false; if (ask) anew(true); }; };
  return { take, back, now: () => [set, spared], body: () => ({ mould: set, spared, mould_set: done() }), sent, anew, on, works, find, saved, picture, marks, lifted, stroke, spare };
}
