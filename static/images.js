// The Images page: the game's other pictures (gsmap/images.py), such as title
// screens, menu icons, fonts, monsters and effects. Pick one to see it; save it
// to draw on elsewhere, or bring a picture back in, matched to its own colours.
const $ = s => document.querySelector(s);
const I = { list: [], sel: null, info: null, incoming: null, stamp: Date.now() };

function status(h) { $('#status').innerHTML = h; }
async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-GSMap': '1' }, body: JSON.stringify(body) };
  try { const r = await fetch(path, opt); return await r.json(); }
  catch (e) { return { error: T('The editor stopped answering. Is it still running?') }; }
}
const readFile = f => new Promise(r => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(f); });
const hex = c => '#' + c.map(v => v.toString(16).padStart(2, '0')).join('');
const src = p => `/api/image.png?path=${encodeURIComponent(p)}&t=${I.stamp}`;

// A file name as words: title/golden_sun_fr → Golden sun fr; a monster's or portrait's
// name where the editor knows it (gsmap/battlepal.py).
function title(e) { if (e.label) return e.label; const n = e.name.replace(/_/g, ' '); return n.charAt(0).toUpperCase() + n.slice(1); }
const FOLDER_TITLES = { monster: () => T('Monsters in battle'), 'ui/icons': () => T('Portraits') };
function folderTitle(f) { if (!f) return T('Other'); if (FOLDER_TITLES[f]) return FOLDER_TITLES[f](); const n = f.replace(/[_/]/g, ' '); return n.charAt(0).toUpperCase() + n.slice(1); }

function drawFolders() {
  const sel = $('#folder'), counts = {};
  for (const e of I.list) counts[e.folder] = (counts[e.folder] || 0) + 1;
  sel.innerHTML = `<option value="*">${esc(T('All pictures ({n})', { n: I.list.length }))}</option>` +
    Object.keys(counts).sort().map(f => `<option value="${esc(f)}"${FOLDER_TITLES[f] ? '' : ' data-notr'}>${esc(folderTitle(f))} (${counts[f]})</option>`).join('');
  try { const f = localStorage.getItem('gsmap-images-folder'); if (f && (f in counts || f === '*')) sel.value = f; } catch (e) { /* no storage */ }
}

function drawList() {
  const q = $('#find').value.trim().toLowerCase(), folder = $('#folder').value;
  const box = $('#list');
  box.innerHTML = '';
  let shown = 0;
  for (const e of I.list) {
    if (folder !== '*' && e.folder !== folder) continue;
    if (q && !e.path.toLowerCase().includes(q) && !title(e).toLowerCase().includes(q)) continue;
    if (++shown > 400) break;  // the rest by searching: a long list is slow to draw
    const el = document.createElement('div');
    el.className = 's' + (e.path === I.sel ? ' on' : '');
    el.innerHTML = `<img loading="lazy" alt="" src="${src(e.path)}"><span data-notr>${esc(title(e))}</span>`;
    el.title = `${e.path} · ${e.width}×${e.height}`;
    el.onclick = () => select(e.path);
    box.appendChild(el);
  }
  if (shown > 400) box.insertAdjacentHTML('beforeend', `<p class="muted" style="grid-column:1/-1">${esc(T('More pictures: choose a kind or search to see them.'))}</p>`);
}

// How much bigger to show a picture: as big as fits, up to 4 times.
function zoomFor(w, h) {
  const room = Math.max(200, ($('#detail').clientWidth || 600) - 40);
  return Math.max(1, Math.min(4, Math.floor(room / w), Math.floor(480 / h) || 1));
}

function pictureCanvas(img, w, h) {
  const z = zoomFor(w, h), cv = document.createElement('canvas');
  cv.width = w * z; cv.height = h * z; cv.className = 'sheet';
  const ctx = cv.getContext('2d');
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(img, 0, 0, w * z, h * z);
  return cv;
}

const loadImage = s => new Promise((ok, fail) => { const i = new Image(); i.onload = () => ok(i); i.onerror = fail; i.src = s; });

async function select(path) {
  I.sel = path; I.incoming = null;
  drawList();
  const info = await api(`/api/image?path=${encodeURIComponent(path)}`);
  if (info.error) return status(`<span class="err">${esc(info.error)}</span>`);
  I.info = info;
  I.img = await loadImage(src(path));
  drawDetail();
  status(T('{w}×{h} pixels, {n} colours to draw with.', { w: info.width, h: info.height, n: info.colours }));
}

