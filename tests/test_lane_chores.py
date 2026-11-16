"""The scheduler's two local chores (D15 quota reset fallback, the status line) and the E9 line around them: the local model is asked only
to read a reset time or to word a status; escalation, gates, review, verify, the runner and the G3 scan never reach it."""
import inspect, json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import test_lanes as tl  # noqa: E402
from test_local_llm import FakeOllama, free_port  # noqa: E402
from forgelib import common, lanechores, lanes, runner  # noqa: E402

ROOT = os.path.realpath(os.path.join(HERE, ".."))
NOW = 1_800_000_000.0


class Chores(tl.Case):
    def setUp(self):
        super().setUp()
        self.fake = FakeOllama()
        self.addCleanup(self.fake.close)
        self.fake.content = '{"reset": "14:30"}'
        self.bin = tempfile.mkdtemp(dir=tl.TMP)
        with open(os.path.join(self.bin, "claude"), "w") as f:
            f.write('#!/bin/bash\necho "$@" >> "$FAKE_CLAUDE_LOG"\nprintf "{}"\n')
        os.chmod(os.path.join(self.bin, "claude"), 0o755)
        self.claude_log = os.path.join(self.bin, "calls.log")
        os.environ["FAKE_CLAUDE_LOG"] = self.claude_log
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = self.bin + os.pathsep + self.old_path
        self.addCleanup(lambda: os.environ.update(PATH=self.old_path))
        self.use_local()

    def use_local(self, **over):
        c = {"enabled": True, "url": f"http://127.0.0.1:{self.fake.port}", "model": "lfm3", "keep_alive": "30m", "timeout_s": 1.0}
        c.update(over)
        self.cfg["local_llm"] = c

    def chat_calls(self):
        return [r for r in self.fake.requests if r["path"] == "/api/chat"]

    def haiku_calls(self):
        return open(self.claude_log).read().splitlines() if os.path.exists(self.claude_log) else []

    def hit(self, text):
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 1, "Stopped", "builder infrastructure failure (quota, auth or hung)", text)
        self.tick(advance=1)

    # ---- quota reset (D15)

    def test_the_model_is_asked_only_when_the_code_parser_finds_nothing(self):
        self.hit("usage limit reached, resets 7pm")
        self.assertEqual(self.chat_calls(), [])
        self.assertEqual(self.points("quota.limit_hit")[0]["attrs"]["reset_at"], "parsed")

    def test_a_valid_answer_is_parsed_by_the_same_parser_and_pauses_until_then(self):
        self.hit("Usage limit hit. Your allowance returns at 14:30.")  # the code parser needs 'resets'; the model reads this phrase (G-07 L02: it must be in the text)
        self.assertEqual(len(self.chat_calls()), 1)
        until = self.L.s["paused_until"]
        self.assertGreater(until, self.clock.t)
        self.assertLessEqual(until - self.clock.t, 86400 + 60)
        self.assertEqual(self.points("quota.limit_hit")[0]["attrs"]["reset_at"], "parsed")
        self.assertEqual(self.opus.prompts, [], "a usage limit is not escalated")

    def test_a_time_the_model_invents_is_not_in_the_message_so_the_default_backoff_applies(self):
        self.hit("Usage limit hit. Back after lunch.")  # G-07 L02: the model answers 14:30, the text never says it
        self.assertAlmostEqual(self.L.s["paused_until"] - self.clock.t, lanes.USAGE_BACKOFF_S, delta=60)
        self.assertEqual(self.points("quota.limit_hit")[0]["attrs"]["reset_at"], "default")

    def test_a_null_answer_a_bad_answer_or_no_server_fall_back_to_the_default_backoff(self):
        for content in ('{"reset": null}', '{"reset": "tomorrow"}', "not json"):
            self.setUp()
            self.fake.content = content
            self.use_local()
            self.hit("usage limit, no time given")
            self.assertAlmostEqual(self.L.s["paused_until"] - self.clock.t, lanes.USAGE_BACKOFF_S, delta=60, msg=content)
            self.assertEqual(self.points("quota.limit_hit")[0]["attrs"]["reset_at"], "default")
        self.setUp()
        self.use_local(url=f"http://127.0.0.1:{free_port()}")
        self.hit("usage limit, no time given")
        self.assertAlmostEqual(self.L.s["paused_until"] - self.clock.t, lanes.USAGE_BACKOFF_S, delta=60)

    def test_the_quota_chore_never_goes_to_haiku(self):
        self.use_local(url=f"http://127.0.0.1:{free_port()}")
        self.hit("usage limit, no time given")
        self.assertEqual(self.haiku_calls(), [])

    def test_a_disabled_route_asks_nobody(self):
        self.use_local(enabled=False)
        self.hit("usage limit, no time given")
        self.assertEqual((self.chat_calls(), self.haiku_calls()), ([], []))
        self.assertAlmostEqual(self.L.s["paused_until"] - self.clock.t, lanes.USAGE_BACKOFF_S, delta=60)

    def test_the_prompt_the_model_sees_is_the_redacted_message(self):
        secret = "ghp_" + "d" * 36
        self.hit(f"usage limit with {secret} inside, nothing else")
        body = json.dumps(self.chat_calls()[0]["body"])
        self.assertNotIn(secret, body)

    # ---- status line

    def status_lines(self):
        self.L.write_status(self.L.tasks(), force=True)
        return [l for l in self.status_text().splitlines() if l.startswith("status ")]

    def running(self, stage="build", rounds=0):
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.set_runner("T-1", stage)
        path = os.path.join(runner.run_dir("p", "T-1"), "state.json")
        st = json.load(open(path))
        st["fix_round"] = rounds
        common.write_atomic(path, json.dumps(st))

    def test_a_good_local_line_is_used(self):
        self.running("review", 1)
        self.fake.content = '{"line": "T-1 Review, fix round 1"}'
        self.assertEqual(self.status_lines(), ["status T-1: T-1 Review, fix round 1"])

    def test_a_line_that_misses_the_task_or_the_stage_or_is_too_long_becomes_the_template(self):
        for content in ('{"line": "all good here"}', '{"line": "T-1 doing something"}', json.dumps({"line": "T-1 Review " + "x" * 200}), "nope"):
            self.setUp()
            self.use_local()
            self.fake.content = content
            self.running("review", 2)
            self.assertEqual(self.status_lines(), ["status T-1: T-1 review, fix round 2"], content)

    def test_no_server_gives_the_template_and_never_calls_haiku(self):
        self.use_local(url=f"http://127.0.0.1:{free_port()}")
        self.running("build", 0)
        self.assertEqual(self.status_lines(), ["status T-1: T-1 build, fix round 0"])
        self.assertEqual(self.haiku_calls(), [])

    def test_the_line_is_made_once_per_stage_and_round_and_at_most_two_calls_a_pass(self):
        for i in range(1, 4):
            self.add(f"T-{i}", tier=3)
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        for i in range(1, 4):
            self.set_runner(f"T-{i}", "build")
        self.fake.content = '{"line": "T-1 Build, first attempt"}'
        self.L.write_status(self.L.tasks(), force=True)
        self.assertEqual(len(self.chat_calls()), 2)
        self.L.write_status(self.L.tasks(), force=True)
        self.assertEqual(len(self.chat_calls()), 3, "the third Task is done on the next pass; the first two are kept")
        self.L.write_status(self.L.tasks(), force=True)
        self.assertEqual(len(self.chat_calls()), 3)

    def test_the_line_is_in_the_status_note_beside_the_lane_line_the_ui_parses(self):
        self.running("build", 0)
        s = self.status_text()
        self.assertIn("lane1: T-1 (tier 2) running", s)
        self.L.write_status(self.L.tasks(), force=True)
        self.assertRegex(self.status_text(), r"(?m)^status T-1: .+$")


