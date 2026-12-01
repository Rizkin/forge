"""bin/lanes: the scheduler. A fake launcher, clock, Opus and gate hook; a real vault folder in a temp dir and real runner state files.
Rows 1 to 17 of the plan's section 6 as corrected by the slice 2 facts (A2), M1 to M14, D1, D4, D9 to D12, D14 to D16 each have a test."""
import atexit, shutil, signal
import fcntl, json, os, subprocess, sys, tempfile, time, unittest, zoneinfo
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
TMP = tempfile.mkdtemp(prefix="forge-lanes-test-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)  # the suite left about 30 MB behind per run
os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state0")
from forgelib import common, events, lanes, runner, vault  # noqa: E402

N = [0]
SECRET = "ghp_" + "c" * 36


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeHandle:
    def __init__(self, pid):
        self.pid, self.rc, self.killed = pid, None, False

    def poll(self):
        return self.rc

    def kill(self):
        self.killed, self.rc = True, -9


class FakeLauncher:
    def __init__(self):
        self.runs, self.n = [], 0

    def start(self, argv, env, cwd, log):
        self.n += 1
        h = FakeHandle(900000 + self.n)
        self.runs.append({"argv": argv, "env": env, "cwd": cwd, "handle": h, "task": argv[argv.index("--task") + 1]})
        return h

    def tasks(self):
        return [r["task"] for r in self.runs]

    def last(self, tid):
        return [r for r in self.runs if r["task"] == tid][-1]


def diagnosis(word="retry", change="the brief now names the failing import and the exact file to edit", cause="spec ambiguous",
              hypotheses=("the brief never says which module owns the parser", "the test fixture is stale", "the check runs from the wrong directory")):
    """A well-formed escalation reply (C2): 2-3 ranked hypotheses, then DECISION, CAUSE and CHANGE."""
    lines = [f"{i}. {h}" for i, h in enumerate(hypotheses, 1)]
    return "\n".join(lines + [f"DECISION: {word}", f"CAUSE: {cause} - the failing output points at the brief, not the code", f"CHANGE: {change}"])


class FakeOpus:
    def __init__(self, *replies):
        self.replies, self.prompts, self.envs = list(replies), [], []

    def ask(self, prompt, cwd, env):
        self.prompts.append(prompt)
        self.envs.append(env)
        r = self.replies.pop(0) if self.replies else (0, diagnosis())
        if isinstance(r, Exception):
            raise r
        return r


class FakeWs:
    def prepare(self, task, lane):
        d = os.path.join(TMP, f"ws-{task['id']}")
        os.makedirs(d, exist_ok=True)
        return d, f"forge/{task['id']}-{task['slug']}"


def note(tid, **fm):
    base = {"type": "task", "id": tid, "status": "todo", "tier": 2, "blocked_by": []}
    base.update(fm)
    out = ["---"]
    for k, v in base.items():
        out.append(f"{k}: {json.dumps(v) if isinstance(v, (list, str)) and k != 'status' else str(v).lower() if isinstance(v, bool) else v}")
    return "\n".join(out) + f"\n---\n# {tid} thing\n\nThe body of {tid}. {fm.get('_body', '')}\n"


class Case(unittest.TestCase):
    def setUp(self):
        N[0] += 1
        self.root = os.path.join(TMP, f"case{N[0]}")
        os.environ["FORGE_STATE_DIR"] = os.path.join(self.root, "state")
        self.vault = os.path.join(self.root, "vault")
        self.pdir = os.path.join(self.vault, "Forge", "p")
        os.makedirs(os.path.join(self.pdir, "tasks"))
        self.cfg = {"vault": {"path": self.vault, "forge_dir": "Forge"}, "lanes": {"p": {"repo": os.path.join(self.root, "repo"), "check": "true"}}, "projects": {}}
        self.clock, self.launcher, self.opus = Clock(), FakeLauncher(), FakeOpus()
        self.gate_calls, self.gate_reply, self.checks_rc, self.success = [], (0, '{"status": "PASS", "counts": {}}'), 0, True
        self.L = None

    def add(self, tid, body=None, **fm):
        text = note(tid, **fm)
        if body:
            text += body
        path = os.path.join(self.pdir, "tasks", f"{tid}-thing.md")
        with open(path, "w") as f:
            f.write(text)
        return path

    def set_lanes(self, n):
        with open(os.path.join(self.pdir, "Orchestration.md"), "w") as f:
            f.write('---\ntype: orchestration\nproject: p\n---\n```forge-orchestration\n{"v": 1, "lanes": %d, "patch": {}}\n```\n' % n)

    def lanes(self, **kw):
        def gate(argv, cwd, env, timeout):
            self.gate_calls.append({"argv": argv, "cwd": cwd, "env": env, "timeout": timeout})
            return self.gate_reply
        defaults = dict(clock=self.clock, launcher=self.launcher, opus=self.opus, gate_runner=gate, checks_runner=lambda: self.checks_rc,
                        workspace=FakeWs(), success_since=lambda p, t: self.success, nvm_bin="/nvm/bin")
        defaults.update(kw)
        self.L = lanes.Lanes("p", self.cfg, **defaults)
        return self.L

    def tick(self, n=1, advance=31):
        for _ in range(n):
            self.L.tick()
            self.clock.t += advance

    def fm(self, tid):
        return vault.read_note(os.path.join(self.pdir, "tasks", f"{tid}-thing.md"))[0]

    def body(self, tid):
        return open(os.path.join(self.pdir, "tasks", f"{tid}-thing.md")).read()

    def set_runner(self, tid, stage, reason=""):
        rd = runner.run_dir("p", tid)
        st = {"task": tid, "project": "p", "worktree": "/x", "base": "main", "base_sha": "0" * 40, "brief": "", "check": "true", "tier": 2,
              "stage": stage, "stop_reason": reason}
        common.write_atomic(os.path.join(rd, "state.json"), json.dumps(st))
        return rd

    def log(self, tid, text):
        rd = runner.run_dir("p", tid)
        os.makedirs(os.path.join(rd, "logs"), exist_ok=True)
        with open(os.path.join(rd, "logs", "build-1-build.err"), "w") as f:
            f.write(text)

    def finish(self, tid, rc, stage=None, reason="", log=""):
        self.set_runner(tid, stage or ("Ready" if rc == 0 else "Stopped"), reason)
        if rc == 0:  # a finished runner has already written `done` in the note
            path = os.path.join(self.pdir, "tasks", f"{tid}-thing.md")
            text = open(path).read()
            open(path, "w").write(text.replace("status: todo", "status: done").replace("status: doing", "status: done"))
        if log:
            self.log(tid, log)
        self.launcher.last(tid)["handle"].rc = rc

    def inbox(self, cmd, task=None, args=None, confirmed=False):
        return lanes.send("p", cmd, task, args, "ui", confirmed)

    def done_inbox(self):
        d = os.path.join(common.state_dir("lanes", "p"), "inbox", "done")
        return [json.load(open(os.path.join(d, f))) for f in sorted(os.listdir(d))]

    def points(self, name):
        p = os.path.join(os.environ["FORGE_STATE_DIR"], "events", "p", "_lanes.jsonl")
        if not os.path.exists(p):
            return []
        return [r for r in (json.loads(x) for x in open(p)) if r.get("type") == "point" and r["name"] == name]

    def status_text(self):
        return open(os.path.join(self.pdir, "lanes", "_status.md")).read()


# ---- row 1 (and M1, M7): which Tasks are ready

class Ready(Case):
    def test_todo_with_every_blocker_done_launches_and_a_missing_or_open_blocker_does_not(self):
        self.add("T-1", status="done")
        self.add("T-2", status="doing", needs_user=True)
        self.add("T-3", blocked_by=["T-1"])
        self.add("T-4", blocked_by=["T-1", "T-2"])
        self.add("T-5", blocked_by=["T-9"])
        self.add("T-6")
        self.lanes()
        self.tick()
        self.assertEqual(sorted(self.launcher.tasks()), ["T-3", "T-6"])

    def test_a_running_task_is_not_launched_twice(self):
        self.add("T-1")
        self.lanes()
        self.tick(3)
        self.assertEqual(self.launcher.tasks(), ["T-1"])

    def test_needs_user_tasks_are_never_launched_but_an_independent_one_is(self):
        self.add("T-1", needs_user=True)
        self.add("T-2")
        self.lanes()
        self.tick()
        self.assertEqual(self.launcher.tasks(), ["T-2"])

    def test_a_blocker_with_a_data_gate_must_pass_the_hook(self):
        self.cfg["lanes"]["p"]["gate_check"] = ["gate-cmd"]
        self.add("T-1", status="done", data_gate="marker")
        self.add("T-2", blocked_by=["T-1"])
        for reply, launched in (((0, '{"status": "PASS"}'), ["T-2"]), ((0, '{"status": "FAIL"}'), []), ((0, '{"status": "MISSING"}'), []), ((1, ""), []), ((0, "garbage"), [])):
            self.setUp()
            self.cfg["lanes"]["p"]["gate_check"] = ["gate-cmd"]
            self.add("T-1", status="done", data_gate="marker")
            self.add("T-2", blocked_by=["T-1"])
            self.gate_reply = reply
            self.lanes()
            self.tick()
            self.assertEqual(self.launcher.tasks(), launched, reply)

    def test_a_blocker_with_no_data_gate_needs_no_hook(self):
        self.cfg["lanes"]["p"]["gate_check"] = ["gate-cmd"]
        self.add("T-1", status="done")
        self.add("T-2", blocked_by=["T-1"])
        self.lanes()
        self.tick()
        self.assertEqual((self.launcher.tasks(), self.gate_calls), (["T-2"], []))

    def test_the_task_id_comes_from_the_filename_when_the_note_has_none_and_keeps_a_letter_suffix(self):
        path = os.path.join(self.pdir, "tasks", "C-00c-lane-fix.md")
        open(path, "w").write("---\ntype: task\nstatus: todo\ntier: 2\nblocked_by: []\n---\n# x\n")
        self.lanes()
        self.tick()
        self.assertEqual(self.launcher.tasks(), ["C-00c"])

    def test_notes_that_are_not_tasks_are_ignored(self):
        open(os.path.join(self.pdir, "Epic-x.md"), "w").write("---\ntype: epic\nstatus: todo\n---\n# e\n")
        self.lanes()
        self.tick()
        self.assertEqual(self.launcher.tasks(), [])

    def test_task_fields_get_their_defaults_and_wrong_shapes_count_as_default(self):
        f = vault.lane_fields({"needs_user": "yes", "escalations": -1, "lane_relaunches": 2, "data_gate": "m"})
        self.assertEqual((f["needs_user"], f["escalations"], f["lane_relaunches"], f["data_gate"]), (False, 0, 2, "m"))


# ---- rows 2 and 3, D9: lanes and caps

class Caps(Case):
    def test_five_lanes_by_default_and_tier_2_is_capped_at_two(self):
        for i in range(1, 8):
            self.add(f"T-{i}", tier=2 if i <= 4 else 3)
        self.lanes()
        self.tick()
        self.assertEqual(sorted(self.launcher.tasks()), ["T-1", "T-2", "T-5", "T-6", "T-7"])

    def test_tier_3_is_capped_at_four(self):
        for i in range(1, 7):
            self.add(f"T-{i}", tier=3)
        self.lanes()
        self.tick()
        self.assertEqual(len(self.launcher.tasks()), 4)

    def test_a_tier_outside_the_caps_is_refused_with_a_reason_once_per_task(self):
        self.add("T-1", tier=1)
        self.lanes()
        self.tick(3)
        self.assertEqual(self.launcher.tasks(), [])
        self.assertEqual(list(self.L.s["refusals"]), ["T-1"])
        self.assertIn("tier 1 is not allowed", self.L.s["refusals"]["T-1"])
        self.assertIn("refused: T-1", self.status_text())

    def test_the_cap_drops_to_lanes_after_limit_after_a_usage_limit_and_comes_back_only_after_a_success_past_the_reset(self):
        for i in range(1, 8):
            self.add(f"T-{i}", tier=3)
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.L.s.update(usage_limit_hit=True, paused_until=self.clock.t + 100)
        self.assertEqual(self.L.max_lanes(), 3)
        self.clock.t += 200  # the reset time has passed
        self.success = False
        self.tick()
        self.assertEqual(len(self.launcher.tasks()), 3, "still three: nothing has succeeded since the reset")
        self.success = True
        self.finish("T-1", 0)
        self.tick()
        self.assertFalse(self.L.s["usage_limit_hit"])
        self.assertEqual(self.L.max_lanes(), 5)
        self.tick()
        self.assertGreater(len(self.launcher.tasks()), 3)

    def test_lanes_after_limit_is_configurable_in_the_project_orchestration(self):
        open(os.path.join(self.pdir, "Orchestration.md"), "w").write(
            '---\ntype: orchestration\nproject: p\n---\n```forge-orchestration\n{"v": 1, "lanes": 4, "lanes_after_limit": 2, "patch": {}}\n```\n')
        self.lanes()
        self.assertEqual(self.L.max_lanes(), 4)
        self.L.s["usage_limit_hit"] = True
        self.assertEqual(self.L.max_lanes(), 2)


# ---- row 4: workspaces

class Workspaces(Case):
    def test_each_lane_gets_the_lowest_free_number(self):
        for i in range(1, 4):
            self.add(f"T-{i}", tier=3)
        self.lanes()
        self.tick()
        self.assertEqual(sorted(r["lane"] for r in self.L.lanes.values()), [1, 2, 3])
        self.finish("T-2", 0)
        self.add("T-4", tier=3)
        self.tick()
        self.assertEqual(self.L.lanes["T-4"]["lane"], 2)

    def test_a_missing_lane_clone_refuses_the_task_with_a_reason(self):
        self.cfg["lanes"]["p"].update(workspace="clones", clones_root=os.path.join(self.root, "clones"))
        self.add("T-1")
        self.lanes(workspace=lanes.GitWorkspace(self.cfg["lanes"]["p"]))
        self.tick()
        self.assertEqual(self.launcher.tasks(), [])
        self.assertEqual(self.L.s["refusals"]["T-1"], "lane clone missing")

    def git(self, cwd, *a):
        return subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout

    def make_repo(self):
        bare = os.path.join(self.root, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
        repo = os.path.join(self.root, "repo")
        subprocess.run(["git", "clone", "-q", bare, repo], check=True, capture_output=True)
        open(os.path.join(repo, "a.txt"), "w").write("a")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "i")
        self.git(repo, "push", "-q", "-u", "origin", "HEAD:main")
        return repo, bare

    def test_the_default_workspace_is_a_git_worktree_on_a_task_branch_beside_the_repo(self):
        repo, _ = self.make_repo()
        ws = lanes.GitWorkspace(self.cfg["lanes"]["p"])
        path, branch = ws.prepare({"id": "T-1", "slug": "thing"}, 1)
        self.assertEqual(branch, "forge/T-1-thing")
        self.assertEqual(path, os.path.join(self.root, "repo-T-1"))
        self.assertEqual(self.git(path, "rev-parse", "--abbrev-ref", "HEAD").strip(), branch)
        self.assertEqual(ws.prepare({"id": "T-1", "slug": "thing"}, 1)[0], path)  # a second call reuses it

    def test_a_clone_workspace_checks_out_the_task_branch_from_origin_main(self):
        repo, bare = self.make_repo()
        clones = os.path.join(self.root, "clones")
        os.makedirs(clones)
        subprocess.run(["git", "clone", "-q", bare, os.path.join(clones, "repo-lane1")], check=True, capture_output=True)
        c = dict(self.cfg["lanes"]["p"], workspace="clones", clones_root=clones)
        path, branch = lanes.GitWorkspace(c).prepare({"id": "T-9", "slug": "x"}, 1)
        self.assertEqual(path, os.path.join(clones, "repo-lane1"))
        self.assertEqual(self.git(path, "rev-parse", "--abbrev-ref", "HEAD").strip(), "forge/T-9-x")


# ---- row 5: stop and drain

class StopAndDrain(Case):
    def test_the_stop_flag_blocks_launches_but_a_running_lane_finishes_and_is_handled(self):
        self.add("T-1")
        self.add("T-2")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.set_lanes(1)
        self.lanes()
        self.tick()
        self.assertEqual(self.launcher.tasks(), ["T-1"])
        os.makedirs(os.path.join(self.pdir, "lanes"), exist_ok=True)
        open(os.path.join(self.pdir, "lanes", "_stop"), "w").write("")
        self.finish("T-1", 0)
        self.tick()
        self.assertEqual(self.launcher.tasks(), ["T-1"])
        self.assertFalse(self.L.active())
        self.assertIn("stopped: draining", self.status_text())

    def test_a_drain_command_does_the_same(self):
        self.add("T-1")
        self.lanes()
        self.inbox("drain")
        self.tick()
        self.assertEqual(self.launcher.tasks(), [])
        self.assertTrue(self.L.stopped)

    def test_a_stop_command_does_the_same(self):
        self.add("T-1")
        self.lanes()
        self.inbox("stop")
        self.tick()
        self.assertEqual(self.launcher.tasks(), [])


# ---- row 6, D15: usage limits

class UsageLimit(Case):
    TZ = zoneinfo.ZoneInfo("UTC")
    NOW = 1_800_000_000.0

    def at(self, text, zone=None):
        got = lanes.parse_reset(text, self.NOW, zone or self.TZ)
        return None if got is None else __import__("datetime").datetime.fromtimestamp(got, zone or self.TZ)

    def test_the_facts_sample_strings(self):
        # 2027-01-15 08:00:00 UTC is the fixed "now"
        d = self.at("Claude usage limit reached. Your limit will reset at 2:30 pm (Asia/Kolkata).")
        self.assertEqual(d.astimezone(zoneinfo.ZoneInfo("Asia/Kolkata")).strftime("%H:%M"), "14:30")
        self.assertGreater(d.timestamp(), self.NOW)
        self.assertEqual(self.at("limit resets 7pm").strftime("%H:%M"), "19:00")
        self.assertEqual(self.at("resets 14:30").strftime("%H:%M"), "14:30")
        self.assertEqual(self.at("reset at 2:30 PM").strftime("%H:%M"), "14:30")
        self.assertEqual(self.at("resets 12am").strftime("%H:%M"), "00:00")
        self.assertEqual(self.at("resets 12:15 pm").strftime("%H:%M"), "12:15")

    def test_a_time_already_past_means_tomorrow_and_the_result_is_always_in_the_future(self):
        later = lanes.parse_reset("resets 7am", self.NOW, self.TZ)
        self.assertGreater(later, self.NOW)
        self.assertLessEqual(later - self.NOW, 86400)

    def test_nonsense_gives_none(self):
        for t in ("", "no time here", "resets 25:00", "resets 13pm", "resets 0am", "resets 9:75", "resets soon", "resets 14", "reset"):
            self.assertIsNone(lanes.parse_reset(t, self.NOW, self.TZ), t)

    def test_an_unknown_zone_name_falls_back_to_the_default_zone(self):
        self.assertIsNotNone(lanes.parse_reset("resets at 2:30 pm (Mars/Olympus)", self.NOW, self.TZ))

    def hit(self, text):
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 1, "Stopped", "builder infrastructure failure (quota, auth or hung)", text)
        self.tick(advance=1)

    def test_a_usage_limit_pauses_launches_without_an_escalation_and_the_task_resumes_after_the_reset(self):
        self.add("T-2")
        self.hit("Claude usage limit reached. It will reset at 2:30 pm (UTC)")
        self.assertTrue(self.L.s["usage_limit_hit"])
        self.assertEqual(self.opus.prompts, [])
        self.assertEqual(self.fm("T-1").get("escalations", 0), 0)
        self.assertTrue(self.L.paused)
        n = len(self.launcher.tasks())
        self.tick(2)
        self.assertEqual(len(self.launcher.tasks()), n, "nothing launches while paused")
        self.assertEqual(self.L.idle_reason(self.L.tasks()), "usage_limit")
        self.clock.t = self.L.s["paused_until"] + 1
        self.tick()
        self.assertEqual(self.launcher.tasks().count("T-1"), 2)

    def test_when_no_time_parses_the_default_backoff_applies_and_the_idle_reason_is_usage_limit(self):
        self.hit("usage limit reached, try later")
        self.assertAlmostEqual(self.L.s["paused_until"] - self.clock.t, lanes.USAGE_BACKOFF_S, delta=60)
        self.assertEqual(self.opus.prompts, [])
        self.assertEqual(self.points("quota.limit_hit")[0]["attrs"]["reset_at"], "default")

    def test_the_chore_fallback_is_used_only_when_the_code_parser_found_nothing_and_its_answer_goes_through_the_same_parser(self):
        calls = []
        lanes.Lanes.chore_reset_fn = staticmethod(lambda text: (calls.append(text), "resets 14:30")[1])
        try:
            self.hit("usage limit reached, back at lunch")
            self.assertEqual(len(calls), 1)
            self.assertEqual(self.points("quota.limit_hit")[0]["attrs"]["reset_at"], "parsed")
            calls.clear()
            self.setUp()
            self.hit("usage limit, resets 7pm")
            self.assertEqual(calls, [])
        finally:
            lanes.Lanes.chore_reset_fn = None

    def test_a_nonzero_exit_without_usage_limit_text_is_an_ordinary_failure(self):
        self.hit("something else broke")
        self.assertEqual(len(self.opus.prompts), 1)
        self.assertFalse(self.L.s["usage_limit_hit"])


