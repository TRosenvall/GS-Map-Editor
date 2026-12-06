// The Sprites page: every field sprite with pictures (gsmap/sprites.py). Pick one
// to see its pictures; save them to draw on elsewhere, bring a picture back in
// (matched to the game's 224 sprite colours), or swap colours.
const $ = s => document.querySelector(s);
const P = { list: [], names: {}, palette: [], sel: null, info: null, sheet: null, swaps: {}, pick: null, incoming: null,
            frame: null, importFrame: null };
const COLS = 8, ZOOM = 2;

function status(h) { $('#status').innerHTML = h; }
async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-GSMap': '1' }, body: JSON.stringify(body) };
  try { const r = await fetch(path, opt); return await r.json(); }
  catch (e) { return { error: T('The editor stopped answering. Is it still running?') }; }
}
const loadImage = src => new Promise((ok, fail) => { const i = new Image(); i.onload = () => ok(i); i.onerror = fail; i.src = src; });
const readFile = f => new Promise(r => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(f); });
const hex = c => '#' + c.map(v => v.toString(16).padStart(2, '0')).join('');

// The game's name for a sprite where the source gives one, else its row's.
function title(s) {
  if (s.label) return s.label;
  const n = P.names[s.id];
  if (n) return n;
  return s.name.replace(/^SPR_/, '').split('_').map(w => w.charAt(0) + w.slice(1).toLowerCase()).join(' ');
}

function drawList() {
  const q = $('#find').value.trim().toLowerCase();
  const box = $('#list');
  box.innerHTML = '';
  for (const s of P.list) {
    if (q && !title(s).toLowerCase().includes(q) && !s.name.toLowerCase().includes(q) && String(s.id) !== q) continue;
    const el = document.createElement('div');
    el.className = 's' + ((C.on ? C.ids.includes(s.id) : s.id === P.sel) ? ' on' : '');
    el.innerHTML = `<img loading="lazy" alt="" src="/api/sprite/${s.id}/frame/0.png?t=${P.stamp}"><span data-notr>${esc(title(s))}</span>`;
    el.title = `${title(s)} · ${s.width}×${s.height}`;
    el.onclick = () => C.on ? cmpPick(s.id) : select(s.id);
    box.appendChild(el);
  }
}

// The strip laid out COLS pictures to a row, each numbered; `picked` is outlined,
// and onPick(n) is called when a picture is clicked.
function sheetCanvas(img, w, h, frames, picked = null, onPick = null) {
  const rows = Math.ceil(frames / COLS), cv = document.createElement('canvas');
  cv.width = Math.min(frames, COLS) * w * ZOOM; cv.height = rows * h * ZOOM;
  cv.className = 'sheet';
  const ctx = cv.getContext('2d');
  ctx.imageSmoothingEnabled = false;
  for (let f = 0; f < frames; f++) {
    const x = (f % COLS) * w * ZOOM, y = Math.floor(f / COLS) * h * ZOOM;
    ctx.drawImage(img, 0, f * h, w, h, x, y, w * ZOOM, h * ZOOM);
    ctx.fillStyle = '#fff6'; ctx.font = '10px system-ui'; ctx.fillText(f, x + 2, y + 10);
    if (f === picked) { ctx.strokeStyle = '#e0b84a'; ctx.lineWidth = 2; ctx.strokeRect(x + 1, y + 1, w * ZOOM - 2, h * ZOOM - 2); }
  }
  if (onPick) {
    cv.style.cursor = 'pointer';
    cv.title = T('Click a picture to draw on it, bring in a new one for it or copy it.');
    cv.onclick = e => {
      const r = cv.getBoundingClientRect(), sx = cv.width / r.width, sy = cv.height / r.height;
      const col = Math.floor((e.clientX - r.left) * sx / (w * ZOOM)), row = Math.floor((e.clientY - r.top) * sy / (h * ZOOM));
      const n = row * COLS + col;
      if (col < COLS && n < frames) onPick(n);
    };
  }
  return cv;
}

// The strip with colours swapped, as the game would show it.
function recoloured(img) {
  const cv = document.createElement('canvas');
  cv.width = img.width; cv.height = img.height;
  const ctx = cv.getContext('2d');
  ctx.drawImage(img, 0, 0);
  const swaps = Object.entries(P.swaps);
  if (!swaps.length) return cv;
  const d = ctx.getImageData(0, 0, cv.width, cv.height), px = d.data;
  const map = new Map(swaps.map(([a, b]) => [P.palette[a].join(), P.palette[b]]));
  for (let i = 0; i < px.length; i += 4) {
    if (!px[i + 3]) continue;
    const to = map.get(`${px[i]},${px[i + 1]},${px[i + 2]}`);
    if (to) { px[i] = to[0]; px[i + 1] = to[1]; px[i + 2] = to[2]; }
  }
  ctx.putImageData(d, 0, 0);
  return cv;
}

