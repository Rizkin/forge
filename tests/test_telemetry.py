import json, os, stat, subprocess, sys, tempfile, tomllib, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-tele-test-")
os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "CLAUDE_CODE_SESSION_ID"):
    os.environ.pop(k, None)
sys.path.insert(0, BIN)
from forgelib import common, ledger, prices, render  # noqa: E402

CFG = {
    "telemetry": {"spend_warn_usd": 0.5},
    "prices": {
        "alias": {"sonnet": "claude-sonnet-5-5", "opencode-go/deepseek-v4.1-flash": "deepseek-v4.1-flash"},
        "map": {"claude-sonnet-5-5": "anthropic/claude-sonnet-5.5", "glm-5.3": "z-ai/glm-5.3"},
        "models": {"claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.1, "cache_write": 2.5},
                   "glm-5.3": {"input": 1.0, "output": 2.0}},
        "override": {"glm-5.3": {"input": 0.5, "output": 1.0, "cache_read": 0}},
    },
}


def j(*objs):
    return "\n".join(json.dumps(o) for o in objs)


class Parse(unittest.TestCase):
    def test_claude_model_usage(self):
        out = j({"type": "system"}, {"type": "result", "modelUsage": {"claude-sonnet-5-5": {
            "inputTokens": 10, "outputTokens": 20, "cacheReadInputTokens": 300, "cacheCreationInputTokens": 40, "costUSD": 0.01}}})
        u = ledger.parse("cli:claude", out)
        self.assertEqual([(x["in"], x["out"], x["cache_read"], x["cache_write"], x["model"], x["exact"]) for x in u],
                         [(10, 20, 300, 40, "claude-sonnet-5-5", True)])

    def test_codex_subtracts_cached_input(self):
        out = j({"type": "thread.started"}, {"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 5}})
        u = ledger.parse("cli:codex", out)[0]
        self.assertEqual((u["in"], u["cache_read"], u["out"]), (200, 800, 5))

    def test_opencode_sums_steps_and_reasoning(self):
        step = lambda i, o, r: {"type": "step_finish", "part": {"tokens": {"input": i, "output": o, "reasoning": r, "cache": {"read": 7, "write": 0}}, "cost": 0.001}}
        u = ledger.parse("cli:opencode", j({"type": "text", "part": {"text": "hi"}}, step(100, 10, 2), step(50, 5, 0)))[0]
        self.assertEqual((u["in"], u["out"], u["cache_read"]), (150, 17, 14))
        self.assertEqual(ledger.text_of("cli:opencode", j({"type": "text", "part": {"text": "hi"}})), "hi")

    def test_cmd_result(self):
        out = j({"type": "event", "event": {"type": "text_delta", "delta": "O"}},
                {"type": "result", "usage": {"inputTokens": 9, "outputTokens": 1, "cacheReadTokens": 3, "cacheWriteTokens": 0}, "finalText": "OK"})
        self.assertEqual(ledger.parse("cli:cmd", out)[0]["in"], 9)
        self.assertEqual(ledger.text_of("cli:cmd", out), "OK")

    def test_openrouter_cached_split(self):
        out = json.dumps({"usage": {"prompt_tokens": 100, "completion_tokens": 4, "prompt_tokens_details": {"cached_tokens": 60}, "cost": 0.002}})
        u = ledger.parse("http:openrouter", out)[0]
        self.assertEqual((u["in"], u["cache_read"], u["out"], u["cost_reported"]), (40, 60, 4, 0.002))

    def test_zai_http(self):
        u = ledger.parse("http:anthropic-zai", json.dumps({"usage": {"input_tokens": 17, "output_tokens": 52}}))[0]
        self.assertEqual((u["in"], u["out"]), (17, 52))

    def test_unknown_route_reports_nothing(self):
        self.assertEqual(ledger.parse("cli:kimi", "OK"), [])

    def test_estimate_is_marked(self):
        e = ledger.estimate("x" * 401, "y" * 8)
        self.assertEqual((e["in"], e["out"], e["exact"]), (101, 2, False))


class Prices(unittest.TestCase):
    def test_canonical_strips_suffixes_and_aliases(self):
        self.assertEqual(prices.canonical("sonnet", CFG), "claude-sonnet-5-5")
        self.assertEqual(prices.canonical("Claude-Sonnet-5-5[1m]", CFG), "claude-sonnet-5-5")
        self.assertEqual(prices.canonical("claude-sonnet-5-5-20261001", CFG), "claude-sonnet-5-5")
        self.assertEqual(prices.canonical("opencode-go/deepseek-v4.1-flash", CFG), "deepseek-v4.1-flash")

    def test_cost_per_million(self):
        # 1M in at $2 + 1M out at $10 + 1M cache read at $0.10 + 1M cache write at $2.50
        c = prices.cost("claude-sonnet-5-5", {"in": 1_000_000, "out": 1_000_000, "cache_read": 1_000_000, "cache_write": 1_000_000}, CFG)
        self.assertAlmostEqual(c, 14.6)

    def test_override_wins_and_zero_cache_rate_stays_zero(self):
        c = prices.cost("glm-5.3", {"in": 1_000_000, "out": 1_000_000, "cache_read": 1_000_000}, CFG)
        self.assertAlmostEqual(c, 1.5)

    def test_unpriced_is_none(self):
        self.assertIsNone(prices.cost("mystery-model", {"in": 5}, CFG))


class Redact(unittest.TestCase):
    def test_patterns_and_long_tokens(self):
        s = common.redact("key " + "sk-" + "abcdefghijklmnopqrstuvwxyz123" + " and ghp_" + "a" * 36 + " and " + "Z" * 45)
        self.assertNotIn("sk-abcdefghij", s)
        self.assertNotIn("ghp_aaaa", s)
        self.assertNotIn("Z" * 45, s)

    def test_limit_and_ansi(self):
        self.assertEqual(common.redact("\x1b[31mred\x1b[0m  text", 5), "red …")


class Ledger(unittest.TestCase):
    def setUp(self):
        self.p, self.t = "proj", f"T-{self.id().split('.')[-1]}"

    def rows(self):
        return ledger.read(self.p, self.t)

    def test_log_writes_mode_600_outside_repos(self):
        ledger.log("build", "builder:tier1", "cli:claude", model="sonnet", usage={"in": 1, "out": 2, "exact": True},
                   project=self.p, task=self.t)
        path = ledger.path(self.p, self.t)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        r = self.rows()[0]
        self.assertEqual((r["model"], r["phase"], r["attempt"], r["outcome"], r["group"]), ("claude-sonnet-5-5", "build", 1, "pass", "builder"))

    def test_attempts_count_per_phase_and_group(self):
        for _ in range(2):
            ledger.log("build", "builder:tier3:opencode", "cli:opencode", usage={"in": 1, "out": 1, "exact": True}, project=self.p, task=self.t)
        ledger.log("review", "reviewer:zai", "http:anthropic", usage={"in": 1, "out": 1, "exact": True}, project=self.p, task=self.t)
        self.assertEqual([r["attempt"] for r in self.rows()], [1, 2, 1])

    def test_reason_is_redacted(self):
        ledger.log("build", "builder:tier1", "cli:claude", outcome="fail", reason="boom sk-" + "q" * 30, project=self.p, task=self.t)
        self.assertNotIn("qqqq", self.rows()[0]["reason"])

    def test_bad_outcome_becomes_error(self):
        ledger.log("build", "builder:tier1", "cli:claude", outcome="weird", project=self.p, task=self.t)
        self.assertEqual(self.rows()[0]["outcome"], "error")

    def test_fail_open_when_state_unwritable(self):
        old = os.environ["FORGE_STATE_DIR"]
        blocker = os.path.join(TMP, "a-file")
        open(blocker, "w").close()
        os.environ["FORGE_STATE_DIR"] = os.path.join(blocker, "state")  # a path under a regular file cannot be created
        try:
            ledger.log("build", "builder:tier1", "cli:claude", project=self.p, task=self.t)  # must not raise
            ledger.event("verify", "verifier", "fail", "x", project=self.p, task=self.t)
        finally:
            os.environ["FORGE_STATE_DIR"] = old

    def test_refuses_git_worktree(self):
        repo = tempfile.mkdtemp(prefix="forge-repo-")
        subprocess.run(["git", "init", "-q", repo], check=True)
        old = os.environ["FORGE_STATE_DIR"]
        os.environ["FORGE_STATE_DIR"] = os.path.join(repo, "state")
        try:
            ledger.log("build", "builder:tier1", "cli:claude", project=self.p, task=self.t)
            self.assertFalse(os.path.exists(os.path.join(repo, "state", "usage")) and os.listdir(os.path.join(repo, "state", "usage", self.p)))
        finally:
            os.environ["FORGE_STATE_DIR"] = old


class Summary(unittest.TestCase):
    def test_totals_attempts_fallthroughs_and_warning(self):
        calls = [
            {"role": "builder:tier3:opencode", "phase": "build", "attempt": 1, "outcome": "fallthrough", "in": 10, "out": 0, "cost_usd": 0.0},
            {"role": "builder:tier3:glm", "phase": "build", "attempt": 1, "outcome": "pass", "in": 100, "out": 50, "cost_usd": 0.30},
            {"role": "builder:tier2", "phase": "fix", "attempt": 1, "outcome": "pass", "in": 100, "out": 50, "cost_usd": 0.25},
            {"role": "reviewer:zai", "phase": "review", "attempt": 1, "outcome": "pass", "in": 5, "out": 5, "cost_usd": None},
        ]
        s = render.summary(CFG, calls, [])
        self.assertEqual((s["tokens_total"], s["attempts"], s["fix_rounds"], s["fallthroughs"]), (320, 2, 1, 1))
        self.assertEqual((s["cost_usd"], s["spend_warning"]), (0.55, True))

    def test_turn_limit_resume_review_and_idle_fields(self):
        b = lambda ts, outcome, reason, attempt=1, phase="build": {
            "ts": ts, "role": "builder:tier2", "phase": phase, "attempt": attempt, "outcome": outcome, "reason": reason, "in": 1, "out": 1}
        r = lambda ts, attempt, name="openai": {"ts": ts, "role": f"reviewer:{name}", "phase": "review", "attempt": attempt, "outcome": "pass", "in": 1, "out": 1}
        calls = [
            b("2026-11-14T10:00:00Z", "resumed", "turn limit (80 turns)"),
            b("2026-11-14T10:10:00Z", "pass", ""),
            r("2026-11-14T10:12:00Z", 1), r("2026-11-14T10:12:00Z", 1, "kimi"),
            b("2026-11-14T10:50:00Z", "fail", "turn limit after 1 resumes", attempt=1, phase="fix"),
            b("2026-11-14T10:55:00Z", "pass", "turn limit; check green", attempt=2, phase="fix"),
            r("2026-11-14T11:20:00Z", 2),
            {"role": "main-session", "phase": "orchestrator", "in": 5, "out": 5},
        ]
        events = [{"ts": "2026-11-14T11:21:00Z", "kind": "event", "phase": "review", "role": "findings", "outcome": "pass"}]
        s = render.summary(CFG, calls, events)
        self.assertEqual((s["turn_limit_stops"], s["resumes"], s["review_rounds"]), (3, 1, 2))
        self.assertEqual(s["idle_min"], (38 - 20) + (25 - 20))

    def test_a_multi_model_segment_counts_once(self):
        row = {"ts": "2026-11-14T10:00:00Z", "role": "builder:tier1", "phase": "build", "attempt": 1, "outcome": "resumed", "reason": "turn limit", "in": 1, "out": 1}
        s = render.summary(CFG, [dict(row, model="a"), dict(row, model="b")], [])
        self.assertEqual((s["turn_limit_stops"], s["resumes"], s["idle_min"]), (1, 1, 0))

    def test_new_fields_are_in_the_frontmatter_list(self):
        for k in ("turn_limit_stops", "resumes", "review_rounds", "idle_min"):
            self.assertIn(k, render.FIELDS)
            self.assertIn(k, render.summary(CFG, [], []))

    def test_tiny_cost_keeps_precision(self):
        s = render.summary(CFG, [{"role": "x", "in": 1, "out": 1, "cost_usd": 0.00123}], [])
        self.assertEqual((s["cost_usd"], s["spend_warning"]), (0.0012, False))

    def test_frontmatter_set_and_replace(self):
        t = render.set_frontmatter("---\ntype: task\ncost_usd: 1\n---\nbody\n", {"cost_usd": 0.5, "spend_warning": False})
        self.assertIn("cost_usd: 0.5", t)
        self.assertIn("spend_warning: false", t)
        self.assertEqual(t.count("cost_usd"), 1)
        self.assertTrue(t.endswith("body\n"))


class LessonsJob(unittest.TestCase):
    """The background lessons job must write nothing once the Task is gone or its run is no longer current."""
    HAIKU = json.dumps({"type": "result", "result": "- a lesson\n- another",
                        "modelUsage": {"claude-haiku-5-5": {"inputTokens": 3, "outputTokens": 9}}})

    def setUp(self):
        from unittest import mock
        self.p, self.t, self.run = "lp", f"T-{self.id().split('.')[-1]}", "run-1"
        self.vault = tempfile.mkdtemp(prefix="forge-vault-")
        os.makedirs(os.path.join(self.vault, self.p))
        self.note = os.path.join(self.vault, self.p, self.t + "-x.md")
        with open(self.note, "w") as f:
            f.write("---\ntype: task\n---\n")
        ledger.event("verify", "verifier", "pass", "x", project=self.p, task=self.t)
        common.write_atomic(render.meta_path(self.p, self.t), json.dumps({"lessons_run": self.run}))
        self.calls = []
        def sh(cmd, **kw):
            self.calls.append(cmd)
            if self.during:
                self.during()
            return 0, self.HAIKU, ""
        self.during = None
        self.render = mock.MagicMock()
        for target in (mock.patch.object(common, "vault_forge", return_value=self.vault),
                       mock.patch.object(common, "load_cfg", return_value=CFG),
                       mock.patch.object(common, "sh", side_effect=sh),
                       mock.patch.object(common, "tier1_env", return_value={}),  # never read the real secrets file
                       mock.patch.object(render, "render", self.render)):
            target.start()
            self.addCleanup(target.stop)

    def files(self):
        return sorted(os.listdir(os.path.dirname(ledger.path(self.p, self.t))))

    def remove_task(self):
        for f in self.files():
            if f.startswith(self.t + "."):
                os.unlink(os.path.join(os.path.dirname(ledger.path(self.p, self.t)), f))
        os.unlink(self.note)

    def test_current_run_writes_lessons_and_logs_tokens(self):
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), ["- a lesson", "- another"])
        self.assertTrue(os.path.exists(render.lessons_path(self.p, self.t)))
        self.assertEqual([r["role"] for r in ledger.read(self.p, self.t) if r.get("kind") == "call"], ["lessons:haiku"])
        self.render.assert_called_once()

    def test_task_removed_during_the_call_recreates_nothing(self):
        self.during = self.remove_task
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), [])
        self.assertEqual([f for f in self.files() if f.startswith(self.t + ".")], [])
        self.assertFalse(os.path.exists(self.note))
        self.render.assert_not_called()

    def test_superseded_run_writes_nothing(self):
        self.during = lambda: common.write_atomic(render.meta_path(self.p, self.t), json.dumps({"lessons_run": None}))
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), [])
        self.assertFalse(os.path.exists(render.lessons_path(self.p, self.t)))
        self.assertEqual([r for r in ledger.read(self.p, self.t) if r.get("kind") == "call"], [])
        self.render.assert_not_called()

    def test_missing_note_or_run_skips_the_model_call(self):
        self.assertEqual(render.draft_lessons(self.p, self.t, run=None), [])
        os.unlink(self.note)
        self.assertEqual(render.draft_lessons(self.p, self.t, run=self.run), [])
        self.assertEqual(self.calls, [])
        self.render.assert_not_called()


