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

    def test_a_check_may_escalate_itself_to_required_and_then_blocks(self):
        r = self.run_with([("opt", "optional", "machine")], {"opt": lambda c: checks.R("fail", "down", level="required")})
        self.assertEqual(checks.status(r)[:2], ("red", ["opt"]))
        self.assertEqual(r["opt"]["level"], "required")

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

    def test_scoped_entry_runs_only_for_its_projects(self):
        entries = reg(("shared", "required", "project"), ("mine", "required", "project"))
        entries[1]["projects"] = ["lab"]
        ok = {k: (lambda c: checks.R("pass")) for k in ("shared", "mine")}
        with mock.patch.object(checks, "registry", return_value=entries), mock.patch.dict(checks.IMPL, ok, clear=True):
            self.assertEqual(sorted(checks.run(Ctx("full", "lab"))[0]), ["mine", "shared"])
            self.assertEqual(sorted(checks.run(Ctx("full", "forge-selftest"))[0]), ["shared"])
            self.assertEqual(sorted(checks.run(Ctx("full", None))[0]), [])

    def test_only_cannot_pull_in_a_scoped_entry_for_another_project(self):
        entries = reg(("mine", "required", "project"))
        entries[0]["projects"] = ["lab"]
        with mock.patch.object(checks, "registry", return_value=entries), \
                mock.patch.dict(checks.IMPL, {"mine": lambda c: checks.R("pass")}, clear=True):
            self.assertEqual(checks.run(Ctx("full", "other"), only=["mine"])[0], {})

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


class KimiQuota(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="kimi-home-")
        os.makedirs(os.path.join(self.home, "credentials"))
        self.tok = "kimi-oauth-" + "T" * 40
        self.env = mock.patch.dict(os.environ, {"KIMI_CODE_HOME": self.home})
        self.env.start()
        self.addCleanup(self.env.stop)

    def cred(self, expires_in):
        import json, time
        with open(os.path.join(self.home, "credentials", "kimi-code.json"), "w") as f:
            json.dump({"access_token": self.tok, "expires_at": int(time.time()) + expires_in}, f)

    def test_reset_of_the_exhausted_limit(self):
        self.cred(600)
        usages = {"usages": {"limit_5h": {"used_ratio": 0, "reset_time": "2026-11-12T11:05:33Z"},
                             "limit_month_total": {"used_ratio": 1, "reset_time": "2026-11-15T00:00:00Z"}}}
        with mock.patch.object(checks, "_http", return_value=(200, usages)) as h:
            reset, why = checks.kimi_quota_reset()
        self.assertEqual((reset, why), ("2026-11-15T00:00:00Z", None))
        self.assertEqual(h.call_args[0][2], None)  # GET
        d = checks.kimi_quota_detail(reset, why)
        self.assertEqual(d, "Kimi quota exhausted until 2026-11-15 (00:00 UTC)")
        self.assertNotIn(self.tok, d)

    def test_expired_token_is_not_used(self):
        self.cred(-10)
        with mock.patch.object(checks, "_http") as h:
            reset, why = checks.kimi_quota_reset()
        h.assert_not_called()
        self.assertIsNone(reset)
        self.assertIn("reset date unavailable", checks.kimi_quota_detail(reset, why))

    def test_http_error_fails_open_without_the_token(self):
        self.cred(600)
        with mock.patch.object(checks, "_http", return_value=(401, {"error": "nope"})):
            reset, why = checks.kimi_quota_reset()
        self.assertEqual((reset, why), (None, "usage endpoint HTTP 401"))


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


class NoOpenRouterRouting(unittest.TestCase):
    class C:
        def __init__(self, cfg):
            self.cfg = cfg

    def result(self, cfg):
        return checks.c_no_openrouter(self.C(cfg))

    def test_clean_config_passes(self):
        cfg = {"reviewers": {"zai": {"route": "api", "model_id": "glm-5.3"}}, "roles": {"build": {"tier2": {"base_url": "https://api.z.ai/api/anthropic"}}}}
        self.assertEqual(self.result(cfg)["result"], "pass")

    def test_reviewer_fallback_key_fails(self):
        cfg = {"reviewers": {"kimi": {"fallback": "anything"}}, "roles": {}}
        r = self.result(cfg)
        self.assertEqual((r["result"], "reviewers.kimi.fallback" in r["detail"]), ("fail", True))

    def test_tier_route_to_openrouter_fails(self):
        cfg = {"reviewers": {}, "roles": {"build": {"tier3": {"base_url": "https://openrouter.ai/api/v1"}}}}
        r = self.result(cfg)
        self.assertEqual((r["result"], "roles.build.tier3.base_url" in r["detail"]), ("fail", True))

    def test_code_calling_the_host_fails(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "bin", "forgelib"))
            for rel in ("bin/review", "bin/build", "bin/forgelib/checks.py"):
                open(os.path.join(d, rel), "w").write("x")
            open(os.path.join(d, "bin", "review"), "w").write('URL = "https://openrouter.ai/api/v1/chat/completions"')
            with mock.patch.object(checks.common, "FORGE", d):
                r = self.result({"reviewers": {}, "roles": {}})
        self.assertEqual((r["result"], "bin/review" in r["detail"]), ("fail", True))


