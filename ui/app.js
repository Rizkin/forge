'use strict';
/* Forge UI, slice 1: read-only. Hash routes, polls every 15 s, builds the page with textContent only (a note title can never inject markup).
   Browser storage holds three things: the palette, sound on/off and DAG node positions. Nothing else. */
const $ = (s, r = document) => r.querySelector(s);
const KEYS = {palette: 'phase.forge.palette.v1', sound: 'phase.forge.sound.v1', layout: 'phase.forge.layout.v1'};
const ls = {get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); return true; } catch { return false; } }};
const POLL_MS = 15000;

function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k === 'tone') e.style.setProperty('--tone', v);
    else if (k === 'css') for (const [a, b] of Object.entries(v)) e.style.setProperty(a, b);
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat(Infinity)) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}

/* ---------- state ---------- */
const S = {projects: [], project: null, route: null, data: {}, sig: '', fetchedAt: 0, error: null, filter: null, query: '', epic: '', orchTask: '',
  dagSel: null, layout: {}, rolesEpic: '', soundOn: false};
try { S.layout = JSON.parse(ls.get(KEYS.layout) || '{}') || {}; } catch { S.layout = {}; }

const ST = {todo: {label: 'Todo', tone: 'var(--open)'}, doing: {label: 'Doing', tone: 'var(--work)'}, blocked: {label: 'Blocked', tone: 'var(--blocked)'},
  done: {label: 'Done', tone: 'var(--done)'}};
const stInfo = s => ST[s] || {label: String(s), tone: 'var(--muted)'};
const MATCH = {EXACT: 'var(--done)', RELATED: 'var(--open)', NEAREST: 'var(--action)', GAP: 'var(--blocked)'};
const pill = (label, tone, cls) => h('span', {class: 'status' + (cls ? ' ' + cls : ''), tone}, label);
const statusPill = s => pill(stInfo(s).label, stInfo(s).tone);
const matchPill = m => pill(m || 'UNLABELLED', MATCH[m] || 'var(--muted)');
const dur = s => s == null ? '–' : s < 60 ? Math.round(s) + ' s' : s < 3600 ? Math.round(s / 60) + ' min' : Math.floor(s / 3600) + ' h ' + String(Math.round(s % 3600 / 60)).padStart(2, '0') + ' min';
const when = ts => ts ? new Date(ts * 1000).toLocaleString() : '–';
const enc = encodeURIComponent;

/* ---------- palette and sound ---------- */
function setTheme(rgb) {
  document.documentElement.dataset.theme = rgb ? 'rgb' : 'original';
  const b = $('#theme');
  if (b) { b.textContent = rgb ? '◧ Neon RGB' : '◧ Original'; b.setAttribute('aria-pressed', rgb); }
  terrain();
}
const WAV = {press: 'sounds/button-press.wav', on: 'sounds/sound-enabled.wav', saved: 'sounds/issue-saved.wav'};
function sound(name) {
  if (!S.soundOn) return;
  try { const a = new Audio(WAV[name]); a.volume = 0.5; a.play().catch(() => {}); } catch { /* audio unavailable: the UI works without it */ }
}
function setSound(on, announce) {
  S.soundOn = on;
  const b = $('#audio');
  b.textContent = on ? '♪ Sound on' : '♪ Sound off';
  b.setAttribute('aria-pressed', on);
  ls.set(KEYS.sound, on ? '1' : '0');
  if (on && announce) sound('on');
}
function terrain() {
  const c = $('canvas');
  if (!c) return;
  const ctx = c.getContext('2d'), w = c.clientWidth, hh = c.clientHeight, k = Math.min(devicePixelRatio, 2);
  if (!w || !hh) return;
  c.width = w * k; c.height = hh * k; ctx.scale(k, k);
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const ink = ctx.createLinearGradient(0, 0, w, hh);
  ink.addColorStop(0, css('--work')); ink.addColorStop(.55, css('--action')); ink.addColorStop(1, css('--blocked'));
  ctx.strokeStyle = ink; ctx.lineWidth = 1.15;
  for (let row = 0; row < 48; row++) {
    ctx.globalAlpha = .5 + .45 * Math.sin(Math.PI * row / 48); ctx.beginPath();
    for (let i = 0; i <= 110; i++) {
      const u = i / 110, v = row / 48, ridge = (a, b, s) => Math.exp(-((u - a) ** 2 + (v - b) ** 2) / s);
      const height = .72 * ridge(.62, .47, .037) + .39 * ridge(.27, .75, .032) + .41 * ridge(.9, .26, .023);
      const y = hh * (.48 + v * .92 - height * .97 + .038 * Math.sin(u * 24 + v * 9));
      if (i === 0) ctx.moveTo(0, y); else ctx.lineTo(w * u, y);
    }
    ctx.stroke();
  }
}

/* ---------- routing and data ---------- */
const SCREENS = [['overview', 'Overview', '⊞'], ['board', 'Board', '▤'], ['lanes', 'Lanes', '≣'], ['roles', 'Roles & Skills', '☷'],
  ['orchestration', 'Orchestration', '⌁'], ['gates', 'Gates', '◆'], ['history', 'History', '◔'], ['activity', 'Activity', '≋']];
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, ''), [path, q] = raw.split('?');
  const parts = path.split('/').filter(Boolean).map(decodeURIComponent);
  return {name: parts[0] || 'overview', sub: parts[1] || null, p: new URLSearchParams(q || '').get('p')};
}
const href = path => '#/' + path + '?p=' + enc(S.project || '');
const NEED = {overview: ['board', 'live'], board: ['board', 'live'], task: ['task', 'live'], lanes: ['live'], roles: ['roles'], orchestration: ['orchestration', 'board'],
  gates: ['live', 'board'], history: ['history'], activity: ['activity']};
function url(key, r) {
  const p = 'project=' + enc(S.project || '');
  if (key === 'task') return '/api/task?' + p + '&id=' + enc(r.sub || '');
  if (key === 'orchestration') return '/api/orchestration?' + p + (S.orchTask ? '&task=' + enc(S.orchTask) : '');
  return '/api/' + key + '?' + p;
}
async function api(path) {
  const r = await fetch(path, {cache: 'no-store'});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(j.error || r.statusText), {status: r.status});
  return j;
}
async function refresh(navigated) {
  const r = S.route = parseHash();
  try {
    if (!S.projects.length) {
      S.projects = (await api('/api/projects')).projects;
      const sel = $('#project');
      sel.replaceChildren(...S.projects.map(p => h('option', {value: p.name}, p.name)));
    }
    S.project = (S.projects.find(p => p.name === r.p) || S.projects[0] || {}).name || null;
    $('#project').value = S.project || '';
    const keys = NEED[r.name === 'task' ? 'task' : r.name] || [];
    const got = S.project ? await Promise.all(keys.map(async k => [k, await api(url(k, r))])) : [];
    const next = Object.fromEntries(got);
    S.error = null;
    const sig = JSON.stringify([r, next]);
    S.fetchedAt = Date.now();
    if (navigated || sig !== S.sig) { S.data = {...S.data, ...next}; S.sig = sig; render(navigated); }
  } catch (e) {
    S.error = e.message || 'unreachable';
    render(false);
  }
  tick();
}
function tick() {
  const el = $('#updated');
  if (!S.fetchedAt) return;
  const n = Math.round((Date.now() - S.fetchedAt) / 1000);
  el.textContent = (S.error ? 'NOT UPDATED · ' : '') + 'updated ' + n + ' s ago';
}