class CommitConfig(unittest.TestCase):
    def test_never_bundles_uncommitted_user_edits(self):
        from unittest import mock
        d = tempfile.mkdtemp(prefix="forge-cfg-")
        g = lambda *a: subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True)
        g("init", "-q")
        p = os.path.join(d, "config.toml")
        with open(p, "w") as f:
            f.write("a = 1\n")
        g("add", "."); g("commit", "-qm", "seed")
        with mock.patch.object(common, "CFG_DIR", d), mock.patch.object(common, "git_identity", return_value=("t", "t@t")):
            with open(p, "w") as f:
                f.write("a = 1\nmine = 2\n")  # user's uncommitted edit
            before = open(p).read()
            with open(p, "w") as f:
                f.write(before + "forge = 3\n")
            self.assertFalse(common.commit_config("forge edit", before=before))
            self.assertEqual(g("rev-list", "--count", "HEAD").stdout.strip(), "1")
            g("commit", "-qam", "user commits everything")
            before = open(p).read()
            with open(p, "w") as f:
                f.write(before + "forge2 = 4\n")
            self.assertTrue(common.commit_config("forge edit 2", before=before))
            self.assertEqual(g("log", "-1", "--format=%s").stdout.strip(), "forge edit 2")


class NotePath(unittest.TestCase):
    def test_finds_task_notes_in_a_tasks_folder(self):
        vault = tempfile.mkdtemp(prefix="forge-vault-")
        os.makedirs(os.path.join(vault, "Forge", "p", "tasks"))
        os.makedirs(os.path.join(vault, "Forge", "p", "escalations"))
        note = os.path.join(vault, "Forge", "p", "tasks", "C-00-boot.md")
        for path in (note, os.path.join(vault, "Forge", "p", "escalations", "C-00.md")):
            open(path, "w").close()
        self.assertEqual(render.note_path({"vault": {"path": vault}}, "p", "C-00"), note)


