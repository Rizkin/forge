import copy, json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
sys.path.insert(0, BIN)
from forgelib import common, orchestration as orch  # noqa: E402

TMP = tempfile.mkdtemp(prefix="forge-orch-test-")
DEFAULT = os.path.join(HERE, "..", "reference", "orchestration.json")


def base():
    with open(DEFAULT) as f:
        return json.load(f)


def node(doc, nid):
    return next(n for n in doc["nodes"] if n["id"] == nid)


def refusals(doc):
    return orch.validate(doc)


def has(rs, *words):
    return any(all(w in r for w in words) for r in rs)


class Default(unittest.TestCase):
    def test_today_s_pipeline_validates_clean(self):
        self.assertEqual(refusals(base()), [])

    def test_node_order_is_the_runner_order(self):
        ids = [n["id"] for n in base()["nodes"]]
        self.assertEqual(ids, ["preflight", "doc", "brief", "build", "ralph", "check", "review", "fix", "verify", "pr", "ci", "g3", "merge"])

    def test_slice_2_additions_have_their_defaults(self):
        d = base()
        self.assertEqual(node(d, "build")["retry_incomplete_turns"], 160)
        self.assertEqual(node(d, "pr")["blast_radius"], "opus")
        self.assertEqual(d["lanes_after_limit"], 3)
        self.assertEqual(node(d, "doc")["agent"], {"model": "opus"})

    def test_doc_and_brief_must_come_before_the_builders(self):
        d = base()
        d["nodes"].append(d["nodes"].pop(1))  # doc to the end
        self.assertTrue(has(refusals(d), "Doc node must come before"))
        d = base()
        d["nodes"].insert(1, d["nodes"].pop(2))  # brief before doc
        self.assertTrue(has(refusals(d), "Doc node must come before the Brief"))

    def test_retry_turns_and_blast_radius_and_tool_by_tier_are_validated(self):
        for field, value, word in (("retry_incomplete_turns", 50, "80 to 400"), ("retry_incomplete_turns", 500, "80 to 400")):
            d = base()
            node(d, "build")[field] = value
            self.assertTrue(has(refusals(d), word), (field, value))
        d = base()
        node(d, "pr")["blast_radius"] = "local"
        self.assertTrue(has(refusals(d), "blast_radius"))
        d = base()
        node(d, "build")["agent"] = {"tier": "task", "tool_by_tier": {"3": "opencode"}}
        self.assertEqual(refusals(d), [])
        node(d, "build")["agent"] = {"tier": "task", "tool_by_tier": {"9": "opencode"}}
        self.assertTrue(has(refusals(d), "tool_by_tier"))
        d = base()
        d["lanes_after_limit"] = 0
        self.assertTrue(has(refusals(d), "lanes_after_limit"))

    def test_the_caps_and_gates_come_from_the_sources(self):
        d = base()
        self.assertEqual(node(d, "fix")["max_rounds"], 3)
        self.assertEqual(node(d, "fix")["max_rounds_spike"], 1)
        self.assertEqual(node(d, "fix")["loop_to"], "check")
        self.assertEqual(node(d, "verify")["agent"]["model"], "opus")
        self.assertEqual(node(d, "verify")["on_fail_after_cap"], "hard_stop")
        self.assertEqual(node(d, "ci")["on_fail_after_cap"], "hard_stop")
        self.assertEqual((node(d, "g3")["gate"], node(d, "g3")["when"]), ("G3", "irreversible_in_diff"))
        self.assertEqual(node(d, "merge")["method"], "squash")
        self.assertEqual(node(d, "review")["when"], "not_spike")
        self.assertEqual(node(d, "ralph")["when"], "tier_4")
        self.assertEqual(node(d, "build")["max_turns"], {"default": 40, "2": 80})
        self.assertEqual(d["project_gates"], ["G1", "G2"])
        self.assertEqual(d["v"], 1)


