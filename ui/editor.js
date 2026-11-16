'use strict';
/* Forge UI, slice 3a: the orchestration editor on the Orchestration screen. Loaded after actions.js (it uses write, say, confirmDialog and the
   helpers of app.js). Three levels (Global writes a proposal, never a Forge file; Project and Task write the vault note, or after G2 a pending
   change that the diff dialog applies). Every save is validated by the server, which answers per node. Nothing here keeps note text:
   the working copy is the pipeline JSON the page loaded, held in memory only (browser storage is not used) until you save or revert. */
const OL = window.OrchLogic;
const E = {level: 'project', work: null, base: null, key: '', sel: null, errors: {byNode: {}, general: []}, checking: null, root: null, hint: '', moved: '', addKind: ''};
const LEVELS = [['global', 'Global'], ['project', 'Project'], ['task', 'Task']];
const NUM = {max_reviewers: [1, 9], max_rounds: [1, 3], max_rounds_spike: [1, 1], runs: [1, 20], loops: [1, 20]};

/* ---------- the diff dialog (shared with the Roles editor) ---------- */
function diffDialog({title, diff, warn, onApply, onDiscard}) {
  const d = $('#diffdlg');
  $('#diffTitle').textContent = title;
  $('#diffWarn').textContent = warn || '';
  $('#diffBody').textContent = diff || '(no textual difference)';
  const close = () => { d.close(); };
  $('#diffLater').onclick = close;
  $('#diffDiscard').onclick = async () => { close(); await onDiscard(); };
  $('#diffApply').onclick = async () => { close(); await onApply(); };
  d.showModal();
}

/* ---------- state ---------- */
function levelSource(o) {
  const lv = E.level;
  if (lv === 'global') return {doc: o.levels.global, above: null, origins: {}, sha: null};
  if (lv === 'project') return {doc: o.edit.project_level, above: o.edit.above.project, origins: o.edit.origins.project, sha: o.edit.project_sha};
  return {doc: o.merged, above: o.edit.above.task, origins: o.edit.origins.task, sha: o.edit.task_sha};
}
const dirty = () => E.work && !OL.sameDoc(E.work, E.base);
function load(o, force) {
  const src = levelSource(o), key = JSON.stringify([S.project, E.level, S.orchTask, o.digest, src.sha]);
  if (!force && E.work && key === E.key) return;
  if (!force && E.work && dirty()) { E.stale = true; return; }
  E.key = key; E.stale = false; E.base = OL.clone(src.doc); E.work = OL.clone(src.doc); E.errors = {byNode: {}, general: []}; E.needs = null;
  if (!E.work.nodes) E.work.nodes = [];
  if (!E.work.nodes.some(n => n.id === E.sel)) E.sel = (E.work.nodes[0] || {}).id || null;
}

/* ---------- the live check: the server validates without writing ---------- */
function body(extra) {
  return Object.assign({project: S.project, level: E.level, task: E.level === 'task' ? S.orchTask : null, desired: E.work}, extra || {});
}
function recheck() {
  clearTimeout(E.checking);
  E.checking = setTimeout(async () => {
    if (!dirty()) { E.errors = {byNode: {}, general: []}; E.needs = null; paint(); return; }
    const o = S.data.orchestration, sha = levelSource(o).sha;
    const r = await write('/api/orchestration', body({sha, dry_run: true}));
    E.needs = null;
    if (r.status === 422) { E.errors = OL.groupErrors(r.body.errors || []); E.needs = r.body.needs_confirm || null; } else E.errors = {byNode: {}, general: []};
    paint();
  }, 500);
}
function touch(structural) { recheck(); if (structural) fill(); else paint(); }

