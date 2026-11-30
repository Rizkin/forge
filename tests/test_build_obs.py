import json, os, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-build-obs-test-")
STATE = os.path.join(TMP, "state")
os.environ["FORGE_STATE_DIR"] = STATE
for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH", "FORGE_RUN_ID", "FORGE_RUN_PARENTS", "FORGE_PARENT_SPAN", "FORGE_OWNER_PID"):
    os.environ.pop(k, None)
sys.path.insert(0, BIN)
from forgelib import events  # noqa: E402

MARKER = "SECRETMARKER-prompt text diff --git a/x b/x"
FAKE_GH = '#!/bin/sh\necho \'{"login":"t","id":1,"name":"t"}\'\n'
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, time
d = os.environ["FAKE_DIR"]
calls = os.path.join(d, "calls.jsonl")
n = len(open(calls).read().splitlines()) if os.path.exists(calls) else 0
with open(calls, "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
with open(os.path.join(d, "env.json"), "w") as f:
    json.dump({k: os.environ.get(k) for k in ("FORGE_RUN_ID", "FORGE_OWNER_PID", "FORGE_RUN_PARENTS")}, f)
plan = json.load(open(os.path.join(d, "plan.json")))
step = plan[min(n, len(plan) - 1)]
if step.get("grandchild"):
    subprocess.Popen(["setsid", "sleep", step["grandchild"]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(json.dumps({"type": "system", "subtype": "init", "session_id": "sess-1"}), flush=True)
for tool in step.get("tools", []):
    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tool["id"], "name": tool["name"], "input": tool.get("input", {})}]}}), flush=True)
    time.sleep(tool.get("secs", 0))
    print(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tool["id"], "is_error": tool.get("error", False), "content": "output text"}]}}), flush=True)
if step.get("say"):
    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": step["say"]}]}}), flush=True)
res = {"cut": {"subtype": "error_max_turns", "is_error": True, "result": None, "session_id": "sess-1", "num_turns": 3},
       "ok": {"subtype": "success", "is_error": False, "result": "done", "session_id": "sess-1", "num_turns": 2},
       "limit": {"subtype": "error_during_execution", "is_error": True, "result": "429 rate limit: usage limit reached", "session_id": "sess-1", "num_turns": 1}}[step["result"]]
