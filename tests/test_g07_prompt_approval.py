import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

import hashlib
from forgelib import prompts
class PromptApproval(unittest.TestCase):
    def test_after_g2_saving_does_not_change_active_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'Forge'/'demo'/'Prompts';root.mkdir(parents=True)
            live=root/'verify.md';live.write_text('---\ntype: prompt\n---\n\nOld instructions\n')
            cfg={'vault':{'path':d,'forge_dir':'Forge'}}
            sha=hashlib.sha256(live.read_bytes()).hexdigest()
            with mock.patch.object(prompts.orch,'load',return_value={'approved':{'approved_hash':'approved'}}):
                code,obj=prompts.save(cfg,'demo','verify','Verify','New instructions',sha)
            self.assertEqual(code,200);self.assertTrue(obj['pending'])
            self.assertIn('Old instructions',live.read_text())
            req={'decision':'apply','pending_sha':obj['pending_sha']}
            self.assertEqual(prompts.decide(cfg,'demo','verify','Verify',req)[0],400)
            req['confirmed']=True
            self.assertEqual(prompts.decide(cfg,'demo','verify','Verify',req)[0],200)
            self.assertIn('New instructions',live.read_text())
    def test_changed_active_copy_refuses_pending_apply(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'Forge'/'demo'/'Prompts';root.mkdir(parents=True)
            live=root/'verify.md';live.write_text('Old instructions')
            cfg={'vault':{'path':d,'forge_dir':'Forge'}}
            sha=hashlib.sha256(live.read_bytes()).hexdigest()
            with mock.patch.object(prompts.orch,'load',return_value={'approved':{'approved_hash':'ok'}}):
                _,obj=prompts.save(cfg,'demo','verify','Verify','Candidate',sha)
            live.write_text('Concurrent instructions')
            with self.assertRaises(prompts.vault.GuardConflict):
                prompts.decide(cfg,'demo','verify','Verify',{'decision':'apply','confirmed':True,'pending_sha':obj['pending_sha']})
            self.assertEqual(live.read_text(),'Concurrent instructions')

if __name__ == '__main__': unittest.main()