/* ---------- shared pieces ---------- */
function nav() {
  $('#nav').replaceChildren(...SCREENS.map(([id, label, glyph]) => h('a', {class: 'nav', href: href(id), 'aria-current': S.route.name === id || (id === 'board' && S.route.name === 'task') ? 'page' : null}, h('i', {'aria-hidden': 'true'}, glyph), label)));
}
function tabs(base, items, cur) {
  return h('nav', {class: 'tabs', 'aria-label': 'Views'}, items.map(([id, label]) => h('a', {class: 'tab', href: href(base + '/' + id), 'aria-current': cur === id ? 'page' : null}, label)));
}
function bar(pct) { return h('span', {class: 'bar', role: 'img', 'aria-label': pct + ' percent done'}, h('b', {css: {width: pct + '%'}})); }
function key(label, attrs) { return h('a', Object.assign({class: 'key'}, attrs), h('span', {}, label)); }
function emptyMsg(t) { return h('div', {class: 'empty'}, t); }
function errorPanel() {
  return S.error ? h('div', {class: 'panel warn', role: 'alert'}, h('strong', {}, 'Cannot reach the UI server or the data. '), h('span', {}, S.error), h('p', {}, 'Showing the last data received. Retrying every 15 s.')) : null;
}
function taskMap() { return Object.fromEntries((S.data.board ? S.data.board.tasks : []).map(t => [t.id, t])); }
function liveMap() { return Object.fromEntries((S.data.live ? S.data.live.tasks : []).map(t => [t.id, t])); }

/* ---------- Overview ---------- */
function overview() {
  const b = S.data.board, lv = S.data.live;
  if (!b || !lv) return emptyMsg('Loading…');
  const stale = lv.tasks.filter(t => t.stale), idle = lv.lanes.filter(l => l.state === 'idle');
  const metrics = [['todo', 'Todo', b.counts.todo, 'var(--open)'], ['doing', 'Doing', b.counts.doing, 'var(--work)'], ['blocked', 'Blocked', b.counts.blocked, 'var(--blocked)'],
    ['done', 'Done', b.counts.done, 'var(--done)'], ['stale', 'STALE', stale.length, 'var(--blocked)'], ['idle', 'Idle lanes', idle.length, 'var(--open)']];
  const region = h('div', {id: 'queue', 'data-key': 'queue'});
  const fillQueue = () => region.replaceChildren(queue(b, lv, stale, idle));
  const mrow = h('div', {class: 'metrics', role: 'group', 'aria-label': 'Filter by state'}, metrics.map(([id, label, n, tone]) =>
    h('button', {class: 'metric', type: 'button', tone, 'aria-pressed': S.filter === id, 'data-key': 'm-' + id, onclick: e => {
      S.filter = S.filter === id ? null : id;
      for (const m of mrow.children) m.setAttribute('aria-pressed', m.dataset.key === 'm-' + S.filter);
      fillQueue();
      $('.metric[data-key="m-' + id + '"]').focus();
    }}, h('small', {}, label), h('strong', {}, n))));
  const search = h('input', {type: 'search', 'aria-label': 'Search tasks', placeholder: 'Search id, title, role…', value: S.query, 'data-key': 'query', oninput: e => { S.query = e.target.value; fillQueue(); }});
  fillQueue();
  return h('div', {}, errorPanel(),
    h('section', {class: 'hero'}, h('canvas', {'aria-hidden': 'true'}), h('div', {}, h('span', {class: 'kicker'}, '◆ ' + (S.project || '').toUpperCase()), h('h1', {}, 'Project overview'),
      h('p', {}, b.counts.total + ' tasks · ' + b.counts.pct + '% done · read-only view'))),
    mrow, alerts(lv.alerts),
    h('section', {}, h('div', {class: 'heading'}, h('h2', {}, 'Queue'), h('span', {class: 'hint'}, S.filter ? 'Filter: ' + (metrics.find(m => m[0] === S.filter) || [])[1] : 'All tasks')),
      h('div', {class: 'filters'}, search), region));
}
function alerts(list) {
  if (!list || !list.length) return h('p', {class: 'hint'}, 'No alerts.');
  const tone = {stale: 'var(--blocked)', quota: 'var(--blocked)', gate: 'var(--action)', idle: 'var(--open)', refused: 'var(--blocked)'};
  const label = {stale: 'STALE', quota: 'QUOTA', gate: 'NEEDS YOU', idle: 'IDLE', refused: 'REFUSED'};
  return h('ul', {class: 'alerts', 'aria-label': 'Alerts'}, list.map(a => h('li', {tone: tone[a.kind] || 'var(--muted)'}, pill(label[a.kind] || a.kind.toUpperCase(), tone[a.kind] || 'var(--muted)'),
    a.task ? h('a', {href: href('task/' + enc(a.task))}, a.task) : null, h('span', {}, (a.text || '').replace(/^\S+: /, '')), a.since ? h('small', {class: 'hint'}, when(a.since)) : null)));
}
function queue(b, lv, stale, idle) {
  const q = S.query.trim().toLowerCase(), live = liveMap(), staleIds = new Set(stale.map(t => t.id));
  if (S.filter === 'idle') {
    if (!idle.length) return emptyMsg('No idle lanes.');
    return h('div', {class: 'queue'}, idle.map(l => h('div', {class: 'row', tone: 'var(--open)'}, h('span', {class: 'subject'}, h('small', {}, 'LANE ' + l.lane), h('strong', {}, 'Idle')),
      pill('Idle · ' + (l.reason || 'unknown'), 'var(--open)'), h('span', {class: 'tier'}, ''), h('span', {class: 'live'}, l.reason === 'unknown' ? 'reason unknown' : 'reason: ' + l.reason))));
  }
  const rows = b.tasks.filter(t => (!S.filter || (S.filter === 'stale' ? staleIds.has(t.id) : t.status === S.filter)) &&
    (!q || [t.id, t.title, t.status, ...t.roles].join(' ').toLowerCase().includes(q)));
  if (!rows.length) return emptyMsg('No matching tasks. Clear the filter or the search.');
  return h('div', {}, h('div', {class: 'queue'}, h('div', {class: 'listhead mono', 'aria-hidden': 'true'}, h('span', {}, 'Task / story'), h('span', {}, 'State'), h('span', {}, 'Tier'), h('span', {}, 'Live')),
    rows.map(t => {
      const l = live[t.id];
      return h('a', {class: 'row', href: href('task/' + enc(t.id)), tone: stInfo(t.status).tone, 'data-key': 'row-' + t.id},
        h('span', {class: 'subject'}, h('small', {}, t.id + ' / ' + (t.story || 'no story')), h('strong', {}, t.title)),
        h('span', {}, statusPill(t.status), staleIds.has(t.id) ? ' ' : null, staleIds.has(t.id) ? pill('⚠ STALE', 'var(--blocked)') : null),
        h('span', {class: 'tier'}, t.tier != null ? 'Tier ' + t.tier : ''),
        h('span', {class: 'live muted'}, l ? (l.step || 'running') + ' · ' + dur(l.elapsed_s) : (t.status === 'doing' ? 'no live data' : '')));
    })), h('div', {class: 'bottom'}, h('span', {}, rows.length + ' of ' + b.tasks.length + ' tasks'), h('span', {}, 'Read-only · polls every 15 s')));
}

