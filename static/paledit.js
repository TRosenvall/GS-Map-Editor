// The Colours panel: change the colours a place, the world map, a picture or
// every sprite is drawn with (gsmap/palettes.py). Click a colour to change it,
// or save the palette as a picture to recolour in any art program and bring it
// back. The game shows 32 levels of red, green and blue, so every colour is
// put to the nearest of those, here as on saving.
//
// PaletteEditor.open(o):
//   o.target    "place:N", "place:N@ROW" (another set of colours the place
//               switches to, gMaps row ROW), "world:S", "sprites" or "image:PATH"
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
  #palEdit .pl-prev canvas { max-width: 100%; max-height: 260px; image-rendering: pixelated; background: #0b0c0f;
    border: 1px solid var(--line, #2c313b); }
  #palEdit .pl-foot { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  #palEdit .pl-msg { flex: 1; font-size: 12px; color: var(--muted, #8b93a3); min-width: 24ch; }
  #palEdit .err { color: var(--bad, #ff7b72); } #palEdit .ok { color: var(--good, #7ee787); }`;

  let E = null;  // the open panel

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
    if (E) close();
    if (!document.getElementById('palEditStyle')) {
      const s = document.createElement('style'); s.id = 'palEditStyle'; s.textContent = STYLE; document.head.appendChild(s);
    }
    const d = await call(`/api/palette?target=${encodeURIComponent(o.target)}`);
    const row = (o.target.match(/^place:\w+@(\d+)$/) || [])[1];
    if (d.error) { failDialog(T('Colours'), d.error); return; }
    E = { o, d, saved: d.colours.map(c => c.slice()), colours: d.colours.map(c => c.slice()), sel: 1, busy: false,
          preview: null };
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
            ${['R', 'G', 'B'].map((k, i) => `<span>${esc(T(['Red', 'Green', 'Blue'][i]))}</span>
              <input type="range" min="0" max="31" data-c="${i}"><input type="number" min="0" max="31" data-n="${i}">`).join('')}
          </div>
          <div class="muted" style="font-size:12px">${esc(T('The game has 32 levels (0–31) of red, green and blue.'))}</div>
          <div class="pl-foot" style="gap:6px">
            <button data-a="revertOne" title="${esc(T('This colour as it was'))}">${esc(T('Put this one back'))}</button>
            <button data-a="revertAll" title="${esc(T('Every colour as it was'))}">${esc(T('Put all back'))}</button>
          </div>
          ${o.preview ? `<div class="muted" style="font-size:12px">${esc(T('With the new colours'))}</div><div class="pl-prev"><canvas></canvas></div>` : ''}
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
    root.querySelector('.pl-color').oninput = e => {
      const v = e.target.value; setColour([1, 3, 5].map(i => snap(parseInt(v.substr(i, 2), 16))));
    };
    root.querySelectorAll('[data-c]').forEach(r => { r.oninput = () => level(+r.dataset.c, +r.value); });
    root.querySelectorAll('[data-n]').forEach(r => { r.onchange = () => level(+r.dataset.n, +r.value); });
    root.querySelector('.pl-file-in').onchange = bringIn;
    const setPick = root.querySelector('.pl-set');
    if (setPick) setPick.onchange = () => {
      if (dirty()) { setPick.value = o.target; return say(T('Save these colours or put them back first.'), 'err'); }
      open({ ...o, target: setPick.value });
    };
    window.addEventListener('keydown', onKey, true);
    if (o.preview) loadPreview(row ? o.preview + (o.preview.includes('?') ? '&' : '?') + 'row=' + row : o.preview);
    drawGrid(); drawPick();
    say(T('Click a colour to change it.'));
  }

  function close() {
    if (!E) return;
    window.removeEventListener('keydown', onKey, true);
    E.root.remove();
    E = null;
  }

  function dirty() { return E.colours.some((c, i) => !same(c, E.saved[i])); }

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
      sw.classList.toggle('clear', E.d.transparent && n % 16 === 0);
      sw.title = (E.d.transparent && n % 16 === 0 ? T('Colour {n}: see-through', { n })
        : n === 0 && E.d.kind === 'place' ? T('Colour {n}: the backdrop', { n }) : T('Colour {n}', { n }))
        + ` · ${c.map(v => v / 8).join(', ')}`;
    });
  }

  function drawPick() {
    const c = E.colours[E.sel], was = E.saved[E.sel], r = E.root;
    r.querySelector('.pl-big.now').style.background = hex(c);
    r.querySelector('.pl-big.was').style.background = hex(was);
    r.querySelector('.pl-which').textContent = T('Colour {n}', { n: E.sel }) + (E.d.transparent && E.sel % 16 === 0 ? ' · ' + T('see-through') : '');
    r.querySelector('.pl-color').value = hex(c);
    c.forEach((v, i) => { r.querySelector(`[data-c="${i}"]`).value = v / 8; r.querySelector(`[data-n="${i}"]`).value = v / 8; });
  }

  function setColour(rgb) {
    E.colours[E.sel] = rgb;
    paintGrid(); drawPick(); drawPreview();
    const n = E.colours.filter((c, i) => !same(c, E.saved[i])).length;
    say(n ? T('Colours changed: {n}. Save the colours to use them.', { n }) : T('No colours changed yet.'));
  }

  function level(i, v) {
    const c = E.colours[E.sel].slice();
    c[i] = Math.max(0, Math.min(31, v | 0)) * 8;
    setColour(c);
  }

  // The preview: the picture as drawn now, each colour swapped for its new one.
  async function loadPreview(url) {
    const img = new Image();
    img.onload = () => {
      if (!E) return;
      const cv = E.root.querySelector('.pl-prev canvas');
      const scale = Math.max(1, Math.min(6, Math.floor(460 / img.width), Math.floor(260 / img.height)));
      cv.width = img.width; cv.height = img.height;
      cv.style.width = img.width * scale + 'px';
      const ctx = cv.getContext('2d');
      ctx.drawImage(img, 0, 0);
      E.preview = { ctx, base: ctx.getImageData(0, 0, img.width, img.height) };
      drawPreview();
    };
    img.src = url;
  }

  function drawPreview() {
    if (!E.preview) return;
    const swap = new Map();
    E.saved.forEach((c, i) => {
      const k = (c[0] << 16) | (c[1] << 8) | c[2];
      if (!same(c, E.colours[i]) && !swap.has(k)) swap.set(k, E.colours[i]);
    });
    const { ctx, base } = E.preview, out = new ImageData(new Uint8ClampedArray(base.data), base.width, base.height);
    if (swap.size) {
      const p = out.data;
      for (let i = 0; i < p.length; i += 4) {
        const to = swap.get((p[i] << 16) | (p[i + 1] << 8) | p[i + 2]);
        if (to) { p[i] = to[0]; p[i + 1] = to[1]; p[i + 2] = to[2]; }
      }
    }
    ctx.putImageData(out, 0, 0);
  }

  async function bringIn(e) {
    const f = e.target.files[0];
    e.target.value = '';
    if (!f || !E) return;
    const data = await readFile(f);
    const r = await call('/api/palette/read', { target: E.o.target, data });
    if (r.error) return say(r.error, 'err');
    E.colours = r.colours.map(c => c.slice());
    paintGrid(); drawPick(); drawPreview();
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
    if (act === 'revertAll') { E.colours = E.saved.map(c => c.slice()); paintGrid(); drawPick(); drawPreview(); return say(T('No colours changed yet.')); }
    if (act === 'import') return E.root.querySelector('.pl-file-in').click();
    if (act === 'export') {
      const r = await call('/api/palette/export', { target: E.o.target });
      if (r.error) return say(r.error, 'err');
      say(T('Saved to {path}.', { path: r.path }));
      call('/api/reveal', { path: r.path });
      return;
    }
    if (act === 'save') {
      if (!dirty()) return say(T('No colours changed yet.'));
      E.busy = true; document.body.classList.add('busy');
      const r = await call('/api/palette/save', { target: E.o.target, colours: E.colours });
      document.body.classList.remove('busy');
      if (!E) return;
      E.busy = false;
      if (r.error) return say(r.error, 'err');
      const o = E.o;
      close();
      if (o.saved) o.saved(r);
    }
  }

  function onKey(e) {
    if (!E) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); E.root.querySelector('[data-a=cancel]').click(); return; }
    if (isTyping(e.target)) return;
    const moves = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -16, ArrowDown: 16 };
    if (moves[e.key] !== undefined) {
      e.preventDefault(); e.stopPropagation();
      E.sel = Math.max(0, Math.min(E.colours.length - 1, E.sel + moves[e.key]));
      paintGrid(); drawPick();
    }
  }

  window.PaletteEditor = { open, close, isOpen: () => !!E };
})();
