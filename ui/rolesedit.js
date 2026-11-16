'use strict';
/* Forge UI, slice 3a: editing on the Roles & Skills screen (the "Edit" tab). Role blocks of Roles.md, and per-Task roles, skills (at most 3) and
   verify skills (at most 1), with skill search against the verified local store. Loaded after editor.js (it uses diffDialog, write, say,
   confirmDialog and the helpers of app.js). After G2 a role change is shown as a diff first; a Task change opens a before-and-after dialog. */
const RE = {open: null};
const SKILL_CAP = 3, VERIFY_CAP = 1;
const showErr = r => (r.body.error || r.status) + (r.body.errors ? ': ' + r.body.errors.join('; ') : '');

async function afterWrite(r, what) {
  if (r.status === 409) { say('changed in Obsidian, reload', true); return false; }
  if (!r.ok) { say(what + ' not saved: ' + showErr(r), true); return false; }
  sound('saved');
  return true;
}

function rolesPending(r) {
  const decide = async decision => {
    const fresh = S.data.roles;
    const res = await write('/api/roles/decide', {project: S.project, sha: fresh.note_sha, decision, confirmed: decision === 'apply' ? true : undefined});
    if (await afterWrite(res, decision)) say(decision === 'apply' ? 'Applied to Roles.md.' : 'Discarded.');
    S.sig = ''; await refresh(false);
  };
  return () => diffDialog({title: 'Roles.md: pending change', diff: r.pending_change.diff, warn: 'The project was approved at G2: this applies only when you click Apply.', onApply: () => decide('apply'), onDiscard: () => decide('discard')});
}

async function saveRole(r, orig, role) {
  const res = await write('/api/roles', {project: S.project, sha: r.note_sha, orig_name: orig, role});
  if (!(await afterWrite(res, 'The role'))) return;
  RE.open = null;
  S.sig = ''; await refresh(false);
  if (res.body.pending) { say('Saved as a pending change. Review the diff and apply it.'); rolesPending(S.data.roles)(); } else say(res.body.unchanged ? 'Nothing changed.' : 'Saved to Roles.md.');
}

function skillRow(row, labels, drop) {
  return h('div', {class: 'ctls skillrow'}, lab('Skill key (empty = a gap)', txt(row.key, v => { row.key = v; }, 'Skill key')),
    lab('Match', sel(labels, row.match, v => { row.match = v; }, null, 'Match')), lab('What it does not cover', txt(row.gap_note, v => { row.gap_note = v; }, 'What it does not cover')),
    h('button', {class: 'sub', type: 'button', onclick: drop}, 'Remove row'));
}