/* ---------- Board ---------- */
function boardFilters(b) {
  const epic = h('select', {'aria-label': 'Filter by epic', onchange: e => { S.epic = e.target.value; render(false); }},
    h('option', {value: ''}, 'All epics'), b.epics.map(x => h('option', {value: x.id, selected: S.epic === x.id}, x.title || x.id)));
  const search = h('input', {type: 'search', 'aria-label': 'Search tasks', placeholder: 'Search id, title, role…', value: S.query, 'data-key': 'bq', oninput: e => { S.query = e.target.value; render(false); }});
  return h('div', {class: 'filters'}, epic, search);
}
function boardTasks(b) {
  const q = S.query.trim().toLowerCase();
  return b.tasks.filter(t => (!S.epic || t.epic === S.epic) && (!q || [t.id, t.title, ...t.roles].join(' ').toLowerCase().includes(q)));
}
function board() {
  const b = S.data.board;
  if (!b) return emptyMsg('Loading…');
  const sub = ['kanban', 'tree', 'deps', 'gantt'].includes(S.route.sub) ? S.route.sub : 'kanban', live = liveMap();
  const body = {kanban, tree, deps, gantt}[sub](b, boardTasks(b), live);
  return h('div', {}, errorPanel(), h('div', {class: 'heading'}, h('h2', {}, 'Board'), h('span', {class: 'hint'}, b.counts.total + ' tasks · ' + b.counts.pct + '% done')),
    tabs('board', [['kanban', 'Kanban'], ['tree', 'Tree'], ['deps', 'Dependencies'], ['gantt', 'Gantt']], sub), boardFilters(b), body);
}
function taskCard(t, live) {
  const l = live[t.id];
  return h('a', {class: 'card', href: href('task/' + enc(t.id)), tone: stInfo(t.status).tone, 'data-key': 'card-' + t.id},
    h('small', {}, t.id + ' · Tier ' + (t.tier ?? '?') + (t.work_class === 'spike' ? ' · spike' : '')), h('strong', {}, t.title),
    h('div', {class: 'chips'}, t.roles.map(r => h('span', {class: 'chip'}, r)), l && l.stale ? pill('⚠ STALE', 'var(--blocked)') : null, l && !l.stale ? pill('Live · ' + (l.step || 'running'), 'var(--work)') : null),
    t.blocked_by.length ? h('small', {}, 'after ' + t.blocked_by.join(', ')) : null);
}
function kanban(b, tasks, live) {
  return h('div', {class: 'kanban'}, ['todo', 'doing', 'blocked', 'done'].map(s => {
    const items = tasks.filter(t => t.status === s);
    return h('section', {class: 'col', tone: stInfo(s).tone, 'aria-label': stInfo(s).label}, h('h3', {}, stInfo(s).label, h('span', {class: 'muted'}, items.length)),
      items.length ? items.map(t => taskCard(t, live)) : h('div', {class: 'empty'}, 'none'));
  }));
}
function tree(b, tasks, live) {
  const ids = new Set(tasks.map(t => t.id));
  const epics = b.epics.length ? b.epics : [{id: '', title: 'Tasks', counts: b.counts, stories: b.stories.map(s => s.id)}];
  const taskItem = t => h('li', {}, h('a', {class: 'row', href: href('task/' + enc(t.id)), tone: stInfo(t.status).tone, 'data-key': 'tr-' + t.id},
    h('span', {class: 'subject'}, h('small', {}, t.id), h('strong', {}, t.title)), statusPill(t.status),
    h('span', {class: 'tier'}, t.tier != null ? 'Tier ' + t.tier : ''), h('span', {class: 'live muted'}, live[t.id] ? 'live' : '')));
  const storyItem = s => {
    const mine = tasks.filter(t => t.story === s.id && ids.has(t.id));
    const head = h('summary', {}, h('span', {}, s.title || s.id), bar(s.counts.pct), h('span', {class: 'muted'}, s.counts.done + '/' + s.counts.total));
    const list = h('ul', {}, mine.length ? mine.map(taskItem) : h('li', {class: 'hint'}, 'no tasks match'));
    return h('li', {}, h('details', {open: true, 'data-key': 'st-' + s.id}, head, list));
  };
  const epicItem = e => {
    const head = h('summary', {}, h('strong', {}, e.title || e.id), bar(e.counts.pct), h('span', {class: 'muted'}, e.counts.done + '/' + e.counts.total + ' done · ' + e.counts.pct + '%'));
    const list = h('ul', {}, b.stories.filter(s => s.epic === e.id || !e.id).map(storyItem));
    return h('li', {}, h('details', {open: true, 'data-key': 'ep-' + e.id}, head, list));
  };
  return h('ul', {class: 'tree', 'aria-label': 'Epics, stories and tasks'}, epics.filter(e => !S.epic || e.id === S.epic).map(epicItem));
}