/* ---------- save ---------- */
async function save(confirm) {
  const o = S.data.orchestration, sha = levelSource(o).sha;
  if (E.level === 'task' && !S.orchTask) { say('Choose a task first.', true); return; }
  const r = await write('/api/orchestration', body({sha, confirm_remove_hard_gate: confirm === true ? true : undefined}));
  if (r.status === 422 && r.body.needs_confirm) {
    const names = r.body.needs_confirm.map(m => m.replace(/^hard gate: /, '').replace(/ \(set confirm_remove_hard_gate.*$/, ''));
    const ok = await confirmDialog('Remove a hard gate?', 'This change removes or weakens: ' + names.join('; ') + '. Hard gates stop Forge when something is wrong. Confirm only if you mean to take this one out.', 'Yes, remove the gate');
    if (ok) await save(true);
    return;
  }
  if (r.status === 422) { E.errors = OL.groupErrors(r.body.errors || []); say('Not saved: the orchestration is not valid. The reasons are marked on the nodes.', true); fill(); return; }
  if (r.status === 409) { say('changed in Obsidian, reload', true); E.stale = true; fill(); return; }
  if (!r.ok) { say('Not saved: ' + (r.body.error || r.status), true); return; }
  sound('saved');
  if (r.body.proposal) { E.hint = 'Proposal written. In a Forge chat run: ' + r.body.command; say('Proposal written; it is listed below.'); }
  else if (r.body.pending) {
    say('Saved as a pending change. Review the diff and apply it.');
    await refreshThen(() => openPending(E.level, r.body.diff, r.body.confirmed));
    return;
  } else say(r.body.unchanged ? 'Nothing changed.' : 'Saved. The next run uses it.');
  await refreshThen();
}
async function refreshThen(fn) { S.sig = ''; E.work = null; await refresh(false); if (fn) fn(); }

function openPending(level, diff, confirmed) {
  const o = S.data.orchestration, task = level === 'task' ? S.orchTask : null;
  const decide = async decision => {
    const sha = levelSource(o).sha;
    const r = await write('/api/orchestration/decide', {project: S.project, level, task, sha: (S.data.orchestration.edit || {})[level === 'task' ? 'task_sha' : 'project_sha'], decision, confirmed: decision === 'apply' ? true : undefined});
    if (r.status === 409) say('The note changed: ' + (r.body.error || 'reload'), true);
    else if (!r.ok) say(decision + ' failed: ' + (r.body.error || r.status), true);
    else { say(decision === 'apply' ? 'Applied. Runs already started keep the pipeline they started with.' : 'Discarded.'); sound('saved'); }
    await refreshThen();
  };
  diffDialog({title: (level === 'task' ? 'Task ' + S.orchTask : 'Project') + ' pipeline: pending change', diff,
    warn: confirmed ? 'This change removes or weakens a hard gate (you confirmed it when you saved).' : (S.data.orchestration.approved.approved_hash ? 'The project was approved at G2: this applies only when you click Apply.' : ''),
    onApply: () => decide('apply'), onDiscard: () => decide('discard')});
}

/* ---------- form widgets ---------- */
const lab = (text, ctl, cls) => h('label', {class: 'ctl' + (cls ? ' ' + cls : '')}, h('span', {}, text), ctl);
function sel(options, value, onchange, empty, aria) {
  const s = h('select', {'aria-label': aria}, empty != null ? h('option', {value: ''}, empty) : null, options.map(v => h('option', {value: String(v), selected: String(v) === String(value)}, String(v))));
  s.addEventListener('change', () => onchange(s.value));
  return s;
}
function num(value, onchange, min, max, aria) {
  const i = h('input', {type: 'number', value: value == null ? '' : value, min, max, 'aria-label': aria});
  i.addEventListener('input', () => onchange(OL.numOrUndef(i.value)));
  return i;
}
function txt(value, onchange, aria, ph) {
  const i = h('input', {type: 'text', value: value == null ? '' : value, 'aria-label': aria, placeholder: ph || ''});
  i.addEventListener('input', () => onchange(i.value));
  return i;
}
function check(value, onchange, text) {
  const i = h('input', {type: 'checkbox', checked: value === true});
  i.addEventListener('change', () => onchange(i.checked));
  return h('label', {class: 'ctl check'}, i, h('span', {}, text));
}

function listEditor(values, options, onchange, aria) {
  const box = h('div', {class: 'listed'});
  const paintList = () => {
    box.replaceChildren(...[h('ol', {}, values.map((v, i) => h('li', {}, h('span', {}, v),
      h('button', {class: 'sub', type: 'button', 'aria-label': 'Move ' + v + ' up', onclick: () => { values = OL.moveItem(values, i, -1); onchange(values); paintList(); }}, '▲'),
      h('button', {class: 'sub', type: 'button', 'aria-label': 'Move ' + v + ' down', onclick: () => { values = OL.moveItem(values, i, 1); onchange(values); paintList(); }}, '▼'),
      h('button', {class: 'sub', type: 'button', 'aria-label': 'Remove ' + v, onclick: () => { values = values.filter((_, j) => j !== i); onchange(values); paintList(); }}, 'Remove')))),
      values.length ? null : h('p', {class: 'hint'}, 'none (the default order is used)'),
      lab('Add ' + aria, sel(options.filter(o => !values.includes(o)), '', v => { if (v) { values = values.concat(v); onchange(values); paintList(); } }, 'choose…', 'Add ' + aria))].filter(Boolean));
  };
  paintList();
  return box;
}

function agentForm(node, set, schema) {
  const a = node.agent || {}, upd = (k, v) => { const c = OL.clone(a); if (v === undefined || v === '') delete c[k]; else c[k] = v; set('agent', c); };
  const tbt = a.tool_by_tier || {};
  const tools = h('div', {class: 'chips'}, ['1', '2', '3', '4'].map(t => lab('Tool for tier ' + t, txt(tbt[t] || '', v => { const c = OL.clone(a.tool_by_tier || {}); if (v) c[t] = v; else delete c[t]; upd('tool_by_tier', Object.keys(c).length ? c : undefined); }, 'Tool for tier ' + t, 'default'))));
  return h('fieldset', {class: 'sub-form'}, h('legend', {}, 'Who runs it (agent)'),
    lab('Tier', sel(['task', 1, 2, 3, 4], a.tier == null ? '' : a.tier, v => upd('tier', v === 'task' ? 'task' : Number(v)), '(not set)', 'Tier')),
    lab('Route', txt(a.route, v => upd('route', v), 'Route', 'auto')), lab('Model', txt(a.model, v => upd('model', v), 'Model', 'for example opus')), tools);
}

function turnsForm(node, set) {
  const cur = OL.splitMaxTurns(node.max_turns), upd = (k, v) => { cur[k] = v; set('max_turns', OL.maxTurns(cur)); };
  return h('fieldset', {class: 'sub-form'}, h('legend', {}, 'Turn limit (max_turns)'),
    ['default', '1', '2', '3', '4'].map(k => lab(k === 'default' ? 'Default' : 'Tier ' + k, txt(cur[k] || '', v => upd(k, v), 'max turns ' + k, ''))));
}

function widget(node, field, schema, set) {
  const v = node[field];
  switch (field) {
    case 'agent': return agentForm(node, set, schema);
    case 'max_turns': return turnsForm(node, set);
    case 'when': return lab('Runs when', sel(schema.when, v || 'always', x => set('when', x === 'always' ? undefined : x), null, 'Runs when'));
    case 'on_fail': return lab('On failure', sel(schema.on_fail, v || '', x => set('on_fail', x), '(default)', 'On failure'));
    case 'on_fail_after_cap': return lab('At the cap', sel(schema.after_cap, v || '', x => set('on_fail_after_cap', x), '(default: continue)', 'At the cap'));
    case 'severity_gate': return lab('Severity gate (lowest that blocks)', sel(schema.severity, v || 'major', x => set('severity_gate', x), null, 'Severity gate'));
    case 'method': return lab('Merge method', sel(schema.methods, v || 'squash', x => set('method', x), null, 'Merge method'));
    case 'blast_radius': return lab('Blast-radius paragraph', sel(schema.blast, v || 'opus', x => set('blast_radius', x), null, 'Blast radius'));
    case 'takeover_tier': return lab('Takeover tier', sel([1, 2, 3, 4], v || 2, x => set('takeover_tier', Number(x)), null, 'Takeover tier'));
    case 'reviewers': return h('fieldset', {class: 'sub-form'}, h('legend', {}, 'Reviewer families (in priority order)'), listEditor(v || [], schema.families, x => set('reviewers', x), 'family'));
    case 'loop_to': {
      const ids = E.work.nodes.map(n => n.id), before = ids.slice(0, ids.indexOf(node.id));
      return lab('Loops back to', sel(before, v || '', x => set('loop_to', x), '(nowhere)', 'Loops back to'));
    }
    case 'skills': case 'verify_skills': return check(v !== false, x => set(field, x), field === 'skills' ? 'Give the builder the Task’s skills' : 'Give the verifier the Task’s verify skills');
    case 'retry_incomplete_turns': return lab('Retry turns after an incomplete run', num(v, x => set(field, x), schema.retry_turns[0], schema.retry_turns[1], 'Retry turns'));
    case 'command': return lab('Check command (task_check = the Task’s own)', txt(v, x => set('command', x), 'Check command'));
    case 'gate': return lab('Gate name', txt(v, x => set('gate', x), 'Gate name'));
    case 'judge_model': return lab('Judge model', txt(v, x => set('judge_model', x), 'Judge model'));
    default:
      if (NUM[field]) return lab(field.replace(/_/g, ' '), num(v, x => set(field, x), NUM[field][0], NUM[field][1], field));
      return lab(field.replace(/_/g, ' ') + ' (JSON)', txt(v === undefined ? '' : JSON.stringify(v), x => { try { set(field, x.trim() === '' ? undefined : JSON.parse(x)); } catch { /* not valid JSON yet: keep the old value */ } }, field));
  }
}

function nodeForm(node, schema) {
  const set = (field, value) => { const i = E.work.nodes.findIndex(n => n.id === node.id); E.work.nodes[i] = OL.setField(E.work.nodes[i], field, value); Object.assign(node, E.work.nodes[i]); for (const k of Object.keys(node)) if (!(k in E.work.nodes[i])) delete node[k]; touch(field === 'when' || field === 'loop_to' || field === 'on_fail_after_cap'); };
  const fields = (schema.kinds[node.kind] || []).filter(f => f !== 'when');
  const errs = E.errors.byNode[node.id] || [];
  return h('div', {class: 'panel node-form', 'data-key': 'nf-' + node.id}, h('small', {class: 'kicker'}, 'Node · ' + node.kind), h('h3', {}, node.label || node.id),
    errs.length ? h('ul', {class: 'refusals', role: 'alert'}, errs.map(e => h('li', {}, '✖ ' + e))) : null,
    h('div', {class: 'ctls'}, lab('Id (fixed once saved)', h('input', {type: 'text', value: node.id, readonly: true, 'aria-label': 'Node id'})),
      lab('Label', txt(node.label, x => set('label', x), 'Label')), widget(node, 'when', schema, set), fields.map(f => widget(node, f, schema, set))));
}

/* ---------- the panel ---------- */
const isHard = n => n.kind === 'Gate' || n.on_fail_after_cap === 'hard_stop';
function nodeRow(n, i, total, o, marks) {
  const mark = marks[n.id], above = E.level === 'task' && (o.edit.origins.project || {})[n.id] === 'project' ? 'project' : 'global';
  const where = E.level === 'global' ? 'default' : mark === 'new' ? 'new here' : mark === 'changed' ? 'changed here' : 'inherited from ' + above;
  const errs = E.errors.byNode[n.id] || [];
  const mv = d => { E.work.nodes = OL.moveNode(E.work.nodes, n.id, d); E.moved = n.id; touch(true); };
  const row = h('li', {class: 'erow' + (E.sel === n.id ? ' on' : '') + (errs.length ? ' bad' : ''), draggable: 'true', 'data-id': n.id, tone: errs.length ? 'var(--blocked)' : mark === 'inherited' ? 'var(--open)' : 'var(--work)'},
    h('button', {class: 'sub grip', type: 'button', 'data-key': 'mv-' + n.id, 'aria-label': 'Move ' + (n.label || n.id) + ' (arrow up and down)', title: 'Drag, or use the arrow keys',
      onkeydown: e => { if (e.key === 'ArrowUp') { e.preventDefault(); mv(-1); } if (e.key === 'ArrowDown') { e.preventDefault(); mv(1); } }}, '⠿'),
    h('button', {class: 'pick', type: 'button', 'data-key': 'pick-' + n.id, 'aria-pressed': E.sel === n.id, onclick: () => { E.sel = n.id; fill(); }},
      h('small', {}, (i + 1) + ' · ' + n.kind + (isHard(n) ? ' · HARD GATE' : '') + (n.when && n.when !== 'always' ? ' · ' + n.when.replace(/_/g, ' ') : '')), h('strong', {}, n.label || n.id)),
    pill(where, mark === 'inherited' ? 'var(--open)' : 'var(--work)'), errs.length ? pill('refused', 'var(--blocked)') : null,
    h('button', {class: 'sub', type: 'button', 'aria-label': 'Move ' + (n.label || n.id) + ' up', disabled: i === 0, onclick: () => mv(-1)}, '▲'),
    h('button', {class: 'sub', type: 'button', 'aria-label': 'Move ' + (n.label || n.id) + ' down', disabled: i === total - 1, onclick: () => mv(1)}, '▼'),
    h('button', {class: 'sub', type: 'button', 'aria-label': 'Remove ' + (n.label || n.id), onclick: () => removeNode(n)}, 'Remove'));
  row.addEventListener('dragstart', e => { e.dataTransfer.setData('text/plain', n.id); e.dataTransfer.effectAllowed = 'move'; });
  row.addEventListener('dragover', e => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; });
  row.addEventListener('drop', e => {
    e.preventDefault();
    const from = e.dataTransfer.getData('text/plain'), ids = E.work.nodes.map(x => x.id), a = ids.indexOf(from), b = ids.indexOf(n.id);
    if (a < 0 || a === b) return;
    E.work.nodes = OL.moveNode(E.work.nodes, from, b - a);
    for (let k = 0; k < Math.abs(b - a) - 1; k++) E.work.nodes = OL.moveNode(E.work.nodes, from, b > a ? 1 : -1);
    E.moved = from; touch(true);
  });
  return row;
}
async function removeNode(n) {
  const gate = isHard(n) ? ' It is a hard gate: the server will ask you to confirm when you save.' : '';
  const ok = await confirmDialog('Remove ' + (n.label || n.id) + '?', 'The node leaves this pipeline when you save.' + gate, 'Remove it');
  if (!ok) return;
  const r = OL.removeNode(E.work.nodes, n.id);
  E.work.nodes = r.nodes;
  if (E.sel === n.id) E.sel = (r.nodes[0] || {}).id || null;
  if (r.touched.length) E.hint = 'The loop back to ' + n.id + ' was cleared on ' + r.touched.join(', ') + '.';
  touch(true);
}

