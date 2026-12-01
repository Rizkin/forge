import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

from forgelib import vault
class ReadFence(unittest.TestCase):
    def test_outside_file_link_is_not_read_or_listed(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'Forge';project=root/'demo';project.mkdir(parents=True)
            target=Path(d)/'outside.md';target.write_text('---\ntype: task\n---\n# P-01 Outside\n')
            (project/'P-01.md').symlink_to(target)
            cfg={'vault':{'path':d,'forge_dir':'Forge'}}
            with self.assertRaises(PermissionError):
                with vault.open_note(cfg,project/'P-01.md'):pass
            self.assertEqual(vault.list_notes(cfg,'demo'),[])
    def test_normal_file_still_reads(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'Forge'/'demo'/'ok.md';p.parent.mkdir(parents=True);p.write_text('safe')
            cfg={'vault':{'path':d,'forge_dir':'Forge'}}
            self.assertEqual(vault.read_text(cfg,p),'safe')

if __name__ == '__main__': unittest.main()