/* DAG shared by the dependency view */
const NODE_W = 176, NODE_H = 70, GAP_X = 52, GAP_Y = 20;
function placeDeps(tasks) {
  const cols = {};
  tasks.forEach(t => (cols[t.depth] = cols[t.depth] || []).push(t));
  const pos = {};
  for (const [d, list] of Object.entries(cols)) list.forEach((t, i) => { pos[t.id] = [12 + d * (NODE_W + GAP_X), 12 + i * (NODE_H + GAP_Y)]; });
  return pos;
}
const lkey = id => (S.project || '') + ':' + id;
function saveLayout() { if (!ls.set(KEYS.layout, JSON.stringify(S.layout))) $('#notice').textContent = 'Layout available for this session only: browser storage is unavailable.'; }
function edgePath(a, b) {
  const x = a[0] + NODE_W, y = a[1] + NODE_H / 2, ex = b[0] - 3, ey = b[1] + NODE_H / 2, bend = Math.max(28, Math.abs(ex - x) / 2);
  return 'M ' + x + ' ' + y + ' C ' + (x + bend) + ' ' + y + ' ' + (ex - bend) + ' ' + ey + ' ' + ex + ' ' + ey;
}
function deps(b, tasks, live) {
  const shown = new Set(tasks.map(t => t.id)), base = placeDeps(tasks), crit = new Set(b.critical_path), critEdges = new Set();
  b.critical_path.forEach((id, i) => { if (i) critEdges.add(b.critical_path[i - 1] + '>' + id); });
  const pos = id => (S.layout[lkey(id)] || base[id]);
  const w = Math.max(400, ...tasks.map(t => pos(t.id)[0] + NODE_W + 24)), hgt = Math.max(160, ...tasks.map(t => pos(t.id)[1] + NODE_H + 24));
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('width', w); svg.setAttribute('height', hgt); svg.setAttribute('aria-hidden', 'true');
  const box = h('div', {class: 'dag', css: {width: w + 'px', height: hgt + 'px'}}, svg);
  const nodes = {};
  const paint = () => {
    svg.replaceChildren();
    for (const e of b.edges) {
      if (!shown.has(e.from) || !shown.has(e.to)) continue;
      const p = document.createElementNS('http://www.w3.org/2000/svg', 'path'), isCrit = critEdges.has(e.from + '>' + e.to);
      p.setAttribute('d', edgePath(pos(e.from), pos(e.to)));
      p.setAttribute('class', (isCrit ? 'crit' : '') + (live[e.to] && !live[e.to].stale ? ' flow' : ''));
      svg.append(p);
    }
    for (const t of tasks) { const [x, y] = pos(t.id); nodes[t.id].style.left = x + 'px'; nodes[t.id].style.top = y + 'px'; nodes[t.id].setAttribute('aria-pressed', S.dagSel === t.id); }
  };
  const move = (id, x, y) => { S.layout[lkey(id)] = [Math.max(0, x), Math.max(0, y)]; paint(); };
  for (const t of tasks) {
    const l = live[t.id];
    const n = h('button', {class: 'node' + (crit.has(t.id) ? ' crit' : '') + (t.status === 'done' ? ' done' : ''), type: 'button', tone: stInfo(t.status).tone, 'data-key': 'n-' + t.id,
      title: t.id + ' ' + t.title, 'aria-describedby': 'dag-help'}, h('small', {}, stInfo(t.status).label + ' · Tier ' + (t.tier ?? '?') + (crit.has(t.id) ? ' · CRITICAL PATH' : '')),
      h('strong', {}, t.id + ' ' + t.title), h('span', {}, l ? (l.stale ? '⚠ STALE · ' : '') + (l.step || 'running') : (t.blocked_by.length ? 'after ' + t.blocked_by.join(', ') : 'no blockers')));
    let origin = null;
    n.addEventListener('click', () => { S.dagSel = t.id; paint(); inspectorFill(); });
    n.addEventListener('keydown', e => {
      const d = {ArrowLeft: [-10, 0], ArrowRight: [10, 0], ArrowUp: [0, -10], ArrowDown: [0, 10]}[e.key];
      if (d) { e.preventDefault(); S.dagSel = t.id; const p = pos(t.id); move(t.id, p[0] + d[0], p[1] + d[1]); saveLayout(); inspectorFill(); }
    });
    n.addEventListener('pointerdown', e => { if (e.button !== 0) return; S.dagSel = t.id; origin = [e.clientX, e.clientY, ...pos(t.id)]; n.setPointerCapture(e.pointerId); });
    n.addEventListener('pointermove', e => { if (origin) move(t.id, origin[2] + e.clientX - origin[0], origin[3] + e.clientY - origin[1]); });
    n.addEventListener('pointerup', () => { if (origin) { saveLayout(); inspectorFill(); } origin = null; });
    n.addEventListener('pointercancel', () => { if (origin) move(t.id, origin[2], origin[3]); origin = null; });
    nodes[t.id] = n; box.append(n);
  }
  const insp = h('div', {class: 'panel', 'aria-live': 'polite'});
  function inspectorFill() {
    const t = tasks.find(x => x.id === S.dagSel);
    insp.replaceChildren(...(t ? [h('small', {class: 'kicker'}, 'Selected task'), h('h3', {}, t.id + ' · ' + t.title), h('p', {}, stInfo(t.status).label + ' · tier ' + (t.tier ?? '?') + ' · blocked by ' + (t.blocked_by.join(', ') || 'nothing')),
      key('Open task →', {href: href('task/' + enc(t.id))})] : [h('p', {class: 'hint'}, 'Select a task to inspect it.')]));
  }
  paint(); inspectorFill();
  const reset = h('button', {class: 'sub', type: 'button', onclick: () => { for (const t of tasks) delete S.layout[lkey(t.id)]; saveLayout(); render(false); }}, 'Reset layout');
  return h('div', {}, h('div', {class: 'legend'}, h('span', {}, h('i'), 'critical path: the longest blocked_by chain (' + b.critical_path.length + ' tasks, ' + b.critical_remaining.length + ' still open)'),
    h('span', {}, 'Dashed moving line: a task running now'), reset),
    b.cycles.length ? h('div', {class: 'panel warn', role: 'alert'}, 'Dependency cycle involving: ' + b.cycles.join(', ')) : null,
    Object.keys(b.missing_blockers).length ? h('div', {class: 'panel warn'}, 'Blockers that are not tasks: ' + Object.entries(b.missing_blockers).map(([k, v]) => k + ' ← ' + v.join(', ')).join('; ')) : null,
    h('div', {class: 'scroll', tabindex: '0', role: 'region', 'aria-label': 'Dependency graph, scrollable'}, box),
    h('p', {class: 'hint', id: 'dag-help'}, 'Select a task to inspect it. Drag to rearrange, or focus a task and use the arrow keys. Positions are saved in this browser.'), insp);
}

function gantt(b, tasks, live) {
  const now = Date.now() / 1000, actual = tasks.filter(t => t.actual);
  const sorted = tasks.slice().sort((x, y) => x.depth - y.depth || x.id.localeCompare(y.id));
  const t0 = actual.length ? Math.min(...actual.map(t => t.actual.start)) : 0, t1 = actual.length ? Math.max(...actual.map(t => t.actual.end || now), t0 + 60) : 0;
  const maxDepth = Math.max(0, ...tasks.map(t => t.depth));
  const row = t => {
    let bars = [];
    if (actual.length && t.actual) {
      const l = 100 * (t.actual.start - t0) / (t1 - t0), w = 100 * ((t.actual.end || now) - t.actual.start) / (t1 - t0);
      bars = [h('span', {class: 'gbar', tone: stInfo(t.status).tone, css: {left: l + '%', width: Math.max(w, 0.6) + '%'}, role: 'img', 'aria-label': t.id + ' ran ' + dur((t.actual.end || now) - t.actual.start) + (t.actual.end ? '' : ', still running')})];
    } else if (!actual.length) {
      bars = [h('span', {class: 'gbar plan', tone: stInfo(t.status).tone, css: {left: (100 * t.depth / (maxDepth + 1)) + '%', width: (100 / (maxDepth + 1)) + '%'}, role: 'img', 'aria-label': t.id + ' planned in step ' + (t.depth + 1)})];
    }
    return h('div', {class: 'grow'}, h('span', {title: t.title}, h('a', {href: href('task/' + enc(t.id))}, t.id), ' ', stInfo(t.status).label),
      h('div', {class: 'track'}, bars, !t.actual && actual.length ? h('span', {class: 'muted', css: {position: 'absolute', left: '8px', top: '0', 'font-size': '11px'}}, 'no run recorded') : null));
  };
  return h('div', {}, h('p', {class: 'hint'}, actual.length ? 'Solid bars are real runs from the event spool, on one time axis from ' + when(t0) + ' to ' + (tasks.some(t => t.actual && !t.actual.end) ? 'now' : when(t1)) + '. Tasks without a recorded run have no bar.'
    : 'No runs are recorded yet. Hatched bars show the planned order only (a task starts after its blockers); they are not durations.'),
    h('div', {class: 'scroll', tabindex: '0', role: 'region', 'aria-label': 'Gantt chart, scrollable'}, h('div', {class: 'gantt'}, sorted.map(row))));
}