class Validate(unittest.TestCase):
    def setUp(self):
        self.d = base()

    def test_unknown_kind(self):
        node(self.d, "pr")["kind"] = "Deploy"
        self.assertTrue(has(refusals(self.d), "node 'pr'", "unknown kind 'Deploy'"))

    def test_unknown_field_for_a_kind(self):
        node(self.d, "check")["reviewers"] = ["codex"]
        self.assertTrue(has(refusals(self.d), "node 'check'", "unknown field 'reviewers'", "Check"))

    def test_unknown_top_level_field(self):
        self.d["colour"] = "red"
        self.assertTrue(has(refusals(self.d), "unknown top-level field 'colour'"))

    def test_loop_without_a_cap(self):
        del node(self.d, "fix")["max_rounds"]
        self.assertTrue(has(refusals(self.d), "node 'fix'", "loops back", "no max_rounds"))

    def test_loop_target_must_be_an_earlier_node(self):
        node(self.d, "fix")["loop_to"] = "merge"
        self.assertTrue(has(refusals(self.d), "node 'fix'", "loop_to 'merge'", "earlier"))
        node(self.d, "fix")["loop_to"] = "nowhere"
        self.assertTrue(has(refusals(self.d), "node 'fix'", "loop_to 'nowhere'", "no such node"))

    def test_fix_above_the_stage_5_cap(self):
        node(self.d, "fix")["max_rounds"] = 4
        self.assertTrue(has(refusals(self.d), "node 'fix'", "max_rounds 4", "above the cap of 3"))
        node(self.d, "fix")["max_rounds"] = 3
        node(self.d, "fix")["max_rounds_spike"] = 2
        self.assertTrue(has(refusals(self.d), "node 'fix'", "max_rounds_spike 2", "above the cap of 1"))

    def test_verify_missing_before_merge(self):
        self.d["nodes"] = [n for n in self.d["nodes"] if n["id"] != "verify"]
        self.assertTrue(has(refusals(self.d), "no Verify node before Merge"))

    def test_verify_after_merge_does_not_count(self):
        v = node(self.d, "verify")
        self.d["nodes"] = [n for n in self.d["nodes"] if n["id"] != "verify"] + [v]
        self.assertTrue(has(refusals(self.d), "no Verify node before Merge"))

    def test_no_merge_no_verify_requirement_but_hard_gates_still_hold(self):
        self.d["nodes"] = [n for n in self.d["nodes"] if n["id"] not in ("merge", "g3")]
        self.assertEqual(refusals(self.d), [])

    def test_hard_gates_cannot_be_removed_or_weakened(self):
        d = copy.deepcopy(self.d)
        node(d, "verify")["on_fail_after_cap"] = "continue"
        self.assertTrue(has(refusals(d), "Verify", "hard_stop", "confirm_remove_hard_gate"))
        d = copy.deepcopy(self.d)
        del node(d, "ci")["on_fail_after_cap"]
        self.assertTrue(has(refusals(d), "CI", "hard_stop", "confirm_remove_hard_gate"))
        d = copy.deepcopy(self.d)
        d["nodes"] = [n for n in d["nodes"] if n["id"] != "g3"]
        self.assertTrue(has(refusals(d), "G3", "confirm_remove_hard_gate"))
        d = copy.deepcopy(self.d)
        node(d, "g3")["when"] = "not_spike"
        self.assertTrue(has(refusals(d), "G3", "weaken", "confirm_remove_hard_gate"))
        d = copy.deepcopy(self.d)
        d["project_gates"] = ["G1"]
        self.assertTrue(has(refusals(d), "G2", "confirm_remove_hard_gate"))

    def test_the_confirm_flag_waives_the_hard_gate_refusals_only(self):
        d = copy.deepcopy(self.d)
        d["nodes"] = [n for n in d["nodes"] if n["id"] != "g3"]
        node(d, "ci")["on_fail_after_cap"] = "continue"
        d["confirm_remove_hard_gate"] = True
        self.assertEqual(refusals(d), [])
        node(d, "fix")["max_rounds"] = 9
        self.assertTrue(has(refusals(d), "max_rounds 9"))

    def test_duplicate_and_malformed_ids(self):
        self.d["nodes"].append({"id": "check", "kind": "Check"})
        self.assertTrue(has(refusals(self.d), "duplicate node id 'check'"))
        d = base()
        node(d, "pr")["id"] = "Bad Id!"
        self.assertTrue(has(refusals(d), "invalid node id"))

    def test_value_checks(self):
        node(self.d, "review")["reviewers"] = ["codex", "gemini"]
        node(self.d, "review")["severity_gate"] = "catastrophic"
        node(self.d, "merge")["method"] = "yolo"
        node(self.d, "build")["when"] = "sometimes"
        node(self.d, "build")["max_turns"] = -3
        rs = refusals(self.d)
        for words in (("reviewers", "gemini"), ("severity_gate", "catastrophic"), ("method", "yolo"), ("when", "sometimes"), ("max_turns",)):
            self.assertTrue(has(rs, "node", *words), words)

    def test_header_checks(self):
        self.d["v"] = 2
        self.d["lanes"] = 0
        self.d["tier_caps"] = {"9": 1, "2": -1}
        rs = refusals(self.d)
        self.assertTrue(has(rs, "unsupported version 2"))
        self.assertTrue(has(rs, "lanes"))
        self.assertTrue(has(rs, "tier_caps", "'9'"))
        self.assertTrue(has(rs, "tier_caps", "'2'"))

    def test_gate_node_needs_a_name(self):
        del node(self.d, "g3")["gate"]
        self.assertTrue(has(refusals(self.d), "node 'g3'", "gate"))

    def test_not_a_dict(self):
        self.assertTrue(has(orch.validate([]), "must be a JSON object"))
        self.assertTrue(has(orch.validate({"v": 1}), "nodes"))


