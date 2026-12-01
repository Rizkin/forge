import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-budget-test-")
STATE = os.path.join(TMP, "state")
VAULT = os.path.join(TMP, "vault")
CFG = os.path.join(TMP, "config.toml")
os.makedirs(os.path.join(VAULT, "Forge", "bo"), exist_ok=True)
sys.path.insert(0, BIN)

_SAVED = {k: os.environ.get(k) for k in ("FORGE_STATE_DIR", "FORGE_CONFIG")}
CLEAN = ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH", "FORGE_RUN_ID", "FORGE_RUN_PARENTS", "FORGE_PARENT_SPAN", "FORGE_OWNER_PID")


def write_cfg(extra=""):
    with open(CFG, "w") as f:
        f.write(f'[vault]\npath = "{VAULT}"\nforge_dir = "Forge"\n{extra}')


def setUpModule():
    from forgelib import common
    _SAVED["common.CFG"] = common.CFG
    os.environ["FORGE_STATE_DIR"] = STATE
    os.environ["FORGE_CONFIG"] = CFG
    common.CFG = CFG  # fixed at import time: in-process load_cfg() must read this module's config, not whatever an earlier module left
    for k in CLEAN:
        os.environ.pop(k, None)
    write_cfg()


def tearDownModule():
    from forgelib import common
    common.CFG = _SAVED.pop("common.CFG", common.CFG)
    for k, v in _SAVED.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


FAKE_GH = '#!/bin/sh\necho \'{"login":"t","id":1,"name":"t"}\'\n'
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_DIR"]
plan = json.load(open(os.path.join(d, "plan.json")))
calls = os.path.join(d, "calls.jsonl")
n = len(open(calls).read().splitlines()) if os.path.exists(calls) else 0
open(calls, "a").write(json.dumps(sys.argv[1:]) + "\n")
step = plan[min(n, len(plan) - 1)]
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s"}), flush=True)
res = {"ok": {"subtype": "success", "is_error": False, "result": "done", "session_id": "s", "num_turns": 2},
       "limit": {"subtype": "error_during_execution", "is_error": True, "result": "429 rate limit: usage limit reached", "session_id": "s", "num_turns": 1}}[step["result"]]
