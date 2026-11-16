"""Per-node instruction text (C6) and the Review node's reviewers and severity gate (C4, C11), as the runner uses them (slice 3a)."""
import copy, json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_runner_nodes as trn  # noqa: E402
from test_runner import TMP, fake  # noqa: E402
from forgelib import common, prompts, runner_nodes, vault  # noqa: E402

DEFAULTS = {"Doc": runner_nodes.TASK_DOC_RULES, "Brief": runner_nodes.BRIEF_RULES.rstrip("\n"), "Verify": runner_nodes.VERIFY_RULES, "PR": runner_nodes.BLAST_RULES}


def setUpModule():
    os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")


class Files(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.cfg = {"vault": {"path": self.root, "forge_dir": "Forge"}}
        os.makedirs(os.path.join(self.root, "Forge", "p"))

    def copy_path(self, node="verify"):
        return os.path.join(self.root, "Forge", "p", "Prompts", f"{node}.md")

    def test_the_global_templates_say_exactly_what_the_runner_said_before(self):
        for kind, text in DEFAULTS.items():
            self.assertEqual(prompts.body(open(prompts.global_path(kind)).read()), text, kind)

    def test_a_missing_template_falls_back_to_the_default_in_code(self):
        self.assertEqual(prompts.load(self.cfg, "p", "verify", "Verify", "IN CODE", forge_dir=self.root), "IN CODE")

    def test_the_project_copy_wins_over_the_global_template(self):
        os.makedirs(os.path.dirname(self.copy_path()))
        open(self.copy_path(), "w").write("---\ntype: prompt\n---\n\nPROJECT TEXT\n")
        self.assertEqual(prompts.load(self.cfg, "p", "verify", "Verify", "IN CODE"), "PROJECT TEXT")
        self.assertEqual(prompts.info(self.cfg, "p", "verify", "Verify")["source"], "project")
        self.assertEqual(prompts.load(self.cfg, "p", "other", "Verify", "IN CODE"), DEFAULTS["Verify"])

    def test_an_empty_project_copy_is_ignored(self):
        os.makedirs(os.path.dirname(self.copy_path()))
        open(self.copy_path(), "w").write("---\ntype: prompt\n---\n\n   \n")
        self.assertEqual(prompts.load(self.cfg, "p", "verify", "Verify", "IN CODE"), DEFAULTS["Verify"])
        self.assertEqual(prompts.info(self.cfg, "p", "verify", "Verify")["source"], "global")

    def test_a_node_id_that_walks_out_of_the_folder_reads_nothing_from_the_vault(self):
        secret = os.path.join(self.root, "Forge", "p", "secret.md")
        open(secret, "w").write("LEAK")
        for bad in ("../secret", "..", "a/b", ""):
            self.assertNotEqual(prompts.load(self.cfg, "p", bad, "Verify", "IN CODE"), "LEAK", bad)

    def test_the_first_save_creates_the_copy_and_a_second_needs_the_hash_the_page_read(self):
        sha = prompts.write(self.cfg, "p", "verify", "Verify", "FIRST\n", None)
        self.assertEqual(sha, vault.sha256_file(self.copy_path()))
        self.assertTrue(open(self.copy_path()).read().startswith("---\ntype: prompt\nnode: verify\nkind: Verify\n---\n"))
        with self.assertRaises(vault.GuardConflict):
            prompts.write(self.cfg, "p", "verify", "Verify", "SECOND", None)
        with self.assertRaises(vault.GuardConflict):
            prompts.write(self.cfg, "p", "verify", "Verify", "SECOND", "0" * 64)
        prompts.write(self.cfg, "p", "verify", "Verify", "SECOND", sha)
        self.assertEqual(prompts.load(self.cfg, "p", "verify", "Verify", "x"), "SECOND")

    def test_an_edit_keeps_the_frontmatter_a_person_added(self):
        os.makedirs(os.path.dirname(self.copy_path()))
        open(self.copy_path(), "w").write("---\ntype: prompt\ntags: [mine]\n---\nold\n")
        prompts.write(self.cfg, "p", "verify", "Verify", "new", vault.sha256_file(self.copy_path()))
        self.assertIn("tags: [mine]", open(self.copy_path()).read())

    def test_text_that_looks_like_a_secret_or_is_empty_or_huge_is_refused(self):
        self.assertIsNotNone(prompts.problems("token ghp_" + "a" * 36))
        self.assertIsNotNone(prompts.problems("   "))
        self.assertIsNotNone(prompts.problems("x" * (prompts.MAX_CHARS + 1)))
        self.assertIsNone(prompts.problems("Check the tests."))


class Reviewers(trn.Case):
    """What the runner hands bin/review: the node's families and severity gate; the gate also decides what goes to the fix prompt."""

    def fake_review(self):
        rev = fake(self.d, "rev3.py", f"""
            D = {self.d!r}
            a = sys.argv[1:]
            open(D + "/review.argv", "a").write(json.dumps(a) + "\\n")
            n = len(open(D + "/review.argv").read().splitlines())
            out = a[a.index("--out") + 1]
            os.makedirs(out, exist_ok=True)
            replies = json.load(open(D + "/review.replies")) if os.path.exists(D + "/review.replies") else []
            r = replies[min(n - 1, len(replies) - 1)] if replies else {{"findings": [], "fix_required": False}}
            json.dump({{"findings": r["findings"], "deferred": [], "prior": [], "fix_required": r["fix_required"]}}, open(out + "/findings.json", "w"))
            print("fix_required: " + ("true" if r["fix_required"] else "false") + " (blockers 0)")
        """)
        self.tools.review = [sys.executable, rev]

    def argv(self):
        return trn.lines(self.d, "review.argv")

    def doc(self, **review):
        d = copy.deepcopy(trn.full_orch())
        next(n for n in d["nodes"] if n["id"] == "review").update(review)
        return d

    def test_the_default_review_node_passes_its_families_in_order_and_no_severity_gate(self):
        self.fake_review()
        self.run_()
        a = self.argv()[0]
        self.assertEqual(a[a.index("--families") + 1], "openai,kimi,anthropic,zai")
        self.assertNotIn("--severity-gate", a)
        self.assertEqual(a[a.index("--n") + 1], "3")

    def test_the_families_and_the_gate_of_a_changed_node_reach_bin_review(self):
        self.fake_review()
        self.run_(doc=self.doc(reviewers=["kimi", "zai"], severity_gate="blocker", max_reviewers=2))
        a = self.argv()[0]
        self.assertEqual((a[a.index("--families") + 1], a[a.index("--severity-gate") + 1], a[a.index("--n") + 1]), ("kimi,zai", "blocker", "2"))

    def test_a_second_review_node_runs_with_its_own_families(self):
        self.fake_review()
        d = self.doc()
        at = [n["id"] for n in d["nodes"]].index("review") + 1
        d["nodes"].insert(at, {"id": "review2", "kind": "Review", "reviewers": ["zai"], "max_reviewers": 1, "severity_gate": "blocker"})
        self.run_(doc=d)
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertEqual([x[x.index("--families") + 1] for x in self.argv()], ["openai,kimi,anthropic,zai", "zai"])
        self.assertIn("review2", self.ids())

    def test_the_legacy_pipeline_passes_neither_option(self):
        self.fake_review()
        brief = os.path.join(self.d, "brief-legacy.md")
        open(brief, "w").write("brief\n")
        self.st = trn.runner.new_state(worktree=self.wt, task=self.task, project="rt", brief=brief, check=trn.tr.GREEN, tier=2)
        self.rd = trn.runner.run_dir("rt", self.task)
        trn.runner.Runner(self.st, self.rd, self.tools).run()
        a = self.argv()[0]
        self.assertNotIn("--families", a)
        self.assertNotIn("--severity-gate", a)

    def fix_prompt(self, gate):
        self.fake_review()
        minor = {"severity": "minor", "file": "a.py", "line": 1, "claim": "MINOR-CLAIM-TEXT", "evidence": ""}
        blocker = {"severity": "blocker", "file": "a.py", "line": 2, "claim": "BLOCKER-CLAIM-TEXT", "evidence": ""}
        trn.put(self.d, "review.replies", json.dumps([{"findings": [minor, blocker], "fix_required": True}, {"findings": [], "fix_required": False}]))
        self.run_(doc=self.doc(severity_gate=gate))
        return open(os.path.join(self.rd, "fix-1.md")).read()

    def test_the_gate_decides_which_findings_go_into_the_fix_prompt(self):
        loose = self.fix_prompt("minor")
        self.assertIn("MINOR-CLAIM-TEXT", loose)
        self.assertIn("BLOCKER-CLAIM-TEXT", loose)
        self.setUp()
        tight = self.fix_prompt("major")
        self.assertIn("BLOCKER-CLAIM-TEXT", tight)
        self.assertNotIn("MINOR-CLAIM-TEXT", tight)


class NodeText(trn.Case):
    """Edit a node's instruction text in the vault and the next run uses it (the Doc, Brief, Verify and PR nodes)."""

    def prompt_file(self, node, text):
        p = os.path.join(self.cfg["vault"]["path"], "Forge", "rt", "Prompts", f"{node}.md")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(f"---\ntype: prompt\n---\n\n{text}\n")

    def test_the_verify_node_uses_the_project_copy_and_keeps_the_fixed_verdict_line(self):
        self.prompt_file("verify", "VERIFY\nPROJECT-VERIFY-RULES: run the tests twice.")
        self.run_()
        p = open(os.path.join(self.d, "claude.verify.stdin.1")).read()
        self.assertIn("PROJECT-VERIFY-RULES", p)
        self.assertNotIn("independent verifier", p)
        self.assertIn(runner_nodes.VERDICT_LINE, p)
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)

    def test_the_default_verify_prompt_is_what_it_was_before_the_templates(self):
        self.run_()
        p = open(os.path.join(self.d, "claude.verify.stdin.1")).read()
        self.assertTrue(p.startswith(runner_nodes.VERIFY_RULES + "\n" + runner_nodes.VERDICT_LINE + "\n\n"))

    def test_the_doc_node_uses_the_project_copy(self):
        self.prompt_file("doc", "PROJECT-DOC-RULES: write it as a poem.")
        self.run_()
        p = open(os.path.join(self.d, "claude.doc.stdin.1")).read()
        self.assertTrue(p.startswith("WRITE_TASK_DOC\nPROJECT-DOC-RULES"))
        self.assertIn("## Architecture", p)
        self.assertIn("ACCEPT-CRITERIA-TEXT", p)

    def test_the_brief_node_uses_the_project_rules_and_still_adds_the_note(self):
        self.prompt_file("brief", "## Rules for this run\n\n- PROJECT-BRIEF-RULE: be kind.")
        self.run_()
        text = open(self.st.brief).read()
        self.assertIn("PROJECT-BRIEF-RULE", text)
        self.assertNotIn("Never launch another agent CLI", text)
        self.assertIn("ACCEPT-CRITERIA-TEXT", text)

    def test_the_pr_node_uses_the_project_copy_for_the_blast_radius_question(self):
        self.prompt_file("pr", "BLAST_RADIUS\nPROJECT-BLAST-RULES: name the customers.")
        self.run_()
        p = open(os.path.join(self.d, "claude.blast.stdin.1")).read()
        self.assertTrue(p.startswith("BLAST_RADIUS\nPROJECT-BLAST-RULES"))
        self.assertIn("DIFF STAT:", p)
        self.assertNotIn(trn.SECRET, p)

    def test_a_second_node_of_the_same_kind_has_its_own_prompt_file(self):
        d = copy.deepcopy(trn.full_orch())
        at = [n["id"] for n in d["nodes"]].index("verify") + 1
        d["nodes"].insert(at, {"id": "verify2", "kind": "Verify", "agent": {"model": "opus"}, "on_fail": "fix", "on_fail_after_cap": "hard_stop"})
        self.prompt_file("verify2", "VERIFY\nSECOND-VERIFIER-RULES")
        self.run_(doc=d)
        first, second = (open(os.path.join(self.d, f"claude.verify.stdin.{i}")).read() for i in (1, 2))
        self.assertIn("independent verifier", first)
        self.assertIn("SECOND-VERIFIER-RULES", second)

    def test_a_vault_that_is_down_falls_back_to_the_template_and_the_run_goes_on(self):
        self.run_(cfg=False)
        p = open(os.path.join(self.d, "claude.verify.stdin.1")).read()
        self.assertTrue(p.startswith(runner_nodes.VERIFY_RULES))
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)


if __name__ == "__main__":
    unittest.main()