class Merge(unittest.TestCase):
    def setUp(self):
        self.g = base()

    def test_no_override_returns_the_default(self):
        m, problems = orch.merge([self.g])
        self.assertEqual((m, problems), (self.g, []))

    def test_patch_changes_fields_only(self):
        m, p = orch.merge([self.g, {"patch": {"review": {"reviewers": ["codex"], "severity_gate": "blocker"}, "build": {"max_turns": {"default": 40, "2": 120}}}}])
        self.assertEqual(p, [])
        self.assertEqual(node(m, "review")["reviewers"], ["codex"])
        self.assertEqual(node(m, "review")["severity_gate"], "blocker")
        self.assertEqual(node(m, "review")["kind"], "Review")
        self.assertEqual(node(m, "review")["when"], "not_spike")
        self.assertEqual(node(m, "build")["max_turns"]["2"], 120)
        self.assertEqual([n["id"] for n in m["nodes"]], [n["id"] for n in self.g["nodes"]])

    def test_patch_null_removes_a_field(self):
        m, _ = orch.merge([self.g, {"patch": {"review": {"severity_gate": None}}}])
        self.assertNotIn("severity_gate", node(m, "review"))

    def test_full_nodes_list_replaces_the_order_and_may_reference_base_nodes_by_id(self):
        level = {"nodes": [{"id": "build"}, {"id": "check"}, {"id": "verify"}, {"id": "lint", "kind": "Check", "command": "ruff check"}, {"id": "merge"}]}
        m, p = orch.merge([self.g, level])
        self.assertEqual(p, [])
        self.assertEqual([n["id"] for n in m["nodes"]], ["build", "check", "verify", "lint", "merge"])
        self.assertEqual(node(m, "verify")["agent"]["model"], "opus")
        self.assertEqual(node(m, "lint")["command"], "ruff check")

    def test_unknown_id_reference_is_a_problem(self):
        m, p = orch.merge([self.g, {"nodes": [{"id": "ghost"}]}])
        self.assertTrue(has(p, "ghost", "no kind", "not in the level above"))

    def test_patch_to_an_unknown_node_is_a_problem_not_a_crash(self):
        _, p = orch.merge([self.g, {"patch": {"ghost": {"max_turns": 3}}}])
        self.assertTrue(has(p, "patch", "ghost"))

    def test_task_overrides_project_overrides_global(self):
        project = {"patch": {"review": {"reviewers": ["codex", "kimi"]}}, "lanes": 3}
        task = {"patch": {"review": {"reviewers": ["zai"]}}}
        m, _ = orch.merge([self.g, project, task])
        self.assertEqual(node(m, "review")["reviewers"], ["zai"])
        self.assertEqual(m["lanes"], 3)
        m2, _ = orch.merge([self.g, project])
        self.assertEqual(node(m2, "review")["reviewers"], ["codex", "kimi"])

    def test_tier_caps_merge_by_key(self):
        m, _ = orch.merge([self.g, {"tier_caps": {"3": 1}}])
        self.assertEqual(m["tier_caps"], {"2": 2, "3": 1})

    def test_inputs_are_not_mutated(self):
        before = copy.deepcopy(self.g)
        orch.merge([self.g, {"patch": {"review": {"reviewers": ["x"]}}}])
        self.assertEqual(self.g, before)

    def test_confirm_flag_survives_a_merge(self):
        m, _ = orch.merge([self.g, {"confirm_remove_hard_gate": True}])
        self.assertTrue(m["confirm_remove_hard_gate"])


