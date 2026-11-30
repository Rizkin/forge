"""C12 (spec): when the target repo is forge itself, preflight must use the pinned copy or refuse. The pin check alone looked
at the live copy for every project and only warned until a tag existed, so a forge target passed preflight."""
import os, subprocess, sys, tempfile, unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
os.environ["FORGE_STATE_DIR"] = tempfile.mkdtemp(prefix="forge-dogfood-test-")
sys.path.insert(0, BIN)
from forgelib import checks  # noqa: E402


def git(d, *a):
    subprocess.run(["git", "-C", d, *a], check=True, capture_output=True)


class DogfoodTarget(unittest.TestCase):
    def make(self, tag=True):
        live = tempfile.mkdtemp(prefix="forge-live-")
        git(live, "init", "-q")
        open(os.path.join(live, "SKILL.md"), "w").write("forge\n")
        git(live, "add", ".")
        git(live, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "pin")
        if tag:
            git(live, "tag", "forge-stable")
        wt = os.path.join(tempfile.mkdtemp(prefix="forge-wt-"), "work")
        git(live, "worktree", "add", "-q", "-b", "feat", wt)
        return live, wt

    def run_pin(self, live, running, repo):
        ctx = SimpleNamespace(cfg={}, mode="full", project=None, repo=repo)
        with mock.patch.object(checks.common, "LIVE_FORGE", live), mock.patch.object(checks.common, "FORGE", running):
            results, _ = checks.run(ctx, only={"live-forge-pinned"})
        return results

    def test_a_forge_target_with_no_pin_is_refused(self):
        live, wt = self.make(tag=False)
        r = self.run_pin(live, live, wt)
        self.assertEqual(checks.status(r)[:2], ("red", ["live-forge-pinned"]))
        self.assertIn("forge itself", r["live-forge-pinned"]["detail"])

    def test_a_forge_target_run_from_the_copy_a_task_edits_is_refused(self):
        live, wt = self.make()
        r = self.run_pin(live, wt, wt)
        self.assertEqual(checks.status(r)[:2], ("red", ["live-forge-pinned"]))
        self.assertIn("pinned copy", r["live-forge-pinned"]["detail"])

    def test_a_forge_target_that_is_the_pinned_copy_itself_is_refused(self):
        live, wt = self.make()
        r = self.run_pin(live, live, live)
        self.assertEqual(checks.status(r)[:2], ("red", ["live-forge-pinned"]))

    def test_a_forge_target_run_from_the_clean_pinned_copy_passes(self):
        live, wt = self.make()
        r = self.run_pin(live, live, wt)
        self.assertEqual(checks.status(r), ("green", [], []))

    def test_another_project_with_no_pin_still_only_warns(self):
        live, _ = self.make(tag=False)
        other = tempfile.mkdtemp(prefix="other-repo-")
        git(other, "init", "-q")
        r = self.run_pin(live, live, other)
        self.assertEqual(checks.status(r), ("amber", [], ["live-forge-pinned"]))

    def test_preflight_keeps_the_target_repo_in_machine_only_mode(self):
        live, wt = self.make()
        cfg = os.path.join(tempfile.mkdtemp(prefix="forge-cfg-"), "config.toml")
        open(cfg, "w").write("")
        env = dict(os.environ, FORGE_LIVE=live, FORGE_PREFLIGHT_TEST="1", FORGE_CONFIG=cfg,
                   FORGE_STATE_DIR=tempfile.mkdtemp(prefix="forge-st-"))
        # the running copy is this checkout, not the pinned live copy, so a forge target must be refused
        r = subprocess.run([sys.executable, os.path.join(BIN, "checks"), "--machine-only", "--no-walkthrough", "--only",
                            "live-forge-pinned", "--repo", os.path.join(HERE, "..")],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("forge itself", r.stdout)


if __name__ == "__main__":
    unittest.main()
