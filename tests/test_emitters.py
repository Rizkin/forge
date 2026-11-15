import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-emit-test-")
STATE = os.path.join(TMP, "state")
os.environ["FORGE_STATE_DIR"] = STATE
for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH", "FORGE_RUN_ID", "FORGE_RUN_PARENTS", "FORGE_PARENT_SPAN", "FORGE_OWNER_PID"):
    os.environ.pop(k, None)
sys.path.insert(0, BIN)
from forgelib import common, events, obs  # noqa: E402

MARKER = "SECRETMARKER-prompt text diff --git a/x b/x"

_PREV_STATE = os.environ.get("FORGE_STATE_DIR")


def tearDownModule():
    if _PREV_STATE is not None:
        os.environ["FORGE_STATE_DIR"] = _PREV_STATE


def setUpModule():
    os.environ["FORGE_STATE_DIR"] = STATE
    for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH", "FORGE_RUN_ID", "FORGE_RUN_PARENTS", "FORGE_PARENT_SPAN", "FORGE_OWNER_PID", "FORGE_TRACE_RUN"):
        os.environ.pop(k, None)



def recs(project, task):
    p = os.path.join(STATE, "events", project, task + ".jsonl")
    return [json.loads(l) for l in open(p).read().splitlines()] if os.path.exists(p) else []


def spans(project, task):
    open_, out = {}, []
    for r in recs(project, task):
        if r["type"] == "start":
            open_[r["span_id"]] = r
        elif r["type"] == "end" and r["span_id"] in open_:
            s = open_.pop(r["span_id"])
            out.append({"name": s["name"], "id": s["span_id"], "parent": s["parent_id"], "trace": s["trace_id"], "t0": s["ts"], "t1": r["ts"],
                        "attrs": {**s["attrs"], **r["attrs"]}})
        elif r["type"] == "point":
            out.append({"name": r["name"], "id": r["span_id"], "parent": r["parent_id"], "trace": r["trace_id"], "t0": r["ts"], "t1": r["ts"],
                        "attrs": r["attrs"]})
    return out


def one(project, task, name):
    got = [s for s in spans(project, task) if s["name"] == name]
    assert len(got) == 1, (name, [s["name"] for s in spans(project, task)])
    return got[0]


def whole_spool():
    raw = ""
    for dp, _, fs in os.walk(os.path.join(STATE, "events")):
        for f in fs:
            if f.endswith(".jsonl"):
                raw += open(os.path.join(dp, f)).read()
    return raw


class Telemetry(unittest.TestCase):
    def tele(self, *a):
        return subprocess.run([sys.executable, os.path.join(BIN, "telemetry"), *a], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, FORGE_STATE_DIR=STATE))

    def test_start_and_end_open_and_close_one_root_span_for_the_task_run(self):
        self.assertEqual(self.tele("start", "--project", "tp", "--task", "T-1", "--tier", "2", "--work-class", "production").returncode, 0)
        cur = json.load(open(os.path.join(STATE, "current.json")))
        self.assertRegex(cur["started"], r"^\d{4}-\d\d-\d\dT")
        root = events.root_span_id("tp", "T-1")
        self.assertEqual([(r["type"], r["span_id"], r["attrs"]) for r in recs("tp", "T-1")], [("start", root, {"tier": 2, "work_class": "production"})])
        self.assertEqual(self.tele("end", "--project", "tp", "--task", "T-1", "--outcome", "pass").returncode, 0)
        r = recs("tp", "T-1")
        self.assertEqual([(x["type"], x["span_id"]) for x in r], [("start", root), ("end", root)])
        self.assertEqual(r[1]["attrs"], {"outcome": "pass"})
        self.assertFalse(os.path.exists(os.path.join(STATE, "current.json")))

    def test_the_root_pairs_with_the_shipper(self):
        self.tele("start", "--project", "tp", "--task", "T-2")
        self.tele("end", "--project", "tp", "--task", "T-2", "--outcome", "fail")
        got = []
        import http.server, threading

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.handle_request, daemon=True).start()
        out = obs.ship(f"http://127.0.0.1:{srv.server_port}/v1/traces", root=os.path.join(STATE, "events"))
        srv.server_close()
        mine = [s for b in got for rs in b["resourceSpans"] for ss in rs["scopeSpans"] for s in ss["spans"] if s["spanId"] == recs("tp", "T-2")[0]["span_id"]]
        self.assertGreaterEqual(out["sent"], 1)
        self.assertEqual([(s["name"], s["status"]["code"]) for s in mine], [("task", 2)])

    def test_a_different_task_in_phase_starts_a_new_run(self):
        self.tele("start", "--project", "tp", "--task", "T-3")
        a = json.load(open(os.path.join(STATE, "current.json")))["started"]
        self.tele("phase", "--project", "tp", "--task", "T-4", "--phase", "review")
        cur = json.load(open(os.path.join(STATE, "current.json")))
        self.assertEqual(cur["task"], "T-4")
        self.assertIn("started", cur)
        self.tele("phase", "--project", "tp", "--task", "T-4", "--phase", "fix")
        self.assertEqual(json.load(open(os.path.join(STATE, "current.json")))["started"], cur["started"])
        self.assertTrue(a)

    def test_end_without_a_started_run_writes_no_dangling_end(self):
        self.tele("end", "--project", "tp", "--task", "T-5")
        self.assertEqual(recs("tp", "T-5"), [])


