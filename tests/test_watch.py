import importlib.machinery, importlib.util, json, os, subprocess, sys, tempfile, textwrap, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-watch-test-")
os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
sys.path.insert(0, BIN)
from forgelib import events, reap, watch  # noqa: E402

MARKER = "SECRETMARKER-prompt text diff --git a/x b/x"

_PREV_STATE = os.environ.get("FORGE_STATE_DIR")


def tearDownModule():
    if _PREV_STATE is not None:
        os.environ["FORGE_STATE_DIR"] = _PREV_STATE


def setUpModule():
    os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
    for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH", "FORGE_RUN_ID", "FORGE_RUN_PARENTS", "FORGE_PARENT_SPAN", "FORGE_OWNER_PID", "FORGE_TRACE_RUN"):
        os.environ.pop(k, None)



def load_build():
    loader = importlib.machinery.SourceFileLoader("forge_build_mod", os.path.join(BIN, "build"))
    spec = importlib.util.spec_from_loader("forge_build_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


build = load_build()


def spool(project="wp", task="T-1"):
    p = os.path.join(TMP, "state", "events", project, task + ".jsonl")
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []


def fresh(task):
    return events.start("model.call", "wp", task, {"forge.hb": True})


def j(o):
    return json.dumps(o) + "\n"


def claude_tool_use(tid, name, **inp):
    return j({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}})