function topFields(schema) {
  if (E.level === 'task') return null;
  const w = E.work, set = (k, v) => { if (v === undefined) delete w[k]; else w[k] = v; touch(false); };
  const caps = w.tier_caps || {};
  return h('fieldset', {class: 'sub-form'}, h('legend', {}, 'Lanes and gates'),
    lab('Lanes', num(w.lanes, v => set('lanes', v), 1, 32, 'Lanes')), lab('Lanes after a usage limit', num(w.lanes_after_limit, v => set('lanes_after_limit', v), 1, 32, 'Lanes after limit')),
    ['1', '2', '3', '4'].map(t => lab('Cap, tier ' + t, num(caps[t], v => { const c = Object.assign({}, w.tier_caps || {}); if (v === undefined) delete c[t]; else c[t] = v; set('tier_caps', c); }, 0, 32, 'Cap tier ' + t))),
    h('fieldset', {class: 'sub-form'}, h('legend', {}, 'Project gates (G1 and G2 are hard gates)'), listEditor(w.project_gates || [], ['G1', 'G2', 'G3'], v => set('project_gates', v), 'gate')));
}

function proposalsPanel(o) {
  if (E.level !== 'global') return null;
  const list = o.edit.proposals || [];
  return h('div', {class: 'panel'}, h('h3', {}, 'Open proposals'), h('p', {class: 'hint'}, 'The UI never writes Forge files. A global change is a proposal: run the command in a Forge chat, read the diff, and commit it there.'),
    list.length ? list.map(p => h('details', {'data-key': 'pp-' + p.file}, h('summary', {}, p.file + (p.base_ok ? '' : ' · the default has changed since: propose again')),
      h('pre', {class: 'hint'}, p.diff || '(no diff)'), h('p', {}, h('code', {}, p.command)),
      h('button', {class: 'sub', type: 'button', onclick: async () => { const r = await write('/api/orchestration/decide', {project: S.project, level: 'global', decision: 'discard', file: p.file}); say(r.ok ? 'Proposal discarded.' : 'Not discarded: ' + (r.body.error || r.status), !r.ok); await refreshThen(); }}, 'Discard'))) : h('p', {class: 'hint'}, 'none open'));
}