# ---- rows 7, 8, D10: recovery and the relaunch queue

class Recovery(Case):
    def test_a_doing_task_with_no_live_runner_is_resumed_and_the_relaunch_is_counted(self):
        self.add("T-1", status="doing")
        self.set_runner("T-1", "check")
        self.lanes()
        self.tick()
        run = self.launcher.last("T-1")
        self.assertEqual(run["argv"][1:2], ["resume"])
        self.assertEqual(self.fm("T-1")["lane_relaunches"], 1)

    def test_a_doing_task_with_no_runner_state_at_all_is_started_fresh(self):
        self.add("T-1", status="doing")
        self.lanes()
        self.tick()
        self.assertEqual(self.launcher.last("T-1")["argv"][1:2], ["run"])

    def test_a_doing_task_whose_runner_lock_is_held_is_left_alone(self):
        self.add("T-1", status="doing")
        rd = self.set_runner("T-1", "build")
        fd = os.open(runner.lock_path(rd), os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            self.lanes()
            self.tick(3)
        finally:
            os.close(fd)
        self.assertEqual(self.launcher.tasks(), [])

    def test_after_two_relaunches_the_task_is_hard_blocked_with_a_record_and_no_opus_call(self):
        self.add("T-1", status="doing", lane_relaunches=2)
        self.set_runner("T-1", "build")
        self.lanes()
        self.tick()
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"]), ("blocked", True))
        self.assertTrue(fm["blocked_reason"].startswith("HARD: "))
        self.assertEqual((self.launcher.tasks(), self.opus.prompts), ([], []))
        rec = open(os.path.join(self.pdir, "escalations", "T-1.md")).read()
        self.assertEqual(rec.count("## record "), 1)

    def test_a_needs_user_task_is_never_recovered(self):
        self.add("T-1", status="doing", needs_user=True)
        self.lanes()
        self.tick()
        self.assertEqual(self.launcher.tasks(), [])

    def test_a_task_waiting_at_a_gate_or_paused_is_not_recovered(self):
        self.add("T-1", status="doing")
        self.add("T-2", status="doing")
        self.lanes()
        self.L.s["awaiting"], self.L.s["paused_tasks"] = ["T-1"], ["T-2"]
        os.makedirs(os.path.join(runner.run_dir("p", "T-2")), exist_ok=True)
        open(os.path.join(runner.run_dir("p", "T-2"), "pause"), "w").close()
        self.set_runner("T-1", "AwaitingGate")
        self.tick()
        self.assertEqual(self.launcher.tasks(), [])

    def test_a_relaunch_waits_for_a_free_lane_and_keeps_its_place(self):
        for i in range(1, 4):
            self.add(f"T-{i}", tier=3)
        self.add("T-9", status="doing", tier=3)
        self.set_runner("T-9", "build")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.set_lanes(2)
        self.lanes()
        self.tick()
        self.assertEqual(self.launcher.tasks()[0], "T-9", "the relaunch goes before the ready Tasks")

    def test_a_task_that_runs_over_the_task_timeout_is_killed_and_escalated_as_timed_out(self):
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 100
        self.lanes()
        self.tick(advance=0)
        self.clock.t += 101
        self.tick()
        self.assertTrue(self.launcher.runs[0]["handle"].killed)
        self.assertIn("timed out", self.opus.prompts[0])


# ---- rows 9, 10, D11: escalation

class Escalation(Case):
    def task_fails(self, log="boom", reason="tests still failing after 3 fix rounds", **fm):
        self.add("T-1", _body="", **fm)
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 1, "Stopped", reason, log)
        self.tick(advance=1)

    def test_the_first_failure_asks_opus_once_and_the_count_is_written(self):
        self.task_fails()
        self.assertEqual(len(self.opus.prompts), 1)
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["escalations"]), ("todo", 1))

    def test_each_decision_word(self):
        for word, status, tier, needs in (("retry", "todo", 2, False), ("re-tier", "todo", 1, False), ("split", "blocked", 2, True),
                                          ("re-spec", "blocked", 2, True), ("park", "blocked", 2, True)):
            self.setUp()
            self.opus = FakeOpus((0, diagnosis(word)))
            self.task_fails()
            fm = self.fm("T-1")
            self.assertEqual(len(self.opus.prompts), 1, word)
            self.assertEqual((fm["status"], fm["tier"], fm.get("needs_user", False)), (status, tier, needs), word)
            if needs:
                self.assertEqual(fm["blocked_reason"], f"HARD: Opus decided {word}")

    def test_an_unparseable_reply_hard_blocks_and_the_record_says_so(self):
        self.opus = FakeOpus((0, "I think you should try again."))
        self.task_fails()
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"]), ("blocked", True))
        self.assertIn("unparseable", fm["blocked_reason"])

    def test_the_decision_must_start_its_own_line(self):
        self.opus = FakeOpus((0, "1. a thing\n2. another thing\nMaybe retry? DECISION: retry\nDECISION: park"))
        self.task_fails()
        self.assertEqual(self.fm("T-1")["status"], "blocked")

    # ---- C2: diagnose with hypotheses, change before retry, escalate UP

    def test_a_reply_with_one_hypothesis_is_unparseable_and_goes_to_the_po(self):
        self.opus = FakeOpus((0, diagnosis("retry", hypotheses=("only one idea",))))
        self.task_fails()
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"], fm["stop_reason"]), ("blocked", True, "po-decision"))
        self.assertIn("unparseable", fm["blocked_reason"])
        self.assertIn("## Escalation", self.body("T-1"))

    def test_a_reply_with_no_hypotheses_never_retries(self):
        self.opus = FakeOpus((0, "DECISION: retry\nCHANGE: try again with a different prompt please"))
        self.task_fails()
        self.assertEqual(self.fm("T-1")["status"], "blocked")

    def test_retry_with_no_stated_change_is_refused(self):
        self.opus = FakeOpus((0, diagnosis("retry", change="none")))
        self.task_fails()
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"]), ("blocked", True))
        self.assertIn("without saying what changes", self.body("T-1"))
        self.assertEqual(self.launcher.tasks().count("T-1"), 1, "no second run was started")

    def test_retry_writes_the_stated_change_for_the_runner(self):
        self.opus = FakeOpus((0, diagnosis("retry", change="the brief now names the failing import and the file")))
        self.task_fails()
        path = os.path.join(runner.run_dir("p", "T-1"), "changed")
        self.assertIn("names the failing import", open(path).read())

    def test_re_tier_goes_up_one_step_and_states_the_move(self):
        self.opus = FakeOpus((0, diagnosis("re-tier")))
        self.task_fails()
        self.assertEqual(self.fm("T-1")["tier"], 1)
        self.assertIn("tier 2 to tier 1", open(os.path.join(runner.run_dir("p", "T-1"), "changed")).read())

    def test_a_task_the_escalation_moved_to_tier_1_actually_launches(self):
        self.opus = FakeOpus((0, diagnosis("re-tier")))
        self.task_fails()
        self.tick(2)
        self.assertEqual(self.fm("T-1")["tier"], 1)
        self.assertEqual(self.launcher.tasks().count("T-1"), 2, "it ran again, on tier 1, though tier_caps has no entry for 1")
        self.assertNotIn("T-1", self.L.s["refusals"])

    def test_re_tier_from_the_strongest_tier_has_nowhere_to_go_and_is_a_po_stop(self):
        self.add("T-1", tier=1)
        self.lanes()
        self.L.apply_decision(self.L.tasks()["T-1"], lanes.parse_reply(diagnosis("re-tier")), "boom", "")
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"], fm["tier"]), ("blocked", True, 1))
        self.assertIn("strongest tier", self.body("T-1"))

    def test_re_tier_never_goes_down_and_stops_when_the_tier_escalation_is_spent(self):
        from forgelib import ledger
        ledger.log("build", "builder:tier2", "cli:x", model="m", project="p", task="T-1", attempt=2, outcome="fail", att_type="tier_esc",
                   changed="moved the builder up a tier for the second try")
        self.opus = FakeOpus((0, diagnosis("re-tier")))
        self.task_fails()
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"], fm["tier"]), ("blocked", True, 2))

    def test_every_po_stop_carries_the_escalation_block_with_a_cause_from_the_five(self):
        for word in ("split", "re-spec", "park"):
            self.setUp()
            self.opus = FakeOpus((0, diagnosis(word, cause="missing dependency or access")))
            self.task_fails()
            body = self.body("T-1")
            self.assertIn("## Escalation", body, word)
            self.assertIn("Likely cause: missing dependency or access", body, word)
            self.assertIn("Options: 1 split; 2 re-scope; 3 simplify; 4 defer; 5 kill.", body, word)
            self.assertEqual(self.fm("T-1")["stop_reason"], "po-decision", word)
            self.assertTrue(os.path.exists(os.path.join(self.pdir, "escalations", "T-1.md")), word)

    def test_the_block_is_at_most_ten_lines_and_is_printed(self):
        import contextlib, io
        buf = io.StringIO()
        self.opus = FakeOpus((0, diagnosis("split")))
        with contextlib.redirect_stdout(buf):
            self.task_fails()
        block = [l for l in buf.getvalue().splitlines() if l]
        self.assertTrue(any(l.startswith("BUDGET STOP") for l in block))
        self.assertLessEqual(len(block), 10)

    def test_the_escalation_prompt_asks_for_hypotheses_cause_and_change_and_shows_the_history(self):
        self.task_fails()
        p = self.opus.prompts[0]
        for need in ("2-3 ranked", "CAUSE:", "CHANGE:", *__import__("forgelib.budget", fromlist=["x"]).CAUSES):
            self.assertIn(need, p)

    def test_a_second_failure_never_calls_opus_and_hard_blocks(self):
        self.add("T-1", escalations=1)
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 1, "Stopped", "again")
        self.tick(advance=1)
        self.assertEqual(self.opus.prompts, [])
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"]), ("blocked", True))
        self.assertIn("## record 1", open(os.path.join(self.pdir, "escalations", "T-1.md")).read())

    def test_the_counter_is_written_before_the_call_so_a_crash_cannot_grant_a_second(self):
        self.opus = FakeOpus(RuntimeError("process died mid-call"))
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 1, "Stopped", "x")
        with self.assertRaises(RuntimeError):
            self.L.tick()
        self.assertEqual(self.fm("T-1")["escalations"], 1)

    def test_the_prompt_is_redacted_and_capped(self):
        self.add("T-1", _body=f"A line with {SECRET} in it. " + "n" * 9000)
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 1, "Stopped", "x", log=f"token {SECRET}\n" + "z" * 9000)
        self.tick(advance=1)
        p = self.opus.prompts[0]
        self.assertNotIn(SECRET, p)
        note_part = p.split("TASK NOTE:\n")[1].split("\n\nLOG TAIL:")[0]
        tail_part = p.split("LOG TAIL:\n")[1]
        self.assertLessEqual(len(note_part), lanes.NOTE_CAP)
        self.assertLessEqual(len(tail_part.strip()), lanes.TAIL_CAP)

    def test_the_escalation_call_gets_the_filtered_environment_and_no_bash_timeouts(self):
        self.task_fails()
        env = self.opus.envs[0]
        self.assertNotIn("BASH_DEFAULT_TIMEOUT_MS", env)
        self.assertEqual([k for k in env if k.endswith(("_KEY", "_TOKEN", "_SECRET"))], [])

    def test_a_failed_opus_call_is_not_a_decision_and_costs_no_escalation_and_the_task_is_held(self):
        self.opus = FakeOpus((1, ""), (0, diagnosis()))
        self.task_fails()
        self.assertEqual(self.fm("T-1")["escalations"] if "escalations" in self.fm("T-1") else 0, 0)
        self.assertIn("T-1", self.L.s["pending_escalations"])
        self.tick(3)
        self.assertEqual(len(self.opus.prompts), 1, "held: not asked again before the 900 s backoff")
        self.assertNotIn("T-1", self.launcher.tasks()[1:])
        self.clock.t += 900
        self.tick()
        self.assertEqual(len(self.opus.prompts), 2)
        self.assertEqual(self.fm("T-1")["escalations"], 1)

    def test_three_failed_calls_block_the_task_with_a_visible_cause(self):
        self.opus = FakeOpus((1, ""), (1, ""), (1, ""))
        self.task_fails()
        self.clock.t += 900
        self.tick()
        self.clock.t += 3600
        self.tick()
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"]), ("blocked", True))
        self.assertIn("failed three times", fm["blocked_reason"])

    def test_the_second_backoff_is_one_hour(self):
        self.opus = FakeOpus((1, ""), (1, ""), (0, diagnosis()))
        self.task_fails()
        self.clock.t += 900
        self.tick()
        p = self.L.s["pending_escalations"]["T-1"]
        self.assertAlmostEqual(p["at"] - self.clock.t, 3600 - 31, delta=40)

    def test_a_user_setting_needs_user_during_the_wait_drops_the_retry(self):
        self.opus = FakeOpus((1, ""))
        self.task_fails()
        path = os.path.join(self.pdir, "tasks", "T-1-thing.md")
        open(path, "w").write(open(path).read().replace("status: todo", "status: todo\nneeds_user: true"))
        self.clock.t += 900
        self.tick()
        self.assertEqual(self.L.s["pending_escalations"], {})
        self.assertEqual(len(self.opus.prompts), 1)

    def test_a_runner_that_crashes_before_it_starts_escalates_like_any_failure(self):
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.launcher.last("T-1")["handle"].rc = 2  # no state file, a usage error
        self.tick(advance=1)
        self.assertEqual(len(self.opus.prompts), 1)

    def test_a_runner_that_exits_at_a_gate_is_never_escalated_to_opus(self):
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 5, "AwaitingGate", "verifier FAIL at the fix-round cap")
        self.tick(advance=1)
        self.assertEqual(self.opus.prompts, [])
        self.assertIn("T-1", self.L.s["awaiting"])
        self.assertEqual(self.launcher.tasks(), ["T-1"], "and it is not started again while it waits")
        # this fake never writes the gate into the note, so the Task still reads todo and is not ready: "blocker" (the old "needs_user"
        # expectation sat behind Escalation.fail() shadowing unittest's fail(), so it never ran)
        self.assertEqual(self.L.lane_states[1], ("idle", None, "blocker"))

    def test_a_runner_that_cannot_be_started_is_a_refusal_not_a_crashed_pass(self):
        class Broken:
            def start(self, *a):
                raise PermissionError(13, "Permission denied", "/x/bin/runner")
        self.add("T-1")
        self.add("T-2", status="doing", needs_user=True)
        self.lanes(launcher=Broken())
        self.tick(2)  # the pass completes: status and lane states are still written
        self.assertIn("cannot start the runner: PermissionError", self.L.s["refusals"]["T-1"])
        self.assertIn("refused: T-1: cannot start the runner", self.status_text())
        self.assertEqual(self.L.lanes, {})

    def test_a_runner_killed_between_nodes_is_resumed_not_escalated(self):
        self.add("T-1", status="doing")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.set_runner("T-1", "review")
        self.launcher.last("T-1")["handle"].rc = -9
        self.tick(advance=1)
        self.assertEqual(self.opus.prompts, [])
        self.assertEqual(self.launcher.tasks(), ["T-1", "T-1"])
        self.assertEqual(self.launcher.last("T-1")["argv"][1], "resume")
        self.assertIn("T-1 exit -9 at node review", open(os.path.join(common.state_dir("lanes", "p"), "crashes.log")).read())

    def test_a_runner_that_keeps_dying_is_hard_blocked_after_two_relaunches_without_opus(self):
        self.add("T-1", status="doing", lane_relaunches=2)
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.set_runner("T-1", "build")
        self.L.lanes["T-1"] = {"lane": 1, "handle": FakeHandle(1), "started": self.clock.t, "tier": 2}
        self.L.lanes["T-1"]["handle"].rc = -9
        self.tick()
        fm = self.fm("T-1")
        self.assertEqual((fm["status"], fm["needs_user"]), ("blocked", True))
        self.assertEqual((self.opus.prompts, self.launcher.tasks()), ([], []))

    def test_the_escalation_prompt_says_the_model_has_no_tools(self):
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 1, "Stopped", "x")
        self.tick(advance=1)
        self.assertIn("You have no tools", self.opus.prompts[0])

    def test_one_lane_failing_does_not_stop_the_others(self):
        self.add("T-1")
        self.add("T-2")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.finish("T-1", 1, "Stopped", "x")
        self.tick()
        self.assertIn("T-2", self.L.lanes)
        self.assertEqual(self.launcher.tasks().count("T-2"), 1)
        self.assertFalse(self.launcher.last("T-2")["handle"].killed)


