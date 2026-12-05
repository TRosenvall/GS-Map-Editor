// The pixel editor: draw on a picture in the game's own colours, used by the
// Sprites page (a sprite's picture), the Images page (a picture) and the place
// editor (a block's four tiles). Only colours the game can show at a spot are
// offered there, so what is saved is what the game draws.
//
// PixelEditor.open(o):
//   o.title, o.note (HTML, said above the picture), o.width, o.height
//   o.palette   [[r, g, b]], every colour by its number
//   o.storage   the colour numbers drawn on (saved as they are)
//   o.where     optional: for each pixel shown, which storage value it is (a
//               block shows the same tile twice, or mirrored); default: itself
//   o.rows      optional: for each pixel shown, the row of 16 colours it draws
//               with (a block's tiles); storage then holds 0-15
//   o.banked    a picture whose 8×8 squares each keep to one row of 16 colours
//   o.clear     colour numbers shown as see-through (in a row: its colour 0)
//   o.flips     whether the picture can be mirrored as a whole
//   o.extra     optional [{label, title, run}] more buttons; run() may answer
//               {reopen: true} once it has changed what is drawn
//   o.save(storage) → Promise of {error} or anything else for done
(function () {
  const STYLE = `
  #pixelEdit { position: fixed; inset: 0; background: rgba(0,0,0,.6); display: flex; align-items: center;
    justify-content: center; z-index: 1000; }
  #pixelEdit .pe { background: var(--panel, #1d2027); color: var(--text, #e3e6ec); border: 1px solid var(--line, #2c313b);
    border-radius: 8px; padding: 12px 14px; display: flex; flex-direction: column; gap: 10px;
    max-width: calc(100vw - 32px); max-height: calc(100vh - 32px); }
  #pixelEdit .pe-head { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
  #pixelEdit .pe-head h2 { margin: 0; font-size: 15px; }
  #pixelEdit .pe-note { font-size: 12px; color: var(--accent, #e0b84a); max-width: 70ch; }
  #pixelEdit .pe-body { display: flex; gap: 12px; min-height: 0; }
  #pixelEdit .pe-tools { display: flex; flex-direction: column; gap: 4px; }
  #pixelEdit .pe-tools button { text-align: left; white-space: nowrap; }
  #pixelEdit .pe-tools button.on { border-color: var(--accent, #e0b84a); background: var(--sel, #2d3442); }
  #pixelEdit .pe-canvas { overflow: auto; min-width: 0; max-height: calc(100vh - 200px); background: #0b0c0f;
    border: 1px solid var(--line, #2c313b); }
  #pixelEdit canvas.pe-cv { display: block; cursor: crosshair; image-rendering: pixelated; }
  #pixelEdit .pe-side { display: flex; flex-direction: column; gap: 8px; width: 210px; }
  #pixelEdit .pe-pal { display: grid; grid-template-columns: repeat(16, 12px); gap: 1px; overflow-y: auto; max-height: 260px; }
  #pixelEdit .pe-sw { width: 12px; height: 12px; cursor: pointer; border: 1px solid transparent; }
  #pixelEdit .pe-sw.off { opacity: .25; }
  #pixelEdit .pe-sw.on { border-color: #fff; outline: 1px solid #000; }
  #pixelEdit .pe-cur { display: flex; gap: 8px; align-items: center; font-size: 12px; color: var(--muted, #8b93a3); }
  #pixelEdit .pe-cur div { width: 24px; height: 24px; border: 1px solid var(--line, #2c313b); }
  #pixelEdit .pe-prev { display: flex; gap: 8px; align-items: end; }
  #pixelEdit .pe-prev canvas { image-rendering: pixelated; background: #0b0c0f; }
  #pixelEdit .pe-foot { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  #pixelEdit .pe-msg { flex: 1; font-size: 12px; color: var(--muted, #8b93a3); min-width: 20ch; }
  #pixelEdit .pe-msg .err { color: var(--bad, #ff7b72); }
  #pixelEdit .checker { background: repeating-conic-gradient(#555 0 25%, #333 0 50%) 0 0 / 8px 8px; }`;

  let E = null;  // the open editor

  function el(html) { const d = document.createElement('div'); d.innerHTML = html.trim(); return d.firstChild; }

  function open(o) {
    if (E) close(true);
    if (!document.getElementById('pixelEditStyle')) {
      const s = document.createElement('style'); s.id = 'pixelEditStyle'; s.textContent = STYLE; document.head.appendChild(s);
    }
    const n = o.width * o.height;
    E = {
      o, n, storage: Uint8Array.from(o.storage), saved: Uint8Array.from(o.storage),
      where: o.where ? Int32Array.from(o.where) : null, rows: o.rows ? Int8Array.from(o.rows) : null,
      clear: new Set(o.clear || []), tool: 'pen', colour: null, mirror: false, grid: true,
      zoom: Math.max(2, Math.min(32, Math.floor(Math.min(520 / o.width, 420 / o.height)))),
      undo: [], redo: [], stroke: null, hover: null, busy: false,
    };
    E.colour = firstColour();
    const flips = o.flips ? `<button data-a="flipH" title="${esc(T('Mirror the whole picture left to right'))}">${esc(T('Flip ↔'))}</button>
      <button data-a="flipV" title="${esc(T('Turn the whole picture upside down'))}">${esc(T('Flip ↕'))}</button>` : '';
    const root = el(`<div id="pixelEdit"><div class="pe">
      <div class="pe-head"><h2>${esc(o.title)}</h2>
        <span class="muted">${esc(T('{w}×{h} pixels', { w: o.width, h: o.height }))}</span></div>
      ${o.note ? `<div class="pe-note">${o.note}</div>` : ''}
      <div class="pe-body">
        <div class="pe-tools">
          <button data-t="pen" title="${esc(T('Draw one pixel at a time (B)'))}">✎ ${esc(T('Pen'))}</button>
          <button data-t="fill" title="${esc(T('Fill an area of one colour (G)'))}">▧ ${esc(T('Fill'))}</button>
          <button data-t="pick" title="${esc(T('Take a colour from the picture (I, or right-click)'))}">⌖ ${esc(T('Pick colour'))}</button>
          ${E.clear.size || E.rows ? `<button data-t="erase" title="${esc(T('Make pixels see-through (E)'))}">⌫ ${esc(T('Erase'))}</button>` : ''}
          <hr style="width:100%;border:0;border-top:1px solid var(--line,#2c313b)">
          <button data-a="mirror" title="${esc(T('Draw on both halves at once, mirrored (M)'))}">⇋ ${esc(T('Mirror drawing'))}</button>
          ${flips}
          <button data-a="undo" title="${esc(T('Undo (⌘Z)'))}">↶ ${esc(T('Undo'))}</button>
          <button data-a="redo" title="${esc(T('Redo (⇧⌘Z)'))}">↷ ${esc(T('Redo'))}</button>
          <hr style="width:100%;border:0;border-top:1px solid var(--line,#2c313b)">
          <button data-a="zoomIn" title="${esc(T('Bigger (+)'))}">＋ ${esc(T('Zoom in'))}</button>
          <button data-a="zoomOut" title="${esc(T('Smaller (−)'))}">－ ${esc(T('Zoom out'))}</button>
          <label style="display:flex;gap:4px;align-items:center"><input type="checkbox" data-a="grid" checked> ${esc(T('Grid'))}</label>
        </div>
        <div class="pe-canvas"><canvas class="pe-cv"></canvas></div>
        <div class="pe-side">
          <div class="pe-cur"><div class="pe-curSw"></div><span class="pe-curText"></span></div>
          <div class="pe-pal"></div>
          <div class="muted" style="font-size:12px">${esc(T('As the game shows it'))}</div>
          <div class="pe-prev"><canvas class="pe-p1"></canvas><canvas class="pe-p3"></canvas></div>
        </div>
      </div>
      <div class="pe-foot"><span class="pe-msg"></span>
        ${(o.extra || []).map((x, i) => `<button data-x="${i}" title="${esc(x.title || '')}">${esc(x.label)}</button>`).join('')}
        <button data-a="cancel">${esc(T('Cancel'))}</button>
        <button class="primary" data-a="save">${esc(T('Save the drawing'))}</button></div>
    </div></div>`);
    document.body.appendChild(root);
    E.root = root;
    E.cv = root.querySelector('.pe-cv');
    root.addEventListener('click', onClick);
    root.querySelector('[data-a=grid]').onchange = e => { E.grid = e.target.checked; draw(); };
    E.cv.addEventListener('mousedown', onDown);
    E.cv.addEventListener('contextmenu', e => e.preventDefault());
    E.cv.addEventListener('mousemove', onMove);
    E.cv.addEventListener('mouseleave', () => { E.hover = null; drawPalette(); });
    window.addEventListener('mouseup', onUp);
    window.addEventListener('keydown', onKey, true);
    E.cv.addEventListener('wheel', e => { if (!e.ctrlKey && !e.metaKey) return; e.preventDefault(); zoom(e.deltaY < 0 ? 1 : -1); }, { passive: false });
    setTool('pen');
    draw(); drawPalette(); drawPreview();
    say(T('Click or drag to draw. Right-click takes a colour.'));
  }

  function close(force) {
    if (!E) return;
    if (!force && changed() && !confirm(T('Throw away the drawing you haven’t saved?'))) return;
    window.removeEventListener('mouseup', onUp);
    window.removeEventListener('keydown', onKey, true);
    E.root.remove();
    E = null;
  }

  const changed = () => E.storage.some((v, i) => v !== E.saved[i]);
  const store = p => E.where ? E.where[p] : p;
  // The colour number pixel p shows.
  function shown(p) { const v = E.storage[store(p)]; return E.rows ? E.rows[p] * 16 + v : v; }
  function seeThrough(c) { return E.rows ? c % 16 === 0 : E.clear.has(c); }
  function firstColour() {
    for (let c = 0; c < E.o.palette.length; c++) if (!seeThrough(c) && allowedAnywhere(c)) return c;
    return 0;
  }
  function allowedAnywhere(c) { return !E.rows || E.rows.some(r => r === Math.floor(c / 16)); }
  function rgb(c) { const q = E.o.palette[c] || [0, 0, 0]; return `rgb(${q[0]},${q[1]},${q[2]})`; }

  // The row of 16 colours pixel p's square must keep to, or -1 for any.
  function bankAt(p) {
    if (E.rows) return E.rows[p];
    if (!E.o.banked) return -1;
    const w = E.o.width, x0 = (p % w) & ~7, y0 = Math.floor(p / w) & ~7;
    for (let y = y0; y < y0 + 8; y++) for (let x = x0; x < x0 + 8; x++) {
      if (y * w + x === p) continue;
      const v = E.storage[y * w + x];
      if (v % 16) return Math.floor(v / 16);
    }
    return -1;
  }
  // The value to store so pixel p shows colour c, or null where it can't.
  function valueFor(p, c) {
    if (E.rows) return Math.floor(c / 16) === E.rows[p] ? c % 16 : (c % 16 === 0 ? 0 : null);
    const b = bankAt(p);
    return b < 0 || c % 16 === 0 || Math.floor(c / 16) === b ? c : null;
  }
  function eraseColour(p) { return E.rows ? E.rows[p] * 16 : [...E.clear][0]; }

  function put(p, c) {
    const v = valueFor(p, c);
    if (v == null) {
      E.refused = E.rows || E.o.banked ? T('This square draws with colour row {r}: pick a colour from that row.', { r: bankAt(p) }) : '';
      return false;
    }
    E.storage[store(p)] = v;
    return true;
  }

  function paint(p, c) {
    let ok = put(p, c);
    if (E.mirror) {
      const w = E.o.width, x = p % w, mp = p - x + (w - 1 - x);
      if (mp !== p) ok = put(mp, c) && ok;
    }
    return ok;
  }

  function fill(p, c) {
    const w = E.o.width, h = E.o.height, from = shown(p);
    if (from === c) return;
    const seen = new Uint8Array(E.n), todo = [p];
    seen[p] = 1;
    while (todo.length) {
      const q = todo.pop();
      put(q, c);
      const x = q % w, y = Math.floor(q / w);
      for (const [nx, ny] of [[x + 1, y], [x - 1, y], [x, y + 1], [x, y - 1]]) {
        if (nx < 0 || ny < 0 || nx >= w || ny >= h) continue;
        const r = ny * w + nx;
        if (!seen[r] && shown(r) === from) { seen[r] = 1; todo.push(r); }
      }
    }
  }

  function begin() { E.undo.push(Uint8Array.from(E.storage)); if (E.undo.length > 200) E.undo.shift(); E.redo = []; }
  function step(from, to) {
    if (!from.length) return;
    to.push(Uint8Array.from(E.storage));
    E.storage = from.pop();
    draw(); drawPreview();
  }

  function pixelAt(e) {
    const r = E.cv.getBoundingClientRect();
    const x = Math.floor((e.clientX - r.left) / E.zoom), y = Math.floor((e.clientY - r.top) / E.zoom);
    return x < 0 || y < 0 || x >= E.o.width || y >= E.o.height ? null : y * E.o.width + x;
  }

  function onDown(e) {
    const p = pixelAt(e);
    if (p == null) return;
    e.preventDefault();
    if (e.button === 2 || E.tool === 'pick' || e.altKey) return pickAt(p);
    begin();
    E.refused = '';
    if (E.tool === 'fill') {
      fill(p, E.colour);
      return finishStroke();
    }
    E.stroke = { last: p };
    paint(p, E.tool === 'erase' ? eraseColour(p) : E.colour);
    draw();
  }
  function onMove(e) {
    const p = pixelAt(e);
    E.hover = p;
    if (p != null) {
      const x = p % E.o.width, y = Math.floor(p / E.o.width), c = shown(p);
      E.hoverText = T('x {x}, y {y} · colour {c}', { x, y, c }) + (bankAt(p) >= 0 ? ' · ' + T('row {r}', { r: bankAt(p) }) : '');
    }
    drawPalette();
    if (!E.stroke || p == null) return;
    // every pixel between the last and this one, so a fast stroke has no gaps
    const w = E.o.width, a = E.stroke.last;
    let x0 = a % w, y0 = Math.floor(a / w);
    const x1 = p % w, y1 = Math.floor(p / w), dx = Math.abs(x1 - x0), dy = Math.abs(y1 - y0);
    const sx = Math.sign(x1 - x0), sy = Math.sign(y1 - y0);
    let err = dx - dy;
    for (;;) {
      const q = y0 * w + x0;
      paint(q, E.tool === 'erase' ? eraseColour(q) : E.colour);
      if (x0 === x1 && y0 === y1) break;
      const e2 = 2 * err;
      if (e2 > -dy) { err -= dy; x0 += sx; }
      if (e2 < dx) { err += dx; y0 += sy; }
    }
    E.stroke.last = p;
    draw();
  }
  function onUp() { if (E && E.stroke) { E.stroke = null; finishStroke(); } }
  function finishStroke() {
    const top = E.undo[E.undo.length - 1];
    if (top && top.every((v, i) => v === E.storage[i])) E.undo.pop();  // nothing drawn
    draw(); drawPreview();
    if (E.refused) say(`<span class="err">${esc(E.refused)}</span>`, true);
  }

  function pickAt(p) {
    E.colour = shown(p);
    if (E.tool === 'pick') setTool('pen');
    drawPalette();
  }

  function flip(horizontal) {
    begin();
    const w = E.o.width, h = E.o.height, old = Uint8Array.from(E.storage);
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const from = horizontal ? y * w + (w - 1 - x) : (h - 1 - y) * w + x;
      E.storage[y * w + x] = old[from];
    }
    draw(); drawPreview();
  }

  function zoom(d) {
    const z = E.zoom;
    E.zoom = Math.max(1, Math.min(48, d > 0 ? Math.ceil(z * 1.25) : Math.floor(z / 1.25)));
    if (E.zoom !== z) draw();
  }

  function setTool(t) {
    E.tool = t;
    E.root.querySelectorAll('[data-t]').forEach(b => b.classList.toggle('on', b.dataset.t === t));
  }

  function say(html, isHtml) { E.root.querySelector('.pe-msg').innerHTML = isHtml ? html : esc(html); }

  async function onClick(e) {
    const b = e.target.closest('button');
    if (!b || !E) return;
    if (b.dataset.t) return setTool(b.dataset.t);
    if (b.dataset.x != null) {
      const x = E.o.extra[+b.dataset.x];
      if (changed() && !confirm(T('Throw away the drawing you haven’t saved?'))) return;
      const r = await x.run();
      if (r && r.error) return say(`<span class="err">${esc(r.error)}</span>`, true);
      return;
    }
    const a = b.dataset.a;
    if (a === 'mirror') { E.mirror = !E.mirror; b.classList.toggle('on', E.mirror); }
    else if (a === 'flipH') flip(true);
    else if (a === 'flipV') flip(false);
    else if (a === 'undo') step(E.undo, E.redo);
    else if (a === 'redo') step(E.redo, E.undo);
    else if (a === 'zoomIn') zoom(1);
    else if (a === 'zoomOut') zoom(-1);
    else if (a === 'cancel') close(false);
    else if (a === 'save') save();
  }

  async function save() {
    if (E.busy) return;
    if (!changed()) return close(true);
    E.busy = true;
    say(T('Saving…'));
    const ed = E, r = await ed.o.save(Array.from(ed.storage));
    ed.busy = false;
    if (r && r.error) { if (E === ed) say(`<span class="err">${esc(r.error)}</span>`, true); return; }
    if (E === ed) close(true);
  }

  function onKey(e) {
    if (!E) return;
    if (e.target && /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== 'checkbox') return;
    const k = e.key.toLowerCase(), cmd = e.metaKey || e.ctrlKey;
    let done = true;
    if (cmd && k === 'z') step(e.shiftKey ? E.redo : E.undo, e.shiftKey ? E.undo : E.redo);
    else if (cmd && k === 'y') step(E.redo, E.undo);
    else if (cmd && k === 's') save();
    else if (cmd) done = false;
    else if (k === 'b') setTool('pen');
    else if (k === 'g') setTool('fill');
    else if (k === 'i') setTool('pick');
    else if (k === 'e' && E.root.querySelector('[data-t=erase]')) setTool('erase');
    else if (k === 'm') E.root.querySelector('[data-a=mirror]').click();
    else if (k === '+' || k === '=') zoom(1);
    else if (k === '-') zoom(-1);
    else if (k === 'escape') close(false);
    else done = false;
    // The page's own shortcuts don't reach it while the editor is open.
    e.stopImmediatePropagation();
    if (done) e.preventDefault();
  }

  // ---- drawing ----------------------------------------------------------------

  function draw() {
    const { width: w, height: h } = E.o, z = E.zoom, cv = E.cv;
    cv.width = w * z; cv.height = h * z;
    const ctx = cv.getContext('2d');
    for (let p = 0; p < E.n; p++) {
      const x = (p % w) * z, y = Math.floor(p / w) * z, c = shown(p);
      if (seeThrough(c)) {
        const s = Math.max(2, Math.floor(z / 2));  // a checkerboard: see-through
        for (let yy = 0; yy < z; yy += s) for (let xx = 0; xx < z; xx += s) {
          ctx.fillStyle = ((xx + yy) / s) % 2 ? '#333' : '#555';
          ctx.fillRect(x + xx, y + yy, Math.min(s, z - xx), Math.min(s, z - yy));
        }
      } else {
        ctx.fillStyle = rgb(c); ctx.fillRect(x, y, z, z);
      }
    }
    if (E.grid && z >= 6) {
      ctx.strokeStyle = 'rgba(255,255,255,.08)'; ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 1; x < w; x++) { ctx.moveTo(x * z + .5, 0); ctx.lineTo(x * z + .5, h * z); }
      for (let y = 1; y < h; y++) { ctx.moveTo(0, y * z + .5); ctx.lineTo(w * z, y * z + .5); }
      ctx.stroke();
    }
    if (E.grid && (E.rows || E.o.banked || w > 16)) {
      ctx.strokeStyle = 'rgba(224,184,74,.45)';
      ctx.beginPath();
      for (let x = 8; x < w; x += 8) { ctx.moveTo(x * z + .5, 0); ctx.lineTo(x * z + .5, h * z); }
      for (let y = 8; y < h; y += 8) { ctx.moveTo(0, y * z + .5); ctx.lineTo(w * z, y * z + .5); }
      ctx.stroke();
    }
  }

  function drawPreview() {
    const { width: w, height: h } = E.o;
    const img = new ImageData(w, h);
    for (let p = 0; p < E.n; p++) {
      const c = shown(p), q = E.o.palette[c] || [0, 0, 0];
      img.data.set(seeThrough(c) ? [0, 0, 0, 0] : [q[0], q[1], q[2], 255], p * 4);
    }
    const one = E.root.querySelector('.pe-p1'), three = E.root.querySelector('.pe-p3');
    one.width = w; one.height = h; one.getContext('2d').putImageData(img, 0, 0);
    const s = Math.max(1, Math.min(3, Math.floor(200 / w)));
    three.width = w * s; three.height = h * s;
    const g = three.getContext('2d'); g.imageSmoothingEnabled = false; g.drawImage(one, 0, 0, w * s, h * s);
  }

  function drawPalette() {
    const box = E.root.querySelector('.pe-pal'), bank = E.hover != null ? bankAt(E.hover) : -1;
    if (!box.children.length) {
      E.o.palette.forEach((q, c) => {
        const sw = document.createElement('div');
        sw.className = 'pe-sw' + (seeThrough(c) ? ' checker' : '');
        if (!seeThrough(c)) sw.style.background = rgb(c);
        sw.title = T('Colour {n}', { n: c });
        sw.onclick = () => { E.colour = c; if (E.tool === 'pick' || E.tool === 'erase') setTool('pen'); drawPalette(); };
        box.appendChild(sw);
      });
    }
    [...box.children].forEach((sw, c) => {
      sw.classList.toggle('on', c === E.colour);
      sw.classList.toggle('off', !allowedAnywhere(c) || (bank >= 0 && Math.floor(c / 16) !== bank && c % 16 !== 0));
    });
    const cur = E.root.querySelector('.pe-curSw');
    cur.className = 'pe-curSw' + (seeThrough(E.colour) ? ' checker' : '');
    cur.style.background = seeThrough(E.colour) ? '' : rgb(E.colour);
    E.root.querySelector('.pe-curText').textContent = E.hover != null ? E.hoverText
      : T('Colour {n}', { n: E.colour }) + (E.colour >= 16 || E.rows ? ' · ' + T('row {r}', { r: Math.floor(E.colour / 16) }) : '');
  }

  window.PixelEditor = { open, close: () => close(true), isOpen: () => !!E };
})();
