import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-build-test-")
os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH"):
    os.environ.pop(k, None)
sys.path.insert(0, BIN)
from forgelib import common, ledger  # noqa: E402

# bin/build's gates read the config and fail closed (forgelib/gates.py): like a real forge run, every build here has a vault.
VAULT = os.path.join(TMP, "vault")
os.makedirs(os.path.join(VAULT, "Forge"), exist_ok=True)
VAULT_CFG = os.path.join(TMP, "vault-config.toml")
with open(VAULT_CFG, "w") as f:
    f.write(f'[vault]\npath = "{VAULT}"\nforge_dir = "Forge"\n')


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
                          capture_output=True, text=True, env=env or dict(os.environ, FORGE_CONFIG=VAULT_CFG), timeout=90)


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
        self.assertNotIn("fix-round cap", build(repo("T-two"), "T-two", "--phase", "fix", "--changed", "narrowed to the failing test").stderr)

    def test_new_build_after_the_cap_runs(self):
        fix_rounds("T-new", 5)
        self.assertNotIn("fix-round cap", build(repo("T-new"), "T-new", "--phase", "build").stderr)


class ChangeBeforeRetry(unittest.TestCase):
    """C2: a retry (a fix round, or any run after the first attempt) is allowed only when the run states what changed."""

    def seeded(self, task, changed="", att=1, phase="build"):
        ledger.log(phase, "builder:tier2", "cli:claude-on-zai", model="glm-5.3", project="bp", task=task, attempt=att, outcome="fail",
                   att_type="build" if att == 1 and phase == "build" else "retry", changed=changed)

    def test_a_fix_round_without_a_stated_change_is_refused_and_nothing_starts(self):
        r = build(repo("T-nc1"), "T-nc1", "--phase", "fix")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("RETRY REFUSED", r.stderr)
        self.assertIn("--changed", r.stderr)
        self.assertNotIn("cmd:", r.stdout)

    def test_a_second_build_attempt_without_a_stated_change_is_refused(self):
        self.seeded("T-nc2")
        r = build(repo("T-nc2"), "T-nc2")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("RETRY REFUSED", r.stderr)

    def test_the_first_attempt_needs_no_stated_change(self):
        r = build(repo("T-nc3"), "T-nc3")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_stated_change_lets_the_retry_run(self):
        self.seeded("T-nc4")
        for text in ("new evidence: test_x fails on an empty list", "narrowed scope to bin/calc only", "added context: the API returns 404"):
            r = build(repo("T-nc4"), "T-nc4", "--changed", text)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_empty_or_placeholder_change_is_no_change(self):
        self.seeded("T-nc5")
        for text in ("", "   ", "none", "N/A", "no change", "same", "-", "unchanged."):
            r = build(repo("T-nc5"), "T-nc5", "--changed", text)
            self.assertEqual(r.returncode, 1, (text, r.stderr))
            self.assertIn("RETRY REFUSED", r.stderr)

    def test_the_same_statement_as_the_last_attempt_is_no_change(self):
        self.seeded("T-nc6", changed="added context: the API returns 404")
        r = build(repo("T-nc6"), "T-nc6", "--changed", "Added context: the API returns 404 ")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("repeats", r.stderr)

    def test_the_fix_round_cap_keeps_its_own_wording_and_comes_first(self):
        fix_rounds("T-nc7", 3)
        r = build(repo("T-nc7"), "T-nc7", "--phase", "fix")
        self.assertIn("fix-round cap", r.stderr)
        self.assertNotIn("RETRY REFUSED", r.stderr)

    def test_adhoc_runs_are_exempt(self):
        r = build(repo(), "adhoc-1", "--phase", "fix")
        self.assertEqual(r.returncode, 0, r.stderr)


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
        r = build(repo("T-4r"), "T-4r", tier=4, env=dict(os.environ, FORGE_RALPH="1", FORGE_CONFIG=VAULT_CFG))
        self.assertEqual(r.returncode, 0, r.stderr)
        for s in ("ANTHROPIC_MODEL=glm-4.5-air", "CLAUDE_CODE_MAX_OUTPUT_TOKENS=32768", "CLAUDE_CODE_MAX_CONTEXT_TOKENS=131072"):
            self.assertIn(s, r.stdout)
        self.assertIn("builder_family: zai", r.stderr)