class Render(unittest.TestCase):
    def test_table_has_a_row_per_node_with_agent_and_gate(self):
        t = orch.render_table(base())
        lines = t.strip().splitlines()
        self.assertEqual(lines[0], "| # | Step | Kind | Agent | Gate |")
        self.assertEqual(len(lines), 2 + len(base()["nodes"]))
        row = {l.split("|")[2].strip(): l for l in lines[2:]}
        self.assertIn("Review", row["review"])
        self.assertIn("openai", row["review"])
        self.assertIn("opus", row["verify"])
        self.assertIn("G3", row["g3"])
        self.assertIn("irreversible", row["g3"])
        self.assertIn("hard stop", row["verify"])

    def test_note_round_trip(self):
        d = base()
        text = orch.render_note("proj", d, approved_at="2026-11-20T10:02Z", approved_hash=orch.hash_field(d))
        fm, parsed = orch.parse_note(text)
        self.assertEqual(parsed, d)
        self.assertEqual((fm["type"], fm["project"], fm["approved_at"], fm["approved_hash"]), ("orchestration", "proj", "2026-11-20T10:02Z", orch.hash_field(d)))
        self.assertIn("```forge-orchestration", text)
        self.assertIn("| # | Step | Kind | Agent | Gate |", text)

    def test_unapproved_note_has_empty_approval_fields(self):
        fm, _ = orch.parse_note(orch.render_note("p", base()))
        self.assertEqual((fm["approved_at"], fm["approved_hash"]), ("", ""))

    def test_parse_note_ignores_a_table_edited_by_hand(self):
        d = base()
        text = orch.render_note("p", d).replace("| 1 | preflight", "| 1 | HAND EDITED")
        self.assertEqual(orch.parse_note(text)[1], d)

    def test_parse_note_without_a_block_is_none(self):
        self.assertEqual(orch.parse_note("---\ntype: orchestration\n---\nnothing\n")[1], None)

    def test_a_block_that_is_not_json_is_reported_not_raised(self):
        text = "---\ntype: orchestration\n---\n```forge-orchestration\n{oops\n```\n"
        fm, doc = orch.parse_note(text)
        self.assertIsNone(doc)

    def test_digest_is_stable_across_key_order_and_changes_with_content(self):
        d = base()
        shuffled = json.loads(json.dumps(d, sort_keys=True))
        self.assertEqual(orch.digest(d), orch.digest(shuffled))
        self.assertRegex(orch.digest(d), r"^[0-9a-f]{64}$")
        d2 = copy.deepcopy(d)
        node(d2, "fix")["max_rounds"] = 2
        self.assertNotEqual(orch.digest(d), orch.digest(d2))
        self.assertEqual(orch.hash_field(d), "sha256:" + orch.digest(d))


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class Load(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.cfg = {"vault": {"path": self.root, "forge_dir": "Forge"}}
        self.proj = os.path.join(self.root, "Forge", "proj")
        os.makedirs(self.proj)

    def test_global_only(self):
        r = orch.load("proj", cfg=self.cfg)
        self.assertEqual(r["merged"], base())
        self.assertEqual(r["levels"]["project"], None)
        self.assertEqual(r["levels"]["task"], None)
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["digest"], orch.digest(base()))
        self.assertEqual(r["approved"], {"approved_at": "", "approved_hash": "", "matches": None})

    def test_project_note_overrides_and_reports_approval(self):
        level = {"patch": {"review": {"reviewers": ["codex"]}}}
        merged, _ = orch.merge([base(), level])
        text = orch.render_note("proj", level, approved_at="2026-11-20T10:02Z", approved_hash=orch.hash_field(level))
        put(os.path.join(self.proj, "Orchestration.md"), text)
        r = orch.load("proj", cfg=self.cfg)
        self.assertEqual(node(r["merged"], "review")["reviewers"], ["codex"])
        self.assertEqual(r["levels"]["project"], level)
        self.assertEqual(r["approved"]["matches"], True)
        self.assertEqual(r["validation"], [])
        put(os.path.join(self.proj, "Orchestration.md"), text.replace('"codex"', '"kimi"'))
        self.assertEqual(orch.load("proj", cfg=self.cfg)["approved"]["matches"], False)

    def test_task_override_section(self):
        put(os.path.join(self.proj, "tasks", "C-07-x.md"),
            "---\ntype: task\n---\n# C-07: X\n\nbody\n\n## Orchestration override\n\n```forge-orchestration\n"
            + json.dumps({"patch": {"fix": {"max_rounds": 2}}}) + "\n```\n\n## Next\nmore\n")
        r = orch.load("proj", "C-07", cfg=self.cfg)
        self.assertEqual(node(r["merged"], "fix")["max_rounds"], 2)
        self.assertEqual(r["levels"]["task"], {"patch": {"fix": {"max_rounds": 2}}})
        self.assertEqual(orch.load("proj", "C-99", cfg=self.cfg)["levels"]["task"], None)

    def test_a_task_note_without_the_section_changes_nothing(self):
        put(os.path.join(self.proj, "tasks", "C-08-y.md"), "---\ntype: task\n---\n# C-08\n")
        self.assertEqual(orch.load("proj", "C-08", cfg=self.cfg)["merged"], base())

    def test_a_broken_project_note_is_a_problem_and_falls_back_to_the_default(self):
        put(os.path.join(self.proj, "Orchestration.md"), "---\ntype: orchestration\n---\n```forge-orchestration\n{oops\n```\n")
        r = orch.load("proj", cfg=self.cfg)
        self.assertEqual(r["merged"], base())
        self.assertTrue(has(r["problems"], "project", "Orchestration.md", "not valid JSON"))

    def test_validation_of_the_merged_result_is_reported(self):
        put(os.path.join(self.proj, "Orchestration.md"), orch.render_note("proj", {"patch": {"fix": {"max_rounds": 7}}}))
        self.assertTrue(has(orch.load("proj", cfg=self.cfg)["validation"], "max_rounds 7"))


