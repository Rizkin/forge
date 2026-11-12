import os, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
os.environ["FORGE_STATE_DIR"] = tempfile.mkdtemp(prefix="forge-checks-test-")
sys.path.insert(0, BIN)
from forgelib import checks  # noqa: E402

FAKE_KEY = "sk-" + "Q" * 40


class Ctx:
    def __init__(self, mode="quick", project=None):
        self.mode, self.project, self.background, self.live = mode, project, set(), {}


def reg(*entries):
    return [dict(id=i, level=l, category=c, quick=True, fix=["do it"], **{"for": "x"}) for i, l, c in entries]


class Registry(unittest.TestCase):
    def test_every_registry_id_has_an_implementation(self):
        self.assertEqual(sorted(c["id"] for c in checks.registry() if c["id"] not in checks.IMPL), [])

    def test_every_implementation_is_registered(self):
        self.assertEqual(sorted(set(checks.IMPL) - {c["id"] for c in checks.registry()}), [])

    def test_registry_fields(self):
        for c in checks.registry():
            self.assertIn(c["level"], ("required", "first-use", "optional"), c["id"])
            self.assertTrue(c["fix"], c["id"])
            if c.get("ping"):
                self.assertIn(c["ping"], checks.PINGS, c["id"])

    def test_readme_section_is_current(self):
        self.assertTrue(checks.render_docs({}, check_only=True), "run bin/checks --render-docs")


class Runner(unittest.TestCase):
    def run_with(self, entries, impls, mode="quick", project="p"):
        with mock.patch.object(checks, "registry", return_value=reg(*entries)), mock.patch.dict(checks.IMPL, impls, clear=True):
            return checks.run(Ctx(mode, project))[0]

    def test_optional_failure_is_only_a_warning(self):
        r = self.run_with([("opt", "optional", "provider")], {"opt": lambda c: checks.R("fail", "down")})
        self.assertEqual(checks.status(r)[0], "amber")

    def test_required_failure_blocks(self):
        r = self.run_with([("req", "required", "machine"), ("opt", "optional", "machine")],
                          {"req": lambda c: checks.R("fail", "no"), "opt": lambda c: checks.R("pass")})
        self.assertEqual(checks.status(r)[:2], ("red", ["req"]))

    def test_crashed_check_fails_closed(self):
        def boom(c):
            raise RuntimeError("kaboom")
        r = self.run_with([("req", "required", "machine")], {"req": boom})
        self.assertEqual((r["req"]["result"], checks.status(r)[0]), ("fail", "red"))

    def test_missing_implementation_fails_closed(self):
        r = self.run_with([("ghost", "first-use", "project")], {})
        self.assertEqual(r["ghost"]["result"], "fail")

    def test_quick_mode_skips_first_use_and_machine_mode_skips_project(self):
        entries = [("a", "required", "machine"), ("b", "first-use", "project"), ("c", "required", "project")]
        ok = {k: (lambda c: checks.R("pass")) for k in "abc"}
        with mock.patch.object(checks, "registry", return_value=[dict(e, quick=e["id"] != "b") for e in reg(*entries)]), \
                mock.patch.dict(checks.IMPL, ok, clear=True):
            self.assertEqual(sorted(checks.run(Ctx("quick", "p"))[0]), ["a", "c"])
            self.assertEqual(sorted(checks.run(Ctx("full", "p"))[0]), ["a", "b", "c"])
            self.assertEqual(sorted(checks.run(Ctx("full", None))[0]), ["a"])

    def test_details_are_redacted(self):
        r = self.run_with([("x", "required", "machine")], {"x": lambda c: checks.R("fail", f"bad key {FAKE_KEY}", f"hint {FAKE_KEY}")})
        self.assertNotIn(FAKE_KEY, r["x"]["detail"] + r["x"]["hint"])


class TrackedSecrets(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="forge-secrets-")
        g = lambda *a: subprocess.run(["git", "-C", self.repo, *a], check=True, capture_output=True)
        g("init", "-q")
        files = {".env": f"OPENAI_API_KEY={FAKE_KEY}\nexport DEBUG=1\n", ".env.example": "OPENAI_API_KEY=\n",
                 "app.py": f'api_key = "{FAKE_KEY}"\nprint(1)\n', "ok.py": "print('hello')\n"}
        for n, t in files.items():
            with open(os.path.join(self.repo, n), "w") as f:
                f.write(t)
        g("add", "-f", ".")

    def test_reports_names_and_lines_never_values(self):
        hits = checks.tracked_secrets(self.repo)
        by = {h["file"]: h for h in hits}
        self.assertEqual(sorted(by), [".env", "app.py"])
        self.assertEqual(by[".env"]["names"], ["DEBUG", "OPENAI_API_KEY"])
        self.assertEqual(by["app.py"]["lines"], [1])
        self.assertNotIn(FAKE_KEY, repr(hits))

    def test_clean_repo_passes(self):
        subprocess.run(["git", "-C", self.repo, "rm", "-q", "--cached", ".env", "app.py"], check=True)
        self.assertEqual(checks.tracked_secrets(self.repo), [])


class TestsOnMain(unittest.TestCase):
    def test_failing_ids_pytest_go_cargo(self):
        out = "FAILED tests/test_a.py::test_x - assert\nERROR tests/test_b.py::test_y\n--- FAIL: TestZ (0.00s)\ntest m::t ... FAILED\n"
        self.assertEqual(checks.failing_ids(out), ["TestZ", "m::t", "tests/test_a.py::test_x", "tests/test_b.py::test_y"])

    def test_detects_test_command(self):
        d = tempfile.mkdtemp()
        self.assertIsNone(checks.detect_test_cmd(d))
        with open(os.path.join(d, "go.mod"), "w") as f:
            f.write("module x\n")
        self.assertEqual(checks.detect_test_cmd(d), "go test ./...")
        open(os.path.join(d, "pyproject.toml"), "w").close()
        self.assertEqual(checks.detect_test_cmd(d), "python3 -m pytest -q -rf")

    def test_root_test_file_and_ci_command_win(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "test_calc.py"), "w").close()
        self.assertEqual(checks.detect_test_cmd(d), "python3 -m pytest -q -rf")
        os.makedirs(os.path.join(d, ".github", "workflows"))
        with open(os.path.join(d, ".github", "workflows", "ci.yml"), "w") as f:
            f.write("jobs:\n  t:\n    steps:\n      - run: pip install pytest\n      - run: pytest -q\n")
        self.assertEqual(checks.detect_test_cmd(d), "python3 -m pytest -q")


if __name__ == "__main__":
    unittest.main()