async function select(id) {
  if (id !== P.sel) P.frame = null;
  P.sel = id; P.swaps = {}; P.pick = null; P.incoming = null; P.importFrame = null;
  drawList();
  const info = await api(`/api/sprite/${id}`);
  if (info.error) return status(`<span class="err">${esc(info.error)}</span>`);
  P.info = info;
  P.sheet = await loadImage(`/api/sprite/${id}/sheet.png?t=${Date.now()}`);
  drawDetail();
  status(T('{w}×{h} pixels a picture, {n} pictures.', { w: info.width, h: info.height, n: info.frames }));
}

function drawDetail() {
  const i = P.info, d = $('#detail');
  const others = i.users.filter(u => u !== i.name);
  d.innerHTML = `
    <h2 data-notr>${esc(title(P.list.find(s => s.id === i.id) || i))}</h2>
    <div class="muted">${esc(T('{w}×{h} pixels a picture, {n} pictures.', { w: i.width, h: i.height, n: i.frames }))}
      <span data-notr>${esc(i.file)}</span></div>
    ${others.length ? `<div class="warn">${esc(T('These pictures also draw: {names}. Changing them changes those too.', { names: others.join(', ') }))}</div>` : ''}
    <div class="row">
      <button id="exportBtn" title="${esc(T('Save these pictures as a PNG to draw on in any art program'))}">${esc(T('Save the pictures…'))}</button>
      <button id="importBtn" title="${esc(T('Bring in a picture drawn for this sprite: the same layout, or the same drawn 2, 3 or more times bigger'))}">${esc(T('Bring in a picture…'))}</button>
      <button id="recolourBtn" title="${esc(T('Swap one of this sprite\'s colours for another of the game\'s'))}">${esc(T('Change colours…'))}</button>
      ${P.canAdd ? `<button id="copyBtn" title="${esc(T('A new sprite of this size, starting as a copy of these pictures and animations, for you to change'))}">${esc(T('New sprite from this one…'))}</button>` : ''}
    </div>
    <div id="work"></div>
    <div id="anim"></div>
    <div class="row" id="frameRow"></div>
    <div id="sheetBox"></div>`;
  redrawSheet();
  $('#exportBtn').onclick = exportSheet;
  $('#importBtn').onclick = () => bringIn(null);
  $('#recolourBtn').onclick = drawRecolour;
  if ($('#copyBtn')) $('#copyBtn').onclick = drawCopy;
  loadAnimations();
}

function bringIn(frame) { P.importFrame = frame; $('#file').value = ''; $('#file').click(); }

// What can be done with the picked picture, and with the strip's last one.
function drawFrameRow() {
  const i = P.info, row = $('#frameRow');
  if (!row) return;
  const f = P.frame;
  row.innerHTML = (f == null
    ? `<span class="muted">${esc(T('Click a picture to draw on it, bring in a new one for it or copy it.'))}</span>`
    : `<b>${esc(T('Picture {n}', { n: f }))}</b>
       <button id="frameDraw" class="primary" title="${esc(T('Draw on this picture here, in the game\'s colours'))}">${esc(T('Draw on this picture…'))}</button>
       <button id="frameIn" title="${esc(T('Bring in a picture for this one only, {w}×{h} pixels (or drawn bigger)', { w: i.width, h: i.height }))}">${esc(T('Bring in this picture…'))}</button>
       <button id="frameCopy" title="${esc(T('Add a copy of this picture after the last, to draw over and use in the animations'))}">${esc(T('Copy it to the end'))}</button>`)
    + `<button id="frameDrop" style="margin-left:auto" title="${esc(T('Take the last picture away, when no animation shows it'))}"${i.frames < 2 ? ' disabled' : ''}>${esc(T('Remove the last picture'))}</button>`;
  if ($('#frameDraw')) $('#frameDraw').onclick = () => drawPicture(f);
  if ($('#frameIn')) $('#frameIn').onclick = () => bringIn(f);
  if ($('#frameCopy')) $('#frameCopy').onclick = async () => {
    const r = await api(`/api/sprite/${P.sel}/add-picture`, { copy: f });
    if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
    P.frame = P.info.frames;
    await changed(T('Picture {n} added: animations show it as picture {p}. Undo in the place editor takes it back.', { n: P.info.frames, p: r.picture }));
  };
  $('#frameDrop').onclick = async () => {
    const r = await api(`/api/sprite/${P.sel}/remove-picture`, {});
    if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
    if (P.frame != null && P.frame >= P.info.frames - 1) P.frame = null;
    await changed(T('Picture {n} taken away. Undo in the place editor puts it back.', { n: r.picture }));
  };
}

