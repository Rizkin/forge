import json, os, stat, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-events-test-")
sys.path.insert(0, BIN)
from forgelib import common, events  # noqa: E402

MARKER = "SECRETMARKER-prompt text diff --git a/x b/x"


def fresh_state():
    d = tempfile.mkdtemp(dir=TMP)
    os.environ["FORGE_STATE_DIR"] = d
    for k in ("FORGE_PARENT_SPAN", "FORGE_TRACE_RUN", "FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE"):
        os.environ.pop(k, None)
    return d


def spool(state, project="p1", task="T-1"):
    path = os.path.join(state, "events", project, task + ".jsonl")
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path).read().splitlines()]


def errors(state):
    p = os.path.join(state, "errors.log")
    return open(p).read() if os.path.exists(p) else ""


class SpoolFormat(unittest.TestCase):
    def setUp(self):
        self.state = fresh_state()

    def test_span_writes_a_start_record_now_and_an_end_record_on_exit(self):
        with events.span("step.build", project="p1", task="T-1", attrs={"tier": 2}) as s:
            mid = spool(self.state)
            self.assertEqual([r["type"] for r in mid], ["start"])
            s.set(exit_code=0, outcome="pass")
        recs = spool(self.state)
        self.assertEqual([r["type"] for r in recs], ["start", "end"])
        start, end = recs
        for r in recs:
            self.assertEqual(r["v"], 1)
            self.assertEqual((r["name"], r["project"], r["task"]), ("step.build", "p1", "T-1"))
            self.assertEqual(len(r["trace_id"]), 32)
            self.assertEqual(len(r["span_id"]), 16)
            self.assertIsInstance(r["ts"], float)
        self.assertEqual(start["span_id"], end["span_id"])
        self.assertEqual(start["attrs"], {"tier": 2})
        self.assertEqual(end["attrs"], {"exit_code": 0, "outcome": "pass"})
        self.assertLessEqual(start["ts"], end["ts"])

    def test_spool_file_is_mode_600_and_lives_under_events(self):
        events.point("quota.limit_hit", project="p1", task="T-1", attrs={"route": "cli:claude"})
        path = os.path.join(self.state, "events", "p1", "T-1.jsonl")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        r = spool(self.state)[0]
        self.assertEqual((r["type"], r["name"], r["attrs"]), ("point", "quota.limit_hit", {"route": "cli:claude"}))

    def test_driver_events_go_to_the_lanes_file(self):
        events.point("driver.exit", project="p1", task="_lanes", attrs={"reason": "drained"})
        self.assertEqual(spool(self.state, "p1", "_lanes")[0]["name"], "driver.exit")

    def test_an_exception_closes_the_span_as_error_and_propagates(self):
        with self.assertRaises(ValueError):
            with events.span("step.check", project="p1", task="T-1"):
                raise ValueError("boom")
        end = spool(self.state)[-1]
        self.assertEqual((end["type"], end["attrs"].get("outcome")), ("end", "error"))

    def test_a_clean_system_exit_is_not_an_error(self):
        with self.assertRaises(SystemExit):
            with events.span("step.check", project="p1", task="T-1"):
                sys.exit(0)
        self.assertNotIn("outcome", spool(self.state)[-1]["attrs"])

    def test_nesting_sets_the_parent_id(self):
        with events.span("step.build", project="p1", task="T-1") as outer:
            with events.span("model.call", project="p1", task="T-1") as inner:
                pass
        recs = {r["name"]: r for r in spool(self.state) if r["type"] == "start"}
        self.assertEqual(recs["model.call"]["parent_id"], outer.id)
        self.assertEqual(inner.parent_id, outer.id)

    def test_explicit_timestamps_for_a_span_whose_times_are_known_later(self):
        s = events.start("tool.Bash", project="p1", task="T-1", ts=100.5)
        s.end(ts=101.25, ok=True)
        recs = spool(self.state)
        self.assertEqual([r["ts"] for r in recs], [100.5, 101.25])

    def test_heartbeat_is_a_record_and_is_rate_limited(self):
        s = events.start("model.call", project="p1", task="T-1")
        self.assertTrue(s.heartbeat(min_interval=60))
        self.assertFalse(s.heartbeat(min_interval=60))
        self.assertTrue(s.heartbeat(min_interval=0))
        types = [r["type"] for r in spool(self.state)]
        self.assertEqual(types, ["start", "heartbeat", "heartbeat"])

    def test_module_heartbeat_by_span_id(self):
        events.heartbeat("abcd" * 4, project="p1", task="T-1")
        r = spool(self.state)[0]
        self.assertEqual((r["type"], r["span_id"]), ("heartbeat", "abcd" * 4))


