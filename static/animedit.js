// The Animations panel: a place's tile animations (gsmap/tileanim.py), the
// tiles copied over others while it's shown (water, torches, waterfalls).
// Each animation is a list of frames: the tiles a frame copies, and how long
// it's shown (the game counts 60ths of a second). Each one's preview moves at
// the game's speed. A place without animations starts one (a frame whose tiles
// are then picked) or copies another place's; one drawn with another place's
// can be given its own copy. Saving makes its table (tileanim.py).
//
// AnimationEditor.open(o):
//   o.map       the place's number
//   o.title     its name
//   o.placeName optional: number → a place's name, for the places sharing it
//   o.saved()   optional: called once the animations are saved
(function () {
  const STYLE = `
  #animEdit { position: fixed; inset: 0; background: rgba(0,0,0,.6); display: flex; align-items: center;
    justify-content: center; z-index: 1000; }
  #animEdit .an { background: var(--panel, #1d2027); color: var(--text, #e3e6ec); border: 1px solid var(--line, #2c313b);
    border-radius: 8px; padding: 12px 14px; display: flex; flex-direction: column; gap: 10px;
    width: min(1000px, calc(100vw - 32px)); height: min(720px, calc(100vh - 32px)); }
  #animEdit .an-head { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
  #animEdit .an-head h2 { margin: 0; font-size: 15px; }
  #animEdit .an-file { font-size: 12px; color: var(--muted, #8b93a3); }
  #animEdit .an-notes { font-size: 12px; color: var(--accent, #e0b84a); display: flex; flex-direction: column; gap: 3px; }
  #animEdit .an-body { display: flex; gap: 14px; flex: 1; min-height: 0; }
  #animEdit .an-list { width: 250px; flex: none; overflow: auto; display: flex; flex-direction: column; gap: 6px; }
  #animEdit .an-item { border: 1px solid var(--line, #2c313b); border-radius: 6px; padding: 6px; cursor: pointer;
    display: flex; flex-direction: column; gap: 4px; background: none; color: inherit; text-align: left; font: inherit; }
  #animEdit .an-item.on { border-color: var(--accent, #e0b84a); }
  #animEdit .an-item img, #animEdit .an-prev img { image-rendering: pixelated; max-width: 100%; }
  #animEdit .an-item img { height: 40px; width: auto; align-self: flex-start; object-fit: contain; }
  #animEdit .an-meta { font-size: 11px; color: var(--muted, #8b93a3); }
  #animEdit .an-badge { font-size: 11px; color: var(--accent, #e0b84a); }
  #animEdit .an-main { flex: 1; min-width: 0; overflow: auto; display: flex; flex-direction: column; gap: 8px; }
  #animEdit .an-bar { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; font-size: 12px; }
  #animEdit .an-prev { background: #0b0c0f; border: 1px solid var(--line, #2c313b); border-radius: 4px; padding: 6px;
    min-height: 40px; display: flex; align-items: center; }
  #animEdit .an-prev img { width: calc(var(--w) * 3px); }
  #animEdit table { border-collapse: collapse; font-size: 12px; }
  #animEdit td, #animEdit th { padding: 3px 6px; border-bottom: 1px solid var(--line, #2c313b); text-align: left; vertical-align: middle; }
  #animEdit th { color: var(--muted, #8b93a3); font-weight: normal; }
  #animEdit .an-copy { background: #0b0c0f; border: 1px solid var(--line, #2c313b); border-radius: 3px; padding: 2px;
    cursor: pointer; margin-right: 4px; }
  #animEdit .an-copy.miss { border-color: var(--bad, #e06c6c); border-style: dashed; }
  #animEdit .an-copy.on { border-color: var(--accent, #e0b84a); box-shadow: 0 0 0 1px var(--accent, #e0b84a); }
  #animEdit .an-copy img { height: 24px; image-rendering: pixelated; display: block; }
  #animEdit input[type=number] { width: 64px; background: var(--bg, #15171c); color: var(--text, #e3e6ec);
    border: 1px solid var(--line, #2c313b); border-radius: 4px; padding: 2px 4px; font: inherit; }
  #animEdit select { font: inherit; }
  #animEdit .an-pick { border: 1px solid var(--line, #2c313b); border-radius: 6px; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
  #animEdit .an-sheet { position: relative; overflow: auto; max-height: 300px; background: #0b0c0f; }
  #animEdit .an-sheet img { image-rendering: pixelated; width: 512px; display: block; cursor: crosshair; }
  #animEdit .an-sheet .mark { position: absolute; border: 2px solid var(--accent, #e0b84a); pointer-events: none; }
  #animEdit .an-foot { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  #animEdit .an-msg { flex: 1; font-size: 12px; color: var(--muted, #8b93a3); min-width: 24ch; }
  #animEdit .err { color: var(--bad, #ff7b72); } #animEdit .ok { color: var(--good, #7ee787); }`;

  const SHEET_D = 1536, TICKS = 60, MOST = 16;
  let E = null;  // the open panel
  let opening = 0;  // which open() is the latest: an earlier one still loading gives way

  function el(html) { const d = document.createElement('div'); d.innerHTML = html.trim(); return d.firstChild; }
  async function call(path, body) {
    const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-GSMap': '1' }, body: JSON.stringify(body) };
    try { const r = await fetch(path, opt); return await r.json(); }
    catch (e) { return { error: T('The editor stopped answering. Is it still running?') }; }
  }
  const copyOf = v => JSON.parse(JSON.stringify(v));
  const seconds = t => String(+(t / TICKS).toFixed(2));
  const length = a => a.frames.reduce((s, f) => s + f.ticks, 0);
  const clampTicks = v => Math.max(1, Math.min(65535, v));  // a frame waits at least a tick (tileanim.py)
  // Where a tile number points: sheet D, or char block 1-3.
  const sheetOf = v => v >= SHEET_D ? ['d', v - SHEET_D] : [String(Math.floor(v / 512) + 1), v % 512];
  const tileOf = (sheet, t) => sheet === 'd' ? SHEET_D + t : (+sheet - 1) * 512 + t;

  async function open(o) {
    if (E) close();
    const mine = ++opening;
    if (!document.getElementById('animEditStyle')) {
      const s = document.createElement('style'); s.id = 'animEditStyle'; s.textContent = STYLE; document.head.appendChild(s);
    }
    const d = await call(`/api/map/${encodeURIComponent(o.map)}/animations`);
    if (mine !== opening) return;  // opened again (or closed) meanwhile
    if (d.error) { failDialog(T('Animations'), d.error); return; }
    // A place without animations: one can be started, or another place's copied (tileanim.py).
    const create = !d.editable && d.start === null;
    if (!d.editable && !create) { failDialog(T('Animations'), d.start ? d.why + ' ' + d.start : d.why); return; }
    if (E) close();
    const old = document.getElementById('animEdit');
    if (old) old.remove();
    // gifs, seq, timers: by animation (the object), so they follow it when others are removed.
    E = { o, d, saved: copyOf(d.animations), anims: copyOf(d.animations), sel: 0, pick: null,
      gifs: new Map(), seq: new Map(), timers: new Map(), busy: false, create, own: false };
    const root = el(`<div id="animEdit"><div class="an">
      <div class="an-head"><h2>${esc(T('Tile animations of {what}', { what: o.title }))}</h2><span class="an-file" data-notr>${esc(d.file)}</span></div>
      <div class="an-notes"></div>
      <div class="an-body"><div class="an-list"></div><div class="an-main"></div></div>
      <div class="an-foot"><span class="an-msg"></span>
        <button data-a="cancel">${esc(T('Cancel'))}</button>
        <button class="primary" data-a="save">${esc(T('Save the animations'))}</button></div>
    </div></div>`);
    document.body.appendChild(root);
    E.root = root;
    root.addEventListener('click', onClick);
    root.addEventListener('change', onChange);
    window.addEventListener('keydown', onKey, true);
    drawNotes(); drawList(); drawMain();
    const first = root.querySelector('.an-item') || root.querySelector('[data-a=start]');
    if (first) first.focus();
    E.anims.forEach(preview);
    say(create ? T('Start an animation, or copy another place\'s.') : T('Pick an animation to change its frames.'));
  }

  // Who else shows these animations, and (a table another place's) giving this place its own.
  function drawNotes() {
    const box = E.root.querySelector('.an-notes'), d = E.d, name = n => (E.o.placeName && E.o.placeName(n)) || n;
    const notes = [];
    if (E.own) notes.push(esc(T('Saving gives this place its own copy of these animations; the other places keep theirs.')));
    else if (d.shared.length) {
      notes.push(esc(T('These animations are also {places}\'s: a change here shows there too.', {
        places: d.shared.slice(0, 8).map(name).join(', ') + (d.shared.length > 8 ? '…' : '') })));
      if (d.own) notes.push(`<button data-a="own" title="${esc(T('A copy of these animations, for this place alone'))}">${esc(T('Give this place its own animations'))}</button>`);
    }
    box.innerHTML = notes.map(n => `<div>${n}</div>`).join('');
    box.style.display = notes.length ? '' : 'none';
  }

  function close() {
    opening++;  // an open() still loading gives way too
    if (!E) return;
    window.removeEventListener('keydown', onKey, true);
    E.timers.forEach(t => clearTimeout(t));
    E.root.remove();
    E = null;
  }

  const dirty = () => E.own || JSON.stringify(E.anims) !== JSON.stringify(E.saved);
  function say(text, cls) {
    const m = E.root.querySelector('.an-msg');
    m.className = 'an-msg' + (cls ? ' ' + cls : '');
    m.textContent = text;
  }

  // Redraw `box` with `draw`, keeping focus on the same control (by its data- attributes),
  // and the pictures already shown (an <img data-src> takes the old one with that address).
  function redraw(box, draw) {
    const was = document.activeElement && box.contains(document.activeElement) ? document.activeElement : null;
    const sel = was && ['data-a', 'data-f', 'data-k', 'data-t', 'data-i'].filter(k => was.hasAttribute(k))
      .map(k => `[${k}="${CSS.escape(was.getAttribute(k))}"]`).join('');
    const imgs = new Map();
    box.querySelectorAll('img[src]').forEach(img => imgs.set(img.getAttribute('src'), img));
    const top = box.scrollTop;
    draw();
    box.querySelectorAll('img[data-src]').forEach(img => {
      const src = img.getAttribute('data-src'), old = imgs.get(src);
      if (old) { imgs.delete(src); img.replaceWith(old); } else { img.removeAttribute('data-src'); img.src = src; }
    });
    if (sel) {
      const now = box.querySelector(was.tagName.toLowerCase() + sel);
      if (now && !now.disabled) now.focus({ preventScroll: true });
    }
    box.scrollTop = top;  // a new preview's picture has no height yet: the list would jump to the top
  }

  // -- the list ------------------------------------------------------------------

  function drawList() {
    const list = E.root.querySelector('.an-list');
    redraw(list, () => {
      list.innerHTML = E.anims.map((a, i) => {
        const kept = a.rows !== null;
        const meta = kept ? T('Kept as it is written') : T('{n} frame(s), {s} s', { n: a.frames.length, s: seconds(length(a)) })
          + (a.loop === null ? ' · ' + T('plays once') : '');
        const g = E.gifs.get(a);
        return `<button class="an-item${i === E.sel ? ' on' : ''}" data-i="${i}">
          <span>${esc(T('Animation {id}', { id: a.id ?? '?' }))}${a.paused ? ` <span class="an-badge">${esc(T('waits for the story'))}</span>` : ''}</span>
          <span class="an-meta">${esc(meta)}</span>
          ${g && g.gif ? `<img data-src="${g.gif}" alt="">` : kept || !g ? '' : `<span class="an-meta">${esc(g.error || T('No block of this place shows it.'))}</span>`}
        </button>`;
      }).join('') + (E.anims.filter(a => a.rows === null).length && E.anims.length < MOST
        ? `<button data-a="add" title="${esc(T('A new animation, a copy of this one, to change'))}">${esc(T('Copy this animation'))}</button>` : '');
    });
  }

  // An animation's preview; answers to an earlier ask for the same one are dropped.
  function preview(a) {
    if (!a || a.rows !== null) return;
    const n = (E.seq.get(a) || 0) + 1, mine = E;
    E.seq.set(a, n);
    call(`/api/map/${encodeURIComponent(E.o.map)}/animations/preview`, { animation: { id: a.id, frames: a.frames, loop: a.loop } }).then(r => {
      if (E !== mine || E.seq.get(a) !== n || !E.anims.includes(a)) return;
      E.gifs.set(a, { gif: r.gif || null, error: r.error || null });
      const img = E.root.querySelector(`.an-item[data-i="${E.anims.indexOf(a)}"] img`);
      if (r.gif && img) img.src = r.gif; else drawList();
      if (E.anims[E.sel] === a) drawPreview();
    });
  }
  function previewSoon() {
    const a = E.anims[E.sel];
    if (!a) return;
    clearTimeout(E.timers.get(a));
    E.timers.set(a, setTimeout(() => { if (E) { E.timers.delete(a); preview(a); } }, 250));
  }

  // -- the chosen animation ------------------------------------------------------

  function drawPreview() {
    const box = E.root.querySelector('.an-prev');
    if (!box) return;
    const g = E.gifs.get(E.anims[E.sel]);
    if (!g) { box.innerHTML = ''; return; }
    box.innerHTML = g.gif ? `<img src="${g.gif}" alt="">`
      : `<span class="an-meta${g.error ? ' err' : ''}">${esc(g.error || T('No block of this place shows it.'))}</span>`;
    const img = box.querySelector('img');
    if (img) img.onload = () => img.style.setProperty('--w', img.naturalWidth);
  }

  function drawMain() {
    const main = E.root.querySelector('.an-main');
    const a = E.anims[E.sel];
    if (!a && E.create) {
      // No animations yet: start one, or copy another place's.
      const name = n => (E.o.placeName && E.o.placeName(n)) || n;
      main.innerHTML = `<div class="an-meta">${esc(T('This place has no animations.'))}</div>
        <div class="an-bar"><button class="primary" data-a="start">${esc(T('Start an animation'))}</button>
          <span class="an-meta">${esc(T('One frame, whose tiles you then pick.'))}</span></div>
        ${E.d.sources.length ? `<div class="an-bar"><span>${esc(T('Or copy another place\'s:'))}</span>
          <select data-f="from" data-notr>${E.d.sources.map(n => `<option value="${esc(n)}">${esc(name(n))}</option>`).join('')}</select>
          <button data-a="copyFrom">${esc(T('Copy its animations'))}</button></div>` : ''}`;
      return;
    }
    if (!a) { main.innerHTML = ''; return; }
    if (a.rows !== null) {
      main.innerHTML = `<div class="an-meta">${esc(T('This animation does something the panel can\'t show as frames, so it\'s kept as it is written.'))}</div>`;
      return;
    }
    const map = encodeURIComponent(E.o.map);
    // The tile picker is kept as it is (where its sheet is scrolled to), and drawn again in place.
    const keep = main.querySelector('.an-pickbox'), sheet = keep && keep.querySelector('.an-sheet');
    const scroll = [main.scrollTop, sheet ? sheet.scrollTop : 0, sheet ? sheet.scrollLeft : 0];
    if (keep) keep.remove();
    redraw(main, () => {
      main.innerHTML = `
      <div class="an-prev"></div>
      <div class="an-bar">
        <span>${esc(T('Speed'))}</span>
        <button data-a="slower" title="${esc(T('Every frame shown a quarter longer'))}">${esc(T('Slower'))}</button>
        <button data-a="faster" title="${esc(T('Every frame shown a quarter shorter'))}">${esc(T('Faster'))}</button>
        <span style="margin-left:10px">${esc(T('After the last frame'))}</span>
        <select data-f="loop">
          <option value="">${esc(T('stop'))}</option>
          ${a.frames.map((f, i) => `<option value="${i}"${a.loop === i ? ' selected' : ''}>${esc(T('start over from frame {n}', { n: i + 1 }))}</option>`).join('')}
        </select>
        ${E.anims.filter(x => x.rows === null).length > 1 ? `<button data-a="remove" style="margin-left:auto">${esc(T('Remove this animation'))}</button>` : ''}
      </div>
      ${a.paused ? `<div class="an-badge">${esc(T('This animation waits for the story to start it.'))}</div>` : ''}
      <table><tr><th>${esc(T('Frame'))}</th><th>${esc(T('Tiles it copies (click to pick others)'))}</th><th>${esc(T('Shown for'))}</th><th></th></tr>
      ${a.frames.map((f, i) => `<tr>
        <td>${i + 1}</td>
        <td>${f.copies.map((c, k) => `<button class="an-copy${E.pick && E.pick.f === i && E.pick.k === k ? ' on' : ''}${E.miss && E.miss.has(c) ? ' miss' : ''}" data-a="pick" data-f="${i}" data-k="${k}"
            title="${esc((E.miss && E.miss.has(c) ? T('Pick this again: the editor couldn\'t find where it goes in this place.') + ' ' : '') + T('{n} tile(s) from tile {from} to tile {to}', { n: c[1], from: c[0], to: c[2] }))}">
            <img data-src="/api/map/${map}/animation-copy.png?value=${c[0]}&count=${c[1]}&dest=${c[2]}" alt=""></button>`).join('')}</td>
        <td><input type="number" min="1" max="65535" data-t="${i}" value="${f.ticks}"> <span class="an-meta">${esc(T('60ths of a second ({s} s)', { s: seconds(f.ticks) }))}</span></td>
        <td style="white-space:nowrap">
          <button data-a="up" data-f="${i}" title="${esc(T('Earlier'))}"${i ? '' : ' disabled'}>↑</button>
          <button data-a="down" data-f="${i}" title="${esc(T('Later'))}"${i < a.frames.length - 1 ? '' : ' disabled'}>↓</button>
          <button data-a="dup" data-f="${i}" title="${esc(T('Copy this frame'))}">${esc(T('Copy'))}</button>
          <button data-a="del" data-f="${i}"${a.frames.length > 1 ? '' : ' disabled'}>${esc(T('Remove'))}</button>
        </td></tr>`).join('')}
      </table>
      <div class="an-pickbox"></div>`;
      if (keep) main.querySelector('.an-pickbox').replaceWith(keep);
    });
    if (sheet) { sheet.scrollTop = scroll[1]; sheet.scrollLeft = scroll[2]; }
    main.scrollTop = scroll[0];
    drawPreview();
    drawPick();
  }

  // -- picking tiles ---------------------------------------------------------------

  function drawPick() {
    const box = E.root.querySelector('.an-pickbox');
    if (!box) return;
    const a = E.anims[E.sel], p = E.pick;
    if (!p || !a.frames[p.f] || !a.frames[p.f].copies[p.k]) { box.innerHTML = ''; E.pick = null; return; }
    const c = a.frames[p.f].copies[p.k];
    const v = p.to ? c[2] : c[0];
    const [sheet, t] = sheetOf(v);
    p.sheet = p.sheet || sheet;
    const names = { d: T('Animation tiles (sheet D)'), 1: T('Tile sheet 1'), 2: T('Tile sheet 2'), 3: T('Tile sheet 3') };
    const sheets = E.d.sheets.filter(s => !p.to || s !== 'd');
    if (!sheets.includes(p.sheet)) p.sheet = sheets[0];
    const src = `/api/map/${encodeURIComponent(E.o.map)}/animation-sheet.png?which=${p.sheet}&dest=${c[2]}`;
    const bar = `<div class="an-bar">
        <span>${esc(p.to ? T('Frame {f}: pick the first tile it copies to', { f: p.f + 1 }) : T('Frame {f}: pick the first tile it copies from', { f: p.f + 1 }))}</span>
        <select data-f="pickTo"><option value="">${esc(T('The tiles it copies'))}</option><option value="1"${p.to ? ' selected' : ''}>${esc(T('Where they go'))}</option></select>
        <select data-f="sheet">${sheets.map(s => `<option value="${s}"${s === p.sheet ? ' selected' : ''}>${esc(names[s])}</option>`).join('')}</select>
        <span class="an-meta">${esc(T('{n} tile(s), left to right', { n: c[1] }))}</span>
        <button data-a="unpick" style="margin-left:auto">${esc(T('Done'))}</button>
      </div>`;
    // The same sheet: keep its picture (and where it's scrolled to), redraw the rest.
    let img = box.querySelector('.an-sheet img'), back = null;
    if (img && img.getAttribute('src') === src) {
      redraw(box.querySelector('.an-pick'), () => { box.querySelector('.an-pick > .an-bar').outerHTML = bar; });
    } else {
      // Another sheet's colours (the copy goes elsewhere) on the same sheet: scrolled where it was.
      if (img && img.dataset.which === p.sheet) back = [img.parentNode.scrollTop, img.parentNode.scrollLeft];
      box.innerHTML = `<div class="an-pick">${bar}<div class="an-sheet"><img src="${src}" data-which="${p.sheet}" alt=""></div></div>`;
      img = box.querySelector('img');
    }
    const marks = () => {
      if (!img.naturalWidth) return;
      const scale = 512 / img.naturalWidth, cols = Math.max(1, img.naturalWidth / 8);  // tiles a row: 32 most, 2 the blank map's
      img.style.height = img.naturalHeight * scale + 'px';
      if (back) { [img.parentNode.scrollTop, img.parentNode.scrollLeft] = back; back = null; }
      img.parentNode.querySelectorAll('.mark').forEach(m => m.remove());
      if (sheet === p.sheet) {
        for (let k = 0; k < c[1]; k++) {
          const tt = t + k, m = document.createElement('div');
          m.className = 'mark';
          Object.assign(m.style, { left: (tt % cols) * 8 * scale + 'px', top: Math.floor(tt / cols) * 8 * scale + 'px',
            width: 8 * scale - 4 + 'px', height: 8 * scale - 4 + 'px' });
          img.parentNode.appendChild(m);
        }
      }
      img.onclick = e => {
        if (!E || E.busy) return;
        const r = img.getBoundingClientRect();
        const tx = Math.floor((e.clientX - r.left) / (8 * scale)), ty = Math.floor((e.clientY - r.top) / (8 * scale));
        const tile = ty * cols + tx;
        if (tile + c[1] > (img.naturalWidth / 8) * (img.naturalHeight / 8)) return say(T('Not enough tiles there: pick one further up.'), 'err');
        const nv = tileOf(p.sheet, tile);
        if (p.to && nv >= SHEET_D) return;
        if (p.to) c[2] = nv; else c[0] = nv;
        if (E.miss) E.miss.delete(c);  // picked again
        changed();
      };
    };
    if (img.complete && img.naturalWidth) marks(); else img.onload = marks;
  }

  function changed(table = true) {
    drawList(); if (table) drawMain(); previewSoon();
    say(dirty() ? T('Save the animations to use them.') : T('No changes yet.'));
  }

  // -- actions ---------------------------------------------------------------------

  async function onClick(e) {
    if (!E) return;
    const b = e.target.closest('button[data-a]');
    if (b && b.dataset.a === 'cancel') {
      if (dirty() && !b.dataset.sure) { b.dataset.sure = '1'; b.textContent = T('Leave without saving?'); return; }
      return close();
    }
    if (E.busy) return;  // saving
    const item = e.target.closest('.an-item');
    if (item) { E.sel = +item.dataset.i; E.pick = null; drawList(); drawMain(); return; }
    if (!b) return;
    const act = b.dataset.a, a = E.anims[E.sel], f = +b.dataset.f, p = E.pick;
    if (act === 'save') return save();
    if (act === 'own') {
      E.own = true; drawNotes();
      return say(T('Save to give this place its own animations.'));
    }
    if (act === 'start') {
      // One animation, one frame copying tile 0 onto itself (no change) until its tiles are picked.
      const sheets = E.d.sheets || [];
      E.anims = [{ id: 0, paused: false, frames: [{ copies: [[0, 1, 0]], ticks: 30 }], loop: 0, rows: null }];
      E.sel = 0; E.pick = { f: 0, k: 0, to: false, sheet: sheets.includes('d') ? 'd' : sheets[0] };
      changed();
      return say(T('Pick the tiles the first frame copies, then where they go.'));
    }
    if (act === 'copyFrom') {
      const n = E.root.querySelector('[data-f=from]').value, mine = E;
      E.busy = true; b.disabled = true;
      const r = await call(`/api/map/${encodeURIComponent(n)}/animations?for=${encodeURIComponent(E.o.map)}`);
      if (E !== mine) return;
      E.busy = false; b.disabled = false;
      if (r.error || !r.editable) return say(r.error || r.why, 'err');
      if (!r.animations.length) return say(T('That place has no animations to copy.'), 'err');
      // Matched to this place's tiles by their pixels (tileanim.adapt): this place may number them otherwise.
      const fit = r.adapted || { animations: r.animations, matched: 0, unmatched: 0 };
      E.anims = copyOf(fit.animations); E.sel = 0; E.pick = null;
      // The copies to pick again, marked in the frame list until they are.
      E.miss = new Set((fit.missing || []).map(([i, f, k]) => E.anims[i] && E.anims[i].frames[f] && E.anims[i].frames[f].copies[k]).filter(Boolean));
      changed();
      E.anims.forEach(preview);
      const place = (E.o.placeName && E.o.placeName(n)) || n;
      if (fit.unmatched) {
        return say(T('These are {place}\'s animations. {n} of their copies use tiles this place doesn\'t have, or has in more than one spot: pick those again, then save.',
          { place, n: fit.unmatched }), 'err');
      }
      if (fit.matched) {
        return say(T('These are {place}\'s animations, moved onto this place\'s own tiles where it numbers them otherwise: save to give this place a copy.', { place }));
      }
      return say(T('These are {place}\'s animations: save to give this place a copy.', { place }));
    }
    if (act === 'add') {
      const used = new Set(E.anims.map(x => x.id));
      const id = [...Array(MOST).keys()].find(n => !used.has(n));
      if (id === undefined) return say(T('The game runs at most 16 animations in a place.'), 'err');
      const src = a.rows === null ? a : E.anims.find(x => x.rows === null);
      // A new animation doesn't wait for the story, whatever the one it copies does.
      E.anims.push({ id, paused: false, frames: copyOf(src.frames), loop: src.loop, rows: null });
      E.sel = E.anims.length - 1; E.pick = null;
      changed();  // its preview comes with it
      return say(T('Animation {id} is a copy: pick the tiles it copies to, or it draws over the same ones.', { id }));
    }
    if (act === 'remove') { E.anims.splice(E.sel, 1); E.sel = 0; E.pick = null; return changed(); }
    if (act === 'slower' || act === 'faster') {
      // At least a tick longer or shorter each time, and never under one.
      a.frames.forEach(fr => {
        fr.ticks = act === 'slower' ? clampTicks(Math.max(fr.ticks + 1, Math.round(fr.ticks * 1.25)))
          : clampTicks(Math.min(fr.ticks - 1, Math.round(fr.ticks * 0.8)));
      });
      return changed();
    }
    // Frames moved, copied or removed: the frame it starts over from and the copy being picked follow.
    if (act === 'up' || act === 'down') {
      const to = f + (act === 'up' ? -1 : 1);
      [a.frames[f], a.frames[to]] = [a.frames[to], a.frames[f]];
      if (a.loop === f) a.loop = to; else if (a.loop === to) a.loop = f;
      if (p && p.f === f) p.f = to; else if (p && p.f === to) p.f = f;
      return changed();
    }
    if (act === 'dup') {
      a.frames.splice(f + 1, 0, copyOf(a.frames[f]));
      if (a.loop !== null && a.loop > f) a.loop++;
      if (p && p.f > f) p.f++;
      return changed();
    }
    if (act === 'del') {
      a.frames.splice(f, 1);
      if (a.loop !== null) a.loop = a.loop > f ? a.loop - 1 : Math.min(a.loop, a.frames.length - 1);
      if (p && p.f === f) E.pick = null; else if (p && p.f > f) p.f--;
      return changed();
    }
    if (act === 'pick') { E.pick = { f, k: +b.dataset.k, to: false }; drawMain(); return; }
    if (act === 'unpick') { E.pick = null; drawMain(); }
  }

  function onChange(e) {
    if (!E || E.busy) return;
    const t = e.target, a = E.anims[E.sel];
    if (t.dataset.t !== undefined) {
      // Only this row's length changes: the table stays as it is (and where Enter or Tab left focus).
      const v = clampTicks(Math.round(+t.value) || 1);
      a.frames[+t.dataset.t].ticks = v;
      t.value = v;
      const note = t.parentNode.querySelector('.an-meta');
      if (note) note.textContent = T('60ths of a second ({s} s)', { s: seconds(v) });
      return changed(false);
    }
    if (t.dataset.f === 'loop') { a.loop = t.value === '' ? null : +t.value; return changed(); }
    if (t.dataset.f === 'sheet') { E.pick.sheet = t.value; return drawPick(); }
    if (t.dataset.f === 'pickTo') { E.pick.to = !!t.value; E.pick.sheet = null; return drawPick(); }
  }

  async function save() {
    if (E.busy) return;
    if (!dirty()) return close();
    const mine = E, o = E.o, button = E.root.querySelector('[data-a=save]');
    E.busy = true; button.disabled = true;
    say(T('Saving…'));
    const r = await call(`/api/map/${encodeURIComponent(o.map)}/animations/save`, { animations: E.anims, own: E.own });
    if (E === mine) { E.busy = false; button.disabled = false; }
    if (r.error) { if (E === mine) say(r.error, 'err'); return; }
    if (E === mine) close();
    if (o.saved) o.saved(r);  // saved even when the panel was closed meanwhile
  }

  function onKey(e) {
    if (!E) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); E.root.querySelector('[data-a=cancel]').click(); }
  }

  window.AnimationEditor = { open, close };
})();