// One picture in the pixel editor (static/pixeledit.js), in the 224 colours.
async function drawPicture(f) {
  const id = P.sel, r = await api(`/api/sprite/${id}/pixels/${f}`);
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  const others = r.users.filter(u => u !== P.info.name);
  PixelEditor.open({
    title: T('Picture {n} of {name}', { n: f, name: title(P.list.find(s => s.id === id) || P.info) }),
    note: others.length ? esc(T('These pictures also draw: {names}. Changing them changes those too.', { names: others.join(', ') })) : '',
    width: r.width, height: r.height, palette: r.palette, storage: r.pixels, clear: r.transparent, flips: true,
    save: async pixels => {
      const s = await api(`/api/sprite/${id}/pixels/${f}`, { pixels });
      if (s.error) return s;
      P.frame = f;
      if (P.sel === id) await changed(T('Picture {n} saved. Undo in the place editor takes it back.', { n: f }));
      return s;
    },
  });
}

async function exportSheet() {
  const r = await api(`/api/sprite/${P.sel}/export`, {});
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  status(`${esc(T('Saved to {path}.', { path: r.path }))} <button id="revealBtn">${esc(localWords(T('Show in Finder')))}</button>`);
  $('#revealBtn').onclick = () => api('/api/reveal', { path: r.path });
}

// ---- bringing a picture in --------------------------------------------------------

$('#file').onchange = async () => {
  const f = $('#file').files[0];
  if (!f || P.sel == null) return;
  document.body.classList.add('busy');
  const png = await readFile(f);
  const r = await api(`/api/sprite/${P.sel}/preview`, { png, frame: P.importFrame });
  document.body.classList.remove('busy');
  const work = $('#work');
  if (r.error) { work.innerHTML = `<div class="panel err">${esc(r.error)}</div>`; return; }
  P.incoming = png;
  const i = P.info, after = await loadImage(r.png);
  const far = r.closeness > 24, shownFrames = i.frames + (r.added || 0);
  // The pictures that change: the one brought in, or the strip's first rows and any added.
  const one = P.importFrame;
  work.innerHTML = `<div class="panel">
    <div><b>${esc(one == null ? T('As the game will show it') : T('Picture {n}, as the game will show it', { n: one }))}</b> · <span class="muted">${esc(r.scale > 1
      ? T('Shrunk from {s} times bigger; {n} of the game\'s colours.', { s: r.scale, n: r.colours })
      : T('{n} of the game\'s colours.', { n: r.colours }))}</span></div>
    ${r.added ? `<div class="warn">${esc(T('{n} new pictures are added after the last; use them in the animations by number.', { n: r.added }))}</div>` : ''}
    ${far ? `<div class="warn">${esc(T('Some colours are far from any the game\'s sprites have, so they look different here. Drawing with the colours from Save the pictures… keeps them exact.'))}</div>` : ''}
    <div class="compare"><figure><figcaption>${esc(T('Now'))}</figcaption><div id="cmpNow"></div></figure>
      <figure><figcaption>${esc(T('After'))}</figcaption><div id="cmpAfter"></div></figure></div>
    <div class="row"><button class="primary" id="useBtn">${esc(T('Use this picture'))}</button><button id="cancelBtn">${esc(T('Cancel'))}</button></div></div>`;
  if (one != null) {
    $('#cmpNow').appendChild(frameCanvas(P.sheet, i.width, i.height, one));
    $('#cmpAfter').appendChild(frameCanvas(after, i.width, i.height, one));
  } else {
    $('#cmpNow').appendChild(sheetCanvas(P.sheet, i.width, i.height, Math.min(i.frames, COLS * 2)));
    $('#cmpAfter').appendChild(sheetCanvas(after, i.width, i.height, r.added ? shownFrames : Math.min(shownFrames, COLS * 2)));
  }
  $('#cancelBtn').onclick = () => { work.innerHTML = ''; P.incoming = null; };
  $('#useBtn').onclick = useIncoming;
};

async function useIncoming() {
  document.body.classList.add('busy');
  const r = await api(`/api/sprite/${P.sel}/replace`, { png: P.incoming, frame: P.importFrame });
  document.body.classList.remove('busy');
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  await changed(T('New pictures saved. Undo in the place editor takes them back.'));
}

// One picture of a strip, three times its size.
function frameCanvas(img, w, h, n) {
  const cv = document.createElement('canvas');
  cv.width = w * 3; cv.height = h * 3; cv.className = 'sheet';
  const ctx = cv.getContext('2d');
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(img, 0, n * h, w, h, 0, 0, cv.width, cv.height);
  return cv;
}