FAKE_CODEX = r'''#!/usr/bin/env python3
import json, os, sys
sys.stdin.read()
mode = open(os.path.join(os.environ["FAKE_DIR"], "mode")).read().strip()
if mode == "limit":
    sys.stderr.write("429 rate limit: usage limit reached, resets later " + os.environ.get("MARKER", "") + "\n")
    sys.exit(1)
reply = open(os.path.join(os.environ["FAKE_DIR"], "reply.txt")).read()
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": reply}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 20, "cached_input_tokens": 30}}))
'''
CONFIG = '[session]\ndetected_family = "anthropic"\n[forge]\nfan_out = 1\n[reviewers.openai]\navailable = true\nmodel = "gpt-test"\n'


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, text, msg):
    open(os.path.join(repo, name), "w").write(text)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg)


class Review(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        commit(self.repo, "README.md", "hi\n", "init")
        git(self.repo, "checkout", "-q", "-b", "feat")
        commit(self.repo, "bug.py", "def f(x):\n    return x / 0\n", "add bug")
        self.fake = os.path.join(self.root, "fake")
        os.makedirs(self.fake)
        p = os.path.join(self.fake, "codex")
        open(p, "w").write(FAKE_CODEX)
        os.chmod(p, 0o755)
        self.config = os.path.join(self.root, "config.toml")
        open(self.config, "w").write(CONFIG)
        self.env = dict(os.environ, FORGE_CONFIG=self.config, FAKE_DIR=self.fake, MARKER=MARKER, PATH=self.fake + os.pathsep + os.environ["PATH"])

    def review(self, task, mode="ok", reply=None, prompt=""):
        open(os.path.join(self.fake, "mode"), "w").write(mode)
        open(os.path.join(self.fake, "reply.txt"), "w").write(reply if isinstance(reply, str) else json.dumps(reply or {"findings": []}))
        return subprocess.run([sys.executable, os.path.join(BIN, "review"), "--n", "1", "--out", os.path.join(self.root, "out"), "--project", "rv",
                               "--task", task, *(["--prompt", prompt] if prompt else [])],
                              capture_output=True, text=True, env=self.env, cwd=self.repo, timeout=90)

    def test_one_step_with_a_model_call_per_reviewer_and_the_gate_counts(self):
        finding = lambda sev, ev="": {"severity": sev, "file": "bug.py", "line": 2, "claim": MARKER, "evidence": ev}
        r = self.review("T-rv1", reply={"findings": [finding("blocker", "f(1) raises"), finding("major"), finding("minor")]})
        self.assertEqual(r.returncode, 0, r.stderr)
        step, call = one("rv", "T-rv1", "step.review"), one("rv", "T-rv1", "model.call")
        self.assertEqual(call["parent"], step["id"])
        self.assertEqual({k: step["attrs"][k] for k in ("fix_required", "blockers", "majors", "minors", "deferred", "exit_code", "outcome")},
                         {"fix_required": True, "blockers": 1, "majors": 1, "minors": 1, "deferred": 0, "exit_code": 0, "outcome": "pass"})
        a = call["attrs"]
        self.assertEqual((a["reviewer"], a["route"], a["model"], a["outcome"]), ("openai", "cli:codex", "gpt-test", "pass"))
        self.assertEqual((a["tokens_in"], a["tokens_out"], a["cache_read"]), (70, 20, 30))
        self.assertIn("seconds", a)

    def test_a_reviewer_that_hits_a_usage_limit_is_a_failed_call_with_a_class_not_a_text(self):
        r = self.review("T-rv2", mode="limit")
        self.assertEqual(r.returncode, 1)
        call = one("rv", "T-rv2", "model.call")
        self.assertEqual(call["attrs"]["outcome"], "error")
        failed, quota = one("rv", "T-rv2", "call.failed"), one("rv", "T-rv2", "quota.limit_hit")
        self.assertEqual((failed["attrs"]["error_class"], failed["attrs"]["reviewer"]), ("rate_limit", "openai"))
        self.assertEqual(quota["attrs"]["error_class"], "rate_limit")
        self.assertEqual(one("rv", "T-rv2", "step.review")["attrs"]["outcome"], "fail")
        self.assertNotIn("SECRETMARKER", whole_spool())
        self.assertNotIn("usage limit reached", whole_spool())

    def test_a_reply_that_does_not_parse_is_a_failed_call(self):
        self.review("T-rv3", reply="NO FINDINGS")
        self.assertEqual(one("rv", "T-rv3", "model.call")["attrs"]["outcome"], "error")
        self.assertEqual(one("rv", "T-rv3", "call.failed")["attrs"]["error_class"], "unknown")

    def test_the_diff_the_prompt_and_the_findings_text_never_reach_the_spool(self):
        commit(self.repo, "more.py", f"# {MARKER}\nx = 1\n", "more")
        finding = {"severity": "minor", "file": "more.py", "line": 1, "claim": MARKER, "evidence": MARKER}
        r = self.review("T-rv4", reply={"findings": [finding]}, prompt=MARKER)
        self.assertEqual(r.returncode, 0, r.stderr)
        raw = whole_spool()
        self.assertIn("step.review", raw)
        self.assertNotIn("SECRETMARKER", raw)
        self.assertNotIn("diff --git", raw)

    def test_the_review_runs_under_a_run_marker_its_children_inherit(self):
        p = os.path.join(self.fake, "codex")
        open(p, "w").write(FAKE_CODEX.replace("sys.stdin.read()", "sys.stdin.read()\nopen(os.environ['FAKE_DIR'] + '/env', 'w').write(os.environ.get('FORGE_RUN_ID', '') + ' ' + os.environ.get('FORGE_OWNER_PID', ''))"))
        self.review("T-rv5")
        run_id, owner = open(os.path.join(self.fake, "env")).read().split()
        self.assertRegex(run_id, r"^[0-9a-f]{12}$")
        self.assertTrue(owner.isdigit())


FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_DIR"]
usage = {"input_tokens": 100, "output_tokens": 40}
if "stream-json" in sys.argv:
    open(os.path.join(d, "builds"), "a").write("x")
    if os.path.exists(os.path.join(d, "makes_done")):
        open("DONE", "w").write("x")
    print(json.dumps({"type": "system", "subtype": "init", "session_id": "s"}), flush=True)
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "built", "session_id": "s", "num_turns": 1, "usage": usage}))
else:
    verdict = open(os.path.join(d, "verdict")).read().strip()
    if verdict == "CRASH":
        sys.exit(1)
    body = {"verdict": verdict, "reason": "r", "learnings": ["do it differently"] if verdict == "FAIL" else []}
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(body), "usage": usage}))
'''
FAKE_GH = '#!/bin/sh\necho \'{"login":"t","id":1,"name":"t"}\'\n'


@unittest.skipUnless(common.load_secrets().get("ZAI_API_TOKEN"), "bin/ralph needs ZAI_API_TOKEN")
class Ralph(unittest.TestCase):
    def ralph(self, task, makes_done, verdict):
        root = tempfile.mkdtemp(dir=TMP)
        wt = os.path.join(root, "wt")
        os.makedirs(wt)
        git(wt, "init", "-q", "-b", "main")
        commit(wt, "README.md", "hi\n", "init")
        fake = os.path.join(root, "fake")
        os.makedirs(fake)
        for name, body in (("claude", FAKE_CLAUDE), ("gh", FAKE_GH)):
            open(os.path.join(fake, name), "w").write(body)
            os.chmod(os.path.join(fake, name), 0o755)
        if makes_done:
            open(os.path.join(fake, "makes_done"), "w").write("1")
        open(os.path.join(fake, "verdict"), "w").write(verdict)
        env = dict(os.environ, FAKE_DIR=fake, PATH=fake + os.pathsep + os.environ["PATH"])
        r = subprocess.run([sys.executable, os.path.join(BIN, "ralph"), "--worktree", wt, "--prompt", MARKER, "--check", "test -f DONE",
                            "--project", "_adhoc", "--task", task], capture_output=True, text=True, env=env, cwd=wt, timeout=240)
        return r, fake

    def test_a_first_iteration_pass_is_one_loop_one_iteration_one_judge_with_the_builds_nested_under_it(self):
        r, _ = self.ralph("adhoc-ra1", True, "PASS")
        self.assertEqual(r.returncode, 0, r.stderr)
        t = "adhoc-ra1"
        step, loop, it, judge = (one("_adhoc", t, n) for n in ("step.ralph", "ralph.loop", "ralph.iteration", "ralph.judge"))
        self.assertEqual((loop["parent"], it["parent"], judge["parent"]), (step["id"], loop["id"], loop["id"]))
        self.assertEqual((step["attrs"]["outcome"], step["attrs"]["loop"], step["attrs"]["iteration"]), ("pass", 1, 1))
        self.assertEqual((it["attrs"]["loop"], it["attrs"]["iteration"], it["attrs"]["passed"]), (1, 1, True))
        self.assertEqual((judge["attrs"]["verdict"], judge["attrs"]["learnings"]), ("pass", 0))
        self.assertEqual(loop["attrs"]["verdict"], "pass")
        build = one("_adhoc", t, "step.build")
        self.assertEqual(build["parent"], it["id"])
        self.assertEqual(one("_adhoc", t, "model.call")["parent"], build["id"])
        self.assertEqual(len({s["trace"] for s in spans("_adhoc", t)}), 1)

    def test_a_judge_that_crashes_leaves_no_span_open_and_the_step_is_infra(self):
        r, _ = self.ralph("adhoc-ra3", True, "CRASH")
        self.assertEqual(r.returncode, 75, r.stderr)
        t = "adhoc-ra3"
        self.assertEqual(one("_adhoc", t, "step.ralph")["attrs"]["outcome"], "infra")
        self.assertEqual(one("_adhoc", t, "ralph.judge")["attrs"]["outcome"], "error")
        starts = {r_["span_id"] for r_ in recs("_adhoc", t) if r_["type"] == "start"}
        ends = {r_["span_id"] for r_ in recs("_adhoc", t) if r_["type"] == "end"}
        self.assertEqual(starts - ends, set())

    def test_two_failed_loops_then_the_tier2_takeover_is_an_escalated_step(self):
        r, fake = self.ralph("adhoc-ra2", False, "FAIL")
        self.assertEqual(r.returncode, 0, r.stderr)
        t = "adhoc-ra2"
        self.assertEqual(len([s for s in spans("_adhoc", t) if s["name"] == "ralph.loop"]), 2)
        self.assertEqual(len([s for s in spans("_adhoc", t) if s["name"] == "ralph.iteration"]), 6)
        self.assertEqual(len([s for s in spans("_adhoc", t) if s["name"] == "ralph.judge"]), 2)
        step = one("_adhoc", t, "step.ralph")
        self.assertEqual((step["attrs"]["outcome"], step["attrs"]["loop"], step["attrs"]["iteration"]), ("escalated", 2, 6))
        takeover = [s for s in spans("_adhoc", t) if s["name"] == "step.build" and s["parent"] == step["id"]]
        self.assertEqual([s["attrs"]["tier"] for s in takeover], [2])
        self.assertNotIn("SECRETMARKER", whole_spool())
        self.assertNotIn("do it differently", whole_spool())


if __name__ == "__main__":
    unittest.main()