class Ids(unittest.TestCase):
    def setUp(self):
        self.state = fresh_state()

    def run_py(self, code, env_extra=None):
        env = dict(os.environ, FORGE_STATE_DIR=self.state, **(env_extra or {}))
        for k in ("FORGE_PARENT_SPAN",):
            if not (env_extra and k in env_extra):
                env.pop(k, None)
        r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {BIN!r})\nfrom forgelib import events\n{code}"],
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def set_current(self, project, task, started):
        with open(os.path.join(self.state, "current.json"), "w") as f:
            json.dump({"project": project, "task": task, "phase": "build", "started": started}, f)

    def test_processes_of_one_task_run_share_a_trace_id_through_current_json(self):
        self.set_current("p1", "T-1", "2026-11-15T10:00:00Z")
        a = self.run_py("print(events.start('step.build', project='p1', task='T-1').trace_id)")
        b = self.run_py("print(events.start('step.review', project='p1', task='T-1').trace_id)")
        self.assertEqual(a, b)
        self.assertEqual(len(a), 32)

    def test_a_new_run_of_the_same_task_gets_a_new_trace(self):
        self.set_current("p1", "T-1", "2026-11-15T10:00:00Z")
        a = events.trace_id_for("p1", "T-1")
        self.set_current("p1", "T-1", "2026-11-15T11:00:00Z")
        self.assertNotEqual(a, events.trace_id_for("p1", "T-1"))

    def test_current_json_of_another_task_does_not_leak_into_this_trace(self):
        self.set_current("p1", "T-1", "2026-11-15T10:00:00Z")
        self.assertNotEqual(events.trace_id_for("p1", "T-1"), events.trace_id_for("p1", "T-2"))
        self.assertEqual(events.trace_id_for("p1", "T-2"), events.trace_id_for("p1", "T-2"))

    def test_trace_run_env_overrides_for_the_lane_driver(self):
        os.environ["FORGE_TRACE_RUN"] = "2026-11-15T09:00:00Z"
        a = events.trace_id_for("p1", "_lanes")
        del os.environ["FORGE_TRACE_RUN"]
        self.assertNotEqual(a, events.trace_id_for("p1", "_lanes"))

    def test_parent_span_comes_from_the_environment(self):
        out = self.run_py("print(events.start('step.build', project='p1', task='T-1').parent_id)", {"FORGE_PARENT_SPAN": "feed" * 4})
        self.assertEqual(out, "feed" * 4)

    def test_span_env_hands_its_id_to_children(self):
        s = events.start("step.build", project="p1", task="T-1")
        self.assertEqual(s.env(), {"FORGE_PARENT_SPAN": s.id})

    def test_task_root_span_has_a_deterministic_id_and_is_the_default_parent(self):
        self.set_current("p1", "T-1", "2026-11-15T10:00:00Z")
        root = self.run_py("print(events.start('task', project='p1', task='T-1', span_id=events.root_span_id('p1', 'T-1')).id)")
        self.assertEqual(root, events.root_span_id("p1", "T-1"))
        child = self.run_py("print(events.start('step.build', project='p1', task='T-1').parent_id)")
        self.assertEqual(child, root)

    def test_no_current_run_means_no_default_parent(self):
        self.assertIsNone(events.start("step.build", project="p1", task="T-1").parent_id)


class FailOpen(unittest.TestCase):
    def test_a_state_dir_inside_a_git_worktree_writes_nothing_and_never_raises(self):
        repo = tempfile.mkdtemp(dir=TMP)
        subprocess.run(["git", "init", "-q", repo], check=True)
        os.environ["FORGE_STATE_DIR"] = os.path.join(repo, "state")
        with events.span("step.build", project="p1", task="T-1") as s:
            s.set(outcome="pass")
        events.point("quota.limit_hit", project="p1", task="T-1")
        self.assertFalse(os.path.exists(os.path.join(repo, "state", "events")))
        self.assertIn("worktree", errors(os.path.join(repo, "state")))

    def test_an_unwritable_state_dir_never_raises(self):
        blocker = os.path.join(tempfile.mkdtemp(dir=TMP), "file")
        open(blocker, "w").close()
        os.environ["FORGE_STATE_DIR"] = os.path.join(blocker, "sub")
        with events.span("step.build", project="p1", task="T-1") as s:
            s.set(outcome="pass")
        events.point("x", project="p1", task="T-1")
        events.heartbeat("abcd" * 4, project="p1", task="T-1")

    def test_the_caller_keeps_its_value_and_return_path(self):
        fresh_state()
        def work():
            with events.span("step.build", project="p1", task="T-1"):
                return 7
        self.assertEqual(work(), 7)

    def test_a_record_that_cannot_serialize_is_dropped_not_raised(self):
        state = fresh_state()
        s = events.start("step.build", project="p1", task="T-1")
        s.set(exit_code=float("nan"))
        s.end()
        self.assertNotIn("exit_code", spool(state)[-1]["attrs"])


