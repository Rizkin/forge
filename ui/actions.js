'use strict';
/* Forge UI, slice 2: the controls. Loaded after app.js. Every write goes to one of two endpoints with the per-start token this page was served
   with (the server refuses anything else). Kill and a gate decision open a confirm dialog and are sent only from its second button, with
   confirmed: true; the server refuses them without it. Pause, resume, relaunch and tier are one click. No note text or prompt is held here. */
const TOKEN = (document.querySelector('meta[name="forge-token"]') || {}).content || '';

async function write(path, body) {
  try {
    const r = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Forge-Token': TOKEN}, body: JSON.stringify(body)});
    const j = await r.json().catch(() => ({}));
    return {ok: r.ok, status: r.status, body: j};
  } catch (e) { return {ok: false, status: 0, body: {error: 'the server did not answer'}}; }
}

function say(msg, bad) { const n = $('#notice'); if (n) { n.textContent = msg; n.style.color = bad ? 'var(--blocked)' : ''; } }

function confirmDialog(title, text, yes) {
  return new Promise(resolve => {
    const d = $('#confirm');
    $('#confirmTitle').textContent = title;
    $('#confirmText').textContent = text;
    $('#confirmYes span').textContent = yes;
    const done = v => { d.close(); $('#confirmYes').onclick = $('#confirmNo').onclick = null; resolve(v); };
    $('#confirmYes').onclick = () => done(true);
    $('#confirmNo').onclick = () => done(false);
    d.addEventListener('close', () => resolve(false), {once: true});
    d.showModal();
  });
}

async function command(cmd, task, args, confirmed) {
  const r = await write('/api/command', {project: S.project, cmd, task, args: args || {}, confirmed: confirmed === true});
  if (!r.ok) { say(cmd + ' ' + (task || '') + ': ' + (r.body.error || r.status), true); return; }
  say(cmd + ' ' + (task || '') + ': sent. The scheduler answers within a few seconds.');
  for (let i = 0; i < 12; i++) {
    await new Promise(res => setTimeout(res, 2500));
    const g = await fetch('/api/command?project=' + enc(S.project) + '&id=' + enc(r.body.id)).then(x => x.json()).catch(() => ({}));
    if (g.outcome && g.outcome !== 'pending') { say(cmd + ' ' + (task || '') + ': ' + g.outcome, g.outcome !== 'ok'); sound('saved'); refresh(false); return; }
  }
  say(cmd + ' ' + (task || '') + ': no answer yet. Is the scheduler running (bin/lanes start)?', true);
}

const sure = (title, text, yes, cmd, task, args) => confirmDialog(title, text, yes).then(ok => ok && command(cmd, task, args, true));

function gateRow(g) {
  return h('div', {class: 'row', tone: 'var(--action)'}, h('span', {class: 'subject'}, h('small', {}, g.task + ' · ' + g.gate + ' · ' + g.node), h('strong', {}, g.summary || 'waiting for you')),
    pill('Waiting', 'var(--action)'), h('span', {}),
    h('span', {class: 'gate-actions'},
      h('button', {class: 'key', type: 'button', 'data-key': 'ap-' + g.task, onclick: () => sure('Approve ' + g.gate + ' for ' + g.task, g.summary + ' Approving lets the Task go on (a hard stop is retried with fresh rounds).', 'Approve ' + g.task, 'gate', g.task, {decision: 'approve'})}, h('span', {}, 'Approve')),
      h('button', {class: 'sub', type: 'button', 'data-key': 'rj-' + g.task, onclick: () => sure('Reject ' + g.gate + ' for ' + g.task, g.summary + ' Rejecting stops the Task.', 'Reject ' + g.task, 'gate', g.task, {decision: 'reject'})}, 'Reject')));
}

