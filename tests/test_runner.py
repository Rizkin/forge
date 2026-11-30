import atexit, shutil
import json, os, signal, subprocess, sys, tempfile, textwrap, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-runner-test-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)  # the suite left about 30 MB behind per run
os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH"):
    os.environ.pop(k, None)
sys.path.insert(0, BIN)
from forgelib import runner  # noqa: E402

_PREV_STATE = os.environ.get("FORGE_STATE_DIR")


def setUpModule():
    os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")


def tearDownModule():
    if _PREV_STATE is not None:
        os.environ["FORGE_STATE_DIR"] = _PREV_STATE


GREEN = "test -f DONE"  # the check: green once a builder has made DONE
COUNTER = [0]


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def repo():
    """A checkout on a Task branch, one commit ahead of `main` is not needed: the fake builder makes the commits."""
    wt = tempfile.mkdtemp(dir=TMP)
    git(wt, "init", "-q", "-b", "main")
    with open(os.path.join(wt, "README.md"), "w") as f:
        f.write("# t\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "init")
    git(wt, "checkout", "-q", "-b", "task")
    return wt


def fake(dirpath, name, src):
    path = os.path.join(dirpath, name)
    with open(path, "w") as f:
        f.write("import json, os, subprocess, sys, time\n" + textwrap.dedent(src))
    return path


def fakes(d, build_exit=0, build_green=True, reviews=("clean",), verdicts=("PASS",), claude_raw=None):
    """Fake bin/build, bin/review and claude. Each appends one line to <d>/<name>.calls and answers from its sequence."""
    build = fake(d, "build.py", f"""
        D = {d!r}
        args = sys.argv[1:]
        wt, phase = args[args.index("--worktree") + 1], args[args.index("--phase") + 1]
        open(D + "/build.calls", "a").write(phase + "\\n")
        open(D + "/build.argv", "a").write(json.dumps(args) + "\\n")
        open(D + "/build.env", "w").write(json.dumps({{k: os.environ.get(k) for k in ("FORGE_PARENT_SPAN", "FORGE_RUN_ID", "FORGE_OWNER_PID")}}))
        n = len(open(D + "/build.calls").read().split())
        print("builder_family: fakefam (pass as bin/review --builder)", file=sys.stderr)
        if {build_exit}:
            sys.exit({build_exit})
        if {build_green!r}:
            open(wt + "/DONE", "w").write("x")
        open(wt + "/work-%d.txt" % n, "w").write("w")
        subprocess.run(["git", "-C", wt, "add", "-A"], check=True)
        subprocess.run(["git", "-C", wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "work %d" % n], check=True)
    """)
    review = fake(d, "review.py", f"""
        D = {d!r}
        SEQ = {list(reviews)!r}
        args = sys.argv[1:]
        open(D + "/review.calls", "a").write(" ".join(args) + "\\n")
        idx = len(open(D + "/review.calls").read().splitlines()) - 1
        mode = open(D + "/review.mode").read().strip() if os.path.exists(D + "/review.mode") else "ok"
        if mode == "hang":
            child = subprocess.Popen(["sleep", "300"])
            open(D + "/review.child", "w").write(str(child.pid))
            open(D + "/review.hung", "w").write("1")
            time.sleep(300)
        out = args[args.index("--out") + 1]
        os.makedirs(out, exist_ok=True)
        want = SEQ[min(idx, len(SEQ) - 1)]
        found = [{{"severity": "blocker", "file": "x.py", "line": 1, "claim": "it is wrong", "evidence": "fails"}}] if want == "fix" else []
        json.dump({{"findings": found, "deferred": [], "prior": [], "fix_required": want == "fix"}}, open(out + "/findings.json", "w"))
        print("===== fake [ok] =====")
        print("fix_required: %s (blockers %d)" % ("true" if want == "fix" else "false", len(found)))
    """)
    claude = fake(d, "claude.py", f"""
        D = {d!r}
        SEQ = {list(verdicts)!r}
        sys.stdin.read()
        open(D + "/claude.calls", "a").write(" ".join(sys.argv[1:]) + "\\n")
        idx = len(open(D + "/claude.calls").read().splitlines()) - 1
        raw = {claude_raw!r}
        if raw is not None:
            print(raw)
        else:
            print(json.dumps({{"result": json.dumps({{"verdict": SEQ[min(idx, len(SEQ) - 1)], "reasons": ["because"]}})}}))
    """)
    return runner.Tools(build=[sys.executable, build], review=[sys.executable, review], claude=[sys.executable, claude])


def calls(d, name):
    try:
        return open(os.path.join(d, name + ".calls")).read().splitlines()
    except FileNotFoundError:
        return []


def make(check=GREEN, max_fix=3, verify="opus", **kw):
    COUNTER[0] += 1
    d = tempfile.mkdtemp(dir=TMP)
    brief = os.path.join(d, "brief.md")
    with open(brief, "w") as f:
        f.write("BRIEF-SECRET-TEXT implement the thing\n")
    st = runner.new_state(worktree=repo(), task=f"T-{COUNTER[0]}", project="rt", brief=brief, check=check, tier=2,
                          verify_model=verify, max_fix=max_fix, **kw)
    rundir = runner.run_dir("rt", st.task)
    return d, st, rundir


def go(d, st, rundir, **fakes_kw):
    rn = runner.Runner(st, rundir, fakes(d, **fakes_kw))
    rn.save()
    rn.run()
    return rn


def stages(st):
    return [h[0] for h in st.history]


class Sequence(unittest.TestCase):
    def test_happy_path_reaches_ready_with_one_build(self):
        d, st, rd = make()
        rn = go(d, st, rd)
        self.assertEqual(st.stage, "Ready")
        self.assertEqual(stages(st), ["Preflight", "Build", "Check", "Review", "Verify"])
        self.assertEqual(calls(d, "build"), ["build"])
        self.assertEqual(st.ready_sha, git(st.worktree, "rev-parse", "HEAD"))
        self.assertEqual(st.builder_family, "fakefam")
        self.assertIn("--builder fakefam", calls(d, "review")[0])

    def test_review_fix_loop_re_reviews_only_the_fix(self):
        d, st, rd = make()
        go(d, st, rd, reviews=("fix", "clean"))
        self.assertEqual(st.stage, "Ready")
        self.assertEqual(calls(d, "build"), ["build", "fix"])
        self.assertEqual(st.fix_round, 1)
        first, second = calls(d, "review")
        self.assertNotIn("--since", first)
        self.assertIn("--since", second)
        self.assertIn("--prior", second)
        self.assertEqual(stages(st), ["Preflight", "Build", "Check", "Review", "Fix", "Check", "Review", "Verify"])

    def test_fix_round_passes_a_stated_change_to_the_builder(self):
        """C2: bin/build refuses a fix with no stated change, so the runner must say what the round changes."""
        d, st, rd = make()
        go(d, st, rd, reviews=("fix", "clean"))
        argvs = [json.loads(l) for l in open(os.path.join(d, "build.argv")).read().splitlines()]
        self.assertNotIn("--changed", argvs[0])
        fix = argvs[1]
        self.assertIn("--changed", fix)
        self.assertIn("review findings", fix[fix.index("--changed") + 1])

    def test_a_refused_retry_is_a_stop_not_a_loop(self):
        d, st, rd = make()
        fk = fakes(d)
        refuse = fake(d, "refuse.py", """
            print("FAIL: RETRY REFUSED: rt/T fix attempt 2 is a retry and states no change.", file=sys.stderr)
            sys.exit(1)
        """)
        fk.build = [sys.executable, refuse]
        rn = runner.Runner(st, rd, fk)
        rn.save()
        rn.run()
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("RETRY REFUSED", st.stop_reason)

    def test_fix_prompt_carries_findings_and_the_brief(self):
        d, st, rd = make()
        go(d, st, rd, reviews=("fix", "clean"))
        text = open(os.path.join(rd, "fix-1.md")).read()
        self.assertIn("it is wrong", text)
        self.assertIn("BRIEF-SECRET-TEXT", text)

    def test_review_still_failing_at_the_cap_goes_to_the_verifier(self):
        d, st, rd = make(max_fix=1)
        go(d, st, rd, reviews=("fix",), verdicts=("PASS+NOTES",))
        self.assertEqual(st.stage, "Ready")
        self.assertEqual(st.verify_verdict, "PASS+NOTES")
        self.assertEqual(calls(d, "build"), ["build", "fix"])
        self.assertIn("fix_required_at_cap", [h[1] for h in st.history])

    def test_verifier_fail_at_the_cap_is_a_hard_stop(self):
        d, st, rd = make(max_fix=1)
        go(d, st, rd, verdicts=("FAIL",))
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("verifier FAIL at the fix-round cap", st.stop_reason)
        self.assertEqual(calls(d, "build"), ["build", "fix"])

    def test_verifier_fail_below_the_cap_fixes_and_retries(self):
        d, st, rd = make()
        go(d, st, rd, verdicts=("FAIL", "PASS"))
        self.assertEqual(st.stage, "Ready")
        self.assertEqual(st.fix_round, 1)

    def test_verify_none_skips_the_verifier(self):
        d, st, rd = make(verify="none")
        go(d, st, rd)
        self.assertEqual(st.stage, "Ready")
        self.assertEqual(calls(d, "claude"), [])

    def test_unparseable_verifier_reply_stops(self):
        d, st, rd = make()
        go(d, st, rd, claude_raw="not json at all")
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("did not parse", st.stop_reason)


class StopsAndCaps(unittest.TestCase):
    def test_a_check_that_cannot_run_stops_before_any_builder_spend(self):
        d, st, rd = make(check="no-such-command-xyz --version")
        go(d, st, rd)
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("cannot run", st.stop_reason)
        self.assertEqual(calls(d, "build"), [])

    def test_missing_pytest_is_a_broken_check_not_a_red_test(self):
        d, st, rd = make(check="echo 'No module named pytest' >&2; exit 1")
        go(d, st, rd)
        self.assertEqual(st.stage, "Stopped")
        self.assertEqual(calls(d, "build"), [])

    def test_a_missing_module_the_task_will_write_is_a_legitimate_red(self):
        d, st, rd = make(check="test -f DONE || { echo \"ModuleNotFoundError: No module named 'calc'\"; exit 1; }")
        go(d, st, rd)
        self.assertEqual(st.stage, "Ready")

    def test_red_tests_use_fix_rounds_then_stop_at_the_cap(self):
        d, st, rd = make(check="false", max_fix=2)
        go(d, st, rd, build_green=False)
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("tests still failing after 2 fix rounds", st.stop_reason)
        self.assertEqual(calls(d, "build"), ["build", "fix", "fix"])

    def test_builder_infrastructure_failure_stops_without_a_fix_round(self):
        d, st, rd = make()
        go(d, st, rd, build_exit=75)
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("infrastructure", st.stop_reason)
        self.assertNotIn("Check", stages(st))

    def test_a_refused_fix_round_stops(self):
        d, st, rd = make()
        rn = runner.Runner(st, rd, fakes(d))
        bad = fake(d, "cap.py", """
            print("builder_family: fakefam", file=sys.stderr)
            print("FAIL: fix-round cap: x has used 3 fix rounds", file=sys.stderr)
            sys.exit(1)
        """)
        rn.tools.build = [sys.executable, bad]
        rn.save()
        rn.run()
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("fix-round cap", st.stop_reason)


class Idempotence(unittest.TestCase):
    def test_build_is_skipped_when_the_work_is_already_there(self):
        d, st, rd = make()
        open(os.path.join(st.worktree, "DONE"), "w").write("x")
        git(st.worktree, "add", "-A")
        git(st.worktree, "commit", "-q", "-m", "already built")
        go(d, st, rd)
        self.assertEqual(st.stage, "Ready")
        self.assertEqual(calls(d, "build"), [])
        self.assertIn("skipped_green", [h[1] for h in st.history])

    def test_green_but_uncommitted_work_stops_for_a_human(self):
        d, st, rd = make()
        git(st.worktree, "commit", "-q", "--allow-empty", "-m", "ahead of base")
        open(os.path.join(st.worktree, "DONE"), "w").write("x")
        go(d, st, rd)
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("uncommitted", st.stop_reason)
        self.assertEqual(calls(d, "build"), [])


class Trace(unittest.TestCase):
    def test_trace_has_spans_per_node_and_no_content(self):
        d, st, rd = make()
        go(d, st, rd)
        recs = [json.loads(line) for line in open(os.path.join(rd, "trace.jsonl"))]
        steps = [r for r in recs if r["ev"] == "end" and r["name"] == "forge.task.step"]
        self.assertEqual([r["attrs"]["node"] for r in steps], stages(st))
        self.assertTrue(any(r["name"] == "forge.agent.cli" for r in recs))
        for r in recs:
            self.assertTrue(set(r.get("attrs", {})) <= set(runner.Trace.ALLOWED))
        blob = open(os.path.join(rd, "trace.jsonl")).read()
        self.assertNotIn("BRIEF-SECRET-TEXT", blob)
        self.assertNotIn(st.worktree, blob)


class Events(unittest.TestCase):
    def spans(self, task):
        p = os.path.join(TMP, "state", "events", "rt", task + ".jsonl")
        recs = [json.loads(line) for line in open(p)]
        ends = {r["span_id"]: r for r in recs if r["type"] == "end"}
        return [(r, ends.get(r["span_id"])) for r in recs if r["type"] == "start"]

    def test_one_event_span_per_node_with_stage_attempt_and_outcome_and_no_content(self):
        d, st, rd = make()
        go(d, st, rd)
        nodes = [(s["name"], s["attrs"], e["attrs"] if e else None) for s, e in self.spans(st.task) if s["name"].startswith("node.")]
        self.assertEqual([n[0] for n in nodes], [f"node.{x}" for x in stages(st)])
        for _, start, end in nodes:
            self.assertEqual(set(start), {"stage", "attempt", "fix_round"})
            self.assertIsNotNone(end)
        self.assertEqual(dict(zip(stages(st), [n[2].get("outcome") for n in nodes]))["Review"], "pass")
        blob = open(os.path.join(TMP, "state", "events", "rt", st.task + ".jsonl")).read()
        self.assertNotIn("BRIEF-SECRET-TEXT", blob)
        self.assertNotIn(st.worktree, blob)

    def test_children_get_the_run_marker_and_the_node_span_as_their_parent(self):
        d, st, rd = make()
        go(d, st, rd)
        env = json.loads(open(os.path.join(d, "build.env")).read())
        node = [s for s, _ in self.spans(st.task) if s["name"] == "node.Build"][0]
        self.assertEqual(env["FORGE_PARENT_SPAN"], node["span_id"])
        self.assertRegex(env["FORGE_RUN_ID"], r"^[0-9a-f]{12}$")
        self.assertEqual(env["FORGE_OWNER_PID"], str(os.getpid()))


DRIVER = """
import sys, json
sys.path.insert(0, {bin!r})
from forgelib import runner
rd, d = sys.argv[1], sys.argv[2]
tools = runner.Tools(build=[sys.executable, d + "/build.py"], review=[sys.executable, d + "/review.py"], claude=[sys.executable, d + "/claude.py"])
rn = runner.Runner(runner.load_state(rd), rd, tools)
try:
    print(rn.run())
except runner.Busy:
    print("BUSY")
"""


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie still answers kill(0)
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class KillAndResume(unittest.TestCase):
    def drive(self, rd, d, **kw):
        return subprocess.Popen([sys.executable, "-c", DRIVER.format(bin=os.path.abspath(BIN)), rd, d], stdout=subprocess.PIPE,
                                text=True, **kw)

    def test_kill_9_mid_review_resumes_there_without_rebuilding_and_reaps_the_orphan(self):
        d, st, rd = make()
        fakes(d)
        open(os.path.join(d, "review.mode"), "w").write("hang")
        runner.Runner(st, rd).save()
        p = self.drive(rd, d)
        for _ in range(200):
            if os.path.exists(os.path.join(d, "review.hung")):
                break
            time.sleep(0.1)
        else:
            p.kill()
            self.fail("review never started")
        orphan = int(open(os.path.join(d, "review.child")).read())

        second = self.drive(rd, d)  # a second runner on the same Task must be refused while the first lives
        self.assertEqual(second.communicate(timeout=30)[0].strip(), "BUSY")

        os.kill(p.pid, signal.SIGKILL)
        p.wait()
        self.assertTrue(alive(orphan), "the subprocess outlives the killed runner")
        saved = runner.load_state(rd)
        self.assertEqual((saved.stage, saved.attempt), ("Review", 1))
        self.assertEqual(calls(d, "build"), ["build"])

        open(os.path.join(d, "review.mode"), "w").write("ok")
        r = self.drive(rd, d)  # no stale lock: the kernel dropped it when the runner died
        out = r.communicate(timeout=60)[0]
        self.assertIn("killed an orphaned subprocess", out)
        self.assertIn("Ready", out)
        self.assertFalse(alive(orphan), "resume reaps the orphan")
        done = runner.load_state(rd)
        self.assertEqual(done.stage, "Ready")
        self.assertEqual(calls(d, "build"), ["build"], "finished work is not redone")
        self.assertEqual(stages(done).count("Review"), 1)

    def test_kill_mid_build_reruns_build_only(self):
        d, st, rd = make()
        fakes(d)
        slow = fake(d, "build.py", f"""
            D = {d!r}
            open(D + "/build.calls", "a").write("build\\n")
            open(D + "/build.hung", "w").write("1")
            time.sleep(300)
        """)
        runner.Runner(st, rd).save()
        p = self.drive(rd, d)
        for _ in range(200):
            if os.path.exists(os.path.join(d, "build.hung")):
                break
            time.sleep(0.1)
        os.kill(p.pid, signal.SIGKILL)
        p.wait()
        self.assertEqual(runner.load_state(rd).stage, "Build")
        os.remove(slow)
        fakes(d)  # a builder that works
        open(os.path.join(d, "build.calls"), "w").close()
        out = self.drive(rd, d).communicate(timeout=60)[0]
        self.assertIn("Ready", out)
        self.assertEqual(calls(d, "build"), ["build"])

    def test_a_reused_pid_is_not_killed(self):
        d, st, rd = make()
        bystander = subprocess.Popen(["sleep", "30"], start_new_session=True)
        try:
            st.child_pgid, st.child_start = bystander.pid, 1  # same group number, a different start time
            self.assertFalse(runner.reap_orphan(st))
            self.assertTrue(alive(bystander.pid))
        finally:
            bystander.kill()
            bystander.wait()


if __name__ == "__main__":
    unittest.main()