function drawDetail() {
  const i = I.info, d = $('#detail');
  d.innerHTML = `
    <h2 data-notr>${esc(title({ name: i.path.split('/').pop().replace(/\.png$/, ''), label: i.label }))}</h2>
    <div class="muted">${esc(T('{w}×{h} pixels, {n} colours to draw with.', { w: i.width, h: i.height, n: i.colours }))}
      <span data-notr>${esc(i.file)}</span></div>
    ${i.banked ? `<div class="muted">${esc(T('Each 8×8 square of this picture uses one row of 16 colours; a picture brought in keeps to the row each square has.'))}</div>` : ''}
    <div class="row">
      <button id="drawBtn" class="primary" title="${esc(T('Draw on this picture here, in its own colours'))}">${esc(T('Draw on the picture…'))}</button>
      <button id="exportBtn" title="${esc(T('Save this picture as a PNG, with its colours, to draw on in any art program'))}">${esc(T('Save the picture…'))}</button>
      <button id="importBtn" title="${esc(T('Bring in a picture drawn for this one: the same size, or drawn 2, 3 or more times bigger'))}">${esc(T('Bring in a picture…'))}</button>
      <button id="coloursBtn" title="${esc(i.colours_target ? T('Change the colours this picture is drawn with, or save them to recolour in any art program') : i.colours_why)}"${i.colours_target ? '' : ' disabled'}>${esc(T('Colours…'))}</button>
    </div>
    <div id="work"></div>
    <div id="pictureBox"></div>
    <div><div class="muted">${esc(T('Its colours'))}</div><div class="swatches" id="colours"></div></div>`;
  $('#pictureBox').appendChild(pictureCanvas(I.img, i.width, i.height));
  const box = $('#colours');
  i.palette.forEach((rgb, c) => {
    const sw = document.createElement('div');
    sw.className = 'sw'; sw.style.background = hex(rgb); sw.style.cursor = 'default';
    sw.title = T('Colour {n}', { n: c });
    box.appendChild(sw);
  });
  $('#drawBtn').onclick = drawPicture;
  $('#exportBtn').onclick = exportPicture;
  $('#coloursBtn').onclick = () => {
    const path = I.sel, target = i.colours_target;
    if (!target) return;
    // A battle sprite's colours are the sprites' (battle:), a portrait's its own (portrait:), an
    // animation's picture its first picture's (image: that one), drawn by the editor for the panel.
    const own = target.startsWith('image:') ? target.slice(6) : null;
    PaletteEditor.open({
      target, title: title({ name: path.split('/').pop().replace(/\.png$/, ''), label: i.label }),
      preview: own ? src(own) : `/api/palette/preview.png?target=${encodeURIComponent(target)}&t=${Date.now()}`,
      saved: async r => {
        I.stamp = Date.now();
        drawList();
        if (I.sel === path) await select(path);
        status(`<span class="ok">${esc(T('New colours saved. Undo in the place editor takes them back.'))}</span>`);
      },
    });
  };
  $('#importBtn').onclick = () => { $('#file').value = ''; $('#file').click(); };
}

// The picture in the pixel editor (static/pixeledit.js), in its own colours.
async function drawPicture() {
  const path = I.sel, r = await api(`/api/image/pixels?path=${encodeURIComponent(path)}`);
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  PixelEditor.open({
    title: title({ name: path.split('/').pop().replace(/\.png$/, '') }),
    note: r.banked ? esc(T('Each 8×8 square of this picture uses one row of 16 colours; a picture brought in keeps to the row each square has.')) : '',
    width: r.width, height: r.height, palette: r.palette, storage: r.pixels, clear: r.transparent,
    banked: r.banked, flips: true,
    save: async pixels => {
      const s = await api('/api/image/pixels', { path, pixels });
      if (s.error) return s;
      I.stamp = Date.now();
      if (I.sel === path) await select(path);
      status(`<span class="ok">${esc(T('New picture saved. Undo in the place editor takes it back.'))}</span>`);
      return s;
    },
  });
}

async function exportPicture() {
  const r = await api('/api/image/export', { path: I.sel });
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  status(`${esc(T('Saved to {path}.', { path: r.path }))} <button id="revealBtn">${esc(localWords(T('Show in Finder')))}</button>`);
  $('#revealBtn').onclick = () => api('/api/reveal', { path: r.path });
}

$('#file').onchange = async () => {
  const f = $('#file').files[0];
  if (!f || I.sel == null) return;
  document.body.classList.add('busy');
  const png = await readFile(f);
  const r = await api('/api/image/preview', { path: I.sel, png });
  document.body.classList.remove('busy');
  const work = $('#work');
  if (r.error) { work.innerHTML = `<div class="panel err">${esc(r.error)}</div>`; return; }
  I.incoming = png;
  const i = I.info, after = await loadImage(r.png);
  const far = r.closeness > 24;
  work.innerHTML = `<div class="panel">
    <div><b>${esc(T('As the game will show it'))}</b> · <span class="muted">${esc(r.scale > 1
      ? T('Shrunk from {s} times bigger; {n} pixels change.', { s: r.scale, n: r.changed })
      : T('{n} pixels change.', { n: r.changed }))}</span></div>
    ${far ? `<div class="warn">${esc(T('Some colours are far from any this picture has, so they look different here. Drawing with the colours from Save the picture… keeps them exact.'))}</div>` : ''}
    <div class="compare"><figure><figcaption>${esc(T('Now'))}</figcaption><div id="cmpNow"></div></figure>
      <figure><figcaption>${esc(T('After'))}</figcaption><div id="cmpAfter"></div></figure></div>
    <div class="row"><button class="primary" id="useBtn">${esc(T('Use this picture'))}</button><button id="cancelBtn">${esc(T('Cancel'))}</button></div></div>`;
  $('#cmpNow').appendChild(pictureCanvas(I.img, i.width, i.height));
  $('#cmpAfter').appendChild(pictureCanvas(after, i.width, i.height));
  $('#cancelBtn').onclick = () => { work.innerHTML = ''; I.incoming = null; };
  $('#useBtn').onclick = async () => {
    document.body.classList.add('busy');
    const u = await api('/api/image/replace', { path: I.sel, png: I.incoming });
    document.body.classList.remove('busy');
    if (u.error) return status(`<span class="err">${esc(u.error)}</span>`);
    I.stamp = Date.now();
    await select(I.sel);
    status(`<span class="ok">${esc(T('New picture saved. Undo in the place editor takes it back.'))}</span>`);
  };
};

$('#find').oninput = drawList;
$('#folder').onchange = () => { try { localStorage.setItem('gsmap-images-folder', $('#folder').value); } catch (e) { /* no storage */ } drawList(); };
(async () => {
  document.body.classList.add('busy');
  const r = await api('/api/images');
  document.body.classList.remove('busy');
  if (r.error) return status(`<span class="err">${esc(r.error)}</span>`);
  I.list = r.images;
  drawFolders();
  drawList();
  status(T('{n} pictures. Pick one to see it.', { n: I.list.length }));
})();