class WorkClass(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.vault = os.path.join(self.root, "vault")
        os.makedirs(os.path.join(self.vault, "Forge", "bp"))
        self.config = os.path.join(self.root, "config.toml")
        with open(self.config, "w") as f:
            f.write('[vault]\npath = "%s"\nforge_dir = "Forge"\n' % self.vault)
        self.env = dict(os.environ, FORGE_CONFIG=self.config)

    def note(self, task, front):
        with open(os.path.join(self.vault, "Forge", "bp", task + ".md"), "w") as f:
            f.write("---\ntype: task\n%s---\nbody\n" % front)

    def fix(self, task, used, env=None):
        fix_rounds(task, used)
        return build(repo(task), task, "--phase", "fix", tier=1, env=env or self.env)

    def test_spike_refuses_the_second_fix_round(self):
        self.note("T-sp", "work_class: spike\n")
        r = self.fix("T-sp", 1)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("fix-round cap", r.stderr)
        self.assertIn("spike", r.stderr)
        self.assertIn("cap 1", r.stderr)

    def test_spike_allows_its_first_fix_round(self):
        self.note("T-sp0", "work_class: spike\n")
        self.assertNotIn("fix-round cap", self.fix("T-sp0", 0).stderr)

    def test_quotes_and_a_trailing_comment_are_ignored(self):
        self.note("T-spq", 'work_class: "spike"  # decision only\n')
        self.assertIn("fix-round cap", self.fix("T-spq", 1).stderr)

    def test_no_field_means_production_and_refuses_the_fourth(self):
        self.note("T-pr", "status: todo\n")
        r = self.fix("T-pr", 3)
        self.assertIn("fix-round cap", r.stderr)
        self.assertIn("production", r.stderr)
        self.assertIn("cap 3", r.stderr)

    def test_production_allows_a_second_fix_round(self):
        self.note("T-pr2", "work_class: production\n")
        self.assertNotIn("fix-round cap", self.fix("T-pr2", 1).stderr)

    def test_an_unreadable_vault_still_caps_at_production_and_refuses_at_g1(self):
        """work_class fails open to production when the vault cannot be read, but the G1 gate (C7) fails closed."""
        with open(self.config, "w") as f:
            f.write("[roles]\n")
        r = self.fix("T-nv", 1)
        self.assertNotIn("fix-round cap", r.stderr)
        self.assertIn("G1 prior art", r.stderr)  # the build no longer runs ungated
        r = self.fix("T-nv2", 3)
        self.assertIn("fix-round cap", r.stderr)  # the cap fires first: production, the fail-open default
        self.assertIn("production", r.stderr)

    def test_max_fix_rounds(self):
        from forgelib import gates
        self.assertEqual((gates.max_fix_rounds("production"), gates.max_fix_rounds("spike"), gates.max_fix_rounds("odd"), gates.max_fix_rounds(None)), (3, 1, 3, 3))


FAKE_GH = '#!/bin/sh\necho \'{"login":"t","id":1,"name":"t"}\'\n'
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_DIR"]
n = len(open(os.path.join(d, "calls.jsonl")).read().splitlines()) if os.path.exists(os.path.join(d, "calls.jsonl")) else 0
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
plan = json.load(open(os.path.join(d, "plan.json")))
step = plan[min(n, len(plan) - 1)]
if step.get("touch"):
    open(step["touch"], "w").write("x")
print(json.dumps({"type": "system", "subtype": "init", "session_id": "sess-1"}))
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "working"}]}}))
res = {"cut": {"subtype": "error_max_turns", "is_error": True, "result": None, "session_id": "sess-1", "num_turns": 3},
       "ok": {"subtype": "success", "is_error": False, "result": "done", "session_id": "sess-1", "num_turns": 2},
       "fail": {"subtype": "error_during_execution", "is_error": True, "result": "boom", "session_id": "sess-1", "num_turns": 1}}[step["result"]]
