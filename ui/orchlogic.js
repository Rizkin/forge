'use strict';
/* Forge UI, slice 3a: the orchestration editor's pure logic (no DOM), so it can be tested under node. Loaded before editor.js.
   A pipeline is {v, lanes, tier_caps, project_gates, nodes: [{id, kind, ...}]}; every function returns new values and never mutates its input. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(); else root.OrchLogic = factory();
})(this, function () {
  const clone = x => JSON.parse(JSON.stringify(x));
  const ID = /^[a-z][a-z0-9_]{0,31}$/;

  function moveNode(nodes, id, delta) {
    const i = nodes.findIndex(n => n.id === id), j = i + delta;
    if (i < 0 || j < 0 || j >= nodes.length) return nodes.slice();
    const out = nodes.slice();
    [out[i], out[j]] = [out[j], out[i]];
    return out;
  }

  /* Remove a node. A Fix node that looped back to it loses its loop_to (the validator would otherwise refuse a loop to nowhere). */
  function removeNode(nodes, id) {
    const touched = [];
    const out = nodes.filter(n => n.id !== id).map(n => {
      if (n.loop_to !== id) return n;
      const c = clone(n); delete c.loop_to; touched.push(n.id); return c;
    });
    return {nodes: out, touched};
  }

  function newId(nodes, kind) {
    const base = kind.toLowerCase(), have = new Set(nodes.map(n => n.id));
    if (!have.has(base)) return base;
    for (let i = 2; i < 1000; i++) if (!have.has(base + i)) return base + i;
    return base + Date.now();
  }

  /* A node from the library: the kind's starter fields, a fresh id, inserted after `afterId` (or at the end). */
  function addNode(nodes, kind, starter, afterId) {
    const node = Object.assign({id: newId(nodes, kind), kind}, clone(starter || {}));
    if (node.loop_to && !nodes.some(n => n.id === node.loop_to)) delete node.loop_to;
    const at = afterId == null ? nodes.length : nodes.findIndex(n => n.id === afterId) + 1;
    const out = nodes.slice();
    out.splice(at, 0, node);
    return {nodes: out, node};
  }

  /* Set a field; an empty value removes it. Returns a new node. */
  function setField(node, field, value) {
    const c = clone(node);
    if (value === undefined || value === null || value === '' || (Array.isArray(value) && !value.length && field !== 'reviewers') ||
        (value && typeof value === 'object' && !Array.isArray(value) && !Object.keys(value).length)) delete c[field]; else c[field] = value;
    return c;
  }

  const numOrUndef = s => { const t = String(s == null ? '' : s).trim(); return t === '' || isNaN(Number(t)) ? undefined : Number(t); };

  /* max_turns is a number, or a map of tier (and "default") to number. `perTier` is {default, 1, 2, 3, 4} as text. */
  function maxTurns(perTier) {
    const out = {};
    for (const [k, v] of Object.entries(perTier || {})) { const n = numOrUndef(v); if (n !== undefined) out[k] = n; }
    const keys = Object.keys(out);
    if (!keys.length) return undefined;
    return keys.length === 1 && keys[0] === 'default' ? out.default : out;
  }

  function splitMaxTurns(v) {
    if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, String(x)]));
    return v == null ? {} : {default: String(v)};
  }

  function parseList(text) { return String(text || '').split(',').map(s => s.trim()).filter(Boolean); }

  /* What each node is against the level above: 'new' (not there), 'changed' (a field differs), or 'inherited'. */
  function marks(above, working) {
    const had = Object.fromEntries(((above && above.nodes) || []).map(n => [n.id, n]));
    return Object.fromEntries(working.map(n => [n.id, !had[n.id] ? 'new' : JSON.stringify(had[n.id]) === JSON.stringify(n) ? 'inherited' : 'changed']));
  }

  function removedFrom(above, working) {
    const now = new Set(working.map(n => n.id));
    return ((above && above.nodes) || []).filter(n => !now.has(n.id)).map(n => n.id);
  }

  /* Refusals come back as strings; "node 'id': ..." belongs to that node, anything else is general. */
  function groupErrors(errors) {
    const byNode = {}, general = [];
    for (const e of errors || []) {
      const m = /^node '([^']+)': (.*)$/.exec(e);
      if (m) (byNode[m[1]] = byNode[m[1]] || []).push(m[2]); else general.push(e);
    }
    return {byNode, general};
  }

  /* The hard gates a node list carries, by name, so the editor can warn before the server refuses. Mirrors orchestration.validate's hard rules. */
  function hardGates(doc) {
    const out = [];
    for (const g of ['G1', 'G2']) if ((doc.project_gates || ['G1', 'G2']).includes(g)) out.push(g);
    for (const n of doc.nodes || []) {
      if (n.kind === 'Verify' && n.on_fail_after_cap === 'hard_stop') out.push('verify:' + n.id);
      if (n.kind === 'CI' && n.on_fail_after_cap === 'hard_stop') out.push('ci:' + n.id);
      if (n.kind === 'Gate' && n.gate === 'G3' && ['irreversible_in_diff', 'always'].includes(n.when)) out.push('G3:' + n.id);
    }
    return out;
  }

  function weakened(before, after) {
    const now = new Set(hardGates(after));
    return hardGates(before).filter(g => !now.has(g));
  }

  function sameDoc(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

  /* Move a value inside a list (the reviewer families are in priority order). */
  function moveItem(list, i, delta) {
    const j = i + delta;
    if (i < 0 || j < 0 || j >= list.length) return list.slice();
    const out = list.slice();
    [out[i], out[j]] = [out[j], out[i]];
    return out;
  }

  return {clone, ID, moveNode, removeNode, newId, addNode, setField, maxTurns, splitMaxTurns, parseList, marks, removedFrom, groupErrors, hardGates, weakened, sameDoc, moveItem, numOrUndef};
});
