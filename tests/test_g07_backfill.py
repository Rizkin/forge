import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

from forgelib import backfill as bf
class PartialBackfill(unittest.TestCase):
    def test_a_start_without_an_end_is_completed_once(self):
        row={'ts':'x'};sid=bf.span_id_for(row);records=[{'span_id':sid,'type':'start'}];written=[]
        with mock.patch.object(bf,'ledger_files',return_value=[('P-01','unused')]), mock.patch.object(bf,'read_rows',return_value=[row]), mock.patch.object(bf,'_ts',return_value=100), mock.patch.object(bf,'_attrs',return_value={}), mock.patch.object(bf.obs,'_read_from',side_effect=lambda *a:(records,0)), mock.patch.object(bf.events,'_write',side_effect=lambda p,t,r:(written.append(r),records.append(r))), mock.patch.object(bf.events,'sanitize',side_effect=lambda a:(a,[])):
            bf._obs_backfill('demo');bf._obs_backfill('demo')
        self.assertEqual([r['type'] for r in written],['end'])

if __name__ == '__main__': unittest.main()