/* ---------- Task ---------- */
function task() {
  const t = S.data.task;
  if (!t || t.task.id !== S.route.sub) return S.error ? errorPanel() : emptyMsg('Loading…');
  const x = t.task, l = liveMap()[x.id], tl = t.timeline;
  const t0 = tl.length ? Math.min(...tl.map(r => r.start)) : 0, now = Date.now() / 1000, t1 = tl.length ? Math.max(...tl.map(r => r.end || now), t0 + 1) : 1;
  const bars = r => h('span', {class: 'track bars', 'aria-hidden': 'true'}, h('span', {class: 'gbar', tone: r.outcome === 'fail' || r.outcome === 'error' ? 'var(--blocked)' : r.running ? 'var(--work)' : 'var(--done)',
    css: {left: (100 * (r.start - t0) / (t1 - t0)) + '%', width: Math.max(0.6, 100 * ((r.end || now) - r.start) / (t1 - t0)) + '%'}}));
  const items = [...tl.map(r => ({ts: r.start, r})), ...t.points.map(p => ({ts: p.ts, p}))].sort((a, b) => a.ts - b.ts);
  const fields = [['State', statusPill(x.status)], ['Tier', x.tier ?? '–'], ['Stage', x.stage ?? '–'], ['Work class', x.work_class], ['Story', x.story || '–'], ['Epic', x.epic || '–'],
    ['Blocked by', x.blocked_by.length ? x.blocked_by.map(id => [h('a', {href: href('task/' + enc(id))}, id), ' ']) : 'nothing'], ['Roles', x.roles.join(', ') || '–'],
    ['Skills', x.skills.join(', ') || '–'], ['Verify skills', x.verify_skills.join(', ') || '–'], ['Pull request', x.pr || '–'], ['Updated', x.updated || '–'],
    ['Blocked reason', x.blocked_reason || '–'], ...Object.entries(x.telemetry).map(([k, v]) => [k.replace(/_/g, ' '), String(v)])];
  const slice2 = ['Kill', 'Pause', 'Resume', 'Relaunch', 'Change tier', 'Gate decision'];
  return h('div', {}, errorPanel(), h('div', {class: 'heading'}, h('div', {}, h('small', {class: 'kicker'}, x.id), h('h2', {}, x.title)),
    t.phoenix_url ? key('Open trace in Phoenix ↗', {href: t.phoenix_url, target: '_blank', rel: 'noopener noreferrer'}) : h('span', {class: 'hint'}, t.traces.length ? 'Phoenix link unavailable: Phoenix is not running or has no such project yet.' : 'No trace recorded for this task yet.')),
    h('div', {class: 'panel'}, h('dl', {class: 'fields'}, fields.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]))),
    h('div', {class: 'panel'}, h('h3', {}, 'Live'), l ? h('p', {}, (l.stale ? '⚠ STALE: no heartbeat for ' + dur(l.hb_age_s) + '. ' : '') + 'Step ' + (l.step || '–') + (l.activity ? ' · now in ' + l.activity : '') + ' · elapsed ' + dur(l.elapsed_s) +
      ' · tool calls ' + l.tool_calls + ' · retries ' + l.retries + ' · fix round ' + l.fix_round) : h('p', {}, 'Not running now. ' + t.tool_calls + ' tool calls and ' + t.node_runs + ' node runs recorded; retries ' + t.retries + '.')),
    t.runner ? h('div', {class: 'panel'}, h('h3', {}, 'Runner'), h('p', {}, 'Stage ' + t.runner.stage + ' · attempt ' + t.runner.attempt + ' · fix round ' + t.runner.fix_round + ' · reviews ' + t.runner.reviews +
      (t.runner.stop_reason ? ' · stopped: ' + t.runner.stop_reason : '')), h('p', {}, t.runner.history.map(hh => hh[0] + ' ' + hh[1] + ' (' + dur(hh[2]) + ')').join(' → ') || 'no steps yet')) : null,
    h('div', {class: 'panel'}, h('h3', {}, 'Controls'), h('p', {}, 'Controls arrive in slice 2. This view is read-only.'), h('div', {class: 'chips'}, slice2.map(c => h('button', {class: 'sub', type: 'button', disabled: true, 'aria-disabled': 'true'}, c + ' · slice 2')))),
    h('h3', {}, 'Node timeline'),
    items.length ? h('ol', {class: 'timeline', 'aria-label': 'Node timeline'}, items.map(i => i.r ? h('li', {}, h('span', {class: 'nm', css: {'padding-left': (i.r.depth * 14) + 'px'}}, i.r.name, i.r.attrs.cmd ? ' (' + i.r.attrs.cmd + ')' : '', i.r.attrs.model ? ' · ' + i.r.attrs.model : ''),
      h('span', {class: 'muted'}, (i.r.running ? 'running' : dur(i.r.dur_s)) + (i.r.outcome ? ' · ' + i.r.outcome : '')), bars(i.r)) :
      h('li', {}, h('span', {class: 'nm'}, h('span', {class: 'pt'}, '● '), i.p.name + (i.p.attrs.error_class ? ' (' + i.p.attrs.error_class + ')' : '')), h('span', {class: 'muted'}, when(i.p.ts)), h('span', {})))) : emptyMsg('No spans recorded for this task.'));
}

/* ---------- Lanes ---------- */
function lanes() {
  const lv = S.data.live;
  if (!lv) return emptyMsg('Loading…');
  const st = lv.lane_status;
  return h('div', {}, errorPanel(), h('div', {class: 'heading'}, h('h2', {}, 'Lanes'), h('span', {class: 'hint'}, st && st.total != null ? st.busy + ' of ' + st.total + ' busy' + (st.stopped ? ' · ' + st.stopped : '') : 'no lane data')),
    lv.lanes.length ? h('div', {class: 'grid'}, lv.lanes.map(l => h('div', {class: 'card lanecard', tone: l.state === 'busy' ? 'var(--work)' : 'var(--open)'}, h('small', {}, 'Lane ' + l.lane), h('h3', {}, l.state === 'busy' ? 'Busy' : 'Idle'),
      h('dl', {}, h('dt', {}, 'State'), h('dd', {}, pill(l.state === 'busy' ? 'Busy' : 'Idle', l.state === 'busy' ? 'var(--work)' : 'var(--open)')),
        l.task ? [h('dt', {}, 'Task'), h('dd', {}, h('a', {href: href('task/' + enc(l.task))}, l.task), l.tier ? ' · tier ' + l.tier : '')] : null,
        l.state !== 'busy' ? [h('dt', {}, 'Idle reason'), h('dd', {}, pill(l.reason || 'unknown', l.reason && l.reason !== 'unknown' ? 'var(--action)' : 'var(--muted)'), l.reason === 'unknown' ? ' nothing recorded says why' : '')] : null,
        l.since ? [h('dt', {}, 'Since'), h('dd', {}, when(l.since) + ' (' + dur(l.idle_s) + ')')] : null, h('dt', {}, 'Source'), h('dd', {}, l.source))))) : emptyMsg('No lane data: no `lane.state` points in the spool and no lanes/_status.md for this project.'),
    h('h3', {}, 'Running tasks'), lv.tasks.length ? h('div', {class: 'queue'}, lv.tasks.map(t => h('a', {class: 'row', href: href('task/' + enc(t.id)), tone: t.stale ? 'var(--blocked)' : 'var(--work)'},
      h('span', {class: 'subject'}, h('small', {}, t.id), h('strong', {}, (t.step || 'running') + (t.activity ? ' · ' + t.activity : ''))), t.stale ? pill('⚠ STALE', 'var(--blocked)') : pill('Running', 'var(--work)'),
      h('span', {class: 'tier'}, 'fix ' + t.fix_round), h('span', {class: 'live muted'}, dur(t.elapsed_s) + ' · hb ' + (t.hb_age_s == null ? '–' : dur(t.hb_age_s) + ' ago'))))) : emptyMsg('Nothing running.'));
}