async function changed(message) {
  P.stamp = Date.now();
  await select(P.sel);
  status(`<span class="ok">${esc(message)}</span>`);
}

// ---- colours --------------------------------------------------------------------------

async function drawRecolour() {
  const info = await api(`/api/sprite/${P.sel}`);
  if (info.error) return status(`<span class="err">${esc(info.error)}</span>`);
  const used = Object.entries(info.colours).sort((a, b) => b[1] - a[1]).map(([c]) => +c);
  const work = $('#work');
  work.innerHTML = `<div class="panel">
    <div><b>${esc(T('This sprite\'s colours'))}</b> · <span class="muted">${esc(T('Click one, then the colour to use instead.'))}</span></div>
    <div class="swatches" id="used"></div>
    <div id="pickBox" hidden><div class="muted" id="pickWhat"></div><div id="palette"></div></div>
    <div class="row"><button class="primary" id="saveColours" disabled>${esc(T('Save colours'))}</button><button id="resetColours">${esc(T('Start again'))}</button><button id="closeColours">${esc(T('Close'))}</button></div></div>`;
  const usedBox = $('#used');
  for (const c of used) {
    const sw = document.createElement('div');
    sw.className = 'sw'; sw.dataset.c = c;
    sw.title = T('Colour {n}: {count} pixels', { n: c, count: info.colours[c] });
    sw.onclick = () => { P.pick = c; showPicker(); paintSwatches(); };
    usedBox.appendChild(sw);
  }
  const pal = $('#palette');
  P.palette.forEach((rgb, c) => {
    if (!c) return;  // colour 0 is transparent
    const sw = document.createElement('div');
    sw.className = 'sw'; sw.style.background = hex(rgb); sw.title = T('Colour {n}', { n: c });
    sw.onclick = () => {
      if (P.pick == null) return;
      if (c === P.pick) delete P.swaps[P.pick]; else P.swaps[P.pick] = c;
      paintSwatches(); redrawSheet();
    };
    pal.appendChild(sw);
  });
  $('#saveColours').onclick = saveColours;
  $('#resetColours').onclick = () => { P.swaps = {}; P.pick = null; $('#pickBox').hidden = true; paintSwatches(); redrawSheet(); };
  $('#closeColours').onclick = () => { P.swaps = {}; work.innerHTML = ''; redrawSheet(); };
  paintSwatches();
}

function showPicker() {
  $('#pickBox').hidden = false;
  $('#pickWhat').textContent = T('Instead of colour {n}:', { n: P.pick });
}

function paintSwatches() {
  for (const sw of document.querySelectorAll('#used .sw')) {
    const c = +sw.dataset.c, to = P.swaps[c] ?? c;
    sw.style.background = hex(P.palette[to]);
    sw.classList.toggle('on', c === P.pick);
    sw.classList.toggle('changed', c in P.swaps);
  }
  const btn = $('#saveColours');
  if (btn) btn.disabled = !Object.keys(P.swaps).length;
}

function redrawSheet() {
  const i = P.info, box = $('#sheetBox');
  box.innerHTML = '';
  box.appendChild(sheetCanvas(recoloured(P.sheet), i.width, i.height, i.frames, P.frame,
                              n => { P.frame = n; redrawSheet(); }));
  drawFrameRow();
}

async function saveColours() {
  const r = await api(`/api/sprite/${P.sel}/recolour`, { swaps: P.swaps });
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  await changed(T('Colours saved. Undo in the place editor takes them back.'));
}

// ---- a new sprite -----------------------------------------------------------------------

function drawCopy() {
  const work = $('#work');
  work.innerHTML = `<div class="panel">
    <div><b>${esc(T('New sprite from this one'))}</b> · <span class="muted">${esc(T('It starts as a copy of these pictures and animations; change them here, then add it to a place with the Events tool.'))}</span></div>
    <div class="row"><label>${esc(T('Name'))} <input id="copyName" type="search" style="width:220px" maxlength="40"></label>
      <button class="primary" id="copyGo">${esc(T('Make it'))}</button><button id="copyCancel">${esc(T('Cancel'))}</button></div></div>`;
  $('#copyName').focus();
  $('#copyCancel').onclick = () => { work.innerHTML = ''; };
  $('#copyGo').onclick = async () => {
    const r = await api(`/api/sprite/${P.sel}/copy`, { name: $('#copyName').value });
    if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
    const list = await api('/api/sprites');
    if (!list.error) { P.list = list.sprites; P.canAdd = list.can_add; }
    P.stamp = Date.now();
    await select(r.id);
    status(`<span class="ok">${esc(T('New sprite made. Undo in the place editor takes it back.'))}</span>`);
  };
}

