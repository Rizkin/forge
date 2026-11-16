import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

from forgelib import uiroles
class RoleDiagnostics(unittest.TestCase):
    def test_unknown_body_is_not_in_public_payload(self):
        text='# Roles\n## Reviewer\nPrivate invented paragraph.\n'
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'Forge'/'demo'/'Roles.md';path.parent.mkdir(parents=True);path.write_text(text)
            out=uiroles.build({'vault':{'path':d,'forge_dir':'Forge'}},'demo',[],{'nodes':[]})
            self.assertNotIn('Private invented paragraph',str(out))
            self.assertEqual(out['unknown_lines'][0][1],'unrecognized role line')

if __name__ == '__main__': unittest.main()
