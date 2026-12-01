import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

from forgelib import render, vault
class Frontmatter(unittest.TestCase):
    def test_replacing_block_list_removes_old_items_only(self):
        text='---\nskills:\n  - old\nstatus: todo\n---\n# Body\n'
        new=render.set_frontmatter(text,{'skills':'["new"]'})
        self.assertEqual(new,'---\nskills: ["new"]\nstatus: todo\n---\n# Body\n')
        self.assertEqual(vault.split_note(new)[0]['skills'],['new'])

if __name__ == '__main__': unittest.main()
