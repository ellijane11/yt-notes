{
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const clock = s => { s = Math.max(0, Math.floor(s)); const h = Math.floor(s/3600), m = Math.floor(s/60)%60, x = String(s%60).padStart(2,'0'); return h ? `${h}:${String(m).padStart(2,'0')}:${x}` : `${m}:${x}`; };
const secs = t => String(t).split(':').reduce((a, b) => a*60 + Number(b), 0);
const store = { get: k => { try { return JSON.parse(localStorage.getItem('ytnotes:'+k)); } catch { return null; } },
                set: (k, v) => localStorage.setItem('ytnotes:'+k, JSON.stringify(v)) };
const NAMES = { claude: 'Claude', groq: 'Groq', plain: 'no AI' };

async function api(path, opt = {}) {
  const r = await fetch(path, { ...opt, headers: opt.body ? { 'Content-Type': 'application/json' } : {} });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(d.error || `Something went wrong (${r.status}).`); e.need = d.need; throw e; }
  return d;
}
const send = (path, body, method = 'POST') => api(path, { method, body: JSON.stringify(body ?? {}) });

/* ---------- small helpers */

let undoFn = null, toastTimer;
function toast(msg, undo) {
  $('#toastMsg').textContent = msg;
  undoFn = undo || null;
  $('#toastUndo').hidden = !undo;
  $('#toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('#toast').hidden = true, undo ? 8000 : 4000);
}
$('#toastUndo').onclick = () => { $('#toast').hidden = true; const f = undoFn; undoFn = null; f && f(); };

function save(name, blob) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}

/* ---------- Markdown with math and jump-to-time stamps */