// ---- animations -----------------------------------------------------------------------
// The steps of each animation (gsmap/sprites.py COMMANDS), played at the game's
// 60 ticks a second.

const STEP_KINDS = ['picture', 'wait', 'blank', 'loop', 'jump', 'hold', 'end', 'play', 'kind', 'command'];
const STEP_FIELDS = { picture: ['value', 'ticks'], wait: ['ticks'], blank: ['ticks'], kind: ['value'], play: ['value'],
                      jump: ['value'], loop: [], hold: [], end: [], command: ['value', 'ticks'] };
const STEP_HELP = {
  picture: T('Show a picture (its number) for a number of ticks'),
  wait: T('Keep the picture a number of ticks longer'),
  blank: T('Show nothing for a number of ticks'),
  loop: T('Start the animation again from its first step'),
  jump: T('Go on from another step of this animation (counted from 0)'),
  hold: T('Stay on the current picture for good'),
  end: T('Hide the sprite and stop'),
  play: T('Switch to another animation (its number)'),
  kind: T('Choose how the sprite turns to face directions (a number the game reads)'),
  command: T('A step the editor has no name for, kept as it is'),
};
const A = { data: null, edit: null, cur: 0, timer: null, dirty: false };

async function loadAnimations() {
  stopPlayer();
  const r = await api(`/api/sprite/${P.sel}/animations`);
  const box = $('#anim');
  if (!box) return;
  if (r.error) { box.innerHTML = `<div class="panel err">${esc(r.error)}</div>`; return; }
  A.data = r; A.edit = JSON.parse(JSON.stringify(r.animations || [])); A.cur = 0; A.dirty = false;
  drawAnimations();
}

function drawAnimations() {
  const r = A.data, box = $('#anim');
  if (!r.owner || r.missing) {
    box.innerHTML = `<div class="panel muted">${esc(T('This sprite has no animations of its own to change.'))}</div>`;
    return;
  }
  const others = r.users.filter(u => u !== P.info.name);
  box.innerHTML = `<div class="panel">
    <div><b>${esc(T('Animations'))}</b> · <span class="muted" data-notr>${esc(r.file)}</span></div>
    ${r.owner !== P.info.name ? `<div class="muted">${esc(T('This sprite plays the animations of {name}.', { name: r.owner }))}</div>` : ''}
    ${others.length ? `<div class="warn">${esc(T('These animations are also played by: {names}. Changing them changes those too.', { names: others.join(', ') }))}</div>` : ''}
    <div class="row" id="animTabs"></div>
    <div class="row" style="align-items:flex-start;gap:16px">
      <canvas id="player" class="sheet"></canvas>
      <div style="min-width:0;flex:1">
        <table id="steps" style="border-collapse:collapse"></table>
        <div class="row" style="margin-top:6px">
          <button id="addStep">${esc(T('Add a step'))}</button>
          <button id="addAnim">${esc(T('Add an animation'))}</button>
          <button id="delAnim">${esc(T('Remove this animation'))}</button>
          <button id="gifAnim" title="${esc(T('Save this animation, as last saved, as a moving picture (GIF) to share'))}">${esc(T('Save as GIF…'))}</button>
        </div>
      </div>
    </div>
    <div class="row"><button class="primary" id="saveAnims" disabled>${esc(T('Save animations'))}</button>
      <button id="revertAnims" disabled>${esc(T('Undo these changes'))}</button><span id="animMsg"></span></div></div>`;
  const cv = $('#player');
  cv.width = P.info.width * 3; cv.height = P.info.height * 3;
  $('#addStep').onclick = () => { A.edit[A.cur].splice(A.edit[A.cur].length - (endsLooping() ? 1 : 0), 0, { command: 'picture', value: '0', ticks: '8' }); touched(); };
  $('#addAnim').onclick = () => { A.edit.push([{ command: 'picture', value: '0', ticks: '8' }, { command: 'hold', value: '', ticks: '' }]); A.cur = A.edit.length - 1; touched(); };
  $('#delAnim').onclick = () => { if (A.edit.length > 1 && A.cur === A.edit.length - 1) { A.edit.pop(); A.cur--; touched(); } };
  $('#saveAnims').onclick = saveAnimations;
  $('#gifAnim').onclick = async () => {
    const r = await api(`/api/sprite/${P.sel}/animation/${A.cur}/export`, {});
    if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
    status(`${esc(T('Saved to {path}.', { path: r.path }))} <button id="revealBtn">${esc(localWords(T('Show in Finder')))}</button>`);
    $('#revealBtn').onclick = () => api('/api/reveal', { path: r.path });
  };
  $('#revertAnims').onclick = () => { A.edit = JSON.parse(JSON.stringify(A.data.animations)); A.dirty = false; drawSteps(); };
  drawSteps();
}

