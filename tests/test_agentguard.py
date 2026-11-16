import ast, os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
from forgelib import agentguard  # noqa: E402


def build_lists():
    """AGENT_CLIS and LAUNCHERS as written in bin/build (not imported: it is a script)."""
    tree = ast.parse(open(os.path.join(HERE, "..", "bin", "build")).read())
    out = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id in ("AGENT_CLIS", "LAUNCHERS"):
            out[n.targets[0].id] = ast.literal_eval(n.value)
    return out


class Guard(unittest.TestCase):
    def test_the_lists_match_the_builders_copy(self):
        b = build_lists()
        self.assertEqual(agentguard.AGENT_CLIS, b["AGENT_CLIS"])
        self.assertEqual(agentguard.LAUNCHERS, b["LAUNCHERS"])

    def test_the_deny_rules_cover_every_cli_and_launcher_and_full_paths(self):
        for c in agentguard.AGENT_CLIS:
            for l in agentguard.LAUNCHERS:
                self.assertIn(f"Bash({l}{c}:*)", agentguard.NO_AGENTS)
            self.assertIn(f"Bash(*/{c})", agentguard.NO_AGENTS)

    def test_the_verifier_may_not_edit_push_or_start_agents(self):
        for bad in ("Edit", "Write", "Bash(git push:*)", "Bash(gh:*)", "Bash(bash:*)", "Bash(sh:*)", "Bash(claude:*)"):
            self.assertNotIn(bad, agentguard.VERIFY_ALLOWED)
        self.assertIn("Bash(claude:*)", agentguard.VERIFY_DENIED)

    def test_the_tasks_check_command_is_allowed_by_its_leading_words(self):
        self.assertEqual(agentguard.check_rule("uv run pytest -q"), "Bash(uv run:*)")
        self.assertEqual(agentguard.check_rule("pytest tests"), "Bash(pytest:*)")
        self.assertEqual(agentguard.check_rule("make test"), "Bash(make:*)")
        self.assertIsNone(agentguard.check_rule("bash -lc 'x'"))
        self.assertIsNone(agentguard.check_rule(""))
        self.assertIn("Bash(./scripts/t.sh:*)", agentguard.verify_allowed("./scripts/t.sh --all"))


if __name__ == "__main__":
    unittest.main()
