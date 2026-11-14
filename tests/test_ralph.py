import os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
from forgelib import ralph  # noqa: E402


class Script:
    """Fake builder, check and judge with fixed answers; records what each one was given."""

    def __init__(self, checks, verdicts):
        self.checks, self.verdicts, self.notes, self.judged = list(checks), list(verdicts), [], []

    def build(self, note):
        self.notes.append(note)

    def check(self):
        ok = self.checks.pop(0)
        return ok, "passed" if ok else "1 failed"

    def judge(self, ok, out, learnings):
        self.judged.append(list(learnings))
        return self.verdicts.pop(0)


def P(*learned):
    return ralph.Verdict(True, list(learned))


def F(*learned):
    return ralph.Verdict(False, list(learned))


class Loop(unittest.TestCase):
    def test_a_passing_check_ends_the_loop_early(self):
        s = Script([False, True], [P()])
        out = ralph.run(s.build, s.check, s.judge)
        self.assertEqual((out.passed, out.loops, out.iterations), (True, 1, 2))
        self.assertIn("iteration 2/3", s.notes[1])

    def test_a_failed_loop_reruns_three_times_with_the_learnings(self):
        s = Script([False] * 3 + [True], [F("use the fixture builder"), P()])
        out = ralph.run(s.build, s.check, s.judge)
        self.assertEqual((out.passed, out.loops, out.iterations), (True, 2, 4))
        self.assertNotIn("use the fixture builder", s.notes[2])
        self.assertIn("use the fixture builder", s.notes[3])
        self.assertEqual(s.judged, [[], ["use the fixture builder"]])

    def test_two_failed_loops_hand_tier2_every_learning(self):
        s = Script([False] * 6, [F("a"), F("a", "b")])
        out = ralph.run(s.build, s.check, s.judge)
        self.assertEqual((out.passed, out.iterations, out.learnings), (False, 6, ["a", "b"]))
        brief = ralph.escalation_brief("BRIEF", out)
        self.assertTrue(brief.startswith("BRIEF"))
        self.assertIn("- a\n- b", brief)

    def test_judge_pass_on_a_failing_check_is_a_fail(self):
        s = Script([False] * 6, [P(), P()])
        self.assertFalse(ralph.run(s.build, s.check, s.judge).passed)


class JudgeRoute(unittest.TestCase):
    CFG = {"roles": {"build": {"tier2": {"config_dir": "~/.claude-zai", "base_url": "https://api.z.ai/api/anthropic"}}}}

    def test_judge_is_glm_53_on_the_zai_route_without_paid_keys(self):
        os.environ.update(OPENAI_API_KEY="x", ANTHROPIC_API_KEY="y")
        try:
            env = ralph.judge_env(self.CFG, {"ZAI_API_TOKEN": "t"})
        finally:
            os.environ.pop("OPENAI_API_KEY"), os.environ.pop("ANTHROPIC_API_KEY")
        self.assertEqual((env["ANTHROPIC_MODEL"], env["ANTHROPIC_BASE_URL"], env["ANTHROPIC_AUTH_TOKEN"]),
                         ("glm-5.3", "https://api.z.ai/api/anthropic", "t"))
        self.assertFalse({"OPENAI_API_KEY", "ANTHROPIC_API_KEY"} & set(env))

    def test_judge_model_is_configurable(self):
        cfg = {"roles": {"build": {**self.CFG["roles"]["build"], "tier4": {"judge_model": "glm-5.3-flash"}}}}
        self.assertEqual(ralph.judge_env(cfg, {"ZAI_API_TOKEN": "t"})["ANTHROPIC_DEFAULT_OPUS_MODEL"], "glm-5.3-flash")


class ProtectedDoc(unittest.TestCase):
    def test_brief_tells_builder_and_judge_the_doc_is_forges(self):
        note = ralph.protect_note("docs/forge/T-1.md")
        self.assertIn("docs/forge/T-1.md", note)
        self.assertIn("never edit, move or delete", note)


class Verdicts(unittest.TestCase):
    def test_json_reply_inside_prose(self):
        v = ralph.parse_verdict('Here: {"verdict": "pass", "reason": "ok", "learnings": [" x ", ""]} done')
        self.assertEqual((v.passed, v.learnings, v.reason), (True, ["x"], "ok"))

    def test_unparseable_reply_fails(self):
        v = ralph.parse_verdict("looks good to me")
        self.assertFalse(v.passed)
        self.assertIn("unparseable", v.reason)


if __name__ == "__main__":
    unittest.main()