class Guard(unittest.TestCase):
    NEW = ("lanes.py", "runner.py", "runner_nodes.py", "irreversible.py", "uiwrite.py", "uiserver.py", "tasknote.py", "agentguard.py", "orchestration.py")

    def src(self, name):
        return open(os.path.join(ROOT, "bin", "forgelib", name)).read()

    def test_only_lanechores_mentions_the_local_route_among_the_scheduler_files(self):
        for name in self.NEW:
            self.assertNotIn("local_llm", self.src(name), name)
        self.assertIn("local_llm", self.src("lanechores.py"))
        self.assertNotIn("local_llm", open(os.path.join(ROOT, "bin", "lanes")).read())
        self.assertNotIn("local_llm", open(os.path.join(ROOT, "bin", "runner")).read())

    def test_nothing_that_decides_imports_lanechores(self):
        for name in ("runner.py", "runner_nodes.py", "irreversible.py", "uiwrite.py", "tasknote.py", "agentguard.py"):
            self.assertNotIn("lanechores", self.src(name), name)

    def test_the_escalation_gate_and_recovery_code_never_calls_a_chore(self):
        for fn in (lanes.Lanes.escalate, lanes.Lanes.apply_decision, lanes.Lanes.hard_block, lanes.Lanes.check_gates, lanes.Lanes.gate_status,
                   lanes.Lanes.recover, lanes.Lanes.retry_escalations, lanes.Lanes.launch, lanes.Lanes.cmd_gate):
            self.assertNotIn("chore", inspect.getsource(fn), fn.__name__)

    def test_the_chore_module_only_names_the_two_small_chores(self):
        src = self.src("lanechores.py")
        self.assertRegex(src, r'chore\("quota_reset"')
        self.assertRegex(src, r'chore\("status_line"')
        self.assertEqual(src.count("local_llm.chore("), 2)
        self.assertEqual(src.count("haiku=False"), 2)


if __name__ == "__main__":
    unittest.main()
