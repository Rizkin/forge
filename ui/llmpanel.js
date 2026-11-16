'use strict';
/* Forge UI, slice 3b: the Local model panel on the History screen. Loaded after app.js and actions.js, which it extends the same way
   actions.js does: it wraps SCREEN.history and adds one section. It reads GET /api/llm (counts, versions, review reasons, proposal
   summaries; never a logged prompt or answer) and has two buttons: roll one chore back, and start a deep review now. Both are single
   clicks through the same token the other writes use, and both land in the Activity log. Nothing here asks the user anything. */
const LLM = {data: null, error: null};
const LLM_ROUTE = {on: ['On', 'var(--done)'], fallback: ['Fallback to Haiku', 'var(--action)'], off: ['Off', 'var(--muted)']};
const LLM_OUTCOME = {promoted: 'var(--done)', discarded: 'var(--blocked)', shadow: 'var(--work)', held: 'var(--open)', none: 'var(--muted)', error: 'var(--blocked)'};
const pct = v => v == null ? '–' : Math.round(v * 100) + '%';
const llmWhen = ts => { const d = ts ? new Date(ts) : null; return d && !isNaN(d) ? d.toLocaleString() : '–'; };

async function loadLlm() {
  try {
    const r = await fetch('/api/llm', {cache: 'no-store'});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || r.statusText);
    LLM.data = j; LLM.error = null;
  } catch (e) { LLM.error = e.message || 'unreachable'; }
  const el = document.getElementById('llm-panel');
  if (el) el.replaceChildren(...llmBody().filter(Boolean));
}

async function llmRollback(chore, to) {
  const r = await write('/api/llm/rollback', {chore});
  if (!r.ok) say('Roll back ' + chore + ': ' + (r.body.error || r.status), true);
  else { say(chore + ' is back on v' + r.body.to + '.'); sound('saved'); }
  loadLlm();
}

async function llmDeep() {
  const r = await write('/api/llm/deep', {});
  if (!r.ok) say('Deep review: ' + (r.body.error || r.status), true);
  else { say('Deep review started. It runs in the background; the review log shows the result.'); sound('saved'); }
  setTimeout(loadLlm, 4000);
}

function llmTable(head, rows, empty) {
  return rows.length ? h('div', {class: 'tablewrap', tabindex: '0', role: 'region', 'aria-label': 'Table, scrollable'},
    h('table', {}, h('thead', {}, h('tr', {}, head.map(t => h('th', {}, t)))), h('tbody', {}, rows.map(r => h('tr', {}, r.map(c => h('td', {css: typeof c === 'string' && c.length <= 24 ? {'white-space': 'nowrap'} : null}, c))))))) : emptyMsg(empty);
}

function llmBody() {
  const x = LLM.data;
  const title = h('div', {class: 'heading'}, h('h3', {id: 'llm-h'}, 'Local model'),
    x ? (() => { const [label, tone] = LLM_ROUTE[x.route.state] || [x.route.state, 'var(--muted)']; return pill('Route: ' + label, tone); })() : null);
  if (!x) return [title, LLM.error ? h('div', {class: 'panel warn', role: 'alert'}, 'Cannot read the local model state: ' + LLM.error) : emptyMsg('Loading…')];
  const chores = Object.entries(x.chores);
  const versions = chores.flatMap(([name, c]) => c.versions.map(v => [name, 'v' + v.version, v.status, v.source || '–', v.decisions, pct(v.pass_rate),
    v.reason || (v.scores && v.scores.total ? v.scores.passed + '/' + v.scores.total + ' on the test set' : v.scores && v.scores.shadow) || '']));
  const shadows = Object.entries(x.shadows);
  const pend = Object.entries(x.pending);
  return [title,
    LLM.error ? h('div', {class: 'panel warn', role: 'alert'}, 'Not updated: ' + LLM.error + '. Showing the last data received.') : null,
    h('p', {class: 'hint'}, x.route.detail.charAt(0).toUpperCase() + x.route.detail.slice(1) + '. Every check is run in code; a chore that fails its check falls back to Haiku. This panel only shows what the loop does on its own; it never asks you anything.'),
    h('div', {class: 'panel'}, h('p', {}, x.decisions + ' decisions logged. ' + x.since_fast + ' since the last fast review (Haiku): the next one is due at decision ' + x.next_fast_at +
      '. The next deep review (Opus) is due at decision ' + x.next_deep_at + ', or early if a chore fails its check on more than 20% of its last 100.'),
      pend.map(([k, p]) => h('p', {}, pill('Waiting', 'var(--action)'), ' The ' + k + ' review is deferred (' + p.reason + '), try ' + p.tries + '. It retries on its own.'))),
    h('h3', {}, 'Chores'),
    llmTable(['Chore', 'Active', 'Check-pass, last 100', 'Decisions', 'Test cases', 'Rollback'], chores.map(([name, c]) => [name, 'v' + c.active, pct(c.recent_pass_rate), c.decisions, c.cases,
      c.previous ? h('button', {class: 'sub', type: 'button', 'data-key': 'llm-rb-' + name, css: {'min-height': '44px'}, onclick: () => llmRollback(name)}, 'Roll back to v' + c.previous)
        : h('span', {class: 'muted'}, 'no earlier version')]), 'No chores.'),
    h('h3', {}, 'Shadow runs in progress'),
    shadows.length ? h('ul', {class: 'alerts'}, shadows.map(([name, s]) => h('li', {tone: 'var(--work)'}, pill('Shadow', 'var(--work)'), h('span', {class: 'nm'}, name + ': v' + s.candidate + ' beside v' + s.base),
      h('span', {class: 'muted'}, s.seen + ' of ' + s.target + ' decisions replayed; candidate ' + s.cand_pass + ' passed, live ' + s.active_pass)))) : emptyMsg('None. A deep candidate runs here on the next 50 decisions before it can go live.'),
    h('h3', {}, 'Versions'),
    llmTable(['Chore', 'Version', 'Status', 'From', 'Decisions', 'Check-pass', 'Note'], versions, 'No versions.'),
    h('div', {class: 'heading'}, h('h3', {}, 'Review log'),
      h('button', {class: 'sub', type: 'button', 'data-key': 'llm-deep', css: {'min-height': '44px'}, onclick: llmDeep}, 'Run a deep review now')),
    llmTable(['When', 'Review', 'Result', 'Chores'], x.reviews.map(r => [llmWhen(r.ts), r.kind + (r.by ? ' (' + r.by + ')' : r.trigger ? ' (' + r.trigger + ')' : ''), r.status || '',
      h('span', {}, Object.entries(r.chores || {}).map(([c, v]) => h('span', {class: 'chip'}, pill(v.outcome || ('v' + v.from + ' to v' + v.to), LLM_OUTCOME[v.outcome] || 'var(--muted)'), ' ' + c + ' ' + (v.reason || ''), h('br'))), r.reason || '')]),
      'No review has run yet. The first fast review starts after 25 decisions.'),
    h('h3', {}, 'Harness proposals'),
    x.proposals.length ? h('div', {}, x.proposals.map(p => h('details', {}, h('summary', {}, p.name), h('pre', {}, p.summary)))) : emptyMsg('None. Opus recommendations about Forge code or wiring appear here and are never applied automatically.')];
}

const historyScreen = SCREEN.history;
SCREEN.history = () => {
  const out = historyScreen();
  out.append(h('section', {id: 'llm-panel', 'aria-labelledby': 'llm-h'}, ...llmBody()));
  loadLlm();
  return out;
};
setInterval(() => { if (S.route && S.route.name === 'history') loadLlm(); }, POLL_MS);
