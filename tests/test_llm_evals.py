"""Slice 3b: the decision counter, the test sets and their scoring, and the prompt version store."""
import json, os, stat, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
sys.path.insert(0, HERE)
from forgelib import common, local_llm, local_llm_evals as ev, local_llm_versions as ver  # noqa: E402
from test_local_llm import Base, MARKER, SCHEMA, is_label  # noqa: E402

TMP = tempfile.mkdtemp(prefix="forge-llm-evals-test-")


def write_cases(d, chore, cases):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, chore + ".jsonl"), "w") as f:
        for c in cases:
            f.write(json.dumps(c) + "\n")


class Isolated(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(dir=TMP)
        self.forge_evals = tempfile.mkdtemp(dir=TMP)
        old = os.environ.get("FORGE_STATE_DIR")
        os.environ["FORGE_STATE_DIR"] = self.state
        self.addCleanup(lambda: os.environ.__setitem__("FORGE_STATE_DIR", old) if old is not None else os.environ.pop("FORGE_STATE_DIR", None))
        p = mock.patch.object(ev, "FORGE_EVALS", self.forge_evals)
        p.start()
        self.addCleanup(p.stop)


class Counter(Base):
    def test_every_decision_gets_the_next_seq_and_the_counter_survives_rotation(self):
        with mock.patch.object(local_llm, "DECISIONS_MAX", 3):
            for _ in range(5):
                self.chore(schema=SCHEMA, validate=is_label)
        self.assertEqual(local_llm.counter(), 5)
        self.assertEqual([r["seq"] for r in self.rows()], [3, 4, 5])

    def test_a_log_from_before_the_counter_continues_from_its_row_count(self):
        os.makedirs(os.path.dirname(local_llm.decisions_path()))
        with open(local_llm.decisions_path(), "w") as f:
            f.write(json.dumps({"chore": "error_label"}) + "\n" + json.dumps({"chore": "error_label"}) + "\n")
        self.chore(schema=SCHEMA, validate=is_label)
        self.assertEqual(self.rows()[-1]["seq"], 3)

    def test_update_decisions_rewrites_rows_privately_and_keeps_the_rest(self):
        self.chore(schema=SCHEMA, validate=is_label)
        self.chore(schema=SCHEMA, validate=is_label)

        def fill(rows):
            rows[0]["truth"] = {"source": "code"}
            return 1
        self.assertEqual(local_llm.update_decisions(fill), 1)
        rows = self.rows()
        self.assertEqual((rows[0]["truth"], rows[1]["truth"], len(rows)), ({"source": "code"}, None, 2))
        self.assertEqual(stat.S_IMODE(os.stat(local_llm.decisions_path()).st_mode), 0o600)
        self.chore(schema=SCHEMA, validate=is_label)  # appending still works and numbers on
        self.assertEqual(self.rows()[-1]["seq"], 3)


class Cases(Isolated):
    def test_the_shipped_test_sets_have_at_least_ten_hand_made_cases_per_wired_chore(self):
        with mock.patch.object(ev, "FORGE_EVALS", ev.SHIPPED_EVALS):
            for chore in ("error_label", "quota_reset", "status_line", "lessons_draft"):
                cs = ev.load_forge(chore)
                self.assertGreaterEqual(len(cs), 10, chore)
                for c in cs:
                    self.assertIn(c["match"], ev.MATCHES, chore)
                    self.assertIsInstance(c["input"], str)
                self.assertEqual(len({c["id"] for c in cs}), len(cs), f"{chore}: duplicate inputs")

    def test_a_malformed_line_is_skipped_not_fatal(self):
        with open(os.path.join(self.forge_evals, "error_label.jsonl"), "w") as f:
            f.write('{"input": "a", "expect": "auth", "match": "enum"}\nnot json\n{"input": "b", "expect": "x", "match": "bogus"}\n{"expect": 1}\n')
        self.assertEqual([c["input"] for c in ev.load_forge("error_label")], ["a"])

    def test_the_pool_takes_code_and_opus_truth_and_refuses_haiku(self):
        for src in ("code", "opus"):
            self.assertTrue(ev.add_pool("error_label", f"tail from {src}", "auth", "enum", src))
        for bad in ("haiku", "model", "", None):
            with self.assertRaises(ValueError):
                ev.add_pool("error_label", "tail", "auth", "enum", bad)
        self.assertEqual({c["source"] for c in ev.load_pool("error_label")}, {"code", "opus"})
        self.assertEqual(stat.S_IMODE(os.stat(ev.pool_path("error_label")).st_mode), 0o600)

    def test_a_duplicate_input_is_not_added_twice_and_forge_cases_win(self):
        write_cases(self.forge_evals, "error_label", [{"input": "same", "expect": "auth", "match": "enum"}])
        self.assertFalse(ev.add_pool("error_label", "same", "balance", "enum", "code"))
        self.assertTrue(ev.add_pool("error_label", "new", "balance", "enum", "code"))
        self.assertFalse(ev.add_pool("error_label", "new", "auth", "enum", "opus"))
        self.assertEqual([c["expect"] for c in ev.cases("error_label")], ["auth", "balance"])

    def test_the_union_is_capped_at_200_and_drops_the_oldest_pool_cases_first(self):
        write_cases(self.forge_evals, "error_label", [{"input": f"forge {i}", "expect": "auth", "match": "enum"} for i in range(30)])
        for i in range(190):
            ev.add_pool("error_label", f"pool {i}", "auth", "enum", "code")
        cs = ev.cases("error_label")
        self.assertEqual(len(cs), 200)
        self.assertEqual(sum(c["src"] == "forge" for c in cs), 30)
        pool = [c["input"] for c in cs if c["src"] == "pool"]
        self.assertEqual(pool[0], "pool 20")
        self.assertEqual(pool[-1], "pool 189")

    def test_forge_cases_are_never_dropped_even_over_the_cap(self):
        write_cases(self.forge_evals, "error_label", [{"input": f"forge {i}", "expect": "auth", "match": "enum"} for i in range(210)])
        ev.add_pool("error_label", "pool", "auth", "enum", "code")
        cs = ev.cases("error_label")
        self.assertEqual((len(cs), {c["src"] for c in cs}), (210, {"forge"}))


class Matching(Isolated):
    def test_enum_parse_exact_and_rule(self):
        enum = {"input": "x", "expect": "auth", "match": "enum"}
        self.assertTrue(ev.passes("error_label", enum, '{"class": "auth"}'))
        self.assertFalse(ev.passes("error_label", enum, '{"class": "balance"}'))
        self.assertFalse(ev.passes("error_label", enum, '{"class": "banana"}'))  # right shape, but the chore's own check refuses it
        self.assertFalse(ev.passes("error_label", enum, "not json"))
        parse = {"input": "x", "expect": {"reset": "14:30"}, "match": "parse"}
        self.assertTrue(ev.passes("quota_reset", parse, '{"reset": "14:30"}'))
        self.assertFalse(ev.passes("quota_reset", parse, '{"reset": "14:31"}'))
        self.assertFalse(ev.passes("quota_reset", parse, '{"reset": "2:30pm"}'))
        self.assertTrue(ev.passes("quota_reset", {"input": "x", "expect": {"reset": None}, "match": "parse"}, '{"reset": null}'))
        exact = {"input": "x", "expect": "- No new lessons.", "match": "exact"}
        self.assertTrue(ev.passes("lessons_draft", exact, "- No new lessons.\n"))
        self.assertFalse(ev.passes("lessons_draft", exact, "- Something else."))
        rule = {"input": "Task: T-9\nStage: Review\nFix round: 1\nState: running", "expect": {"task": "T-9", "stage": "Review"}, "match": "rule"}
        self.assertTrue(ev.passes("status_line", rule, '{"line": "T-9 Review, fix round 1"}'))
        self.assertFalse(ev.passes("status_line", rule, '{"line": "all fine"}'))
        self.assertFalse(ev.passes("status_line", rule, '{"line": "T-9 only"}'))

    def test_lessons_rule_runs_the_bullet_check(self):
        rule = {"input": "EVENTS:\nbuild -> fail\n", "expect": None, "match": "rule"}
        self.assertTrue(ev.passes("lessons_draft", rule, "- Split big Tasks.\n- Cap the turns."))
        self.assertFalse(ev.passes("lessons_draft", rule, "Here are lessons:\n- one"))

    def test_the_status_line_context_comes_from_the_input(self):
        self.assertEqual(ev.derive_ctx("status_line", "Task: C-12\nStage: Build\nFix round: 0\nState: running"), {"task": "C-12", "stage": "Build"})
        self.assertEqual(ev.derive_ctx("error_label", "Error tail:\nx"), {})


class Scoring(Isolated):
    CASES = [{"input": f"tail {i}", "expect": "auth", "match": "enum"} for i in range(6)]

    def setUp(self):
        super().setUp()
        write_cases(self.forge_evals, "error_label", self.CASES)

    def ask_wrong(self, wrong):
        return lambda text: '{"class": "balance"}' if text in wrong else '{"class": "auth"}'

    def test_score_counts_the_cases_passed_and_names_each(self):
        s = ev.score("error_label", self.ask_wrong({"tail 1", "tail 4"}))
        self.assertEqual((s["passed"], s["total"]), (4, 6))
        self.assertEqual(sorted(k for k, v in s["results"].items() if not v), sorted(ev.case_id("error_label", t) for t in ("tail 1", "tail 4")))

    def test_an_unreachable_model_is_an_error_not_a_zero(self):
        with self.assertRaises(ev.Unreached):
            ev.score("error_label", lambda text: None)

    def test_equal_score_with_no_regression_is_promotable(self):
        active = ev.score("error_label", self.ask_wrong({"tail 1"}))
        cand = ev.score("error_label", self.ask_wrong({"tail 1"}))
        self.assertEqual(ev.promotable(cand, active), (True, "score 5 >= 5, no regression"))

    def test_a_higher_score_is_promotable(self):
        active = ev.score("error_label", self.ask_wrong({"tail 1", "tail 2"}))
        cand = ev.score("error_label", self.ask_wrong({"tail 1"}))
        self.assertTrue(ev.promotable(cand, active)[0])

    def test_a_lower_score_is_refused(self):
        active = ev.score("error_label", self.ask_wrong({"tail 1"}))
        cand = ev.score("error_label", self.ask_wrong({"tail 1", "tail 2"}))
        ok, why = ev.promotable(cand, active)
        self.assertFalse(ok)
        self.assertIn("score 4 < 5", why)

    def test_one_regressed_case_is_refused_even_when_the_score_is_higher(self):
        active = ev.score("error_label", self.ask_wrong({"tail 1", "tail 2", "tail 3"}))  # 3 of 6
        cand = ev.score("error_label", self.ask_wrong({"tail 0", "tail 1"}))               # 4 of 6, but tail 3 is the only... 0 regressed
        ok, why = ev.promotable(cand, active)
        self.assertFalse(ok)
        self.assertIn("regressed", why)


class Versions(Isolated):
    def test_first_promotion_materialises_v1_from_the_template_and_points_active_at_the_new_one(self):
        n = ver.create("error_label", 1, system=None, examples=None, schema=None, source="fast", note="a fix")
        self.assertEqual(n, 2)
        self.assertEqual(ver.active("error_label")["version"], 1)  # nothing promoted yet
        ver.promote("error_label", 2, seq=40, scores={"passed": 9, "total": 10})
        a = ver.active("error_label")
        self.assertEqual((a["version"], a["previous"], a["promoted_seq"]), (2, 1, 40))
        v1 = ver.read("error_label", 1)
        self.assertEqual((v1["source"], v1["status"]), ("seed", "previous"))
        self.assertEqual(ver.read("error_label", 2)["parent"], 1)
        # the route reads it
        self.assertEqual(local_llm.load_prompt("error_label")["version"], 2)

    def test_the_candidate_inherits_what_it_does_not_change(self):
        base = ver.read_or_seed("error_label", 1)
        n = ver.create("error_label", 1, system=base["system"] + "\nExtra rule.", examples=None, schema=None, source="fast")
        c = ver.read("error_label", n)
        self.assertTrue(c["system"].endswith("Extra rule."))
        self.assertEqual(c["examples"], base["examples"])
        self.assertEqual(c["schema"], base["schema"])
        self.assertEqual(c["status"], "candidate")

    def test_examples_are_capped_at_six(self):
        ex = [{"input": f"i{i}", "output": '{"class": "auth"}'} for i in range(9)]
        n = ver.create("error_label", 1, system=None, examples=ex, schema=None, source="fast")
        self.assertEqual(len(ver.read("error_label", n)["examples"]), 6)

    def test_numbers_are_never_reused_after_a_discard(self):
        a = ver.create("error_label", 1, system="a", examples=None, schema=None, source="fast")
        ver.set_status("error_label", a, "discarded", reason="lower score")
        b = ver.create("error_label", 1, system="b", examples=None, schema=None, source="fast")
        self.assertEqual((a, b), (2, 3))

    def test_rollback_goes_to_the_previous_version_or_a_named_one(self):
        ver.read_or_seed("error_label", 1)
        for _ in range(2):
            n = ver.create("error_label", ver.active("error_label")["version"], system="s", examples=None, schema=None, source="fast")
            ver.promote("error_label", n, seq=1, scores={})
        self.assertEqual(ver.active("error_label")["version"], 3)
        self.assertEqual(ver.rollback("error_label"), (3, 2))
        self.assertEqual(ver.read("error_label", 3)["status"], "rolled_back")
        self.assertEqual(ver.rollback("error_label", to=1), (2, 1))
        self.assertEqual(ver.active("error_label")["version"], 1)
        with self.assertRaises(ValueError):
            ver.rollback("error_label")      # nothing left to go back to
        with self.assertRaises(ValueError):
            ver.rollback("error_label", to=9)

    def test_a_rolled_back_version_cannot_be_promoted_again(self):
        ver.read_or_seed("error_label", 1)
        n = ver.create("error_label", 1, system="s", examples=None, schema=None, source="fast")
        ver.promote("error_label", n, seq=1, scores={})
        ver.rollback("error_label")
        with self.assertRaises(ValueError):
            ver.promote("error_label", n, seq=2, scores={})

    def test_names_are_checked_and_files_are_private(self):
        with self.assertRaises(ValueError):
            ver.create("../etc", 1, system="s", examples=None, schema=None, source="fast")
        n = ver.create("error_label", 1, system="s", examples=None, schema=None, source="fast")
        p = os.path.join(self.state, "local_llm", "prompts", "error_label", f"v{n}.json")
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)

    def test_a_state_folder_inside_a_git_worktree_is_refused(self):
        with mock.patch.object(common, "in_git_worktree", return_value=True):
            with self.assertRaises(PermissionError):
                ver.create("error_label", 1, system="s", examples=None, schema=None, source="fast")


if __name__ == "__main__":
    unittest.main()
