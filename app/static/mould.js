// "Repair mould" of the Dust page (app/mouldwork.py): the switch, its strength, the frame with the light given back, and where
// Erase spares a place. Local addition (Film-scanner), not upstream. dust.html calls these at its hooks; `page` is what it lends.
const $ = id => document.getElementById(id), API = '/api/dust/', wait = ms => new Promise(f => setTimeout(f, ms));
const PLAIN = { on: false, strength: 100 }, FEW = 'Too few mould threads in this frame to measure: the ordinary repair is used.';

export function mouldPart(page) {
  let set = PLAIN, spared = [], can = false, about = null, trial = null, view = null, places = null, turn = 0, timer = 0, asked = '', finding = false, applying = false;
  const on = () => can && set.on, works = () => on() && !!about?.ready && !about.few, strength = () => trial ?? set.strength;
  const near = (s, p) => page.near(s, p[0], p[1], 0);

  // ---- what is kept with the marks of the frame ----
  function take(kept) { set = kept.mould || PLAIN; spared = kept.spared || []; can = kept.mould_can === true; about = trial = view = places = null; asked = ''; turn++; show(); }
  function back(was) { [set, spared] = was; trial = null; show(); if (on() && !about) find(); }
  function change(next, strokes = spared) { page.remember(); set = next; spared = strokes; trial = null; page.note(''); page.save(); show(); page.draw(); }
  function show() { $('mould').hidden = !can; $('mould-on').classList.toggle('on', set.on); $('mould-all-row').hidden = $('mould-row').hidden = !on();
    for (const id of ['ir-level', 'ir-grow']) $(id).closest('.row').hidden = works();
    $('ir-about').hidden = works(); $('mould-strength').value = strength(); $('mould-all').textContent = window.optiscanMany?.active ? 'Use for whole roll' : 'Use for all frames'; $('mould-off-all').textContent = window.optiscanMany?.active ? 'Turn off whole roll' : 'Turn off all';
    $('mould-all').disabled = $('mould-off-all').disabled = applying; $('mould-share').textContent = strength() + ' %'; $('mould-auto').classList.toggle('on', strength() == 100);
    $('mould-note').textContent = !on() ? '' : finding ? 'Looking for the threads… (a few seconds, once for a frame)' : !about ? '' : about.few ? FEW
      : `100 % is what was measured in this frame (${about.measured}). Red: painted by Repair. Erase once (dashed white): lift only; erase again (dark): leave film as it is.`; }

  // ---- the threads are looked for when the switch is on and they were not yet ----
  async function find() { if (finding || !on()) return; const n = page.frame(), mine = turn, here = () => mine == turn && n == page.frame();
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
      if (stopped) { about = null; set = { ...set, on: false }; page.note('Stopped: the threads of this frame were not found, and Repair mould is off in it again.'); page.save(); show(); page.draw(); return; }
      about = wrong ? null : await page.get('mould/' + n).catch(() => null); if (!here()) return;
      if (wrong) page.note('The threads were not found: ' + wrong); }
    if (about?.few) { page.note(FEW); if (set.on) { set = { ...set, on: false }; page.save(); } }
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

  $('mould-on').onclick = () => { if (!page.ready()) return; change({ ...set, on: !set.on }); if (set.on) find(); else { about = view = places = null; show(); page.draw(); } };
  $('mould-strength').oninput = () => { trial = +$('mould-strength').value; show(); soon(60); };
  $('mould-strength').onchange = () => { const to = +$('mould-strength').value; if (to != set.strength) change({ ...set, strength: to }); else { trial = null; show(); } };
  $('mould-auto').onclick = () => { if (set.strength != 100) change({ ...set, strength: 100 }); };
  // The other frames of the strip, and with a roll chosen those of its other non-missing strips.
  const strips = () => window.optiscanMany?.active ? window.optiscanMany.list.strips.map((s, i) => [i + 1, s]).filter(([, s]) => !s.missing).map(([at, s]) => [at, s.id]) : [[1, optiscanStrip.id]];
  const postAll = (url, body) => fetch(url, { method: 'POST', body: JSON.stringify(body) }).then(async r => ({ ok: r.ok, status: r.status, data: await r.json().catch(() => ({})) })).catch(() => ({ ok: false, status: 0, data: { error: 'The editor did not answer' } }));
  $('mould-all').onclick = async () => { if (applying) return; applying = true; show();
    try { await page.settled(); await window.optiscanMany?.ready; let n = 0, unread = 0, skipped = 0; const wrong = [];
      for (const [at, strip] of strips()) { const own = strip == optiscanStrip.id;
        const r = await postAll(own ? API + 'mould-all/' + page.frame() + page.ofScan() : optiscanStrip.url(API + 'mould-all/1', strip), { on: true, every: !own });
        if (r.ok && r.data.frames) { n += r.data.frames.length; unread += r.data.unread || 0; }
        else if (r.status === 404) skipped++;
        else wrong.push(`Strip ${at}: ${r.data.error || 'failed'}.`); }
      const extra = [unread && `Skipped ${unread} unread frame${unread > 1 ? 's' : ''} (read infrared first).`, skipped && `Skipped ${skipped} unsupported strip${skipped > 1 ? 's' : ''}.`].filter(Boolean);
      page.note([n ? `Switched on for ${n} more frame${n > 1 ? 's' : ''}, each with its own strength: Repair takes them.` : 'Nothing more to switch: the other frames were not read yet, or you set them yourself.', ...extra, ...wrong].join(' '));
      page.told(); window.optiscanRollWork?.signs(); page.draw(); }
    finally { applying = false; show(); } };
  $('mould-off-all').onclick = async () => { if (applying) return; applying = true; show();
    try { await page.settled(); await window.optiscanMany?.ready; let n = 0, skipped = 0; const wrong = [];
      for (const [at, strip] of strips()) { const own = strip == optiscanStrip.id;
        const r = await postAll(own ? API + 'mould-all/' + page.frame() + page.ofScan() : optiscanStrip.url(API + 'mould-all/1', strip), { on: false, every: true, force: true });
        if (r.ok && r.data.frames) { n += r.data.frames.length; if (own && set.on) { change({ ...set, on: false }); about = view = places = null; await page.settled(); } }  // the page shows what the program has
        else if (r.status === 404) skipped++;
        else wrong.push(`Strip ${at}: ${r.data.error || 'failed'}.`); }
      const extra = skipped ? [`Skipped ${skipped} unsupported strip${skipped > 1 ? 's' : ''}.`] : [];
      page.note([n ? `Turned Repair mould off for ${n} frame${n > 1 ? 's' : ''}.` : 'Repair mould was already off on all frames.', ...extra, ...wrong].join(' '));
      page.told(); window.optiscanRollWork?.signs(); page.draw(); }
    finally { applying = false; show(); } };
  return { take, back, now: () => [set, spared], body: () => ({ mould: set, spared }), on, works, find, saved, picture, marks, lifted, stroke, spare };
}
