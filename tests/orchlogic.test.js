'use strict';
// Run by tests/test_ui_js.py under node: the editor's pure logic (ui/orchlogic.js).
const assert = require('assert');
const OL = require('../ui/orchlogic.js');
const nodes = () => [{id: 'check', kind: 'Check'}, {id: 'review', kind: 'Review', reviewers: ['kimi']}, {id: 'fix', kind: 'Fix', loop_to: 'check', max_rounds: 3}, {id: 'merge', kind: 'Merge'}];
const ids = ns => ns.map(n => n.id);

// moving
assert.deepStrictEqual(ids(OL.moveNode(nodes(), 'review', -1)), ['review', 'check', 'fix', 'merge']);
assert.deepStrictEqual(ids(OL.moveNode(nodes(), 'check', -1)), ['check', 'review', 'fix', 'merge'], 'the first node cannot go up');
assert.deepStrictEqual(ids(OL.moveNode(nodes(), 'merge', 1)), ['check', 'review', 'fix', 'merge'], 'the last node cannot go down');
assert.deepStrictEqual(ids(OL.moveNode(nodes(), 'nope', 1)), ids(nodes()));
const before = nodes(); OL.moveNode(before, 'review', 1); assert.deepStrictEqual(ids(before), ids(nodes()), 'the input is not changed');

// removing: a loop back to the removed node is cleared and reported
let r = OL.removeNode(nodes(), 'check');
assert.deepStrictEqual(ids(r.nodes), ['review', 'fix', 'merge']);
assert.deepStrictEqual(r.touched, ['fix']);
assert.strictEqual(r.nodes[1].loop_to, undefined);
assert.deepStrictEqual(OL.removeNode(nodes(), 'merge').touched, []);

// adding: a fresh id that passes the server's pattern, in place, with the starter fields copied
let a = OL.addNode(nodes(), 'Review', {reviewers: ['zai'], max_reviewers: 1}, 'review');
assert.deepStrictEqual(ids(a.nodes), ['check', 'review', 'review2', 'fix', 'merge']);
assert.ok(OL.ID.test(a.node.id));
assert.deepStrictEqual(a.node.reviewers, ['zai']);
a = OL.addNode(a.nodes, 'Review', {}, 'review2');
assert.strictEqual(a.node.id, 'review3');
assert.deepStrictEqual(ids(OL.addNode(nodes(), 'Gate', {gate: 'X'}).nodes).slice(-1), ['gate'], 'no anchor: at the end');
assert.strictEqual(OL.addNode(nodes(), 'Fix', {loop_to: 'ghost', max_rounds: 1}, 'merge').node.loop_to, undefined, 'a starter that loops to a node this pipeline lacks drops the loop');
const starter = {reviewers: ['a']}; OL.addNode(nodes(), 'Review', starter, null).node.reviewers.push('b'); assert.deepStrictEqual(starter.reviewers, ['a'], 'the starter is copied');

// fields: an empty value removes the field, an empty reviewer list stays (it means "none")
let n = {id: 'x', kind: 'Check', command: 'task_check', on_fail: 'fix'};
assert.strictEqual(OL.setField(n, 'on_fail', '').on_fail, undefined);
assert.strictEqual(OL.setField(n, 'command', 'make test').command, 'make test');
assert.deepStrictEqual(OL.setField({id: 'r', kind: 'Review'}, 'reviewers', []).reviewers, []);
assert.strictEqual(OL.setField(n, 'agent', {}).agent, undefined);
assert.strictEqual(n.on_fail, 'fix', 'the node is not changed');

// max_turns
assert.strictEqual(OL.maxTurns({default: '40'}), 40);
assert.deepStrictEqual(OL.maxTurns({default: '40', 2: '80', 3: ''}), {default: 40, 2: 80});
assert.strictEqual(OL.maxTurns({default: '', 1: ' '}), undefined);
assert.deepStrictEqual(OL.splitMaxTurns({default: 40, 2: 80}), {default: '40', 2: '80'});
assert.deepStrictEqual(OL.splitMaxTurns(12), {default: '12'});
assert.deepStrictEqual(OL.splitMaxTurns(undefined), {});

// marks against the level above
const above = {nodes: nodes()}, work = nodes(); work[1].reviewers = ['kimi', 'zai']; work.push({id: 'extra', kind: 'Gate', gate: 'X'});
assert.deepStrictEqual(OL.marks(above, work), {check: 'inherited', review: 'changed', fix: 'inherited', merge: 'inherited', extra: 'new'});
assert.deepStrictEqual(OL.removedFrom(above, work.filter(x => x.id !== 'fix')), ['fix']);
assert.deepStrictEqual(OL.marks(null, work).check, 'new');

// refusals per node
const g = OL.groupErrors(["node 'review': severity_gate 'huge' not one of blocker, major, minor", "node 'fix': max_rounds 9 is above the cap of 3", 'no Verify node before Merge', "node 'fix': another"]);
assert.deepStrictEqual(g.byNode.fix, ['max_rounds 9 is above the cap of 3', 'another']);
assert.deepStrictEqual(g.general, ['no Verify node before Merge']);
assert.deepStrictEqual(OL.groupErrors(undefined), {byNode: {}, general: []});

// hard gates, as the server counts them
const doc = {project_gates: ['G1', 'G2'], nodes: [{id: 'verify', kind: 'Verify', on_fail_after_cap: 'hard_stop'}, {id: 'ci', kind: 'CI', on_fail_after_cap: 'hard_stop'}, {id: 'g3', kind: 'Gate', gate: 'G3', when: 'irreversible_in_diff'}, {id: 'gx', kind: 'Gate', gate: 'X', when: 'always'}]};
assert.deepStrictEqual(OL.hardGates(doc), ['G1', 'G2', 'verify:verify', 'ci:ci', 'G3:g3']);
const weak = OL.clone(doc); weak.nodes[0].on_fail_after_cap = 'continue'; weak.nodes[2].when = 'never'; weak.project_gates = ['G1'];
assert.deepStrictEqual(OL.weakened(doc, weak), ['G2', 'verify:verify', 'G3:g3']);
assert.deepStrictEqual(OL.weakened(doc, doc), []);

// lists and equality
assert.deepStrictEqual(OL.parseList(' a, b ,,c '), ['a', 'b', 'c']);
assert.deepStrictEqual(OL.parseList(''), []);
assert.deepStrictEqual(OL.moveItem(['a', 'b', 'c'], 2, -1), ['a', 'c', 'b']);
assert.deepStrictEqual(OL.moveItem(['a', 'b'], 0, -1), ['a', 'b']);
assert.ok(OL.sameDoc({a: 1}, {a: 1}) && !OL.sameDoc({a: 1}, {a: 2}));
assert.strictEqual(OL.numOrUndef(' 7 '), 7);
assert.strictEqual(OL.numOrUndef(''), undefined);
assert.strictEqual(OL.numOrUndef('x'), undefined);
console.log('ok');
