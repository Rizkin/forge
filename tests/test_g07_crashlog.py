import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

import contextlib, io
from forgelib import crashlog
class CrashPrivacy(unittest.TestCase):
    def test_original_hook_cannot_echo_private_exception(self):
        old=sys.excepthook;stream=io.StringIO()
        try:
            with mock.patch.object(crashlog,'record'), mock.patch.object(crashlog.signal,'signal'):
                crashlog.install('unused','P-01')
                with contextlib.redirect_stderr(stream):
                    sys.excepthook(ValueError,ValueError('invented sensitive diagnostic'),None)
            self.assertNotIn('invented sensitive diagnostic',stream.getvalue())
            self.assertIn('crashes.log',stream.getvalue())
        finally:sys.excepthook=old

if __name__ == '__main__': unittest.main()