# ---- row 11, D1: the data gate

class DataGate(Case):
    def setUp(self):
        super().setUp()
        self.cfg["lanes"]["p"]["gate_check"] = ["python3", "-m", "gate_check"]

    def test_a_done_task_whose_gate_says_fail_is_blocked_with_the_counts_and_escalated_once(self):
        self.add("T-1", status="done", data_gate="marker")
        self.gate_reply = (0, '{"status": "FAIL", "counts": {"pages": 3, "bad": 2}}')
        self.lanes()
        self.tick()
        self.assertEqual(self.fm("T-1")["status"], "todo")  # blocked, then the one Opus decision (retry) reopened it
        self.assertEqual(len(self.opus.prompts), 1)
        self.assertIn('gate FAIL counts: {"bad": 2, "pages": 3}', self.body("T-1"))
        self.assertEqual(self.fm("T-1")["escalations"], 1)

    def test_a_missing_or_broken_gate_does_not_reopen_a_done_task(self):
        for reply in ((0, '{"status": "MISSING"}'), (1, ""), (0, "not json"), (0, '{"status": "WEIRD"}')):
            self.setUp()
            self.cfg["lanes"]["p"]["gate_check"] = ["x"]
            self.add("T-1", status="done", data_gate="marker")
            self.gate_reply = reply
            self.lanes()
            self.tick()
            self.assertEqual(self.fm("T-1")["status"], "done", reply)
            self.assertEqual(self.opus.prompts, [])

    def test_with_the_escalation_budget_spent_a_failed_gate_hard_blocks_without_opus(self):
        self.add("T-1", status="done", data_gate="marker", escalations=1)
        self.gate_reply = (0, '{"status": "FAIL"}')
        self.lanes()
        self.tick()
        self.assertEqual(self.opus.prompts, [])
        self.assertEqual((self.fm("T-1")["status"], self.fm("T-1")["needs_user"]), ("blocked", True))

    def test_a_needs_user_done_task_is_skipped(self):
        self.add("T-1", status="done", data_gate="marker", needs_user=True)
        self.gate_reply = (0, '{"status": "FAIL"}')
        self.lanes()
        self.tick()
        self.assertEqual((self.gate_calls, self.opus.prompts), ([], []))

    def test_the_hook_contract_argv_cwd_env_timeout_and_the_cache(self):
        self.add("T-1", status="done", data_gate="marker")
        self.lanes()
        self.tick(advance=10)
        self.tick(advance=10)
        self.assertEqual(len(self.gate_calls), 1, "cached for 60 s")
        c = self.gate_calls[0]
        self.assertEqual(c["argv"], ["python3", "-m", "gate_check"])
        self.assertEqual((c["cwd"], c["timeout"]), (self.cfg["lanes"]["p"]["repo"], 20))
        self.assertEqual({k: c["env"][k] for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_TASK_STATUS", "FORGE_DATA_GATE")},
                         {"FORGE_PROJECT": "p", "FORGE_TASK": "T-1", "FORGE_TASK_STATUS": "done", "FORGE_DATA_GATE": "marker"})
        self.clock.t += 60
        self.tick()
        self.assertEqual(len(self.gate_calls), 2)

    def test_counts_are_numbers_only_and_at_most_twenty(self):
        self.add("T-1", status="done", data_gate="marker")
        counts = {f"k{i}": i for i in range(30)}
        counts["text"] = "secret words"
        self.gate_reply = (0, json.dumps({"status": "PASS", "counts": counts}))
        self.lanes()
        g = self.L.gate_status(self.L.tasks()["T-1"])
        self.assertEqual(len(g["counts"]), 20)
        self.assertNotIn("text", g["counts"])


# ---- row 12: status file

class Status(Case):
    def test_the_status_note_lists_lanes_refusals_and_a_needs_you_section(self):
        self.add("T-1")
        self.add("T-2", tier=1)
        self.add("T-3", status="blocked", needs_user=True, blocked_reason="HARD: the gate failed")
        self.lanes()
        self.tick()
        s = self.status_text()
        self.assertIn("lanes busy: 1/5", s)
        self.assertIn("lane1: T-1 (tier 2) running", s)
        self.assertIn("refused: T-2:", s)
        self.assertIn("## Needs you\n- T-3: HARD: the gate failed", s)

    def test_the_status_note_has_a_now_line_per_running_task_from_the_ledger(self):
        from forgelib import ledger
        self.add("T-1")
        for att in (1, 2):
            ledger.log("build", "builder:tier2", "cli:claude", "m", {"in": 1, "out": 1, "exact": True}, outcome="fail", project="p", task="T-1",
                       attempt=att, att_type="build" if att == 1 else "retry", sig=f"{att:016x}", err="test_x · AssertionError: boom")
        self.lanes()
        self.tick()
        now = [l for l in self.status_text().splitlines() if l.startswith("now T-1:")]
        self.assertEqual(len(now), 1, self.status_text())
        for want in ("2/3 attempts", "last: build attempt 2 failed: test_x"):
            self.assertIn(want, now[0])

    def test_a_task_with_no_ledger_does_not_stop_the_status_note(self):
        self.add("T-1")
        self.lanes()
        self.tick()
        self.assertIn("lane1: T-1 (tier 2) running", self.status_text())

    def test_no_needs_you_section_when_nobody_is_needed(self):
        self.add("T-1")
        self.lanes()
        self.tick()
        self.assertNotIn("## Needs you", self.status_text())

    def test_it_is_written_on_the_first_pass_then_every_five_minutes(self):
        self.add("T-1")
        self.lanes()
        self.tick(advance=100)
        os.remove(os.path.join(self.pdir, "lanes", "_status.md"))
        self.tick(advance=100)
        self.assertFalse(os.path.exists(os.path.join(self.pdir, "lanes", "_status.md")))
        self.clock.t += 200
        self.tick()
        self.assertTrue(os.path.exists(os.path.join(self.pdir, "lanes", "_status.md")))


# ---- row 13, D12: the lock

class Lock(Case):
    def test_a_second_scheduler_for_the_same_project_is_refused_and_the_lock_is_per_project(self):
        cfgdir = os.path.join(self.root, "cfg")
        os.makedirs(cfgdir)
        conf = os.path.join(cfgdir, "c.toml")
        open(conf, "w").write(f'[vault]\npath = "{self.vault}"\nforge_dir = "Forge"\n[lanes.p]\nrepo = "{self.root}/repo"\n[lanes.q]\nrepo = "{self.root}/repo"\n')
        env = dict(os.environ, FORGE_CONFIG=conf)
        lock = os.path.join(common.state_dir("lanes", "p"), "lock")
        fd = os.open(lock, os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            r = subprocess.run([sys.executable, os.path.join(HERE, "..", "bin", "lanes"), "start", "--project", "p"], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(r.returncode, 1)
            self.assertIn("already running", r.stderr)
            r = subprocess.run([sys.executable, os.path.join(HERE, "..", "bin", "lanes"), "status", "--project", "p"], capture_output=True, text=True, env=env, timeout=60)
            self.assertNotIn("no scheduler is running", r.stdout)
            r = subprocess.run([sys.executable, os.path.join(HERE, "..", "bin", "lanes"), "status", "--project", "q"], capture_output=True, text=True, env=env, timeout=60)
            self.assertIn("no scheduler is running", r.stdout)
        finally:
            os.close(fd)

    def test_the_lock_is_dropped_by_the_kernel_when_the_holder_dies(self):
        lock = os.path.join(common.state_dir("lanes", "p"), "lock")
        code = f"import fcntl,os,time; fd=os.open({lock!r}, os.O_CREAT|os.O_RDWR); fcntl.flock(fd, fcntl.LOCK_EX); print('x', flush=True); time.sleep(60)"
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        p.stdout.readline()
        fd = os.open(lock, os.O_RDWR)
        with self.assertRaises(BlockingIOError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        p.kill()
        p.wait()
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.close(fd)

    def test_stop_writes_the_flag_and_status_prints_the_note(self):
        cfgdir = os.path.join(self.root, "cfg")
        os.makedirs(cfgdir)
        conf = os.path.join(cfgdir, "c.toml")
        open(conf, "w").write(f'[vault]\npath = "{self.vault}"\nforge_dir = "Forge"\n[lanes.p]\nrepo = "{self.root}/repo"\n')
        env = dict(os.environ, FORGE_CONFIG=conf)
        r = subprocess.run([sys.executable, os.path.join(HERE, "..", "bin", "lanes"), "stop", "--project", "p"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.pdir, "lanes", "_stop")))


# ---- row 14: the environment

class Env(Case):
    BASE = {"PATH": "/usr/bin", "TMPDIR": "/disk/tmp", "HOME": "/h", "TERM": "x", "LANG": "C", "USER": "u", "COMPENDIUM_DATA": "/d", "FORGE_STATE_DIR": "/s",
            "FORGE_CONFIG": "/c", "XDG_CACHE_HOME": "/x", "GIT_AUTHOR_NAME": "a", "GIT_COMMITTER_EMAIL": "e", "OPENAI_API_KEY": "k",
            "OPENROUTER_API_KEY": "k", "ANTHROPIC_API_KEY": "k", "ANTHROPIC_FOO": "1", "ZAI_THING": "1", "OPENAI_ORG": "1", "MY_TOKEN": "t",
            "SOME_SECRET": "s", "X_KEY": "k", "RANDOM": "r", "CLAUDE_CODE_OAUTH_TOKEN": "t"}

    def test_allow_list_then_drop_rules(self):
        env = lanes.child_env(self.BASE, extra_allow=["COMPENDIUM_DATA"], nvm_bin="/nvm/bin")
        for k in ("PATH", "HOME", "TERM", "LANG", "USER", "TMPDIR", "COMPENDIUM_DATA", "FORGE_STATE_DIR", "FORGE_CONFIG", "XDG_CACHE_HOME", "GIT_AUTHOR_NAME", "GIT_COMMITTER_EMAIL"):
            self.assertIn(k, env)
        for k in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_FOO", "ZAI_THING", "OPENAI_ORG", "MY_TOKEN", "SOME_SECRET",
                  "X_KEY", "RANDOM", "CLAUDE_CODE_OAUTH_TOKEN"):
            self.assertNotIn(k, env)
        self.assertTrue(env["PATH"].startswith("/nvm/bin:"))

    def test_the_project_variable_is_only_passed_when_the_project_lists_it(self):
        self.assertNotIn("COMPENDIUM_DATA", lanes.child_env(self.BASE))

    def test_lane_children_get_the_long_bash_timeouts_the_escalation_child_does_not(self):
        self.assertEqual(lanes.child_env(self.BASE)["BASH_DEFAULT_TIMEOUT_MS"], "3600000")
        self.assertNotIn("BASH_MAX_TIMEOUT_MS", lanes.child_env(self.BASE, timeouts=False))

    def test_the_launched_runner_gets_that_environment_and_the_reaper_marker(self):
        self.add("T-1")
        self.lanes()
        self.tick()
        env = self.launcher.last("T-1")["env"]
        rid = self.L.lanes["T-1"]["run_id"]
        self.assertEqual(env["FORGE_RUN_PARENTS"], rid)  # the lane id is in the chain, so a reap of the lane reaches the runner's children
        self.assertNotIn("FORGE_RUN_ID", env)  # the runner itself is not marked, so no sweep can take it for an orphan
        self.assertNotIn("FORGE_OWNER_PID", env)
        self.assertEqual(env["PATH"].split(os.pathsep)[0], "/nvm/bin")
        self.assertEqual([k for k in env if k.endswith(("_KEY", "_TOKEN", "_SECRET"))], [])


# ---- a runner must outlive its scheduler: the sweep every bin/build starts with must not take it for an orphan

class RunnerOwnership(Case):
    def test_a_runner_started_by_a_scheduler_that_then_dies_is_not_an_orphan_and_its_children_are_found_by_the_lane_id(self):
        from forgelib import reap
        self.add("T-1")
        self.lanes()
        self.tick()
        env = dict(os.environ, **self.launcher.last("T-1")["env"])
        rid = self.L.lanes["T-1"]["run_id"]
        bin_dir = os.path.join(HERE, "..", "bin")
        code = ("import os, subprocess, sys, time\nsys.path.insert(0, %r)\nfrom forgelib import reap\n"
                "child = subprocess.Popen(['sleep', '30'], env=reap.mark(dict(os.environ), 'RUNNER1'))\nprint(child.pid, flush=True)\ntime.sleep(30)\n" % bin_dir)
        runner_proc = subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, text=True, start_new_session=True)
        try:
            grandchild = int(runner_proc.stdout.readline())
            # the scheduler that started it is gone: no live owner pid in the runner's environment
            orphans = [m["pid"] for m in reap.find(orphans_only=True)]
            self.assertNotIn(runner_proc.pid, orphans)
            self.assertNotIn(grandchild, orphans, "the runner is its children's owner, and it is alive")
            self.assertEqual([m["pid"] for m in reap.find(run_id=rid)], [grandchild])
        finally:
            for p in (runner_proc.pid,):
                os.kill(p, signal.SIGKILL)
            with __import__("contextlib").suppress(OSError):
                os.kill(grandchild, signal.SIGKILL)

    def test_the_lane_id_survives_a_scheduler_restart_so_an_adopted_lane_can_still_be_reaped(self):
        self.add("T-1", status="doing")
        rd = self.set_runner("T-1", "build")
        lock = os.open(runner.lock_path(rd), os.O_CREAT | os.O_RDWR)
        fcntl.flock(lock, fcntl.LOCK_EX)
        sleeper = subprocess.Popen(["sleep", "30"], start_new_session=True)
        try:
            self.lanes()
            self.L.s["adopt"] = {"T-1": {"pid": sleeper.pid, "lane": 1, "started": self.clock.t, "tier": 2, "run_id": "abc123abc123"}}
            self.L.save()
            self.assertEqual(self.lanes().lanes["T-1"]["run_id"], "abc123abc123")
        finally:
            sleeper.kill()
            sleeper.wait()
            os.close(lock)


# ---- the command inbox (A6 to A9)

class Inbox(Case):
    def running(self, *tids, **kw):
        for t in tids:
            self.add(t, **kw)
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()

    def outcome(self):
        return [d["outcome"] for d in self.done_inbox()]

    def test_commands_move_to_done_with_the_outcome_and_emit_a_ui_command_point(self):
        self.running("T-1")
        self.inbox("pause", "T-1")
        self.tick()
        self.assertEqual(self.outcome(), ["ok"])
        self.assertEqual(os.listdir(os.path.join(common.state_dir("lanes", "p"), "inbox")), ["done"])
        pt = self.points("ui.command")[0]["attrs"]
        self.assertEqual((pt["forge.cmd"], pt["outcome"], pt["task_id"]), ("pause", "done", "T-1"))

    def test_kill_needs_confirmed_true_then_kills_the_whole_tree_and_blocks_the_note(self):
        self.running("T-1")
        self.inbox("kill", "T-1")
        self.tick()
        self.assertFalse(self.launcher.last("T-1")["handle"].killed)
        self.assertTrue(self.outcome()[0].startswith("refused"))
        self.inbox("kill", "T-1", confirmed=True)
        self.tick()
        self.assertTrue(self.launcher.last("T-1")["handle"].killed)
        self.assertNotIn("T-1", self.L.lanes)
        fm = self.fm("T-1")
        self.assertEqual(fm["status"], "blocked")
        self.assertEqual(self.points("ui.command")[0]["attrs"]["outcome"], "skipped")

    def test_pause_writes_the_flag_and_resume_lifts_it_and_relaunches_a_paused_task(self):
        self.running("T-1")
        flag = os.path.join(runner.run_dir("p", "T-1"), "pause")
        self.inbox("pause", "T-1")
        self.tick()
        self.assertTrue(os.path.exists(flag))
        self.finish("T-1", 4, "Paused")
        self.tick()
        self.assertIn("T-1", self.L.s["paused_tasks"])
        self.assertEqual(self.launcher.tasks(), ["T-1"])
        self.inbox("resume", "T-1")
        self.tick()
        self.assertFalse(os.path.exists(flag))
        self.assertEqual(self.launcher.tasks().count("T-1"), 2)
        self.assertEqual(self.launcher.last("T-1")["argv"][1], "resume")

    def test_relaunch_kills_the_running_task_and_resumes_it(self):
        self.running("T-1")
        self.set_runner("T-1", "build")
        h = self.launcher.last("T-1")["handle"]
        self.inbox("relaunch", "T-1")
        self.tick()
        self.assertTrue(h.killed)
        self.assertEqual(self.launcher.tasks().count("T-1"), 2)

    def test_tier_rewrites_the_note_and_a_running_task_picks_it_up_at_its_next_build(self):
        self.running("T-1")
        self.inbox("tier", "T-1", {"tier": 3})
        self.tick()
        self.assertEqual(self.fm("T-1")["tier"], 3)
        self.assertEqual(open(os.path.join(runner.run_dir("p", "T-1"), "tier")).read(), "3")

    def test_tier_on_a_blocked_task_requeues_it_from_a_fresh_run(self):
        self.add("T-1", status="blocked")
        self.set_runner("T-1", "Stopped")
        self.lanes()
        self.inbox("tier", "T-1", {"tier": 3})
        self.tick()
        self.assertEqual(self.launcher.last("T-1")["argv"][1:2], ["run"])
        self.assertIn("--restart", self.launcher.last("T-1")["argv"])
        self.assertEqual(self.launcher.last("T-1")["argv"][self.launcher.last("T-1")["argv"].index("--tier") + 1], "3")

    def test_tier_refuses_a_tier_the_project_does_not_allow_and_a_non_number(self):
        self.running("T-1")
        self.inbox("tier", "T-1", {"tier": "x"})
        self.inbox("tier", "T-1", {"tier": 9})
        self.tick()
        self.assertTrue(all(o.startswith("refused") for o in self.outcome()))
        self.assertEqual(self.fm("T-1")["tier"], 2)

    def test_gate_needs_confirmed_then_records_the_answer_and_relaunches(self):
        self.add("T-1", status="blocked")
        rd = self.set_runner("T-1", "AwaitingGate")
        st = json.load(open(os.path.join(rd, "state.json")))
        st["gate"] = {"gate": "G3", "node": "g3", "summary": "x", "on_approve": "merge", "reset": {}, "decision": None}
        st.update(orch=None, orch_digest="")
        common.write_atomic(os.path.join(rd, "state.json"), json.dumps(st))
        self.lanes()
        self.L.s["awaiting"] = ["T-1"]
        self.inbox("gate", "T-1", {"decision": "approve"})
        self.tick()
        self.assertTrue(self.outcome()[0].startswith("refused"))
        self.inbox("gate", "T-1", {"decision": "approve"}, confirmed=True)
        self.tick()
        self.assertEqual(self.outcome()[1], "ok")
        self.assertEqual(json.load(open(os.path.join(rd, "state.json")))["gate"]["decision"], "approve")
        self.assertEqual(self.launcher.last("T-1")["argv"][1], "resume")
        self.assertNotIn("T-1", self.L.s["awaiting"])

    def test_gate_refuses_when_the_task_is_not_at_a_gate_and_a_bad_decision(self):
        self.running("T-1")
        self.inbox("gate", "T-1", {"decision": "approve"}, confirmed=True)
        self.inbox("gate", "T-1", {"decision": "maybe"}, confirmed=True)
        self.tick()
        self.assertTrue(all(o.startswith("refused") for o in self.outcome()))

    def test_unknown_commands_and_unknown_tasks_are_refused_and_garbage_files_do_not_crash(self):
        self.running("T-1")
        self.inbox("explode", "T-1")
        self.inbox("pause", "T-404")
        open(os.path.join(common.state_dir("lanes", "p"), "inbox", "bad.json"), "w").write("{not json")
        self.tick()
        outs = self.outcome()
        self.assertEqual(len(outs), 3)
        self.assertTrue(all(o.startswith(("refused", "error")) for o in outs))

    def test_a_gate_answered_outside_the_scheduler_puts_the_task_back_in_the_queue(self):
        self.add("T-1", status="blocked")
        rd = self.set_runner("T-1", "AwaitingGate")
        st = json.load(open(os.path.join(rd, "state.json")))
        st["gate"] = {"gate": "G3", "node": "g3", "summary": "x", "on_approve": "merge", "reset": {}, "decision": "approve"}
        common.write_atomic(os.path.join(rd, "state.json"), json.dumps(st))
        self.lanes()
        self.L.s["awaiting"] = ["T-1"]
        self.L.poll_holds()
        self.assertIn("T-1", self.L.s["relaunch"])


# ---- E6: idle reasons, and what a lane.state point carries

class IdleReasons(Case):
    def reason(self):
        self.tick()
        return self.L.lane_states[1]

    def test_busy_lane_names_its_task(self):
        self.add("T-1")
        self.lanes()
        self.assertEqual(self.reason(), ("busy", "T-1", None))

    def test_nothing_todo_is_idle(self):
        self.add("T-1", status="done")
        self.lanes()
        self.assertEqual(self.reason(), ("idle", None, "idle"))

    def test_blocked_by_an_unfinished_blocker(self):
        self.add("T-1", status="doing")
        self.add("T-2", blocked_by=["T-1"])
        self.set_runner("T-1", "build")
        rd = runner.run_dir("p", "T-1")
        fd = os.open(runner.lock_path(rd), os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.addCleanup(os.close, fd)
        self.lanes()
        self.assertEqual(self.reason(), ("idle", None, "blocker"))

    def test_waiting_for_the_user(self):
        self.add("T-1", status="blocked", needs_user=True)
        self.lanes()
        self.assertEqual(self.reason(), ("idle", None, "needs_user"))

    def test_a_task_at_a_gate(self):
        self.add("T-1", status="doing")
        self.lanes()
        self.L.s["awaiting"] = ["T-1"]
        self.set_runner("T-1", "AwaitingGate")
        self.assertEqual(self.reason(), ("idle", None, "needs_user"))

    def test_slot_when_a_ready_task_waits_for_its_tier_cap(self):
        for i in range(1, 4):
            self.add(f"T-{i}")  # tier 2 cap is 2
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.tick()
        self.assertEqual(self.L.lane_states[3], ("idle", None, "slot"))

    def test_paused_task_only(self):
        self.add("T-1", status="doing")
        self.lanes()
        self.L.s["paused_tasks"] = ["T-1"]
        open(os.path.join(runner.run_dir("p", "T-1"), "pause"), "w").close()
        self.assertEqual(self.reason(), ("idle", None, "paused"))

    def test_drained_stopped_usage_limit_and_checks_failed(self):
        self.add("T-1")
        self.lanes()
        self.L.draining = True
        self.assertEqual(self.reason(), ("idle", None, "drained"))
        self.setUp()
        self.add("T-1")
        self.lanes()
        os.makedirs(os.path.join(self.pdir, "lanes"))
        open(os.path.join(self.pdir, "lanes", "_stop"), "w").write("")
        self.assertEqual(self.reason(), ("idle", None, "stopped"))
        self.setUp()
        self.add("T-1")
        self.lanes()
        self.L.s["paused_until"] = self.clock.t + 10 ** 6
        self.assertEqual(self.reason(), ("idle", None, "usage_limit"))
        self.setUp()
        self.add("T-1")
        self.checks_rc = 1
        self.lanes()
        self.assertEqual(self.reason(), ("idle", None, "checks_failed"))

    def test_every_reason_the_scheduler_emits_is_one_the_event_layer_accepts(self):
        for r in ("slot", "blocker", "needs_user", "paused", "drained", "stopped", "usage_limit", "idle", "checks_failed"):
            self.assertIn(r, events.REASONS)

    def test_a_point_is_emitted_only_when_a_lane_changes_and_carries_no_content(self):
        self.add("T-1")
        self.lanes()
        self.tick(3)
        pts = [p for p in self.points("lane.state") if p["attrs"].get("lane") == 1]
        self.assertEqual(len(pts), 1)
        self.assertEqual(set(pts[0]["attrs"]), {"lane", "status", "task_id"})
        self.finish("T-1", 0)
        self.tick()
        pts = [p for p in self.points("lane.state") if p["attrs"].get("lane") == 1]
        self.assertEqual(len(pts), 2)
        self.assertEqual(pts[1]["attrs"]["status"], "idle")
        self.assertEqual(pts[1]["attrs"]["forge.reason"], pts[1]["attrs"]["reason"])


# ---- D4: checks at lane start

class Checks(Case):
    def test_a_failing_check_stops_new_launches_and_is_retried_and_recovery_resumes(self):
        self.add("T-1")
        self.checks_rc = 1
        self.lanes()
        self.tick(2)
        self.assertEqual(self.launcher.tasks(), [])
        self.assertEqual(self.L.s["checks_failed"], "checks failed")
        self.assertIn("checks failed", self.status_text())
        self.checks_rc = 0
        self.clock.t += 301
        self.tick()
        self.assertEqual(self.launcher.tasks(), ["T-1"])

    def test_the_real_check_is_bin_checks_for_the_project_with_its_repo_and_its_own_arguments(self):
        self.lanes()
        self.assertEqual(self.L.checks_argv()[1:], ["--project", "p", "--repo", self.cfg["lanes"]["p"]["repo"]])
        self.cfg["lanes"]["p"]["checks_args"] = ["--only", "config,vault-path"]
        self.assertEqual(self.lanes().checks_argv()[-2:], ["--only", "config,vault-path"])

    def test_checks_run_at_start_and_every_six_hours(self):
        calls = []
        self.add("T-1")
        self.lanes(checks_runner=lambda: calls.append(1) or 0)
        self.tick(3)
        self.assertEqual(len(calls), 1)
        self.clock.t += 6 * 3600
        self.tick()
        self.assertEqual(len(calls), 2)

    def test_a_checks_runner_that_raises_counts_as_failed(self):
        def boom():
            raise OSError("no bin/checks")
        self.add("T-1")
        self.lanes(checks_runner=boom)
        self.tick()
        self.assertEqual(self.launcher.tasks(), [])


# ---- slice 3b: the improvement loop's pass is started from the tick, detached, about once a minute

class ImprovementLoopHook(Case):
    def test_the_tick_starts_the_loop_pass_at_most_once_a_minute(self):
        calls = []
        self.lanes(llm_loop=lambda bindir: calls.append(bindir))
        self.tick(4)                      # ticks at 0, 31, 62 and 93 seconds
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], self.L.bin)

    def test_without_a_hook_nothing_is_started(self):
        self.lanes()
        self.tick(3)                      # no exception, nothing spawned

    def test_a_hook_that_raises_never_stops_the_tick(self):
        def boom(bindir):
            raise OSError("no llm-loop")
        self.add("T-1")
        self.lanes(llm_loop=boom)
        self.tick()
        self.assertEqual(self.launcher.tasks(), ["T-1"])

    def test_the_real_spawner_runs_bin_llm_loop_tick_detached(self):
        seen = {}

        class P:
            def __init__(self, argv, **kw):
                seen.update(argv=argv, kw=kw)
        with mock.patch.object(lanes.subprocess, "Popen", P):
            lanes.spawn_llm_loop("/forge/bin")
        self.assertEqual(seen["argv"], ["/forge/bin/llm-loop", "tick"])
        self.assertIs(seen["kw"]["start_new_session"], True)
        self.assertEqual(seen["kw"]["stdin"], subprocess.DEVNULL)


