import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

from forgelib import runner


class ChangedStatement(unittest.TestCase):
    """Astra C2 major: a scheduler-approved retry of a Fix must send the scheduler's new statement, not the previous round's."""

    def runner(self, tmp, pending):
        rn = object.__new__(runner.Runner)
        rn.dir = tmp
        rn.st = NS(tier=2, orch=None, worktree=tmp, check="true", project="p", task="T-1", tool=None, model=None, scope=None, max_turns=None,
                   pending_changed=pending, builder_family="", build_outcome="")
        rn.tools = NS(build=["build"])
        err = os.path.join(tmp, "err")
        open(err, "w").close()
        rn.cli = mock.Mock(return_value=NS(code=0, err_path=err, out=""))
        return rn

    def sent(self, rn):
        argv = rn.cli.call_args.args[1]
        return argv[argv.index("--changed") + 1] if "--changed" in argv else None

    def test_the_schedulers_new_statement_beats_the_stale_fix_round_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            rn = self.runner(tmp, "fix round 1: prompt now carries the problems")
            open(os.path.join(tmp, "changed"), "w").write("diagnosis: narrowed scope to the parser")
            rn.run_builder("p.md", "fix")
            self.assertEqual(self.sent(rn), "diagnosis: narrowed scope to the parser")
            self.assertFalse(os.path.exists(os.path.join(tmp, "changed")), "the statement is read once and removed")

    def test_without_a_scheduler_statement_the_fix_round_one_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            rn = self.runner(tmp, "fix round 1: prompt now carries the problems")
            rn.run_builder("p.md", "fix")
            self.assertEqual(self.sent(rn), "fix round 1: prompt now carries the problems")


if __name__ == "__main__":
    unittest.main()
