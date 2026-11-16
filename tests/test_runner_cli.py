"""bin/runner's command line: refusals, status, the gate answer, the pause flag. The runs themselves are in test_runner*.py."""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
RUNNER = os.path.join(HERE, "..", "bin", "runner")
STATE = tempfile.mkdtemp(prefix="forge-runner-cli-")
os.environ["FORGE_STATE_DIR"] = STATE
from forgelib import runner  # noqa: E402


def setUpModule():
    os.environ["FORGE_STATE_DIR"] = STATE


def cli(*args, cfg=None):
    env = dict(os.environ, FORGE_STATE_DIR=STATE, FORGE_CONFIG=cfg or os.path.join(STATE, "none.toml"))
    return subprocess.run([sys.executable, RUNNER, *args], capture_output=True, text=True, env=env)


def waiting(task, stage="AwaitingGate"):
    wt = tempfile.mkdtemp(dir=STATE)
    subprocess.run(["git", "init", "-q", "-b", "main", wt], check=True)
    subprocess.run(["git", "-C", wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"], check=True)
    st = runner.new_state(worktree=wt, task=task, project="cli", brief="", check="true", tier=2,
                          orch={"v": 1, "nodes": [{"id": "build", "kind": "Build"}, {"id": "verify", "kind": "Verify"}]})
    st.stage, st.held_at = stage, "verify"
    if stage == "AwaitingGate":
        st.gate = {"gate": "hard_stop", "node": "verify", "summary": "x", "on_approve": "verify", "reset": {"fix_round": 0}, "decision": None}
    rd = runner.run_dir("cli", task)
    runner.Runner(st, rd).save()
    return rd


class Cli(unittest.TestCase):
    def test_the_watch_pr_stand_in_is_read_from_the_environment(self):
        old = os.environ.get("FORGE_WATCH_PR_CMD")
        try:
            os.environ["FORGE_WATCH_PR_CMD"] = "python3 /x/fake watch.py"
            self.assertEqual(runner.Tools().watch_pr, ["python3", "/x/fake", "watch.py"])
            del os.environ["FORGE_WATCH_PR_CMD"]
            self.assertTrue(runner.Tools().watch_pr[0].endswith("watch-pr"))
        finally:
            if old is not None:
                os.environ["FORGE_WATCH_PR_CMD"] = old

    def test_run_needs_a_brief_when_the_pipeline_has_no_brief_node(self):
        r = cli("run", "--worktree", STATE, "--project", "cli", "--task", "c-1", "--check", "true", "--tier", "2", "--legacy")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--brief is required", r.stderr)

    def test_run_refuses_an_invalid_orchestration_with_the_reasons(self):
        cfgdir = tempfile.mkdtemp(dir=STATE)
        vault = os.path.join(cfgdir, "v")
        os.makedirs(os.path.join(vault, "Forge", "cli"))
        open(os.path.join(vault, "Forge", "cli", "Orchestration.md"), "w").write(
            '---\ntype: orchestration\nproject: cli\n---\n```forge-orchestration\n{"v": 1, "nodes": [{"id": "x", "kind": "Nope"}]}\n```\n')
        cfg = os.path.join(cfgdir, "c.toml")
        open(cfg, "w").write(f'[vault]\npath = "{vault}"\nforge_dir = "Forge"\n')
        r = cli("run", "--worktree", STATE, "--project", "cli", "--task", "c-2", "--check", "true", "--tier", "2", cfg=cfg)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not valid", r.stderr)

    def test_status_reports_the_held_stage_and_the_gate(self):
        waiting("c-3")
        out = json.loads(cli("status", "--project", "cli", "--task", "c-3").stdout)
        self.assertEqual((out["stage"], out["gate"]["gate"]), ("AwaitingGate", "hard_stop"))

    def test_gate_records_the_answer_only_while_waiting_at_a_gate(self):
        rd = waiting("c-4")
        self.assertEqual(cli("gate", "--project", "cli", "--task", "c-4", "--decision", "approve").returncode, 0)
        self.assertEqual(runner.load_state(rd).gate["decision"], "approve")
        waiting("c-5", stage="Paused")
        r = cli("gate", "--project", "cli", "--task", "c-5", "--decision", "approve")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not waiting at a gate", r.stderr)

    def test_pause_and_unpause_toggle_the_flag_the_runner_checks(self):
        rd = waiting("c-6", stage="Paused")
        flag = os.path.join(rd, "pause")
        cli("pause", "--project", "cli", "--task", "c-6")
        self.assertTrue(os.path.exists(flag))
        cli("unpause", "--project", "cli", "--task", "c-6")
        self.assertFalse(os.path.exists(flag))

    def test_exit_codes_for_held_runs(self):
        rd = waiting("c-7", stage="Paused")
        open(os.path.join(rd, "pause"), "w").close()
        self.assertEqual(cli("resume", "--project", "cli", "--task", "c-7").returncode, 4)
        rd = waiting("c-8")
        self.assertEqual(cli("resume", "--project", "cli", "--task", "c-8").returncode, 5)


if __name__ == "__main__":
    unittest.main()
