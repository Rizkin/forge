import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

from forgelib import irreversible as ir
def diff(path,lines):
    return 'diff --git a/'+path+' b/'+path+'\n--- a/'+path+'\n+++ b/'+path+'\n@@ -1,2 +1,2 @@\n'+lines+'\n'
class Irreversible(unittest.TestCase):
    def test_where_in_another_statement_does_not_excuse_delete(self):
        self.assertEqual(ir.classify(diff('db/a.sql','+DELETE FROM users;\n+SELECT * FROM users WHERE id=1;'))['verdict'],'clear')
    def test_removing_where_from_retained_delete_is_not_clean(self):
        self.assertNotEqual(ir.classify(diff('db/a.sql',' DELETE FROM users\n-WHERE expired;\n+;'))['verdict'],'clean')
    def test_split_rm_and_git_global_options(self):
        for text in ('rm -r -f /var/data','git -C repo push --force origin main'):
            self.assertEqual(ir.classify(diff('x.sh','+'+text))['verdict'],'clear')
    def test_additive_operation_does_not_hide_custom_calls(self):
        text="+op.add_column('users', value)\n+connection.execute('DELETE ' + 'FROM users')"
        self.assertEqual(ir.classify(diff('migrations/0002.py',text))['verdict'],'unclear')
    def test_one_proven_additive_call_is_still_clean(self):
        self.assertEqual(ir.classify(diff('migrations/0002.py',"+op.add_column('users', value)"))['verdict'],'clean')

if __name__ == '__main__': unittest.main()