function promptsPanel(o) {
  const list = o.edit.prompts || [];
  const box = h('div', {class: 'panel'}, h('h3', {}, 'Instructions for nodes'), h('p', {class: 'hint'}, 'The text a node gives its model. A project copy (Prompts/<node>.md in the vault) wins over the global template; the first save creates it. Data, and the verdict line the verifier must end with, stay in code.'));
  const edit = h('div', {'data-key': 'prompt-edit'});
  box.append(h('div', {class: 'chips'}, list.map(p => h('button', {class: 'sub', type: 'button', 'data-key': 'pr-' + p.node, onclick: () => openPrompt(p, edit)}, p.node + ' · ' + p.source))), edit);
  return box;
}
async function openPrompt(p, edit) {
  let info;
  try { info = await api('/api/prompt?project=' + enc(S.project) + '&node=' + enc(p.node)); } catch (e) { edit.replaceChildren(h('p', {role: 'alert'}, 'Cannot load: ' + e.message)); return; }
  const ta = h('textarea', {rows: 12, 'aria-label': 'Instruction text for ' + p.node, spellcheck: 'false'});
  ta.value = info.project_text != null ? info.project_text : (info.global_text || '');
  const state = h('p', {class: 'hint'}, info.source === 'project' ? 'In force: the project copy.' : 'In force: the global template. Saving creates the project copy.');
  edit.replaceChildren(h('h3', {}, p.node + ' (' + p.kind + ')'), state, ta, h('div', {class: 'chips'},
    h('button', {class: 'key', type: 'button', onclick: async () => {
      const r = await write('/api/prompt', {project: S.project, node: p.node, sha: info.sha, text: ta.value});
      if (r.status === 409) say('changed in Obsidian, reload', true); else if (!r.ok) say('Not saved: ' + (r.body.error || r.status), true);
      else if (r.body.pending) {
        diffDialog({title: p.node + ': pending instructions', diff: r.body.diff, warn: 'Approved at G2: review before applying.',
          onApply: async () => { const a = await write('/api/prompt', {project: S.project, node: p.node, decision: 'apply', confirmed: true, pending_sha: r.body.pending_sha}); say(a.ok ? 'Applied.' : 'Not applied: ' + a.body.error, !a.ok); if (a.ok) await refreshThen(); },
          onDiscard: async () => { await write('/api/prompt', {project: S.project, node: p.node, decision: 'discard', pending_sha: r.body.pending_sha}); await refreshThen(); }});
      } else { say('Saved. The next run of this node uses it.'); sound('saved'); await refreshThen(); }
    }}, h('span', {}, 'Save as project copy')),
    h('button', {class: 'sub', type: 'button', onclick: () => { ta.value = info.global_text || ''; }}, 'Load the global text'),
    h('button', {class: 'sub', type: 'button', onclick: () => edit.replaceChildren()}, 'Close')));
  ta.focus();
}