def claude_tool_result(tid, is_error=False):
    return j({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": is_error, "content": MARKER}]}})


class ToolSteps(unittest.TestCase):
    def test_claude_pairs_tool_use_with_tool_result_by_id(self):
        task = "T-claude"
        span = fresh(task)
        w = watch.Watch(span, "cli:claude-on-zai", project="wp", task=task)
        w.line(j({"type": "system", "subtype": "init"}), now=1000.0)
        w.line(claude_tool_use("t1", "Bash", command="pytest -q tests/test_secret.py"), now=1001.0)
        w.line(claude_tool_use("t2", "Read", file_path="/etc/shadow"), now=1001.5)
        w.line(claude_tool_result("t1"), now=1031.0)
        w.line(claude_tool_result("t2", is_error=True), now=1032.0)
        w.close()
        recs = spool("wp", task)
        starts = {r["span_id"]: r for r in recs if r["type"] == "start" and r["name"].startswith("tool.")}
        ends = {r["span_id"]: r for r in recs if r["type"] == "end" and r["span_id"] in starts}
        by_name = {r["name"]: (r, ends[sid]) for sid, r in starts.items()}
        bash_s, bash_e = by_name["tool.Bash"]
        self.assertEqual((bash_s["ts"], bash_e["ts"]), (1001.0, 1031.0))
        self.assertEqual(bash_s["parent_id"], span.id)
        self.assertEqual(bash_s["attrs"], {"tool": "Bash", "cmd": "pytest", "openinference.span.kind": "TOOL"})
        self.assertEqual(bash_e["attrs"], {"ok": True})
        read_s, read_e = by_name["tool.Read"]
        self.assertEqual(read_e["attrs"], {"ok": False})
        self.assertNotIn("cmd", read_s["attrs"])

    def test_nothing_from_the_tool_input_or_result_is_recorded(self):
        task = "T-priv"
        w = watch.Watch(fresh(task), "cli:claude", project="wp", task=task)
        w.line(claude_tool_use("t1", "Bash", command=f"echo {MARKER}"), now=1.0)
        w.line(claude_tool_use("t2", "Write", file_path="/x/y", content=MARKER), now=1.1)
        w.line(claude_tool_result("t1"), now=2.0)
        w.line(claude_tool_result("t2"), now=2.1)
        w.close()
        raw = open(os.path.join(TMP, "state", "events", "wp", task + ".jsonl")).read()
        self.assertNotIn("SECRETMARKER", raw)

    def test_a_tool_still_open_when_the_run_ends_is_closed_as_an_error(self):
        task = "T-open"
        w = watch.Watch(fresh(task), "cli:claude", project="wp", task=task)
        w.line(claude_tool_use("t1", "Bash", command="sleep 900"), now=5.0)
        w.close(now=65.0)
        end = [r for r in spool("wp", task) if r["type"] == "end" and r["span_id"] != w.span.id][-1]
        self.assertEqual((end["ts"], end["attrs"]), (65.0, {"ok": False, "outcome": "error"}))

    def test_opencode_tool_use_carries_its_own_start_and_end(self):
        task = "T-oc"
        w = watch.Watch(fresh(task), "cli:opencode", project="wp", task=task)
        line = j({"type": "tool_use", "timestamp": 1794747045518, "sessionID": "s",
                  "part": {"tool": "bash", "state": {"status": "completed", "input": {"command": "ls -la"}, "output": MARKER,
                                                     "time": {"start": 1794747045134, "end": 1794747045370}}}})
        w.line(line, now=1794747045.6)
        w.close()
        recs = [r for r in spool("wp", task) if r["name"] == "tool.bash"]
        self.assertEqual([(r["type"], r["ts"]) for r in recs], [("start", 1794747045.134), ("end", 1794747045.37)])
        self.assertEqual(recs[0]["attrs"]["cmd"], "ls")
        self.assertEqual(recs[1]["attrs"], {"ok": True})
        self.assertNotIn("SECRETMARKER", open(os.path.join(TMP, "state", "events", "wp", task + ".jsonl")).read())

    def test_opencode_failed_tool(self):
        task = "T-oc2"
        w = watch.Watch(fresh(task), "cli:opencode", project="wp", task=task)
        w.line(j({"type": "tool_use", "part": {"tool": "edit", "state": {"status": "error", "time": {"start": 10000, "end": 11000}}}}), now=12.0)
        end = [r for r in spool("wp", task) if r["name"] == "tool.edit" and r["type"] == "end"][0]
        self.assertEqual(end["attrs"], {"ok": False})

    def test_unknown_routes_and_garbage_lines_do_nothing_and_never_raise(self):
        task = "T-junk"
        w = watch.Watch(fresh(task), "cli:cmd", project="wp", task=task)
        for line in ("not json\n", "\n", j([1, 2]), j({"type": "assistant", "message": "str"}), j({"type": "assistant", "message": {"content": [None, 3]}})):
            w.line(line, now=1.0)
        w.close()
        self.assertEqual([r["name"] for r in spool("wp", task) if r["name"].startswith("tool.")], [])

    def test_a_tool_name_that_is_not_an_identifier_is_recorded_as_tool(self):
        task = "T-name"
        w = watch.Watch(fresh(task), "cli:claude", project="wp", task=task)
        w.line(claude_tool_use("t1", "weird tool; rm -rf /"), now=1.0)
        w.line(claude_tool_result("t1"), now=2.0)
        names = [r["name"] for r in spool("wp", task) if r["type"] == "start" and r["span_id"] != w.span.id]
        self.assertEqual(names, ["tool.other"])


class Heartbeats(unittest.TestCase):
    def test_a_line_writes_at_most_one_heartbeat_a_minute(self):
        task = "T-hb"
        span = fresh(task)
        w = watch.Watch(span, "cli:claude", project="wp", task=task)
        for i in range(50):
            w.line(j({"type": "system"}), now=float(i))
        self.assertEqual(len([r for r in spool("wp", task) if r["type"] == "heartbeat"]), 1)


class RunWatched(unittest.TestCase):
    """The builder is a script on PATH-less absolute path; its grandchild is a session leader that holds no pipe."""

    def script(self, body):
        p = os.path.join(TMP, f"fake-builder-{time.time_ns()}.py")
        with open(p, "w") as f:
            f.write(textwrap.dedent(body))
        return [sys.executable, p]

    def run_it(self, cmd, **kw):
        run_id = reap.new_run_id()
        env = reap.mark(dict(os.environ), run_id)
        wt = tempfile.mkdtemp(dir=TMP)
        t0 = time.time()
        out = build.run_watched(cmd, wt, env, run_id=run_id, project="wp", task="T-rw", **kw)
        return out, run_id, time.time() - t0

    GRANDCHILD = textwrap.dedent("""
        import subprocess, sys, time
        subprocess.Popen(["setsid", "sleep", "600"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("started", flush=True)
    """)

    def test_a_normal_exit_leaves_no_grandchild(self):
        (rc, why), run_id, _ = self.run_it(self.script(self.GRANDCHILD + "\n"))
        self.assertEqual((rc, why), (0, None))
        self.assertEqual(reap.find(run_id=run_id), [])

    def test_going_silent_past_the_idle_limit_kills_the_builder_and_its_grandchild(self):
        (rc, why), run_id, secs = self.run_it(self.script(self.GRANDCHILD + "\ntime.sleep(600)\n"), idle_limit=2)
        self.assertEqual(rc, 124)
        self.assertEqual(why, "no output for 2s (idle)")
        self.assertLess(secs, 20)
        self.assertEqual(reap.find(run_id=run_id), [])

    def test_the_default_idle_message_reads_in_minutes(self):
        self.assertEqual(build.idle_text(1200), "no output for 20 min (idle)")
        self.assertEqual(build.idle_text(90), "no output for 90s (idle)")

    def test_running_past_overall_kills_the_grandchild_too(self):
        body = self.GRANDCHILD + "\nwhile True:\n    print('tick', flush=True)\n    time.sleep(0.5)\n"
        (rc, why), run_id, _ = self.run_it(self.script(body), overall=3, idle_limit=60)
        self.assertEqual((rc, why), (124, "overall timeout 3s"))
        self.assertEqual(reap.find(run_id=run_id), [])

    def test_an_infra_error_kills_the_grandchild_too(self):
        body = self.GRANDCHILD + "\nprint('error: 429 rate limit', flush=True)\ntime.sleep(600)\n"
        (rc, why), run_id, _ = self.run_it(self.script(body))
        self.assertEqual(rc, 1)
        self.assertIn("429", why)
        self.assertEqual(reap.find(run_id=run_id), [])

    def test_start_silence_still_applies_and_reaps(self):
        (rc, why), run_id, _ = self.run_it(self.script("import time\ntime.sleep(600)\n"), start_silence=2)
        self.assertEqual((rc, why), (124, "no output within 2s (hung)"))
        self.assertEqual(reap.find(run_id=run_id), [])

    def test_a_builder_that_exits_while_a_grandchild_holds_the_pipe_does_not_hang(self):
        body = """
            import subprocess, sys
            subprocess.Popen(["setsid", "sleep", "600"], stdin=subprocess.DEVNULL)
            print("started", flush=True)
        """
        (rc, why), run_id, secs = self.run_it(self.script(body), overall=60, idle_limit=60)
        self.assertEqual((rc, why), (0, None))
        self.assertLess(secs, 15)
        self.assertEqual(reap.find(run_id=run_id), [])

    def test_the_reap_is_recorded_without_content(self):
        (rc, why), run_id, _ = self.run_it(self.script(self.GRANDCHILD + "\n"))
        pts = [r for r in spool("wp", "T-rw") if r["name"] == "proc.reaped"]
        self.assertTrue(any(p["attrs"].get("forge.reason") == "run_end" and p["attrs"].get("forge.cmd") == "sleep" for p in pts), pts)

    def test_relayed_lines_and_raw_still_work(self):
        raw = []
        (rc, why), _, _ = self.run_it(self.script("print('a')\nprint('b')\n"), raw=raw, relay=lambda l: None)
        self.assertEqual((rc, why, raw), (0, None, ["a\n", "b\n"]))

    def test_heartbeats_and_tool_spans_flow_through_the_watch_object(self):
        task = "T-rw-watch"
        span = events.start("model.call", "wp", task, {"forge.hb": True})
        w = watch.Watch(span, "cli:claude", project="wp", task=task)
        body = """
            import json
            print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "git status"}}]}}), flush=True)
            print(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "a"}]}}), flush=True)
        """
        (rc, why), _, _ = self.run_it(self.script(body), watch=w)
        self.assertEqual(rc, 0)
        names = [r["name"] for r in spool("wp", task)]
        self.assertIn("tool.Bash", names)
        self.assertIn("heartbeat", [r["type"] for r in spool("wp", task)])


if __name__ == "__main__":
    unittest.main()