function roleForm(r, role) {
  const f = {name: role.name, why: role.why, owns: role.owns, covers: (role.covers || []).join(', '), nearest_raw: role.nearest_raw || '',
    skills: (role.skills || []).map(s => ({key: s.key || '', match: s.match || 'GAP', gap_note: s.gap_note || ''}))};
  const orig = role.name || null, rows = h('div', {}), near = h('div', {'aria-live': 'polite'});
  const nearInput = txt(f.nearest_raw, v => { f.nearest_raw = v; }, 'Nearest catalog role');
  const paintRows = () => rows.replaceChildren(...f.skills.map((s, i) => skillRow(s, r.labels, () => { f.skills.splice(i, 1); paintRows(); })));
  paintRows();
  const ta = (v, set, aria) => { const t = h('textarea', {rows: 2, 'aria-label': aria}); t.value = v; t.addEventListener('input', () => set(t.value)); return t; };
  const nearQ = h('input', {type: 'search', 'aria-label': 'Find the nearest catalog role', placeholder: 'role name to look up'});
  return h('div', {class: 'panel', 'data-key': 'role-form'}, h('h3', {}, orig ? 'Edit ' + orig : 'Add a role'),
    h('div', {class: 'ctls'}, lab('Name', txt(f.name, v => { f.name = v; }, 'Role name')), lab('Why this project needs it', ta(f.why, v => { f.why = v; }, 'Why this project needs it')),
      lab('Owns', txt(f.owns, v => { f.owns = v; }, 'Owns')), lab('Covers (Task ids, comma separated)', txt(f.covers, v => { f.covers = v; }, 'Covers')),
      lab('Nearest catalog role', nearInput)),
    h('div', {class: 'chips'}, lab('Look up', nearQ), h('button', {class: 'sub', type: 'button', onclick: async () => {
      try {
        const g = await api('/api/skills/role?name=' + enc(nearQ.value || f.name));
        near.replaceChildren(g.roles.length ? h('ul', {class: 'hits'}, g.roles.map(x => h('li', {}, h('span', {}, 'row ' + x.row + ' · ' + x.role + ' · ' + x.category + ' · ' + x.status + ' · match ' + x.score),
          h('button', {class: 'sub', type: 'button', onclick: () => { f.nearest_raw = 'row ' + x.row + ', ' + x.category + ', ' + x.status + ' (' + x.role + ')'; nearInput.value = f.nearest_raw; }}, 'Use'),
          h('button', {class: 'sub', type: 'button', onclick: () => { f.skills = x.skills.map(m => ({key: m.key, match: m.match, gap_note: ''})); paintRows(); }}, 'Use its skills')))) : h('p', {class: 'hint'}, 'no catalog roles'));
      } catch (e) { near.replaceChildren(h('p', {role: 'alert'}, 'Cannot look it up: ' + e.message)); }
    }}, 'Find nearest roles')), near,
    h('h3', {}, 'Skills'), rows, skillSearch(r, (key, match) => { f.skills.push({key, match, gap_note: ''}); paintRows(); }),
    h('div', {class: 'chips'}, h('button', {class: 'sub', type: 'button', onclick: () => { f.skills.push({key: '', match: 'GAP', gap_note: ''}); paintRows(); }}, 'Add a gap row'),
      h('button', {class: 'key', type: 'button', onclick: () => saveRole(r, orig, {name: f.name, why: f.why, owns: f.owns, covers: OL.parseList(f.covers), nearest_raw: f.nearest_raw, skills: f.skills})}, h('span', {}, r.approved ? 'Save for review' : 'Save role')),
      h('button', {class: 'sub', type: 'button', onclick: () => { RE.open = null; fillRoles(); }}, 'Cancel')));
}

/* skill search: `onUse(key, match)` is called by a result's button */
function skillSearch(r, onUse, extra) {
  const q = h('input', {type: 'search', 'aria-label': 'Search skills', placeholder: 'what the work needs, e.g. browser testing'}), out = h('div', {'aria-live': 'polite'});
  const match = sel(r.labels, 'RELATED', () => {}, null, 'Match for the skill you add');
  const go = async () => {
    if (!q.value.trim()) return;
    try {
      const g = await api('/api/skills/search?q=' + enc(q.value) + '&top=8');
      out.replaceChildren(g.hits.length ? h('ul', {class: 'hits'}, g.hits.map(x => h('li', {}, h('span', {}, h('strong', {}, x.key), ' · ' + x.words + ' words · ' + (x.license || 'no licence stated')), h('p', {class: 'muted'}, x.description),
        h('button', {class: 'sub', type: 'button', onclick: () => onUse(x.key, match.value)}, extra ? extra.label : 'Add'), extra && extra.more ? extra.more(x) : null))) : h('p', {class: 'hint'}, 'no skill matches'));
    } catch (e) { out.replaceChildren(h('p', {role: 'alert'}, 'Cannot search: ' + e.message)); }
  };
  q.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
  return h('div', {class: 'panel'}, h('div', {class: 'chips'}, lab('Search the verified skills', q), lab('Match', match), h('button', {class: 'sub', type: 'button', onclick: go}, 'Search')), out);
}

