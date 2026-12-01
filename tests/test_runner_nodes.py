"""The runner's slice 2 nodes: Doc, Brief, Ralph, Verify with tools, PR, CI, Gate (G3) and Merge, the hard stops that end in
AwaitingGate, and the baseline rule. Every external program (claude, gh, bin/build, bin/ralph, ci-gate, watch-pr, skills) is a fake."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_runner as tr  # noqa: E402
from test_runner import TMP, fake, git  # noqa: E402
from forgelib import common, orchestration, runner, vault  # noqa: E402

os.environ["FORGE_CI_RETRY_PAUSE"] = "0"
N = [0]
SECRET = "ghp_" + "b" * 36
NOTE_BODY = f"# thing\n\nACCEPT-CRITERIA-TEXT: it adds two numbers.\n\nA stray token {SECRET} someone pasted.\n"
BLAST = "Two-way door. Only this repo is affected. Safe because the tests pass."


def setUpModule():
    os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")


def remote_repo():
    root = tempfile.mkdtemp(dir=TMP)
    bare, wt = os.path.join(root, "origin.git"), os.path.join(root, "wt")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
    subprocess.run(["git", "clone", "-q", bare, wt], check=True, capture_output=True)
    open(os.path.join(wt, "README.md"), "w").write("# t\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "init")
    git(wt, "push", "-q", "-u", "origin", "HEAD:main")
    git(wt, "checkout", "-q", "-b", "task")
    git(wt, "push", "-q", "-u", "origin", "task")
    return wt, bare


def full_orch(**top):
    doc = orchestration.merge([json.load(open(orchestration.default_path()))])[0]
    doc.update(top)
    return doc


def vault_note(task):
    root = tempfile.mkdtemp(dir=TMP)
    os.makedirs(os.path.join(root, "Forge", "rt", "tasks"))
    note = os.path.join(root, "Forge", "rt", "tasks", f"{task}-thing.md")
    open(note, "w").write(f"---\ntype: task\nid: {task}\nstatus: todo\nstage: 3\ntier: 2\n---\n{NOTE_BODY}")
    return {"vault": {"path": root, "forge_dir": "Forge"}}, note


def tools(d):
    """All the fakes. Behaviour switches are files in `d` that a test writes before the run."""
    py = sys.executable
    build = fake(d, "bld.py", f"""
        D = {d!r}
        a = sys.argv[1:]
        wt, phase, tier = a[a.index("--worktree") + 1], a[a.index("--phase") + 1], a[a.index("--tier") + 1]
        open(D + "/build.argv", "a").write(json.dumps(a) + "\\n")
        n = len(open(D + "/build.argv").read().splitlines())
        print("builder_family: fakefam", file=sys.stderr)
        if os.path.exists(D + "/build.standup"):
            print("standup: " + open(D + "/build.standup").read().strip(), file=sys.stderr)
        exits = open(D + "/build.exits").read().split() if os.path.exists(D + "/build.exits") else []
        code = int(exits[min(n - 1, len(exits) - 1)]) if exits else 0
        if os.path.exists(D + "/build.request"):
            print("HARD: change request from the builder: " + open(D + "/build.request").read().strip(), file=sys.stderr)
            sys.exit(78)
        if code:
            sys.exit(code)
        if os.path.exists(D + "/build.budget"):
            print("BUDGET STOP (the same error 2 times): proof/x needs your decision. Nothing more will run on it.", file=sys.stderr)
            sys.exit(1)
        if phase == "fix" and os.path.exists(D + "/build.refuse.fix"):
            print("FAIL: fix-round cap: proof/x (production) has used 3 fix rounds (cap 3). Rebuild nothing.", file=sys.stderr)
            sys.exit(1)
        if os.path.exists(D + "/build.pycache"):
            os.makedirs(wt + "/__pycache__", exist_ok=True)
            open(wt + "/__pycache__/x.cpython-314.pyc", "w").write("x")
        if os.path.exists(D + "/build.noop") or (os.path.exists(D + "/build.noop.after") and n > 1):
            sys.exit(0)
        open(wt + "/DONE", "w").write("x")
        open(wt + "/work-%d.txt" % n, "w").write("w")
        if os.path.exists(D + "/build.extra"):
            for path, text in json.load(open(D + "/build.extra")).items():
                os.makedirs(os.path.dirname(os.path.join(wt, path)) or wt, exist_ok=True)
                open(os.path.join(wt, path), "w").write(text)
        subprocess.run(["git", "-C", wt, "add", "-A"], check=True)
        subprocess.run(["git", "-C", wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "work %d" % n], check=True)
    """)
    review = fake(d, "rev.py", f"""
        a = sys.argv[1:]
        out = a[a.index("--out") + 1]
        os.makedirs(out, exist_ok=True)
        if os.path.exists({d!r} + "/review.touch"):
            open(open({d!r} + "/review.touch").read().strip(), "w").write("x")
        json.dump({{"findings": [], "deferred": [], "prior": [], "fix_required": False}}, open(out + "/findings.json", "w"))
        print("fix_required: false (blockers 0)")
    """)
    claude = fake(d, "cl.py", f"""
        D = {d!r}
        p = sys.stdin.read()
        kind = ("doc" if p.startswith("WRITE_TASK_DOC") else "blast" if p.startswith("BLAST_RADIUS") else
                "verify" if p.startswith("VERIFY") else "irrev" if p.startswith("IRREVERSIBLE") else "other")
        open(D + "/claude." + kind + ".argv", "a").write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
        n = len(open(D + "/claude." + kind + ".argv").read().splitlines())
        open(D + "/claude.%s.stdin.%d" % (kind, n), "w").write(p)
        if os.path.exists(D + "/fail." + kind):
            sys.exit(1)
        f = D + "/reply." + kind
        lines = open(f).read().split("\\n---\\n") if os.path.exists(f) else None
        text = lines[min(n - 1, len(lines) - 1)] if lines else {{
            "doc": "# Task doc\\nA plain document.\\n", "blast": {BLAST!r}, "verify": "ran it\\nVERDICT: PASS",
            "irrev": "irreversible: false\\nfine", "other": "?"}}[kind]
        print(json.dumps({{"result": text}}))
    """)
    gh = fake(d, "gh.py", f"""
        D = {d!r}
        a = sys.argv[1:]
        open(D + "/gh.calls", "a").write(json.dumps(a) + "\\n")
        if a[:2] == ["pr", "create"]:
            open(D + "/pr.body", "w").write(open(a[a.index("--body-file") + 1]).read())
            print("https://github.com/o/r/pull/7")
        if a[:2] == ["pr", "merge"] and os.path.exists(D + "/gh.merge.fail"):
            sys.exit(1)
    """)
    ci = fake(d, "ci.py", f"""
        D = {d!r}
        open(D + "/ci.calls", "a").write(json.dumps(sys.argv[1:]) + "\\n")
        n = len(open(D + "/ci.calls").read().splitlines())
        codes = open(D + "/ci.exits").read().split() if os.path.exists(D + "/ci.exits") else []
        if os.path.exists(D + "/ci.moves.head"):
            wt = open(D + "/ci.moves.head").read().strip()
            open(wt + "/late.txt", "w").write("x")
            subprocess.run(["git", "-C", wt, "add", "-A"], check=True)
            subprocess.run(["git", "-C", wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "late"], check=True)
        sys.exit(int(codes[min(n - 1, len(codes) - 1)]) if codes else 0)
    """)
    watch = fake(d, "wp.py", f"""
        open({d!r} + "/watch.calls", "a").write(json.dumps(sys.argv[1:]) + "\\n")
    """)
    ralph = fake(d, "rl.py", f"""
        D = {d!r}
        a = sys.argv[1:]
        wt = a[a.index("--worktree") + 1]
        open(D + "/ralph.calls", "a").write(json.dumps(a) + "\\n")
        code = int(open(D + "/ralph.exit").read()) if os.path.exists(D + "/ralph.exit") else 0
        if os.path.exists(D + "/ralph.request"):
            print("HARD: change request from the builder: " + open(D + "/ralph.request").read().strip(), file=sys.stderr)
        if code:
            sys.exit(code)
        open(wt + "/DONE", "w").write("x")
        os.makedirs(wt + "/.forge-ralph", exist_ok=True)
        open(wt + "/.forge-ralph/learnings.md", "w").write("- learned the thing the hard way\\n")
        open(wt + "/ralph.txt", "w").write("r")
        subprocess.run(["git", "-C", wt, "add", "ralph.txt"], check=True)
        subprocess.run(["git", "-C", wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "ralph"], check=True)
    """)
    skills = fake(d, "sk.py", "print('SKILLBRIEF-TEXT')\n")
    return runner.Tools(build=[py, build], review=[py, review], claude=[py, claude], gh=[py, gh], ci_gate=[py, ci],
                        watch_pr=[py, watch], ralph=[py, ralph], skills=[py, skills])


def common_iso():
    from forgelib import common
    return common.iso()


def put(d, name, text):
    with open(os.path.join(d, name), "w") as f:
        f.write(text)


def lines(d, name):
    p = os.path.join(d, name)
    return [json.loads(x) for x in open(p).read().splitlines()] if os.path.exists(p) else []


class Case(unittest.TestCase):
    def setUp(self):
        N[0] += 1
        self.task = f"P-{N[0]}"
        self.d = tempfile.mkdtemp(dir=TMP)
        self.wt, self.bare = remote_repo()
        self.cfg, self.note = vault_note(self.task)
        self.tools = tools(self.d)
        # the Doc node's gates.refusal probe loads the config itself, and the G1 gate fails closed (forgelib/gates.py):
        # point it at this test's vault, as a real run's config would
        cfg_file = os.path.join(self.d, "config.toml")
        with open(cfg_file, "w") as f:
            f.write(f'[vault]\npath = "{self.cfg["vault"]["path"]}"\nforge_dir = "Forge"\n')
        patcher = mock.patch.object(common, "CFG", cfg_file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, check=tr.GREEN, tier=2, doc=None, cfg=True, **kw):
        self.st = runner.new_state(worktree=self.wt, task=self.task, project="rt", brief="", check=check, tier=tier, verify_model="opus",
                                   orch=doc or full_orch(), **kw)
        self.rd = runner.run_dir("rt", self.task)
        self.rn = runner.Runner(self.st, self.rd, self.tools, cfg=self.cfg if cfg else None)
        self.rn.save()
        return self.rn

    def run_(self, **kw):
        rn = self.start(**kw)
        rn.run()
        return rn

    def ids(self):
        return [h[0] for h in self.st.history]

    def fm(self):
        return vault.read_note(self.note)[0]

    def gate_file(self, node):
        return os.path.join(os.environ["FORGE_STATE_DIR"], "gates", "rt", f"{self.task}-{node}.json")

    def decide(self, decision):
        runner.decide(self.rd, decision)
        self.rn = runner.Runner(runner.load_state(self.rd), self.rd, self.tools, cfg=self.cfg)
        self.st = self.rn.st
        self.rn.run()
        return self.rn

    def git_wt(self, *a):
        return git(self.wt, *a)

    def in_bare(self, *a):
        return subprocess.run(["git", "--git-dir", self.bare, *a], capture_output=True, text=True)


class FullPipeline(Case):
    def test_happy_path_goes_through_pr_ci_g3_and_merge(self):
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertEqual(self.ids(), ["preflight", "doc", "brief", "build", "check", "review", "verify", "pr", "ci", "g3", "merge"])
        sha = self.git_wt("rev-parse", "HEAD")
        gh = lines(self.d, "gh.calls")
        self.assertEqual(gh[0][:2], ["pr", "create"])
        self.assertEqual(gh[-1], ["pr", "merge", "7", "--squash", "--match-head-commit", sha, "--delete-branch"])
        ci = lines(self.d, "ci.calls")
        self.assertEqual(ci[-1], ["o/r", sha])
        self.assertEqual(lines(self.d, "watch.calls")[0], ["--owner", "o", "--repo", "r", "--pr", "7"])
        body = open(os.path.join(self.d, "pr.body")).read()
        self.assertIn(f"Task: {self.task}", body)
        self.assertIn("## Merge danger", body)
        self.assertIn(BLAST, body)
        fm = self.fm()
        self.assertEqual((fm["status"], fm["pr"]), ("done", "https://github.com/o/r/pull/7"))
        self.assertRegex(str(fm["updated"]), r"^\d{4}-\d\d-\d\d$")

    def test_a_pr_is_never_a_draft(self):
        self.run_()
        self.assertNotIn("--draft", lines(self.d, "gh.calls")[0])

    def test_no_node_span_or_trace_carries_content(self):
        self.run_()
        blob = open(os.path.join(self.rd, "trace.jsonl")).read()
        events = open(os.path.join(os.environ["FORGE_STATE_DIR"], "events", "rt", self.task + ".jsonl")).read()
        for text in (blob, events):
            for needle in ("ACCEPT-CRITERIA-TEXT", SECRET, BLAST, "SKILLBRIEF-TEXT", self.wt):
                self.assertNotIn(needle, text)


class Telemetry(Case):
    def fake_telemetry(self):
        script = fake(self.d, "tele.py", f"""
            open({self.d!r} + "/tele.calls", "a").write(json.dumps(sys.argv[1:]) + "\\n")
        """)
        self.tools.telemetry = [sys.executable, script]

    def test_start_once_review_phase_each_round_and_end_at_the_merge(self):
        self.fake_telemetry()
        put(self.d, "reply.verify", "VERDICT: FAIL\n---\nVERDICT: PASS")
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        calls = [c[:1] + [c[c.index("--phase") + 1]] if "--phase" in c else c[:1] for c in lines(self.d, "tele.calls")]
        self.assertEqual(calls.count(["start"]), 1)
        self.assertEqual(calls.count(["phase", "review"]), 2)  # the review ran twice: before and after the verifier's fix round
        self.assertEqual(calls[-1], ["end"])
        first = lines(self.d, "tele.calls")[0]
        self.assertEqual(first[first.index("--project") + 1], "rt")

    def test_a_resumed_run_does_not_start_telemetry_again(self):
        self.fake_telemetry()
        self.run_()
        again = runner.Runner(runner.load_state(self.rd), self.rd, self.tools, cfg=self.cfg)
        self.assertTrue(again.st.telemetry_started)

    def test_no_telemetry_tool_means_no_calls(self):
        self.run_()
        self.assertEqual(lines(self.d, "tele.calls"), [])


class DocAndBrief(Case):
    def test_the_doc_is_written_by_opus_committed_alone_and_pushed(self):
        self.run_()
        calls = lines(self.d, "claude.doc.argv")
        self.assertEqual(len(calls), 1)
        self.assertIn("opus", calls[0]["argv"])
        self.assertEqual(calls[0]["argv"][calls[0]["argv"].index("--tools") + 1], "")
        doc = f"docs/forge/{self.task}.md"
        self.assertEqual(self.in_bare("cat-file", "-e", f"task:{doc}").returncode, 0)
        first = self.git_wt("log", "--format=%s", "--reverse", "main..task").splitlines()[0]
        self.assertEqual(first, f"docs: {self.task} architecture and process")
        sha = self.git_wt("log", "--format=%H", "--reverse", "main..task").splitlines()[0]
        self.assertEqual(self.git_wt("show", "--name-only", "--format=", sha).split(), [doc])

    def test_the_doc_prompt_has_the_template_and_the_note_redacted(self):
        self.run_()
        p = open(os.path.join(self.d, "claude.doc.stdin.1")).read()
        self.assertTrue(p.startswith("WRITE_TASK_DOC"))
        self.assertIn("## Architecture", p)
        self.assertIn("ACCEPT-CRITERIA-TEXT", p)
        self.assertNotIn(SECRET, p)

    def test_the_doc_is_skipped_when_it_is_already_upstream(self):
        os.makedirs(os.path.join(self.wt, "docs", "forge"))
        open(os.path.join(self.wt, "docs", "forge", f"{self.task}.md"), "w").write("# already\n")
        self.git_wt("add", "-A")
        self.git_wt("commit", "-q", "-m", "docs: earlier")
        self.git_wt("push", "-q")
        self.run_()
        self.assertEqual(lines(self.d, "claude.doc.argv"), [])
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)

    def test_a_doc_that_contains_a_secret_stops_and_is_not_committed(self):
        put(self.d, "reply.doc", f"# doc\nkey {SECRET}\n")
        self.run_()
        self.assertEqual(self.st.stage, "Stopped")
        self.assertIn("secret", self.st.stop_reason)
        self.assertNotEqual(self.in_bare("cat-file", "-e", f"task:docs/forge/{self.task}.md").returncode, 0)
        self.assertEqual(self.git_wt("status", "--porcelain", "--", "docs"), "")  # never even written to the worktree
        self.assertEqual(lines(self.d, "build.argv"), [])

    def test_a_failed_doc_call_stops_before_any_builder_spend(self):
        put(self.d, "fail.doc", "1")
        self.run_()
        self.assertEqual(self.st.stage, "Stopped")
        self.assertIn("Task doc", self.st.stop_reason)
        self.assertEqual(lines(self.d, "build.argv"), [])

    def test_the_brief_is_built_by_code_from_the_note_and_the_fixed_rules(self):
        self.run_()
        self.assertEqual(self.st.brief, os.path.join(self.rd, "brief.md"))
        text = open(self.st.brief).read()
        self.assertIn("ACCEPT-CRITERIA-TEXT", text)
        self.assertNotIn(SECRET, text)
        self.assertIn("Never launch another agent CLI", text)
        self.assertIn("Done = acceptance criteria met", text)
        self.assertIn("red before green", text)
        self.assertEqual(lines(self.d, "claude.other.argv"), [])  # no model wrote it


class Builders(Case):
    def test_tier_4_runs_ralph_not_build_and_copies_the_learnings_into_the_note(self):
        self.run_(tier=4)
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertIn("ralph", self.ids())
        self.assertNotIn("build", self.ids())
        self.assertEqual(lines(self.d, "build.argv"), [])
        text = open(self.note).read()
        self.assertEqual(text.count("## Tier 4 learnings"), 1)
        self.assertIn("learned the thing the hard way", text)

    def test_ralph_infrastructure_failure_falls_through_to_the_takeover_tier(self):
        put(self.d, "ralph.exit", "75")
        self.run_(tier=4)
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        argv = lines(self.d, "build.argv")
        self.assertEqual(len(argv), 1)
        self.assertEqual(argv[0][argv[0].index("--tier") + 1], "2")

    def test_exit_76_once_retries_with_the_retry_turns(self):
        put(self.d, "build.exits", "76 0")
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        argv = lines(self.d, "build.argv")
        self.assertEqual(len(argv), 2)
        self.assertNotIn("160", argv[0])
        self.assertEqual(argv[1][argv[1].index("--max-turns") + 1], "160")

    def test_a_second_76_is_a_hard_stop_at_a_gate_not_ready(self):
        put(self.d, "build.exits", "76 76")
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertIn("Task too large", self.st.gate["summary"])
        self.assertTrue(os.path.exists(self.gate_file("build")))
        fm = self.fm()
        self.assertEqual(fm["status"], "blocked")
        self.assertTrue(fm["blocked_reason"].startswith("HARD: "))
        self.assertEqual(lines(self.d, "gh.calls"), [])

    def test_build_is_given_the_brief_the_runner_made(self):
        self.run_()
        argv = lines(self.d, "build.argv")[0]
        self.assertEqual(argv[argv.index("--prompt-file") + 1], os.path.join(self.rd, "brief.md"))


class Verify(Case):
    def test_the_verifier_has_read_and_shell_tools_in_the_worktree_and_no_agent_clis(self):
        self.run_()
        c = lines(self.d, "claude.verify.argv")[0]
        a = c["argv"]
        self.assertEqual(os.path.realpath(c["cwd"]), os.path.realpath(self.wt))
        self.assertEqual(a[a.index("--model") + 1], "opus")
        self.assertEqual(a[a.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(a[a.index("--tools") + 1], "Read,Glob,Grep,Bash")
        allowed = a[a.index("--allowedTools") + 1:a.index("--disallowedTools")]
        denied = a[a.index("--disallowedTools") + 1:]
        self.assertIn("Read", allowed)
        self.assertNotIn("Edit", allowed)
        self.assertNotIn("Write", allowed)
        for rule in ("Bash(claude:*)", "Bash(*/claude)", "Bash(opencode:*)", "Bash(codex:*)", "Bash(uv run claude:*)", "Bash(gh:*)", "Bash(git push:*)", "Read(**/.env)"):
            self.assertIn(rule, denied)
        self.assertNotIn("Bash(bash:*)", allowed)

    def test_a_missing_linter_is_a_note_in_the_prompt_and_the_read_only_linters_are_allowed(self):
        self.run_()
        p = open(os.path.join(self.d, "claude.verify.stdin.1")).read()
        self.assertIn("never a FAIL", p)
        self.assertIn("own Bash call", p)
        a = lines(self.d, "claude.verify.argv")[0]["argv"]
        allowed = a[a.index("--allowedTools") + 1:a.index("--disallowedTools")]
        for rule in ("Bash(ruff:*)", "Bash(mypy:*)", "Bash(git rev-parse:*)"):
            self.assertIn(rule, allowed)

    def test_the_prompt_has_the_brief_the_check_result_and_the_skills_but_no_diff(self):
        self.run_()
        p = open(os.path.join(self.d, "claude.verify.stdin.1")).read()
        self.assertTrue(p.startswith("VERIFY"))
        self.assertIn("ACCEPT-CRITERIA-TEXT", p)
        self.assertIn("SKILLBRIEF-TEXT", p)
        self.assertIn("VERDICT:", p)
        self.assertNotIn(SECRET, p)
        self.assertNotIn("diff --git", p)

    def test_pass_notes_is_recorded_and_the_pipeline_goes_on(self):
        put(self.d, "reply.verify", "all fine\nVERDICT: PASS_NOTES")
        self.run_()
        self.assertEqual(self.st.verify_verdict, "PASS+NOTES")
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)

    def test_an_unparseable_reply_counts_as_fail_and_goes_to_fix(self):
        put(self.d, "reply.verify", "I looked around.\n---\nVERDICT: PASS")
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertEqual(self.st.fix_round, 1)
        self.assertEqual(lines(self.d, "build.argv")[1][lines(self.d, "build.argv")[1].index("--phase") + 1], "fix")

    def test_a_red_check_fails_the_verdict_without_asking_opus(self):
        # green at the Check node; the fake review leaves a MARK file, so the verifier's own run of the check is red
        put(self.d, "review.touch", os.path.join(self.wt, "MARK"))
        self.run_(check="test -f DONE && ! test -f MARK", max_fix=1)
        self.assertEqual(lines(self.d, "claude.verify.argv"), [])
        self.assertGreaterEqual(self.st.fix_round, 1)
        self.assertEqual(self.st.verify_verdict, "FAIL")

    def test_verifier_fail_at_the_cap_waits_at_a_gate_and_never_reaches_ready(self):
        put(self.d, "reply.verify", "VERDICT: FAIL")
        self.run_(max_fix=1)
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertEqual(self.st.gate["node"], "verify")
        with open(self.gate_file("verify")) as f:
            g = json.load(f)
        self.assertEqual((g["gate"], g["task"], g["node"], g["options"]), ("hard_stop", self.task, "verify", ["approve", "reject"]))
        self.assertEqual(lines(self.d, "gh.calls"), [])
        self.assertEqual(self.fm()["status"], "blocked")

    def test_approving_a_hard_stop_retries_that_node_with_the_rounds_reset(self):
        put(self.d, "reply.verify", "VERDICT: FAIL\n---\nVERDICT: FAIL\n---\nVERDICT: PASS")
        self.run_(max_fix=1)
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.decide("approve")
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertEqual(self.fm()["status"], "done")

    def test_rejecting_a_gate_stops_the_task(self):
        put(self.d, "reply.verify", "VERDICT: FAIL")
        self.run_(max_fix=1)
        self.decide("reject")
        self.assertEqual(self.st.stage, "Stopped")
        self.assertIn("rejected at gate", self.st.stop_reason)
        self.assertEqual(lines(self.d, "gh.calls"), [])

class PrAndCi(Case):
    def test_a_failed_blast_radius_call_leaves_a_not_assessed_line_and_the_pipeline_continues(self):
        put(self.d, "fail.blast", "1")
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertIn("blast radius: not assessed", open(os.path.join(self.d, "pr.body")).read())

    def test_blast_radius_off_asks_nobody(self):
        doc = full_orch()
        next(n for n in doc["nodes"] if n["id"] == "pr")["blast_radius"] = "off"
        self.run_(doc=doc)
        self.assertEqual(lines(self.d, "claude.blast.argv"), [])
        self.assertIn("blast radius: not assessed", open(os.path.join(self.d, "pr.body")).read())

    def test_the_blast_radius_prompt_is_redacted_and_has_no_tools(self):
        self.run_()
        c = lines(self.d, "claude.blast.argv")[0]["argv"]
        self.assertEqual(c[c.index("--tools") + 1], "")
        self.assertNotIn(SECRET, open(os.path.join(self.d, "claude.blast.stdin.1")).read())

    def test_ci_failing_after_the_cap_is_a_hard_stop_and_nothing_merges(self):
        put(self.d, "ci.exits", "1")
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertEqual(self.st.gate["node"], "ci")
        self.assertEqual(len(lines(self.d, "ci.calls")), 3)
        self.assertNotIn(["pr", "merge"], [c[:2] for c in lines(self.d, "gh.calls")])

    def test_ci_that_goes_green_on_a_retry_continues(self):
        put(self.d, "ci.exits", "1 0")
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)

    def test_approving_the_ci_stop_gives_a_fresh_set_of_tries(self):
        put(self.d, "ci.exits", "1 1 1 0")
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.decide("approve")
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)

    def test_merge_refuses_a_head_that_moved_since_verification(self):
        put(self.d, "ci.moves.head", self.wt)
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertIn("head moved", self.st.gate["summary"])
        self.assertNotIn(["pr", "merge"], [c[:2] for c in lines(self.d, "gh.calls")])

    def test_a_merge_that_gh_refuses_is_a_hard_stop(self):
        put(self.d, "gh.merge.fail", "1")
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertEqual(self.st.gate["node"], "merge")


class G3(Case):
    def test_drop_table_legacy_jobs_stops_at_the_gate_and_never_asks_opus(self):
        put(self.d, "build.extra", json.dumps({"db/cleanup.sql": "DROP TABLE legacy_jobs;\n"}))
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertEqual(self.st.gate["gate"], "G3")
        self.assertEqual(self.st.gate["node"], "g3")
        self.assertIn("db/cleanup.sql", self.st.gate["summary"])
        self.assertNotIn("legacy_jobs", json.dumps(self.st.gate))
        self.assertEqual(lines(self.d, "claude.irrev.argv"), [])
        self.assertNotIn(["pr", "merge"], [c[:2] for c in lines(self.d, "gh.calls")])
        self.assertEqual(self.fm()["status"], "blocked")

    def test_approving_g3_merges_and_rejecting_stops(self):
        put(self.d, "build.extra", json.dumps({"db/cleanup.sql": "DROP TABLE legacy_jobs;\n"}))
        self.run_()
        self.decide("approve")
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertEqual(lines(self.d, "gh.calls")[-1][:2], ["pr", "merge"])

    def test_rejecting_g3_stops_and_nothing_merges(self):
        put(self.d, "build.extra", json.dumps({"db/cleanup.sql": "DROP TABLE legacy_jobs;\n"}))
        self.run_()
        self.decide("reject")
        self.assertEqual(self.st.stage, "Stopped")
        self.assertNotIn(["pr", "merge"], [c[:2] for c in lines(self.d, "gh.calls")])

    def test_an_unclear_migration_goes_to_opus_with_only_its_hunks(self):
        put(self.d, "build.extra", json.dumps({"app/migrations/0010_auto.py": "migrations.AlterField(model_name='user', name='email', field=None)\n"}))
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        p = open(os.path.join(self.d, "claude.irrev.stdin.1")).read()
        self.assertTrue(p.startswith("IRREVERSIBLE"))
        self.assertIn("AlterField", p)
        self.assertNotIn("work-1.txt", p)
        a = lines(self.d, "claude.irrev.argv")[0]["argv"]
        self.assertEqual(a[a.index("--tools") + 1], "")

    def test_opus_saying_true_or_something_unparseable_waits_for_the_user(self):
        put(self.d, "build.extra", json.dumps({"app/migrations/0010_auto.py": "migrations.AlterField(model_name='user', name='email', field=None)\n"}))
        for reply in ("irreversible: true\ndrops data", "no idea"):
            put(self.d, "reply.irrev", reply)
            for f in ("claude.irrev.argv",):
                if os.path.exists(os.path.join(self.d, f)):
                    os.remove(os.path.join(self.d, f))
            N[0] += 1
            self.task = f"P-{N[0]}"
            self.wt, self.bare = remote_repo()
            self.cfg, self.note = vault_note(self.task)
            self.run_()
            self.assertEqual(self.st.stage, "AwaitingGate", reply)


class Baseline(Case):
    BASE_AND_HEAD_RED = "echo 'FAILED tests/t.py::test_old'; exit 1"
    HEAD_ADDS_ONE = "echo 'FAILED tests/t.py::test_old'; if [ -f DONE ]; then echo 'FAILED tests/t.py::test_new'; fi; exit 1"

    def accept(self, *ids):
        self.cfg["projects"] = {"rt": {"baseline_failures": list(ids)}}

    def test_a_failure_the_project_accepted_that_also_fails_on_the_base_is_reported_not_counted(self):
        self.accept("tests/t.py::test_old")
        self.run_(check=self.BASE_AND_HEAD_RED)
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertEqual(self.st.fix_round, 0)
        self.assertTrue(self.st.baseline_failed)
        self.assertIn("tests/t.py::test_old", open(self.note).read())

    def test_a_failure_nobody_accepted_is_the_tasks_even_when_the_base_fails_it_too(self):
        # a test that fails on main because the Task's module does not exist yet is a legitimate red, not a baseline failure
        self.run_(check=self.BASE_AND_HEAD_RED, max_fix=1)
        self.assertEqual(self.st.stage, "AwaitingGate")  # G-07 F01: an exhausted fix cap waits for the user
        self.assertIn("tests still failing", self.st.gate["summary"])
        self.assertFalse(self.st.baseline_failed)
        self.assertEqual(self.st.fix_round, 1)

    def test_a_new_failure_on_top_of_the_baseline_is_the_tasks(self):
        self.accept("tests/t.py::test_old")
        self.run_(check=self.HEAD_ADDS_ONE, max_fix=1)
        self.assertEqual(self.st.stage, "AwaitingGate")  # G-07 F01
        self.assertIn("tests still failing", self.st.gate["summary"])
        self.assertFalse(self.st.baseline_failed)

    def test_an_accepted_failure_in_a_file_the_task_touched_is_the_tasks(self):
        self.accept("tests/t.py::test_old")
        put(self.d, "build.extra", json.dumps({"tests/t.py": "# the Task edited this test file\n"}))
        self.run_(check=self.BASE_AND_HEAD_RED, max_fix=1)
        self.assertEqual(self.st.stage, "AwaitingGate")  # G-07 F01
        self.assertFalse(self.st.baseline_failed)

    def test_the_base_is_only_run_when_the_project_accepted_something(self):
        self.run_(check=self.BASE_AND_HEAD_RED, max_fix=1)
        self.assertIsNone(self.st.baseline_ids)


class FixCap(Case):
    def spend(self, n):
        from forgelib import ledger
        for i in range(1, n + 1):
            ledger._append("rt", self.task, {"kind": "call", "project": "rt", "task": self.task, "phase": "fix", "group": "builder", "role": "builder:tier1",
                                              "attempt": i, "outcome": "pass", "ts": common_iso()})

    def test_verify_fail_with_the_cap_already_spent_goes_to_a_gate_and_never_tries_a_fix(self):
        self.spend(3)  # a restarted run has fix_round 0 but the ledger remembers
        put(self.d, "reply.verify", "VERDICT: FAIL")
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertEqual((self.st.gate["gate"], self.st.gate["node"]), ("hard_stop", "verify"))
        self.assertIn("fix-round cap", self.st.gate["summary"])
        phases = [a[a.index("--phase") + 1] for a in lines(self.d, "build.argv")]
        self.assertEqual(phases, ["build"])
        self.assertEqual(self.fm()["status"], "blocked")

    def test_a_review_that_wants_a_fix_with_the_cap_spent_goes_on_to_the_verifier(self):
        self.spend(3)
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)
        self.assertEqual([a[a.index("--phase") + 1] for a in lines(self.d, "build.argv")], ["build"])

    def test_a_fix_that_bin_build_refuses_is_a_gate_not_a_stop_and_approving_it_goes_to_verify(self):
        put(self.d, "reply.verify", "VERDICT: FAIL\n---\nVERDICT: PASS")
        put(self.d, "build.refuse.fix", "1")
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertEqual((self.st.gate["node"], self.st.gate["on_approve"]), ("fix", "verify"))
        os.remove(os.path.join(self.d, "build.refuse.fix"))
        self.decide("approve")
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)

    def test_the_standup_line_bin_build_printed_reaches_the_lane_log(self):
        import contextlib, io
        put(self.d, "build.standup", "T-9 · stage build · 2/3 attempts · crossed 50% of attempts")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.run_()
        lines = [l for l in out.getvalue().splitlines() if "crossed 50% of attempts" in l]
        self.assertEqual(len(lines), 1, out.getvalue())
        self.assertTrue(lines[0].startswith("standup: T-9"), lines)

    def test_a_budget_stop_is_a_gate_in_an_orchestration_run_and_never_a_second_try(self):
        put(self.d, "build.budget", "1")
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertEqual(self.st.gate["gate"], "hard_stop")
        self.assertIn("BUDGET STOP", self.st.gate["summary"])
        self.assertEqual(len(lines(self.d, "build.argv")), 1)

    def test_a_budget_stop_stops_a_legacy_run(self):
        d, st, rd = tr.make()
        rn = runner.Runner(st, rd, tr.fakes(d))
        bad = fake(d, "budget.py", """
            print("builder_family: fakefam", file=sys.stderr)
            print("BUDGET STOP (3 builder attempts, each failing differently): x needs your decision.", file=sys.stderr)
            sys.exit(1)
        """)
        rn.tools.build = [sys.executable, bad]
        rn.save()
        rn.run()
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("BUDGET STOP", st.stop_reason)

    def test_legacy_runs_keep_stopping_on_a_refused_fix(self):
        d, st, rd = tr.make()
        rn = runner.Runner(st, rd, tr.fakes(d))
        bad = fake(d, "cap.py", """
            print("builder_family: fakefam", file=sys.stderr)
            print("FAIL: fix-round cap: x", file=sys.stderr)
            sys.exit(1)
        """)
        rn.tools.build = [sys.executable, bad]
        rn.save()
        rn.run()
        self.assertEqual(st.stage, "Stopped")


class ChangeRequest(Case):
    """C11: a builder that needs a change past the G2 commitment boundary holds the Task for the user: no fix round, no review."""

    def test_a_change_request_is_a_hard_stop_naming_the_request(self):
        put(self.d, "build.request", "the report needs a new column, which changes acceptance example E2")
        self.run_()
        self.assertEqual(self.st.stage, "AwaitingGate")
        self.assertEqual((self.st.gate["gate"], self.st.gate["node"]), ("hard_stop", "build"))
        self.assertIn("new column, which changes acceptance example E2", self.st.gate["summary"])
        self.assertEqual(self.fm()["status"], "blocked")
        self.assertIn("change request", self.fm()["blocked_reason"])
        self.assertEqual([a[a.index("--phase") + 1] for a in lines(self.d, "build.argv")], ["build"])
        self.assertNotIn("review", self.ids())

    def test_a_change_request_from_ralph_is_the_same_hard_stop(self):
        put(self.d, "ralph.exit", "78")
        put(self.d, "ralph.request", "split this Task in two")
        self.run_(tier=4)
        self.assertEqual(self.st.stage, "AwaitingGate", self.st.stop_reason)
        self.assertEqual((self.st.gate["gate"], self.st.gate["node"]), ("hard_stop", "ralph"))
        self.assertIn("split this Task in two", self.st.gate["summary"])
        self.assertEqual(self.fm()["status"], "blocked")
        self.assertEqual(lines(self.d, "build.argv"), [])
        self.assertNotIn("review", self.ids())

    def test_legacy_runs_stop_on_a_change_request(self):
        d, st, rd = tr.make()
        rn = runner.Runner(st, rd, tr.fakes(d))
        cr = fake(d, "cr.py", """
            print("builder_family: fakefam", file=sys.stderr)
            print("HARD: change request from the builder: drop the --sep flag", file=sys.stderr)
            sys.exit(78)
        """)
        rn.tools.build = [sys.executable, cr]
        rn.save()
        rn.run()
        self.assertEqual(st.stage, "Stopped")
        self.assertIn("drop the --sep flag", st.stop_reason)


class EmptyDiff(Case):
    def test_a_builder_that_fails_and_changes_nothing_stops_at_build_and_review_never_runs(self):
        put(self.d, "build.exits", "1")
        self.run_(check="false", max_fix=3)
        self.assertEqual(self.st.stage, "Stopped")
        self.assertEqual(self.st.stop_reason, "empty diff: the builder changed nothing")
        self.assertEqual(self.ids()[-1], "build")
        self.assertNotIn("review", self.ids())
        self.assertEqual(self.fm()["status"], "blocked")

    def test_a_builder_that_exits_zero_with_nothing_to_show_stops_too(self):
        put(self.d, "build.noop", "1")
        self.run_(check="false")
        self.assertEqual(self.st.stage, "Stopped")
        self.assertIn("empty diff", self.st.stop_reason)

    def test_review_itself_refuses_an_empty_diff(self):
        rn = self.start()
        self.st.stage = "review"
        rn.save()
        rn.run()
        self.assertEqual(self.st.stage, "Stopped")
        self.assertEqual(self.st.stop_reason, "empty diff: nothing to review")

    def test_a_fix_round_that_changes_nothing_stops(self):
        put(self.d, "reply.verify", "VERDICT: FAIL")
        put(self.d, "build.noop.after", "1")
        self.run_(max_fix=2)
        self.assertEqual(self.st.stage, "Stopped")
        self.assertEqual(self.st.stop_reason, "empty fix: the fix round changed nothing")

    def test_interpreter_droppings_are_not_changes(self):
        # a fix round whose only trace is an untracked __pycache__ (a test run left it) changed nothing
        put(self.d, "reply.verify", "VERDICT: FAIL")
        put(self.d, "build.noop.after", "1")
        put(self.d, "build.pycache", "1")
        self.run_(max_fix=2)
        self.assertEqual(self.st.stop_reason, "empty fix: the fix round changed nothing")

    def test_a_green_check_with_only_pycache_around_is_not_uncommitted_work(self):
        os.makedirs(os.path.join(self.wt, "__pycache__"), exist_ok=True)
        open(os.path.join(self.wt, "__pycache__", "x.cpython-314.pyc"), "w").write("x")
        open(os.path.join(self.wt, "DONE"), "w").write("x")
        self.git_wt("add", "DONE")
        self.git_wt("commit", "-q", "-m", "work already there")
        self.git_wt("push", "-q")
        self.run_()
        self.assertIn("skipped_green", [h[1] for h in self.st.history])
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)

    def test_a_builder_that_did_change_something_is_not_stopped(self):
        self.run_()
        self.assertEqual(self.st.stage, "Ready", self.st.stop_reason)


if __name__ == "__main__":
    unittest.main()
