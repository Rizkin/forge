import os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-build-test-")
os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH"):
    os.environ.pop(k, None)
sys.path.insert(0, BIN)
from forgelib import common, ledger  # noqa: E402


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True)


def repo(doc_for=None):
    """A clone whose Task branch is pushed to a bare remote, optionally carrying docs/forge/<task>.md."""
    root = tempfile.mkdtemp(dir=TMP)
    remote, wt = os.path.join(root, "remote.git"), os.path.join(root, "wt")
    git(root, "init", "-q", "--bare", remote)
    git(root, "clone", "-q", remote, wt)
    git(wt, "checkout", "-q", "-b", "forge/T-1")
    name = os.path.join("docs", "forge", doc_for + ".md") if doc_for else "README.md"
    os.makedirs(os.path.dirname(os.path.join(wt, name)) or wt, exist_ok=True)
    with open(os.path.join(wt, name), "w") as f:
        f.write("# doc\n")
    git(wt, "add", "-A")
    git(wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    git(wt, "push", "-q", "-u", "origin", "forge/T-1")
    return wt


def build(wt, task, *extra, tier=2, env=None):
    return subprocess.run([sys.executable, os.path.join(BIN, "build"), "--tier", str(tier), "--worktree", wt, "--prompt", "x",
                           "--dry", "--project", "bp", "--task", task, *extra],
                          capture_output=True, text=True, env=env or dict(os.environ), timeout=90)


def fix_rounds(task, n):
    for i in range(1, n + 1):
        ledger.log("fix", "builder:tier2", "cli:claude-on-zai", model="glm-5.3", project="bp", task=task, attempt=i)


class FixRoundCap(unittest.TestCase):
    def test_fourth_fix_round_is_refused_with_next_steps(self):
        fix_rounds("T-cap", 3)
        r = build(repo("T-cap"), "T-cap", "--phase", "fix")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("fix-round cap", r.stderr)
        self.assertIn("verifier", r.stderr)

    def test_third_fix_round_runs(self):
        fix_rounds("T-two", 2)
        self.assertNotIn("fix-round cap", build(repo("T-two"), "T-two", "--phase", "fix").stderr)

    def test_new_build_after_the_cap_runs(self):
        fix_rounds("T-new", 5)
        self.assertNotIn("fix-round cap", build(repo("T-new"), "T-new", "--phase", "build").stderr)


class TaskDocGate(unittest.TestCase):
    def test_build_refuses_until_the_task_doc_is_pushed(self):
        r = build(repo(), "T-doc")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("docs/forge/T-doc.md", r.stderr)

    def test_pushed_task_doc_lets_the_build_run(self):
        self.assertNotIn("docs/forge/", build(repo("T-ok"), "T-ok").stderr)

    def test_committed_but_unpushed_doc_is_refused(self):
        wt = repo()
        os.makedirs(os.path.join(wt, "docs", "forge"))
        with open(os.path.join(wt, "docs", "forge", "T-local.md"), "w") as f:
            f.write("# doc\n")
        git(wt, "add", "-A")
        git(wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "doc")
        self.assertIn("docs/forge/T-local.md", build(wt, "T-local").stderr)

    def test_adhoc_runs_need_no_doc(self):
        self.assertNotIn("docs/forge/", build(repo(), "adhoc-2026-11-14").stderr)


class TaskDocProtection(unittest.TestCase):
    def commit_removal(self, wt, path):
        git(wt, "rm", "-q", path)
        git(wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "rm doc")

    def test_doc_intact_until_a_builder_deletes_it(self):
        from forgelib import gates
        wt = repo("T-keep")
        self.assertTrue(gates.doc_intact(wt, "bp", "T-keep"))
        self.commit_removal(wt, "docs/forge/T-keep.md")
        self.assertFalse(gates.doc_intact(wt, "bp", "T-keep"))

    def test_adhoc_runs_have_no_doc_to_protect(self):
        from forgelib import gates
        self.assertTrue(gates.doc_intact(repo(), "bp", "adhoc-2026-11-14"))

    def test_judge_diff_leaves_out_the_task_doc(self):
        wt = repo("T-diff")
        git(wt, "checkout", "-q", "-b", "work")
        with open(os.path.join(wt, "docs", "forge", "T-diff.md"), "a") as f:
            f.write("edited\n")
        with open(os.path.join(wt, "app.py"), "w") as f:
            f.write("x = 1\n")
        git(wt, "add", "-A")
        git(wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "work")
        diff, skipped = common.get_diff("forge/T-1", cwd=wt, skip=("docs/forge/T-diff.md",))
        self.assertIn("app.py", diff)
        self.assertNotIn("docs/forge/T-diff.md", diff)
        self.assertIn("docs/forge/T-diff.md", skipped)


class Tier4(unittest.TestCase):
    def test_tier4_runs_only_inside_ralph(self):
        r = build(repo("T-4"), "T-4", tier=4)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("bin/ralph", r.stderr)

    @unittest.skipUnless(common.load_secrets().get("ZAI_API_TOKEN"), "needs ZAI_API_TOKEN for the dry route")
    def test_tier4_route_is_air_with_its_window_caps(self):
        r = build(repo("T-4r"), "T-4r", tier=4, env=dict(os.environ, FORGE_RALPH="1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        for s in ("ANTHROPIC_MODEL=glm-4.5-air", "CLAUDE_CODE_MAX_OUTPUT_TOKENS=32768", "CLAUDE_CODE_MAX_CONTEXT_TOKENS=131072"):
            self.assertIn(s, r.stdout)
        self.assertIn("builder_family: zai", r.stderr)


if __name__ == "__main__":
    unittest.main()
