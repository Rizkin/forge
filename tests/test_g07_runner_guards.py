import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

import copy, json
from forgelib import runner, orchestration
class Guards(unittest.TestCase):
    def test_check_at_cap_waits_for_user(self):
        rn=object.__new__(runner.Runner)
        rn.st=NS(check_ok=False,orch=True,max_fix=3); rn.cur={'id':'check'}
        rn.run_check=lambda:NS(code=1);rn.check_broken=lambda r:False
        rn.only_baseline_failures=lambda r:False;rn.fix_used=lambda:3;rn.to=lambda k:'verify'
        rn.hard_stop=mock.Mock(return_value=('hard','AwaitingGate'))
        self.assertEqual(rn.node_Check(),('hard','AwaitingGate'))
        rn.hard_stop.assert_called_once()
    def test_missing_verification_cannot_invoke_merge(self):
        rn=object.__new__(runner.Runner);rn.cur={'id':'merge'}
        rn.st=NS(verified_sha=None,verify_verdict=None,g3_sha='head');rn.git=lambda *a:'head';rn.to=lambda k:'verify'
        rn.hard_stop=lambda *a,**k:('hard','AwaitingGate');rn.cli=mock.Mock()
        self.assertEqual(rn.node_Merge(),('hard','AwaitingGate'));rn.cli.assert_not_called()
    def test_g3_after_merge_and_conditional_verify_are_refused(self):
        doc=json.loads((ROOT/'reference/orchestration.json').read_text())
        g=next(n for n in doc['nodes'] if n['id']=='g3');doc['nodes'].remove(g);doc['nodes'].append(g)
        doc['confirm_remove_hard_gate']=True
        self.assertTrue(any('G3 before' in x for x in orchestration.validate(doc)))
        doc=json.loads((ROOT/'reference/orchestration.json').read_text())
        next(n for n in doc['nodes'] if n['kind']=='Verify')['when']='tier_4'
        self.assertTrue(any('unconditional Verify' in x for x in orchestration.validate(doc)))
    def test_two_incomplete_fix_attempts_wait_at_gate(self):
        rn=object.__new__(runner.Runner);rn.st=NS(orch=True,build_outcome='incomplete',retried_incomplete=False)
        rn.cur={};rn.save=lambda:None;rn.run_builder=mock.Mock(return_value=('incomplete','Check'))
        rn.hard_stop=lambda *a,**k:('hard','AwaitingGate')
        self.assertEqual(rn.build_with_retry('brief','fix',tier=2),('hard','AwaitingGate'))
        self.assertEqual(rn.run_builder.call_count,2)
        self.assertEqual(rn.run_builder.call_args.kwargs['tier'],2)
    def test_uncleared_g3_blocks_even_a_verified_head(self):
        rn=object.__new__(runner.Runner);rn.cur={'id':'merge'}
        rn.st=NS(orch={'nodes':[{'id':'g3','kind':'Gate','gate':'G3'}]},verified_sha='head',verify_verdict='PASS',g3_sha=None)
        rn.git=lambda *a:'head';rn.hard_stop=lambda *a,**k:('hard','AwaitingGate');rn.cli=mock.Mock()
        self.assertEqual(rn.node_Merge(),('hard','AwaitingGate'));rn.cli.assert_not_called()
    def test_a_confirmed_g3_removal_does_not_deadlock_merge(self):
        # C10: removing the G3 node is allowed with confirm_remove_hard_gate; the runner then has no G3 to wait on
        doc=json.loads((ROOT/'reference/orchestration.json').read_text())
        doc['nodes']=[n for n in doc['nodes'] if n['id']!='g3'];doc['confirm_remove_hard_gate']=True
        self.assertEqual(orchestration.validate(doc),[])
        rn=object.__new__(runner.Runner);rn.cur={'id':'merge'}
        rn.st=NS(orch={'nodes':doc['nodes']},verified_sha='head',verify_verdict='PASS',g3_sha=None,repo='o/r')
        rn.git=lambda *a:'head';rn.tools=NS(ci_gate=['ci-gate'])
        stops=[];rn.hard_stop=lambda *a,**k:stops.append(a[0]) or ('hard','AwaitingGate')
        rn.cli=mock.Mock(return_value=NS(code=1,out='',err=''))
        rn.node_Merge()
        self.assertFalse(any('G3' in s for s in stops),stops)
        rn.cli.assert_called()

if __name__ == '__main__': unittest.main()
