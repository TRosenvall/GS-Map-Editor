// The Animations panel: a place's tile animations (gsmap/tileanim.py), the
// tiles copied over others while it's shown (water, torches, waterfalls).
// Each animation is a list of frames: the tiles a frame copies, and how long
// it's shown (the game counts 60ths of a second). Each one's preview moves at
// the game's speed.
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

  function el(html) { const d = document.createElement('div'); d.innerHTML = html.trim(); return d.firstChild; }
  async function call(path, body) {
    const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-GSMap': '1' }, body: JSON.stringify(body) };
    try { const r = await fetch(path, opt); return await r.json(); }
    catch (e) { return { error: T('The editor stopped answering. Is it still running?') }; }
  }
  const copyOf = v => JSON.parse(JSON.stringify(v));
  const seconds = t => (t / TICKS).toFixed(t % TICKS ? 2 : 0).replace(/\.?0+$/, '') || '0';
  const length = a => a.frames.reduce((s, f) => s + f.ticks, 0);
  // Where a tile number points: sheet D, or char block 1-3.
  const sheetOf = v => v >= SHEET_D ? ['d', v - SHEET_D] : [String(Math.floor(v / 512) + 1), v % 512];
  const tileOf = (sheet, t) => sheet === 'd' ? SHEET_D + t : (+sheet - 1) * 512 + t;

  async function open(o) {
    if (E) close();
    if (!document.getElementById('animEditStyle')) {
      const s = document.createElement('style'); s.id = 'animEditStyle'; s.textContent = STYLE; document.head.appendChild(s);
    }
    const d = await call(`/api/map/${encodeURIComponent(o.map)}/animations`);
    if (d.error) { failDialog(T('Animations'), d.error); return; }
    if (!d.editable) { failDialog(T('Animations'), d.why); return; }
    E = { o, d, saved: copyOf(d.animations), anims: copyOf(d.animations), sel: 0, pick: null, gifs: {}, timer: null };
    const notes = [];
    if (d.shared.length) notes.push(T('These animations are also {places}\'s: a change here shows there too.', {
      places: d.shared.slice(0, 8).map(n => (o.placeName && o.placeName(n)) || n).join(', ') + (d.shared.length > 8 ? '…' : '') }));
    const root = el(`<div id="animEdit"><div class="an">
      <div class="an-head"><h2>${esc(T('Tile animations of {what}', { what: o.title }))}</h2><span class="an-file" data-notr>${esc(d.file)}</span></div>
      ${notes.length ? `<div class="an-notes">${notes.map(n => `<div>${esc(n)}</div>`).join('')}</div>` : ''}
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
    drawList(); drawMain();
    E.anims.forEach((a, i) => preview(i));
    say(T('Pick an animation to change its frames.'));
  }

  function close() {
    if (!E) return;
    window.removeEventListener('keydown', onKey, true);
    clearTimeout(E.timer);
    E.root.remove();
    E = null;
  }

  const dirty = () => JSON.stringify(E.anims) !== JSON.stringify(E.saved);
  function say(text, cls) {
    const m = E.root.querySelector('.an-msg');
    m.className = 'an-msg' + (cls ? ' ' + cls : '');
    m.textContent = text;
  }

  // -- the list ------------------------------------------------------------------

  function drawList() {
    const list = E.root.querySelector('.an-list');
    list.innerHTML = E.anims.map((a, i) => {
      const kept = a.rows !== null;
      const meta = kept ? T('Kept as it is written') : T('{n} frame(s), {s} s', { n: a.frames.length, s: seconds(length(a)) })
        + (a.loop === null ? ' · ' + T('plays once') : '');
      return `<button class="an-item${i === E.sel ? ' on' : ''}" data-i="${i}">
        <span>${esc(T('Animation {id}', { id: a.id ?? '?' }))}${a.paused ? ` <span class="an-badge">${esc(T('waits for the story'))}</span>` : ''}</span>
        <span class="an-meta">${esc(meta)}</span>
        ${E.gifs[i] ? `<img src="${E.gifs[i]}" alt="">` : kept ? '' : `<span class="an-meta">${esc(T('No block of this place shows it.'))}</span>`}
      </button>`;
    }).join('') + (E.anims.filter(a => a.rows === null).length && E.anims.length < MOST
      ? `<button data-a="add" title="${esc(T('A new animation, a copy of this one, to change'))}">${esc(T('Copy this animation'))}</button>` : '');
  }

  function preview(i) {
    const a = E.anims[i];
    if (!a || a.rows !== null) return;
    call(`/api/map/${encodeURIComponent(E.o.map)}/animations/preview`, { animation: { frames: a.frames, loop: a.loop } }).then(r => {
      if (!E || E.anims[i] !== a) return;
      E.gifs[i] = r.gif || null;
      const item = E.root.querySelector(`.an-item[data-i="${i}"]`);
      if (item) {
        const img = item.querySelector('img');
        if (r.gif && img) img.src = r.gif;
        else drawList();
      }
      if (i === E.sel) drawPreview();
    });
  }
  function previewSoon() { clearTimeout(E.timer); const i = E.sel; E.timer = setTimeout(() => preview(i), 250); }

  // -- the chosen animation ------------------------------------------------------

  function drawPreview() {
    const box = E.root.querySelector('.an-prev');
    if (!box) return;
    const g = E.gifs[E.sel];
    box.innerHTML = g ? `<img src="${g}" alt="">` : `<span class="an-meta">${esc(T('No block of this place shows it.'))}</span>`;
    const img = box.querySelector('img');
    if (img) img.onload = () => img.style.setProperty('--w', img.naturalWidth);
  }

  function drawMain() {
    const main = E.root.querySelector('.an-main');
    const a = E.anims[E.sel];
    if (!a) { main.innerHTML = ''; return; }
    if (a.rows !== null) {
      main.innerHTML = `<div class="an-meta">${esc(T('This animation does something the panel can\'t show as frames, so it\'s kept as it is written.'))}</div>`;
      return;
    }
    const map = encodeURIComponent(E.o.map);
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
        <td>${f.copies.map((c, k) => `<button class="an-copy${E.pick && E.pick.f === i && E.pick.k === k ? ' on' : ''}" data-a="pick" data-f="${i}" data-k="${k}"
            title="${esc(T('{n} tile(s) from tile {from} to tile {to}', { n: c[1], from: c[0], to: c[2] }))}">
            <img src="/api/map/${map}/animation-copy.png?value=${c[0]}&count=${c[1]}&dest=${c[2]}" alt=""></button>`).join('')}</td>
        <td><input type="number" min="0" max="65535" data-t="${i}" value="${f.ticks}"> <span class="an-meta">${esc(T('60ths of a second ({s} s)', { s: seconds(f.ticks) }))}</span></td>
        <td style="white-space:nowrap">
          <button data-a="up" data-f="${i}" title="${esc(T('Earlier'))}"${i ? '' : ' disabled'}>↑</button>
          <button data-a="down" data-f="${i}" title="${esc(T('Later'))}"${i < a.frames.length - 1 ? '' : ' disabled'}>↓</button>
          <button data-a="dup" data-f="${i}" title="${esc(T('Copy this frame'))}">${esc(T('Copy'))}</button>
          <button data-a="del" data-f="${i}"${a.frames.length > 1 ? '' : ' disabled'}>${esc(T('Remove'))}</button>
        </td></tr>`).join('')}
      </table>
      <div class="an-pickbox"></div>`;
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
    box.innerHTML = `<div class="an-pick">
      <div class="an-bar">
        <span>${esc(p.to ? T('Frame {f}: pick the first tile it copies to', { f: p.f + 1 }) : T('Frame {f}: pick the first tile it copies from', { f: p.f + 1 }))}</span>
        <select data-f="pickTo"><option value="">${esc(T('The tiles it copies'))}</option><option value="1"${p.to ? ' selected' : ''}>${esc(T('Where they go'))}</option></select>
        <select data-f="sheet">${sheets.map(s => `<option value="${s}"${s === p.sheet ? ' selected' : ''}>${esc(names[s])}</option>`).join('')}</select>
        <span class="an-meta">${esc(T('{n} tile(s), left to right', { n: c[1] }))}</span>
        <button data-a="unpick" style="margin-left:auto">${esc(T('Done'))}</button>
      </div>
      <div class="an-sheet"><img src="/api/map/${encodeURIComponent(E.o.map)}/animation-sheet.png?which=${p.sheet}&dest=${c[2]}" alt=""></div>
    </div>`;
    const img = box.querySelector('img');
    img.onload = () => {
      const scale = 512 / img.naturalWidth;
      img.style.height = img.naturalHeight * scale + 'px';
      if (sheet === p.sheet) {
        for (let k = 0; k < c[1]; k++) {
          const tt = t + k, m = document.createElement('div');
          m.className = 'mark';
          Object.assign(m.style, { left: (tt % 32) * 8 * scale + 'px', top: Math.floor(tt / 32) * 8 * scale + 'px',
            width: 8 * scale - 4 + 'px', height: 8 * scale - 4 + 'px' });
          img.parentNode.appendChild(m);
        }
      }
      img.onclick = e => {
        const r = img.getBoundingClientRect();
        const tx = Math.floor((e.clientX - r.left) / (8 * scale)), ty = Math.floor((e.clientY - r.top) / (8 * scale));
        const tile = ty * 32 + tx;
        if (tile + c[1] > (img.naturalWidth / 8) * (img.naturalHeight / 8)) return say(T('Not enough tiles there: pick one further up.'), 'err');
        const nv = tileOf(p.sheet, tile);
        if (p.to && nv >= SHEET_D) return;
        if (p.to) c[2] = nv; else c[0] = nv;
        changed();
      };
    };
  }

  function changed() {
    drawList(); drawMain(); previewSoon();
    say(dirty() ? T('Save the animations to use them.') : T('No changes yet.'));
  }

  // -- actions ---------------------------------------------------------------------

  async function onClick(e) {
    const item = e.target.closest('.an-item');
    if (item) { E.sel = +item.dataset.i; E.pick = null; drawList(); drawMain(); return; }
    const b = e.target.closest('button[data-a]');
    if (!b || !E) return;
    const act = b.dataset.a, a = E.anims[E.sel], f = +b.dataset.f;
    if (act === 'cancel') {
      if (dirty() && !b.dataset.sure) { b.dataset.sure = '1'; b.textContent = T('Leave without saving?'); return; }
      return close();
    }
    if (act === 'save') return save();
    if (act === 'add') {
      const used = new Set(E.anims.map(x => x.id));
      const id = [...Array(MOST).keys()].find(n => !used.has(n));
      if (id === undefined) return say(T('The game runs at most 16 animations in a place.'), 'err');
      const src = a.rows === null ? a : E.anims.find(x => x.rows === null);
      E.anims.push({ id, paused: false, frames: copyOf(src.frames), loop: src.loop, rows: null });
      E.sel = E.anims.length - 1; E.pick = null;
      changed(); preview(E.sel);
      return say(T('Animation {id} is a copy: pick the tiles it copies to, or it draws over the same ones.', { id }));
    }
    if (act === 'remove') { E.anims.splice(E.sel, 1); E.gifs = {}; E.sel = 0; E.pick = null; changed(); E.anims.forEach((x, i) => preview(i)); return; }
    if (act === 'slower' || act === 'faster') {
      const k = act === 'slower' ? 1.25 : 0.8;
      a.frames.forEach(fr => { if (fr.ticks) fr.ticks = Math.max(1, Math.min(65535, Math.round(fr.ticks * k) || 1)); });
      return changed();
    }
    if (act === 'up' || act === 'down') {
      const to = f + (act === 'up' ? -1 : 1);
      [a.frames[f], a.frames[to]] = [a.frames[to], a.frames[f]];
      if (a.loop === f) a.loop = to; else if (a.loop === to) a.loop = f;
      E.pick = null;
      return changed();
    }
    if (act === 'dup') {
      a.frames.splice(f + 1, 0, copyOf(a.frames[f]));
      if (a.loop !== null && a.loop > f) a.loop++;
      return changed();
    }
    if (act === 'del') {
      a.frames.splice(f, 1);
      if (a.loop !== null) a.loop = a.loop > f ? a.loop - 1 : Math.min(a.loop, a.frames.length - 1);
      E.pick = null;
      return changed();
    }
    if (act === 'pick') { E.pick = { f, k: +b.dataset.k, to: false }; drawMain(); return; }
    if (act === 'unpick') { E.pick = null; drawMain(); }
  }

  function onChange(e) {
    const t = e.target, a = E.anims[E.sel];
    if (t.dataset.t !== undefined) {
      const v = Math.max(0, Math.min(65535, Math.round(+t.value) || 0));
      a.frames[+t.dataset.t].ticks = v;
      return changed();
    }
    if (t.dataset.f === 'loop') { a.loop = t.value === '' ? null : +t.value; return changed(); }
    if (t.dataset.f === 'sheet') { E.pick.sheet = t.value; return drawPick(); }
    if (t.dataset.f === 'pickTo') { E.pick.to = !!t.value; E.pick.sheet = null; return drawPick(); }
  }

  async function save() {
    if (!dirty()) return close();
    say(T('Saving…'));
    const r = await call(`/api/map/${encodeURIComponent(E.o.map)}/animations/save`, { animations: E.anims });
    if (r.error) return say(r.error, 'err');
    const o = E.o;
    close();
    if (o.saved) o.saved(r);
  }

  function onKey(e) {
    if (!E) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); E.root.querySelector('[data-a=cancel]').click(); }
  }

  window.AnimationEditor = { open, close };
})();
