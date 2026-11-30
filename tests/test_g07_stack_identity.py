import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

from forgelib import stack
class ProcessIdentity(unittest.TestCase):
    def test_missing_match_future_time_and_reused_pid_are_rejected(self):
        with mock.patch.object(stack,'_children',{}), mock.patch.object(stack,'_proc_state',return_value='S'), mock.patch.object(stack,'_proc_start',return_value=99), mock.patch.object(stack,'_cmdline',return_value='expected-service'):
            self.assertFalse(stack.alive({'pid':321,'started':10**20}))
            self.assertFalse(stack.alive({'pid':321,'match':'expected-service','started':10**20,'start_ticks':98}))
            self.assertTrue(stack.alive({'pid':321,'match':'expected-service','start_ticks':99}))
    def test_dead_leader_survivors_do_not_erase_pid_record(self):
        rec={'pid':321,'match':'expected','start_ticks':1}
        with mock.patch.object(stack,'_read_pid',return_value=rec), mock.patch.object(stack,'alive',return_value=False), mock.patch.object(stack,'group_members',return_value=[322]), mock.patch.object(stack.os.path,'exists',return_value=True), mock.patch.object(stack.os,'unlink') as unlink:
            self.assertEqual(stack._stop('phoenix')['left'],1);unlink.assert_not_called()

if __name__ == '__main__': unittest.main()