if step.get("text"):
    res["result"] = step["text"]
print(json.dumps({"type": "result", "usage": {"input_tokens": 10, "output_tokens": 5}, **res}))
sys.exit(step.get("rc", 0))
'''


class TurnLimit(unittest.TestCase):
    def run_build(self, task, plan, *extra, tier=1, env_extra=None, dry=False):
        fake = tempfile.mkdtemp(dir=TMP)
        for name, body in (("gh", FAKE_GH), ("claude", FAKE_CLAUDE)):
            p = os.path.join(fake, name)
            with open(p, "w") as f:
                f.write(body)
            os.chmod(p, 0o755)
        with open(os.path.join(fake, "plan.json"), "w") as f:
            json.dump(plan, f)
        env = dict(os.environ, FORGE_CONFIG=VAULT_CFG, PATH=fake + os.pathsep + os.environ["PATH"], FAKE_DIR=fake, **(env_extra or {}))
        wt = repo(task)
        r = subprocess.run([sys.executable, os.path.join(BIN, "build"), "--tier", str(tier), "--worktree", wt, "--prompt", "do it",
                            "--project", "bp", "--task", task, *(["--dry"] if dry else []), *extra],
                           capture_output=True, text=True, env=env, timeout=90, cwd=wt)
        calls = []
        if os.path.exists(os.path.join(fake, "calls.jsonl")):
            calls = [json.loads(l) for l in open(os.path.join(fake, "calls.jsonl")).read().splitlines()]
        rows = [l for l in ledger.read("bp", task) if str(l.get("role", "")).startswith("builder")]
        return r, calls, rows

    def test_turn_limit_then_success_on_resume(self):
        r, calls, rows = self.run_build("T-r1", [{"result": "cut", "rc": 1}, {"result": "ok"}])
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("--resume", calls[0])
        self.assertEqual(calls[1][calls[1].index("--resume") + 1], "sess-1")
        self.assertTrue(calls[1][calls[1].index("-p") + 1].startswith("Continue."))
        self.assertEqual([x["outcome"] for x in rows], ["resumed", "pass"])
        self.assertEqual(len({x["attempt"] for x in rows}), 1)
        self.assertTrue(rows[0]["reason"].startswith("turn limit"))
        self.assertIn("turn limit reached after 3 turns", r.stdout)
        self.assertIn("resuming the session", r.stdout)

    def test_turn_limit_with_green_check_passes_without_resume(self):
        r, calls, rows = self.run_build("T-r2", [{"result": "cut", "rc": 1, "touch": "done.txt"}, {"result": "ok"}],
                                        "--check", "test -f done.txt")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(len(calls), 1)
        self.assertEqual([(x["outcome"], x["reason"]) for x in rows], [("pass", "turn limit; check green")])

    def test_turn_limit_twice_exits_76(self):
        r, calls, rows = self.run_build("T-r3", [{"result": "cut", "rc": 1}])
        self.assertEqual(r.returncode, 76, r.stderr + r.stdout)
        self.assertEqual(len(calls), 2)
        self.assertEqual([x["outcome"] for x in rows], ["resumed", "fail"])
        self.assertTrue(rows[-1]["reason"].startswith("turn limit"))
        self.assertEqual(len({x["attempt"] for x in rows}), 1)

    def test_ralph_never_resumes(self):
        r, calls, rows = self.run_build("T-r4", [{"result": "cut", "rc": 1}, {"result": "ok"}], env_extra={"FORGE_RALPH": "1"})
        self.assertEqual(len(calls), 1)
        self.assertEqual(r.returncode, 76)
        self.assertEqual([x["outcome"] for x in rows], ["fail"])
        self.assertTrue(rows[0]["reason"].startswith("turn limit"))

    def test_clean_exit_with_failing_check_fails(self):
        r, calls, rows = self.run_build("T-r5", [{"result": "ok"}], "--check", "false")
        self.assertEqual(r.returncode, 1, r.stderr + r.stdout)
        self.assertEqual(len(calls), 1)
        self.assertEqual([(x["outcome"], x["reason"]) for x in rows], [("fail", "check failed")])

    def test_other_error_with_green_check_passes(self):
        r, calls, rows = self.run_build("T-r6", [{"result": "fail", "rc": 7}], "--check", "true")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual([(x["outcome"], x["reason"]) for x in rows], [("pass", "exit 7; check green")])

    def test_other_error_without_check_still_fails_with_its_code(self):
        r, calls, rows = self.run_build("T-r7", [{"result": "fail", "rc": 7}])
        self.assertEqual(r.returncode, 7)
        self.assertEqual(len(calls), 1)
        self.assertEqual([(x["outcome"], x["reason"]) for x in rows], [("fail", "exit 7")])

    def test_default_turns_are_40_outside_tier2(self):
        r, _, _ = self.run_build("T-r8", [{"result": "ok"}], dry=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--max-turns 40", r.stdout)

    @unittest.skipUnless(common.load_secrets().get("ZAI_API_TOKEN"), "needs ZAI_API_TOKEN for the dry route")
    def test_tier2_default_is_80_turns_and_an_explicit_value_wins(self):
        r, _, _ = self.run_build("T-r9", [{"result": "ok"}], tier=2, dry=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--max-turns 80", r.stdout)
        r, _, _ = self.run_build("T-r10", [{"result": "ok"}], "--max-turns", "3", tier=2, dry=True)
        self.assertIn("--max-turns 3 ", r.stdout)

    def test_every_builder_prompt_carries_the_decision_rights(self):
        from forgelib import rights
        _, calls, _ = self.run_build("T-cr0", [{"result": "ok"}])
        self.assertIn(rights.RULE, calls[0][calls[0].index("-p") + 1])

    def test_a_change_request_stops_the_build_even_with_green_tests(self):
        ask = "I built the summary.\n\nCHANGE REQUEST: the report needs a median column, which changes acceptance example E2"
        r, calls, rows = self.run_build("T-cr1", [{"result": "ok", "text": ask, "touch": "done.txt"}], "--check", "test -f done.txt")
        self.assertEqual(r.returncode, 78, r.stderr + r.stdout)
        self.assertIn("HARD: change request from the builder: the report needs a median column", r.stderr)
        self.assertEqual(len(calls), 1)
        self.assertEqual([x["outcome"] for x in rows], ["fail"])
        self.assertTrue(rows[0]["reason"].startswith("change request: the report needs a median column"))

    def test_a_change_request_is_not_resumed_at_the_turn_limit(self):
        r, calls, _ = self.run_build("T-cr2", [{"result": "cut", "rc": 1, "text": "**CHANGE REQUEST:** split this Task"}, {"result": "ok"}])
        self.assertEqual(r.returncode, 78, r.stderr + r.stdout)
        self.assertEqual(len(calls), 1)

    def test_mentioning_change_requests_mid_line_is_not_one(self):
        r, _, rows = self.run_build("T-cr3", [{"result": "ok", "text": "No CHANGE REQUEST: needed, all inside the boundary."}])
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual([x["outcome"] for x in rows], ["pass"])

    def test_builder_cannot_launch_another_agent_cli(self):
        """A builder that starts opencode, codex, kimi... runs outside the lane caps, the usage ledger and review."""
        _, calls, _ = self.run_build("T-guard", [{"result": "ok"}])
        argv = calls[0]
        denied = argv[argv.index("--disallowedTools") + 1:]
        clis = ["opencode", "cmd", "command-code", "codex", "claude", "claude-zai", "kimi", "pi"]
        for cli in clis:
            for launcher in ("", "uv run ", "npx ", "bunx ", "bun x ", "uvx "):
                self.assertIn(f"Bash({launcher}{cli}:*)", denied)
            # a full path (~/.nvm/versions/node/*/bin/<cli>) is matched by a leading wildcard: Bash rules take `*` anywhere
            self.assertIn(f"Bash(*/{cli}:*)", denied)
            self.assertIn(f"Bash(*/{cli})", denied)
        self.assertIn("Bash(git push:*)", denied)


if __name__ == "__main__":
    unittest.main()