class LiveForgePinned(unittest.TestCase):
    def live(self, op=None):
        d = tempfile.mkdtemp(prefix="forge-live-")
        g = lambda *a: subprocess.run(["git", "-C", d, *a], check=True, capture_output=True)
        g("init", "-q")
        open(os.path.join(d, "SKILL.md"), "w").write("forge\n")
        g("add", ".")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "pin")
        if op:
            op(d, g)
        return d

    def result(self, d):
        with mock.patch.object(checks.common, "LIVE_FORGE", d):
            return checks.c_live_forge_pinned(None)

    def run_one(self, d):
        from types import SimpleNamespace
        with mock.patch.object(checks.common, "LIVE_FORGE", d):
            results, _ = checks.run(SimpleNamespace(cfg={}, mode="full", project=None), only={"live-forge-pinned"})
        return results

    def test_pinned_clean_copy_passes(self):
        d = self.live(lambda d, g: g("tag", "forge-stable"))
        r = self.result(d)
        self.assertEqual(r["result"], "pass")
        self.assertIn("forge-stable", r["detail"])

    def test_an_annotated_forge_stable_tag_peels_to_its_commit(self):
        d = self.live(lambda d, g: g("-c", "user.name=t", "-c", "user.email=t@t", "tag", "-a", "-m", "pin", "forge-stable"))
        r = self.result(d)
        self.assertEqual(r["result"], "pass", r)

    def test_drift_from_the_tag_fails(self):
        def drift(d, g):
            g("tag", "forge-stable")
            open(os.path.join(d, "SKILL.md"), "w").write("changed\n")
            g("add", ".")
            g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "drift")
        r = self.result(self.live(drift))
        self.assertEqual(r["result"], "fail")
        self.assertIn("forge-stable", r["detail"])

    def test_dirty_copy_fails(self):
        def dirty(d, g):
            g("tag", "forge-stable")
            open(os.path.join(d, "SKILL.md"), "w").write("uncommitted\n")
        r = self.result(self.live(dirty))
        self.assertEqual(r["result"], "fail")
        self.assertIn("local edits", r["detail"])

    def drifted(self):
        def drift(d, g):
            g("tag", "forge-stable")
            open(os.path.join(d, "SKILL.md"), "w").write("changed\n")
            g("add", ".")
            g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "drift")
        return self.live(drift)

    def test_a_drift_refusal_says_how_to_move_the_tag_and_where_to_run_it(self):
        d = self.drifted()
        hint = self.result(d)["hint"]
        self.assertIn(f"git -C {d} tag -f forge-stable HEAD", hint)

    def test_the_drift_refusal_says_in_words_when_to_move_the_tag_and_how_else_to_go_back(self):
        r = self.result(self.drifted())
        self.assertIn("updated on purpose", r["detail"])
        self.assertIn("move the tag", r["detail"])
        self.assertIn("check out forge-stable", r["detail"])

    def test_a_local_edits_refusal_says_to_commit_then_move_the_tag(self):
        def dirty(d, g):
            g("tag", "forge-stable")
            open(os.path.join(d, "SKILL.md"), "w").write("uncommitted\n")
        d = self.live(dirty)
        r = self.result(d)
        self.assertIn("commit or stash them first", r["detail"])
        self.assertIn("move the tag", r["detail"])
        self.assertIn(f"git -C {d} tag -f forge-stable HEAD", r["hint"])

    def test_moving_the_tag_with_the_hinted_command_clears_the_refusal(self):
        d = self.drifted()
        self.assertEqual(self.result(d)["result"], "fail")
        subprocess.run(["git", "-C", d, "tag", "-f", "forge-stable", "HEAD"], check=True, capture_output=True)
        self.assertEqual(self.result(d)["result"], "pass")

    def test_missing_tag_fails_with_the_pending_decision_hint(self):
        r = self.result(self.live())
        self.assertEqual(r["result"], "fail")
        self.assertIn("pending PO confirmation", r["hint"])

    def test_not_a_clone_fails(self):
        r = self.result(tempfile.mkdtemp(prefix="forge-live-"))
        self.assertEqual(r["result"], "fail")
        self.assertIn("not a git clone", r["detail"])

    def test_a_drift_from_a_real_pin_blocks_preflight(self):
        def drift(d, g):
            g("tag", "forge-stable")
            open(os.path.join(d, "SKILL.md"), "w").write("changed\n")
            g("add", ".")
            g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "drift")
        r = self.run_one(self.live(drift))
        self.assertEqual(checks.status(r)[:2], ("red", ["live-forge-pinned"]))
        self.assertEqual(r["live-forge-pinned"]["level"], "required")

    def test_without_the_tag_it_only_warns_until_the_po_pins(self):
        r = self.run_one(self.live())
        self.assertEqual(r["live-forge-pinned"]["result"], "warn")
        self.assertEqual(checks.status(r), ("amber", [], ["live-forge-pinned"]))