function endsLooping() {
  const rows = A.edit[A.cur], last = rows[rows.length - 1];
  return last && ['loop', 'hold', 'end', 'jump', 'play'].includes(last.command);
}

function touched() { A.dirty = true; drawSteps(); }

function drawSteps() {
  const tabs = $('#animTabs');
  tabs.innerHTML = '';
  A.edit.forEach((_, i) => {
    const b = document.createElement('button');
    b.textContent = i; b.title = T('Animation {a}', { a: i });
    if (i === A.cur) b.classList.add('primary');
    b.onclick = () => { A.cur = i; drawSteps(); };
    tabs.appendChild(b);
  });
  // Only the last animation can go: the game finds the others by number.
  $('#delAnim').disabled = A.edit.length < 2 || A.cur !== A.edit.length - 1;
  const t = $('#steps');
  t.innerHTML = `<tr class="muted"><td>#</td><td>${esc(T('Step'))}</td><td>${esc(T('Number'))}</td><td>${esc(T('Ticks'))}</td><td></td></tr>`;
  A.edit[A.cur].forEach((r, i) => {
    const tr = document.createElement('tr');
    const opts = STEP_KINDS.map(k => `<option value="${k}"${k === r.command ? ' selected' : ''}>${k}</option>`).join('');
    const f = STEP_FIELDS[r.command] || [], opt = ['hold', 'end'].includes(r.command);
    const num = (key) => (f.includes(key) || (opt && key === 'value'))
      ? `<input data-k="${key}" type="number" min="0" max="255" value="${esc(r[key])}" style="width:64px">` : '';
    tr.innerHTML = `<td class="muted">${i}</td><td><select data-k="command" title="${esc(STEP_HELP[r.command] || '')}">${opts}</select></td>
      <td>${num('value')}</td><td>${num('ticks')}</td>
      <td><button data-a="up" title="${esc(T('Move up'))}">↑</button><button data-a="down" title="${esc(T('Move down'))}">↓</button><button data-a="del" title="${esc(T('Remove this step'))}">✕</button></td>`;
    tr.querySelector('select').onchange = e => {
      r.command = e.target.value;
      for (const k of ['value', 'ticks']) if (!(STEP_FIELDS[r.command] || []).includes(k)) r[k] = '';
      if (r.command === 'picture') { r.value = r.value || '0'; r.ticks = r.ticks || '8'; }
      if (['wait', 'blank'].includes(r.command)) r.ticks = r.ticks || '8';
      if (['play', 'jump', 'kind'].includes(r.command)) r.value = r.value || (r.command === 'jump' ? '1' : '0');
      touched();
    };
    for (const inp of tr.querySelectorAll('input')) inp.oninput = e => { r[e.target.dataset.k] = e.target.value; A.dirty = true; buttons(); restartPlayer(); };
    tr.querySelector('[data-a=up]').onclick = () => { if (i) { const rows = A.edit[A.cur]; [rows[i - 1], rows[i]] = [rows[i], rows[i - 1]]; touched(); } };
    tr.querySelector('[data-a=down]').onclick = () => { const rows = A.edit[A.cur]; if (i < rows.length - 1) { [rows[i + 1], rows[i]] = [rows[i], rows[i + 1]]; touched(); } };
    tr.querySelector('[data-a=del]').onclick = () => { if (A.edit[A.cur].length > 1) { A.edit[A.cur].splice(i, 1); touched(); } };
    t.appendChild(tr);
  });
  buttons();
  restartPlayer();
}

function buttons() {
  $('#saveAnims').disabled = !A.dirty;
  $('#revertAnims').disabled = !A.dirty;
  $('#gifAnim').disabled = A.dirty || A.cur >= (A.data.animations || []).length;
}

// The picture a number shows: through the sprite's picture list where it has one.
function pictureIndex(n) {
  const list = A.data.pictures;
  if (!list) return n;
  const v = list[n];
  return v == null || v === '-' ? -1 : +v;
}

function stopPlayer() { if (A.timer) cancelAnimationFrame(A.timer); A.timer = null; }

