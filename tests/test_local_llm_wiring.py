import re, copy, json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
ROOT = os.path.realpath(os.path.join(HERE, ".."))
sys.path.insert(0, BIN)
sys.path.insert(0, HERE)
from forgelib import common, events, ledger, local_llm, render  # noqa: E402
from test_build_obs import FAKE_GH, repo  # noqa: E402
from test_local_llm import ANSWER_MARKER, MARKER, Base, FakeOllama, free_port, spool  # noqa: E402
from test_telemetry import CFG as TELE_CFG  # noqa: E402

TMP = tempfile.mkdtemp(prefix="forge-local-llm-wiring-")


class LessonsRoutes(Base):
    HAIKU_REPLY = json.dumps({"type": "result", "result": "Sure!\n- from haiku\n- second one",
                              "modelUsage": {"claude-haiku-5-5": {"inputTokens": 3, "outputTokens": 9}}})

    def setUp(self):
        super().setUp()
        self.p, self.t, self.run = "lw", f"T-{abs(hash(self.id())) % 10**6}", "run-1"
        self.claude_reply = self.HAIKU_REPLY
        self.vault = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(self.vault, self.p))
        self.note = os.path.join(self.vault, self.p, self.t + "-x.md")
        open(self.note, "w").write("---\ntype: task\n---\n")
        ledger.event("verify", "verifier", "pass", "x", project=self.p, task=self.t)
        common.write_atomic(render.meta_path(self.p, self.t), json.dumps({"lessons_run": self.run}))
        self.render = mock.MagicMock()
        self.cfg_dict = copy.deepcopy(TELE_CFG)
        self.cfg_dict["roles"] = {"status_and_notes": "local"}
        self.cfg_dict.update(self.cfg())
        for target in (mock.patch.object(common, "vault_forge", return_value=self.vault),
                       mock.patch.object(common, "load_cfg", side_effect=lambda: self.cfg_dict),
                       mock.patch.object(render, "render", self.render)):
            target.start()
            self.addCleanup(target.stop)

    def calls(self):
        return [r for r in ledger.read(self.p, self.t) if r.get("kind") == "call"]

    def lessons(self):
        pth = render.lessons_path(self.p, self.t)
        return open(pth).read() if os.path.exists(pth) else None

    def test_a_local_answer_is_used_and_logs_no_ledger_row(self):
        self.fake.mode = "text"
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), ["- a lesson", "- another"])
        self.assertEqual(self.lessons(), "- a lesson\n- another\n")
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.claude_calls(), [])
        self.render.assert_called_once()

    def test_only_the_first_three_bullets_are_kept(self):
        self.fake.content = "- one\n- two\n- three\n- four"
        self.assertEqual(len(render.draft_lessons(self.p, self.t, run=self.run)), 3)

    def test_prose_around_the_bullets_fails_the_check_and_haiku_answers_as_today(self):
        self.fake.content = "Here are some lessons:\n- local one"
        self.fake.mode = "good"
        got = render.draft_lessons(self.p, self.t, run=self.run)
        self.assertEqual(got, ["- from haiku", "- second one"])
        rows = self.calls()
        self.assertEqual([r["role"] for r in rows], ["lessons:haiku"])
        self.assertEqual((rows[0]["in"], rows[0]["out"]), (3, 9))
        self.assertNotEqual(rows[0]["model"], "local")
        sent = "\n".join(self.claude_calls())
        self.assertIn("--model haiku", sent)
        self.assertIn(render.LESSONS_PROMPT[:60], sent)  # the prompt Haiku got is today's, unchanged
        self.assertNotIn("Every line starts with", sent)  # the stored system text is not added to Haiku's prompt for this chore

    def test_no_server_goes_to_haiku(self):
        self.cfg_dict["local_llm"]["url"] = f"http://127.0.0.1:{free_port()}"
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), ["- from haiku", "- second one"])

    def test_no_server_and_no_claude_leaves_the_lessons_empty_and_does_not_raise(self):
        self.cfg_dict["local_llm"]["url"] = f"http://127.0.0.1:{free_port()}"
        self.have_claude = False
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), [])
        self.assertIsNone(self.lessons())

    def test_failed_haiku_is_logged_as_an_error_row_as_before(self):
        self.cfg_dict["local_llm"]["enabled"] = False
        self.claude_reply = json.dumps({"type": "result", "result": ""})
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), [])
        self.assertEqual([r["outcome"] for r in self.calls()], ["error"])

    def test_without_a_local_llm_section_nothing_changes(self):
        del self.cfg_dict["local_llm"]
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), ["- from haiku", "- second one"])
        self.assertEqual(self.fake.requests, [])

    def test_a_superseded_run_never_reaches_the_model(self):
        self.assertEqual(render.draft_lessons(self.p, self.t, run=None), [])
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(self.claude_calls(), [])

    def test_a_run_superseded_during_the_local_call_writes_nothing(self):
        real = local_llm.run

        def run_then_supersede(*a, **k):
            r = real(*a, **k)
            common.write_atomic(render.meta_path(self.p, self.t), json.dumps({"lessons_run": None}))
            return r
        with mock.patch.object(local_llm, "run", side_effect=run_then_supersede):
            self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), [])
        self.assertIsNone(self.lessons())
        self.render.assert_not_called()

    def test_the_prompt_never_reaches_the_spool(self):
        self.fake.mode = "text"
        render.draft_lessons(self.p, self.t, run=self.run)
        path = os.path.join(self.state, "events", self.p, self.t + ".jsonl")
        text = open(path).read()
        self.assertIn('"route":"local"', text)
        self.assertNotIn("EVENTS:", text)