/* ---------- Roles & Skills ---------- */
const RULES = {1: 'A Task role that is not in Roles.md', 2: 'A Task skill that is in none of its roles’ tables', 3: 'Too many skills (max 3) or verify skills (max 1)',
  4: 'Roles.md covers a Task that does not list the role', 5: 'A GAP role that still has todo Tasks'};
async function showSkill(k) {
  try {
    const s = await api('/api/skill?key=' + enc(k));
    $('#dlgTitle').textContent = s.name + ' · ' + k;
    $('#dlgBody').textContent = s.text;
  } catch (e) { $('#dlgTitle').textContent = k; $('#dlgBody').textContent = 'Cannot show this skill: ' + e.message; }
  $('#dlg').showModal();
}
function roles() {
  const r = S.data.roles;
  if (!r) return emptyMsg('Loading…');
  if (!r.found) return h('div', {}, h('div', {class: 'heading'}, h('h2', {}, 'Roles & Skills')), emptyMsg('This project has no Roles.md yet. Stage 2 writes it.'));
  const sub = ['roles', 'skills', 'matrix', 'edit'].includes(S.route.sub) ? S.route.sub : 'roles';
  const byRule = {};
  r.mismatches.forEach(m => (byRule[m.rule] = byRule[m.rule] || []).push(m));
  const mis = r.mismatches.length ? h('div', {class: 'panel warn', role: 'region', 'aria-label': 'Mismatches'}, h('h3', {}, r.mismatches.length + ' mismatch' + (r.mismatches.length === 1 ? '' : 'es')),
    Object.entries(byRule).map(([n, list]) => h('details', {'data-key': 'mm-' + n}, h('summary', {}, RULES[n] + ' · ' + list.length), h('ul', {}, list.map(m => h('li', {}, m.text))))))
    : h('div', {class: 'panel'}, 'No mismatches between Roles.md and the Task notes.');
  let body;
  if (sub === 'edit') body = typeof rolesEditView === 'function' ? rolesEditView(r) : emptyMsg('The editor did not load.');
  else if (sub === 'roles') body = h('div', {class: 'grid'}, r.roles.map(x => h('section', {class: 'card', tone: x.has_gap ? 'var(--blocked)' : 'var(--done)'},
    h('small', {}, x.active ? '● ACTIVE NOW' : 'Role'), h('h3', {}, x.name),
    h('dl', {}, h('dt', {}, 'Why'), h('dd', {}, x.why), h('dt', {}, 'Owns'), h('dd', {}, x.owns), h('dt', {}, 'Nearest catalog role'), h('dd', {}, x.nearest ? 'row ' + x.nearest.row + ' · ' + x.nearest.role + ' · ' + x.nearest.category + ' · ' + x.nearest.status : x.nearest_raw || '–')),
    h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Skill'), h('th', {}, 'Match'))), h('tbody', {}, x.skills.map(s => h('tr', {}, h('td', {}, s.key || h('em', {}, 'no skill'), s.gap_note ? h('div', {class: 'muted'}, s.gap_note) : null), h('td', {}, matchPill(s.match)))))),
    h('h3', {}, 'Tasks'), h('div', {class: 'chips'}, x.tasks.map(t => h('a', {class: 'chip', href: href('task/' + enc(t.id))}, t.id + ' ', t.status ? stInfo(t.status).label : 'unknown'))))));
  else if (sub === 'skills') body = h('div', {class: 'tablewrap', tabindex: '0', role: 'region', 'aria-label': 'Table, scrollable'}, h('table', {}, h('thead', {}, h('tr', {}, ['Skill', 'Match', 'Roles', 'Tasks', 'Receives', 'Store'].map(t => h('th', {}, t)))), h('tbody', {}, r.skills.map(s => h('tr', {},
    h('td', {}, h('details', {'data-key': 'sk-' + s.key}, h('summary', {}, s.key), h('p', {class: 'muted'}, (s.commit ? s.commit + ' · ' : '') + (s.paragraph || 'not in the local store')),
      s.hash_ok ? h('button', {class: 'sub', type: 'button', onclick: () => showSkill(s.key)}, 'Full text') : null)),
    h('td', {}, s.matches.length ? s.matches.map(matchPill) : '–'), h('td', {}, s.roles.join(', ') || '–'), h('td', {}, [...s.tasks, ...s.verify_tasks.map(t => t + ' (verify)')].join(', ') || (s.verifier_default ? 'every task (verifier)' : '–')),
    h('td', {}, [...s.receives.build, ...s.receives.verify].join(', ') || '–'),
    h('td', {}, s.hash_ok === true ? pill('Hash OK', 'var(--done)') : s.hash_ok === false ? pill('HASH FAIL', 'var(--blocked)') : pill('Not in store', 'var(--muted)'), s.store_error && s.hash_ok === false ? h('div', {class: 'muted'}, s.store_error) : null))))));
  else {
    const m = r.matrix, tasks = taskMap();
    const rows = m.tasks.filter(t => !S.epic || (tasks[t.id] && tasks[t.id].epic === S.epic));
    body = h('div', {}, h('div', {class: 'tablewrap', tabindex: '0', role: 'region', 'aria-label': 'Task by role matrix, scrollable'}, h('table', {class: 'matrix'}, h('thead', {}, h('tr', {}, h('th', {}, 'Task'), m.roles.map(x => h('th', {}, x)), h('th', {}, 'Verify'))),
      h('tbody', {}, rows.map(t => h('tr', {}, h('td', {}, h('a', {href: href('task/' + enc(t.id))}, t.id), ' ', stInfo(t.status).label), m.roles.map(x => h('td', {}, t.roles.includes(x) ? (t.cells[x] && t.cells[x].length ? t.cells[x].join(', ') : '(no skill)') : '')), h('td', {}, t.verify.join(', ') || '')))))));
  }
  return h('div', {}, errorPanel(), h('div', {class: 'heading'}, h('h2', {}, 'Roles & Skills'), h('span', {class: 'hint'}, r.roles.length + ' roles · ' + r.skills.length + ' skills')), mis,
    tabs('roles', [['roles', 'Roles'], ['skills', 'Skills'], ['matrix', 'Matrix'], ['edit', 'Edit']], sub), sub === 'matrix' && S.data.board ? boardFilters(S.data.board) : null, body);
}

