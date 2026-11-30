import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

import shutil
from forgelib import runner
class StableLock(unittest.TestCase):
    def test_restart_cannot_replace_lock_inode(self):
        with tempfile.TemporaryDirectory() as d:
            rd=Path(d)/'P-01';rd.mkdir()
            path=runner.lock_path(str(rd));fd=runner.acquire(path)
            try:
                inode=os.stat(path).st_ino
                shutil.rmtree(rd);rd.mkdir()
                self.assertEqual(runner.lock_path(str(rd)),path)
                self.assertEqual(os.stat(path).st_ino,inode)
                with self.assertRaises(runner.Busy):runner.acquire(path)
            finally:os.close(fd)

if __name__ == '__main__': unittest.main()