# ---- D16: the state survives a restart

class Persistence(Case):
    def test_a_restart_keeps_the_pause_the_pending_escalation_and_the_counters(self):
        self.add("T-1")
        self.cfg["lanes"]["p"]["task_timeout_s"] = 10 ** 9
        self.lanes()
        self.L.s.update(paused_until=self.clock.t + 1000, usage_limit_hit=True, limited=["T-1"], pending_escalations={"T-9": {"at": 5, "issue": "i", "tail": "t"}},
                        escalation_failures={"T-9": 2}, refusals={"T-8": "why"})
        self.L.save()
        again = self.lanes()
        self.assertEqual(again.s["paused_until"], self.clock.t + 1000)
        self.assertTrue(again.paused and again.s["usage_limit_hit"])
        self.assertEqual((again.s["limited"], again.s["escalation_failures"], again.s["refusals"]), (["T-1"], {"T-9": 2}, {"T-8": "why"}))
        self.assertEqual(again.s["pending_escalations"]["T-9"]["issue"], "i")

    def test_a_running_lane_is_taken_over_after_a_restart_and_its_end_is_handled(self):
        self.add("T-1", status="doing")
        rd = self.set_runner("T-1", "build")
        lock = os.open(runner.lock_path(rd), os.O_CREAT | os.O_RDWR)
        fcntl.flock(lock, fcntl.LOCK_EX)
        sleeper = subprocess.Popen(["sleep", "60"], start_new_session=True)
        try:
            self.lanes()
            self.L.s["adopt"] = {"T-1": {"pid": sleeper.pid, "lane": 2, "started": self.clock.t, "tier": 2}}
            self.L.save()
            again = self.lanes()
            self.assertEqual(again.lanes["T-1"]["lane"], 2)
            self.tick()
            self.assertEqual(self.launcher.tasks(), [], "not launched again")
            sleeper.kill()
            sleeper.wait()
            os.close(lock)
            lock = None
            self.set_runner("T-1", "Stopped", "tests still failing")
            self.tick()
            self.assertEqual(len(self.opus.prompts), 1)  # the adopted lane's failure was escalated
            self.assertEqual(self.launcher.tasks(), ["T-1"])  # and the Opus `retry` started it again, now through our launcher
        finally:
            sleeper.kill()
            if lock is not None:
                os.close(lock)

    def test_an_adopted_lane_whose_process_is_gone_is_dropped(self):
        self.add("T-1")
        self.lanes()
        self.L.s["adopt"] = {"T-1": {"pid": 2 ** 22 - 3, "lane": 1, "started": 0, "tier": 2}}
        self.L.save()
        again = self.lanes()
        self.assertEqual(again.lanes, {})

    def test_a_gate_and_a_pause_hold_survive_a_restart(self):
        self.add("T-1", status="doing")
        self.lanes()
        self.L.s["awaiting"], self.L.s["paused_tasks"] = ["T-1"], ["T-2"]
        self.L.save()
        again = self.lanes()
        self.assertEqual((again.s["awaiting"], again.s["paused_tasks"]), (["T-1"], ["T-2"]))


# ---- the whole corrected table in one place (so a missing row shows)

class Coverage(unittest.TestCase):
    def test_the_scheduler_has_every_command_and_cli_verb(self):
        for c in ("kill", "pause", "resume", "relaunch", "tier", "gate"):
            self.assertTrue(hasattr(lanes.Lanes, "cmd_" + c), c)
        src = open(os.path.join(HERE, "..", "bin", "lanes")).read()
        for verb in ("start", "stop", "drain", "status", "check-gates"):
            self.assertIn(f'"{verb}"', src)


if __name__ == "__main__":
    unittest.main()