function panel() {
  const o = S.data.orchestration;
  load(o);
  const schema = o.schema, marks = OL.marks(levelSource(o).above, E.work.nodes), removed = E.level === 'global' ? [] : OL.removedFrom(levelSource(o).above, E.work.nodes);
  const tabs = h('div', {class: 'tabs', role: 'group', 'aria-label': 'Level'}, LEVELS.map(([id, name]) => h('button', {class: 'tab', type: 'button', 'aria-pressed': E.level === id, 'data-key': 'lv-' + id,
    onclick: async () => {
      if (dirty() && !(await confirmDialog('Discard unsaved changes?', 'Your edits on the ' + E.level + ' level have not been saved.', 'Discard them'))) return;
      E.level = id; E.work = null; E.errors = {byNode: {}, general: []}; S.sig = ''; refresh(false);
    }}, name)));
  const taskSel = E.level === 'task' ? lab('Task', h('select', {'aria-label': 'Task to edit', onchange: e => { S.orchTask = e.target.value; E.work = null; S.sig = ''; refresh(false); }},
    h('option', {value: ''}, 'choose a task…'), ((S.data.board || {}).tasks || []).map(t => h('option', {value: t.id, selected: S.orchTask === t.id}, t.id + ' · ' + t.title)))) : null;
  const explain = {global: 'Global default: the pipeline every project starts from. A change here becomes a proposal that Forge applies in chat; no Forge file is written from this page.',
    project: 'Project: this project’s pipeline, approved at G2. ' + (o.approved.approved_hash ? 'Already approved: a save writes a pending change and shows the diff first.' : 'Not approved yet: a save applies at once.'),
    task: 'Task: an override for one Task, kept in its note. ' + (o.approved.approved_hash ? 'After G2 a save shows the diff first.' : 'Before G2 a save applies at once.')}[E.level];
  const pend = (o.edit.pending || {})[E.level];
  const nodes = E.work.nodes, selNode = nodes.find(n => n.id === E.sel);
  const lib = h('div', {class: 'chips'}, lab('Add a node', sel(Object.keys(schema.kinds), E.addKind || '', v => { E.addKind = v; }, 'choose a kind…', 'Node kind')),
    h('button', {class: 'sub', type: 'button', onclick: () => {
      const kind = E.addKind;
      if (!kind) { say('Choose a kind first.', true); return; }
      const r = OL.addNode(nodes, kind, schema.starter[kind], E.sel); E.work.nodes = r.nodes; E.sel = r.node.id; E.moved = r.node.id; touch(true);
    }}, 'Add after the selected node'));
  const gen = E.errors.general;
  const root = h('section', {class: 'panel editor', 'aria-label': 'Pipeline editor', 'data-key': 'editor'}, h('div', {class: 'heading'}, h('h3', {}, 'Edit the pipeline'), h('span', {class: 'hint'}, dirty() ? 'unsaved changes' : 'no unsaved changes')), tabs, taskSel,
    h('p', {class: 'hint'}, explain),
    E.stale ? h('div', {class: 'panel warn', role: 'alert'}, 'The saved pipeline changed since you started (an Obsidian edit, or another save). Your edits are kept below; ', h('button', {class: 'sub', type: 'button', onclick: () => { load(o, true); fill(); }}, 'discard them and reload')) : null,
    pend ? h('div', {class: 'panel warn', role: 'status'}, 'A change is waiting for your OK on this level. ' + (pend.base_ok ? '' : 'It was made against an older pipeline: discard it. '), h('button', {class: 'key', type: 'button', onclick: () => openPending(E.level, pend.diff, false)}, h('span', {}, 'Review it'))) : null,
    E.hint ? h('p', {class: 'hint', role: 'status'}, E.hint) : null,
    gen.length ? h('ul', {class: 'refusals', role: 'alert'}, gen.map(e => h('li', {}, '✖ ' + e))) : null,
    E.needs ? h('p', {class: 'hint', role: 'status'}, 'Saving will ask you to confirm: ' + E.needs.map(m => m.replace(/^hard gate: /, '').replace(/ \(set confirm.*$/, '')).join('; ')) : null,
    topFields(schema),
    h('ol', {class: 'elist', 'aria-label': 'Pipeline steps'}, nodes.map((n, i) => nodeRow(n, i, nodes.length, o, marks))),
    removed.length ? h('p', {class: 'hint'}, 'Removed from the level above: ' + removed.join(', ')) : null, lib,
    selNode ? nodeForm(selNode, schema) : null,
    h('div', {class: 'chips savebar'}, h('button', {class: 'key', type: 'button', 'data-key': 'save', disabled: !dirty(), onclick: () => save(false)},
      h('span', {}, E.level === 'global' ? 'Write a proposal' : o.approved.approved_hash ? 'Save for review' : 'Save')),
      h('button', {class: 'sub', type: 'button', disabled: !dirty(), onclick: () => { load(o, true); E.errors = {byNode: {}, general: []}; fill(); }}, 'Revert')));
  return root;
}

/* ---------- mounting and repainting ---------- */
function fill() {
  if (!E.root || !E.root.isConnected) return;
  const focus = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.key : null, moved = E.moved;
  E.moved = '';
  const fresh = panel();
  E.root.replaceWith(fresh); E.root = fresh;
  const want = moved ? 'mv-' + moved : focus;
  if (want) { const n = fresh.querySelector('[data-key="' + CSS.escape(want) + '"]'); if (n) n.focus({preventScroll: true}); }
}
function paint() {  /* only the parts that follow the checks: refusals, the save button, the dirty note */
  if (!E.root || !E.root.isConnected) return;
  const f = document.activeElement;
  if (f && f.closest && f.closest('.editor') && (f.tagName === 'INPUT' || f.tagName === 'TEXTAREA' || f.tagName === 'SELECT')) {
    const b = E.root.querySelector('[data-key="save"]'); if (b) b.disabled = !dirty();
    const hint = E.root.querySelector('.heading .hint'); if (hint) hint.textContent = dirty() ? 'unsaved changes' : 'no unsaved changes';
    E.root.querySelectorAll('.refusals').forEach(n => n.remove());
    const list = es => h('ul', {class: 'refusals', role: 'alert'}, es.map(e => h('li', {}, '✖ ' + e)));
    if (E.errors.general.length) E.root.querySelector('.elist').before(list(E.errors.general));
    const errs = E.errors.byNode[E.sel] || [], head = E.root.querySelector('.node-form h3');
    if (errs.length && head) head.after(list(errs));
    E.root.querySelectorAll('.erow').forEach(r => r.classList.toggle('bad', (E.errors.byNode[r.dataset.id] || []).length > 0));
    return;
  }
  fill();
}

const orchestrationScreen = SCREEN.orchestration;
SCREEN.orchestration = () => {
  const out = orchestrationScreen(), o = S.data.orchestration;
  if (!o || !o.schema) return out;
  E.root = panel();
  const first = out.querySelector('.panel');
  if (first) first.after(E.root); else out.append(E.root);
  out.append(proposalsPanel(o) || '', promptsPanel(o));
  return out;
};
/* a poll that rebuilds the screen must not take the cursor out of a field the person is typing in */
const renderApp = render;
render = function (navigated) {
  const a = document.activeElement, re = document.getElementById('rolesedit');
  if (!navigated && S.route && S.route.name === 'orchestration' && E.root && E.root.isConnected && dirty() && a && E.root.contains(a)) return;
  if (!navigated && S.route && S.route.name === 'roles' && re && a && re.contains(a)) return;
  renderApp(navigated);
};