print(json.dumps({"type": "result", "usage": {"input_tokens": 100, "output_tokens": 40}, **res}), flush=True)
sys.exit(step.get("rc", 0))
'''
BAD_CHECK = 'echo "FAILED tests/t.py::test_x - AssertionError: boom"; exit 1'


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


def note(task):
    p = os.path.join(VAULT, "Forge", "bo", f"{task}-thing.md")
    with open(p, "w") as f:
        f.write(f"---\ntype: task\nid: {task}\nstatus: in_progress\nneeds_user: false\n---\n# {task}\n\n## Goal\nx\n")
    return p


def seed(task, rows):
    """rows: (attempt, outcome, extra) -> ledger rows written the way bin/build writes them (one builder call each)."""
    from forgelib import ledger
    for att, outcome, extra in rows:
        ledger.log("build", extra.pop("role", "builder:tier2"), "cli:claude", "claude-sonnet-5-5", {"in": 10, "out": 5, "exact": True},
                   outcome=outcome, reason=extra.pop("reason", ""), project="bo", task=task, attempt=att, **extra)


class Signature(unittest.TestCase):
    def test_noise_does_not_change_the_signature(self):
        from forgelib import budget
        a = ("============ FAILURES ============\n/tmp/abc123/work/tests/t.py:44: in test_x\nE   AssertionError: got 0x7f12ab expected 3 at 2026-11-30T10:00:01Z\n"
             "FAILED tests/t.py::test_x - AssertionError: got 0x7f12ab expected 3\n1 failed in 0.31s\n")
        b = ("============ FAILURES ============\n/var/run/zzz999/other/tests/t.py:97: in test_x\nE   AssertionError: got 0x55aa00 expected 3 at 2026-12-01T22:41:09Z\n"
             "FAILED tests/t.py::test_x - AssertionError: got 0x55aa00 expected 3\n1 failed in 1.77s\n")
        self.assertEqual(budget.signature(a), budget.signature(b))
        self.assertRegex(budget.signature(a), r"^[0-9a-f]{16}$")

    def test_a_different_failure_has_a_different_signature(self):
        from forgelib import budget
        a = budget.signature("FAILED tests/t.py::test_x - AssertionError: boom\n")
        self.assertNotEqual(a, budget.signature("FAILED tests/t.py::test_y - AssertionError: boom\n"))
        self.assertNotEqual(a, budget.signature("FAILED tests/t.py::test_x - KeyError: 'k'\n"))
        self.assertEqual(budget.signature(""), "")

    def test_words_are_short_and_redacted(self):
        from forgelib import budget
        _, words = budget.fingerprint("FAILED tests/t.py::test_x - AssertionError: boom " + "y" * 400 + "\n")
        self.assertLessEqual(len(words), 120)
        self.assertIn("test_x", words)


class Config(unittest.TestCase):
    def test_defaults_tier_override_and_config_layers(self):
        from forgelib import budget
        d = budget.defaults({}, 2)
        self.assertEqual((d["max_attempts"], d["max_identical_errors"], d["max_tier_escalations"], d["max_infra_fallthroughs"],
                          d["max_wall_minutes"], d["max_cost_usd"]), (3, 2, 1, 2, 60, 6.0))
        t4 = budget.defaults({}, 4)
        self.assertEqual((t4["max_attempts"], t4["max_cost_usd"]), (2, 3.0))
        cfg = {"budget": {"max_attempts": 5, "tier2": {"max_attempts": 4}, "tier4": {"max_cost_usd": 1.5}}}
        self.assertEqual(budget.defaults(cfg, 2)["max_attempts"], 4)
        self.assertEqual(budget.defaults(cfg, 1)["max_attempts"], 5)
        self.assertEqual(budget.defaults(cfg, 4)["max_cost_usd"], 1.5)

    def test_a_bad_config_raises(self):
        from forgelib import budget
        for bad in ({"max_attemps": 3}, {"max_attempts": 0}, {"max_attempts": "3"}, {"max_cost_usd": True}, {"max_wall_minutes": -1}):
            with self.assertRaises(ValueError, msg=bad):
                budget.defaults({"budget": bad}, 2)


class Refusal(unittest.TestCase):
    def setUp(self):
        write_cfg()

    def gate(self, task, attempt, phase="build", **kw):
        from forgelib import gates
        return gates.refusal(repo(task), "bo", task, phase, attempt, **kw)

    def test_two_identical_errors_stop_the_third_run_and_write_the_note(self):
        from forgelib import budget, gates
        task = "T-b1"
        path = note(task)
        sig, words = budget.fingerprint("FAILED tests/t.py::test_x - AssertionError: boom\n")
        seed(task, [(1, "fail", {"sig": sig, "err": words, "att_type": "build"}), (2, "fail", {"sig": sig, "err": words, "att_type": "retry"})])
        why = gates.refusal(repo(task), "bo", task, "build", 3, tier=2, att_type="retry")
        self.assertIsNotNone(why)
        self.assertTrue(why.startswith("BUDGET STOP"), why)
        self.assertNotIn("fix-round cap", why)
        lines = why.splitlines()
        self.assertLessEqual(len(lines), 10)
        for o in ("split", "re-scope", "simplify", "defer", "kill"):
            self.assertIn(o, why)
        self.assertIn("Recommend:", why)
        self.assertIn("the same error 2 times", why)
        budget.halt("bo", task, why)
        text = open(path).read()
        for want in ("status: blocked", "needs_user: true", "stop_reason: po-decision", "## Escalation", "BUDGET STOP"):
            self.assertIn(want, text)
        self.assertIn("blocked_reason: ", text)
        self.assertIn("HARD:", text)

    def test_three_different_errors_stop_on_attempts_alone(self):
        task = "T-b2"
        seed(task, [(i, "fail", {"sig": f"{i:016x}", "err": f"e{i}", "att_type": "build" if i == 1 else "retry"}) for i in (1, 2, 3)])
        why = self.gate(task, 4, tier=2, att_type="retry")
        self.assertTrue(why and why.startswith("BUDGET STOP"), why)
        self.assertIn("3 builder attempts", why)
        self.assertNotIn("same error", why.splitlines()[0])

    def test_under_the_limits_runs(self):
        task = "T-b3"
        seed(task, [(1, "fail", {"sig": "a" * 16, "att_type": "build"}), (2, "fail", {"sig": "b" * 16, "att_type": "retry"})])
        self.assertIsNone(self.gate(task, 3, tier=2, att_type="retry"))

    def test_cost_over_the_ceiling_stops(self):
        from forgelib import ledger
        task = "T-b4"
        ledger.log("build", "builder:tier2", "cli:claude", "claude-sonnet-5-5", {"in": 1, "out": 1, "exact": True, "cost_reported": 9.0},
                   outcome="fail", project="bo", task=task, attempt=1)
        path = os.path.join(STATE, "usage", "bo", task + ".jsonl")
        rows = [json.loads(l) for l in open(path)]
        rows[0]["cost_usd"] = 6.5
        open(path, "w").write("".join(json.dumps(r) + "\n" for r in rows))
        why = self.gate(task, 2, tier=2, att_type="retry")
        self.assertTrue(why and "ceiling" in why.splitlines()[0], why)

    def test_active_minutes_over_the_ceiling_stop_but_idle_gaps_do_not_count(self):
        task = "T-b5"
        p = os.path.join(STATE, "usage", "bo")
        os.makedirs(p, exist_ok=True)

        def row(ts, att):
            return {"ts": ts, "kind": "call", "phase": "build", "role": "builder:tier2", "attempt": att, "outcome": "fail", "cost_usd": 0.01,
                    "att_type": "build", "sig": f"{att:016x}"}
        # 70 minutes of rows 10 minutes apart: all active
        busy = [row(f"2026-11-30T{10 + (i * 10) // 60:02d}:{(i * 10) % 60:02d}:00Z", 1) for i in range(8)]
        open(os.path.join(p, task + ".jsonl"), "w").write("".join(json.dumps(r) + "\n" for r in busy))
        self.assertIsNotNone(self.gate(task, 2, tier=2, att_type="retry"))
        # the same 70 minutes with a night in the middle: not active time
        gap = busy[:3] + [row("2026-12-01T09:00:00Z", 1), row("2026-12-01T09:10:00Z", 1)]
        t2 = "T-b5b"
        open(os.path.join(p, t2 + ".jsonl"), "w").write("".join(json.dumps(r) + "\n" for r in gap))
        self.assertIsNone(self.gate(t2, 2, tier=2, att_type="retry"))

    def test_the_running_attempt_is_not_counted_against_itself(self):
        task = "T-b6"
        seed(task, [(1, "fail", {"sig": "a" * 16, "att_type": "build"}), (2, "fail", {"sig": "b" * 16, "att_type": "retry"}),
                    (3, "fallthrough", {"att_type": "infra"}), (3, "fail", {"sig": "c" * 16, "att_type": "retry"})])
        self.assertIsNone(self.gate(task, 3, tier=2, att_type="retry"))  # a fall-through or ralph chain re-executing attempt 3

    def test_fall_throughs_inside_one_attempt_count_toward_the_infra_cap(self):
        # Astra C1 major 1: the running attempt's own infra rows were skipped, so a chain of quota fall-throughs never reached the cap
        task = "T-b12"
        seed(task, [(1, "fail", {"sig": "a" * 16, "att_type": "build"}),
                    (2, "fallthrough", {"att_type": "infra", "role": "builder:tier3:opencode"}),
                    (2, "fallthrough", {"att_type": "infra", "role": "builder:tier3:command-code"})])
        why = self.gate(task, 2, tier=3, att_type="retry")
        self.assertTrue(why and "fall-through" in why.splitlines()[0], why)

    def test_one_fall_through_inside_the_attempt_still_runs(self):
        task = "T-b13"
        seed(task, [(1, "fail", {"sig": "a" * 16, "att_type": "build"}), (2, "fallthrough", {"att_type": "infra"})])
        self.assertIsNone(self.gate(task, 2, tier=3, att_type="retry"))

    def test_a_ralph_takeover_on_a_stronger_tier_is_not_a_second_escalation(self):
        # Astra C1 major 2: the attempt kept its first row's tier (4), so the next tier-2 run looked like another escalation
        task = "T-b14"
        seed(task, [(1, "fail", {"sig": "a" * 16, "att_type": "build", "role": "builder:tier4"}),
                    (1, "fail", {"sig": "b" * 16, "att_type": "tier_esc", "role": "builder:tier2"})])
        from forgelib import budget
        self.assertEqual(budget.attempt_type("bo", task, "build", 2, 2), "retry")
        self.assertIsNone(self.gate(task, 2, tier=2, att_type="retry"))

    def test_a_bad_budget_config_refuses_the_run(self):
        write_cfg("[budget]\nmax_attemps = 3\n")
        why = self.gate("T-b7", 1, tier=2)
        self.assertTrue(why and why.startswith("FAIL: budget"), why)
        self.assertIn("fails closed", why)

    def test_a_task_with_no_ledger_is_attempt_one(self):
        self.assertIsNone(self.gate("T-b8", 1, tier=2))

    def test_the_doc_check_can_skip_the_budget(self):
        from forgelib import gates
        task = "T-b9"
        seed(task, [(i, "fail", {"sig": f"{i:016x}", "att_type": "build"}) for i in (1, 2, 3)])
        wt = repo(task)
        self.assertIsNotNone(gates.refusal(wt, "bo", task, "build", 4, tier=2))
        self.assertIsNone(gates.refusal(wt, "bo", task, "build", 4, tier=2, budget=False))

    def test_the_fix_round_cap_still_comes_first_with_its_wording(self):
        task = "T-b10"
        seed(task, [(i, "fail", {"sig": f"{i:016x}", "att_type": "build"}) for i in (1, 2, 3)])
        why = self.gate(task, 4, phase="fix", tier=2)
        self.assertIn("fix-round cap", why)

    def test_a_tier_escalation_is_capped_by_its_own_limit(self):
        task = "T-b11"
        seed(task, [(1, "fail", {"sig": "a" * 16, "att_type": "build", "role": "builder:tier1"}),
                    (2, "fail", {"sig": "b" * 16, "att_type": "tier_esc", "role": "builder:tier2"})])
        why = self.gate(task, 3, tier=3, att_type="tier_esc")
        self.assertTrue(why and "tier escalation" in why.splitlines()[0], why)
        self.assertIsNone(self.gate(task, 3, tier=3, att_type="retry"))


class Build(unittest.TestCase):
    """Real bin/build runs with a fake claude, the way tests/test_build_obs.py does them."""

    def setUp(self):
        write_cfg()

    def run_build(self, task, plan, *extra, tier=1):
        fake = tempfile.mkdtemp(dir=TMP)
        for name, body in (("gh", FAKE_GH), ("claude", FAKE_CLAUDE)):
            p = os.path.join(fake, name)
            open(p, "w").write(body)
            os.chmod(p, 0o755)
        json.dump(plan, open(os.path.join(fake, "plan.json"), "w"))
        env = dict(os.environ, PATH=fake + os.pathsep + os.environ["PATH"], FAKE_DIR=fake)
        for k in CLEAN:
            env.pop(k, None)
        wt = repo(task)
        proc = subprocess.run([sys.executable, os.path.join(BIN, "build"), "--tier", str(tier), "--worktree", wt, "--prompt", "do it",
                               "--project", "bo", "--task", task, *extra], capture_output=True, text=True, env=env, cwd=wt, timeout=120)
        return proc, fake

    def rows(self, task):
        return [json.loads(l) for l in open(os.path.join(STATE, "usage", "bo", task + ".jsonl"))]

    def test_a_failing_check_logs_its_signature_and_the_attempt_type(self):
        proc, _ = self.run_build("T-c1", [{"result": "ok"}], "--check", BAD_CHECK)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        fails = [r for r in self.rows("T-c1") if r.get("outcome") == "fail"]
        self.assertTrue(fails, self.rows("T-c1"))
        self.assertRegex(fails[-1]["sig"], r"^[0-9a-f]{16}$")
        self.assertIn("test_x", fails[-1]["err"])
        self.assertEqual(fails[-1]["att_type"], "build")
        self.assertIn("budget: 1/3 attempts", proc.stderr)

    def test_two_builds_with_the_same_error_then_a_third_is_refused_and_the_note_is_blocked(self):
        task = "T-c2"
        path = note(task)
        for n in range(2):  # a retry must say what changed (C2); the failure itself is the same twice
            proc, fake = self.run_build(task, [{"result": "ok"}], "--check", BAD_CHECK, *(["--changed", f"added context: note {n}"] if n else []))
            self.assertEqual(proc.returncode, 1, proc.stderr)
        proc, fake = self.run_build(task, [{"result": "ok"}], "--check", BAD_CHECK, "--changed", "a different approach: rewrite from scratch")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("BUDGET STOP", proc.stderr)
        self.assertFalse(os.path.exists(os.path.join(fake, "calls.jsonl")), "no builder may start after the stop")
        text = open(path).read()
        for want in ("status: blocked", "needs_user: true", "stop_reason: po-decision", "## Escalation"):
            self.assertIn(want, text)
        self.assertEqual([r.get("att_type") for r in self.rows(task) if r.get("kind") == "call" and r.get("outcome") == "fail"], ["build", "retry"])

    def test_a_quota_error_is_infra_not_an_attempt_and_the_third_fallthrough_stops(self):
        from forgelib import budget
        task = "T-c3"
        note(task)
        for _ in range(2):
            proc, _ = self.run_build(task, [{"result": "limit", "rc": 1}])
            self.assertEqual(proc.returncode, 75, proc.stderr)
        rows = [r for r in self.rows(task) if str(r.get("role", "")).startswith("builder")]
        self.assertTrue(rows and all(r.get("att_type") == "infra" for r in rows), rows)
        m = budget.measure(rows)
        self.assertEqual((m["attempts"], m["infra"]), (0, 2))
        proc, fake = self.run_build(task, [{"result": "ok"}])  # the third infra fall-through (cap 2) does not start
        stop = [l for l in proc.stderr.splitlines() if "BUDGET STOP" in l]
        self.assertTrue(stop and "infra" in stop[0], proc.stderr)
        self.assertFalse(os.path.exists(os.path.join(fake, "calls.jsonl")))


    def test_the_stated_change_is_recorded_on_the_ledger_row(self):
        task = "T-c4"
        note(task)
        proc, _ = self.run_build(task, [{"result": "ok"}], "--phase", "fix", "--changed", "narrowed the scope to bin/calc only", "--check", BAD_CHECK)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        fails = [r for r in self.rows(task) if r.get("outcome") == "fail"]
        self.assertEqual(fails[-1]["changed"], "narrowed the scope to bin/calc only")

    def test_a_fix_round_with_no_stated_change_never_starts_a_builder(self):
        task = "T-c5"
        note(task)
        proc, fake = self.run_build(task, [{"result": "ok"}], "--phase", "fix", "--check", BAD_CHECK)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("RETRY REFUSED", proc.stderr)
        self.assertFalse(os.path.exists(os.path.join(fake, "calls.jsonl")))

    def test_bin_ralph_refuses_a_fix_round_with_no_stated_change(self):
        task = "T-c6"
        note(task)
        wt = repo(task)
        env = dict(os.environ)
        for k in CLEAN:
            env.pop(k, None)
        proc = subprocess.run([sys.executable, os.path.join(BIN, "ralph"), "--worktree", wt, "--prompt", "x", "--check", "true", "--project", "bo",
                               "--task", task, "--phase", "fix"], capture_output=True, text=True, env=env, cwd=wt, timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("RETRY REFUSED", proc.stderr)


class Telemetry(unittest.TestCase):
    def test_summary_carries_the_budget_fields(self):
        from forgelib import budget, render
        task = "T-d1"
        seed(task, [(1, "fail", {"sig": "a" * 16, "err": "test_x · AssertionError: boom", "att_type": "build"}),
                    (2, "fail", {"sig": "a" * 16, "err": "test_x · AssertionError: boom", "att_type": "retry"})])
        calls, events, meta = render.collect({}, "bo", task, with_transcript=False)
        s = render.summary({}, calls, events, meta=meta)
        self.assertTrue(s["budget_used"].startswith("2/3 attempts"), s["budget_used"])
        self.assertEqual(s["last_error_signature"], "a" * 16)
        for f in ("budget_used", "last_error_signature", "elapsed_min", "last_event"):
            self.assertIn(f, render.FIELDS)
        self.assertNotIn("stop_reason", render.FIELDS)

    def test_a_ralph_chain_is_one_attempt(self):
        from forgelib import budget
        rows = [{"ts": f"2026-11-30T10:0{i}:00Z", "kind": "call", "phase": "build", "role": "builder:tier4", "attempt": 1, "outcome": "fail",
                 "att_type": "build", "sig": "a" * 16} for i in range(5)]
        m = budget.measure(rows)
        self.assertEqual((m["attempts"], m["identical"]), (1, 1))

    def test_legacy_rows_without_a_type_still_count(self):
        from forgelib import budget
        rows = [{"ts": "2026-11-30T10:00:00Z", "kind": "call", "phase": "build", "role": "builder:tier3", "attempt": 1, "outcome": "fallthrough"},
                {"ts": "2026-11-30T10:01:00Z", "kind": "call", "phase": "build", "role": "builder:tier2", "attempt": 1, "outcome": "fail"}]
        m = budget.measure(rows)
        self.assertEqual((m["attempts"], m["infra"]), (1, 1))


class ChangeBeforeRetry(unittest.TestCase):
    """C2 helpers: what counts as a stated change, the escalation block's shape, and the one-step-up tier rule."""

    def setUp(self):
        write_cfg()

    def test_placeholders_and_short_text_state_nothing(self):
        from forgelib import budget
        for empty in (None, "", "none", "N/A", "same", "same as before", "unchanged", "tbd", "-", "retry", "try again"):
            self.assertEqual(budget.stated(empty), "", empty)
        self.assertEqual(budget.stated("the brief now names the failing import"), "the brief now names the failing import")

    def test_a_stated_change_is_one_redacted_line_of_at_most_120_chars(self):
        from forgelib import budget
        s = budget.stated("the brief now names\nthe failing import " + "x" * 300)
        self.assertNotIn("\n", s)
        self.assertLessEqual(len(s), 120)

    def test_the_escalation_block_is_ten_lines_with_five_options_and_a_recommendation(self):
        from forgelib import budget
        seed("T-e1", [(1, "fail", {"sig": "a" * 16, "err": "test_x · AssertionError: boom", "att_type": "build"})])
        block = budget.stop_block("bo", "T-e1", "no_change", tier=2, cause="spec ambiguous", why="the brief never names the module",
                                  diagnosis="the brief never names the module")
        self.assertLessEqual(len(block.splitlines()), 10)
        self.assertIn("Likely cause: spec ambiguous (the brief never names the module).", block)
        self.assertIn("Options: 1 split; 2 re-scope; 3 simplify; 4 defer; 5 kill.", block)
        self.assertIn("Recommend: re-scope", block)

    def test_tier_up_goes_exactly_one_step_up_and_never_down(self):
        from forgelib import budget
        self.assertEqual(budget.tier_up("bo", "T-up1", 4), (3, None))
        self.assertEqual(budget.tier_up("bo", "T-up1", 3), (2, None))
        self.assertEqual(budget.tier_up("bo", "T-up1", 2), (1, None))
        self.assertEqual(budget.tier_up("bo", "T-up1", 1), (None, "no_stronger_tier"))
        self.assertEqual(budget.tier_up("bo", "T-up1", "x"), (None, "no_stronger_tier"))

    def test_a_second_tier_escalation_is_refused_from_the_ledger_alone(self):
        from forgelib import budget
        seed("T-up2", [(1, "fail", {"att_type": "build"}), (2, "fail", {"att_type": "tier_esc", "changed": "moved the builder up one tier"})])
        new, code = budget.tier_up("bo", "T-up2", 2)
        self.assertIsNone(new)
        self.assertEqual(code, "tier_escalations")


def counts(**kw):
    base = {"attempts": 0, "tier_escalations": 0, "infra": 0, "identical": 0, "cost": 0.0, "minutes": 0}
    base.update(kw)
    return base


class Standup(unittest.TestCase):
    """C3: one plain line per active Task (id, stage, budget used, elapsed, last event), printed when a Task crosses 50% or 100% of a budget."""

    def setUp(self):
        write_cfg()
        from forgelib import budget
        self.lim = budget.defaults({}, 2)

    def test_two_of_three_attempts_crosses_50_and_the_third_crosses_100(self):
        from forgelib import budget
        self.assertEqual(budget.crossings(counts(attempts=1), counts(attempts=2), self.lim), [("attempts", 50)])
        self.assertEqual(budget.crossings(counts(attempts=2), counts(attempts=3), self.lim), [("attempts", 100)])

    def test_nothing_new_is_nothing_to_print(self):
        from forgelib import budget
        self.assertEqual(budget.crossings(counts(attempts=2), counts(attempts=2), self.lim), [])
        self.assertEqual(budget.crossings(counts(attempts=0), counts(attempts=1), self.lim), [])  # 1 of 3 is 33%

    def test_a_jump_past_both_lines_says_100_once(self):
        from forgelib import budget
        self.assertEqual(budget.crossings(counts(cost=0.5), counts(cost=7.0), self.lim), [("cost", 100)])

    def test_every_budget_is_watched_not_only_attempts(self):
        from forgelib import budget
        self.assertEqual(budget.crossings(counts(cost=2.9), counts(cost=3.1), self.lim), [("cost", 50)])
        self.assertEqual(budget.crossings(counts(minutes=29), counts(minutes=31), self.lim), [("minutes", 50)])
        self.assertEqual(budget.crossings(counts(identical=0), counts(identical=1), self.lim), [])  # one failure is not yet a repeat
        self.assertEqual(budget.crossings(counts(identical=1), counts(identical=2), self.lim), [("same error", 100)])
        self.assertEqual(budget.crossings(counts(infra=0), counts(infra=1), self.lim), [("infra fall-throughs", 50)])
        self.assertEqual(budget.crossings(counts(), counts(tier_escalations=1), self.lim), [("tier escalations", 100)])

    def test_the_line_names_the_task_stage_budget_elapsed_and_last_event(self):
        from forgelib import budget
        m = counts(attempts=2, minutes=31, cost=2.1)
        line = budget.standup("T-s1", "4", m, self.lim, "build attempt 2 failed: test_x · AssertionError: boom")
        for want in ("T-s1", "stage 4", "2/3 attempts", "31/60 min", "$2.10/$6.00", "31 min elapsed", "last: build attempt 2 failed: test_x · AssertionError: boom"):
            self.assertIn(want, line)
        self.assertNotIn("BLOCKED", line)
        self.assertNotIn("\n", line)

    def test_a_task_waiting_for_the_po_says_so(self):
        from forgelib import budget
        line = budget.standup("T-s1", "build", counts(attempts=3), self.lim, "build attempt 3 failed", needs_user=True)
        self.assertIn("BLOCKED: needs your decision", line)
        self.assertIn("build", line)

    def test_the_last_event_is_plain_words_and_redacted(self):
        from forgelib import budget
        row = {"kind": "call", "phase": "build", "attempt": 2, "role": "builder:tier2", "outcome": "fail", "err": "test_x · AssertionError: boom"}
        self.assertEqual(budget.plain_event(row), "build attempt 2 failed: test_x · AssertionError: boom")
        row = {"kind": "call", "phase": "build", "attempt": 1, "role": "builder:tier3:opencode", "outcome": "fallthrough", "reason": "429 quota"}
        self.assertIn("another route", budget.plain_event(row))
        self.assertNotIn("fallthrough", budget.plain_event(row))
        self.assertEqual(budget.plain_event({"kind": "event", "phase": "build", "role": "budget", "outcome": "fail", "reason": "BUDGET STOP (the same error 2 times)"}),
                         "budget: BUDGET STOP (the same error 2 times)")
        secret = dict(row, outcome="fail", reason="", err="token sk-ant-api03-" + "A" * 40 + " rejected")
        self.assertNotIn("sk-ant", budget.plain_event(secret))
        self.assertLessEqual(len(budget.plain_event(dict(row, outcome="fail", err="x" * 500))), 140)

    def test_the_note_carries_elapsed_minutes_and_a_plain_last_event(self):
        from forgelib import render
        task = "T-s2"
        seed(task, [(1, "fail", {"sig": "a" * 16, "err": "test_x · AssertionError: boom", "att_type": "build"}),
                    (2, "fail", {"sig": "b" * 16, "err": "test_y · KeyError: k", "att_type": "retry"})])
        calls, events, meta = render.collect({}, "bo", task, with_transcript=False)
        s = render.summary({}, calls, events, meta=meta)
        self.assertEqual(s["last_event"], "build attempt 2 failed: test_y · KeyError: k")
        self.assertIsInstance(s["elapsed_min"], int)
        self.assertTrue(s["budget_used"].startswith("2/3 attempts"), s["budget_used"])

    def test_telemetry_show_prints_the_line_for_the_task(self):
        task = "T-s3"
        seed(task, [(1, "fail", {"sig": "a" * 16, "err": "test_x · AssertionError: boom", "att_type": "build"}),
                    (2, "fail", {"sig": "b" * 16, "err": "test_y · KeyError: k", "att_type": "retry"})])
        env = dict(os.environ)
        for k in CLEAN:
            env.pop(k, None)
        proc = subprocess.run([sys.executable, os.path.join(BIN, "telemetry"), "show", "--project", "bo", "--task", task],
                              capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        first = proc.stdout.splitlines()[0]
        for want in (task, "2/3 attempts", "last: build attempt 2 failed"):
            self.assertIn(want, first)
        self.assertIn('"attempts"', proc.stdout)  # the totals JSON still follows

    def crossed(self, task, rows, extra_cfg=""):
        """rows: (attempt, ts, cost) builder calls written straight into the ledger; returns crossed_line for the last attempt."""
        from forgelib import budget, ledger
        write_cfg(extra_cfg)
        p = ledger.path("bo", task)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            for att, ts, cost in rows:
                f.write(json.dumps({"ts": ts, "kind": "call", "project": "bo", "task": task, "phase": "build", "role": "builder:tier2", "group": "g",
                                    "attempt": att, "outcome": "fail", "cost_usd": cost, "sig": f"{att:016x}", "err": f"e{att}"}) + "\n")
        return budget.crossed_line("bo", task, "build", rows[-1][0], tier=2)

    def test_a_cost_crossing_is_printed_on_the_attempt_that_crosses_it(self):  # Astra C3 major: before and after shared cost and minutes
        task = "T-s5"
        line = self.crossed(task, [(1, "2026-11-30T10:00:00+00:00", 2.0), (2, "2026-11-30T10:10:00+00:00", 2.0)])
        self.assertIn("crossed", line)
        self.assertIn("50% of cost", line)  # $2 of $6 is 33% before this attempt, $4 is 66% after
        self.assertNotIn("100% of cost", line)

    def test_a_minutes_crossing_is_printed_on_the_attempt_that_crosses_it(self):
        task = "T-s6"
        line = self.crossed(task, [(1, "2026-11-30T10:00:00+00:00", 0.0), (2, "2026-11-30T10:19:00+00:00", 0.0)])
        self.assertNotIn("of minutes", line)  # 19 min of 60 is under 50%: control, no false minutes print
        task = "T-s7"
        line = self.crossed(task, [(1, "2026-11-30T10:00:00+00:00", 0.0), (2, "2026-11-30T10:19:00+00:00", 0.0)], '[budget]\nmax_wall_minutes = 30\n')
        self.assertIn("50% of minutes", line)

    def test_the_vault_ui_gets_the_new_fields(self):
        from forgelib import uidata
        for f in ("budget_used", "elapsed_min", "last_event", "last_error_signature"):
            self.assertIn(f, uidata.TELEMETRY)


class StandupBuild(unittest.TestCase):
    """The terminal: bin/build prints the line on the attempt that crosses a line, and not on the others."""

    def setUp(self):
        write_cfg()
        self.helper = Build("run_build")

    def check(self, n):
        return f'echo "FAILED tests/t.py::test_{n} - AssertionError: boom {n}"; exit 1'

    def run3(self, task):
        out = []
        for n in (1, 2, 3):
            extra = ["--changed", f"added context: note number {n}"] if n > 1 else []
            proc, _ = self.helper.run_build(task, [{"result": "ok"}], "--check", self.check(n), *extra)
            out.append(proc.stderr)
        return out

    def test_the_second_of_three_attempts_prints_the_50_percent_line_and_the_first_prints_none(self):
        task = "T-s4"
        note(task)
        first, second, third = self.run3(task)
        self.assertNotIn("standup:", first)
        line = next(l for l in second.splitlines() if l.startswith("standup:"))
        for want in (task, "2/3 attempts", "crossed 50% of attempts"):
            self.assertIn(want, line)
        line = next(l for l in third.splitlines() if l.startswith("standup:"))
        self.assertIn("crossed 100% of attempts", line)
        self.assertIn("3/3 attempts", line)


if __name__ == "__main__":
    unittest.main()
