"""Runner driven by the orchestration (slice 2, step 2.2): node order and config from the saved orchestration, its digest, pause at a
node boundary, kill -9 mid-node then resume, and Task-note writes through the hash guard."""
import json, os, signal, subprocess, sys, tempfile, time, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_runner as tr  # noqa: E402  (sets FORGE_STATE_DIR and puts bin/ on sys.path)
from test_runner import TMP, calls, fake, git, repo  # noqa: E402
from test_runner import fakes as legacy_fakes  # noqa: E402
from forgelib import orchestration, runner, tasknote, vault  # noqa: E402



def setUpModule():
    os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")


def fakes(d, verdicts=("PASS",), **kw):
    """The legacy fakes, with a verifier that answers the way the orchestration's Verify node expects: a VERDICT line."""
    tools = legacy_fakes(d, verdicts=verdicts, **kw)
    fake(d, "claude.py", f"""
        D = {d!r}
        SEQ = {list(verdicts)!r}
        sys.stdin.read()
        open(D + "/claude.calls", "a").write(" ".join(sys.argv[1:]) + "\\n")
        idx = len(open(D + "/claude.calls").read().splitlines()) - 1
        print(json.dumps({{"result": "checked it\\nVERDICT: " + SEQ[min(idx, len(SEQ) - 1)].replace("+", "_")}}))
    """)
    return tools


N = [0]
SMALL = ["preflight", "build", "check", "review", "fix", "verify"]


def orch(keep=SMALL, **top):
    """The global default pipeline cut down to the nodes that exist in step 2.2."""
    with open(orchestration.default_path()) as f:
        doc = json.load(f)
    doc["nodes"] = [n for n in doc["nodes"] if n["id"] in keep]
    doc.update(top)
    return doc


def vault_cfg(task):
    root = tempfile.mkdtemp(dir=TMP)
    os.makedirs(os.path.join(root, "Forge", "rt", "tasks"))
    note = os.path.join(root, "Forge", "rt", "tasks", f"{task}-thing.md")
    with open(note, "w") as f:
        f.write(f"---\ntype: task\nid: {task}\nstatus: todo\nstage: 3\ntier: 2\n---\n# {task} thing\n\nbody text\n")
    return {"vault": {"path": root, "forge_dir": "Forge"}}, note


def make2(check=tr.GREEN, doc=None, with_vault=False, **kw):
    N[0] += 1
    task = f"V-{N[0]}"
    d = tempfile.mkdtemp(dir=TMP)
    brief = os.path.join(d, "brief.md")
    with open(brief, "w") as f:
        f.write("BRIEF-SECRET-TEXT implement the thing\n")
    st = runner.new_state(worktree=repo(), task=task, project="rt", brief=brief, check=check, tier=2, verify_model="opus",
                          orch=doc if doc is not None else orch(), **kw)
    cfg, note = vault_cfg(task) if with_vault else (None, None)
    return d, st, runner.run_dir("rt", task), cfg, note


def go2(d, st, rd, cfg=None, tools=None, **fk):
    rn = runner.Runner(st, rd, tools or fakes(d, **fk), cfg=cfg)
    rn.save()
    rn.run()
    return rn


def ids(st):
    return [h[0] for h in st.history]


class Order(unittest.TestCase):
    def test_nodes_and_their_ids_come_from_the_orchestration(self):
        d, st, rd, _, _ = make2()
        go2(d, st, rd)
        self.assertEqual(st.stage, "Ready", st.stop_reason)
        self.assertEqual(ids(st), ["preflight", "build", "check", "review", "verify"])
        self.assertEqual(calls(d, "build"), ["build"])

    def test_a_patched_order_without_review_never_calls_review(self):
        d, st, rd, _, _ = make2(doc=orch(["preflight", "build", "check", "verify"]))
        go2(d, st, rd)
        self.assertEqual(st.stage, "Ready", st.stop_reason)
        self.assertEqual(ids(st), ["preflight", "build", "check", "verify"])
        self.assertEqual(calls(d, "review"), [])

    def test_the_digest_is_saved_and_a_resume_uses_the_saved_pipeline(self):
        d, st, rd, _, _ = make2()
        self.assertEqual(st.orch_digest, orchestration.digest(st.orch))
        runner.Runner(st, rd, fakes(d)).save()
        loaded = runner.load_state(rd)
        self.assertEqual(loaded.orch_digest, st.orch_digest)
        self.assertEqual([n["id"] for n in runner.Runner(loaded, rd).nodes], SMALL)

    def test_the_fix_loop_goes_back_to_the_check_node(self):
        d, st, rd, _, _ = make2()
        go2(d, st, rd, reviews=("fix", "clean"))
        self.assertEqual(ids(st), ["preflight", "build", "check", "review", "fix", "check", "review", "verify"])
        self.assertEqual(st.fix_round, 1)

    def test_fix_cap_comes_from_the_fix_node_and_the_spike_value_for_a_spike(self):
        d, st, rd, _, _ = make2()
        self.assertEqual(st.max_fix, 3)
        d, st, rd, _, _ = make2(spike=True)
        self.assertEqual(st.max_fix, 1)

    def test_a_spike_skips_review(self):
        doc = orch(SMALL)
        d, st, rd, _, _ = make2(doc=doc, spike=True)
        go2(d, st, rd)
        self.assertNotIn("review", ids(st))

    def test_the_build_node_picks_max_turns_and_the_tool_by_tier(self):
        doc = orch()
        build = next(n for n in doc["nodes"] if n["id"] == "build")
        build["max_turns"] = {"default": 40, "2": 77}
        build["agent"] = {"tier": "task", "route": "auto", "tool_by_tier": {"2": "opencode"}}
        d, st, rd, _, _ = make2(doc=doc)
        argv = []
        rn = runner.Runner(st, rd, fakes(d))
        orig = rn.cli
        rn.cli = lambda name, a, **k: (argv.append(a) if name == "build" else None, orig(name, a, **k))[1]
        rn.save()
        rn.run()
        self.assertIn("77", argv[0])
        self.assertEqual(argv[0][argv[0].index("--tool") + 1], "opencode")