class Allowlist(unittest.TestCase):
    def setUp(self):
        self.state = fresh_state()

    def test_unknown_keys_are_dropped_and_counted_without_their_values(self):
        events.point("call.failed", project="p1", task="T-1", attrs={"route": "cli:claude", "prompt": MARKER, "stderr": MARKER})
        self.assertEqual(spool(self.state)[0]["attrs"], {"route": "cli:claude"})
        log = errors(self.state)
        self.assertIn("prompt", log)
        self.assertNotIn("SECRETMARKER", log)

    def test_free_text_in_an_identifier_key_is_dropped(self):
        events.point("x", project="p1", task="T-1", attrs={"model": MARKER, "tool": "Bash"})
        self.assertEqual(spool(self.state)[0]["attrs"], {"tool": "Bash"})

    def test_identifier_values_follow_the_pattern(self):
        ok = ["glm-5.3", "opencode-go/deepseek-v4.1-flash", "cli:claude-on-zai", "C-10", "abc:" * 20]
        bad = ["abc:" * 20 + "x", "has space", "semi;colon", "new\nline", "", "quote'", "back`tick", "under score ok?", "$(cmd)"]
        for v in ok:
            self.assertEqual(events.sanitize({"model": v})[0], {"model": v}, v)
        for v in bad:
            self.assertEqual(events.sanitize({"model": v})[0], {}, repr(v))

    def test_fixed_vocabulary_keys_reject_anything_else(self):
        self.assertEqual(events.sanitize({"outcome": "pass"})[0], {"outcome": "pass"})
        self.assertEqual(events.sanitize({"outcome": "it printed a stack trace"})[0], {})
        self.assertEqual(events.sanitize({"error_class": "rate_limit"})[0], {"error_class": "rate_limit"})
        self.assertEqual(events.sanitize({"error_class": "429 Too Many Requests: key sk-abc"})[0], {})
        self.assertEqual(events.sanitize({"forge.reason": "run_end"})[0], {"forge.reason": "run_end"})
        self.assertEqual(events.sanitize({"openinference.span.kind": "LLM"})[0], {"openinference.span.kind": "LLM"})

    def test_numbers_and_booleans_pass_strings_do_not(self):
        c, d = events.sanitize({"exit_code": 1, "seconds": 2.5, "ok": True, "turns": "80", "tokens_in": [1]})
        self.assertEqual(c, {"exit_code": 1, "seconds": 2.5, "ok": True})
        self.assertEqual(sorted(d), ["tokens_in", "turns"])

    def test_content_keys_can_never_be_added(self):
        for k in ("input.value", "output.value", "llm.input_messages", "llm.output_messages", "message.content", "prompt", "diff", "text"):
            self.assertEqual(events.sanitize({k: "x"})[0], {}, k)

    def test_a_secret_shaped_identifier_is_dropped(self):
        self.assertEqual(events.sanitize({"model": "sk-" + "a" * 40})[0], {})

    def test_set_enforces_the_allowlist_too(self):
        with events.span("step.build", project="p1", task="T-1") as s:
            s.set(outcome="pass", stdout=MARKER)
        self.assertEqual(spool(self.state)[-1]["attrs"], {"outcome": "pass"})

    def test_project_and_task_fields_are_identifiers_too(self):
        events.point("x", project="p1", task=MARKER)
        raw = "".join(open(os.path.join(dp, f)).read() for dp, _, fs in os.walk(os.path.join(self.state, "events")) for f in fs)
        self.assertNotIn("SECRETMARKER", raw)


class Classify(unittest.TestCase):
    def test_error_text_becomes_a_class_never_itself(self):
        cases = {"HTTP 429 Too Many Requests": "rate_limit", "usage limit reached": "rate_limit", "quota exceeded": "rate_limit",
                 "401 unauthorized": "auth", "invalid api key": "auth", "Insufficient balance, top up": "balance",
                 "no output within 120s (hung)": "timeout", "overall timeout 1800s": "timeout", "something odd": "unknown", "": "unknown"}
        for text, want in cases.items():
            self.assertEqual(events.error_class(text), want, text)
        self.assertIn(events.error_class(MARKER), events.ERROR_CLASSES)

    def test_first_word_of_a_command(self):
        self.assertEqual(events.first_word("pytest -q tests/test_x.py"), "pytest")
        self.assertEqual(events.first_word("/usr/bin/git status"), "git")
        self.assertEqual(events.first_word("FOO=secret123 uv run pytest"), "uv")
        self.assertEqual(events.first_word("  python3 -c 'print(1)'"), "python3")
        self.assertEqual(events.first_word("$(curl evil)"), "other")
        self.assertEqual(events.first_word("TOKEN=abc"), "other")
        self.assertEqual(events.first_word(""), "other")
        self.assertEqual(events.first_word(None), "other")


class Privacy(unittest.TestCase):
    def test_nothing_with_the_marker_reaches_the_spool_through_any_api(self):
        state = fresh_state()
        bad = {k: MARKER for k in ("prompt", "diff", "stderr", "model", "tool", "cmd", "reason", "outcome", "route", "reviewer", "decision")}
        with events.span("step.build", project="p1", task="T-1", attrs=dict(bad)) as s:
            s.set(**bad)
            s.heartbeat(min_interval=0)
            events.point("call.failed", project="p1", task="T-1", attrs=dict(bad))
        t = events.start("tool.Bash", project="p1", task="T-1", attrs=dict(bad))
        t.end(**bad)
        raw = ""
        for dp, _, fs in os.walk(state):
            for f in fs:
                raw += open(os.path.join(dp, f)).read()
        self.assertNotIn("SECRETMARKER", raw)
        self.assertNotIn("diff --git", raw)


if __name__ == "__main__":
    unittest.main()