function restartPlayer() {
  stopPlayer();
  const cv = $('#player');
  if (!cv) return;
  const ctx = cv.getContext('2d'), w = P.info.width, h = P.info.height;
  ctx.imageSmoothingEnabled = false;
  let anim = A.cur, step = 0, left = 0, picture = -1, stopped = false, start = performance.now(), ticksDone = 0;
  const draw = () => {
    ctx.clearRect(0, 0, cv.width, cv.height);
    if (picture >= 0 && picture < P.info.frames) ctx.drawImage(P.sheet, 0, picture * h, w, h, 0, 0, cv.width, cv.height);
  };
  const advance = () => {
    // Steps that take no time run at once; a loop with none of them stops.
    for (let guard = 0; guard < 512 && left <= 0 && !stopped; guard++) {
      const rows = A.edit[anim] || [];
      if (step >= rows.length) { stopped = true; break; }
      const r = rows[step], v = +r.value || 0, t = +r.ticks || 0;
      step++;
      switch (r.command) {
        case 'picture': picture = pictureIndex(v); left = t; break;
        case 'wait': left = t; break;
        case 'blank': picture = -1; left = t; break;
        case 'loop': step = 0; break;
        case 'jump': step = v; break;
        case 'play': if (A.edit[v]) { anim = v; step = 0; } else stopped = true; break;
        case 'hold': stopped = true; break;
        case 'end': picture = -1; stopped = true; break;
        default: break;  // kind and unnamed commands change nothing shown here
      }
      if (guard === 511) stopped = true;
    }
    draw();
  };
  const frame = now => {
    const ticks = Math.floor((now - start) * 60 / 1000);
    while (ticksDone < ticks && !stopped) { ticksDone++; left--; if (left <= 0) advance(); }
    if (!stopped) A.timer = requestAnimationFrame(frame);
  };
  advance();
  A.timer = requestAnimationFrame(frame);
}

async function saveAnimations() {
  const r = await api(`/api/sprite/${P.sel}/animations`, { animations: A.edit });
  if (r.error) { $('#animMsg').innerHTML = `<span class="err">${esc(r.error)}</span>`; return; }
  A.data.animations = JSON.parse(JSON.stringify(A.edit)); A.dirty = false; buttons();
  $('#animMsg').innerHTML = `<span class="ok">${esc(T('Animations saved. Undo in the place editor takes them back.'))}</span>`;
}

// ---- comparing animations (gsmap/sprites.py compare) ---------------------------------
// Several sprites' animations side by side, by the number the game plays them
// by: each row an animation number, named as the game's code names a
// person's, each column a sprite. Clicking sprites in the list adds or takes
// them away; the choice is remembered in this browser.
const C = { on: false, ids: [], data: null, differ: false };
const CMP_KEY = 'gsmap.compare';
const STATES = {
  own: () => T('Its own animation'),
  borrowed: () => T('Another sprite\'s animation'),
  shared: () => T('The same animation as other numbers'),
  still: () => T('Only its standing picture'),
  missing: () => T('None'),
};

function cmpLoad() {
  let ids = null;
  try { ids = JSON.parse(localStorage.getItem(CMP_KEY)); } catch (e) {}
  const have = new Set(P.list.map(s => s.id));
  ids = Array.isArray(ids) ? ids.filter(i => have.has(i)) : [];
  // The first sprites of the table are the party's in both games.
  if (!ids.length) ids = P.list.filter(s => s.id < 8).map(s => s.id);
  C.ids = ids;
}
// [10, 11, 12, 15] → "10–12, 15"
function spans(list) {
  const out = [];
  for (const n of [...list].sort((a, b) => a - b)) {
    const last = out[out.length - 1];
    if (last && n === last[1] + 1) last[1] = n; else out.push([n, n]);
  }
  return out.map(([a, b]) => a === b ? `${a}` : b === a + 1 ? `${a}, ${b}` : `${a}–${b}`).join(', ');
}
function cmpSave() { try { localStorage.setItem(CMP_KEY, JSON.stringify(C.ids)); } catch (e) {} }

function toggleCompare(on = !C.on) {
  C.on = on;
  $('#cmpBtn').classList.toggle('on', on);
  if (on) { if (!C.ids.length) cmpLoad(); P.sel = null; drawList(); drawCompare(); }
  else { drawList(); $('#detail').innerHTML = `<p class="muted">${esc(T('Pick a sprite to see its pictures.'))}</p>`; }
}

function cmpPick(id) {
  const i = C.ids.indexOf(id);
  if (i >= 0) C.ids.splice(i, 1); else if (C.ids.length < 24) C.ids.push(id);
  cmpSave(); drawList(); drawCompare();
}

