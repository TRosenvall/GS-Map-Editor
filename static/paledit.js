// The Colours panel: change the colours a place, the world map, a picture or
// every sprite is drawn with (gsmap/palettes.py). Click a colour to change it,
// or save the palette as a picture to recolour in any art program and bring it
// back. The game shows 32 levels of red, green and blue, so every colour is
// put to the nearest of those, here as on saving.
//
// PaletteEditor.open(o):
//   o.target    "place:N", "place:N@ROW" (another set of colours the place
//               switches to, gMaps row ROW), "world:S", "sprites", "image:PATH",
//               "battle:PATH" (a battle sprite: the sprites' colours, its own
//               marked) or "portrait:NAME"
//   o.title     what the palette colours ("Vale", "The world map's snowy land")
//   o.preview   optional: the URL of a picture drawn in these colours, shown
//               with the new colours as they're changed (for a place's other
//               colours, ?row=ROW is added)
//   o.placeName optional: number → a place's name, for the places that share it
//   o.saved()   optional: called once new colours are saved
(function () {
  const STYLE = `
  #palEdit { position: fixed; inset: 0; background: rgba(0,0,0,.6); display: flex; align-items: center;
    justify-content: center; z-index: 1000; }
  #palEdit .pl { background: var(--panel, #1d2027); color: var(--text, #e3e6ec); border: 1px solid var(--line, #2c313b);
    border-radius: 8px; padding: 12px 14px; display: flex; flex-direction: column; gap: 10px;
    width: min(940px, calc(100vw - 32px)); max-height: calc(100vh - 32px); overflow: auto; }
  #palEdit .pl-head { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
  #palEdit .pl-head h2 { margin: 0; font-size: 15px; }
  #palEdit .pl-file { font-size: 12px; color: var(--muted, #8b93a3); }
  #palEdit .pl-notes { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: var(--accent, #e0b84a); max-width: 90ch; }
  #palEdit .pl-body { display: flex; gap: 16px; flex-wrap: wrap; align-items: flex-start; }
  #palEdit .pl-grid { display: grid; grid-template-columns: auto repeat(16, 22px); gap: 2px; align-items: center; }
  #palEdit .pl-row { font-size: 11px; color: var(--muted, #8b93a3); padding-right: 6px; text-align: right; white-space: nowrap; }
  #palEdit .pl-row.dim { opacity: .55; }
  #palEdit .pl-sw { width: 22px; height: 22px; border: 1px solid #0008; border-radius: 3px; cursor: pointer; position: relative; padding: 0; }
  #palEdit .pl-sw.on { outline: 2px solid var(--accent, #e0b84a); outline-offset: 1px; z-index: 1; }
  #palEdit .pl-sw.changed::after { content: ''; position: absolute; right: -3px; top: -3px; width: 8px; height: 8px;
    border-radius: 50%; background: var(--accent, #e0b84a); border: 1px solid #000; }
  #palEdit .pl-sw.unused { opacity: .3; }
  #palEdit .pl-users { font-size: 12px; color: var(--muted, #8b93a3); max-width: 46ch; }
  #palEdit .pl-sw.clear { background-image: linear-gradient(135deg, transparent 45%, #fff8 45% 55%, transparent 55%); }
  #palEdit .pl-side { display: flex; flex-direction: column; gap: 8px; min-width: 220px; flex: 1; }
  #palEdit .pl-pick { display: flex; gap: 10px; align-items: center; }
  #palEdit .pl-big { width: 56px; height: 56px; border-radius: 6px; border: 1px solid var(--line, #2c313b); }
  #palEdit .pl-big.was { width: 28px; height: 56px; }
  #palEdit .pl-levels { display: grid; grid-template-columns: auto 1fr auto; gap: 4px 6px; align-items: center; font-size: 12px; }
  #palEdit .pl-levels input[type=range] { width: 130px; }
  #palEdit .pl-levels input[type=number] { width: 48px; background: var(--bg, #15171c); color: var(--text, #e3e6ec);
    border: 1px solid var(--line, #2c313b); border-radius: 4px; padding: 2px 4px; font: inherit; }
  #palEdit .pl-prev { max-width: 100%; }
  #palEdit .pl-prev canvas { max-width: 100%; object-fit: contain; image-rendering: pixelated; background: #0b0c0f;
    border: 1px solid var(--line, #2c313b); }
  #palEdit .pl-foot { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  #palEdit .pl-msg { flex: 1; font-size: 12px; color: var(--muted, #8b93a3); min-width: 24ch; }
  #palEdit .err { color: var(--bad, #ff7b72); } #palEdit .ok { color: var(--good, #7ee787); }
  #palEdit .pl-cyc { display: flex; flex-direction: column; gap: 6px; font-size: 12px; border-top: 1px solid var(--line, #2c313b); padding-top: 8px; }
  #palEdit .pl-cyc h3 { margin: 0; font-size: 13px; }
  #palEdit .pl-cy { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; padding: 6px; border: 1px solid var(--line, #2c313b); border-radius: 6px; }
  #palEdit .pl-cy input[type=number] { width: 44px; background: var(--bg, #15171c); color: var(--text, #e3e6ec);
    border: 1px solid var(--line, #2c313b); border-radius: 4px; padding: 2px 4px; font: inherit; }
  #palEdit .pl-cy-strip { display: flex; gap: 2px; flex-basis: 100%; }
  #palEdit .pl-cy-strip span { width: 18px; height: 18px; border-radius: 3px; border: 1px solid #0008; }`;

  let E = null;  // the open panel
  let seq = 0;    // which open() is the latest: an older one's answers arriving late are dropped

  const hex = c => '#' + c.map(v => v.toString(16).padStart(2, '0')).join('');
  const snap = v => Math.min(31, Math.floor((Math.max(0, Math.min(255, v)) + 4) / 8)) * 8;  // gsmap.palettes.snap
  const same = (a, b) => a[0] === b[0] && a[1] === b[1] && a[2] === b[2];
  function el(html) { const d = document.createElement('div'); d.innerHTML = html.trim(); return d.firstChild; }
  async function call(path, body) {
    const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-GSMap': '1' }, body: JSON.stringify(body) };
    try { const r = await fetch(path, opt); return await r.json(); }
    catch (e) { return { error: T('The editor stopped answering. Is it still running?') }; }
  }
  const readFile = f => new Promise(r => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(f); });

  async function open(o) {
    const my = ++seq;
    if (E) close();
    if (!document.getElementById('palEditStyle')) {
      const s = document.createElement('style'); s.id = 'palEditStyle'; s.textContent = STYLE; document.head.appendChild(s);
    }
    const d = await call(`/api/palette?target=${encodeURIComponent(o.target)}`);
    if (my !== seq) return;  // opened again meanwhile (a double click): that one wins
    const row = (o.target.match(/^place:\w+@(\d+)$/) || [])[1];
    if (d.error) { failDialog(T('Colours'), d.error); return; }
    document.querySelectorAll('#palEdit').forEach(n => n.remove());
    E = { o, d, seq: my, saved: d.colours.map(c => c.slice()), colours: d.colours.map(c => c.slice()), sel: d.uses && d.uses.length ? d.uses[0] : 1, busy: false,
          preview: null, frame: 0 };
    const shared = d.shared.length ? T('These colours are also {places}\'s: a change here shows there too.', {
      places: d.shared.slice(0, 8).map(n => (o.placeName && o.placeName(n)) || n).join(', ') + (d.shared.length > 8 ? '…' : '') }) : '';
    const notes = [shared, ...d.notes].filter(Boolean);
    const root = el(`<div id="palEdit"><div class="pl">
      <div class="pl-head"><h2>${esc(T('Colours of {what}', { what: o.title }))}</h2>
        ${d.sets && d.sets.length ? `<select class="pl-set" title="${esc(T('This place switches to other colours at times: which to change'))}">${
          d.sets.map(s => `<option value="${esc(s.target)}"${s.target === o.target ? ' selected' : ''}>${esc(s.name)}</option>`).join('')}</select>` : ''}
        <span class="pl-file" data-notr>${esc(d.file)}</span></div>
      ${notes.length ? `<div class="pl-notes">${notes.map(n => `<div>${esc(n)}</div>`).join('')}</div>` : ''}
      <div class="pl-body">
        <div class="pl-grid"></div>
        <div class="pl-side">
          <div class="pl-pick"><div class="pl-big was" title="${esc(T('As it was'))}"></div><div class="pl-big now"></div>
            <div><div class="pl-which"></div><input type="color" class="pl-color" title="${esc(T('Pick any colour; it is put to the nearest the game can show'))}"></div></div>
          <div class="pl-levels">
            ${[T('Red'), T('Green'), T('Blue')].map((name, i) => `<span>${esc(name)}</span>
              <input type="range" min="0" max="31" data-c="${i}"><input type="number" min="0" max="31" data-n="${i}">`).join('')}
          </div>
          <div class="muted" style="font-size:12px">${esc(T('The game has 32 levels (0–31) of red, green and blue.'))}</div>
          ${d.users ? '<div class="pl-users"></div>' : ''}
          <div class="pl-foot" style="gap:6px">
            <button data-a="revertOne" title="${esc(T('This colour as it was'))}">${esc(T('Put this one back'))}</button>
            <button data-a="revertAll" title="${esc(T('Every colour as it was'))}">${esc(T('Put all back'))}</button>
          </div>
          ${o.preview ? `<div class="muted" style="font-size:12px">${esc(T('With the new colours'))}</div><div class="pl-prev"><canvas></canvas></div>` : ''}
          <div class="pl-cyc" hidden></div>
        </div>
      </div>
      <div class="pl-foot"><span class="pl-msg"></span>
        <button data-a="export" title="${esc(T('Save these colours as a picture, 16 squares a row, to recolour in any art program'))}">${esc(T('Save colours…'))}</button>
        <button data-a="import" title="${esc(T('Bring in colours from a picture saved with Save colours…, or a JASC-PAL palette file'))}">${esc(T('Bring in colours…'))}</button>
        <button data-a="cancel">${esc(T('Cancel'))}</button>
        <button class="primary" data-a="save">${esc(T('Save the colours'))}</button></div>
      <input type="file" class="pl-file-in" accept="image/png,image/gif,image/bmp,.pal" hidden>
    </div></div>`);
    document.body.appendChild(root);
    E.root = root;
    root.addEventListener('click', onClick);
    // While the system's colour picker is dragged, its own value is left alone (writing the
    // nearest colour back into it makes the picker jump); it's put right once the pick is done.
    const pick = root.querySelector('.pl-color');
    pick.oninput = () => { const v = pick.value; setColour([1, 3, 5].map(i => snap(parseInt(v.substr(i, 2), 16))), true); };
    pick.onchange = () => { if (E) drawPick(); };
    root.querySelectorAll('[data-c]').forEach(r => { r.oninput = () => level(+r.dataset.c, +r.value); });
    root.querySelectorAll('[data-n]').forEach(r => { r.onchange = () => level(+r.dataset.n, +r.value); });
    root.querySelector('.pl-file-in').onchange = bringIn;
    const setPick = root.querySelector('.pl-set');
    if (setPick) setPick.onchange = () => {
      if (dirty()) { setPick.value = o.target; return say(T('Save these colours or put them back first.'), 'err'); }
      open({ ...o, target: setPick.value });
    };
    window.addEventListener('keydown', onKey, true);
    if (o.preview) loadPreview(row ? o.preview + (o.preview.includes('?') ? '&' : '?') + 'row=' + row : o.preview, my);
    drawGrid(); drawPick();
    say(T('Click a colour to change it.'));
    loadCycles(my);
  }

  function close() {
    if (!E) return;
    window.removeEventListener('keydown', onKey, true);
    if (E.frame) cancelAnimationFrame(E.frame);
    if (E.cycFrame) cancelAnimationFrame(E.cycFrame);
    E.root.remove();
    E = null;
  }

  function coloursDirty() { return E.colours.some((c, i) => !same(c, E.saved[i])); }
  function dirty() { return coloursDirty() || cyclesDirty(); }

  function say(text, cls) {
    const m = E.root.querySelector('.pl-msg');
    m.className = 'pl-msg' + (cls ? ' ' + cls : '');
    m.textContent = text;
  }

  function rowLabel(r) {
    const d = E.d, bits = [T('Row {n}', { n: r })];
    if (d.ui.includes(r)) bits.push(T('menus'));
    else if (d.kind === 'place' && d.used.length && !d.used.includes(r)) bits.push(T('unused'));
    if (d.written[r]) bits.push(T('changed by code'));
    return bits.join(' · ');
  }

  function drawGrid() {
    const g = E.root.querySelector('.pl-grid'), d = E.d;
    g.innerHTML = '';
    const rows = Math.ceil(E.colours.length / 16);
    for (let r = 0; r < rows; r++) {
      const dim = d.ui.includes(r) || (d.kind === 'place' && d.used.length && !d.used.includes(r));
      const lab = el(`<div class="pl-row${dim ? ' dim' : ''}"></div>`);
      lab.textContent = rowLabel(r);
      if (d.written[r]) lab.title = T('Changed by the scene code at {where}', { where: d.written[r] });
      g.appendChild(lab);
      for (let c = 0; c < 16; c++) {
        const n = r * 16 + c;
        if (n >= E.colours.length) { g.appendChild(el('<span></span>')); continue; }
        const sw = el(`<button class="pl-sw" data-i="${n}"></button>`);
        g.appendChild(sw);
      }
    }
    paintGrid();
  }

  function paintGrid() {
    E.root.querySelectorAll('.pl-sw').forEach(sw => {
      const n = +sw.dataset.i, c = E.colours[n];
      sw.style.backgroundColor = hex(c);
      sw.classList.toggle('on', n === E.sel);
      sw.classList.toggle('changed', !same(c, E.saved[n]));
      sw.classList.toggle('clear', clear(n));
      sw.classList.toggle('unused', !!E.d.uses && !E.d.uses.includes(n));
      sw.title = (n === 0 && E.d.backdrop ? T('Colour {n}: the backdrop', { n })
        : clear(n) ? T('Colour {n}: see-through', { n }) : T('Colour {n}', { n }))
        + ` · ${c.map(v => v / 8).join(', ')}`;
    });
  }

  // Each row's colour 0 is see-through (only a 16-colour row's: the world map's
  // 256-colour tiles have one), except the backdrop, colour 0 of a place or the world map.
  const clear = n => E.d.transparent && n % 16 === 0 && !(n === 0 && E.d.backdrop);

  function drawPick(picking) {
    const c = E.colours[E.sel], was = E.saved[E.sel], r = E.root;
    r.querySelector('.pl-big.now').style.background = hex(c);
    r.querySelector('.pl-big.was').style.background = hex(was);
    r.querySelector('.pl-which').textContent = T('Colour {n}', { n: E.sel }) + (clear(E.sel) ? ' · ' + T('see-through') : '');
    if (!picking) r.querySelector('.pl-color').value = hex(c);
    const users = r.querySelector('.pl-users');
    if (users) {  // a battle sprite: what else this colour draws
      const also = E.d.users[E.sel];
      users.textContent = !E.d.uses.includes(E.sel) ? T('This sprite doesn\'t use this colour.')
        : also && also.length ? T('Also drawn with this colour: {names}', { names: also.join(', ') })
        : T('Only this sprite uses this colour.');
    }
    c.forEach((v, i) => { r.querySelector(`[data-c="${i}"]`).value = v / 8; r.querySelector(`[data-n="${i}"]`).value = v / 8; });
  }

  function setColour(rgb, picking) {
    E.colours[E.sel] = rgb;
    paintGrid(); drawPick(picking); redraw();
    const n = E.colours.filter((c, i) => !same(c, E.saved[i])).length;
    say(n ? T('Colours changed: {n}. Save the colours to use them.', { n }) : T('No colours changed yet.'));
  }

  function level(i, v) {
    const c = E.colours[E.sel].slice();
    c[i] = Math.max(0, Math.min(31, v | 0)) * 8;
    setColour(c);
  }

  // The preview: the picture as drawn now, each pixel redrawn in its colour's new one.
  // Which colour each pixel is comes from the editor (/api/palette/slots.png: red the
  // colour's number, blue 255 for none), worked out once; where it can't say (or for a
  // preview it doesn't know), pixels go by their colour, so colours alike change together.
  function slotsUrl(o, url) {
    let q = 'target=' + encodeURIComponent(o.target);
    if (o.target === 'sprites') {
      const m = url.match(/\/api\/sprite\/(\d+)\/frame\/(\d+)\.png/);
      if (!m) return null;
      q += `&sprite=${m[1]}&frame=${m[2]}`;
    }
    return `/api/palette/slots.png?${q}&t=${Date.now()}`;
  }

  const loadImage = url => new Promise(r => {
    const img = new Image();
    img.onload = () => r(img); img.onerror = () => r(null);
    img.src = url;
  });

  function pixels(img) {
    const cv = document.createElement('canvas');
    cv.width = img.width; cv.height = img.height;
    const ctx = cv.getContext('2d');
    ctx.drawImage(img, 0, 0);
    return ctx.getImageData(0, 0, img.width, img.height).data;
  }

  async function loadPreview(url, my) {
    const sUrl = slotsUrl(E.o, url);
    const [img, slots] = await Promise.all([loadImage(url), sUrl ? loadImage(sUrl) : null]);
    if (!E || E.seq !== my || !img) return;  // closed, or another set opened meanwhile
    const w = img.width, h = img.height, cv = E.root.querySelector('.pl-prev canvas');
    const fit = Math.min(460 / w, 260 / h), scale = fit >= 1 ? Math.min(6, Math.floor(fit)) : fit;
    cv.width = w; cv.height = h;
    cv.style.width = w * scale + 'px'; cv.style.height = h * scale + 'px';
    const ctx = cv.getContext('2d');
    ctx.drawImage(img, 0, 0);
    const out = ctx.getImageData(0, 0, w, h), base = new Uint8ClampedArray(out.data), p = base;
    // Each pixel's colour number, -1 for none. Going by colour (byColour set), it's the first
    // colour alike, and drawPreview shows there whichever of those alike changed first.
    const idx = new Int16Array(w * h).fill(-1);
    let byColour = null;
    if (slots && slots.width === w && slots.height === h) {
      const q = pixels(slots);
      for (let i = 0, j = 0; i < idx.length; i++, j += 4) if (!q[j + 2] && q[j + 3] && p[j + 3]) idx[i] = q[j];
    } else {
      byColour = new Map();
      E.saved.forEach((c, k) => { const v = (c[0] << 16) | (c[1] << 8) | c[2]; if (!byColour.has(v)) byColour.set(v, k); });
      for (let i = 0, j = 0; i < idx.length; i++, j += 4) {
        const k = byColour.get((p[j] << 16) | (p[j + 1] << 8) | p[j + 2]);
        if (k !== undefined) idx[i] = k;
      }
    }
    E.preview = { ctx, out, base, idx, byColour };
    drawPreview();
  }

  // Slider moves come faster than the screen: one drawing a frame.
  function redraw() {
    if (!E || !E.preview || E.frame) return;
    E.frame = requestAnimationFrame(() => { if (!E) return; E.frame = 0; drawPreview(); });
  }

  function drawPreview() {
    if (!E.preview) return;
    const { ctx, out, base, idx, byColour } = E.preview, n = E.colours.length;
    const to = new Int32Array(n).fill(-1);  // colour number -> its new colour, -1 unchanged
    ((E.cyc && turned(E.cycTick || 0)[0]) || E.colours).forEach((c, k) => {  // as moving colours have turned them
      if (same(c, E.saved[k])) return;
      const g = byColour ? byColour.get((E.saved[k][0] << 16) | (E.saved[k][1] << 8) | E.saved[k][2]) : k;
      if (to[g] < 0) to[g] = (c[0] << 16) | (c[1] << 8) | c[2];
    });
    const p = out.data;
    for (let i = 0, j = 0; i < idx.length; i++, j += 4) {
      const k = idx[i];
      if (k < 0 || k >= n) continue;
      const v = to[k];
      if (v < 0) { p[j] = base[j]; p[j + 1] = base[j + 1]; p[j + 2] = base[j + 2]; }
      else { p[j] = v >> 16; p[j + 1] = (v >> 8) & 255; p[j + 2] = v & 255; }
    }
    ctx.putImageData(out, 0, 0);
  }

  async function bringIn(e) {
    const f = e.target.files[0];
    e.target.value = '';
    if (!f || !E) return;
    const my = E.seq;
    const data = await readFile(f);
    const r = await call('/api/palette/read', { target: E.o.target, data });
    if (!E || E.seq !== my) return;
    if (r.error) return say(r.error, 'err');
    E.colours = r.colours.map(c => c.slice());
    paintGrid(); drawPick(); redraw();
    say(T('Colours changed: {n}. Save the colours to use them.', { n: r.changed })
      + (r.rounded ? ' ' + T('Put to the nearest colours the game can show: {n}.', { n: r.rounded }) : ''));
  }

  async function onClick(e) {
    const sw = e.target.closest('.pl-sw');
    if (sw) { E.sel = +sw.dataset.i; paintGrid(); drawPick(); return; }
    const a = e.target.closest('[data-a]');
    if (!a || E.busy) return;
    const act = a.dataset.a;
    if (act === 'cancel') {
      if (dirty() && !a.dataset.sure) { a.dataset.sure = '1'; a.textContent = T('Leave without saving?'); return; }
      return close();
    }
    if (act === 'revertOne') return setColour(E.saved[E.sel].slice());
    if (act === 'revertAll') { E.colours = E.saved.map(c => c.slice()); paintGrid(); drawPick(); redraw(); return say(T('No colours changed yet.')); }
    if (act === 'import') return E.root.querySelector('.pl-file-in').click();
    if (act === 'export') {
      const my = E.seq;
      const r = await call('/api/palette/export', { target: E.o.target });
      if (!E || E.seq !== my) return;
      if (r.error) return say(r.error, 'err');
      say(T('Saved to {path}.', { path: r.path }));
      call('/api/reveal', { path: r.path });
      return;
    }
    if (act === 'cycAdd') return addCycle();
    if (act === 'cycDel') { E.cyc.splice(+a.closest('.pl-cy').dataset.k, 1); return cyclesChanged(true); }
    if (act === 'save') {
      if (!dirty()) return say(T('No colours changed yet.'));
      const my = E.seq;
      E.busy = true; document.body.classList.add('busy');
      if (cyclesDirty()) {  // their own Undo step, before the colours'
        const c = await call(`/api/map/${encodeURIComponent(E.place)}/cycles`, { cycles: E.cyc });
        if (!E || E.seq !== my) return document.body.classList.remove('busy');
        if (c.error) { E.busy = false; document.body.classList.remove('busy'); return say(c.error, 'err'); }
        E.cycSaved = JSON.stringify(E.cyc);
        if (!coloursDirty()) {
          E.busy = false; document.body.classList.remove('busy');
          return say(T('Moving colours saved. They show in the game from the next build.'), 'ok');
        }
      }
      const r = await call('/api/palette/save', { target: E.o.target, colours: E.colours });
      document.body.classList.remove('busy');
      if (!E || E.seq !== my) return;
      E.busy = false;
      if (r.error) return say(r.error, 'err');
      const o = E.o;
      close();
      if (o.saved) o.saved(r);
    }
  }

  // -- Moving colours (gsmap/cycles.py): a place's own colour cycles. Each turns a run of
  // one row's colours one place every `frames` frames, the game's 60 a second; the preview
  // follows mod.c's rule: after k steps, colour j of a forward run shows the one k before it.
  const cyclesDirty = () => !!E.cyc && JSON.stringify(E.cyc) !== E.cycSaved;

  async function loadCycles(my) {
    const m = E.o.target.match(/^place:(\w+)$/);
    if (!m || E.d.kind !== 'place') return;
    const r = await call(`/api/map/${encodeURIComponent(m[1])}/cycles`);
    if (!E || E.seq !== my || r.error) return;
    E.place = m[1];
    E.cyc = r.cycles;
    E.cycSaved = JSON.stringify(r.cycles);
    E.cycWhy = r.why;
    E.cycT0 = performance.now();
    const box = E.root.querySelector('.pl-cyc');
    box.hidden = false;
    box.addEventListener('input', onCycleInput);
    box.addEventListener('change', onCycleInput);
    drawCycles();
  }

  function drawCycles() {
    const box = E.root.querySelector('.pl-cyc'), written = Object.keys(E.d.written || {});
    const rows = Array.from({ length: 14 }, (_, r) => r);
    box.innerHTML = `<h3>${esc(T('Moving colours'))}</h3>
      <div class="muted">${esc(T('Colours that take turns, one place every few frames, like flowing water. Each set moves some colours of one row.'))}</div>
      ${written.length ? `<div class="muted">${esc(T('This place\'s own scene code already changes colours in rows {rows}; moving colours there may fight with it.', { rows: written.join(', ') }))}</div>` : ''}
      ${E.cycWhy ? `<div class="pl-notes">${esc(E.cycWhy)}</div>` : ''}
      ${E.cyc.map((c, k) => `<div class="pl-cy" data-k="${k}">
        <div class="pl-cy-strip"></div>
        <label>${esc(T('Row'))} <select data-f="row">${rows.map(r => `<option value="${r}"${r === c.row ? ' selected' : ''}>${r}</option>`).join('')}</select></label>
        <label>${esc(T('Colours {first} to {last}', { first: '\u0001', last: '\u0002' })).replace('\u0001',
          `<input type="number" min="1" max="15" data-f="first" value="${c.first}">`).replace('\u0002',
          `<input type="number" min="1" max="15" data-f="last" value="${c.last}">`)}</label>
        <label>${esc(T('One step every {n} frames', { n: '\u0001' })).replace('\u0001',
          `<input type="number" min="1" max="255" data-f="frames" value="${c.frames}">`)}</label>
        <span class="muted pl-cy-rate"></span>
        <select data-f="forward" title="${esc(T('Which way the colours move along the row'))}">
          <option value="1"${c.forward ? ' selected' : ''}>${esc(T('Forwards: each colour moves to the next'))}</option>
          <option value="0"${c.forward ? '' : ' selected'}>${esc(T('Backwards: each colour moves to the one before'))}</option></select>
        <button data-a="cycDel" title="${esc(T('Take these moving colours away'))}">${esc(T('Remove'))}</button>
      </div>`).join('')}
      ${E.cycWhy ? '' : `<div><button data-a="cycAdd"${E.cyc.length >= 8 ? ' disabled' : ''}>${esc(T('Add moving colours'))}</button></div>`}`;
    E.cyc.forEach((c, k) => { box.querySelector(`.pl-cy[data-k="${k}"] .pl-cy-rate`).textContent = rate(c.frames); });
    E.cycKey = null;
    animateCycles();
  }

  function rate(frames) {
    if (!(frames >= 1)) return '';
    return frames <= 60 ? T('about {n} steps a second', { n: Math.round(600 / frames) / 10 })
      : T('a step every {n} seconds', { n: Math.round(frames / 6) / 10 });
  }

  function addCycle() {
    const r = Math.min(13, Math.floor(E.sel / 16)), first = Math.min(12, Math.max(1, E.sel % 16));
    E.cyc.push({ row: r, first, last: Math.min(15, first + 3), frames: 8, forward: true });
    cyclesChanged(true);
  }

  function onCycleInput(e) {
    const f = e.target.dataset.f, item = e.target.closest('.pl-cy');
    if (!f || !item) return;
    const c = E.cyc[+item.dataset.k], v = parseInt(e.target.value, 10);
    if (f === 'forward') c.forward = e.target.value === '1';
    else if (!Number.isNaN(v)) c[f] = v;
    if (f === 'frames') item.querySelector('.pl-cy-rate').textContent = rate(c.frames);
    cyclesChanged(false);
  }

  function cyclesChanged(redrawList) {
    if (redrawList) drawCycles(); else { E.cycKey = null; animateCycles(); }
    say(cyclesDirty() ? T('Moving colours changed. Save to use them.') : T('No colours changed yet.'));
  }

  // The colours as the cycles have turned them `tick` frames in, or null with none.
  function turned(tick) {
    const ok = c => c.row >= 0 && c.row < 14 && c.first >= 1 && c.last <= 15 && c.first < c.last && c.frames >= 1;
    const cyc = (E.cyc || []).filter(ok);
    if (!cyc.length) return [null, ''];
    const out = E.colours.slice(), steps = [];
    for (const c of cyc) {
      const n = c.last - c.first + 1, k = Math.floor(tick / c.frames) % n, at = c.row * 16 + c.first;
      for (let j = 0; j < n; j++) out[at + j] = E.colours[at + (c.forward ? (j - k + n) % n : (j + k) % n)];
      steps.push(out.slice(at, at + n).map(hex).join(''));  // what the strips and preview show
    }
    return [out, steps.join(',')];
  }

  function animateCycles() {
    if (!E || E.cycFrame) return;
    E.cycFrame = requestAnimationFrame(now => {
      if (!E) return;
      E.cycFrame = 0;
      E.cycTick = Math.floor((now - E.cycT0) * 60 / 1000);
      const [shown, key] = turned(E.cycTick);
      if (key !== E.cycKey || !shown) {  // only when a colour moved or changed
        E.cycKey = key;
        E.root.querySelectorAll('.pl-cy').forEach(item => {
          const c = E.cyc[+item.dataset.k], strip = item.querySelector('.pl-cy-strip');
          const from = Math.max(1, Math.min(15, c.first | 0)), to = Math.max(from, Math.min(15, c.last | 0));
          const row = Math.max(0, Math.min(13, c.row | 0)) * 16, cols = shown || E.colours;
          strip.innerHTML = '';
          for (let i = from; i <= to; i++) {
            const s = document.createElement('span');
            s.style.background = hex(cols[row + i]);
            s.title = T('Colour {n}', { n: row + i });
            strip.appendChild(s);
          }
        });
        if (E.preview) drawPreview();
      }
      if (shown) animateCycles();
    });
  }

  function onKey(e) {
    if (!E) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); E.root.querySelector('[data-a=cancel]').click(); return; }
    // A focused slider keeps its arrows (common.js's isTyping lets sliders through).
    if (isTyping(e.target) || e.target.type === 'range' || e.target.closest?.('.pl-levels')) return;
    const moves = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -16, ArrowDown: 16 };
    if (moves[e.key] !== undefined) {
      e.preventDefault(); e.stopPropagation();
      E.sel = Math.max(0, Math.min(E.colours.length - 1, E.sel + moves[e.key]));
      paintGrid(); drawPick();
    }
  }

  window.PaletteEditor = { open, close, isOpen: () => !!E };
})();