function mathText(src) {
  const math = [];
  const out = String(src || '').split(/(```[\s\S]*?```|`[^`\n]+`)/).map((part, i) => i % 2 ? part : part
    .replace(/\$\$([\s\S]+?)\$\$/g, (m, x) => (math.push([x, true]), `\n\nMATHX${math.length-1}X\n\n`))
    .replace(/(^|[^\\$\w])\$([^\s$](?:[^$\n]*?[^\s$\\])?)\$(?![\w$])/g, (m, pre, x) => (math.push([x, false]), `${pre}MATHX${math.length-1}X`))
  ).join('');
  return [out, html => html.replace(/MATHX(\d+)X/g, (m, i) => {
    const [x, block] = math[i];
    try { const h = katex.renderToString(x, { displayMode: block, output: 'mathml', throwOnError: false }); return block ? `<div class="mathblock">${h}</div>` : h; }
    catch { return esc(x); }
  }).replace(/<p>\s*(<div class="mathblock">[\s\S]*?<\/div>)\s*<\/p>/g, '$1')];
}

function stamps(root, max) {
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n =>
    n.parentElement.closest('code,pre,math,button') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
  const hits = [];
  while (walk.nextNode()) if (/\[\d{1,2}:\d{2}(?::\d{2})?\]/.test(walk.currentNode.data)) hits.push(walk.currentNode);
  for (const node of hits) {
    const frag = document.createDocumentFragment();
    node.data.split(/(\[\d{1,2}:\d{2}(?::\d{2})?\])/).forEach((bit, i) => {
      const t = i % 2 ? secs(bit.slice(1, -1)) : null;
      if (t === null || t > max + 1) { frag.append(bit); return; }
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'ts'; b.dataset.t = t; b.textContent = bit.slice(1, -1);
      frag.append(b);
    });
    node.replaceWith(frag);
  }
}

function md(src, max, inline) {
  const [text, back] = mathText(src);
  const html = back(inline ? marked.parseInline(text) : marked.parse(text));
  const box = document.createElement('div');
  box.innerHTML = DOMPurify.sanitize(html);
  box.querySelectorAll('table').forEach(t => { const w = document.createElement('div'); w.className = 'tablewrap'; t.replaceWith(w); w.append(t); });
  box.querySelectorAll('a').forEach(a => { a.target = '_blank'; a.rel = 'noopener'; });
  stamps(box, max);
  return box;
}
marked.setOptions({ gfm: true, breaks: false });

/* ---------- settings */

let setup = {};
async function loadSettings() {
  setup = await api('/api/settings');
  const mark = (id, ok, hint, text) => {
    $(id).closest('label').querySelector('span').classList.toggle('off', !ok);
    if (!ok) $(hint).textContent = text;
  };
  $('#claudeHint').textContent = 'Looks at the pictures. About 2¢ a minute of video.';
  $('#groqHint').textContent = 'Free. Reads only the words; pictures picked by this computer.';
  mark('#engClaude', setup.claude, '#claudeHint', 'Not connected yet. Set it up in Settings.');
  mark('#engGroq', setup.groq, '#groqHint', 'Free, but needs a key. Set it up in Settings.');
  $('#claudeState').textContent = setup.claude ? (setup.claudeKey ? 'Connected with the key saved here.' : 'Connected through this computer\'s Claude sign-in.') : 'Not connected.';
  $('#claudeKey').placeholder = setup.claudeKey ? 'Saved. Type a new one to replace it' : 'sk-ant-…';
  $('#groqKey').placeholder = setup.groq ? 'Saved. Type a new one to replace it' : 'gsk_…';
  $('#groqModel').value = setup.groqModel || '';
  $('#libPath').textContent = 'Notes are kept in ' + setup.library;
  const pick = store.get('engine') || (setup.claude ? 'claude' : setup.groq ? 'groq' : 'plain');
  const radio = document.querySelector(`input[name=engine][value=${pick}]`);
  if (radio && !document.querySelector('input[name=engine]:checked')) radio.checked = true;
}
function openSettings() { $('#claudeKey').value = $('#groqKey').value = ''; $('#settings').showModal(); }
$('#openSettings').onclick = openSettings;
$('#setClose').onclick = () => $('#settings').close();
$('#setForm').onsubmit = async e => {
  e.preventDefault();
  const body = { groq_model: $('#groqModel').value.trim() };
  if ($('#claudeKey').value.trim()) body.claude_key = $('#claudeKey').value.trim();
  if ($('#groqKey').value.trim()) body.groq_key = $('#groqKey').value.trim();
  await send('/api/settings', body);
  await loadSettings();
  $('#settings').close();
  toast('Settings saved');
};

/* ---------- home: making notes */

for (const [id, key] of [['#detail', 'detail'], ['#language', 'language']]) {
  const v = store.get(key); if (v) $(id).value = v;
  $(id).onchange = () => store.set(key, $(id).value);
}
document.querySelectorAll('input[name=engine]').forEach(r => r.onchange = () => store.set('engine', r.value));

async function startJob(body, errBox) {
  errBox.textContent = '';
  try {
    const { id } = await send('/api/jobs', body);
    store.set('job', id);
    if (location.hash !== '#/') location.hash = '#/';
    follow(id);
    return true;
  } catch (e) {
    errBox.textContent = e.message;
    if (e.need) openSettings();
    return false;
  }
}

$('#make').onsubmit = async e => {
  e.preventDefault();
  const engine = document.querySelector('input[name=engine]:checked')?.value || 'plain';
  $('#makeBtn').disabled = true;
  const ok = await startJob({ link: $('#link').value, engine, detail: $('#detail').value,
    language: $('#language').value.trim(), focus: $('#focus').value.trim() }, $('#makeErr'));
  $('#makeBtn').disabled = false;
  if (ok) { $('#link').value = ''; $('#focus').value = ''; }
};

let polling = null;
async function follow(id) {
  clearTimeout(polling);
  const box = $('#job');
  box.hidden = false; box.classList.remove('failed');
  $('#jobCancel').textContent = 'Cancel';
  $('#jobCancel').onclick = () => send(`/api/jobs/${id}/cancel`);
  let j;
  try { j = await api(`/api/jobs/${id}`); }
  catch { box.hidden = true; store.set('job', null); return; }
  $('#jobTitle').textContent = j.title || 'Opening the video';
  $('#jobTime').textContent = clock(j.seconds);
  [...$('#jobSteps').children].forEach((li, i) => li.className = i < j.step ? 'past' : i === j.step ? 'now' : '');
  $('#jobBar').style.width = `${Math.round((j.step + (j.part || 0)) / 4 * 100)}%`;
  $('#jobMsg').textContent = j.message;
  if (j.state === 'running') { polling = setTimeout(() => follow(id), 1000); return; }
  store.set('job', null);
  if (j.state === 'done') { box.hidden = true; location.hash = `#/v/${j.video}`; return; }
  if (j.state === 'cancelled') { box.hidden = true; toast('Stopped'); loadLibrary(); return; }
  box.classList.add('failed');
  $('#jobTitle').textContent = 'That didn\'t work';
  $('#jobCancel').textContent = 'Close';
  $('#jobCancel').onclick = () => box.hidden = true;
  loadLibrary();
}

async function loadLibrary() {
  const items = await api('/api/library');
  $('#library').innerHTML = items.length ? items.map(n => `
    <a class="card" href="#/v/${esc(n.id)}">
      <div class="cover ${n.cover.length < 3 ? 'one' : ''}">${n.cover.slice(0, n.cover.length < 3 ? 1 : 3).map(f => `<img src="/media/${esc(n.id)}/${esc(f)}.jpg" alt="" loading="lazy">`).join('')}</div>
      <div class="txt"><h3>${esc(n.title)}</h3>
      <p>${esc(n.channel)} · ${clock(n.duration)} · ${n.ready ? `${n.figures} screenshot${n.figures === 1 ? '' : 's'} · ${NAMES[n.engine] || ''}` : 'no notes yet'}</p></div>
    </a>`).join('') : '<p class="empty">Nothing here yet. Paste a link above and your notes will be kept here.</p>';
}

/* ---------- the video player */

let player = null, playerFor = null;
function youtubeApi() {
  if (window.YT?.Player) return Promise.resolve();
  return new Promise(ok => {
    window.onYouTubeIframeAPIReady = ok;
    const s = document.createElement('script'); s.src = 'https://www.youtube.com/iframe_api'; document.head.append(s);
  });
}
async function showVideo(id) {
  if (playerFor === id) return;
  playerFor = id;
  await youtubeApi();
  if (player?.cueVideoById) { player.cueVideoById(id); return; }
  player = new YT.Player('yt', { videoId: id, playerVars: { rel: 0, modestbranding: 1, origin: location.origin } });
}
function seek(t) {
  if (!player?.seekTo) return;
  player.seekTo(Number(t), true); player.playVideo();
  if (matchMedia('(max-width:980px)').matches) $('.player').scrollIntoView({ behavior: 'smooth', block: 'start' });
}
const now = () => player?.getCurrentTime ? player.getCurrentTime() : 0;

/* ---------- a note */

let cur = null;   // { video, frames, lines, note, previous }
const at = id => cur.frames.find(f => f.id === id);
const used = () => new Set(cur.note.sections.flatMap(s => s.figures.map(f => f.frame)));

async function openNote(id) {
  try { cur = await api(`/api/note/${encodeURIComponent(id)}`); }
  catch (e) { toast(e.message); location.hash = '#/'; return; }
  document.title = (cur.note?.title || cur.video.title) + ' · Video notes';
  showVideo(cur.video.id);
  drawStrip(); drawWords(); drawPaper();
  scrollTo(0, 0);
}

function drawStrip() {
  const u = cur.note ? used() : new Set();
  $('#pics').innerHTML = cur.frames.map(f => `<button type="button" data-t="${f.t}" class="${u.has(f.id) ? 'used' : ''}" title="Jump to ${clock(f.t)}">
    <img src="/media/${cur.video.id}/${f.id}.jpg" alt="Picture at ${clock(f.t)}" loading="lazy"><span>${clock(f.t)}${u.has(f.id) ? ' · in notes' : ''}</span></button>`).join('');
}
$('#pics').onclick = e => { const b = e.target.closest('button'); b && seek(b.dataset.t); };

function drawWords() {
  const q = $('#wordFind').value.trim().toLowerCase();
  const rows = cur.lines.filter(l => !q || l.text.toLowerCase().includes(q));
  const mark = t => q ? esc(t).replace(new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/[&<>"']/g, c => esc(c)), 'gi'), m => `<mark>${m}</mark>`) : esc(t);
  $('#wordList').innerHTML = rows.slice(0, 1500).map(l => `<p data-t="${l.t}"><b>${clock(l.t)}</b>${mark(l.text)}</p>`).join('') || '<p>No match.</p>';
}
$('#wordFind').oninput = drawWords;
$('#wordList').onclick = e => { const p = e.target.closest('p[data-t]'); p && seek(p.dataset.t); };
for (const [tab, show, hide] of [['#tabPics', '#pics', '#words'], ['#tabWords', '#words', '#pics']])
  $(tab).onclick = () => { $(show).hidden = false; $(hide).hidden = true;
    $('#tabPics').setAttribute('aria-selected', tab === '#tabPics'); $('#tabWords').setAttribute('aria-selected', tab === '#tabWords'); };

function figureEl(f) {
  const t = at(f.frame)?.t ?? 0;
  const el = document.createElement('figure');
  el.dataset.f = f.frame;
  el.innerHTML = `<div class="shot"><img src="/media/${cur.video.id}/${esc(f.frame)}.jpg" alt="Screenshot at ${clock(t)}" loading="lazy">
    <div class="acts"><button type="button" data-act="swap">Swap</button><button type="button" data-act="rmfig">Remove</button></div></div>
    <figcaption><button type="button" class="ts" data-t="${t}">${clock(t)}</button><span></span></figcaption>`;
  if (f.caption) el.querySelector('figcaption span').append(...md(f.caption, cur.video.duration, true).childNodes);
  return el;
}

function sectionEl(s, i) {
  const el = document.createElement('section');
  el.className = 'sec'; el.id = 's-' + s.id; el.dataset.i = i;
  el.innerHTML = `<div class="cue"><button type="button" class="ts start" data-t="${s.start}">${clock(s.start)}</button>
    ${s.cue ? `<p>${esc(s.cue)}</p>` : ''}
    <div class="secacts"><button type="button" class="small" data-act="edit">Edit</button><button type="button" class="small" data-act="delsec">Delete</button></div></div>
    <div class="body"><h2>${esc(s.heading)}</h2></div>`;
  const body = el.querySelector('.body');
  const blocks = [...md(s.body, cur.video.duration).children];
  body.append(...blocks);
  // each picture goes after the first passage that reaches the moment it was on screen
  for (const f of s.figures) {
    const t = at(f.frame)?.t ?? 0;
    const after = blocks.find(b => [...b.querySelectorAll('.ts')].some(x => +x.dataset.t >= t - 3));
    const fig = figureEl(f);
    if (after) { after.after(fig); blocks.splice(blocks.indexOf(after) + 1, 0, fig); }
    else { body.append(fig); blocks.push(fig); }
  }
  return el;
}

function drawPaper() {
  const p = $('#paper'), n = cur.note, v = cur.video;
  if (!n) {
    p.innerHTML = `<header class="head"><h1>${esc(v.title)}</h1><p class="lede">The video and its pictures are saved, but the notes weren't written.</p>
      <div class="tools"><button type="button" class="go" id="redo">Write the notes</button><button type="button" class="ghost" id="del">Delete</button></div></header>`;
  } else {
    const figs = n.sections.reduce((a, s) => a + s.figures.length, 0);
    const made = new Date(n.created * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
    p.innerHTML = `<header class="head">
      <h1>${esc(n.title)}</h1>
      ${n.one_line ? `<p class="lede">${esc(n.one_line)}</p>` : ''}
      <div class="meta"><span>${esc(v.channel)}</span><span>${clock(v.duration)} video</span><span>${n.sections.length} sections</span>
        <span>${figs} screenshot${figs === 1 ? '' : 's'}</span><span>Written by ${NAMES[n.engine] || n.engine}${n.cost ? ` for about $${n.cost.toFixed(2)}` : ''}, ${made}</span>
        <a href="https://www.youtube.com/watch?v=${esc(v.id)}" target="_blank" rel="noopener">Open on YouTube</a></div>
      <div class="tools">
        <button type="button" id="exMd">Markdown and images</button><button type="button" id="exHtml">Save as a web page</button>
        <button type="button" id="print">Print or PDF</button><button type="button" id="redo">Write again</button>
        ${cur.previous ? '<button type="button" id="prev">Earlier version</button>' : ''}
        <button type="button" class="ghost" id="del">Delete</button></div></header>
      <nav class="jump" aria-label="Sections">${n.sections.map(s => `<a href="#s-${s.id}" data-sec="${s.id}">${esc(s.heading)}</a>`).join('')}</nav>`;
    n.sections.forEach((s, i) => p.append(sectionEl(s, i)));
    const end = document.createElement('div');
    end.className = 'end';
    end.innerHTML = (n.summary ? `<section class="summary"><h2>Summary</h2><div class="sum"></div></section>` : '')
      + (n.takeaways.length ? `<section><h2>Remember</h2><ol class="takeaways">${n.takeaways.map(t => `<li><span>${esc(t)}</span></li>`).join('')}</ol></section>` : '')
      + (n.terms.length ? `<section><h2>Terms</h2><dl class="terms">${n.terms.map(t => `<div><dt>${esc(t.term)}</dt><dd>${esc(t.meaning)}</dd></div>`).join('')}</dl></section>` : '')
      + (n.questions.length ? `<section class="quiz"><h2>Test yourself</h2>${n.questions.map(q => `<details><summary>${esc(q.question)}</summary><p>${esc(q.answer)}</p></details>`).join('')}</section>` : '');
    if (n.summary) end.querySelector('.sum').append(...md(n.summary, v.duration).childNodes);
    end.querySelectorAll('.takeaways span, .terms dd, .quiz p').forEach(x => x.replaceChildren(...md(x.textContent, v.duration, true).childNodes));
    p.append(end);
  }
  const on = (id, f) => { const b = p.querySelector(id); if (b) b.onclick = f; };
  on('#exMd', () => location.href = `/api/note/${v.id}/markdown.zip`);
  on('#exHtml', exportPage);
  on('#print', () => print());
  on('#redo', () => { $('#againErr').textContent = ''; $('#againEngine').value = n?.engine || store.get('engine') || 'claude';
    $('#againDetail').value = n?.detail || 'deep'; $('#againFocus').value = n?.focus || ''; $('#again').showModal(); });
  on('#prev', async () => {
    await send(`/api/note/${v.id}/restore`);
    await openNote(v.id);
    toast('Showing the earlier version', async () => { await send(`/api/note/${v.id}/restore`); openNote(v.id); });
  });
  on('#del', async () => {
    if (!confirm(`Delete the notes and screenshots for “${n?.title || v.title}”? This can't be undone.`)) return;
    await api(`/api/note/${v.id}`, { method: 'DELETE' });
    location.hash = '#/'; toast('Deleted');
  });
}

async function put(undoLabel, before) {
  const y = scrollY;
  try {
    cur.note = await send(`/api/note/${cur.video.id}`, cur.note, 'PUT');
  } catch (e) { toast(e.message); }
  drawPaper(); drawStrip(); scrollTo(0, y);
  if (undoLabel) toast(undoLabel, async () => { cur.note = before; await put(); });
}
const copy = x => JSON.parse(JSON.stringify(x));

$('#paper').onclick = e => {
  const ts = e.target.closest('.ts');
  if (ts) { seek(ts.dataset.t); return; }
  const jump = e.target.closest('a[data-sec]');
  if (jump) { e.preventDefault(); document.getElementById('s-' + jump.dataset.sec)?.scrollIntoView({ behavior: 'smooth' }); return; }
  if (e.target.matches('figure img')) { zoom(e.target.src); return; }
  const b = e.target.closest('button[data-act]');
  if (!b) return;
  const sec = b.closest('.sec'), i = +sec.dataset.i, s = cur.note.sections[i];
  const fig = b.closest('figure'), fi = fig ? s.figures.findIndex(f => f.frame === fig.dataset.f) : -1;
  const before = copy(cur.note);
  if (b.dataset.act === 'edit') editSection(sec, i);
  if (b.dataset.act === 'delsec') { cur.note.sections.splice(i, 1); put(`Deleted “${s.heading}”`, before); }
  if (b.dataset.act === 'rmfig') { s.figures.splice(fi, 1); put('Screenshot removed', before); }
  if (b.dataset.act === 'swap') pick(`Swap the picture in “${s.heading}”`, at(s.figures[fi].frame)?.t ?? s.start, s.figures[fi].frame, id => {
    s.figures[fi].frame = id; put('Picture swapped', before);
  });
};

function zoom(src) {
  const d = document.createElement('dialog');
  d.className = 'zoom';
  d.innerHTML = `<img src="${esc(src)}" alt="">`;
  d.onclick = () => d.close();
  d.onclose = () => d.remove();
  document.body.append(d); d.showModal();
}

function editSection(el, i) {
  const s = copy(cur.note.sections[i]);
  const draw = () => {
    el.innerHTML = `<div class="cue"></div><form class="body edit">
      <label for="eHead">Heading</label><input id="eHead" value="${esc(s.heading)}">
      <div class="row2"><div><label for="eStart">Starts at</label><input id="eStart" value="${clock(s.start)}" pattern="\\d{1,2}(:\\d{2}){1,2}"></div>
      <div><label for="eCue">Question in the margin</label><input id="eCue" value="${esc(s.cue)}"></div></div>
      <label for="eBody">Notes <span class="soft">Markdown. Write [3:41] to link a moment, $x^2$ for math.</span></label>
      <textarea id="eBody">${esc(s.body)}</textarea>
      <label>Screenshots</label>
      ${s.figures.map((f, k) => `<div class="efig" data-k="${k}"><img src="/media/${cur.video.id}/${esc(f.frame)}.jpg" alt="">
        <textarea class="cap" aria-label="Caption" placeholder="Caption">${esc(f.caption)}</textarea>
        <button type="button" class="small" data-x="rm">Remove</button></div>`).join('') || '<p class="small">None.</p>'}
      <div class="row"><button type="button" data-x="add">Add a picture</button></div>
      <div class="row"><button type="submit" class="go">Save</button><button type="button" class="ghost" data-x="cancel">Cancel</button></div></form>`;
    const ta = el.querySelector('#eBody');
    ta.style.height = Math.min(Math.max(ta.scrollHeight + 4, 240), innerHeight * .7) + 'px';
  };
  const grab = () => {
    s.heading = el.querySelector('#eHead').value; s.cue = el.querySelector('#eCue').value; s.body = el.querySelector('#eBody').value;
    const t = el.querySelector('#eStart').value.trim();
    if (/^\d{1,2}(:\d{2}){1,2}$/.test(t)) s.start = Math.min(secs(t), cur.video.duration);
    el.querySelectorAll('.efig').forEach(r => s.figures[+r.dataset.k].caption = r.querySelector('.cap').value);
  };
  draw();
  el.querySelector('#eHead').focus();
  el.onclick = e => {
    const x = e.target.closest('[data-x]')?.dataset.x;
    if (!x) return;
    e.stopPropagation();
    grab();
    if (x === 'cancel') { el.onclick = null; el.replaceWith(sectionEl(cur.note.sections[i], i)); }
    if (x === 'rm') { s.figures.splice(+e.target.closest('.efig').dataset.k, 1); draw(); }
    if (x === 'add') pick(`Add a picture to “${s.heading}”`, s.start, null, id => {
      if (!s.figures.some(f => f.frame === id)) s.figures.push({ frame: id, caption: '' });
      draw();
    }, s.figures.map(f => f.frame));
  };
  el.querySelector('form').onsubmit = e => {
    e.preventDefault(); grab();
    const before = copy(cur.note);
    cur.note.sections[i] = s;
    cur.note.sections.sort((a, b) => a.start - b.start);
    put(null, before).then(() => toast('Saved', async () => { cur.note = before; await put(); }));
  };
}

/* ---------- choosing a picture */

let onPick = null;
function pick(title, near, current, done, alsoTaken = []) {
  onPick = done;
  $('#pickTitle').textContent = title;
  $('#pickErr').textContent = '';
  const taken = new Set([...used(), ...alsoTaken]);
  const t = now();
  $('#pickSnap').textContent = `Screenshot the player at ${clock(t)}`;
  $('#pickSnap').dataset.t = t;
  $('#pickGrid').innerHTML = cur.frames.map(f => `<button type="button" data-id="${esc(f.id)}" ${taken.has(f.id) && f.id !== current ? 'disabled' : ''}
    class="${Math.abs(f.t - near) < 90 ? 'near' : ''}"><img src="/media/${cur.video.id}/${esc(f.id)}.jpg" alt="Picture at ${clock(f.t)}" loading="lazy">
    <span>${clock(f.t)}${f.id === current ? ' · now' : taken.has(f.id) ? ' · used' : ''}</span></button>`).join('');
  $('#picker').showModal();
  const close = [...$('#pickGrid').children].sort((a, b) => Math.abs(at(a.dataset.id).t - near) - Math.abs(at(b.dataset.id).t - near))[0];
  close?.scrollIntoView({ block: 'center' });
}
$('#pickClose').onclick = () => $('#picker').close();
$('#pickGrid').onclick = e => {
  const b = e.target.closest('button[data-id]');
  if (!b || b.disabled) return;
  $('#picker').close(); onPick?.(b.dataset.id);
};
async function snapshot(t) {
  const f = await send(`/api/note/${cur.video.id}/shot`, { t });
  if (!at(f.id)) { cur.frames.push(f); cur.frames.sort((a, b) => a.t - b.t); }
  return f;
}
$('#pickSnap').onclick = async () => {
  const b = $('#pickSnap'); b.disabled = true; b.textContent = 'Taking the screenshot…';
  try { const f = await snapshot(+b.dataset.t); drawStrip(); $('#picker').close(); onPick?.(f.id); }
  catch (e) { $('#pickErr').textContent = e.message; }
  b.disabled = false; b.textContent = `Screenshot the player at ${clock(+b.dataset.t)}`;
};

$('#snap').onclick = async () => {
  if (!cur?.note) return;
  const b = $('#snap'), t = now();
  b.disabled = true; b.textContent = 'Taking the screenshot…';
  try {
    const f = await snapshot(t);
    const secs = cur.note.sections;
    const i = Math.max(0, secs.reduce((k, s, j) => s.start <= t ? j : k, 0));
    const before = copy(cur.note);
    if (!secs[i].figures.some(x => x.frame === f.id)) secs[i].figures.push({ frame: f.id, caption: '' });
    await put(`Added to “${secs[i].heading}”`, before);
    document.querySelector(`figure[data-f="${f.id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  } catch (e) { toast(e.message); }
  b.disabled = false; b.textContent = 'Screenshot this moment';
};

/* ---------- writing again */

$('#againClose').onclick = () => $('#again').close();
$('#againForm').onsubmit = async e => {
  e.preventDefault();
  const ok = await startJob({ link: cur.video.id, engine: $('#againEngine').value, detail: $('#againDetail').value,
    language: $('#againLanguage').value.trim(), focus: $('#againFocus').value.trim() }, $('#againErr'));
  if (ok) $('#again').close();
};

/* ---------- a page to keep or send */

async function exportPage() {
  const b = document.querySelector('#exHtml'); b.disabled = true; b.textContent = 'Packing…';
  try {
    const css = await (await fetch('/static/style.css')).text();
    const page = $('#paper').cloneNode(true);
    page.querySelectorAll('.tools,.secacts,.acts').forEach(x => x.remove());
    page.querySelectorAll('button.ts').forEach(x => {
      const a = document.createElement('a');
      a.className = x.className; a.textContent = x.textContent; a.target = '_blank';
      a.href = `https://www.youtube.com/watch?v=${cur.video.id}&t=${Math.floor(x.dataset.t)}s`;
      x.replaceWith(a);
    });
    for (const img of page.querySelectorAll('img')) {
      const blob = await (await fetch(img.src)).blob();
      img.src = await new Promise(ok => { const r = new FileReader(); r.onload = () => ok(r.result); r.readAsDataURL(blob); });
      img.removeAttribute('loading');
    }
    const fonts = document.querySelector('link[href*="fonts.googleapis"]').outerHTML;
    const html = `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(cur.note.title)}</title>${fonts}<style>${css}
.solo{max-width:1080px;margin:0 auto;padding:clamp(0px,2vw,24px)}a.ts{text-decoration:none}</style></head>
<body><main class="solo"><article class="paper">${page.innerHTML}</article></main></body></html>`;
    save(cur.note.title.replace(/[\\/:*?"<>|]+/g, ' ').slice(0, 80) + '.html', new Blob([html], { type: 'text/html' }));
  } catch (e) { toast('Couldn\'t make the page: ' + e.message); }
  b.disabled = false; b.textContent = 'Save as a web page';
}

/* ---------- which page */

function route() {
  const m = location.hash.match(/^#\/v\/([\w-]{11})$/);
  $('#home').hidden = !!m; $('#note').hidden = !m;
  if (m) openNote(m[1]);
  else { document.title = 'Video notes'; cur = null; player?.pauseVideo?.(); loadLibrary(); }
}
addEventListener('hashchange', route);

(async () => {
  await loadSettings().catch(() => {});
  route();
  const running = await api('/api/jobs').catch(() => []);
  const id = running[0]?.id || store.get('job');
  if (id) follow(id);
})();
}