print(json.dumps({"type": "result", "usage": {"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 900}, **res}), flush=True)
sys.exit(step.get("rc", 0))
'''

_PREV_STATE = os.environ.get("FORGE_STATE_DIR")

# bin/build's gates read the config and fail closed (forgelib/gates.py): like a real forge run, every build here has a vault.
VAULT = os.path.join(TMP, "vault")
os.makedirs(os.path.join(VAULT, "Forge"), exist_ok=True)
VAULT_CFG = os.path.join(TMP, "vault-config.toml")
with open(VAULT_CFG, "w") as f:
    f.write(f'[vault]\npath = "{VAULT}"\nforge_dir = "Forge"\n')


def tearDownModule():
    if _PREV_STATE is not None:
        os.environ["FORGE_STATE_DIR"] = _PREV_STATE


def setUpModule():
    os.environ["FORGE_STATE_DIR"] = STATE
    for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH", "FORGE_RUN_ID", "FORGE_RUN_PARENTS", "FORGE_PARENT_SPAN", "FORGE_OWNER_PID", "FORGE_TRACE_RUN"):
        os.environ.pop(k, None)



def git(cwd, *args):
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True)


def repo(task):
    root = tempfile.mkdtemp(dir=TMP)
    remote, wt = os.path.join(root, "remote.git"), os.path.join(root, "wt")
    git(root, "init", "-q", "--bare", remote)
    git(root, "clone", "-q", remote, wt)
    git(wt, "checkout", "-q", "-b", "forge/T-1")
    os.makedirs(os.path.join(wt, "docs", "forge"))
    open(os.path.join(wt, "docs", "forge", task + ".md"), "w").write("# doc\n")
    git(wt, "add", "-A")
    git(wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    git(wt, "push", "-q", "-u", "origin", "forge/T-1")
    return wt


def spool(task, project="bo"):
    p = os.path.join(STATE, "events", project, task + ".jsonl")
    return [json.loads(l) for l in open(p).read().splitlines()] if os.path.exists(p) else []


def spans(task):
    """name -> list of {start, end, attrs (merged)} in order."""
    open_, out = {}, []
    for r in spool(task):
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


def one(task, name):
    got = [s for s in spans(task) if s["name"] == name]
    assert len(got) == 1, (name, [s["name"] for s in spans(task)])
    return got[0]


class BuildEvents(unittest.TestCase):
    def run_build(self, task, plan, *extra, tier=1, prompt="do it", env_extra=None):
        fake = tempfile.mkdtemp(dir=TMP)
        for name, body in (("gh", FAKE_GH), ("claude", FAKE_CLAUDE)):
            p = os.path.join(fake, name)
            open(p, "w").write(body)
            os.chmod(p, 0o755)
        json.dump(plan, open(os.path.join(fake, "plan.json"), "w"))
        env = dict(os.environ, FORGE_CONFIG=VAULT_CFG, PATH=fake + os.pathsep + os.environ["PATH"], FAKE_DIR=fake, **(env_extra or {}))
        wt = repo(task)
        proc = subprocess.Popen([sys.executable, os.path.join(BIN, "build"), "--tier", str(tier), "--worktree", wt, "--prompt", prompt,
                                 "--project", "bo", "--task", task, *extra], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=env, cwd=wt)
        out, err = proc.communicate(timeout=120)
        envfile = os.path.join(fake, "env.json")
        seen_env = json.load(open(envfile)) if os.path.exists(envfile) else {}
        return proc, out, err, seen_env

    def test_a_passing_run_is_one_step_with_a_model_call_a_check_and_tool_spans(self):
        tools = [{"id": "t1", "name": "Bash", "input": {"command": "pytest -q tests/test_secret.py"}, "secs": 0.3},
                 {"id": "t2", "name": "Read", "input": {"file_path": "/x"}, "error": True}]
        proc, out, err, _ = self.run_build("T-ev1", [{"result": "ok", "tools": tools}], "--check", "true")
        self.assertEqual(proc.returncode, 0, err + out)
        step, call, check = one("T-ev1", "step.build"), one("T-ev1", "model.call"), one("T-ev1", "step.check")
        self.assertEqual(step["attrs"], {"tier": 1, "attempt": 1, "forge.run_id": step["attrs"]["forge.run_id"], "exit_code": 0, "outcome": "pass"})
        self.assertEqual(call["parent"], step["id"])
        self.assertEqual(check["parent"], step["id"])
        self.assertEqual(check["attrs"], {"exit_code": 0, "passed": True, "outcome": "pass"})
        a = call["attrs"]
        self.assertEqual((a["route"], a["outcome"], a["exit_code"], a["limit"], a["turns"], a["tier"], a["attempt"]), ("cli:claude", "pass", 0, "none", 2, 1, 1))
        self.assertEqual((a["tokens_in"], a["tokens_out"], a["cache_read"]), (100, 40, 900))
        self.assertEqual((a["llm.token_count.prompt"], a["llm.token_count.completion"], a["llm.token_count.total"]), (1000, 40, 1040))
        self.assertEqual((a["openinference.span.kind"], a["forge.hb"]), ("LLM", True))
        bash, read = one("T-ev1", "tool.Bash"), one("T-ev1", "tool.Read")
        self.assertEqual(bash["parent"], call["id"])
        self.assertEqual((bash["attrs"]["cmd"], bash["attrs"]["ok"]), ("pytest", True))
        self.assertGreaterEqual(bash["t1"] - bash["t0"], 0.2)
        self.assertEqual(read["attrs"]["ok"], False)
        self.assertEqual(len({s["trace"] for s in spans("T-ev1")}), 1)

    def test_turn_limit_then_resume_is_two_model_calls_in_one_step(self):
        proc, out, err, _ = self.run_build("T-ev2", [{"result": "cut", "rc": 1}, {"result": "ok"}])
        self.assertEqual(proc.returncode, 0, err + out)
        calls = [s for s in spans("T-ev2") if s["name"] == "model.call"]
        self.assertEqual([c["attrs"]["outcome"] for c in calls], ["resumed", "pass"])
        self.assertEqual(calls[0]["attrs"]["limit"], "turns")
        self.assertEqual(len({c["parent"] for c in calls}), 1)
        self.assertEqual(len([s for s in spans("T-ev2") if s["name"] == "step.build"]), 1)

    def test_turn_limit_twice_ends_the_step_incomplete(self):
        proc, _, err, _ = self.run_build("T-ev3", [{"result": "cut", "rc": 1}])
        self.assertEqual(proc.returncode, 76, err)
        self.assertEqual(one("T-ev3", "step.build")["attrs"]["outcome"], "incomplete")

    def test_a_fix_phase_is_a_step_fix_with_its_round(self):
        proc, out, err, _ = self.run_build("T-ev4", [{"result": "ok"}], "--phase", "fix", "--changed", "the fix prompt now lists the failing test output")
        self.assertEqual(proc.returncode, 0, err + out)
        self.assertEqual(one("T-ev4", "step.fix")["attrs"]["fix_round"], 1)

    def test_a_usage_limit_is_recorded_as_a_class_never_as_its_text(self):
        proc, out, err, _ = self.run_build("T-ev5", [{"result": "limit", "rc": 1, "say": MARKER}], prompt=MARKER)
        self.assertEqual(proc.returncode, 75, err + out)
        self.assertEqual(one("T-ev5", "step.build")["attrs"]["outcome"], "infra")
        call = one("T-ev5", "model.call")
        self.assertEqual(call["attrs"]["outcome"], "error")
        failed, quota = one("T-ev5", "call.failed"), one("T-ev5", "quota.limit_hit")
        self.assertEqual(failed["attrs"]["error_class"], "rate_limit")
        self.assertEqual((failed["attrs"]["route"], failed["attrs"]["exit_code"]), ("cli:claude", 1))
        self.assertEqual(quota["attrs"]["error_class"], "rate_limit")
        self.assertEqual(failed["parent"], one("T-ev5", "step.build")["id"])
        self.assertNotIn("usage limit reached", json.dumps(spool("T-ev5")))

    def test_the_run_marker_reaches_the_builder_and_nested_runs_chain_to_their_parent(self):
        proc, out, err, env = self.run_build("T-ev6", [{"result": "ok"}])
        self.assertRegex(env["FORGE_RUN_ID"], r"^[0-9a-f]{12}$")
        self.assertEqual(env["FORGE_OWNER_PID"], str(proc.pid))
        self.assertEqual(env["FORGE_RUN_PARENTS"], "")
        proc, out, err, env = self.run_build("T-ev7", [{"result": "ok"}], env_extra={"FORGE_RUN_ID": "outerrun01"})
        self.assertEqual(env["FORGE_RUN_PARENTS"], "outerrun01")
        self.assertNotEqual(env["FORGE_RUN_ID"], "outerrun01")

    def test_a_grandchild_the_builder_leaves_is_killed_and_the_kill_is_recorded(self):
        proc, out, err, _ = self.run_build("T-ev8", [{"result": "ok", "grandchild": "61357"}])
        self.assertEqual(proc.returncode, 0, err + out)
        self.assertEqual(subprocess.run(["pgrep", "-f", "sleep 61357"], capture_output=True, text=True).stdout.strip(), "")
        pts = [s for s in spans("T-ev8") if s["name"] == "proc.reaped"]
        self.assertTrue(any(p["attrs"] == {"forge.reason": "run_end", "forge.count": 1, "forge.cmd": "sleep"} for p in pts), pts)

    def test_spans_hang_under_the_task_root_when_telemetry_has_started_a_run(self):
        os.makedirs(STATE, exist_ok=True)
        json.dump({"project": "bo", "task": "T-ev9", "phase": "build", "started": "2026-11-15T10:00:00Z"}, open(os.path.join(STATE, "current.json"), "w"))
        try:
            proc, out, err, _ = self.run_build("T-ev9", [{"result": "ok"}])
            self.assertEqual(proc.returncode, 0, err + out)
            self.assertEqual(one("T-ev9", "step.build")["parent"], events.root_span_id("bo", "T-ev9"))
            self.assertEqual(one("T-ev9", "step.build")["trace"], events.trace_id_for("bo", "T-ev9"))
        finally:
            os.unlink(os.path.join(STATE, "current.json"))

    def test_a_dry_run_emits_nothing(self):
        self.run_build("T-ev10", [{"result": "ok"}], "--dry")
        self.assertEqual(spool("T-ev10"), [])

    def test_nothing_from_the_prompt_the_tools_or_the_reply_reaches_the_spool(self):
        tools = [{"id": "t1", "name": "Bash", "input": {"command": f"echo {MARKER}"}},
                 {"id": "t2", "name": "Write", "input": {"file_path": "/a/b", "content": MARKER}}]
        proc, out, err, _ = self.run_build("T-ev11", [{"result": "ok", "tools": tools, "say": MARKER}], "--check", "true", prompt=MARKER)
        self.assertEqual(proc.returncode, 0, err + out)
        raw = ""
        for dp, _, fs in os.walk(os.path.join(STATE, "events")):
            for f in fs:
                raw += open(os.path.join(dp, f)).read()
        self.assertIn("tool.Bash", raw)
        self.assertNotIn("SECRETMARKER", raw)
        self.assertNotIn("diff --git", raw)


if __name__ == "__main__":
    unittest.main()