class ReviewConfig(unittest.TestCase):
    def review_args(self, doc, **kw):
        d, st, rd, _, _ = make2(doc=doc, **kw)
        go2(d, st, rd)
        return calls(d, "review")[0]

    def test_the_review_node_passes_max_reviewers_as_n_and_a_caller_value_wins(self):
        doc = orch()
        next(n for n in doc["nodes"] if n["id"] == "review")["max_reviewers"] = 2
        self.assertIn("--n 2", self.review_args(doc))
        self.assertIn("--n 3", self.review_args(orch()))  # the global default's max_reviewers

    def test_a_caller_given_n_wins_over_the_node(self):
        doc = orch()
        next(n for n in doc["nodes"] if n["id"] == "review")["max_reviewers"] = 2
        self.assertIn("--n 1", self.review_args(doc, review_n=1))


class Pause(unittest.TestCase):
    def test_pause_flag_holds_at_the_next_node_boundary_and_resumes(self):
        d, st, rd, _, _ = make2()
        t = fakes(d)
        real = t.build[1]
        t.build = [sys.executable, fake(d, "pausing.py", f"""
            open({os.path.join(rd, "pause")!r}, "w").write("1")
            os.execv(sys.executable, [sys.executable, {real!r}] + sys.argv[1:])
        """)]
        rn = go2(d, st, rd, tools=t)
        self.assertEqual(st.stage, "Paused")
        self.assertEqual(st.held_at, "check")
        self.assertEqual(ids(st), ["preflight", "build"])  # nothing ran while paused
        self.assertEqual(runner.load_state(rd).stage, "Paused")
        rn.run()  # still flagged: stays held
        self.assertEqual(st.stage, "Paused")
        os.remove(os.path.join(rd, "pause"))
        rn.run()
        self.assertEqual(st.stage, "Ready", st.stop_reason)
        self.assertEqual(ids(st), ["preflight", "build", "check", "review", "verify"])
        self.assertEqual(calls(d, "build"), ["build"])

    def test_a_pause_flag_present_at_start_holds_before_the_first_node(self):
        d, st, rd, _, _ = make2()
        open(os.path.join(rd, "pause"), "w").write("1")
        go2(d, st, rd)
        self.assertEqual((st.stage, st.held_at, ids(st)), ("Paused", "preflight", []))


class KillAndResume(unittest.TestCase):
    def test_kill_9_mid_build_resumes_at_that_node_with_the_saved_pipeline(self):
        d, st, rd, _, _ = make2()
        fakes(d)
        slow = fake(d, "build.py", f"""
            open({d!r} + "/build.calls", "a").write("build\\n")
            open({d!r} + "/build.hung", "w").write("1")
            time.sleep(300)
        """)
        runner.Runner(st, rd).save()
        drive = lambda: subprocess.Popen([sys.executable, "-c", tr.DRIVER.format(bin=os.path.abspath(tr.BIN)), rd, d],  # noqa: E731
                                         stdout=subprocess.PIPE, text=True)
        p = drive()
        for _ in range(200):
            if os.path.exists(os.path.join(d, "build.hung")):
                break
            time.sleep(0.1)
        os.kill(p.pid, signal.SIGKILL)
        p.wait()
        saved = runner.load_state(rd)
        self.assertEqual((saved.stage, saved.orch_digest), ("build", st.orch_digest))
        os.remove(slow)
        fakes(d)
        open(os.path.join(d, "build.calls"), "w").close()
        out = drive().communicate(timeout=60)[0]
        self.assertIn("Ready", out)
        self.assertEqual(calls(d, "build"), ["build"])