/* ---------- per-Task roles and skills ---------- */
function taskTable(r) {
  const names = r.roles.map(x => x.name), list = h('datalist', {id: 'rolenames'}, names.map(n => h('option', {value: n})));
  const rows = r.editable.map(t => {
    const inp = {roles: txt(t.roles.join(', '), () => {}, 'Roles of ' + t.id), skills: txt(t.skills.join(', '), () => {}, 'Skills of ' + t.id), verify: txt(t.verify_skills.join(', '), () => {}, 'Verify skill of ' + t.id)};
    inp.roles.setAttribute('list', 'rolenames');
    const note = h('small', {class: 'muted'});
    const save = async () => {
      const now = {roles: OL.parseList(inp.roles.value), skills: OL.parseList(inp.skills.value), verify_skills: OL.parseList(inp.verify.value)};
      if (now.skills.length > SKILL_CAP || now.verify_skills.length > VERIFY_CAP) { note.textContent = 'At most ' + SKILL_CAP + ' skills and ' + VERIFY_CAP + ' verify skill per Task.'; return; }
      const changed = ['roles', 'skills', 'verify_skills'].filter(k => JSON.stringify(now[k]) !== JSON.stringify(k === 'verify_skills' ? t.verify_skills : t[k]));
      if (!changed.length) { note.textContent = 'nothing changed'; return; }
      let confirmed;
      if (r.approved) {
        const text = changed.map(k => k + ': [' + (k === 'verify_skills' ? t.verify_skills : t[k]).join(', ') + '] → [' + now[k].join(', ') + ']').join('\n');
        if (!(await confirmDialog('Change ' + t.id + ' after G2?', 'Roles and skills were approved at G2.\n' + text, 'Yes, change ' + t.id))) return;
        confirmed = true;
      }
      const res = await write('/api/task/fields', {project: S.project, task: t.id, sha: t.note_sha, fields: Object.fromEntries(changed.map(k => [k, now[k]])), confirmed});
      if (await afterWrite(res, t.id)) { say(t.id + ' saved. The mismatch list is up to date.'); S.sig = ''; await refresh(false); }
    };
    return h('tr', {}, h('td', {}, h('a', {href: href('task/' + enc(t.id))}, t.id), h('div', {class: 'muted'}, t.title)), h('td', {}, inp.roles), h('td', {}, inp.skills), h('td', {}, inp.verify),
      h('td', {}, h('button', {class: 'sub', type: 'button', onclick: save}, 'Save ' + t.id), note));
  });
  const pickTask = sel(r.editable.map(t => t.id), r.editable.length ? r.editable[0].id : '', () => {}, null, 'Task to give the skill to');
  const give = (key, verify) => {
    const row = [...document.querySelectorAll('.taskedit tbody tr')].find(tr => tr.querySelector('a').textContent === pickTask.value);
    if (!row) return;
    const cells = row.querySelectorAll('input'), i = verify ? 2 : 1, have = OL.parseList(cells[i].value);
    if (!have.includes(key)) have.push(key);
    cells[i].value = have.join(', ');
    say(key + ' added to the ' + pickTask.value + ' row. Press its Save button.');
  };
  return h('div', {}, h('h3', {}, 'Roles and skills per Task'), h('p', {class: 'hint'}, 'Skills: at most ' + SKILL_CAP + ' per Task, given to the builder and the fixer. Verify skill: at most ' + VERIFY_CAP + ', given to the verifier.' + (r.approved ? ' Approved at G2: each change asks for a second click.' : '')),
    lab('Task to give a searched skill to', pickTask),
    skillSearch(r, k => give(k, false), {label: 'Add to skills', more: x => h('button', {class: 'sub', type: 'button', onclick: () => give(x.key, true)}, 'Set as verify skill')}), list,
    h('div', {class: 'tablewrap taskedit', tabindex: '0', role: 'region', 'aria-label': 'Task roles and skills, scrollable'}, h('table', {}, h('thead', {}, h('tr', {}, ['Task', 'Roles', 'Skills', 'Verify skill', ''].map(c => h('th', {}, c)))), h('tbody', {}, rows))));
}

function fillRoles() {
  const box = document.getElementById('rolesedit');
  if (box && S.data.roles) box.replaceWith(rolesEditView(S.data.roles));
}

function rolesEditView(r) {
  const root = h('div', {id: 'rolesedit'});
  root.append(h('p', {class: 'hint'}, r.approved ? 'This project was approved at G2: a role change is saved as a pending change and shown as a diff before it applies.' : 'Not approved yet: a save applies at once.'));
  if (r.pending_change) root.append(h('div', {class: 'panel warn', role: 'status'}, 'A Roles.md change is waiting for your OK. ' + (r.pending_change.base_ok ? '' : 'It was made against an older file: discard it. '),
    h('button', {class: 'key', type: 'button', onclick: rolesPending(r)}, h('span', {}, 'Review it'))));
  if (RE.open) root.append(roleForm(r, RE.open));
  root.append(h('h3', {}, 'Roles'), h('div', {class: 'chips'}, r.roles.map(x => h('button', {class: 'sub', type: 'button', 'data-key': 'edit-' + x.name, onclick: () => { RE.open = x; fillRoles(); }}, 'Edit ' + x.name)),
    h('button', {class: 'key', type: 'button', onclick: () => { RE.open = {name: '', why: '', owns: '', covers: [], nearest_raw: '', skills: []}; fillRoles(); }}, h('span', {}, 'Add a role'))), taskTable(r));
  return root;
}
