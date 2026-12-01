import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

import json, threading
from forgelib import lanes, runner
class LaneFixes(unittest.TestCase):
    def test_held_clone_is_reserved_and_resume_gets_its_own_lane(self):
        L=object.__new__(lanes.Lanes);L.lanes={};L.max_lanes=lambda:2
        L.clone_owners=lambda:{1:{'P-01'}}
        self.assertEqual(L.free_lane(),2)
        self.assertEqual(L.free_lane('P-01'),1)
        self.assertEqual(L.free_lane('P-02'),2)
    def test_a_todo_task_that_owns_the_only_clone_lane_is_launched(self):
        # Astra v2-fixes major 1: launch() asked free_lane() without the Task id, so the Task's own reservation looked taken.
        L=object.__new__(lanes.Lanes);L.lanes={};L.max_lanes=lambda:1
        L.s={'checks_failed':False,'relaunch':[],'limited':[],'refusals':{},'pending_escalations':{},'paused_tasks':[],'awaiting':[]}
        L.clone_owners=lambda:{1:{'P-01'}}
        L.tier_ok=lambda t:True
        L.start=mock.Mock(return_value=True)
        t={'id':'P-01','status':'todo','needs_user':False,'blocked_by':[],'tier':3}
        L.launch({'P-01':t})
        L.start.assert_called_once_with(t,fresh=True)
        # control: a Task that does not own the reserved lane still has to wait
        L.start.reset_mock()
        t2={'id':'P-02','status':'todo','needs_user':False,'blocked_by':[],'tier':3}
        L.launch({'P-02':t2})
        L.start.assert_not_called()
    def test_recovered_marker_cannot_suppress_second_recovery(self):
        L=object.__new__(lanes.Lanes);L.lanes={};L.s={'relaunch':[],'recovered':['P-01'],'awaiting':[],'paused_tasks':[],'pending_escalations':{}}
        L.live_runner=lambda tid:False;L.write=mock.Mock();L.hard_block=mock.Mock()
        L.recover({'P-01':{'status':'doing','needs_user':False,'lane_relaunches':1}})
        self.assertEqual(L.s['relaunch'],['P-01']);L.write.assert_called_once()
    def test_empty_successful_gate_output_becomes_missing(self):
        L=object.__new__(lanes.Lanes);L.lc={'gate_check':['fake']};L.clock=NS(now=lambda:100)
        L.project='demo';L.nvm_bin=None;L.gate_cache={};L.gate_runner=lambda *a:(0,'')
        with mock.patch.object(lanes,'child_env',return_value={}):
            self.assertEqual(L.gate_status({'id':'P-01','status':'done','data_gate':'x'})['status'],'MISSING')
    def test_blocked_adapter_does_not_starve_inbox(self):
        L=object.__new__(lanes.Lanes);release=threading.Event();served=[]
        def inbox():served.append(True);release.set()
        L.process_inbox=inbox
        with mock.patch.object(lanes,'INBOX_S',0.01):
            self.assertEqual(L.responsive_call(lambda:release.wait(1)),True)
        self.assertTrue(served)

if __name__ == '__main__': unittest.main()