class CliFailOpen(unittest.TestCase):
    def test_telemetry_exits_zero_with_broken_config(self):
        env = dict(os.environ, FORGE_CONFIG=os.path.join(TMP, "missing.toml"))
        for args in (["log", "--phase", "build", "--role", "builder:tier1", "--route", "cli:claude"], ["render"], ["end"]):
            r = subprocess.run([sys.executable, os.path.join(BIN, "telemetry"), *args], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, (args, r.stderr))

    def test_end_clears_current_task_even_when_ledger_is_read_only(self):
        state = os.path.join(TMP, "ro-state")
        env = dict(os.environ, FORGE_STATE_DIR=state)
        tele = lambda *a: subprocess.run([sys.executable, os.path.join(BIN, "telemetry"), *a], capture_output=True, text=True, env=env, timeout=30)
        tele("start", "--project", "ro", "--task", "T-1")
        usage = os.path.join(state, "usage", "ro")
        os.makedirs(usage, exist_ok=True)
        os.chmod(usage, 0o500)
        try:
            self.assertEqual(tele("end", "--project", "ro", "--task", "T-1").returncode, 0)
            self.assertFalse(os.path.exists(os.path.join(state, "current.json")))
        finally:
            os.chmod(usage, 0o700)


if __name__ == "__main__":
    unittest.main()