class NoteWrites(unittest.TestCase):
    def fm(self, note):
        return vault.read_note(note)[0]

    def test_status_doing_and_stage_4_at_build_and_stage_5_at_review(self):
        d, st, rd, cfg, note = make2(with_vault=True)
        t = fakes(d)
        real = t.build[1]
        t.build = [sys.executable, fake(d, "snap.py", f"""
            import shutil
            shutil.copy({note!r}, {d!r} + "/note.during-build")
            os.execv(sys.executable, [sys.executable, {real!r}] + sys.argv[1:])
        """)]
        go2(d, st, rd, cfg=cfg, tools=t)
        during = vault.split_note(open(os.path.join(d, "note.during-build")).read())[0]
        self.assertEqual((during["status"], during["stage"]), ("doing", 4))
        after = self.fm(note)
        self.assertEqual((after["status"], after["stage"]), ("doing", 5))
        self.assertEqual(after["tier"], 2)  # untouched keys stay

    def test_a_stop_blocks_the_note_with_a_one_line_reason(self):
        d, st, rd, cfg, note = make2(check="no-such-command-xyz --version", with_vault=True)
        go2(d, st, rd, cfg=cfg)
        self.assertEqual(st.stage, "Stopped")
        fm = self.fm(note)
        self.assertEqual(fm["status"], "blocked")
        self.assertIn("cannot run", fm["blocked_reason"])
        self.assertNotIn("\n", fm["blocked_reason"])

    def test_leftover_findings_go_under_follow_ups_once(self):
        d, st, rd, cfg, note = make2(with_vault=True)
        t = fakes(d)
        t.review = [sys.executable, fake(d, "rev.py", """
            args = sys.argv[1:]
            out = args[args.index("--out") + 1]
            os.makedirs(out, exist_ok=True)
            json.dump({"findings": [{"severity": "minor", "file": "x.py", "line": 3, "claim": "naming nit", "evidence": ""}],
                       "deferred": [], "prior": [], "fix_required": False}, open(out + "/findings.json", "w"))
            print("fix_required: false (blockers 0)")
        """)]
        go2(d, st, rd, cfg=cfg, tools=t)
        text = open(note).read()
        self.assertEqual(text.count("## Follow-ups"), 1)
        self.assertIn("naming nit", text)
        self.assertIn("body text", text)  # the body is kept

    def test_a_guard_conflict_is_retried_once_after_a_re_read(self):
        d, st, rd, cfg, note = make2(with_vault=True)
        real, n = vault.vault_write_guarded, {"c": 0}

        def flaky(c, rel, text, sha):
            n["c"] += 1
            if n["c"] == 1:
                raise vault.GuardConflict("changed in Obsidian")
            return real(c, rel, text, sha)
        vault.vault_write_guarded = flaky
        try:
            go2(d, st, rd, cfg=cfg)
        finally:
            vault.vault_write_guarded = real
        self.assertEqual(st.stage, "Ready", st.stop_reason)
        self.assertEqual(self.fm(note)["status"], "doing")

    def test_a_second_conflict_stops_with_note_conflict(self):
        d, st, rd, cfg, note = make2(with_vault=True)
        real = vault.vault_write_guarded

        def always(c, rel, text, sha):
            raise vault.GuardConflict("changed in Obsidian")
        vault.vault_write_guarded = always
        try:
            go2(d, st, rd, cfg=cfg)
        finally:
            vault.vault_write_guarded = real
        self.assertEqual(st.stage, "Stopped")
        self.assertEqual(st.stop_reason, "note_conflict")
        self.assertEqual(calls(d, "build"), [])  # the note write precedes the spend

    def test_a_missing_note_is_not_an_error(self):
        d, st, rd, cfg, note = make2(with_vault=True)
        os.remove(note)
        go2(d, st, rd, cfg=cfg)
        self.assertEqual(st.stage, "Ready", st.stop_reason)


class Legacy(unittest.TestCase):
    def test_a_state_without_an_orchestration_runs_todays_pipeline_and_writes_no_notes(self):
        d, st, rd = tr.make()
        self.assertIsNone(st.orch)
        tr.go(d, st, rd)
        self.assertEqual(tr.stages(st), ["Preflight", "Build", "Check", "Review", "Verify"])


class Global(unittest.TestCase):
    def test_default_merged_result_for_a_project_without_a_note_is_todays_plus_the_new_nodes(self):
        got = orchestration.merge([json.load(open(orchestration.default_path()))])[0]
        self.assertEqual([n["id"] for n in got["nodes"]],
                         ["preflight", "doc", "brief", "build", "ralph", "check", "review", "fix", "verify", "pr", "ci", "g3", "merge"])
        self.assertEqual(orchestration.validate(got), [])
        self.assertEqual(got["lanes_after_limit"], 3)


if __name__ == "__main__":
    unittest.main()