/* ---------- Orchestration ---------- */
function orchestration() {
  const o = S.data.orchestration, b = S.data.board;
  if (!o) return emptyMsg('Loading…');
  const nodes = o.merged.nodes, pos = i => [12 + (i % 6) * (NODE_W + GAP_X), 12 + Math.floor(i / 6) * (NODE_H + 40)];
  const w = 12 + Math.min(nodes.length, 6) * (NODE_W + GAP_X), hgt = 12 + Math.ceil(nodes.length / 6) * (NODE_H + 40);
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('width', w); svg.setAttribute('height', hgt); svg.setAttribute('aria-hidden', 'true');
  const act = Object.fromEntries((o.actual || []).map(r => [r.id, r]));
  const sel = nodes.find(n => n.id === S.dagSel) || nodes[0];
  nodes.forEach((n, i) => {
    if (i) { const p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); p.setAttribute('d', edgePath(pos(i - 1), pos(i))); svg.append(p); }
    if (n.loop_to) {
      const j = nodes.findIndex(x => x.id === n.loop_to), p = document.createElementNS('http://www.w3.org/2000/svg', 'path'), [ax, ay] = pos(i), [bx, by] = pos(j);
      p.setAttribute('d', 'M ' + (ax + NODE_W / 2) + ' ' + (ay + NODE_H) + ' C ' + (ax + NODE_W / 2) + ' ' + (ay + NODE_H + 34) + ' ' + (bx + NODE_W / 2) + ' ' + (by + NODE_H + 34) + ' ' + (bx + NODE_W / 2) + ' ' + (by + NODE_H));
      p.setAttribute('class', 'loop'); svg.append(p);
    }
  });
  const hard = n => n.kind === 'Gate' || n.on_fail_after_cap === 'hard_stop';
  const box = h('div', {class: 'dag', css: {width: w + 'px', height: hgt + 'px'}}, svg, nodes.map((n, i) => {
    const a = act[n.id], tone = a ? ({done: 'var(--done)', running: 'var(--work)', next: 'var(--action)'}[a.status] || 'var(--open)') : 'var(--open)';
    return h('button', {class: 'node fixed' + (n.kind === 'Gate' ? ' gate' : ''), type: 'button', tone, 'data-key': 'on-' + n.id, 'aria-pressed': sel && sel.id === n.id, css: {left: pos(i)[0] + 'px', top: pos(i)[1] + 'px'},
      onclick: () => { S.dagSel = n.id; render(false); }}, h('small', {}, n.kind + (hard(n) ? ' · HARD GATE' : '') + (n.when && n.when !== 'always' ? ' · ' + n.when.replace(/_/g, ' ') : '')),
      h('strong', {}, n.label || n.id), h('span', {}, a ? a.status + (a.actual.runs ? ' · ' + a.actual.runs + '×' : '') : 'planned'));
  }));
  const taskSel = h('select', {'aria-label': 'Compare with a task', onchange: e => { S.orchTask = e.target.value; refresh(false); }}, h('option', {value: ''}, 'Plan only (no task)'),
    (b ? b.tasks : []).map(t => h('option', {value: t.id, selected: S.orchTask === t.id}, t.id + ' · ' + t.title)));
  return h('div', {}, errorPanel(), h('div', {class: 'heading'}, h('h2', {}, 'Orchestration'), h('span', {class: 'hint'}, 'sha256 ' + o.digest.slice(0, 12) + ' · lanes ' + o.merged.lanes + ' · tier caps ' + JSON.stringify(o.merged.tier_caps))),
    h('div', {class: 'panel' + (o.validation.length || o.problems.length ? ' warn' : '')}, h('p', {}, 'Levels: global default' + (o.levels.project ? ', project note' : ' (no project note yet)') + (o.levels.task ? ', task override' : '') + '. ' +
      (o.approved.approved_hash ? 'Approved ' + o.approved.approved_at + (o.approved.matches ? ' · hash matches.' : ' · HASH DOES NOT MATCH the block.') : 'Not approved yet (G2 sets this).')),
      o.validation.map(v => h('p', {}, '✖ refused: ' + v)), o.problems.map(v => h('p', {}, '⚠ ' + v)), !o.validation.length && !o.problems.length ? h('p', {}, '✔ valid') : null),
    h('div', {class: 'legend'}, h('span', {}, 'Hexagon / HARD GATE: a gate that stops and waits, or a hard stop at the cap'), h('span', {}, 'Dashed red loop: Fix returns to Check, capped')),
    h('div', {class: 'scroll', tabindex: '0', role: 'region', 'aria-label': 'Orchestration graph, scrollable'}, box),
    sel ? h('div', {class: 'panel'}, h('small', {class: 'kicker'}, 'Node'), h('h3', {}, (sel.label || sel.id) + ' · ' + sel.kind), h('dl', {class: 'fields'}, Object.entries(sel).filter(([k]) => !['id', 'label', 'kind'].includes(k)).map(([k, v]) => [h('dt', {}, k), h('dd', {}, typeof v === 'object' ? JSON.stringify(v) : String(v))]))) : null,
    h('div', {class: 'heading'}, h('h3', {}, 'Planned versus actual'), h('label', {}, h('span', {class: 'sr'}, 'Task to compare'), taskSel)),
    o.actual ? h('div', {class: 'tablewrap', tabindex: '0', role: 'region', 'aria-label': 'Table, scrollable'}, h('table', {}, h('thead', {}, h('tr', {}, ['Step', 'Planned', 'Actual', 'Runs', 'Seconds', 'Differs'].map(t => h('th', {}, t)))), h('tbody', {}, o.actual.map(r => h('tr', {},
      h('td', {}, r.id + ' (' + r.kind + ')'), h('td', {}, r.planned || '–'), h('td', {}, pill(r.status, r.status === 'done' ? 'var(--done)' : r.status === 'running' ? 'var(--work)' : 'var(--muted)'), r.actual.outcome ? ' ' + r.actual.outcome : '', r.actual.models.length ? ' · ' + r.actual.models.join(', ') : ''),
      h('td', {}, r.actual.runs), h('td', {}, r.actual.seconds), h('td', {}, r.differs.join('; ') || '')))))) : h('p', {class: 'hint'}, 'Choose a task to see what ran against the plan.'),
    h('details', {'data-key': 'otable'}, h('summary', {}, 'The table that goes in Orchestration.md'), h('pre', {class: 'hint'}, o.table)));
}