class Cli(unittest.TestCase):
    def setUp(self):
        import subprocess
        self.sp = subprocess
        self.root = tempfile.mkdtemp(dir=TMP)
        self.cfg = os.path.join(self.root, "config.toml")
        put(self.cfg, f'[vault]\npath = "{self.root}/vault"\nforge_dir = "Forge"\n')
        self.proj = os.path.join(self.root, "vault", "Forge", "proj")
        os.makedirs(self.proj)
        put(os.path.join(self.proj, "Epic-e.md"), "---\ntype: epic\nstatus: todo\nshape: skipped\n---\n# Epic: e\n")
        self.env = dict(os.environ, FORGE_CONFIG=self.cfg)

    def run_cli(self, *args):
        return self.sp.run([sys.executable, os.path.join(BIN, "orchestration"), *args], env=self.env, capture_output=True, text=True)

    def test_note_prints_the_default_as_a_note_that_parses_back_and_validates(self):
        r = self.run_cli("note", "--project", "proj")
        self.assertEqual(r.returncode, 0, r.stderr)
        fm, doc = orch.parse_note(r.stdout)
        self.assertEqual(doc, base())
        self.assertEqual(fm["project"], "proj")
        self.assertEqual(orch.validate(doc), [])
        self.assertFalse(os.path.exists(os.path.join(self.proj, "Orchestration.md")), "the CLI never writes the vault")

    def test_show_check_and_hash(self):
        put(os.path.join(self.proj, "Orchestration.md"), self.run_cli("note", "--project", "proj").stdout)
        r = self.run_cli("show", "--project", "proj")
        self.assertIn("| 1 | preflight | Check |", r.stdout)
        self.assertIn("not approved yet", r.stdout)
        self.assertEqual(self.run_cli("check", "--project", "proj").returncode, 0)
        self.assertEqual(self.run_cli("hash", "--project", "proj").stdout.strip(), orch.hash_field(base()))
        put(os.path.join(self.proj, "Orchestration.md"), orch.render_note("proj", {"patch": {"fix": {"max_rounds": 9}}}))
        bad = self.run_cli("check", "--project", "proj")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("max_rounds 9", bad.stdout)


class Docs(unittest.TestCase):
    def read(self, *p):
        with open(os.path.join(HERE, "..", *p)) as f:
            return f.read()

    def test_stage_2_has_the_orchestration_step_after_roles_and_g2_presents_it(self):
        t = self.read("stages", "2-specify.md")
        self.assertRegex(t, r"6\. \*\*Roles and skills\.\*\*.*\n7\. \*\*Orchestration\.\*\*")
        self.assertRegex(t, r"\n11\. \*\*G2\.\*\*.*orchestration table.*approved_at.*approved_hash")
        self.assertIn("8. **Stories**", t)

    def test_the_template_is_a_valid_empty_note(self):
        fm, doc = orch.parse_note(self.read("templates", "orchestration.md"))
        self.assertEqual((fm["type"], doc), ("orchestration", {"v": 1, "nodes": []}))

    def test_vault_layout_lists_the_new_notes(self):
        t = self.read("reference", "vault.md")
        self.assertIn("Orchestration.md", t)
        self.assertIn("History.md", t)


if __name__ == "__main__":
    unittest.main()