function controls(t) {
  const id = t.task.id, f = {};
  const one = (label, cmd, args) => h('button', {class: 'sub', type: 'button', onclick: () => command(cmd, id, args)}, label);
  const tier = h('select', {'aria-label': 'Tier'}, [1, 2, 3, 4].map(n => h('option', {value: n, selected: n === t.task.tier}, 'Tier ' + n)));
  const status = h('select', {'aria-label': 'Status'}, ['todo', 'doing', 'blocked', 'done'].map(s => h('option', {value: s, selected: s === t.task.status}, s)));
  const tierF = h('select', {'aria-label': 'Tier field'}, [1, 2, 3, 4].map(n => h('option', {value: n, selected: n === t.task.tier}, String(n))));
  const list = (v) => v.join(', ');
  const blockedBy = h('input', {type: 'text', value: list(t.task.blocked_by), 'aria-label': 'Blocked by'});
  const roles = h('input', {type: 'text', value: list(t.task.roles), 'aria-label': 'Roles'});
  const skills = h('input', {type: 'text', value: list(t.task.skills), 'aria-label': 'Skills'});
  const split = s => s.split(',').map(x => x.trim()).filter(Boolean);
  const save = async () => {
    const r = await write('/api/task/fields', {project: S.project, task: id, sha: t.note_sha, fields: {status: status.value, tier: Number(tierF.value), blocked_by: split(blockedBy.value), roles: split(roles.value), skills: split(skills.value)}});
    if (r.status === 409) say('changed in Obsidian, reload', true);
    else if (!r.ok) say('edit refused: ' + (r.body.error || r.status), true);
    else { say('saved'); sound('saved'); S.sig = ''; refresh(false); }
  };
  return h('div', {class: 'panel'}, h('h3', {}, 'Controls'), h('p', {class: 'hint'}, 'Pause holds the Task at its next step. Kill stops its whole process tree and needs a second click. Gate decisions are on the Gates screen.'),
    h('div', {class: 'chips'}, one('Pause', 'pause'), one('Resume', 'resume'), one('Relaunch', 'relaunch'),
      h('button', {class: 'sub', type: 'button', onclick: () => sure('Kill ' + id, 'This stops ' + id + ' and everything it started. The Task is marked blocked.', 'Kill ' + id, 'kill', id)}, 'Kill'),
      tier, h('button', {class: 'sub', type: 'button', onclick: () => command('tier', id, {tier: Number(tier.value)})}, 'Change tier')),
    h('h3', {}, 'Edit fields'), h('p', {class: 'hint'}, 'Writes the note’s frontmatter. If the note changed in Obsidian since this page loaded, nothing is written.'),
    h('div', {class: 'fields'}, h('label', {}, 'Status ', status), h('label', {}, 'Tier ', tierF), h('label', {}, 'Blocked by ', blockedBy), h('label', {}, 'Roles ', roles), h('label', {}, 'Skills ', skills)),
    h('div', {class: 'chips'}, h('button', {class: 'key', type: 'button', onclick: save}, h('span', {}, 'Save fields'))));
}

/* wrap the two screens that gain controls; everything else is app.js as it was */
NEED.gates = ['live', 'board', 'gates'];
const taskScreen = SCREEN.task, gatesScreen = SCREEN.gates;
SCREEN.task = () => {
  const out = taskScreen(), t = S.data.task;
  if (t && t.task) {
    const old = [...out.querySelectorAll('.panel')].find(p => (p.querySelector('h3') || {}).textContent === 'Controls');
    const fresh = controls(t);
    if (old) old.replaceWith(fresh); else out.append(fresh);
  }
  return out;
};
SCREEN.gates = () => {
  const out = gatesScreen(), g = S.data.gates;
  const q = out.querySelector('.queue'), hint = out.querySelector('.hint');
  if (hint) hint.textContent = 'approve or reject here, or tell Forge in chat';
  if (g && g.gates.length) { const box = h('div', {class: 'queue'}, g.gates.map(gateRow)); if (q) q.before(box); else out.append(box); out.querySelectorAll('.empty').forEach(n => n.remove()); }
  out.querySelectorAll('button[disabled]').forEach(b => b.remove());
  return out;
};