async function drawCompare() {
  const d = $('#detail');
  if (!C.ids.length) {
    d.innerHTML = `<h2>${esc(T('Compare animations'))}</h2><p class="muted">${esc(T('Click sprites on the left to put them side by side.'))}</p>`;
    return;
  }
  document.body.classList.add('busy');
  const r = await api(`/api/sprites/compare?ids=${C.ids.join(',')}`);
  document.body.classList.remove('busy');
  if (!C.on) return;
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  C.data = r;
  const byId = Object.fromEntries(P.list.map(s => [s.id, s]));
  const name = c => byId[c.id] ? title(byId[c.id]) : c.name;
  const cell = (c, n) => c.cells[n] || { state: 'missing', absent: true };
  const holeState = s => s === 'shared' || s === 'still' || s === 'missing';
  const rows = r.rows.filter(row => {
    const cells = r.columns.map(c => cell(c, row.number));
    if (cells.every(x => x.state === 'missing')) return false;
    if (!C.differ) return true;
    return new Set(cells.map(x => holeState(x.state))).size > 1;
  });
  const head = r.columns.map(c => `<th title="${esc(c.name)}"><img alt="" src="/api/sprite/${c.id}/frame/0.png?t=${P.stamp}">
      <div data-notr>${esc(name(c))}</div>
      <div class="n">${esc(T('{n} animations', { n: c.count }))} · ${c.holes ? `<span class="warn">${esc(c.holes === 1 ? T('1 hole') : T('{n} holes', { n: c.holes }))}</span>` : esc(T('no holes'))}</div></th>`).join('');
  const body = rows.map(row => {
    const label = row.name || T('Animation {n}', { n: row.number });
    const tds = r.columns.map(c => {
      const x = cell(c, row.number);
      let tip = `${name(c)} · ${STATES[x.state]()}`, inner = '';
      if (x.state !== 'missing') {
        tip += '\n' + T('{steps} steps, {pictures} pictures, {s} seconds', { steps: x.steps, pictures: x.pictures, s: (x.ticks / 60).toFixed(1) });
        if (x.owner && x.owner !== c.name) tip += '\n' + T('From {name}', { name: x.owner });
        if (x.same_as) tip += '\n' + T('Also played as number {list}', { list: spans(x.same_as) });
        inner = `<img loading="lazy" alt="" src="/api/sprite/${c.id}/slot/${row.number}.gif?t=${P.stamp}">`;
        if (x.state === 'shared') inner += `<div>= ${spans(x.same_as)}</div>`;
      } else inner = '—';
      return `<td class="k-${x.state}" title="${esc(tip)}" data-id="${c.id}">${inner}</td>`;
    }).join('');
    return `<tr><th class="what" title="${esc(row.about || '')}"><span class="muted">${row.number}</span> <b data-notr>${esc(label)}</b>
      ${row.about ? `<div class="about" data-notr>${esc(row.about)}</div>` : ''}</th>${tds}</tr>`;
  }).join('');
  d.innerHTML = `
    <h2>${esc(T('Compare animations'))}</h2>
    <div class="muted">${esc(T('Each row is an animation number, as scenes ask for it; each column a sprite. Click sprites on the left to add or take them away.'))}</div>
    <div class="chips">${r.columns.map(c => `<span class="chip"><img alt="" src="/api/sprite/${c.id}/frame/0.png?t=${P.stamp}"><span data-notr>${esc(name(c))}</span><button data-drop="${c.id}" title="${esc(T('Take it out of the comparison'))}">×</button></span>`).join('')}
      <label class="muted"><input type="checkbox" id="cmpDiffer"${C.differ ? ' checked' : ''}> ${esc(T('Only rows where they differ'))}</label></div>
    <div class="legend">${Object.keys(STATES).map(k => `<span class="k-${k}">${esc(STATES[k]())}</span>`).join('')}</div>
    <div class="cmpwrap"><table class="cmp"><thead><tr><th class="what">${esc(T('Animation'))}</th>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
  d.querySelectorAll('[data-drop]').forEach(b => b.onclick = () => cmpPick(+b.dataset.drop));
  $('#cmpDiffer').onchange = e => { C.differ = e.target.checked; drawCompare(); };
  d.querySelectorAll('td[data-id]').forEach(td => td.ondblclick = () => { toggleCompare(false); select(+td.dataset.id); });
  const holes = r.columns.reduce((a, c) => a + c.holes, 0);
  status(T('{n} sprites compared, {h} holes. Hover over a square for more; double-click it to open that sprite.', { n: r.columns.length, h: holes }));
}

// ---- start --------------------------------------------------------------------------

$('#find').oninput = drawList;
$('#cmpBtn').onclick = () => toggleCompare();
(async () => {
  document.body.classList.add('busy');
  const r = await api('/api/sprites');
  document.body.classList.remove('busy');
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  P.list = r.sprites; P.names = r.names || {}; P.palette = r.palette; P.stamp = Date.now(); P.canAdd = r.can_add;
  drawList();
  status(T('{n} sprites. Pick one to see its pictures.', { n: P.list.length }));
  if (location.hash === '#compare') return toggleCompare(true);
  const want = +(location.hash.slice(1) || NaN);
  if (P.list.some(s => s.id === want)) select(want);
})();