/* ---------- Gates, History, Activity ---------- */
function gates() {
  const lv = S.data.live, b = S.data.board;
  if (!lv || !b) return emptyMsg('Loading…');
  const waiting = b.tasks.filter(t => t.status === 'blocked' || t.needs_user), seen = new Set(waiting.map(t => t.id));
  const extra = lv.alerts.filter(a => a.kind === 'gate' && !seen.has(a.task));
  return h('div', {}, errorPanel(), h('div', {class: 'heading'}, h('h2', {}, 'Gates'), h('span', {class: 'hint'}, 'list only: decisions arrive in slice 2')),
    waiting.length + extra.length ? h('div', {class: 'queue'}, waiting.map(t => h('a', {class: 'row', href: href('task/' + enc(t.id)), tone: 'var(--blocked)'}, h('span', {class: 'subject'}, h('small', {}, t.id + (t.blocked_reason.startsWith('HARD') ? ' · HARD STOP' : '')), h('strong', {}, t.blocked_reason || (t.needs_user ? 'needs you' : 'blocked'))),
      pill(t.needs_user ? 'Needs you' : 'Blocked', 'var(--blocked)'), h('span', {class: 'tier'}, ''), h('span', {class: 'live'}, h('button', {class: 'sub', type: 'button', disabled: true, 'aria-disabled': 'true'}, 'Decide · slice 2')))),
      extra.map(a => h('div', {class: 'row', tone: 'var(--action)'}, h('span', {class: 'subject'}, h('small', {}, a.task || ''), h('strong', {}, a.text)), pill('Waiting', 'var(--action)'), h('span', {}), h('span', {})))) : emptyMsg('Nothing is waiting for you.'));
}
function history() {
  const x = S.data.history;
  if (!x) return emptyMsg('Loading…');
  const tbl = (head, rows, empty) => rows.length ? h('div', {class: 'tablewrap', tabindex: '0', role: 'region', 'aria-label': 'Table, scrollable'}, h('table', {}, h('thead', {}, h('tr', {}, head.map(t => h('th', {}, t)))), h('tbody', {}, rows.map(r => h('tr', {}, r.map(c => h('td', {}, c))))))) : emptyMsg(empty);
  const min = v => v == null ? 'no timing' : v + ' min';
  return h('div', {}, errorPanel(), h('div', {class: 'heading'}, h('h2', {}, 'History')), h('p', {class: 'hint'}, x.notes.minutes),
    h('h3', {}, 'Minutes per task'), tbl(['Task', 'Tier', 'First build', 'Reruns and resumes', 'Fix rounds', 'Build attempts', 'Fix rounds (count)', 'Resumes'],
      x.per_task.map(r => [h('a', {href: href('task/' + enc(r.task))}, r.task), r.tier ?? '–', min(r.first_build_min), min(r.reruns_min), min(r.fix_min), r.build_attempts, r.fix_rounds, r.resumes]), 'No history yet.'),
    h('h3', {}, 'By tier'), tbl(['Tier', 'Tasks', 'First build', 'Reruns', 'Fix'], Object.entries(x.by_tier).map(([t, v]) => [t, v.tasks, v.first_build_min + ' min', v.reruns_min + ' min', v.fix_min + ' min']), 'No tier data.'),
    h('h3', {}, 'Quota stalls'), tbl(['Task', 'Route', 'Model', 'Started', 'Reset', 'Until next call'], x.quota_stalls.map(s => [s.task, s.route || '–', s.model || '–', when(s.start), s.reset_at || 'not recorded', s.minutes_until_next_call == null ? 'none yet' : s.minutes_until_next_call + ' min']), 'No quota stalls recorded.'),
    h('h3', {}, 'By route'), tbl(['Route', 'Calls', 'Minutes', 'Tokens', 'Pass rate', 'Models'], x.by_route.map(r => [r.route, r.calls, r.minutes == null ? 'no timing' : r.minutes + ' (' + r.timed_calls + ' timed)', r.tokens.toLocaleString(), r.pass_rate == null ? '–' : Math.round(r.pass_rate * 100) + '%', r.models.join(', ')]), 'No model calls recorded.'));
}
function activity() {
  const a = S.data.activity;
  if (!a) return emptyMsg('Loading…');
  return h('div', {}, errorPanel(), h('div', {class: 'heading'}, h('h2', {}, 'Activity log')), h('p', {class: 'hint'}, 'Every change the UI makes is listed here. Slice 1 changes nothing: only this server’s own start and stop appear.'),
    a.entries.length ? h('ol', {class: 'timeline'}, a.entries.map(e => h('li', {}, h('span', {class: 'nm'}, e.action + (e.target ? ' · ' + e.target : '')), h('span', {class: 'muted'}, e.outcome), h('span', {class: 'muted'}, when(e.ts))))) : emptyMsg('No activity recorded.'));
}

/* ---------- render ---------- */
const SCREEN = {overview, board, task, lanes, roles, orchestration, gates, history, activity};
function editingControl() {
  const active = document.activeElement;
  return !!(active && active.matches && active.matches('input,textarea,select,[contenteditable=true]') &&
    active.closest && (active.closest('#view') || active.closest('dialog[open]')));
}
function render(navigated) {
  if (!navigated && editingControl()) return;
  const r = S.route = parseHash(), view = $('#view');
  const focusKey = !navigated && document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.key : null, y = window.scrollY;
  nav();
  $('#crumb').textContent = (SCREENS.find(s => s[0] === r.name) || [r.name, r.name === 'task' ? 'Task ' + (r.sub || '') : r.name])[1];
  document.title = 'Forge / ' + $('#crumb').textContent;
  view.replaceChildren((SCREEN[r.name] || (() => emptyMsg('No such screen.')))());
  terrain();
  if (navigated) { window.scrollTo(0, 0); view.focus({preventScroll: true}); }
  else {
    if (focusKey) { const n = view.querySelector('[data-key="' + CSS.escape(focusKey) + '"]'); if (n) n.focus({preventScroll: true}); }
    window.scrollTo(0, y);
  }
}

/* ---------- start ---------- */
$('#theme').addEventListener('click', () => { const rgb = document.documentElement.dataset.theme !== 'rgb'; ls.set(KEYS.palette, rgb ? 'rgb' : 'original'); setTheme(rgb); });
$('#audio').addEventListener('click', () => setSound(!S.soundOn, true));
$('#refresh').addEventListener('click', () => refresh(false));
$('#dlgClose').addEventListener('click', () => $('#dlg').close());
$('#project').addEventListener('change', e => { location.hash = '#/' + (S.route.name === 'task' ? 'board' : S.route.name) + (S.route.sub && S.route.name !== 'task' ? '/' + S.route.sub : '') + '?p=' + enc(e.target.value); });
document.addEventListener('pointerdown', e => { if (e.button === 0 && e.target.closest('.key')) sound('press'); });
document.addEventListener('keydown', e => { if (!e.repeat && [' ', 'Enter'].includes(e.key) && e.target.matches && e.target.matches('.key')) { e.target.classList.add('held'); sound('press'); } });
for (const ev of ['keyup', 'focusout']) document.addEventListener(ev, e => e.target.classList && e.target.classList.remove('held'));
window.addEventListener('hashchange', () => { S.sig = ''; refresh(true); });
new ResizeObserver(terrain).observe(document.body);
setTheme(ls.get(KEYS.palette) === 'rgb');
setSound(ls.get(KEYS.sound) === '1', false);
S.route = parseHash();
refresh(true);
setInterval(() => refresh(false), POLL_MS);
setInterval(tick, 1000);