FAKE_CLAUDE_BUILDER = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_DIR"]
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s1"}), flush=True)
print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": os.environ["FAKE_RESULT"],
                  "session_id": "s1", "num_turns": 1, "usage": {"input_tokens": 1, "output_tokens": 1}}), flush=True)
sys.exit(1)
'''


class BuildErrorLabel(Base):
    """bin/build asks the local model for a label only when the regex classes say `unknown`."""

    def run_build(self, task, text, local=True):
        fake = tempfile.mkdtemp(dir=TMP)
        for name, body in (("gh", FAKE_GH), ("claude", FAKE_CLAUDE_BUILDER)):
            p = os.path.join(fake, name)
            open(p, "w").write(body)
            os.chmod(p, 0o755)
        cfgfile = os.path.join(fake, "config.toml")
        with open(common.CFG) as src:  # the real config may already have a [local_llm] table; two of them is invalid TOML
            cfg_text = re.sub(r"(?ms)^\[local_llm\].*?(?=^\[|\Z)", "", src.read())
        with open(cfgfile, "w") as dst:
            dst.write(cfg_text)
        if local:
            with open(cfgfile, "a") as f:
                f.write(f'\n[local_llm]\nenabled = true\nurl = "http://127.0.0.1:{self.fake.port}"\nmodel = "lfm3"\nkeep_alive = "30m"\ntimeout_s = 2\n')
        vault = os.path.join(fake, "vault")  # bin/build's G1 gate fails closed without a readable vault (forgelib/gates.py)
        os.makedirs(os.path.join(vault, "Forge"))
        with open(cfgfile, "a") as f:
            f.write(f'\n[vault]\npath = "{vault}"\nforge_dir = "Forge"\n')
        env = dict(os.environ, PATH=fake + os.pathsep + os.environ["PATH"], FAKE_DIR=fake, FAKE_RESULT=text, FORGE_CONFIG=cfgfile,
                   FORGE_STATE_DIR=self.state)
        wt = repo(task)
        proc = subprocess.run([sys.executable, os.path.join(BIN, "build"), "--tier", "1", "--worktree", wt, "--prompt", "do it",
                               "--project", "bo", "--task", task], capture_output=True, text=True, env=env, cwd=wt, timeout=120)
        self.assertEqual(proc.returncode, 75, proc.stderr + proc.stdout)
        builder_calls = len(open(os.path.join(fake, "calls.jsonl")).read().splitlines())
        recs = spool(self.state, "bo", task)
        failed = [r for r in recs if r["name"] == "call.failed"]
        self.assertEqual(len(failed), 1)
        return failed[0]["attrs"]["error_class"], builder_calls, recs

    def test_an_unknown_text_gets_the_local_label(self):
        self.fake.content = '{"class": "auth"}'
        cls, calls, recs = self.run_build("T-lb1", "error: outside europe, access denied")
        self.assertEqual(cls, "auth")
        self.assertEqual(len(self.fake.requests), 1)
        self.assertEqual(self.fake.requests[0]["body"]["format"]["properties"]["class"]["enum"], list(events.ERROR_CLASSES))
        self.assertEqual(calls, 1)
        spans = [r for r in recs if r["name"] == "model.call" and r["attrs"].get("node") == "error_label"]
        self.assertEqual(len(spans), 1)

    def test_a_text_the_regex_knows_never_calls_the_model(self):
        cls, _, _ = self.run_build("T-lb2", "error: 429 rate limit: usage limit reached")
        self.assertEqual(cls, "rate_limit")
        self.assertEqual(self.fake.requests, [])

    def test_a_label_outside_the_enum_keeps_unknown_and_never_calls_haiku(self):
        self.fake.mode = "wrongclass"
        cls, calls, _ = self.run_build("T-lb3", "error: outside europe, access denied")
        self.assertEqual(cls, "unknown")
        self.assertEqual(calls, 1)

    def test_no_server_keeps_unknown(self):
        self.fake.close()
        cls, calls, _ = self.run_build("T-lb4", "error: outside europe, access denied")
        self.assertEqual((cls, calls), ("unknown", 1))

    def test_a_disabled_route_keeps_unknown_without_a_call(self):
        cls, _, _ = self.run_build("T-lb5", "error: outside europe, access denied", local=False)
        self.assertEqual(cls, "unknown")
        self.assertEqual(self.fake.requests, [])

    def test_the_error_text_never_reaches_the_spool(self):
        _, _, recs = self.run_build("T-lb6", "error: outside europe, access denied")
        self.assertNotIn("outside europe", json.dumps(recs))


class LocalLlmCheck(Base):
    """bin/checks `local-llm`: report only, never blocking."""

    def ctx(self, **over):
        from types import SimpleNamespace
        return SimpleNamespace(cfg=self.cfg(**over), mode="full", project=None)

    def check(self, **over):
        from forgelib import checks
        return checks.IMPL["local-llm"](self.ctx(**over))

    def test_it_is_in_the_registry_as_an_optional_check_outside_quick_mode(self):
        from forgelib import checks
        (entry,) = [c for c in checks.registry() if c["id"] == "local-llm"]
        self.assertEqual(entry["level"], "optional")
        self.assertFalse(entry.get("quick", False))
        self.assertIn("local-llm", checks.IMPL)

    def test_server_up_model_present_and_a_fast_answer_passes(self):
        r = self.check(timeout_s=5)
        self.assertEqual(r["result"], "pass", r)
        chats = [q for q in self.fake.requests if q["path"] == "/api/chat"]
        self.assertEqual(len(chats), 2)  # one warm-up, one timed
        self.assertEqual(chats[1]["body"]["options"]["num_predict"], 1)
        self.assertIs(chats[1]["body"]["think"], False)

    def test_a_missing_model_fails_with_the_pull_hint(self):
        self.fake.tags = ["qwen3.5:4b"]
        r = self.check()
        self.assertEqual(r["result"], "fail")
        self.assertIn("lfm3", r["detail"])
        self.assertIn("ollama pull lfm3", r["hint"])

    def test_no_server_fails_with_the_start_hint(self):
        r = self.check(url=f"http://127.0.0.1:{free_port()}")
        self.assertEqual(r["result"], "fail")
        self.assertIn("Ollama", r["hint"])

    def test_a_slow_answer_fails(self):
        from forgelib import local_llm as ll
        self.fake.mode = "slow"
        res, detail = ll.probe(ll.settings(self.cfg(timeout_s=5)), limit_s=0.3)
        self.assertEqual(res, "fail")
        self.assertIn("limit", detail)

    def test_off_or_missing_section_is_a_skip(self):
        from forgelib import checks
        from types import SimpleNamespace
        self.assertEqual(checks.IMPL["local-llm"](SimpleNamespace(cfg={}, mode="full", project=None))["result"], "skip")
        self.assertEqual(self.check(enabled=False)["result"], "skip")

    def test_run_turns_a_failure_into_a_warning_so_it_never_blocks(self):
        from forgelib import checks
        ctx = self.ctx(url=f"http://127.0.0.1:{free_port()}")
        results, _ = checks.run(ctx, only={"local-llm"})
        self.assertEqual(results["local-llm"]["result"], "warn")
        self.assertEqual(checks.status(results)[0], "amber")


class E9Guard(unittest.TestCase):
    """No gate, review, verify, escalation or G3 code path may call the local model: only these files mention the module."""
    ALLOWED = {"bin/forgelib/local_llm.py", "bin/forgelib/render.py", "bin/build", "bin/forgelib/checks.py", "bin/forgelib/lanechores.py",
               "tests/test_local_llm.py", "tests/test_local_llm_wiring.py", "tests/test_lane_chores.py", "tests/test_g07_chores.py", "tests/test_g07_minors.py",
               # slice 3b: the improvement loop (it reads the decision log and the prompt store; it is never on a decision path)
               "bin/llm-loop", "bin/forgelib/local_llm_evals.py", "bin/forgelib/local_llm_loop.py", "bin/forgelib/local_llm_versions.py",
               "bin/forgelib/uillm.py", "tests/test_llm_evals.py", "tests/test_llm_loop.py", "tests/test_llm_api.py"}
    LOOP_FILES = ("bin/llm-loop", "bin/forgelib/local_llm_evals.py", "bin/forgelib/local_llm_loop.py", "bin/forgelib/local_llm_versions.py",
                  "bin/forgelib/uillm.py")
    CODE = (".py", ".sh", ".ts", ".js", "")
    FORBIDDEN_NAME = ("review", "verify", "gate", "runner", "ralph")

    def files(self):
        """The repo's tracked files: git-ignored caches and untracked scratch are not forge's code."""
        out = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, text=True, check=True).stdout
        tracked = [p for p in out.split("\0") if p]
        self.assertTrue(tracked, "git ls-files listed nothing; the scan would pass vacuously")
        for rel in tracked:
            path = os.path.join(ROOT, rel)
            if os.path.splitext(rel)[1] in self.CODE and not os.path.islink(path):
                yield rel

    def test_only_the_listed_files_mention_local_llm(self):
        hits = set()
        for rel in self.files():
            try:
                with open(os.path.join(ROOT, rel), errors="ignore") as f:
                    if "local_llm" in f.read():
                        hits.add(rel)
            except OSError:
                continue
        self.assertEqual(hits - self.ALLOWED, set())

    def test_no_file_named_like_a_gate_a_review_a_verifier_a_runner_or_ralph_mentions_it(self):
        for rel in self.files():
            base = os.path.basename(rel)
            if any(w in base for w in self.FORBIDDEN_NAME) and not rel.startswith("tests/"):
                with open(os.path.join(ROOT, rel), errors="ignore") as f:
                    self.assertNotIn("local_llm", f.read(), rel)

    def test_the_module_itself_imports_nothing_that_decides_anything(self):
        src = open(os.path.join(BIN, "forgelib", "local_llm.py")).read()
        self.assertIn("from . import common, events, ledger", src)
        self.assertNotRegex(src, r"(?m)^\s*(from|import)\s+.*\b(gates|runner|review|ralph|findings|reap|watch)\b")

    def test_the_loop_files_import_nothing_that_decides_anything(self):
        for rel in self.LOOP_FILES:
            with open(os.path.join(ROOT, rel)) as f:
                src = f.read()
            self.assertNotRegex(src, r"(?m)^\s*(from|import)\s+.*\b(gates|runner|runner_nodes|review|ralph|findings|reap|watch|irreversible|lanes)\b", rel)

    def test_only_the_loop_the_panel_and_their_tests_import_the_loop_modules(self):
        hits = set()
        for rel in self.files():
            with open(os.path.join(ROOT, rel), errors="ignore") as f:
                if re.search(r"local_llm_(loop|evals|versions)", f.read()):
                    hits.add(rel)
        self.assertEqual(hits - set(self.LOOP_FILES) - {"tests/test_llm_evals.py", "tests/test_llm_loop.py", "tests/test_llm_api.py",
                                                       "tests/test_local_llm_wiring.py"}, set())

    def test_the_lane_scheduler_only_names_the_loop_command_never_the_module(self):
        with open(os.path.join(ROOT, "bin", "forgelib", "lanes.py")) as f:
            src = f.read()
        self.assertIn("llm-loop", src)
        self.assertNotIn("local_llm", src)

    def test_the_guard_sees_the_wiring_it_is_meant_to_police(self):
        found = set()
        for rel in ("bin/build", "bin/forgelib/render.py"):
            with open(os.path.join(ROOT, rel)) as f:
                if "local_llm" in f.read():
                    found.add(rel)
        self.assertEqual(found, {"bin/build", "bin/forgelib/render.py"})


if __name__ == "__main__":
    unittest.main()
