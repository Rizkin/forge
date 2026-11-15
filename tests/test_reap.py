import json, os, signal, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
TMP = tempfile.mkdtemp(prefix="forge-reap-test-")
os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
sys.path.insert(0, BIN)
from forgelib import events, reap  # noqa: E402

DEAD_PID = 2 ** 22 + 4321
SLEEP = [sys.executable, "-c", "import time; time.sleep(600)"]
procs = []

_PREV_STATE = os.environ.get("FORGE_STATE_DIR")


def setUpModule():
    os.environ["FORGE_STATE_DIR"] = os.path.join(TMP, "state")
    for k in ("FORGE_PROJECT", "FORGE_TASK", "FORGE_PHASE", "FORGE_RALPH", "FORGE_RUN_ID", "FORGE_RUN_PARENTS", "FORGE_PARENT_SPAN", "FORGE_OWNER_PID", "FORGE_TRACE_RUN"):
        os.environ.pop(k, None)



def spawn(marker=None, cwd=None, argv=None, **kw):
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_RUN") and k != "FORGE_OWNER_PID"}
    env.update(marker or {})
    p = subprocess.Popen(argv or SLEEP, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    procs.append(p)
    time.sleep(0.15)
    return p


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def tearDownModule():
    if _PREV_STATE is not None:
        os.environ["FORGE_STATE_DIR"] = _PREV_STATE
    for p in procs:
        try:
            p.kill()
            p.wait(timeout=2)
        except Exception:
            pass


def read_spool():
    out = []
    d = os.path.join(TMP, "state", "events")
    for dp, _, fs in os.walk(d):
        for f in fs:
            if f.endswith(".jsonl"):
                out += [json.loads(l) for l in open(os.path.join(dp, f))]
    return out


class Find(unittest.TestCase):
    def test_finds_a_marked_process_by_run_id_with_its_facts(self):
        p = spawn({"FORGE_RUN_ID": "r-find-1", "FORGE_OWNER_PID": str(os.getpid())}, cwd=TMP)
        (m,) = reap.find(run_id="r-find-1")
        self.assertEqual((m["pid"], m["run_id"], m["owner_pid"], m["owner_alive"], m["cmd"]), (p.pid, "r-find-1", os.getpid(), True, os.path.basename(sys.executable)))
        self.assertEqual(os.path.realpath(m["cwd"]), os.path.realpath(TMP))
        self.assertGreaterEqual(m["elapsed_s"], 0)

    def test_never_returns_a_process_without_a_marker(self):
        spawn(None)
        spawn({"FORGE_OWNER_PID": str(DEAD_PID)})
        self.assertEqual([m["pid"] for m in reap.find(orphans_only=True) if m["run_id"] == ""], [])
        self.assertTrue(all(m["run_id"] for m in reap.find()))

    def test_orphan_means_a_marked_process_whose_owner_is_dead(self):
        orphan = spawn({"FORGE_RUN_ID": "r-orph", "FORGE_OWNER_PID": str(DEAD_PID)})
        owned = spawn({"FORGE_RUN_ID": "r-owned", "FORGE_OWNER_PID": str(os.getpid())})
        pids = [m["pid"] for m in reap.find(orphans_only=True)]
        self.assertIn(orphan.pid, pids)
        self.assertNotIn(owned.pid, pids)

    def test_a_chain_of_parent_run_ids_matches_the_outer_run(self):
        p = spawn({"FORGE_RUN_ID": "inner", "FORGE_RUN_PARENTS": "outer:mid", "FORGE_OWNER_PID": str(os.getpid())})
        self.assertIn(p.pid, [m["pid"] for m in reap.find(run_id="outer")])
        self.assertIn(p.pid, [m["pid"] for m in reap.find(run_id="mid")])
        self.assertNotIn(p.pid, [m["pid"] for m in reap.find(run_id="other")])

    def test_the_marker_follows_a_session_leader_grandchild_that_a_group_kill_misses(self):
        env = {"FORGE_RUN_ID": "r-setsid", "FORGE_OWNER_PID": str(DEAD_PID)}
        spawn(env, argv=["bash", "-c", "setsid sleep 600 >/dev/null 2>&1 </dev/null & sleep 0.2"])
        time.sleep(0.6)
        found = reap.find(run_id="r-setsid")
        self.assertEqual([m["cmd"] for m in found], ["sleep"])
        self.assertEqual(os.getsid(found[0]["pid"]), found[0]["pid"])
        reap.kill([m["pid"] for m in found])
        self.assertFalse(alive(found[0]["pid"]))

    def test_task_filter_matches_a_worktree_path_component_only(self):
        wt = os.path.join(TMP, "compendium-lane2-C-1")
        other = os.path.join(TMP, "compendium-lane2-C-10")
        os.makedirs(wt, exist_ok=True)
        os.makedirs(other, exist_ok=True)
        a = spawn({"FORGE_RUN_ID": "r-t1", "FORGE_OWNER_PID": str(DEAD_PID)}, cwd=wt)
        b = spawn({"FORGE_RUN_ID": "r-t2", "FORGE_OWNER_PID": str(DEAD_PID)}, cwd=other)
        pids = [m["pid"] for m in reap.find(orphans_only=True, task="C-1")]
        self.assertIn(a.pid, pids)
        self.assertNotIn(b.pid, pids)

    def test_the_caller_and_its_ancestors_are_never_returned(self):
        os.environ["FORGE_RUN_ID"] = "r-self"
        try:
            self.assertNotIn(os.getpid(), [m["pid"] for m in reap.find(run_id="r-self")])
        finally:
            del os.environ["FORGE_RUN_ID"]


class Kill(unittest.TestCase):
    def test_sigterm_then_sigkill_for_a_process_that_ignores_term(self):
        p = spawn({"FORGE_RUN_ID": "r-stubborn", "FORGE_OWNER_PID": str(DEAD_PID)},
                  argv=[sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(600)"])
        t0 = time.time()
        reap.kill([p.pid], grace=0.6)
        self.assertLess(time.time() - t0, 5)
        p.wait(timeout=3)
        self.assertEqual(p.returncode, -signal.SIGKILL)

    def test_a_polite_process_is_gone_after_sigterm(self):
        p = spawn({"FORGE_RUN_ID": "r-polite", "FORGE_OWNER_PID": str(DEAD_PID)})
        reap.kill([p.pid], grace=2)
        p.wait(timeout=3)
        self.assertEqual(p.returncode, -signal.SIGTERM)

    def test_already_gone_is_fine(self):
        self.assertEqual(reap.kill([DEAD_PID], grace=0.1), [])


class RunEnd(unittest.TestCase):
    def test_reap_run_kills_the_runs_processes_and_records_what_it_did_without_content(self):
        spawn({"FORGE_RUN_ID": "r-end", "FORGE_OWNER_PID": str(os.getpid())})
        spawn({"FORGE_RUN_ID": "r-end", "FORGE_OWNER_PID": str(os.getpid())})
        keep = spawn({"FORGE_RUN_ID": "r-other", "FORGE_OWNER_PID": str(os.getpid())})
        n = reap.reap_run("r-end", "run_end", project="rp", task="T-1", grace=1)
        self.assertEqual(n, 2)
        self.assertEqual(reap.find(run_id="r-end"), [])
        self.assertTrue(alive(keep.pid))
        pts = [r for r in read_spool() if r["name"] == "proc.reaped" and r["task"] == "T-1"]
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["attrs"], {"forge.reason": "run_end", "forge.count": 2, "forge.cmd": os.path.basename(sys.executable)})

    def test_nothing_to_reap_emits_nothing(self):
        before = len(read_spool())
        self.assertEqual(reap.reap_run("r-nobody-has-this", "run_end", project="rp", task="T-2"), 0)
        self.assertEqual(len(read_spool()), before)

    def test_mark_sets_the_run_id_owner_and_the_parent_chain(self):
        e = reap.mark({"FORGE_RUN_ID": "outer", "FORGE_RUN_PARENTS": "root", "X": "1"}, "inner")
        self.assertEqual((e["FORGE_RUN_ID"], e["FORGE_OWNER_PID"], e["FORGE_RUN_PARENTS"], e["X"]), ("inner", str(os.getpid()), "root:outer", "1"))
        e = reap.mark({}, "solo")
        self.assertEqual((e["FORGE_RUN_ID"], e["FORGE_RUN_PARENTS"]), ("solo", ""))
        self.assertRegex(reap.new_run_id(), r"^[0-9a-f]{12}$")


class Cli(unittest.TestCase):
    def reap(self, *args):
        env = dict(os.environ, FORGE_STATE_DIR=os.path.join(TMP, "state"))
        return subprocess.run([sys.executable, os.path.join(BIN, "reap"), *args], capture_output=True, text=True, env=env, timeout=60)

    def test_lists_orphans_and_leaves_them_alone_without_kill(self):
        p = spawn({"FORGE_RUN_ID": "r-cli1", "FORGE_OWNER_PID": str(DEAD_PID)})
        r = self.reap()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(p.pid), r.stdout)
        self.assertTrue(alive(p.pid))

    def test_json_output(self):
        p = spawn({"FORGE_RUN_ID": "r-cli2", "FORGE_OWNER_PID": str(DEAD_PID)})
        j = json.loads(self.reap("--json").stdout)
        self.assertIn(p.pid, [x["pid"] for x in j])
        self.assertEqual({"pid", "run_id", "owner_pid", "owner_alive", "cwd", "elapsed_s", "cmd"}, set(j[0]))

    def test_kill_removes_orphans_and_spares_owned_and_unmarked_processes(self):
        orphan = spawn({"FORGE_RUN_ID": "r-cli3", "FORGE_OWNER_PID": str(DEAD_PID)})
        owned = spawn({"FORGE_RUN_ID": "r-cli4", "FORGE_OWNER_PID": str(os.getpid())})
        plain = spawn(None)
        r = self.reap("--kill")
        self.assertEqual(r.returncode, 0, r.stderr)
        orphan.wait(timeout=8)
        self.assertFalse(alive(orphan.pid))
        self.assertTrue(alive(owned.pid))
        self.assertTrue(alive(plain.pid))
        self.assertTrue(any(x["attrs"].get("forge.reason") == "orphan" for x in read_spool() if x["name"] == "proc.reaped"))

    def test_task_limits_the_kill_to_that_worktree(self):
        wt = os.path.join(TMP, "proj-lane1-C-77")
        other = os.path.join(TMP, "proj-lane1-C-78")
        os.makedirs(wt, exist_ok=True)
        os.makedirs(other, exist_ok=True)
        a = spawn({"FORGE_RUN_ID": "r-cli5", "FORGE_OWNER_PID": str(DEAD_PID)}, cwd=wt)
        b = spawn({"FORGE_RUN_ID": "r-cli6", "FORGE_OWNER_PID": str(DEAD_PID)}, cwd=other)
        self.assertEqual(self.reap("--kill", "--task", "C-77").returncode, 0)
        a.wait(timeout=8)
        self.assertTrue(alive(b.pid))

    def test_always_exits_zero(self):
        env = dict(os.environ, FORGE_STATE_DIR=os.path.join(TMP, "nofile", "x"))
        open(os.path.join(TMP, "nofile"), "w").close()
        self.assertEqual(subprocess.run([sys.executable, os.path.join(BIN, "reap"), "--kill"], capture_output=True, text=True, env=env, timeout=60).returncode, 0)


if __name__ == "__main__":
    unittest.main()
