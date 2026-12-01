import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

import io, json
from forgelib import local_llm as ll, lanechores as chores, lanes
class ChoreFixes(unittest.TestCase):
    def test_remote_url_and_redirects_are_refused(self):
        self.assertFalse(ll.settings({'local_llm':{'url':'https://example.invalid'}})['enabled'])
        with self.assertRaises(Exception):ll._NoRedirect().redirect_request(None,None,302,'',{},'https://example.invalid')
        with self.assertRaises(ValueError):ll._local_json('https://example.invalid/api/chat',1,{})
    def test_proxy_is_disabled_and_oversize_response_is_rejected(self):
        response=io.BytesIO(b'x'*(ll.RESPONSE_MAX+1))
        with mock.patch.object(ll.urllib.request,'build_opener',return_value=NS(open=lambda *a,**k:response)) as factory:
            with self.assertRaises(ValueError):ll._local_json('http://127.0.0.1:11434/api/chat',1,{})
            self.assertEqual(factory.call_args.args[0].proxies,{})
    def test_invented_quota_time_cannot_ground_itself(self):
        text='Allowance becomes available again at 19:00 UTC.'
        self.assertIsNone(chores.grounded_reset(text,{'reset':'10:01','zone':'UTC'}))
        self.assertEqual(chores.grounded_reset(text,{'reset':'19:00','zone':'UTC'}),'resets 19:00 (UTC)')
        self.assertIsNone(chores.grounded_reset('resets at 9',{'reset':'09:00','zone':None}))
    def test_iana_timezone_survives_extraction(self):
        self.assertEqual(chores.grounded_reset('reset time 2:30 pm Asia/Kolkata',{'reset':'14:30','zone':'Asia/Kolkata'}),'resets 14:30 (Asia/Kolkata)')
    def test_status_rejects_secrets_quotes_and_wrong_round(self):
        with mock.patch.object(ll.common,'redact',return_value='redacted'):
            self.assertIsNot(ll.check_status_line({'line':'P-01 Build invented-canary'},task='P-01',stage='Build'),True)
        self.assertIsNot(ll.check_status_line({'line':'P-01 Build "ok"'},task='P-01',stage='Build'),True)
        self.assertIsNot(ll.check_status_line({'line':'P-01 Build, fix round 1'},task='P-01',stage='Build',fix_round=2),True)
    def test_held_and_stale_facts_reach_the_model_and_fallback(self):
        captured=[]
        def fake(name,prompt,**kw):captured.append(prompt);return None,'template'
        with mock.patch.object(chores.local_llm,'chore',side_effect=fake):
            line,_=chores.status_line('P-01','AwaitingGate',3,stale=True,hb_age_s=601)
        self.assertIn('State: awaiting_gate',captured[0]);self.assertNotIn('State: running',captured[0])
        self.assertIn('Stale: true',captured[0]);self.assertIn('601',captured[0]);self.assertIn('STALE',line)
        self.assertEqual(chores.runner_state('Paused'),'paused')
    def test_stale_transition_invalidates_scheduler_status_cache(self):
        from forgelib import uispool
        L=object.__new__(lanes.Lanes);L.project='demo';L.cfg={};L.status_lines={};L.rundir=lambda t:'unused';L.clock=NS(now=lambda:1000)
        span={'end':None,'attrs':{'forge.hb':1},'hb':999}
        with mock.patch.object(lanes.runner,'load_state',return_value=NS(stage='build',fix_round=0)), mock.patch.object(uispool,'spool_tasks',return_value={'P-01':{'spans':{'s':span}}}), mock.patch.object(chores,'status_line',side_effect=lambda *a,**k:('STALE' if k['stale'] else 'fresh','template')):
            self.assertEqual(L.status_line('P-01',1)[0],'fresh')
            span['hb']=300
            self.assertEqual(L.status_line('P-01',1)[0],'STALE')

if __name__ == '__main__': unittest.main()
